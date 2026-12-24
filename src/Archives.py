import os
import re
import time
import json
import shutil
import secrets
import zipfile
import threading
import datetime
from Exceptions import *
from common import *
from Task import Task


class Archives():
    # Manager of export archives (section 14 of todo3). Every archive is
    # packed by its own Task into archivesDir as <id>.zip, its state and
    # progress are kept in <id>.json next to it.
    ID_RE = re.compile(r'^[0-9a-f]{32}$')
    KIND_NAMES = {'photos': 'фото', 'videos': 'видео'}
    ERROR_TTL = 600

    def __init__(s, pa):
        s.pa = pa
        s.conf = pa.conf
        s.log = pa.log
        s.lock = threading.RLock()
        s.cleanerTask = None
        s.cleanExpired()
        s.startCleaner()

    # ----- paths and settings -----

    def dirPath(s):
        return s.pa.albums.archivesDirPath()

    def metaPath(s, id):
        return "%s/%s.json" % (s.dirPath(), id)

    def zipPath(s, id):
        return "%s/%s.zip" % (s.dirPath(), id)

    def lifetime(s):
        return confInt(s.conf.photoalbum, 'archiveLifetime', 86400)

    def perUserLimit(s):
        return confInt(s.conf.photoalbum, 'maxArchivesPerUser', 2)

    def shareMaxSize(s):
        return confInt(s.conf.photoalbum, 'shareArchiveMaxSize',
                       1073741824)

    def shareLimit(s):
        return confInt(s.conf.photoalbum, 'shareArchivesLimit', 3)

    def startCleaner(s):
        if s.cleanerTask is not None:
            return
        def clean():
            try:
                s.cleanExpired()
            except Exception as e:
                s.log.err("archives cleaner error: %s" % e)
        try:
            s.cleanerTask = Task.setPeriodic('archives_clean', 600000,
                                             clean)
        except Exception as e:
            s.log.info("can't start archives cleaner: %s" % e)

    # ----- state files -----

    def _readMeta(s, id):
        path = s.metaPath(id)
        if not os.path.isfile(path):
            return None
        try:
            data = json.loads(fileGetContent(path))
        except (FileError, json.JSONDecodeError, ValueError):
            return None
        if not isinstance(data, dict):
            return None
        return data

    def _writeMeta(s, id, state):
        with s.lock:
            try:
                os.makedirs(s.dirPath(), exist_ok=True)
                content = json.dumps(state, indent=4, ensure_ascii=False)
                filePutAtomic(s.metaPath(id), content)
            except Exception as e:
                s.log.err("can't write archive state %s: %s" % (id, e))

    def _listIds(s):
        try:
            names = os.listdir(s.dirPath())
        except OSError:
            return []
        ids = []
        for name in names:
            if not name.endswith('.json'):
                continue
            id = name[:-5]
            if Archives.ID_RE.match(id):
                ids.append(id)
        return ids

    def _publicState(s, state):
        row = dict(state)
        id = row.get('id')
        if row.get('source') == 'share' and row.get('shareToken'):
            row['downloadUrl'] = '/api/share/%s/archive/%s/download' % (
                row['shareToken'], id)
        elif id:
            row['downloadUrl'] = '/api/archive/%s/download' % id
        expires = row.get('expires')
        if expires:
            row['expiresIn'] = max(int(expires - now()), 0)
        else:
            row['expiresIn'] = None
        return row

    def list(s, access=None):
        # 13.3.1: all archives of the server, newest first
        s.cleanExpired()
        rows = []
        for id in s._listIds():
            state = s._readMeta(id)
            if not state:
                continue
            row = s._publicState(state)
            user = None
            if access is not None:
                user = getattr(access, 'user', None)
                isAdmin = access.isAdmin()
                row['canDownload'] = bool(
                    row.get('state') == 'ready' and
                    (isAdmin or row.get('userId') ==
                     (user.id() if user else None)))
                row['canDelete'] = bool(isAdmin or row.get('userId') ==
                                        (user.id() if user else None))
                row['canCancel'] = bool(row.get('state') == 'building' and
                                        row['canDelete'])
            else:
                row['canDownload'] = row.get('state') == 'ready'
                row['canDelete'] = True
                row['canCancel'] = row.get('state') == 'building'
            rows.append(row)
        rows.sort(key=lambda r: r.get('created') or 0, reverse=True)
        return rows

    def get(s, id):
        id = str(id or '')
        if not Archives.ID_RE.match(id):
            raise ArchiveNotFound("archive is not found",
                                  code='archiveNotFound')
        state = s._readMeta(id)
        if not state:
            raise ArchiveNotFound("archive is not found",
                                  code='archiveNotFound')
        return state

    def getForShare(s, token, id):
        state = s.get(id)
        if state.get('shareToken') != token:
            raise ArchiveNotFound("archive is not found",
                                  code='archiveNotFound')
        return state

    # ----- creating -----

    def archiveName(s, rootName, kind):
        date = datetime.datetime.now().strftime('%Y%m%d')
        suffix = 'videos' if kind == 'videos' else 'photos'
        return "%s-%s-%s.zip" % (rootName or 'photo_album', suffix, date)

    def create(s, kind, path='', subfolders=True, user=None, access=None,
               source='user', shareToken=None, relPath=''):
        # 14.6.2: creates the state and starts a Task, returns the state
        if kind not in ('photos', 'videos'):
            raise ArchiveError("invalid archive kind: %s" % kind,
                               code='badRequest')
        albums = s.pa.albums
        mediaKind = 'video' if kind == 'videos' else 'photo'
        if source == 'share':
            tree = albums.shareMediaTree(shareToken, mediaKind, relPath,
                                         subfolders)
            subfolders = bool(subfolders and
                              albums.folderByShareToken(
                                  shareToken).shareSubfolders())
            access = None
        else:
            tree = albums.mediaTree(mediaKind, path, subfolders, access)
        totalFiles = 0
        totalBytes = 0
        for item in tree['dirs']:
            for file in item['files']:
                totalFiles += 1
                totalBytes += file['size']
        if source == 'share' and totalBytes > s.shareMaxSize():
            raise Archives.TooLarge(
                "share archive max size is %s (need %s)" % (
                    humanSize(s.shareMaxSize()), humanSize(totalBytes)))
        blobs = albums.blobs
        if totalFiles:
            free = blobs.freeSpace()
            reserve = blobs.reserve()
            if free is not None and free - totalBytes < reserve:
                raise UploadError(
                    "not enough free disk space: need %s, "
                    "free %s, reserve %s" % (
                        humanSize(totalBytes), humanSize(free),
                        humanSize(reserve)),
                    code='noFreeSpace')
        s.cleanExpired()
        if source != 'share':
            # 14.2: a folder has only one photo archive and one video
            # archive: a ready or building one is returned as it is
            userId = user.id() if user else None
            folderPath = tree.get('path', '')
            for oldId in s._listIds():
                old = s._readMeta(oldId)
                if not old or old.get('source') == 'share':
                    continue
                if (old.get('userId') == userId and
                        old.get('path') == folderPath and
                        old.get('kind') == kind and
                        old.get('state') in ('ready', 'building')):
                    return s._publicState(old)
        s._checkLimits(user, source, shareToken)
        id = secrets.token_hex(16)
        userId = user.id() if user else None
        state = {'id': id, 'state': 'building', 'kind': kind,
                 'path': tree.get('path', ''),
                 'subfolders': bool(subfolders),
                 'source': source, 'shareToken': shareToken,
                 'userId': userId,
                 'userLogin': user.login() if user else '',
                 'userName': user.name() if user else '',
                 'rootName': tree.get('rootName') or 'photo_album',
                 'name': s.archiveName(tree.get('rootName'), kind),
                 'fileName': s.archiveName(tree.get('rootName'), kind),
                 'created': now(), 'finished': None, 'expires': None,
                 'size': 0, 'current': 0, 'total': totalFiles,
                 'bytesDone': 0, 'bytesTotal': totalBytes,
                 'percent': 0, 'files': 0, 'skipped': 0,
                 'message': 'Сборка архива...', 'error': None}
        s._writeMeta(id, state)
        if totalFiles == 0:
            state.update({'state': 'ready', 'finished': now(),
                          'expires': now() + s.lifetime(),
                          'percent': 100, 'message': 'Архив пуст'})
            zf = zipfile.ZipFile(s.zipPath(id), 'w', zipfile.ZIP_STORED)
            zf.close()
            state['size'] = os.path.getsize(s.zipPath(id))
            s._writeMeta(id, state)
            return s._publicState(state)
        try:
            task = Task('archive_%s' % id,
                        lambda: s._build(id, tree, kind))
            task.start()
        except Exception as e:
            s.log.err("can't start archive task %s: %s" % (id, e))
            state.update({'state': 'error', 'finished': now(),
                          'error': str(e),
                          'message': 'Не удалось запустить сборку'})
            s._writeMeta(id, state)
            raise ArchiveError("can't start the archive build: %s" % e,
                               code='archiveError')
        return s._publicState(state)

    def _checkLimits(s, user, source, shareToken):
        # 14.6.1.3 / 20.5.4
        rows = []
        for id in s._listIds():
            state = s._readMeta(id)
            if state:
                rows.append(state)
        if source == 'share':
            building = [r for r in rows
                        if r.get('shareToken') == shareToken and
                        r.get('state') == 'building']
            if building:
                raise ArchiveError(
                    "an archive by this link is already building, try "
                    "later", code='archiveBusy')
            same = [r for r in rows
                    if r.get('shareToken') == shareToken]
            same.sort(key=lambda r: r.get('created') or 0)
            while len(same) >= s.shareLimit():
                old = same.pop(0)
                s.removeFile(old.get('id'))
            return
        userId = user.id() if user else None
        building = [r for r in rows
                    if r.get('userId') == userId and
                    r.get('state') == 'building']
        if len(building) >= s.perUserLimit():
            raise ArchiveError(
                "%d archive(s) are already building, wait for them" % (
                    len(building)), code='archiveBusy')

    class TooLarge(ArchiveError):
        def __init__(s, message=''):
            super().__init__(message, code='tooLarge')

    # ----- building -----

    def _zipDirName(s, rootName, rel):
        rel = s._safeRel(rel)
        if not rel:
            return rootName
        return "%s/%s" % (rootName, rel)

    def _safeRel(s, rel):
        parts = []
        for part in str(rel or '').split('/'):
            part = s._safeName(part)
            if part:
                parts.append(part)
        return '/'.join(parts)

    @staticmethod
    def _safeName(name):
        name = str(name or '')
        name = name.replace('/', '_').replace('\\', '_')
        name = ''.join(ch for ch in name
                       if ord(ch) >= 32 and ord(ch) != 127)
        name = name.strip().strip('.')
        if name in ('.', '..'):
            name = ''
        return name[:200]

    def _progress(s, id, state, done, bytesTotal, filesDone, skipped):
        state['bytesDone'] = done
        state['current'] = filesDone
        if bytesTotal:
            state['percent'] = min(int(done * 100 / bytesTotal), 99)
        state['message'] = 'Сборка архива: %d%%' % state['percent']
        state['skipped'] = skipped
        s._writeMeta(id, state)

    def _build(s, id, tree, kind):
        state = s._readMeta(id) or {'id': id}
        tmpPath = "%s.tmp" % s.zipPath(id)
        zf = None
        lastWrite = 0
        skipped = 0
        done = 0
        filesDone = 0
        rootName = tree.get('rootName') or 'photo_album'
        dirs = tree.get('dirs') or []
        bytesTotal = int(state.get('bytesTotal') or 0)
        try:
            zf = zipfile.ZipFile(tmpPath, 'w', zipfile.ZIP_STORED)
            for item in dirs:
                if item['files']:
                    continue
                name = s._zipDirName(rootName, item.get('rel'))
                info = zipfile.ZipInfo(name + '/',
                                       date_time=time.localtime()[:6])
                info.external_attr = 0o40755 << 16
                zf.writestr(info, b'')
            for item in dirs:
                dirName = s._zipDirName(rootName, item.get('rel'))
                for file in item['files']:
                    Task.sleep(0)
                    fileName = s._safeName(file['name'])
                    if not fileName:
                        skipped += 1
                        continue
                    arcName = ("%s/%s" % (dirName, fileName) if dirName
                               else fileName)
                    try:
                        stamp = time.localtime(
                            os.path.getmtime(file['path']))[:6]
                    except OSError:
                        skipped += 1
                        continue
                    info = zipfile.ZipInfo(arcName, date_time=stamp)
                    info.compress_type = zipfile.ZIP_STORED
                    info.external_attr = 0o644 << 16
                    try:
                        size = os.path.getsize(file['path'])
                    except OSError:
                        size = 0
                    force = size > 2147483647
                    try:
                        with open(file['path'], 'rb') as src:
                            with zf.open(info, 'w', force_zip64=True) as dst:
                                while True:
                                    Task.sleep(0)
                                    chunk = src.read(1048576)
                                    if not chunk:
                                        break
                                    dst.write(chunk)
                                    done += len(chunk)
                                    stampNow = time.time()
                                    if stampNow - lastWrite >= 0.2:
                                        lastWrite = stampNow
                                        s._progress(id, state, done,
                                                    bytesTotal, filesDone,
                                                    skipped)
                    except Task.StopException:
                        raise
                    except Exception as e:
                        # 22.7.3: a broken file is skipped, the archive
                        # is still built
                        s.log.err("archive %s: can't add %s: %s" % (
                            id, file['path'], e))
                        skipped += 1
                        continue
                    filesDone += 1
                    s._progress(id, state, done, bytesTotal, filesDone,
                                skipped)
            zf.close()
            zf = None
            os.replace(tmpPath, s.zipPath(id))
            state['files'] = filesDone
            state['skipped'] = skipped
            state['bytesDone'] = done
            state['current'] = filesDone
            state['state'] = 'ready'
            state['finished'] = now()
            state['expires'] = now() + s.lifetime()
            state['percent'] = 100
            state['message'] = 'Готово'
            try:
                state['size'] = os.path.getsize(s.zipPath(id))
            except OSError:
                state['size'] = 0
            s._writeMeta(id, state)
        except Task.StopException:
            s._closeZip(zf)
            s._removeFile(tmpPath)
            s._removeFile(s.zipPath(id))
            state['state'] = 'cancelled'
            state['finished'] = now()
            state['message'] = 'Архив отменён'
            s._writeMeta(id, state)
            raise
        except Exception as e:
            s._closeZip(zf)
            s._removeFile(tmpPath)
            s.log.err("archive %s error: %s" % (id, e))
            state['state'] = 'error'
            state['finished'] = now()
            state['error'] = str(e)
            state['message'] = 'Ошибка сборки архива'
            s._writeMeta(id, state)

    @staticmethod
    def _closeZip(zf):
        if zf is None:
            return
        try:
            zf.close()
        except Exception:
            pass

    @staticmethod
    def _removeFile(path):
        try:
            if path and os.path.isfile(path):
                os.remove(path)
        except OSError:
            pass

    # ----- deleting and cancelling -----

    def removeFile(s, id):
        if not id or not Archives.ID_RE.match(str(id)):
            return
        s._removeFile(s.zipPath(id))
        s._removeFile("%s.tmp" % s.zipPath(id))
        s._removeFile(s.metaPath(id))

    def _checkAccess(s, state, user, isAdmin):
        userId = user.id() if user else None
        if isAdmin:
            return
        if state.get('userId') is None or state.get('userId') == userId:
            return
        raise ArchiveError("access to the archive is denied", code='accessDenied')

    def delete(s, id, user=None, isAdmin=False):
        state = s.get(id)
        s._checkAccess(state, user, isAdmin)
        if state.get('state') == 'building':
            s.cancel(id, user=user, isAdmin=isAdmin)
        s.removeFile(id)
        return state

    def cancel(s, id, user=None, isAdmin=False):
        state = s.get(id)
        s._checkAccess(state, user, isAdmin)
        if state.get('state') != 'building':
            return state
        task = Task.taskByName('archive_%s' % id)
        if task:
            task.stop()
        return state

    def cleanExpired(s):
        # 14.8.2: expired archives and old errors are removed
        removed = []
        for id in s._listIds():
            state = s._readMeta(id)
            if not state:
                s.removeFile(id)
                continue
            st = state.get('state')
            if st == 'ready':
                expires = state.get('expires') or 0
                if not expires or now() >= expires:
                    s.removeFile(id)
                    removed.append(id)
            elif st in ('error', 'cancelled'):
                finished = state.get('finished') or state.get('created') or 0
                if now() - finished > Archives.ERROR_TTL:
                    s.removeFile(id)
                    removed.append(id)
            elif st == 'building':
                if not Task.taskByName('archive_%s' % id):
                    # a task died with the previous server run (22.6.3)
                    state['state'] = 'error'
                    state['finished'] = now()
                    state['error'] = 'сборка прервана'
                    state['message'] = 'Сборка прервана'
                    s._writeMeta(id, state)
        # zip files without state file
        try:
            names = os.listdir(s.dirPath())
        except OSError:
            names = []
        for name in names:
            if not name.endswith('.zip'):
                continue
            id = name[:-4]
            if not Archives.ID_RE.match(id):
                continue
            if not os.path.isfile(s.metaPath(id)):
                s._removeFile("%s/%s" % (s.dirPath(), name))
        return removed

    def removeByShareToken(s, token):
        # 20.5.5: closing the share removes its archives
        token = str(token or '')
        if not token:
            return 0
        removed = 0
        for id in s._listIds():
            state = s._readMeta(id)
            if not state:
                continue
            if state.get('shareToken') != token:
                continue
            if state.get('state') == 'building':
                task = Task.taskByName('archive_%s' % id)
                if task:
                    task.stop()
            s.removeFile(id)
            removed += 1
        return removed

    def activeBuilding(s, shareToken=None, userId=None):
        rows = []
        for id in s._listIds():
            state = s._readMeta(id)
            if not state or state.get('state') != 'building':
                continue
            if (shareToken is not None and
                    state.get('shareToken') == shareToken):
                rows.append(state)
            elif userId is not None and state.get('userId') == userId:
                rows.append(state)
        return rows
