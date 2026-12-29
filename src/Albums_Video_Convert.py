import os
import re
import json
import time
import shutil
import hashlib
import calendar
import subprocess

from Exceptions import *
from common import *
from Albums_Video_Convert_Rules import AlbumsVideoConvertRules


class AlbumsVideoConvert():
    """Conversion of the videos of the storage into browser formats (todo6).

    The service behind the background task «Конвертация видео» (12.10):
    it looks through all video blobs of the storage, decides from the
    metadata which ones a browser cannot play (AlbumsVideoConvertRules),
    converts them with ffmpeg into H.264/MP4 and swaps one blob for the
    another: a new blob with the hash of its content appears, every link
    of every album moves onto it, the metadata and the poster follow, and
    the original file is moved to .cache/video-originals/ for
    videoConvertKeepDays days (2.5, 10.1).

    Invariants: the original is never lost before the new file is
    checked and installed; ffmpeg writes only into .cache/convert/, the
    storage blobs are touched under Albums.lock and only after the result
    has been verified; every step is written into the journal
    .cache/videoconvert.json, so an interrupted run carries on from the
    step it stopped at (10.3).
    """
    # the name of the background task in Status (2.1)
    TASK_NAME = 'videoconvert'
    TASK_TITLE = 'Конвертация видео'
    # 10.3: the journal of the runs: what was done and where the run
    # stopped (the status page shows the last run from it)
    JOURNAL = 'videoconvert.json'
    LOG_MAX = 400
    # 10.1 Ш2: the result must be at least this part of the source
    MIN_RESULT_RATIO = 0.01
    # 10.1 Ш2: the duration may differ by this many seconds
    DURATION_SLACK = 1.0
    # how often the journal is written while ffmpeg works (seconds)
    JOURNAL_WRITE = 1.0
    # the lines of `-progress pipe:1` of ffmpeg
    TIME_RE = re.compile(r'^(?:out_time_us|out_time_ms)=(\d+)\s*$')
    SPEED_RE = re.compile(r'^speed=\s*([0-9.]+)x\s*$')
    STATE_RE = re.compile(r'^progress=(\w+)\s*$')
    # 10.1: the fields of the video block that describe the recording,
    # not the file: they must survive the conversion
    AUTHOR_FIELDS = ('dateRecorded', 'dateRecordedRaw', 'tzOffset',
                     'cameraMake', 'cameraModel', 'software', 'title',
                     'comment', 'artist', 'gps')
    ISO_RE = re.compile(r'^(\d{4})-(\d{2})-(\d{2})[T ]'
                        r'(\d{2}):(\d{2}):(\d{2})(?:\.\d+)?'
                        r'(Z|[+-]\d{2}:?\d{2})?$')

    def __init__(s, albums):
        """Binds the service to the albums collection.

        Args:
            albums (Albums): the collection whose video blobs are
                converted.
        Returns:
            AlbumsVideoConvert: the service object.
        """
        s._name = 'videoConvert'
        s.albums = albums
        s.blobs = albums.blobs
        s.conf = albums.conf
        s.log = albums.log
        s.rules = AlbumsVideoConvertRules()
        s._active = False
        # 29.12: the map «hash of the old file -> blob it was converted
        # into», built once from the metadata of the video blobs
        s._index = None

    def name(s):
        return s._name

    # ----- settings and availability (2.11, 5) -----

    def confBool(s, key, default):
        """A boolean setting of configs/photoalbum.conf (5).

        Args:
            key (str): the name of the setting (videoConvertEnabled).
            default (bool): the value when the setting is absent.
        Returns:
            bool: the value of the setting.
        """
        section = s.conf.photoalbum or {}
        value = section.get(key, default)
        if isinstance(value, bool):
            return value
        if value is None or value == '':
            return default
        if isinstance(value, str):
            return value.strip().lower() in ('1', 'true', 'yes', 'on',
                                             'да', 'вкл')
        try:
            return bool(int(value))
        except (TypeError, ValueError):
            return default

    def settings(s):
        """The settings of the conversion (5) as they are now.

        Returns:
            dict: enabled, auto, codec, crf, preset, audioKbps, nice,
                keepDays, minMB, mp4 (the last one is always false:
                MP4 is never touched, 9.7).
        """
        conf = s.conf.photoalbum
        return {'enabled': s.confBool('videoConvertEnabled', True),
                'auto': s.confBool('videoConvertAuto', True),
                'codec': confStr(conf, 'videoConvertCodec', 'h264'),
                'crf': confInt(conf, 'videoConvertCrf', 19),
                'preset': confStr(conf, 'videoConvertPreset', 'slow'),
                'audioKbps': confInt(conf, 'videoConvertAudioKbps', 192),
                'nice': confInt(conf, 'videoConvertNice', 19),
                'keepDays': confInt(conf, 'videoConvertKeepDays', 30),
                'minMB': confInt(conf, 'videoConvertMinMB', 0),
                'mp4': s.confBool('videoConvertMp4', False)}

    def isServerRole(s):
        """Whether this machine is the server role (2.11).

        The client of a synchronisation receives the videos already
        converted from its server, so the task is a server's own work.

        Returns:
            bool: True when the sync section has no client entries.
        """
        from Sync import Sync
        try:
            return not Sync(s.albums.pa).isClient()
        except Exception as e:
            s.log.err("can't read the sync role: %s" % e)
            return True

    def enabled(s):
        """Whether the conversion is switched on for this machine (2.11).

        Returns:
            bool: True when videoConvertEnabled is on and the role is
                the server's.
        """
        return s.settings()['enabled'] and s.isServerRole()

    def auto(s):
        """Whether the conversion starts by itself (2.8).

        Returns:
            bool: True when the task is enabled and videoConvertAuto
                is on.
        """
        return s.enabled() and s.settings()['auto']

    def ffmpegPath(s):
        """The path of the ffmpeg binary when it is installed.

        Returns:
            str or None: the binary of ffmpeg, None when it is absent.
        """
        s.blobs._probeTools()
        return s.blobs.ffmpeg or None

    def available(s):
        """Whether the conversion may run here and has ffmpeg (2.11, 7).

        Returns:
            bool: True when the feature is enabled and ffmpeg is found.
        """
        if not s.enabled():
            return False
        return bool(s.ffmpegPath())

    # ----- paths of the derived files -----

    def convertDir(s):
        """The directory of the temporary files of ffmpeg (10.1 Ш1).

        Returns:
            str: "<storage>/.cache/convert".
        """
        return "%s/convert" % s.albums.cacheDirPath()

    def originalsDir(s):
        """The directory of the retired originals (2.5).

        Returns:
            str: "<storage>/.cache/video-originals".
        """
        return "%s/video-originals" % s.albums.cacheDirPath()

    def journalPath(s):
        """The file of the journal of the operation (10.3).

        Returns:
            str: "<storage>/.cache/videoconvert.json".
        """
        return "%s/%s" % (s.albums.cacheDirPath(), s.JOURNAL)

    def tmpPath(s, hash):
        """The temporary file of one conversion (10.1 Ш1).

        Args:
            hash (str): the hash of the source blob.
        Returns:
            str: "<storage>/.cache/convert/<hash>-<pid>.mp4.part".
        """
        name = "%s-%d.mp4.part" % (hash, os.getpid())
        return "%s/%s" % (s.convertDir(), name)

    # ----- the journal (10.3) -----

    def journalLoad(s):
        """The journal of the last run (10.3).

        Returns:
            dict or None: the journal (state, files, log, ...), None
                when there has been no run yet.
        """
        path = s.journalPath()
        if not os.path.isfile(path):
            return None
        try:
            data = json.loads(fileGetContent(path))
        except (FileError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def journalSave(s, data):
        """Writes the journal atomically (10.3).

        Args:
            data (dict): the journal to write.
        Returns:
            None: the method writes the file.
        """
        try:
            os.makedirs(s.albums.cacheDirPath(), exist_ok=True)
            filePutAtomic(s.journalPath(), json.dumps(
                data, indent=2, ensure_ascii=False))
        except Exception as e:
            s.log.err("can't write the journal %s: %s" % (
                s.journalPath(), e))

    def logAdd(s, journal, text, kind='info'):
        """Adds a line to the log of the run (2.7, 10.3).

        Every line carries a growing number (n): the status page appends
        the new lines one by one instead of redrawing the whole block,
        so the scroll and the text selection of the log survive the
        polling (29.12).

        Args:
            journal (dict): the journal of the run.
            text (str): the line for the user (Russian).
            kind (str): "info", "ok", "skip" or "error".
        Returns:
            None: the method changes the journal in place.
        """
        rows = journal.setdefault('log', [])
        number = int(journal.get('logSeq') or 0) + 1
        journal['logSeq'] = number
        rows.append({'n': number, 'at': now(), 'kind': str(kind),
                     'text': str(text)})
        if len(rows) > s.LOG_MAX:
            del rows[:len(rows) - s.LOG_MAX]

    def journalNew(s, rows, total, bytesTotal):
        """A fresh journal of a run (10.3).

        Args:
            rows (list): the plan rows of the run.
            total (int): how many files are to be converted.
            bytesTotal (int): their total size in bytes.
        Returns:
            dict: the journal with the settings of this run.
        """
        return {'state': 'running',
                'started': now(),
                'finished': None,
                'logSeq': 0,
                'settings': s.settings(),
                'totals': {'files': total,
                           'bytesTotal': bytesTotal,
                           'done': 0,
                           'remuxed': 0,
                           'errors': 0,
                           'skipped': len([r for r in rows
                                           if r.get('mode') ==
                                           s.rules.SKIP]),
                           'bytesBefore': 0,
                           'bytesAfter': 0},
                'current': None,
                'files': {},
                'log': []}

    # ----- the plan (3.x) -----

    def decision(s, hash):
        """What has to be done with one video blob (12.10).

        Args:
            hash (str): the hash of the video blob.
        Returns:
            dict: the plan row: hash, blob, name, size, mode, reason,
                container, codec, duration.
        """
        blobName = s.blobs.physicalVideo.get(hash)
        if not blobName:
            raise VideoConvertError("there is no video blob %s" % hash)
        ext = os.path.splitext(blobName)[1].lstrip('.').lower()
        meta = s.blobs.meta(hash, kind='video')
        mode = s.rules.decide(meta, ext)
        path = s.blobs.blobPath(blobName, kind='video')
        try:
            size = os.path.getsize(path)
        except OSError:
            size = 0
        return {'hash': hash,
                'blob': blobName,
                'name': meta.get('origName') or blobName,
                'size': size,
                'mode': mode,
                'reason': s.rules.reason(meta, ext, mode),
                'container': s.rules.container(meta, ext),
                'codec': s.rules.videoCodec(meta),
                'duration': meta.get('duration') or 0}

    def plan(s, progress=None):
        """All video blobs of the storage with their decisions (2.2).

        Args:
            progress (StatusProgress or None): the progress of the
                running task (a cancel point while the blobs are read).
        Returns:
            list: the plan rows, the heaviest video first.
        """
        hashes = list(s.blobs.physicalVideo.keys())
        rows = []
        for index, hash in enumerate(hashes):
            if progress:
                progress.checkCancelled()
                if index % 5 == 0:
                    progress.setMessage("Поиск видео: %d из %d" % (
                        index + 1, len(hashes)))
            try:
                rows.append(s.decision(hash))
            except Exception as e:
                s.log.err("can't plan the video %s: %s" % (hash, e))
        rows.sort(key=lambda row: row.get('size') or 0, reverse=True)
        return rows

    def needs(s, hash):
        """Whether the video blob needs conversion (3.1).

        Args:
            hash (str): the hash of the video blob.
        Returns:
            bool: True when the file is not playable by a browser as it
                is (it is to be converted or remuxed).
        """
        kind = 'video'
        blobName = s.blobs.blobNameByHash(hash, kind=kind)
        if not blobName:
            return False
        ext = os.path.splitext(blobName)[1].lstrip('.').lower()
        meta = s.blobs.meta(hash, kind=kind)
        return s.rules.decide(meta, ext) != s.rules.SKIP

    def pending(s, rows=None):
        """The rows that still have to be converted (2.2).

        Args:
            rows (list or None): the plan rows; the plan is built when
                they are absent.
        Returns:
            list: the rows with a mode other than skip.
        """
        if rows is None:
            rows = s.plan()
        return [row for row in rows
                if row.get('mode') != s.rules.SKIP]

    # ----- the report for the status page and the viewer (2.7, 2.9) -----

    def state(s):
        """The block «Конвертация видео» of the status page (2.7).

        Returns:
            dict: available, enabled, auto, running, the journal of the
                last run with its totals, the current file and the log.
        """
        settings = s.settings()
        journal = s.journalLoad() or {}
        totals = journal.get('totals') or {}
        result = {'available': s.available(),
                  'enabled': settings['enabled'],
                  'serverRole': s.isServerRole(),
                  'auto': settings['auto'],
                  'running': bool(s._active),
                  'state': journal.get('state') or 'idle',
                  'started': journal.get('started'),
                  'finished': journal.get('finished'),
                  'totals': {'files': totals.get('files', 0),
                             'done': totals.get('done', 0),
                             'remuxed': totals.get('remuxed', 0),
                             'errors': totals.get('errors', 0),
                             'skipped': totals.get('skipped', 0),
                             'bytesTotal': totals.get('bytesTotal', 0),
                             'bytesBefore': totals.get('bytesBefore', 0),
                             'bytesAfter': totals.get('bytesAfter', 0)},
                  'current': journal.get('current'),
                  'log': list(journal.get('log') or []),
                  'settings': {'crf': settings['crf'],
                               'preset': settings['preset'],
                               'codec': settings['codec'],
                               'keepDays': settings['keepDays'],
                               'nice': settings['nice']}}
        if journal.get('state') == 'done' and not s._active:
            result['percent'] = 100
        elif totals.get('files'):
            done = (totals.get('done', 0) + totals.get('remuxed', 0) +
                    totals.get('errors', 0))
            result['percent'] = min(int(done * 100 / totals['files']), 99)
        else:
            result['percent'] = 0
        if not settings['enabled'] or not s.isServerRole():
            # 2.11: the feature is a server's own: no controls elsewhere
            result['log'] = []
        return result

    def conversionState(s, hash):
        """What the video viewer shows about one file (2.9).

        Args:
            hash (str): the hash of the video blob of the viewer.
        Returns:
            dict: mode (skip/remux/convert), state (waiting, running,
                done, error, none), percent of the whole run, the number
                of the file in the queue and the total count, and the
                per cent of this very file.
        """
        journal = s.journalLoad() or {}
        totals = journal.get('totals') or {}
        files = journal.get('files') or {}
        entry = files.get(hash) or {}
        current = journal.get('current') or {}
        result = {'hash': hash, 'mode': '', 'state': 'none',
                  'percent': 0, 'fileIndex': 0, 'filesTotal': 0,
                  'filePercent': 0, 'text': ''}
        try:
            row = s.decision(hash)
        except VideoConvertError:
            row = None
        if row is not None:
            result['mode'] = row.get('mode') or ''
        if entry:
            state = entry.get('state') or ''
            if state in ('done', 'remuxed'):
                result['state'] = 'done'
            elif state == 'error':
                result['state'] = 'error'
            elif state == 'working':
                result['state'] = 'running'
            elif state == 'waiting':
                result['state'] = 'waiting'
            result['filePercent'] = int(entry.get('percent') or 0)
            if entry.get('error'):
                result['text'] = str(entry['error'])
        if journal.get('state') == 'running':
            if result['state'] == 'none':
                result['state'] = 'waiting'
            if current.get('hash') == hash:
                result['state'] = 'running'
                result['filePercent'] = int(current.get('percent') or 0)
        total = int(totals.get('files') or 0)
        done = int(totals.get('done') or 0) + int(totals.get('remuxed') or 0)
        result['filesTotal'] = total
        result['fileIndex'] = min(done + 1, total) if total else 0
        if total:
            result['percent'] = min(int(done * 100 / total), 99)
        if result['state'] == 'done':
            result['percent'] = result['percent'] if total else 100
        return result

    # ----- the work (10.1) -----

    def run(s, progress=None):
        """Converts every video that needs it (2.2, 10.1).

        Args:
            progress (StatusProgress or None): the progress of the
                running task: it reports the steps and stops the task on
                cancel.
        Returns:
            dict: the totals of the run (files, converted, remuxed,
                errors, skipped, bytesBefore, bytesAfter).
        Raises:
            StatusCancelled: the user stopped the task (the journal says
                "stopped" and carries on from the same place later).
        """
        s._active = True
        try:
            return s.runWork(progress)
        except StatusCancelled:
            s.journalStopped()
            raise
        finally:
            s._active = False

    def journalStopped(s):
        """Marks the journal of the run as stopped by the user (2.10).

        Returns:
            None: the method writes the journal.
        """
        journal = s.journalLoad()
        if not isinstance(journal, dict):
            return
        journal['state'] = 'stopped'
        journal['finished'] = now()
        journal['current'] = None
        for entry in (journal.get('files') or {}).values():
            if entry.get('state') == 'working':
                entry['state'] = 'waiting'
        s.logAdd(journal, 'Остановлено пользователем', 'info')
        s.journalSave(journal)

    def runWork(s, progress=None):
        """The body of run() (kept apart so the flag is always cleared).

        Args:
            progress (StatusProgress or None): the progress of the task.
        Returns:
            dict: the totals of the run.
        """
        started = now()
        s.cleanupTmp()
        s.cleanupOriginals()
        if progress:
            progress.plan([('Поиск видео', 1), ('Конвертация видео', 20)])
            progress.beginPhase('Поиск видео', text='Просмотр хранилища')
        rows = s.plan(progress)
        todo = s.pending(rows)
        skipped = len(rows) - len(todo)
        bytesTotal = sum(row.get('size') or 0 for row in todo)
        journal = s.journalNew(rows, len(todo), bytesTotal)
        s.logAdd(journal, "Найдено видео: %d, к конвертации: %d, "
                 "пропущено: %d, объём к конвертации: %s" % (
                     len(rows), len(todo), skipped, humanSize(bytesTotal)))
        # 29.12: the log is about the files that are converted, not about
        # every browser video of the storage (it was a list of hundreds
        # of lines the owner could not read): the skipped ones are one
        # number in the line above and one line here
        if skipped:
            s.logAdd(journal, "Пропущено (браузерные форматы и MP4): %d" %
                     skipped, 'skip')
        s.journalSave(journal)
        if progress:
            progress.endPhase('done', text='Видео: %d, к конвертации: %d' % (
                len(rows), len(todo)))
        if not todo:
            journal['state'] = 'done'
            journal['finished'] = now()
            s.journalSave(journal)
            if progress:
                progress.setMessage(
                    'Конвертация не нужна: браузерные видео %d' % skipped)
            return {'files': 0, 'converted': 0, 'remuxed': 0, 'errors': 0,
                    'skipped': skipped, 'bytesBefore': 0, 'bytesAfter': 0}
        if not s.ffmpegPath():
            # 7: no ffmpeg - an honest error, the viewer keeps "Скачать"
            journal['state'] = 'error'
            journal['finished'] = now()
            journal['error'] = 'ffmpeg не найден'
            s.logAdd(journal, 'Конвертация недоступна: ffmpeg не найден',
                     'error')
            s.journalSave(journal)
            if progress:
                progress.setMessage('Конвертация видео: ffmpeg не найден')
            raise VideoConvertError("ffmpeg is not found in PATH")
        if progress:
            progress.beginPhase('Конвертация видео', total=len(todo),
                                bytesTotal=bytesTotal,
                                text='Файлов: %d, объём: %s' % (
                                    len(todo), humanSize(bytesTotal)))
        totals = journal['totals']
        index = 0
        for row in todo:
            index += 1
            if progress:
                progress.checkCancelled()
            row = dict(row)
            before = row.get('size') or 0
            totals['bytesBefore'] += before
            entry = s.journalReady(journal, row)
            name = row.get('name') or row.get('hash')
            if progress:
                progress.phaseFile(name)
                progress.setMessage('Конвертация %d из %d: %s — %s' % (
                    index, len(todo), name, row.get('reason')))
            try:
                s.convert(row, progress, journal)
            except (StatusCancelled,):
                raise
            except Exception as e:
                s.log.err("can't convert %s: %s" % (row.get('hash'), e))
                entry = journal['files'].setdefault(row['hash'], {})
                entry.update({'state': 'error', 'error': str(e),
                              'at': now()})
                journal['current'] = None
                s.logAdd(journal, "%s — ошибка: %s" % (name, e), 'error')
                s.journalSave(journal)
                totals['errors'] += 1
                if progress:
                    progress.step()
                continue
            after = entry.get('after') or 0
            totals['done'] += 1
            if entry.get('mode') == s.rules.REMUX:
                totals['remuxed'] += 1
            totals['bytesAfter'] += after
            journal['current'] = None
            s.logAdd(journal, s.convertLine(row, entry), 'ok')
            s.journalSave(journal)
            if progress:
                progress.phaseBytes(add=after)
                progress.step()
        journal['state'] = 'done'
        journal['finished'] = now()
        s.logAdd(journal, 'Готово: сконвертировано %d, ремукс %d, ошибок %d, '
                 'было %s, стало %s' % (
                     totals['done'] - totals['remuxed'], totals['remuxed'],
                     totals['errors'], humanSize(totals['bytesBefore']),
                     humanSize(totals['bytesAfter'])))
        s.journalSave(journal)
        if progress:
            progress.endPhase('done', text='Сконвертировано: %d, ошибок: %d' % (
                totals['done'], totals['errors']))
            progress.setMessage(
                'Конвертация завершена: файлов %d, было %s, стало %s, '
                'ошибок %d' % (totals['done'],
                               humanSize(totals['bytesBefore']),
                               humanSize(totals['bytesAfter']),
                               totals['errors']))
        return {'files': totals['done'],
                'converted': totals['done'] - totals['remuxed'],
                'remuxed': totals['remuxed'],
                'errors': totals['errors'],
                'skipped': totals['skipped'],
                'bytesBefore': totals['bytesBefore'],
                'bytesAfter': totals['bytesAfter']}

    def convertLine(s, row, entry):
        """The log line of one converted file (todo6 2.7).

        Args:
            row (dict): the plan row of the file.
            entry (dict): its journal entry after the swap.
        Returns:
            str: «old-clip.avi — сконвертирован: avi/mjpeg -> mp4/h264,
            221.4 КБ -> 16.6 КБ, CRF 19, 1.8 с» (or the remux line).
        """
        settings = s.settings()
        name = entry.get('name') or row.get('name') or ''
        before = '%s/%s' % (entry.get('containerBefore') or '?',
                            entry.get('codecBefore') or '?')
        if entry.get('mode') == s.rules.REMUX:
            line = '%s — ремукс без потерь: %s -> mp4/h264' % (name, before)
        else:
            line = '%s — сконвертирован: %s -> mp4/h264, CRF %d' % (
                name, before, settings.get('crf', 19))
        line += ', %s -> %s, %s с' % (
            humanSize(entry.get('before') or 0),
            humanSize(entry.get('after') or 0),
            entry.get('seconds') or 0)
        if entry.get('links'):
            line += ', ссылок переведено: %d' % entry['links']
        return line

    def journalReady(s, journal, row):
        """The journal row of a file before the work starts.

        Args:
            journal (dict): the journal of the run.
            row (dict): the plan row of the file.
        Returns:
            dict: the entry of the file in the journal.
        """
        entry = journal['files'].setdefault(row['hash'], {})
        entry.update({'blob': row.get('blob'),
                      'name': row.get('name'),
                      'mode': row.get('mode'),
                      'before': row.get('size') or 0,
                      'containerBefore': row.get('container'),
                      'codecBefore': row.get('codec'),
                      'at': now()})
        if entry.get('state') in (None, 'error', 'waiting'):
            entry['state'] = 'working'
            entry['error'] = None
        return entry

    def convert(s, row, progress, journal):
        """Converts one file and swaps the blob (10.1, steps 1-8).

        Args:
            row (dict): the plan row of the file.
            progress (StatusProgress or None): the progress of the task.
            journal (dict): the journal of the run.
        Returns:
            dict: the journal entry of the file.
        """
        hash = row['hash']
        blobName = row['blob']
        meta = s.blobs.meta(hash, kind='video')
        entry = journal['files'].setdefault(hash, {})
        started = time.time()
        # 10.2: an earlier run may have stopped after the new blob was
        # installed: the journal knows its hash and the work goes on
        resumed = s.resumeSwap(row, meta, entry, progress, journal)
        if resumed is not None:
            return resumed
        tmpPath = s.tmpPath(hash)
        try:
            s.transcode(row, meta, tmpPath, progress, journal, entry)
            block = s.verify(tmpPath, row)
            newHash, newBlobName = s.install(tmpPath, hash)
            entry.update({'state': 'installed', 'newHash': newHash,
                          'newBlob': newBlobName,
                          'containerAfter': block.get('container'),
                          'codecAfter': block.get('codec'),
                          'durationAfter': block.get('duration')})
            s.journalSave(journal)
            s.finishSwap(row, meta, entry, block, journal)
            entry['seconds'] = round(time.time() - started, 1)
            return entry
        finally:
            try:
                if os.path.isfile(tmpPath):
                    os.remove(tmpPath)
            except OSError:
                pass

    def resumeSwap(s, row, meta, entry, progress, journal):
        """Carries on an interrupted swap from the journal (10.2, 10.3).

        Args:
            row (dict): the plan row of the converted file.
            meta (dict): the metadata of the old blob.
            entry (dict): its journal entry.
            progress (StatusProgress or None): the progress of the task.
            journal (dict): the journal of the run.
        Returns:
            dict or None: the journal entry when the swap was finished
                here, None when the file has to be converted again.
        """
        newHash = entry.get('newHash')
        newBlob = entry.get('newBlob')
        if not newHash or not newBlob or not entry.get('state'):
            return None
        if entry.get('state') in ('done', 'remuxed', 'error'):
            return None
        newPath = s.blobs.blobPath(newBlob, kind='video')
        if not os.path.isfile(newPath):
            return None
        entry['state'] = 'installed'
        s.logAdd(journal, '%s — продолжаю подмену после обрыва' %
                 (entry.get('name') or row['hash']))
        block = s.blobs.videoMeta.fromFile(newPath)
        s.finishSwap(row, meta, entry, block, journal)
        return entry

    def transcode(s, row, meta, tmpPath, progress, journal, entry):
        """Runs ffmpeg over one file (10.1 Ш1).

        Args:
            row (dict): the plan row: hash, blob, name, mode, size.
            meta (dict): the metadata of the source blob.
            tmpPath (str): where ffmpeg writes the result (.part file).
            progress (StatusProgress or None): the progress of the task.
            journal (dict): the journal of the run.
            entry (dict): the journal entry of the file.
        Returns:
            None: the method writes the temporary file.
        """
        settings = s.settings()
        srcPath = s.blobs.blobPath(row['blob'], kind='video')
        if not os.path.isfile(srcPath):
            raise VideoConvertError("the video file %s is gone" %
                                    row.get('blob'))
        free = s.blobs.freeSpace()
        reserve = s.blobs.reserve()
        if free is not None and reserve and free < reserve:
            raise VideoConvertError(
                "not enough free disk space: free %s, reserve %s" % (
                    humanSize(free), humanSize(reserve)))
        try:
            os.makedirs(s.convertDir(), exist_ok=True)
        except OSError as e:
            raise VideoConvertError("can't make %s: %s" % (
                s.convertDir(), e))
        mode = row.get('mode')
        args = ['-v', 'error', '-nostdin', '-y', '-i', srcPath]
        # 10.1: the tags of the source go into the new file too, and the
        # date of the recording (the conversion writes a file without
        # it: the site would lose the date of the video)
        args += ['-map_metadata', '0']
        created = s.creationTime(meta)
        if created:
            args += ['-metadata', 'creation_time=%s' % created]
        if mode == s.rules.REMUX:
            args += ['-map', '0:v:0', '-map', '0:a:0?', '-c', 'copy',
                     '-movflags', '+faststart']
        else:
            args += ['-map', '0:v:0', '-map', '0:a:0?',
                     '-c:v', 'libx264', '-preset', settings['preset'],
                     '-crf', str(settings['crf']), '-pix_fmt', 'yuv420p',
                     '-profile:v', 'high']
            if s.rules.audioCopied(meta):
                args += ['-c:a', 'copy']
            else:
                args += ['-c:a', 'aac', '-b:a', '%dk' % settings['audioKbps']]
            args += ['-movflags', '+faststart']
        # the temporary file ends with .part: the format is named
        # explicitly, ffmpeg cannot guess it from the name (10.1 Ш1)
        args += ['-f', 'mp4', '-progress', 'pipe:1', '-nostats', tmpPath]
        s.runFfmpeg(args, row, progress, journal, entry, settings)
        if not os.path.isfile(tmpPath) or os.path.getsize(tmpPath) <= 0:
            raise VideoConvertError("ffmpeg made no file for %s" %
                                    row.get('name'))

    def ffmpegCommand(s, args, settings):
        """The command line of ffmpeg with the nice priority (2.6).

        Args:
            args (list): the arguments of ffmpeg.
            settings (dict): the settings of the conversion.
        Returns:
            list: the command to run: nice -n N ffmpeg ...
        """
        cmd = [s.ffmpegPath()] + list(args)
        if os.name == 'posix' and shutil.which('nice'):
            cmd = ['nice', '-n', str(settings.get('nice', 19))] + cmd
        return cmd

    def runFfmpeg(s, args, row, progress, journal, entry, settings):
        """Runs ffmpeg and follows its progress (10.1 Ш1, 2.7).

        Args:
            args (list): the arguments of ffmpeg.
            row (dict): the plan row of the file (name, duration, size).
            progress (StatusProgress or None): the progress of the task:
                every line of ffmpeg is a cancel point.
            journal (dict): the journal of the run.
            entry (dict): the journal entry of the file.
            settings (dict): the settings of the conversion.
        Returns:
            None: the method runs ffmpeg to its end.
        Raises:
            StatusCancelled: the user stopped the task (ffmpeg is killed).
            VideoConvertError: ffmpeg answered with an error.
        """
        cmd = s.ffmpegCommand(args, settings)
        started = time.time()
        tail = []
        lastWrite = 0.0
        current = {'hash': row['hash'], 'name': row.get('name'),
                   'path': row.get('path') or row.get('blob'),
                   'percent': 0, 'speed': 0, 'elapsed': 0,
                   'mode': row.get('mode'),
                   'from': row.get('container'), 'codecFrom': row.get('codec'),
                   'sizeBefore': row.get('size') or 0}
        journal['current'] = current
        duration = float(row.get('duration') or 0)
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT,
                                    universal_newlines=True, bufsize=1)
        except OSError as e:
            raise VideoConvertError("can't run ffmpeg: %s" % e)
        cancelled = False
        try:
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                if not line.startswith(('out_time', 'speed=', 'progress=')):
                    tail.append(line)
                    if len(tail) > 20:
                        del tail[:len(tail) - 20]
                match = s.TIME_RE.match(line)
                if match and duration > 0:
                    seconds = int(match.group(1)) / 1000000.0
                    percent = max(0, min(99, int(seconds * 100 / duration)))
                    current['percent'] = percent
                match = s.SPEED_RE.match(line)
                if match:
                    try:
                        current['speed'] = float(match.group(1))
                    except ValueError:
                        pass
                current['elapsed'] = int(time.time() - started)
                if progress:
                    progress.checkCancelled()
                    if duration <= 0 or current['percent'] == 0:
                        continue
                    progress.phasePercent(current['percent'])
                moment = time.time()
                if moment - lastWrite >= s.JOURNAL_WRITE:
                    lastWrite = moment
                    entry['percent'] = current['percent']
                    s.journalSave(journal)
        except StatusCancelled:
            cancelled = True
            raise
        finally:
            if cancelled:
                try:
                    proc.kill()
                except OSError:
                    pass
                try:
                    proc.wait(timeout=10)
                except Exception:
                    pass
                journal['current'] = None
            code = proc.wait()
        if code != 0:
            text = ' '.join(tail[-3:]) if tail else 'код %d' % code
            raise VideoConvertError("ffmpeg failed: %s" % text[:300])
        entry['percent'] = 99

    def verify(s, tmpPath, row):
        """Checks the result of ffmpeg before it is put into the storage.

        Args:
            tmpPath (str): the temporary file made by ffmpeg.
            row (dict): the plan row of the source file.
        Returns:
            dict: the video block of the new file.
        Raises:
            VideoConvertError: the file is empty, is not H.264/MP4, its
                duration differs from the source or it is suspiciously
                small.
        """
        if not os.path.isfile(tmpPath):
            raise VideoConvertError("the converted file is absent")
        size = os.path.getsize(tmpPath)
        if size <= 0:
            raise VideoConvertError("the converted file is empty")
        block = s.blobs.videoMeta.fromFile(tmpPath)
        container = (block.get('container') or '').lower()
        codec = (block.get('codec') or '').lower()
        if container != 'mp4':
            raise VideoConvertError(
                "the result is %s, not mp4" % (container or 'unknown'))
        if codec != 'h264':
            raise VideoConvertError(
                "the result is %s, not h264" % (codec or 'unknown'))
        source = float(row.get('duration') or 0)
        result = float(block.get('duration') or 0)
        if source > 0 and result > 0 and \
                abs(result - source) > s.DURATION_SLACK:
            raise VideoConvertError(
                "the duration differs: %.1f s -> %.1f s" % (source, result))
        before = int(row.get('size') or 0)
        if before > 0 and size < max(1, int(before *
                                            s.MIN_RESULT_RATIO)):
            raise VideoConvertError(
                "the result is too small: %s -> %s" % (
                    humanSize(before), humanSize(size)))
        return block

    def install(s, tmpPath, oldHash):
        """Puts the new file into blob_video/ under its own hash (Ш3).

        Args:
            tmpPath (str): the verified temporary file.
            oldHash (str): the hash of the source blob (for the log).
        Returns:
            tuple: (str, str): the hash and the blob name of the new
                blob ("<hash>.mp4").
        """
        with open(tmpPath, 'rb') as f:
            hasher = hashlib.sha256()
            while True:
                chunk = f.read(1024 * 1024)
                if not chunk:
                    break
                hasher.update(chunk)
        newHash = hasher.hexdigest()
        newBlobName = "%s.mp4" % newHash
        target = s.blobs.blobPath(newBlobName, kind='video')
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with s.albums.lock:
            if not os.path.isfile(target):
                try:
                    with open(tmpPath, 'rb') as f:
                        os.fsync(f.fileno())
                except OSError:
                    pass
                os.replace(tmpPath, target)
            s.blobs.physicalVideo[newHash] = newBlobName
            s.blobs.metaCacheClear()
            s.albums._snapshots.clear()
        s.log.info("video convert: %s -> %s" % (oldHash[:12],
                                                newHash[:12]))
        return newHash, newBlobName

    def finishSwap(s, row, meta, entry, block, journal):
        """Ш4-Ш8: links, metadata, caches, the map and the original.

        Every step is written into the journal as soon as it is over: a
        crash in the middle of the swap leaves a journal that tells the
        next run where to carry on (10.2, 10.3).

        Args:
            row (dict): the plan row of the source file.
            meta (dict): the metadata of the source blob.
            entry (dict): the journal entry of the file.
            block (dict): the video block of the new file.
            journal (dict): the journal of the run.
        Returns:
            None: the method changes the storage.
        """
        oldHash = row['hash']
        newHash = entry['newHash']
        newBlobName = entry['newBlob']
        moved = s.relink(oldHash, newBlobName)
        entry['state'] = 'relinked'
        entry['links'] = moved
        s.journalSave(journal)
        s.metaMove(oldHash, newHash, newBlobName, meta, block)
        entry['state'] = 'meta'
        s.journalSave(journal)
        s.cachesMove(oldHash, newHash)
        entry['state'] = 'cached'
        s.rebuildMaps()
        s.retire(oldHash, row.get('blob'), newHash)
        entry['state'] = ('remuxed' if row.get('mode') == s.rules.REMUX
                          else 'done')
        entry['after'] = s.blobSize(newBlobName)
        entry['containerAfter'] = block.get('container')
        entry['codecAfter'] = block.get('codec')
        s.journalSave(journal)

    def blobSize(s, blobName):
        """The size of a blob file on the disk.

        Args:
            blobName (str): the name of the blob file ("<hash>.mp4").
        Returns:
            int: the size in bytes, 0 when the file is absent.
        """
        try:
            return os.path.getsize(s.blobs.blobPath(blobName, kind='video'))
        except OSError:
            return 0

    def relink(s, oldHash, newBlobName):
        """Moves every link of every album onto the new blob (Ш4).

        The folders come from the link map (blob -> folders): every
        symlink is replaced atomically (Album.Link.replace), so no
        moment exists when an album points at a missing file.

        Args:
            oldHash (str): the hash of the source blob.
            newBlobName (str): the blob name of the new file.
        Returns:
            int: how many links were moved.
        """
        moved = 0
        folders = s.albums.linkMap().get(oldHash) or []
        with s.albums.lock:
            for item in folders:
                if not isinstance(item, dict):
                    continue
                path = item.get('path') or ''
                linkName = item.get('linkName') or ''
                album = s.albums.albums.get(path)
                if album is None or not linkName:
                    continue
                if not s.albums._replaceSymlink(album, linkName,
                                                newBlobName):
                    continue
                album.links[linkName] = newBlobName
                moved += 1
            s.blobs.metaCacheClear()
            s.albums._snapshots.clear()
        return moved

    def metaMove(s, oldHash, newHash, newBlobName, meta, block):
        """Moves the metadata of the old blob onto the new one (Ш5).

        Args:
            oldHash (str): the hash of the source blob.
            newHash (str): the hash of the new blob.
            newBlobName (str): the blob name of the new file.
            meta (dict): the metadata of the source blob.
            block (dict): the video block of the new file.
        Returns:
            dict: the metadata of the new blob.
        """
        data = dict(meta or {})
        size = s.blobSize(newBlobName)
        data['kind'] = 'video'
        data['mime'] = 'video/mp4'
        data['size'] = size
        data['convertedFrom'] = oldHash
        data['convertedAt'] = now()
        s._index = None
        data['codec'] = block.get('codec')
        data['duration'] = block.get('duration')
        data['width'] = block.get('width') or data.get('width')
        data['height'] = block.get('height') or data.get('height')
        data['unknownContainer'] = False
        # 10.1: the date of the recording, the camera and the other
        # fields of the source describe the video, not the file: the
        # probe of the new file knows nothing about them
        oldBlock = meta.get('video') if isinstance(meta, dict) else None
        data['video'] = s.carryVideoFields(block, oldBlock)
        # 10.1 Ш6: the poster of the old blob is the poster of the new
        # one (the picture of the middle frame does not change)
        if s.copyPoster(oldHash, newHash):
            data['poster'] = "%s.jpg" % newHash
        else:
            data['poster'] = None
        data['updated'] = now()
        with s.blobs.lock:
            s.blobs.saveMeta(newHash, data, kind='video', touch=False)
        return data

    def carryVideoFields(s, block, oldBlock):
        """Keeps the fields of the recording in the block of the new file.

        The video block of the source describes the recording: the date
        and the moment it was made (dateRecorded, dateRecordedRaw,
        tzOffset), the camera, the software, the title, the comment, the
        author and the coordinates. The probe of the converted file
        knows none of that, so the fields of the source are copied into
        the block of the new file (the technical fields - codec, sizes,
        fps, audio - stay those of the new file) (10.1).

        Args:
            block (dict): the video block read from the new file.
            oldBlock (dict): the video block of the source file.
        Returns:
            dict: the block of the new file with the fields of the
                source that it does not have itself.
        """
        result = dict(block or {})
        if not isinstance(oldBlock, dict):
            return result
        for name in AlbumsVideoConvert.AUTHOR_FIELDS:
            value = oldBlock.get(name)
            if value in (None, '', [], {}):
                continue
            if result.get(name) in (None, '', [], {}):
                result[name] = value
        return result

    def creationTime(s, meta):
        """The moment of the recording as the UTC time of the file.

        ffmpeg writes the date into the mp4 (creation_time) when it is
        told; without it the date of the video is only in our JSON. The
        date comes from the video block of the source:
        dateRecordedRaw (UTC, from the container), or dateRecorded (the
        local time of the site) with tzOffset.

        Args:
            meta (dict): the metadata of the source blob.
        Returns:
            str: "2026-12-29T10:00:00Z", or "" when the date is unknown.
        """
        video = meta.get('video') if isinstance(meta, dict) else None
        if not isinstance(video, dict):
            return ''
        raw = str(video.get('dateRecordedRaw') or '').strip()
        match = AlbumsVideoConvert.ISO_RE.match(raw)
        if match:
            groups = match.groups()
            local = '%s-%s-%sT%s:%s:%s' % groups[:6]
            try:
                ts = calendar.timegm(
                    time.strptime(local, '%Y-%m-%dT%H:%M:%S'))
            except (ValueError, OverflowError):
                return ''
            zone = groups[6]
            if zone and zone != 'Z':
                digits = zone[1:].replace(':', '')
                if len(digits) == 4 and digits.isdigit():
                    minutes = int(digits[:2]) * 60 + int(digits[2:])
                    if zone[0] == '-':
                        minutes = -minutes
                    ts -= minutes * 60
            try:
                return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(ts))
            except (ValueError, OverflowError):
                return ''
        # only the local time of the site is known: the offset of the
        # camera tells the UTC time
        local = str(video.get('dateRecorded') or '').strip()
        match = AlbumsVideoConvert.ISO_RE.match(local)
        if not match:
            return ''
        groups = match.groups()
        try:
            ts = calendar.timegm(time.strptime(
                '%s-%s-%sT%s:%s:%s' % groups[:6], '%Y-%m-%dT%H:%M:%S'))
            offset = int(video.get('tzOffset') or 0)
            return time.strftime('%Y-%m-%dT%H:%M:%SZ',
                                 time.gmtime(ts - offset * 60))
        except (ValueError, OverflowError, TypeError):
            return ''

    def originalMeta(s, oldHash):
        """The metadata of a converted original kept in .cache.

        retire() moves the metadata of the converted file into
        .cache/video-originals/<hash>.json; it is what tells the date
        and the camera of the video afterwards (10.1 Ш8).

        Args:
            oldHash (str): the hash of the original blob.
        Returns:
            dict: the metadata of the original, {} when it is not kept.
        """
        path = "%s/%s.json" % (s.originalsDir(), oldHash)
        try:
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def restoreMeta(s, progress=None):
        """Gives the recording fields back to the converted videos.

        The conversions of the first version wrote only the video block
        of the new file: the date of the recording, the camera and the
        other fields of the source were lost. The metadata of every
        original is kept for videoConvertKeepDays days in
        .cache/video-originals/, so the missing fields are taken from
        there at every actualization until the original is gone.

        Args:
            progress (StatusProgress or None): the progress of the
                running task (a cancel point between the files).
        Returns:
            int: how many converted blobs got their fields back.
        """
        index = s.convertedIndex()
        if not index:
            return 0
        restored = 0
        for oldHash, newBlob in list(index.items()):
            if progress:
                progress.checkCancelled()
            newHash = newBlob.split('.')[0]
            meta = s.blobs.meta(newHash, kind='video')
            if not isinstance(meta, dict) or not meta:
                continue
            block = meta.get('video')
            if not isinstance(block, dict):
                block = {}
            oldBlock = s.originalMeta(oldHash).get('video')
            merged = s.carryVideoFields(block, oldBlock)
            if merged == block:
                continue
            meta = dict(meta)
            meta['video'] = merged
            if merged.get('dateRecorded') and not meta.get('dateRecorded'):
                meta['dateRecorded'] = merged.get('dateRecorded')
            with s.blobs.lock:
                s.blobs.saveMeta(newHash, meta, kind='video', touch=False)
            restored += 1
        if restored:
            s.log.info("video convert: the recording fields are back for "
                       "%d converted videos" % restored)
        return restored

    def copyPoster(s, oldHash, newHash):
        """Copies the poster of the old blob to the new hash (Ш6).

        Args:
            oldHash (str): the hash of the source blob.
            newHash (str): the hash of the new blob.
        Returns:
            bool: True when the poster was copied.
        """
        src = s.blobs.posterPath(oldHash)
        dst = s.blobs.posterPath(newHash)
        if not os.path.isfile(src):
            return False
        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copyfile(src, dst)
            return os.path.isfile(dst)
        except OSError as e:
            s.log.err("can't copy the poster %s: %s" % (dst, e))
            return False

    def cachesMove(s, oldHash, newHash):
        """Drops the derived files of the old blob (Ш6).

        Args:
            oldHash (str): the hash of the source blob.
            newHash (str): the hash of the new blob.
        Returns:
            None: the method removes the files.
        """
        for path in (s.blobs.posterPath(oldHash),
                     s.blobs.thumbPath(oldHash),
                     s.blobs.previewPath(oldHash)):
            try:
                if os.path.isfile(path):
                    os.remove(path)
            except OSError as e:
                s.log.err("can't remove the cache file %s: %s" % (path, e))

    def rebuildMaps(s):
        """Rebuilds the link map and the tree snapshot (Ш7).

        Returns:
            None: the method writes the derived files.
        """
        try:
            s.albums.saveLinkMap()
        except Exception as e:
            s.log.err("can't rebuild the link map: %s" % e)
        try:
            s.albums.saveTree()
        except Exception as e:
            s.log.err("can't rebuild tree.json: %s" % e)

    def retire(s, oldHash, oldBlobName, newHash=''):
        """Moves the original blob into the originals cache (Ш8).

        Args:
            oldHash (str): the hash of the source blob.
            oldBlobName (str): the blob name of the source file.
            newHash (str): the hash of the new blob (its links are in
                place by now; 10.1 Ш8 runs only after that).
        Returns:
            str or None: the path of the kept original, None when the
                file was absent.
        """
        if not oldBlobName:
            return None
        src = s.blobs.blobPath(oldBlobName, kind='video')
        if not os.path.isfile(src):
            return None
        try:
            os.makedirs(s.originalsDir(), exist_ok=True)
        except OSError as e:
            s.log.err("can't make %s: %s" % (s.originalsDir(), e))
            return None
        dst = "%s/%s" % (s.originalsDir(), oldBlobName)
        with s.albums.lock:
            try:
                os.replace(src, dst)
            except OSError:
                # another file system: copy, sync, remove the source
                try:
                    shutil.copyfile(src, dst)
                    with open(dst, 'rb') as f:
                        os.fsync(f.fileno())
                    os.remove(src)
                except OSError as e:
                    s.log.err("can't keep the original %s: %s" % (dst, e))
                    return None
            # 10.1 Ш8: the metadata of the original goes with it
            metaPath = s.blobs.metaPath(oldHash, 'video')
            if os.path.isfile(metaPath):
                try:
                    os.replace(metaPath,
                               "%s/%s.json" % (s.originalsDir(), oldHash))
                except OSError as e:
                    s.log.err("can't keep the metadata %s: %s" % (
                        metaPath, e))
            s.blobs.physicalVideo.pop(oldHash, None)
            s.blobs.metaCacheClear()
            s.albums._snapshots.clear()
        return dst

    # ----- the known originals: the same old file does not come twice (29.12) -----

    def convertedIndex(s, rebuild=False):
        """The map «hash of an old file -> the blob it was converted into».

        29.12: the metadata of a converted blob keeps convertedFrom (10.1
        Ш5), so the storage recognises the file it came from long after
        the original in .cache/video-originals has been removed (30
        days). The map is what keeps the same old video from coming
        back: a copy of the folder with the old AVI, sent by the client
        of a synchronization or uploaded again, is not stored as a
        second blob - it becomes a link to the converted MP4. The map is
        built once from the metadata of the video blobs (the metadata
        cache makes it cheap) and is dropped when a conversion writes a
        new convertedFrom.

        Args:
            rebuild (bool): read the metadata of all video blobs again.
        Returns:
            dict: the hash of the source file -> the blob name of the
                converted file ("<hash>.mp4").
        """
        if s._index is not None and not rebuild:
            return s._index
        index = {}
        try:
            hashes = list(s.blobs.physicalVideo.keys())
        except Exception:
            hashes = []
        for hash in hashes:
            try:
                meta = s.blobs.meta(hash, kind='video')
            except Exception:
                continue
            old = meta.get('convertedFrom')
            if not old:
                continue
            blobName = s.blobs.physicalVideo.get(hash) or ("%s.mp4" % hash)
            index[str(old)] = blobName
        s._index = index
        return index

    def convertedFor(s, hash):
        """The blob a file has already been converted into (29.12).

        Args:
            hash (str): the sha256 hash of a file (the content).
        Returns:
            str or None: the blob name of the converted video, None
                when the hash is not a known converted original (or the
                converted blob is gone).
        """
        if not hash:
            return None
        blobName = s.convertedIndex().get(str(hash))
        if not blobName:
            return None
        if not os.path.isfile(s.blobs.blobPath(blobName, kind='video')):
            return None
        return blobName

    def dedup(s, progress=None):
        """Maps old-format originals that arrived again onto the MP4 (29.12).

        A folder copied in from the client of a synchronization (or a
        file dropped into albums/ by hand) brings the OLD AVI that was
        already converted here: its hash is in convertedIndex(), and the
        converted MP4 is in blob_video/. Rather than keeping two blobs
        of the same video (or converting it once more), every link of
        the old file is moved onto the converted blob and the old file
        goes to .cache/video-originals/ — exactly what a fresh
        conversion would do.

        Args:
            progress (StatusProgress or None): the progress of the
                running task (a cancel point between the files).
        Returns:
            int: how many old files were mapped onto their converted
                blobs.
        """
        s.restoreMeta(progress)
        index = s.convertedIndex(rebuild=True)
        if not index:
            return 0
        moved = 0
        for oldHash, newBlob in list(index.items()):
            if progress:
                progress.checkCancelled()
            oldBlob = s.blobs.physicalVideo.get(oldHash)
            if not oldBlob or oldBlob == newBlob:
                continue
            newHash = newBlob.split('.')[0]
            if not os.path.isfile(s.blobs.blobPath(newBlob, kind='video')):
                continue
            count = s.relinkTo(oldHash, oldBlob, newBlob)
            s.retire(oldHash, oldBlob, newHash)
            s.cachesMove(oldHash, newHash)
            moved += 1
            s.log.info("video convert: %s (%s) is the converted original "
                       "of %s, links moved: %d" % (
                           oldBlob, oldHash[:12], newBlob, count))
            if progress:
                progress.setMessage(
                    "Известный оригинал видео заменён сконвертированным: %s"
                    % oldBlob)
        if moved:
            s.rebuildMaps()
            s.albums._snapshots.clear()
        return moved

    def relinkTo(s, oldHash, oldBlob, newBlobName):
        """Moves every link of the old blob name onto the new one.

        Unlike relink() (that one reads the link map of a fresh
        conversion) this one walks the albums themselves: it is called
        from the actualization, where the link map may be a step behind.

        Args:
            oldHash (str): the hash of the old blob (for the log only).
            oldBlob (str): the blob file name of the old file
                ("<hash>.avi"); a link that points at it is the link of
                the old file.
            newBlobName (str): the blob name of the converted file.
        Returns:
            int: how many links were moved.
        """
        moved = 0
        with s.albums.lock:
            for album in list(s.albums.albums.values()):
                for linkName in list(album.links.keys()):
                    blobName = album.links.get(linkName) or ''
                    if blobName != oldBlob:
                        continue
                    if not s.albums._replaceSymlink(album, linkName,
                                                    newBlobName):
                        continue
                    album.links[linkName] = newBlobName
                    moved += 1
            s.blobs.metaCacheClear()
        return moved

    # ----- the housekeeping (2.5, 10.2) -----

    def cleanupTmp(s, maxAge=3600):
        """Removes the leftovers of the interrupted conversions (10.2).

        Args:
            maxAge (int): the age of a temporary file in seconds; files
                of a running task are untouched (the process id in the
                name is not ours and the file is fresh).
        Returns:
            int: how many files were removed.
        """
        directory = s.convertDir()
        if not os.path.isdir(directory):
            return 0
        removed = 0
        moment = time.time()
        try:
            names = os.listdir(directory)
        except OSError:
            return 0
        for name in names:
            if not name.endswith('.part'):
                continue
            path = "%s/%s" % (directory, name)
            try:
                if moment - os.path.getmtime(path) < maxAge:
                    continue
                os.remove(path)
                removed += 1
            except OSError:
                continue
        return removed

    def cleanupOriginals(s):
        """Removes the originals older than videoConvertKeepDays (2.5).

        Returns:
            int: how many originals were removed.
        """
        days = int(s.settings().get('keepDays') or 0)
        if days <= 0:
            return 0
        directory = s.originalsDir()
        if not os.path.isdir(directory):
            return 0
        removed = 0
        limit = time.time() - days * 86400
        try:
            names = os.listdir(directory)
        except OSError:
            return 0
        for name in names:
            path = "%s/%s" % (directory, name)
            try:
                if os.path.getmtime(path) >= limit:
                    continue
                os.remove(path)
                removed += 1
            except OSError:
                continue
        if removed:
            s.log.info("video convert: %d old originals removed" % removed)
        return removed

    # ----- console helpers (19.3) -----

    def show(s):
        """Prints the state of the conversion (the console helper).

        Returns:
            dict: the state block (the same as the status page gets).
        """
        state = s.state()
        print("videoConvert: enabled=%s available=%s running=%s state=%s" % (
            state['enabled'], state['available'], state['running'],
            state['state']))
        totals = state['totals']
        print("  files: %d, done: %d, remuxed: %d, errors: %d, skipped: %d" % (
            totals['files'], totals['done'], totals['remuxed'],
            totals['errors'], totals['skipped']))
        print("  size: %s -> %s" % (humanSize(totals['bytesBefore']),
                                    humanSize(totals['bytesAfter'])))
        if state.get('current'):
            print("  now: %s (%d%%)" % (state['current'].get('name'),
                                        state['current'].get('percent', 0)))
        return state

    def list(s):
        """The plan of the conversion (the console helper).

        Returns:
            list: the plan rows with their decisions (mode, reason).
        """
        rows = s.plan()
        for row in rows:
            print("  %-12s %s (%s) — %s" % (
                row['mode'], row['name'], humanSize(row['size']),
                row['reason']))
        return rows

    def convertHash(s, hash, progress=None):
        """Converts one blob by its hash (the console helper).

        Args:
            hash (str): the hash of the video blob.
            progress (StatusProgress or None): the progress of a task,
                None when the call is made from the console.
        Returns:
            dict: the journal entry of the file.
        """
        row = s.decision(hash)
        if row['mode'] == s.rules.SKIP:
            raise VideoConvertError("the video %s needs no conversion: %s" %
                                    (hash, row['reason']))
        if not s.ffmpegPath():
            raise VideoConvertError("ffmpeg is not found in PATH")
        journal = s.journalLoad()
        if not journal or journal.get('state') != 'running':
            journal = s.journalNew([row], 1, row.get('size') or 0)
        s.journalReady(journal, row)
        s.convert(row, progress, journal)
        journal['state'] = 'done'
        journal['finished'] = now()
        s.journalSave(journal)
        return journal['files'].get(hash) or {}

    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())


from Albums_Video_Convert_Rules import AlbumsVideoConvertRules
AlbumsVideoConvert.Rules = AlbumsVideoConvertRules
