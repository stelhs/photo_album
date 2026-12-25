import os
import re
import hmac
import shutil
import uuid
import json
import datetime
import threading
import urllib.parse
from Exceptions import *
from common import *


class Albums():
    # Filesystem-first photo storage. storage/albums is the folder tree
    # (slug directory names + symlinks to blobs), storage/blob is a flat
    # directory of physical photos named by content hash. All in-memory
    # structures are derived from the filesystem by actualize().

    TRANSLIT = {
        'а': 'a', 'б': 'b', 'в': 'v', 'г': 'g', 'д': 'd', 'е': 'e',
        'ё': 'e', 'ж': 'zh', 'з': 'z', 'и': 'i', 'й': 'y', 'к': 'k',
        'л': 'l', 'м': 'm', 'н': 'n', 'о': 'o', 'п': 'p', 'р': 'r',
        'с': 's', 'т': 't', 'у': 'u', 'ф': 'f', 'х': 'h', 'ц': 'c',
        'ч': 'ch', 'ш': 'sh', 'щ': 'sch', 'ъ': '', 'ы': 'y', 'ь': '',
        'э': 'e', 'ю': 'yu', 'я': 'ya',
        'і': 'i', 'ї': 'yi', 'є': 'ye', 'ґ': 'g', 'ў': 'u',
    }

    def __init__(s, pa):
        s.pa = pa
        s.conf = pa.conf
        s.log = pa.log
        s.lock = threading.RLock()
        s.folders = {}  # slug path -> Folder
        # 21.11: parent path -> folders, built on demand (see
        # childrenIndex): childFolders() is asked for every folder of a
        # list and walking the whole map each time is quadratic
        s._children = None
        s.warnings = []
        s.blobs = Albums.Blobs(s)
        s.tree = Albums.Tree(s)
        s.migration = s.migrateBlobDir()
        # read-only snapshots of the status page (summary, videos
        # top, shares): kept per access kind, see _snapshotCached()
        s._snapshots = {}
        s.ensureDirs()
        s.migrateLegacyPosters()
        s.cleanupTmp()
        # the startup actualization does not read exif/video metadata:
        # that is done in the background by the "Дозаполнение метаданных"
        # task (8.7), so the program starts at once
        s.actualize(meta=False)
        s.saveStatsSnapshot()

    # ----- paths -----

    def storageDir(s):
        return os.path.abspath(s.conf.photoalbum['storageDir'])

    def dirPath(s):
        # albums tree
        return "%s/albums" % s.storageDir()

    def _storageSubPath(s, key, default):
        # Relative paths are counted from storageDir, an absolute path is
        # allowed too and is reported to the log (4.2.3)
        value = confStr(s.conf.photoalbum, key, default) or default
        if os.path.isabs(value):
            absPath = os.path.abspath(value)
            if not absPath.startswith(s.storageDir() + os.sep):
                logged = getattr(s, '_loggedPaths', None)
                if logged is None:
                    logged = set()
                    s._loggedPaths = logged
                if key not in logged:
                    logged.add(key)
                    s.log.info("конфигурация %s вне storage: %s" % (
                        key, absPath))
            return absPath
        norm = os.path.normpath(value).lstrip('/')
        if norm == '..' or norm.startswith('../'):
            norm = default
        return "%s/%s" % (s.storageDir(), norm)

    def blobPhotoDirPath(s):
        return s._storageSubPath('photoBlobDir', 'blob_photo')

    def blobVideoDirPath(s):
        return s._storageSubPath('videoBlobDir', 'blob_video')

    def blobDirPath(s, kind='photo'):
        # 4.2.4: blobDirPath() without arguments is the photo directory
        if str(kind) == 'video':
            return s.blobVideoDirPath()
        return s.blobPhotoDirPath()

    def blobPath(s, hash, ext, kind='photo'):
        return "%s/%s.%s" % (s.blobDirPath(kind), hash, ext)

    def archivesDirPath(s):
        return s._storageSubPath('archivesDir', 'archives')

    def postersDirPath(s):
        # 4.7: video posters are the same temporary cache as thumbs:
        # the directory may be removed, posters are recreated
        return "%s/posters" % s.cacheDirPath()

    def legacyBlobDirPath(s):
        return "%s/blob" % s.storageDir()

    def tmpDirPath(s):
        return "%s/.tmp" % s.storageDir()

    def cacheDirPath(s):
        return "%s/.cache" % s.storageDir()

    def thumbsDirPath(s):
        return "%s/thumbs" % s.cacheDirPath()

    def conflictsDirPath(s):
        return "%s/conflicts" % s.cacheDirPath()

    def quarantineDirPath(s):
        return "%s/quarantine" % s.cacheDirPath()

    def linkMapPath(s):
        return "%s/linkmap.json" % s.cacheDirPath()

    def statsPath(s):
        return "%s/stats.json" % s.cacheDirPath()

    def treeFilePath(s):
        return "%s/tree.json" % s.storageDir()

    def ensureDirs(s):
        paths = [s.dirPath(), s.blobPhotoDirPath(), s.blobVideoDirPath(),
                 s.archivesDirPath(), s.tmpDirPath(),
                 s.thumbsDirPath(), s.conflictsDirPath(),
                 s.quarantineDirPath()]
        for path in paths:
            os.makedirs(path, exist_ok=True)

    @staticmethod
    def writeJson(path, data):
        content = json.dumps(data, indent=4, ensure_ascii=False)
        filePutAtomic(path, content)

    def _readJson(s, path, renameBroken=True):
        if not os.path.isfile(path):
            return None
        try:
            return json.loads(fileGetContent(path))
        except (FileError, json.JSONDecodeError, ValueError) as e:
            s.log.err("json %s is broken: %s" % (path, e))
            if renameBroken:
                try:
                    os.replace(path, "%s.broken.%d" % (path, now()))
                except OSError:
                    pass
            return None

    # ----- storage migration and temporary files -----

    def migrateBlobDir(s):
        # 4.5: automatic blob/ -> blob_photo/ migration, idempotent
        legacy = s.legacyBlobDirPath()
        target = s.blobPhotoDirPath()
        result = {'blobFiles': 0, 'refs': 0, 'from': legacy, 'to': target,
                  'performed': False}
        if not os.path.isdir(legacy):
            return result
        moved = 0
        if not os.path.exists(target):
            try:
                os.makedirs(os.path.dirname(target), exist_ok=True)
                os.rename(legacy, target)
                moved = len([n for n in os.listdir(target)
                             if not n.endswith('.json')])
            except OSError as e:
                s.log.info("can't rename %s -> %s: %s" % (
                    legacy, target, e))
                os.makedirs(target, exist_ok=True)
                moved = s._moveLegacyFiles(legacy, target)
        else:
            moved = s._moveLegacyFiles(legacy, target)
        try:
            if os.path.isdir(legacy) and not os.listdir(legacy):
                os.rmdir(legacy)
        except OSError as e:
            s.log.info("can't remove legacy dir %s: %s" % (legacy, e))
        if moved:
            s.log.info("migrated %d blob files: %s -> %s" % (
                moved, legacy, target))
        result['blobFiles'] = moved
        result['performed'] = True
        return result

    def legacyPostersDirPath(s):
        # before posters were moved to .cache/posters they lived in
        # storage/posters (4.7)
        return "%s/posters" % s.storageDir()

    def migrateLegacyPosters(s):
        # 4.7: the legacy storage/posters directory is moved to
        # .cache/posters (idempotent, without calling ffmpeg)
        legacy = s.legacyPostersDirPath()
        target = s.postersDirPath()
        if not os.path.isdir(legacy):
            return 0
        try:
            os.makedirs(target, exist_ok=True)
        except OSError as e:
            s.log.err("can't create posters dir %s: %s" % (target, e))
            return 0
        moved = 0
        try:
            names = sorted(os.listdir(legacy))
        except OSError:
            return 0
        for name in names:
            src = "%s/%s" % (legacy, name)
            dest = "%s/%s" % (target, name)
            if not os.path.isfile(src) or os.path.exists(dest):
                continue
            try:
                os.replace(src, dest)
                moved += 1
            except OSError as e:
                s.log.err("can't move poster %s: %s" % (src, e))
        # the legacy directory is removed when nothing is left in it
        try:
            if os.path.isdir(legacy) and not os.listdir(legacy):
                os.rmdir(legacy)
        except OSError as e:
            s.log.info("can't remove legacy dir %s: %s" % (legacy, e))
        if moved:
            s.log.info("migrated %d posters: %s -> %s" % (
                moved, legacy, target))
        return moved

    def _moveLegacyFiles(s, legacy, target):
        moved = 0
        try:
            names = sorted(os.listdir(legacy))
        except OSError:
            return 0
        for name in names:
            src = "%s/%s" % (legacy, name)
            dest = "%s/%s" % (target, name)
            try:
                if not os.path.isfile(src) or os.path.islink(src):
                    continue
            except OSError:
                continue
            if os.path.exists(dest):
                # duplicate: blob_photo/ copy is kept (4.5.2)
                try:
                    os.remove(src)
                except OSError as e:
                    s.log.info("can't remove duplicate %s: %s" % (src, e))
                continue
            try:
                shutil.move(src, dest)
                moved += 1
            except Exception as e:
                s.log.err("can't move %s -> %s: %s" % (src, dest, e))
        return moved

    def cleanupTmp(s, maxAge=0):
        # 22.6.1: temporary upload files are removed on start and
        # during actualization (only stale ones there)
        directory = s.tmpDirPath()
        removed = 0
        if not os.path.isdir(directory):
            return 0
        border = now() - maxAge
        try:
            entries = list(os.scandir(directory))
        except OSError:
            return 0
        for entry in entries:
            try:
                if not entry.is_file(follow_symlinks=False):
                    continue
                if maxAge and entry.stat().st_mtime > border:
                    continue
                os.remove(entry.path)
                removed += 1
            except OSError as e:
                s.log.info("can't remove tmp %s: %s" % (entry.path, e))
        return removed

    # ----- naming helpers -----

    @staticmethod
    def normalizeTags(tags):
        if tags is None:
            return []
        if isinstance(tags, str):
            tags = tags.replace(',', ' ').split()
        result = []
        for tag in tags:
            tag = str(tag).strip()
            if tag and tag not in result:
                result.append(tag)
        return result

    @staticmethod
    def tokenize(text):
        text = str(text).lower()
        return set(re.findall(r'[0-9a-zA-Zа-яёА-ЯЁ_\-]+', text))

    @staticmethod
    def transliterate(text):
        out = []
        for ch in str(text):
            low = ch.lower()
            tr = Albums.TRANSLIT.get(low)
            if tr is None:
                out.append(ch)
                continue
            if ch.isupper() and tr:
                tr = tr[0].upper() + tr[1:]
            out.append(tr)
        return ''.join(out)

    @staticmethod
    def titleToDirName(title):
        name = Albums.transliterate(title).strip().lower()
        name = re.sub(r'[^a-z0-9_\-]+', '-', name)
        name = re.sub(r'-+', '-', name).strip('-_')
        if not name:
            name = 'album'
        return name[:64]

    @staticmethod
    def defaultTitle():
        return datetime.datetime.now().strftime('%d.%m.%Y %H:%M')

    @staticmethod
    def cleanLinkName(name):
        name = str(name).replace('\\', '/')
        name = os.path.basename(name)
        name = ''.join(ch for ch in name
                       if ch != '/' and ord(ch) >= 32 and ord(ch) != 127)
        name = name.strip()
        return name or 'photo'

    @staticmethod
    def uniqueLinkName(name, existing):
        if name not in existing:
            return name
        base, ext = os.path.splitext(name)
        n = 2
        while True:
            candidate = "%s~%d%s" % (base, n, ext)
            if candidate not in existing:
                return candidate
            n += 1

    class Warning(str):
        # 17.10: one actualize warning: the text stays a string (log,
        # status.json, tests) and the absolute path of the file or the
        # folder it is about goes with it, so the status page can show
        # the path with a copy button
        def __new__(cls, text, path=None):
            item = str.__new__(cls, str(text))
            item.path = path or ''
            return item

    @staticmethod
    def warn(warnings, text, path=None):
        item = Albums.Warning(text, path)
        warnings.append(item)
        return item

    def uniqueDirName(s, parentAbs, title, excludeDirName=None):
        baseName = Albums.titleToDirName(title)
        dirName = baseName
        n = 2
        while (dirName != excludeDirName and
                os.path.exists("%s/%s" % (parentAbs, dirName))):
            dirName = "%s-%d" % (baseName, n)
            n += 1
        return dirName

    def uniqueTitle(s, title, parentPath=''):
        if not s.folderByName(parentPath, title):
            return title
        n = 2
        while s.folderByName(parentPath, "%s (%d)" % (title, n)):
            n += 1
        return "%s (%d)" % (title, n)

    def normalizePath(s, path):
        path = str(path or '').strip()
        parts = [p for p in path.split('/') if p and p != '.']
        if any(p == '..' for p in parts):
            raise FolderNotFound("wrong folder path: %s" % path)
        return '/'.join(parts)

    def folderByPath(s, path):
        path = s.normalizePath(path)
        with s.lock:
            folder = s.folders.get(path)
        if not folder:
            raise FolderNotFound("folder '%s' is not found" % path)
        return folder

    def folderByName(s, parentPath, name):
        parentPath = s.normalizePath(parentPath)
        for folder in s.childrenIndex().get(parentPath, []):
            if folder.name() == name:
                return folder
        return None

    def foldersTouched(s):
        # 21.11: the folder map has changed; the children index is built
        # again on the next childFolders()
        s._children = None

    def childrenIndex(s):
        index = s._children
        if index is not None:
            return index
        index = {}
        # list() of the folder map is atomic, so the status page does
        # not wait for Albums.lock while actualization is running
        for folder in list(s.folders.values()):
            index.setdefault(folder.parentPath(), []).append(folder)
        s._children = index
        return index

    def rootFolders(s):
        rows = list(s.childrenIndex().get('', []))
        rows.sort(key=lambda f: f.name().lower())
        return rows

    def childFolders(s, path):
        path = s.normalizePath(path)
        rows = list(s.childrenIndex().get(path, []))
        rows.sort(key=lambda f: f.name().lower())
        return rows

    def displayPath(s, path):
        path = s.normalizePath(path)
        names = []
        if path:
            parts = path.split('/')
            for i in range(len(parts)):
                subPath = '/'.join(parts[:i + 1])
                folder = s.folders.get(subPath)
                names.append(folder.name() if folder else parts[i])
        return ' / '.join(names)

    def accessFor(s, access):
        # access=None means full access (internal code, console, tests)
        if access is None:
            return Albums.Access(s, None)
        return access

    def _snapshotKey(s, key, access=None, extra=None):
        cacheKey = ''
        if access is not None:
            try:
                cacheKey = access.cacheKey()
            except Exception:
                cacheKey = ''
        return (key, cacheKey, extra)

    def _snapshotCached(s, key, access=None, extra=None):
        return s._snapshots.get(s._snapshotKey(key, access, extra))

    def _snapshotStore(s, key, value, access=None, extra=None):
        s._snapshots[s._snapshotKey(key, access, extra)] = value

    def _snapshotLock(s):
        # Long tasks (actualization) hold Albums.lock for seconds or
        # minutes; the status page polls /api/status every couple of
        # seconds and must not hang. When the lock is busy the caller
        # returns the last known snapshot instead.
        return s.lock.acquire(blocking=False)

    def breadcrumbs(s, folder):
        # Path segments from the root to the folder: name and slug path.
        rows = []
        parts = folder.path().split('/') if folder.path() else []
        for i in range(len(parts)):
            subPath = '/'.join(parts[:i + 1])
            row = s.folders.get(subPath)
            rows.append({'name': row.name() if row else parts[i],
                         'path': subPath})
        return rows

    def folderCover(s, folder, access):
        # 8.5: first visible photo; if there is no visible photo in the
        # folder, the cover of the first visible subfolder (by name),
        # recursively to the first visible photo.
        for kind in ('photo', 'video'):
            for linkName in sorted(folder.links.keys()):
                blobName = folder.links.get(linkName) or ''
                if s.blobs.kindOfBlob(blobName) != kind:
                    continue
                if access.photoVisible(folder, linkName):
                    return s.photoDict(folder, linkName)['thumb']
        for child in s.childFolders(folder.path()):
            if access.visible(child):
                cover = s.folderCover(child, access)
                if cover:
                    return cover
        return None

    def posterUrl(s, hash):
        # 8.4: the poster is a derived file in .cache/posters: the
        # metadata of a video synced from a client says "poster", but
        # the cache is not synchronised and a server without ffmpeg
        # cannot make one - then there is no poster to show
        if not os.path.isfile(s.blobs.posterPath(hash)):
            return None
        return '/api/poster/%s' % hash

    def shareLifetime(s):
        try:
            value = int(s.conf.photoalbum.get('shareLifetime', 86400))
        except (TypeError, ValueError):
            value = 86400
        return value

    def shareActive(s, folder):
        # 18.1: legacy shareToken without shareExpired is expired;
        # shareExpired == 0 means "without time limit" (12.1)
        if not folder.shareToken():
            return False
        expired = folder.shareExpired()
        if expired is None:
            return False
        if expired == 0:
            return True
        return now() < expired

    def repathSubtree(s, oldPath, newPath):
        # Move folder objects of a subtree to new paths after directory move.
        with s.lock:
            moved = []
            for path in list(s.folders.keys()):
                if path == oldPath or path.startswith(oldPath + '/'):
                    moved.append(path)
            moved.sort(key=lambda p: len(p))
            for path in moved:
                folder = s.folders.pop(path)
                s.foldersTouched()
                suffix = path[len(oldPath):]
                folder.setPath(newPath + suffix)
                s.folders[newPath + suffix] = folder
                s.foldersTouched()


    # ----- actualization (scan and self-repair) -----

    def _countAlbumEntries(s):
        # Pre-count of the actualize work for the progress bar: the
        # number of folders and of entries (links and files) under
        # albums/, metadata.json is skipped like in _scanDir()
        folders = 0
        entries = 0
        for root, dirs, files in os.walk(s.dirPath()):
            folders += 1
            for name in files:
                if (name == 'metadata.json' or
                        name.startswith('metadata.json.conflict')):
                    continue
                entries += 1
        return folders, entries

    def actualize(s, progress=None, meta=True):
        # Scan albums/, import real image files into blob/, validate
        # links, create/normalize folder metadata, resolve photo metadata
        # conflicts, remove orphaned blobs, rebuild tree.json.
        # The progress bar covers the whole run: one step per folder,
        # per entry of albums/ and per blob plus six final phases.
        warnings = []
        s.metaStats = {'total': 0, 'read': 0, 'errors': 0, 'warnings': 0}
        with s.lock:
            s.ensureDirs()
            s._keepHashes = {'photo': set(), 'video': set()}
            if progress:
                progress.reset()
                progress.setMessage("Подготовка: подсчёт файлов")
            s.blobs.scanPhysical('photo')
            s.blobs.scanPhysical('video')
            blobsCount = (len(s.blobs.physical) +
                          len(s.blobs.physicalVideo))
            foldersTotal, entriesTotal = s._countAlbumEntries()
            pendingMeta = s.blobs.countPendingMeta()
            total = (max(foldersTotal - 1, 0) + entriesTotal +
                     blobsCount + pendingMeta + 6)
            if progress:
                # one step per entry of albums/, per blob and per
                # metadata read, the root folder itself is not an entry,
                # plus six final phases
                progress.setTotal(total)
                progress.setCurrent(0)
                progress.setMessage(
                    "Сканирование albums: папок %d, файлов %d, "
                    "блобов %d" % (
                        max(foldersTotal - 1, 0), entriesTotal,
                        blobsCount))
            s._scanState = {'folders': 0, 'foldersTotal': foldersTotal,
                            'entries': 0, 'entriesTotal': entriesTotal}
            folders = {}
            try:
                s._scanDir(s.dirPath(), None, progress, warnings,
                           folders)
            finally:
                s._scanState = None
            s.folders = folders
            s.foldersTouched()
            if progress:
                progress.setMessage("Сверка метаданных блобов")
                progress.step()
            s.blobs.resolveConflicts(
                warnCb=lambda text, path=None: Albums.warn(
                    warnings, text, path))
            used = {'photo': set(), 'video': set()}
            for folder in folders.values():
                for blobName in folder.links.values():
                    kind = s.blobs.kindOfBlob(blobName)
                    used[kind].add(blobName.split('.')[0])
            # 22.11: blobs referenced even by broken symlinks are not
            # treated as orphans
            for kind in ('photo', 'video'):
                used[kind] |= s._keepHashes.get(kind, set())
            s.blobs.cleanupOrphans(
                used['photo'], used['video'],
                warnCb=lambda text, path=None: Albums.warn(
                    warnings, text, path),
                progress=progress)
            # 8.7: the exif/video blocks of the blobs that have
            # none are read here, one step per blob
            if meta:
                rows = s.blobs.pendingMeta()
                if progress and len(rows) != pendingMeta:
                    total += len(rows) - pendingMeta
                    progress.setTotal(total)
                s.metaStats = s.blobs.fillMeta(
                    progress=progress,
                    warnCb=lambda text, path=None: Albums.warn(
                        warnings, text, path))
            if progress:
                progress.setMessage("Пересчёт метаданных блобов")
                progress.step()
            s.blobs.recalcMetadataFile('photo')
            s.blobs.recalcMetadataFile('video')
            if progress:
                progress.setMessage("Сборка дерева папок")
                progress.step()
            s.tree.load()
            s.tree.rebuild(folders)
            if progress:
                progress.setMessage("Карта ссылок")
                progress.step()
            s.cleanupTmp(3600)
            s.saveLinkMap()
            if progress:
                progress.setMessage("Статистика хранилища")
                progress.step()
            s.saveStatsSnapshot()
            s.warnings = warnings
            for warning in warnings:
                s.log.info("actualize: %s" % warning)
            s.log.info("actualize: %d folders, %d blobs, %d warnings" % (
                       len(folders),
                       len(s.blobs.physical) + len(s.blobs.physicalVideo),
                       len(warnings)))
            if s.migration and s.migration.get('performed'):
                s.log.info("storage migration: %s" % s.migration)
            if progress:
                progress.setMessage(
                    "Актуализация завершена: папок %d, метаданные: "
                    "прочитано %d, не удалось %d, предупреждений %d" % (
                        len(folders), s.metaStats.get('read', 0),
                        s.metaStats.get('errors', 0), len(warnings)))
        return warnings

    def ensurePosters(s, progress=None):
        # 4.7: posters live in .cache/posters and are derived data:
        # when the directory is gone, they are recreated.
        # Calling ffmpeg for every video is heavy, so it is done
        # by the "Actualize" task.
        names = []
        for hash, blobName in sorted(s.blobs.physicalVideo.items()):
            names.append((hash, blobName))
        created = 0
        errors = 0
        total = len(names)
        s.blobs._probeTools()
        if progress:
            progress.setTotal(total)
            progress.setCurrent(0)
            progress.setMessage("Постеры видео: 0 из %d" % total)
        if not s.blobs.ffmpeg:
            # without ffmpeg no posters are made: this is not an error
            return {'total': total, 'created': 0, 'errors': 0,
                    'skipped': total}
        for i, (hash, blobName) in enumerate(names):
            if not os.path.isfile(s.blobs.posterPath(hash)):
                info = s.blobs._readJsonFile(
                    s.blobs.metaPath(hash, 'video'),
                    renameBroken=False) or {}
                try:
                    poster = s.blobs.ensurePoster(
                        hash, blobName, kind='video',
                        duration=info.get('duration'))
                except Exception as e:
                    s.log.err("can't make poster %s: %s" % (hash, e))
                    poster = None
                if poster:
                    created += 1
                else:
                    errors += 1
            if progress:
                progress.setCurrent(i + 1)
                if (i + 1) % 5 == 0 or i + 1 == total:
                    progress.setMessage("Постеры видео: %d из %d" % (
                        i + 1, total))
        return {'total': total, 'created': created, 'errors': errors,
                'skipped': 0}

    def _linkTargetBlobName(s, dirAbs, linkPath):
        # 4.3.3: a link belongs to the storage when its target is a blob
        # file with a valid name. The blob directory path may be
        # outdated (the old blob/ dir after the migration, or a folder
        # moved to another level): such links are repaired.
        try:
            target = os.readlink(linkPath)
        except OSError:
            return None
        if os.path.isabs(target):
            absTarget = os.path.normpath(target)
        else:
            absTarget = os.path.normpath(os.path.join(dirAbs, target))
        blobName = os.path.basename(absTarget)
        row = Albums.Blobs.BLOB_RE.match(blobName)
        if not row:
            return None
        exts = Albums.Blobs.IMAGE_EXTS | Albums.Blobs.VIDEO_EXTS
        if row.group(2) not in exts:
            return None
        kind = s.blobs.kindOfBlob(blobName)
        targetDir = os.path.dirname(absTarget)
        place = 'broken'
        if targetDir == os.path.normpath(s.blobDirPath(kind)):
            place = 'ok'
        elif targetDir == os.path.normpath(s.legacyBlobDirPath()):
            place = 'legacy'
        return {'blobName': blobName, 'kind': kind,
                'legacy': place == 'legacy', 'place': place,
                'target': target}


    def _createSymlink(s, folderAbs, linkName, blobName, warnings=None):
        linkPath = "%s/%s" % (folderAbs, linkName)
        if os.path.lexists(linkPath):
            if warnings is not None:
                Albums.warn(warnings, "файл %s уже существует" % linkPath,
                            linkPath)
            return False
        return s._replaceSymlink(folderAbs, linkName, blobName, warnings)

    def _replaceSymlink(s, folderAbs, linkName, blobName, warnings=None):
        # 22.4.1: the link is created atomically: a temporary symlink is
        # made and renamed over the final name
        linkPath = "%s/%s" % (folderAbs, linkName)
        kind = s.blobs.kindOfBlob(blobName)
        target = os.path.relpath(s.blobs.blobPath(blobName, kind=kind),
                                 folderAbs)
        tmpPath = "%s/.%s.link.%d_%d" % (folderAbs, linkName, os.getpid(),
                                         threading.get_ident())
        try:
            os.symlink(target, tmpPath)
            os.replace(tmpPath, linkPath)
        except OSError as e:
            try:
                if os.path.lexists(tmpPath):
                    os.remove(tmpPath)
            except OSError:
                pass
            if warnings is not None:
                Albums.warn(warnings, "can't create link %s: %s" % (
                    linkPath, e), linkPath)
            return False
        return True

    def _keepHash(s, kind, hash):
        # 22.11: blobs referenced even by broken symlinks are not
        # treated as orphans and are never removed
        keep = getattr(s, '_keepHashes', None)
        if keep is None:
            keep = {'photo': set(), 'video': set()}
            s._keepHashes = keep
        if kind in keep:
            keep[kind].add(hash)


    def _scanDir(s, currentAbs, parentNewRel, progress, warnings, folders):
        isRoot = parentNewRel is None
        if isRoot:
            parentNewRel = ''
        # 4.5.4: metadata is read and the folder is renamed before its
        # content is walked, so warnings show the final folder path
        meta = None
        # 6.1: the display name of the folder; the directory itself is
        # always a latin slug of it
        name = os.path.basename(currentAbs)
        if not isRoot:
            dirName = os.path.basename(currentAbs)
            metaPath = "%s/metadata.json" % currentAbs
            meta = s._readJson(metaPath)
            if not isinstance(meta, dict):
                meta = None
            if meta is not None and meta.get('name') is not None:
                name = str(meta.get('name'))
            name = name.strip() or dirName
            # a manual folder copied into albums/ may have no
            # metadata.json yet: it is renamed too, and the raw
            # directory name becomes the display name of the metadata
            # written below
            desired = Albums.titleToDirName(name)
            if desired != dirName:
                # the folder's own directory is not taken: otherwise a
                # slug with a -2 suffix would move to -3 on every run
                newName = s.uniqueDirName(os.path.dirname(currentAbs),
                                          name, excludeDirName=dirName)
                newAbs = "%s/%s" % (os.path.dirname(currentAbs), newName)
                try:
                    os.replace(currentAbs, newAbs)
                    currentAbs = newAbs
                    s.migration['renames'] = (
                        s.migration.get('renames', 0) + 1)
                except OSError as e:
                    Albums.warn(warnings, "не удалось переименовать папку "
                                "%s в %s: %s" % (dirName, newName, e),
                                currentAbs)
        newDirName = os.path.basename(currentAbs)
        if isRoot:
            newRel = ''
            relPath = '/'
        else:
            newRel = ("%s/%s" % (parentNewRel, newDirName)
                      if parentNewRel else newDirName)
            relPath = newRel
        state = getattr(s, '_scanState', None)
        if progress:
            if state:
                state['folders'] += 1
                progress.setMessage(
                    "Папки %d из %d · файлы %d из %d · /%s" % (
                        state['folders'], state['foldersTotal'],
                        state['entries'], state['entriesTotal'],
                        relPath))
            else:
                progress.setMessage("Сканирование /%s" % relPath)
        try:
            entries = sorted(os.scandir(currentAbs), key=lambda e: e.name)
        except OSError as e:
            Albums.warn(warnings, "не удалось прочитать папку /%s: %s" % (
                relPath, e), currentAbs)
            return
        links = {}
        subdirs = []
        for entry in entries:
            entryName = entry.name
            if entryName == 'metadata.json':
                continue
            path = "%s/%s" % (currentAbs, entryName)
            if entryName.startswith('metadata.json.conflict'):
                Albums.warn(warnings,
                            "конфликт метаданных папки /%s: %s "
                            "(требуется ручное решение)" % (
                                relPath, entryName), path)
                continue
            if entry.is_symlink():
                target = s._linkTargetBlobName(currentAbs, path)
                if target is None:
                    try:
                        rawTarget = os.readlink(path)
                    except OSError:
                        rawTarget = ''
                    Albums.warn(warnings,
                                "симлинк %s в папке /%s повреждён: "
                                "цель «%s» не является файлом блоба" % (
                                    entryName, relPath, rawTarget), path)
                    continue
                blobName = target['blobName']
                hash = blobName.split('.')[0]
                s._keepHash(target['kind'], hash)
                exists = s.blobs.exists(hash, kind=target['kind'])
                if target['place'] == 'ok':
                    if not exists:
                        Albums.warn(warnings,
                                    "симлинк %s в папке /%s: файл блоба "
                                    "%s отсутствует, ожидает "
                                    "синхронизации" % (
                                        entryName, relPath, blobName),
                                    path)
                elif exists:
                    # 4.5.3: the link points to an old place (blob/ or a
                    # directory of a wrong level) - relink it to the blob
                    if s._replaceSymlink(currentAbs, entryName, blobName,
                                         warnings):
                        s.migration['refs'] = (
                            s.migration.get('refs', 0) + 1)
                else:
                    Albums.warn(warnings,
                                "симлинк %s в папке /%s повреждён: файл "
                                "блоба %s не найден" % (
                                    entryName, relPath, blobName), path)
                    continue
                links[entryName] = blobName
            elif entry.is_dir(follow_symlinks=False):
                subdirs.append(entryName)
            elif entry.is_file(follow_symlinks=False):
                if s.blobs.isMediaFile(path):
                    if progress:
                        if state:
                            progress.setMessage(
                                "Импорт %s · файлы %d из %d" % (
                                    entryName, state['entries'],
                                    state['entriesTotal']))
                        else:
                            progress.setMessage("Импорт %s" % entryName)
                    result = s.blobs.importFile(
                        path, origName=entryName,
                        warnCb=lambda text, warnPath=None: Albums.warn(
                            warnings, text, warnPath or path),
                        checkLimit=True)
                    if result:
                        hash, blobName = result
                        linkName = Albums.uniqueLinkName(entryName, links)
                        if s._createSymlink(currentAbs, linkName, blobName,
                                            warnings):
                            links[linkName] = blobName
                    else:
                        Albums.warn(warnings,
                                    "не удалось импортировать файл %s "
                                    "в папке /%s" % (entryName, relPath),
                                    path)
                elif not entryName.startswith('.'):
                    Albums.warn(warnings,
                                "файл %s в папке /%s не является фото "
                                "или видео" % (entryName, relPath), path)
            if progress:
                progress.step()
                if state:
                    state['entries'] += 1

        if isRoot:
            for sub in subdirs:
                s._scanDir("%s/%s" % (currentAbs, sub), '', progress,
                           warnings, folders)
            return

        needMeta = False
        if meta is None:
            # a manual folder got minimal metadata: the display name is
            # the name of the directory it had on disk (6.1)
            meta = {'name': name, 'description': '', 'tags': [],
                    'shareToken': None, 'shareExpired': None,
                    'shareSubfolders': True}
            needMeta = True
        if needMeta:
            try:
                s.writeJson("%s/metadata.json" % currentAbs,
                            {'name': meta.get('name', newDirName),
                             'description': meta.get('description', ''),
                             'tags': Albums.normalizeTags(
                                 meta.get('tags', [])),
                             'shareToken': meta.get('shareToken'),
                             'shareExpired': meta.get('shareExpired'),
                             'shareSubfolders': meta.get(
                                 'shareSubfolders', True),
                             'createdBy': meta.get('createdBy'),
                             'privacy': meta.get('privacy', 'public')})
            except Exception as e:
                Albums.warn(warnings,
                            "не удалось записать metadata.json в /%s: %s" % (
                                relPath, e),
                            "%s/metadata.json" % currentAbs)
        folder = Albums.Folder(s, newRel, meta)
        folder.links = links
        folders[newRel] = folder
        # the folder itself was already counted as an entry of its parent
        for sub in subdirs:
            s._scanDir("%s/%s" % (currentAbs, sub), newRel, progress,
                       warnings, folders)

    # ----- folder operations -----

    def createFolder(s, parentPath, name, description='', tags=None,
                     createdBy=None):
        parentPath = s.normalizePath(parentPath)
        name = str(name or '').strip()
        if not name:
            raise AlbumError("folder name cannot be empty")
        with s.lock:
            parentAbs = s.dirPath()
            if parentPath:
                parentAbs = s.folderByPath(parentPath).absPath()
            dirName = s.uniqueDirName(parentAbs, name)
            folderAbs = "%s/%s" % (parentAbs, dirName)
            try:
                os.makedirs(folderAbs, exist_ok=False)
            except OSError as e:
                raise AlbumError("can't create folder %s: %s" % (
                                 folderAbs, e))
            path = "%s/%s" % (parentPath, dirName) if parentPath else dirName
            meta = {'name': name,
                    'description': str(description or '').strip(),
                    'tags': Albums.normalizeTags(tags),
                    'shareToken': None,
                    'shareExpired': None,
                    'shareSubfolders': True,
                    'createdBy': createdBy,
                    'privacy': 'public'}
            folder = Albums.Folder(s, path, meta)
            folder.links = {}
            folder.saveMeta()
            s.folders[path] = folder
            s.foldersTouched()
            s.tree.rebuild()
            return folder

    def createDateFolder(s, parentPath='', createdBy=None):
        parentPath = s.normalizePath(parentPath)
        with s.lock:
            title = s.uniqueTitle(Albums.defaultTitle(), parentPath)
            return s.createFolder(parentPath, title, createdBy=createdBy)

    def updateFolder(s, path, name=None, description=None, tags=None,
                     parentPath=None, privacy=None):
        # Update folder metadata and/or move the folder (whole directory
        # with all subfolders and links) into another parent folder.
        with s.lock:
            folder = s.folderByPath(path)
            oldPath = folder.path()
            oldParent = folder.parentPath()
            oldAbs = folder.absPath()
            newName = folder.name() if name is None else str(name).strip()
            if not newName:
                raise AlbumError("folder name cannot be empty")
            if description is not None:
                folder.setDescription(str(description).strip())
            if tags is not None:
                folder.setTags(tags)
            if privacy is not None:
                folder.setPrivacy(privacy)
            if parentPath is None:
                targetParent = oldParent
            else:
                targetParent = s.normalizePath(parentPath)
            if targetParent:
                if (targetParent == oldPath or
                        targetParent.startswith(oldPath + '/')):
                    raise AlbumError("can't move a folder into "
                                     "itself or its own subfolder")
                targetParentFolder = s.folderByPath(targetParent)
                targetParentAbs = targetParentFolder.absPath()
            else:
                targetParentAbs = s.dirPath()
            parentChanged = targetParent != oldParent
            if (not parentChanged and
                    Albums.titleToDirName(newName) == folder.dirName()):
                newAbs = oldAbs
            else:
                exclude = folder.dirName() if not parentChanged else None
                dirName = s.uniqueDirName(targetParentAbs, newName,
                                          excludeDirName=exclude)
                newAbs = "%s/%s" % (targetParentAbs, dirName)
                if newAbs != oldAbs:
                    try:
                        os.replace(oldAbs, newAbs)
                    except OSError as e:
                        raise AlbumError("can't move folder: %s" % e)
                    # blob links are relative: when the nesting level
                    # changes their target shifts - create them again
                    s._relinkTree(newAbs)
            folder.setName(newName)
            dirName = os.path.basename(newAbs)
            newPath = ("%s/%s" % (targetParent, dirName) if targetParent
                       else dirName)
            if newPath != oldPath:
                s.repathSubtree(oldPath, newPath)
            folder.saveMeta()
            s.tree.rebuild()
            return folder

    def _relinkTree(s, folderAbs):
        # 4.3.4: relink the folder and all its subfolders to their
        # blobs (after the folder was moved to another level)
        fixed = 0
        for root, dirs, files in os.walk(folderAbs):
            for name in files + dirs:
                path = "%s/%s" % (root, name)
                if not os.path.islink(path):
                    continue
                try:
                    target = os.readlink(path)
                except OSError:
                    continue
                blobName = os.path.basename(os.path.normpath(target))
                if not Albums.Blobs.BLOB_RE.match(blobName):
                    continue
                kind = s.blobs.kindOfBlob(blobName)
                if not s.blobs.exists(blobName.split('.')[0],
                                      kind=kind):
                    continue
                if s._replaceSymlink(root, name, blobName):
                    fixed += 1
        if fixed:
            s.log.info("relinked %d symlinks in %s" % (fixed, folderAbs))
        return fixed


    def deleteFolder(s, path):
        with s.lock:
            folder = s.folderByPath(path)
            prefix = folder.path()
            for rowPath in list(s.folders.keys()):
                if rowPath == prefix or rowPath.startswith(prefix + '/'):
                    s.folders.pop(rowPath, None)
            s.foldersTouched()
            try:
                shutil.rmtree(folder.absPath())
            except OSError as e:
                s.log.err("can't remove folder %s: %s" % (folder.absPath(), e))
                raise AlbumError("can't delete folder: %s" % e)
            s.tree.rebuild()

    def folderCanDelete(s, path):
        folder = s.folderByPath(path)
        return not folder.links and not s.childFolders(folder.path())

    # ----- photo operations -----

    def uploadMedia(s, path, origName, readChunk, contentLength=0,
                    mime='', createdBy=None):
        # 7.4/7.5: streaming upload of one media file into the folder.
        # Returns the media dict plus link and duplicate flags.
        linkNameOrig = Albums.cleanLinkName(origName or 'media')
        # 22.12: receiving a file (network + writing to .tmp) goes
        # WITHOUT the common lock: otherwise a big video upload
        # would block every other albums request
        s.folderByPath(path)
        result = s.blobs.importStream(readChunk, contentLength,
                                      linkNameOrig, mime, createdBy)
        blobName = result['blobName']
        with s.lock:
            folder = s.folderByPath(path)
            row = None
            for linkName, linkedBlob in folder.links.items():
                if linkedBlob == blobName:
                    row = s.photoDict(folder, linkName)
                    break
            if row is None:
                linkName = Albums.uniqueLinkName(linkNameOrig,
                                                 folder.links)
                if not s._createSymlink(folder.absPath(), linkName,
                                        blobName):
                    raise PhotoError("can't create link %s" % (
                        linkName))
                folder.links[linkName] = blobName
                row = s.photoDict(folder, linkName)
            s.tree.rebuild()
            s.saveLinkMap()
            s.blobs.recalcMetadataFile(result['kind'])
            row['duplicate'] = bool(result['duplicate'])
            row['link'] = row['name']
            return row

    def uploadDateMedia(s, parentPath, origName, readChunk,
                        contentLength=0, mime='', createdBy=None):
        # D1: the date folder is created only after a successful import
        parentPath = s.normalizePath(parentPath)
        linkNameOrig = Albums.cleanLinkName(origName or 'media')
        # 22.12: the file is received without the common lock (see
            # uploadMedia)
        if parentPath:
            s.folderByPath(parentPath)
        result = s.blobs.importStream(readChunk, contentLength,
                                      linkNameOrig, mime, createdBy)
        blobName = result['blobName']
        with s.lock:
            title = s.uniqueTitle(Albums.defaultTitle(), parentPath)
            folder = s.createFolder(parentPath, title,
                                    createdBy=createdBy)
            linkName = Albums.uniqueLinkName(linkNameOrig, folder.links)
            if not s._createSymlink(folder.absPath(), linkName, blobName):
                raise PhotoError("can't create link %s" % linkName)
            folder.links[linkName] = blobName
            s.tree.rebuild()
            s.saveLinkMap()
            s.blobs.recalcMetadataFile(result['kind'])
            row = s.photoDict(folder, linkName)
            row['duplicate'] = bool(result['duplicate'])
            row['link'] = row['name']
            return {'photo': row, 'media': row,
                    'folder': s.folderBrief(folder),
                    'path': folder.path()}

    def uploadPhoto(s, path, origName, body, mime='', createdBy=None):
        linkNameOrig = Albums.cleanLinkName(origName or 'photo')
        with s.lock:
            folder = s.folderByPath(path)
            hash, blobName, meta = s.blobs.importBytes(
                linkNameOrig, body, mime, createdBy=createdBy)
            for linkName, linkedBlob in folder.links.items():
                if linkedBlob == blobName:
                    # photo is already in folder; upload is idempotent
                    return s.photoDict(folder, linkName)
            linkName = Albums.uniqueLinkName(linkNameOrig, folder.links)
            if not s._createSymlink(folder.absPath(), linkName, blobName):
                raise PhotoError("can't create link %s" % linkName)
            folder.links[linkName] = blobName
            s.tree.rebuild()
            return s.photoDict(folder, linkName)

    def uploadDatePhoto(s, parentPath, origName, body, mime='',
                        createdBy=None):
        # D1: the date folder is created only after a successful import
        # of the first file, so a failed upload leaves no empty folder.
        parentPath = s.normalizePath(parentPath)
        linkNameOrig = Albums.cleanLinkName(origName or 'photo')
        with s.lock:
            if parentPath:
                s.folderByPath(parentPath)
            hash, blobName, meta = s.blobs.importBytes(
                linkNameOrig, body, mime, createdBy=createdBy)
            title = s.uniqueTitle(Albums.defaultTitle(), parentPath)
            folder = s.createFolder(parentPath, title,
                                    createdBy=createdBy)
            linkName = Albums.uniqueLinkName(linkNameOrig, folder.links)
            if not s._createSymlink(folder.absPath(), linkName, blobName):
                raise PhotoError("can't create link %s" % linkName)
            folder.links[linkName] = blobName
            s.tree.rebuild()
            return {'photo': s.photoDict(folder, linkName),
                    'folder': s.folderBrief(folder),
                    'path': folder.path()}

    def _removeLinkFile(s, folder, linkName):
        linkPath = "%s/%s" % (folder.absPath(), linkName)
        try:
            # 22.4.2: only our own link (target inside blob_*) is removed
            if os.path.islink(linkPath):
                if s._linkTargetBlobName(folder.absPath(), linkPath) is None:
                    raise PhotoError(
                        "link %s does not belong to the storage" % linkName)
            if os.path.lexists(linkPath):
                os.remove(linkPath)
        except PhotoError:
            raise
        except OSError as e:
            raise PhotoError("can't delete link %s: %s" % (linkName, e))
        folder.links.pop(linkName, None)

    def deleteLink(s, path, linkName):
        # Remove a photo from folder: only the symlink is deleted, blob
        # and its metadata stay until actualization.
        with s.lock:
            folder = s.folderByPath(path)
            linkName = str(linkName)
            if linkName not in folder.links:
                raise PhotoNotFound("photo %s is not found in folder /%s" % (
                                    linkName, folder.path()))
            s._removeLinkFile(folder, linkName)
            s.tree.rebuild()

    def copyPhotos(s, srcPath, targetPath, linkNames):
        return s._transferPhotos(srcPath, targetPath, linkNames, move=False)

    def movePhotos(s, srcPath, targetPath, linkNames):
        return s._transferPhotos(srcPath, targetPath, linkNames, move=True)

    def _transferPhotos(s, srcPath, targetPath, linkNames, move):
        # Copy/move work with symlinks only: blob and its metadata are
        # never modified. New links keep source link names; collisions
        # in target get ~2, ~3 suffix. Copy into folder that already has
        # the blob is idempotent; move just removes source link.
        linkNames = [str(name) for name in (linkNames or [])]
        if not linkNames:
            raise PhotoError("no photos selected")
        with s.lock:
            src = s.folderByPath(srcPath)
            target = s.folderByPath(targetPath)
            for linkName in linkNames:
                if linkName not in src.links:
                    raise PhotoNotFound("photo %s is not found in folder "
                                        "/%s" % (linkName, src.path()))
            created = []
            skipped = []
            if src.path() != target.path():
                for linkName in linkNames:
                    blobName = src.links[linkName]
                    if target.hasBlob(blobName):
                        skipped.append(linkName)
                        if move:
                            s._removeLinkFile(src, linkName)
                        continue
                    newName = Albums.uniqueLinkName(linkName, target.links)
                    if not s._createSymlink(target.absPath(), newName,
                                            blobName):
                        raise PhotoError(
                            "can't create link %s" % newName)
                    target.links[newName] = blobName
                    created.append(newName)
                    if move:
                        s._removeLinkFile(src, linkName)
            s.tree.rebuild()
            sourceEmpty = not src.links and not s.childFolders(src.path())
            return {'links': created,
                    'copied': 0 if move else len(created),
                    'moved': len(created) if move else 0,
                    'skipped': skipped,
                    'sourcePath': src.path(),
                    'targetPath': target.path(),
                    'sourceEmpty': sourceEmpty}

    def updatePhotoMeta(s, hash, description=None, tags=None, origName=None,
                        privacy=None):
        hash = str(hash)
        if not Albums.Blobs.HASH_RE.match(hash):
            raise PhotoNotFound("photo %s is not found" % hash)
        with s.lock:
            if not s.blobs.exists(hash):
                raise PhotoNotFound("photo %s is not found" % hash)
            return s.blobs.updateMeta(hash, description=description,
                                      tags=tags, origName=origName,
                                      privacy=privacy)

    def setPhotosTags(s, hashes, tags):
        with s.lock:
            result = []
            for hash in (hashes or []):
                hash = str(hash)
                if (not Albums.Blobs.HASH_RE.match(hash) or
                        not s.blobs.exists(hash)):
                    continue
                result.append(s.blobs.updateMeta(hash, tags=tags))
            return result

    def mediaInfo(s, hash, access=None):
        # 5.11: the whole metadata of one media file: the "exif"
        # block of a photo or the "video" block of a video
        access = s.accessFor(access)
        kind = s.blobs.kindOfBlob(s.blobs.blobNameByHash(hash) or '')
        blobName = s.blobs.blobNameByHash(hash, kind=kind) or ''
        meta = s.blobs.meta(hash, kind=kind)
        if kind == 'photo' and (not meta.get('width') or
                                 not meta.get('height')):
            meta = s.blobs.fillPhotoSize(hash, meta, kind=kind)
        ext = os.path.splitext(blobName)[1].lstrip('.')
        infoKey = s.blobs.metaKey(kind)
        block = meta.get(infoKey)
        row = {'hash': hash,
               'kind': kind,
               'name': meta.get('origName') or blobName,
               'origName': meta.get('origName') or blobName,
               'description': meta.get('description', ''),
               'tags': meta.get('tags', []),
               'size': meta.get('size', 0),
               'mime': meta.get('mime') or Albums.Blobs.mimeByExt(ext),
               'width': meta.get('width'),
               'height': meta.get('height'),
               'added': meta.get('added'),
               'privacy': meta.get('privacy', 'public'),
               'folders': [item['displayPath'] for item in
                           s.photoFolders(hash, access)],
               infoKey: block if isinstance(block, dict) else {}}
        return row


    def photoFolders(s, hash, access=None):
        access = s.accessFor(access)
        hash = str(hash)
        rows = []
        with s.lock:
            for folder in s.folders.values():
                for linkName, blobName in folder.links.items():
                    if blobName.split('.')[0] == hash:
                        if (access.visible(folder) and
                                access.photoVisible(folder, linkName)):
                            rows.append({'path': folder.path(),
                                         'name': folder.name(),
                                         'displayPath':
                                             s.displayPath(folder.path()),
                                         'linkName': linkName})
                        break
            for row in rows:
                row['displayPath'] = s.displayPath(row['path'])
        rows.sort(key=lambda r: r['displayPath'].lower())
        return rows


    # ----- public dicts, search, share -----

    def photoDict(s, folder, linkName):
        blobName = folder.links.get(linkName)
        if not blobName:
            raise PhotoNotFound("photo %s is not found in folder /%s" % (
                                linkName, folder.path()))
        hash = blobName.split('.')[0]
        kind = s.blobs.kindOfBlob(blobName)
        meta = s.blobs.meta(hash, kind=kind)
        if kind == 'photo' and (not meta.get('width') or
                                 not meta.get('height')):
            # 4.4: photos uploaded before the fix have no size -
            # restore it once so the viewer keeps the aspect ratio
            meta = s.blobs.fillPhotoSize(hash, meta, kind=kind)
        ext = os.path.splitext(blobName)[1].lstrip('.')
        poster = None
        if kind == 'video':
            poster = s.posterUrl(hash)
            thumb = poster
        else:
            thumb = '/api/media/%s?size=thumb' % hash
        row = {'hash': hash,
               'blob': blobName,
               'kind': kind,
               'name': linkName,
               'origName': meta.get('origName') or linkName,
               'mime': meta.get('mime') or Albums.Blobs.mimeByExt(ext),
               'size': meta.get('size', 0),
               'width': meta.get('width'),
               'height': meta.get('height'),
               'added': meta.get('added'),
               'updated': meta.get('updated'),
               'description': meta.get('description', ''),
               'tags': meta.get('tags', []),
               'privacy': meta.get('privacy', 'public'),
               'createdBy': meta.get('createdBy'),
               'url': '/api/media/%s' % hash,
               'thumb': thumb}
        if kind == 'video':
            row['poster'] = poster
            row['duration'] = meta.get('duration')
            row['codec'] = meta.get('codec')
            row['unknownContainer'] = bool(meta.get('unknownContainer'))
        # 5.11: a short summary of the exif/video block - the
        # full block is served by GET /api/media/{hash}/info
        info = meta.get('video') if kind == 'video' else meta.get('exif')
        if not isinstance(info, dict):
            info = {}
        row['hasMeta'] = bool(info)
        row['cameraMake'] = info.get('cameraMake')
        row['cameraModel'] = info.get('cameraModel')
        if kind == 'video':
            row['dateRecorded'] = info.get('dateRecorded')
        else:
            row['dateTaken'] = info.get('dateTaken')
        return row

    def folderVideoSize(s, folder, access=None):
        # Total size of the folder videos including subfolders (6.7.2)
        access = s.accessFor(access)
        total = 0
        for linkName, blobName in folder.links.items():
            if s.blobs.kindOfBlob(blobName) != 'video':
                continue
            if not access.photoVisible(folder, linkName):
                continue
            try:
                total += os.path.getsize(
                    s.blobs.blobPath(blobName, kind='video'))
            except OSError:
                pass
        for child in s.childFolders(folder.path()):
            if access.visible(child):
                total += s.folderVideoSize(child, access)
        return total

    def folderBrief(s, folder, access=None):
        access = s.accessFor(access)
        children = [child for child in s.childFolders(folder.path())
                    if access.visible(child)]
        photoCount = 0
        videoCount = 0
        for linkName, blobName in folder.links.items():
            if not access.photoVisible(folder, linkName):
                continue
            if s.blobs.kindOfBlob(blobName) == 'video':
                videoCount += 1
            else:
                photoCount += 1
        return {'path': folder.path(),
                'parentPath': folder.parentPath(),
                'dirName': folder.dirName(),
                'name': folder.name(),
                'displayPath': s.displayPath(folder.path()),
                'description': folder.description(),
                'tags': folder.tags(),
                'privacy': folder.privacy(),
                'createdBy': folder.createdBy(),
                'photoCount': photoCount,
                'videoCount': videoCount,
                'mediaCount': photoCount + videoCount,
                'videoSize': s.folderVideoSize(folder, access),
                'childCount': len(children),
                'cover': s.folderCover(folder, access)}

    def folderDict(s, folder, photos=True, access=None):
        access = s.accessFor(access)
        data = s.folderBrief(folder, access)
        data['shareToken'] = folder.shareToken()
        data['shareExpired'] = folder.shareExpired()
        data['shareSubfolders'] = folder.shareSubfolders()
        data['shareActive'] = s.shareActive(folder)
        data['breadcrumbs'] = s.breadcrumbs(folder)
        data['folders'] = [s.folderBrief(child, access)
                           for child in s.childFolders(folder.path())
                           if access.visible(child)]
        if photos:
            photoRows = []
            videoRows = []
            for linkName in sorted(folder.links.keys()):
                if not access.photoVisible(folder, linkName):
                    continue
                row = s.photoDict(folder, linkName)
                if row['kind'] == 'video':
                    videoRows.append(row)
                else:
                    photoRows.append(row)
            data['photos'] = photoRows
            data['videos'] = videoRows
            data['media'] = sorted(photoRows + videoRows,
                                   key=lambda row: row['name'].lower())
        hidden = access.hiddenCounts(folder)
        data['hiddenContent'] = bool(hidden['photos'] or hidden['folders'])
        data['hiddenPhotos'] = hidden['photos'] if access.isAdmin() else None
        data['hiddenFolders'] = (hidden['folders'] if access.isAdmin()
                                 else None)
        data['canModify'] = access.canModifyFolder(folder)
        data['canCreate'] = access.canCreate(folder.path())
        data['canUpload'] = data['canCreate']
        data['isAdmin'] = access.isAdmin()
        data['readOnly'] = access.readOnly()
        return data

    def rootDict(s, access=None):
        access = s.accessFor(access)
        children = [folder for folder in s.rootFolders()
                    if access.visible(folder)]
        canCreate = access.canCreate('')
        return {'path': '', 'parentPath': None, 'dirName': '',
                'name': 'Все папки', 'displayPath': '/',
                'description': '', 'tags': [],
                'privacy': 'public', 'createdBy': None,
                'shareToken': None, 'shareExpired': None,
                'shareSubfolders': True,
                'shareActive': False,
                # 12.3: the root has no crumb of its own, otherwise the
                # address line showed "Albums / /"
                'breadcrumbs': [],
                'photoCount': 0, 'videoCount': 0, 'mediaCount': 0,
                'videoSize': 0,
                'childCount': len(children),
                'cover': None,
                'folders': [s.folderBrief(child, access)
                            for child in children],
                'photos': [], 'videos': [], 'media': [],
                'hiddenContent': False, 'hiddenPhotos': 0,
                'hiddenFolders': 0,
                'canModify': False, 'canCreate': canCreate,
                'canUpload': canCreate,
                'isAdmin': access.isAdmin(),
                'readOnly': access.readOnly()}

    def foldersList(s, access=None):
        access = s.accessFor(access)
        with s.lock:
            folders = list(s.folders.values())
        rows = [s.folderBrief(folder, access) for folder in folders
                if access.visible(folder)]
        rows.sort(key=lambda r: r['displayPath'].lower())
        return rows

    def search(s, query='', limit=200, offset=0, access=None):
        # 11.1: simple case-insensitive substring search over the whole
        # query, without splitting into words; hidden objects are excluded.
        access = s.accessFor(access)
        query = str(query or '').strip()
        needle = query.lower()

        def matches(words):
            if not needle:
                return True
            for word in words:
                if needle in str(word).lower():
                    return True
            return False

        with s.lock:
            folders = list(s.folders.values())

        folderRows = []
        for folder in folders:
            if not access.visible(folder):
                continue
            words = [folder.name(), folder.description()]
            words.extend(folder.tags())
            words.extend(s.displayPath(folder.path()).split('/'))
            if matches(words):
                folderRows.append(s.folderBrief(folder, access))
        folderRows.sort(key=lambda r: r['displayPath'].lower())
        foldersTotal = len(folderRows)

        photoRows = []
        videoRows = []
        with s.lock:
            for folder in folders:
                if not access.folderVisible(folder):
                    continue
                for linkName in sorted(folder.links.keys()):
                    if not access.photoVisible(folder, linkName):
                        continue
                    row = s.photoDict(folder, linkName)
                    words = [linkName, row.get('origName', ''),
                             row.get('description', '')]
                    words.extend(row.get('tags', []))
                    if not matches(words):
                        continue
                    row['folderPath'] = folder.path()
                    row['folderName'] = folder.name()
                    row['folderDisplayPath'] = s.displayPath(folder.path())
                    if row['kind'] == 'video':
                        videoRows.append(row)
                    else:
                        photoRows.append(row)
        sorter = (lambda r: (r.get('folderDisplayPath', '').lower(),
                             r['name']))
        photoRows.sort(key=sorter)
        videoRows.sort(key=sorter)
        photosTotal = len(photoRows)
        videosTotal = len(videoRows)
        mediaRows = photoRows + videoRows

        return {'folders': folderRows[offset:offset + limit],
                'photos': photoRows[offset:offset + limit],
                'videos': videoRows[offset:offset + limit],
                'media': mediaRows[offset:offset + limit],
                'foldersTotal': foldersTotal,
                'photosTotal': photosTotal,
                'videosTotal': videosTotal,
                'total': foldersTotal + photosTotal + videosTotal,
                'query': query}

    def shareEnable(s, path, subfolders=True, userId=None):
        # 12.1: every enable gives a new token and a new lifetime; the
        # subfolders mode is fixed until the share is closed (20.3.7)
        with s.lock:
            folder = s.folderByPath(path)
            folder.setShareToken(uuid.uuid4().hex)
            lifetime = s.shareLifetime()
            folder.setShareExpired(0 if lifetime <= 0 else now() + lifetime)
            folder.setShareSubfolders(bool(subfolders))
            folder.setShareCreatedBy(userId)
            folder.setShareCreated(now())
            folder.saveMeta()
            return folder.shareToken()

    def shareDisable(s, path):
        # Returns the old share token (or None)
        with s.lock:
            folder = s.folderByPath(path)
            token = folder.shareToken()
            folder.setShareToken(None)
            folder.setShareExpired(None)
            folder.setShareCreatedBy(None)
            folder.setShareCreated(None)
            folder.saveMeta()
            return token

    def sharesList(s, access=None):
        # 13.4: all folders with an active share. The administrator sees
        # every share, a user - the shares he created (D8)
        access = s.accessFor(access)
        userId = access.userId()
        isAdmin = access.isAdmin()
        if not s._snapshotLock():
            cached = s._snapshotCached('shares', access)
            return cached if cached is not None else []
        try:
            folders = list(s.folders.values())
        finally:
            s.lock.release()
        rows = []
        for folder in folders:
            token = folder.shareToken()
            if not token:
                continue
            if not s.shareActive(folder):
                continue
            author = folder.shareCreatedBy()
            if not isAdmin and author != userId:
                continue
            expired = folder.shareExpired()
            rows.append({
                'path': folder.path(),
                'name': folder.name(),
                'displayPath': s.displayPath(folder.path()),
                'token': token,
                'link': '/s/%s' % token,
                'shareEnabled': True,
                'shareSubfolders': folder.shareSubfolders(),
                'shareMode': ('с подпапками' if folder.shareSubfolders()
                              else 'только папка'),
                'shareCreated': folder.shareCreated(),
                'shareCreatedBy': author,
                'shareCreatedByLogin': s._loginById(author),
                'shareExpired': expired,
                'shareRemaining': (None if not expired
                                   else max(expired - now(), 0)),
                'canClose': bool(isAdmin or author == userId)})
        rows.sort(key=lambda row: row['shareCreated'] or 0, reverse=True)
        s._snapshotStore('shares', rows, access)
        return rows

    def _loginById(s, userId):
        if userId is None:
            return ''
        users = getattr(s.pa, 'users', None)
        if users is None:
            return ''
        try:
            user = users.userById(userId)
        except Exception:
            return ''
        if user is None:
            return ''
        try:
            return user.login()
        except Exception:
            return ''

    def subtreeFolders(s, path):
        path = s.normalizePath(path)
        with s.lock:
            return [f for f in s.folders.values()
                    if f.path() == path or
                    f.path().startswith(path + '/')]

    def folderHasForeignMedia(s, path, userId):
        # 20.1.1: a folder with foreign media can't be shared by user
        for folder in s.subtreeFolders(path):
            for linkName, blobName in folder.links.items():
                meta = s.blobs.meta(blobName.split('.')[0])
                own = meta.get('createdBy')
                if own is not None and own != userId:
                    return True
        return False

    def folderByShareToken(s, token):
        # 21.1.4: the token is compared in constant time
        token = str(token or '')
        with s.lock:
            for folder in s.folders.values():
                stored = folder.shareToken()
                if (stored and len(stored) == len(token) and
                        hmac.compare_digest(stored, token)):
                    if not s.shareActive(folder):
                        raise FolderNotFound("share link is expired")
                    if folder.privacy() == 'superPrivate':
                        raise FolderNotFound(
                            "folder can't be shared")
                    return folder
        raise FolderNotFound("folder with share token is not found")

    # ----- public share view (12.2, 12.3) -----

    def shareCanSeePrivacy(s, root, privacy):
        # superPrivate is never shown in a share link; private objects are
        # shown only when the shared root folder is private itself (12.3)
        privacy = privacy or 'public'
        if privacy == 'superPrivate':
            return False
        if privacy == 'private':
            return root.privacy() == 'private'
        return True

    def shareFolderVisible(s, root, folder):
        rootPath = root.path()
        path = folder.path()
        if path != rootPath and not path.startswith(rootPath + '/'):
            return False
        if not root.shareSubfolders() and path != rootPath:
            # 20.3.3: subfolders are not visible in the share link
            return False
        rel = path[len(rootPath):].lstrip('/')
        parts = rel.split('/') if rel else []
        current = rootPath
        for part in parts:
            current = "%s/%s" % (current, part) if current else part
            row = s.folders.get(current)
            if row is None:
                return False
            if not s.shareCanSeePrivacy(root, row.privacy()):
                return False
        return True

    def sharePhotoVisible(s, root, folder, linkName):
        blobName = folder.links.get(linkName)
        if not blobName:
            return False
        if not s.shareFolderVisible(root, folder):
            return False
        meta = s.blobs.meta(blobName.split('.')[0])
        if not s.shareCanSeePrivacy(root, meta.get('privacy')):
            return False
        # 20.4.4 / D32: foreign media is never shown in the share link
        author = root.shareCreatedBy()
        owner = meta.get('createdBy')
        if author and owner is not None and owner != author:
            return False
        return True

    def shareVisible(s, root, folder):
        # the same rule as 6.8, applied to what is shown in the share
        if not s.shareFolderVisible(root, folder):
            return False
        if not folder.links and not s.childFolders(folder.path()):
            return True
        for linkName in folder.links:
            if s.sharePhotoVisible(root, folder, linkName):
                return True
        for child in s.childFolders(folder.path()):
            if s.shareVisible(root, child):
                return True
        return False

    def shareCover(s, root, folder):
        for linkName in sorted(folder.links.keys()):
            if s.sharePhotoVisible(root, folder, linkName):
                return s.photoDict(folder, linkName)['thumb']
        for child in s.childFolders(folder.path()):
            if s.shareVisible(root, child):
                cover = s.shareCover(root, child)
                if cover:
                    return cover
        return None

    def shareFolderBrief(s, root, folder):
        children = [child for child in s.childFolders(folder.path())
                    if s.shareVisible(root, child)]
        photoCount = 0
        for linkName in folder.links:
            if s.sharePhotoVisible(root, folder, linkName):
                photoCount += 1
        videoCount = 0
        for linkName, blobName in folder.links.items():
            if s.blobs.kindOfBlob(blobName) != 'video':
                continue
            if s.sharePhotoVisible(root, folder, linkName):
                videoCount += 1
        return {'path': folder.path(),
                'parentPath': folder.parentPath(),
                'dirName': folder.dirName(),
                'name': folder.name(),
                'displayPath': s.displayPath(folder.path()),
                'description': folder.description(),
                'tags': folder.tags(),
                'photoCount': photoCount,
                'videoCount': videoCount,
                'childCount': len(children),
                'cover': s.shareCover(root, folder)}

    def publicFolderDict(s, folder, relPath=''):
        root = folder
        token = root.shareToken()
        relPath = s.normalizePath(relPath)
        rootPath = root.path()
        fullPath = "%s/%s" % (rootPath, relPath) if relPath else rootPath
        current = s.folderByPath(fullPath)
        if not s.shareFolderVisible(root, current):
            raise FolderNotFound("folder is not found in share")
        if not s.shareVisible(root, current):
            raise FolderNotFound("folder is not found in share")

        photoPath = urllib.parse.quote(relPath, safe='')
        photos = []
        videos = []
        for linkName in sorted(current.links.keys()):
            if not s.sharePhotoVisible(root, current, linkName):
                continue
            row = s.photoDict(current, linkName)
            hash = row['hash']
            suffix = ('?path=%s' % photoPath) if photoPath else ''
            sep = '&' if suffix else '?'
            row['url'] = ('/api/share/%s/photo/%s%s' % (
                token, hash, suffix))
            if row.get('kind') == 'video':
                if row.get('poster'):
                    row['poster'] = ('/api/share/%s/poster/%s%s' % (
                        token, hash, suffix))
                row['thumb'] = row.get('poster')
                videos.append(row)
            else:
                row['thumb'] = ('/api/share/%s/photo/%s%s%ssize=thumb' % (
                    token, hash, suffix, sep))
                photos.append(row)

        breadcrumbs = [{'name': root.name(), 'path': ''}]
        if relPath:
            parts = relPath.split('/')
            for i in range(len(parts)):
                sub = '/'.join(parts[:i + 1])
                row = s.folders.get("%s/%s" % (rootPath, sub)
                                    if rootPath else sub)
                breadcrumbs.append({'name': row.name() if row else parts[i],
                                    'path': sub})

        parentRel = None
        if relPath:
            parentRel = relPath.rsplit('/', 1)[0] if '/' in relPath else ''
        return {'name': current.name(),
                'description': current.description(),
                'tags': current.tags(),
                'displayPath': s.displayPath(current.path()),
                'rootName': root.name(),
                'path': relPath,
                'parentPath': parentRel,
                'breadcrumbs': breadcrumbs,
                'photos': photos,
                'videos': videos,
                'media': sorted(photos + videos,
                                key=lambda row: row['name'].lower()),
                'photoCount': len(photos),
                'videoCount': len(videos),
                'shareSubfolders': root.shareSubfolders(),
                'folders': ([s.shareFolderBrief(root, child)
                             for child in s.childFolders(current.path())
                             if s.shareVisible(root, child)]
                            if root.shareSubfolders() else [])}

    # ----- restore links from tree.json -----

    def restoreLinks(s, progress=None):
        # Create missing symlinks from tree.json. Existing files and
        # links are never overwritten. Folder names are taken from
        # metadata.json during the following actualization.
        with s.lock:
            data = s.tree.load()
            if not data:
                raise TreeError("tree.json is missing or corrupted")
            foldersData = data.get('folders', {})
            if not isinstance(foldersData, dict):
                raise TreeError("tree.json has an invalid format")
            warnings = []
            restored = 0
            if progress:
                progress.setTotal(len(foldersData))
            for path in sorted(foldersData.keys()):
                path = s.normalizePath(path)
                if not path:
                    continue
                if progress:
                    progress.setMessage("Восстановление /%s" % path)
                folderAbs = "%s/%s" % (s.dirPath(), path)
                try:
                    os.makedirs(folderAbs, exist_ok=True)
                except OSError as e:
                    Albums.warn(warnings, "can't create folder /%s: %s" % (
                        path, e), folderAbs)
                    continue
                rows = (foldersData[path]
                        if isinstance(foldersData[path], list) else [])
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    linkName = str(row.get('name', ''))
                    blobName = str(row.get('blob', ''))
                    blobRow = Albums.Blobs.BLOB_RE.match(blobName)
                    mediaExts = (Albums.Blobs.IMAGE_EXTS |
                                 Albums.Blobs.VIDEO_EXTS)
                    if (not linkName or '/' in linkName or '..' in linkName or
                            not blobRow or
                            blobRow.group(2) not in mediaExts):
                        Albums.warn(warnings,
                                    "пропущена неверная запись tree.json "
                                    "в /%s: %s -> %s" % (
                                        path, linkName, blobName),
                                    folderAbs)
                        continue
                    linkPath = "%s/%s" % (folderAbs, linkName)
                    if os.path.lexists(linkPath):
                        continue
                    kind = s.blobs.kindOfBlob(blobName)
                    target = os.path.relpath(
                        s.blobs.blobPath(blobName, kind=kind), folderAbs)
                    try:
                        os.symlink(target, linkPath)
                        restored += 1
                    except OSError as e:
                        Albums.warn(warnings, "can't create link %s: %s" % (
                            linkPath, e), linkPath)
                if progress:
                    progress.step()
            if progress:
                progress.setMessage("Восстановлено ссылок: %d" % restored)
            s.actualize(progress)
            for warning in warnings:
                if warning not in s.warnings:
                    s.warnings.append(warning)
            return {'restored': restored, 'warnings': warnings}

    # ----- link index and tops (13.2) -----

    def saveLinkMap(s):
        # 13.2.6: blob hash -> folders where the blob is used
        links = {}
        display = {}
        with s.lock:
            for folder in s.folders.values():
                disp = display.get(folder.path())
                if disp is None:
                    disp = s.displayPath(folder.path())
                    display[folder.path()] = disp
                for linkName, blobName in folder.links.items():
                    hash = blobName.split('.')[0]
                    links.setdefault(hash, []).append(
                        {'path': folder.path(), 'name': folder.name(),
                         'displayPath': disp, 'linkName': linkName})
            try:
                s.writeJson(s.linkMapPath(),
                            {'links': links, 'updated': now()})
            except Exception as e:
                s.log.err("can't write linkmap: %s" % e)
        return links

    def linkMap(s, rebuild=False):
        if not rebuild:
            data = s._readJson(s.linkMapPath(), renameBroken=False)
            if (isinstance(data, dict) and
                    isinstance(data.get('links'), dict)):
                return data['links']
        return s.saveLinkMap()

    def videosTop(s, limit=20, access=None):
        # 13.2: the heaviest video files of blob_video/. A long task
        # may hold Albums.lock: then the last snapshot is returned.
        limit = int(limit)
        if not s._snapshotLock():
            cached = s._snapshotCached('videosTop', None, limit)
            return cached if cached is not None else []
        try:
            snapshot = list(s.blobs.physicalVideo.items())
        finally:
            s.lock.release()
        rows = []
        for hash, blobName in snapshot:
            path = s.blobs.blobPath(blobName, kind='video')
            try:
                size = os.path.getsize(path)
            except OSError:
                continue
            meta = s.blobs.meta(hash, kind='video')
            rows.append({'hash': hash, 'blob': blobName, 'kind': 'video',
                         'name': meta.get('origName') or blobName,
                         'size': size,
                         'duration': meta.get('duration'),
                         'added': meta.get('added'),
                         'poster': s.posterUrl(hash),
                         'folders': [], 'folderCount': 0})
        rows.sort(key=lambda row: row['size'], reverse=True)
        rows = rows[:limit]
        if rows:
            linkmap = s.linkMap()
            for row in rows:
                folders = linkmap.get(row['hash'], [])
                row['folderCount'] = len(folders)
                row['folders'] = folders[:3]
                row['foldersMore'] = max(len(folders) - 3, 0)
        s._snapshotStore('videosTop', rows, None, limit)
        return rows

    def heavyFolders(s, limit=10, access=None):
        # D4: the heaviest folders by total video size
        access = s.accessFor(access)
        limit = int(limit)
        if not s._snapshotLock():
            cached = s._snapshotCached('heavyFolders', access, limit)
            return cached if cached is not None else []
        try:
            folders = list(s.folders.values())
        finally:
            s.lock.release()
        rows = []
        for folder in folders:
            if not access.visible(folder):
                continue
            size = s.folderVideoSize(folder, access)
            if not size:
                continue
            rows.append({'path': folder.path(), 'name': folder.name(),
                         'displayPath': s.displayPath(folder.path()),
                         'size': size})
        rows.sort(key=lambda row: row['size'], reverse=True)
        rows = rows[:limit]
        s._snapshotStore('heavyFolders', rows, access, limit)
        return rows

    # ----- archive sources (14.3) -----

    def _walkMedia(s, rootPath, curPath, kind, subfolders, access,
                   shareRoot, dirs):
        folder = s.folders.get(curPath) if curPath else None
        if rootPath:
            rel = (curPath[len(rootPath) + 1:]
                   if len(curPath) > len(rootPath) else '')
        else:
            rel = curPath
        files = []
        if folder is not None:
            if shareRoot is not None:
                visible = s.shareFolderVisible(shareRoot, folder)
            else:
                visible = access.visible(folder)
            if not visible:
                return
            for linkName in sorted(folder.links.keys()):
                blobName = folder.links[linkName]
                if s.blobs.kindOfBlob(blobName) != kind:
                    continue
                if shareRoot is not None:
                    if not s.sharePhotoVisible(shareRoot, folder,
                                               linkName):
                        continue
                elif not access.photoVisible(folder, linkName):
                    continue
                blobPath = s.blobs.blobPath(blobName, kind=kind)
                real = os.path.realpath(blobPath)
                blobDir = os.path.realpath(s.blobs.dirPath(kind))
                if not real.startswith(blobDir + os.sep):
                    # 21.2.2: only real blobs of the directory get in
                    continue
                try:
                    size = os.path.getsize(real)
                except OSError:
                    size = 0
                files.append({'name': linkName, 'path': real,
                              'size': size})
        dirs.append({'rel': rel, 'files': files})
        if not subfolders:
            return
        children = (s.childFolders(curPath) if curPath
                    else s.rootFolders())
        for child in children:
            s._walkMedia(rootPath, child.path(), kind, subfolders, access,
                         shareRoot, dirs)

    def mediaTree(s, kind, path, subfolders=True, access=None):
        # 14.1/14.3: files of one kind to be packed into an archive
        access = s.accessFor(access)
        path = s.normalizePath(path)
        with s.lock:
            if path:
                folder = s.folderByPath(path)
                if not access.visible(folder):
                    raise FolderNotFound("folder '%s' is not found" % path)
                rootPath = folder.path()
                rootName = folder.dirName()
            else:
                rootPath = ''
                rootName = 'photo_album'
            dirs = []
            s._walkMedia(rootPath, rootPath, kind, subfolders, access,
                         None, dirs)
        return {'rootName': rootName, 'path': rootPath, 'dirs': dirs}

    def shareMediaTree(s, token, kind, relPath='', subfolders=True):
        # 20.5.2: archive sources of a public share link
        root = s.folderByShareToken(token)
        relPath = s.normalizePath(relPath)
        with s.lock:
            rootPath = root.path()
            fullPath = ("%s/%s" % (rootPath, relPath) if relPath
                        else rootPath)
            rootName = root.dirName()
            if relPath:
                folder = s.folders.get(fullPath)
                if (folder is None or
                        not s.shareFolderVisible(root, folder)):
                    raise FolderNotFound("folder is not found in share")
                rootName = folder.dirName()
            if not root.shareSubfolders():
                subfolders = False
            dirs = []
            s._walkMedia(fullPath, fullPath, kind, subfolders, None, root,
                         dirs)
        return {'rootName': rootName, 'path': fullPath, 'dirs': dirs,
                'shareToken': token}

    # ----- deletion of a whole media file (13.2.4) -----

    def deleteMediaHash(s, hash, kind=None):
        # Full deletion: links first, then metadata and the blob (22.4.3)
        hash = str(hash)
        if not Albums.Blobs.HASH_RE.match(hash):
            raise PhotoNotFound("file %s is not found" % hash)
        with s.lock:
            if not s.blobs.exists(hash, kind=kind):
                raise PhotoNotFound("file %s is not found" % hash)
            removedLinks = 0
            for folder in s.folders.values():
                for linkName, blobName in list(folder.links.items()):
                    if blobName.split('.')[0] != hash:
                        continue
                    s._removeLinkFile(folder, linkName)
                    removedLinks += 1
            s.blobs.removeBlob(hash, kind=kind)
            s.blobs.recalcMetadataFile('photo')
            s.blobs.recalcMetadataFile('video')
            s.tree.rebuild()
            s.saveLinkMap()
            return {'hash': hash, 'links': removedLinks,
                    'folders': s.linkMap().get(hash, [])}

    # ----- integrity check (22.3.3, 22.10.2) -----

    def checkIntegrity(s, progress=None):
        # Read every blob and verify its size and sha256; broken blobs
        # are moved to .cache/quarantine/ (22.3.1)
        with s.lock:
            s.blobs.scanPhysical('photo')
            s.blobs.scanPhysical('video')
            items = [('photo', hash, name)
                     for hash, name in s.blobs.physical.items()]
            items += [('video', hash, name)
                      for hash, name in s.blobs.physicalVideo.items()]
        if progress:
            progress.setTotal(len(items))
            progress.setMessage("Проверка архива: файлов %d" % len(items))
        problems = []
        quarantined = 0
        checked = 0
        for kind, hash, name in items:
            checked += 1
            if progress:
                progress.setMessage("Проверка %s" % name)
            path = s.blobs.blobPath(name, kind=kind)
            reason = ''
            try:
                size = os.path.getsize(path)
            except OSError as e:
                size = -1
                reason = 'file is not readable: %s' % e
            if not reason:
                meta = s.blobs.meta(hash, renameBroken=False, kind=kind)
                stored = meta.get('size') or 0
                if stored and stored != size:
                    reason = 'size %d does not match metadata (%d)' % (
                        size, stored)
            if not reason:
                ok, why = s.blobs.verifyBlob(hash, kind=kind)
                if not ok:
                    reason = why
            if reason:
                row = {'hash': hash, 'kind': kind, 'name': name,
                       'reason': reason, 'quarantine': None}
                dest = s.blobs.quarantineBlob(hash, kind=kind)
                row['quarantine'] = dest
                if dest:
                    quarantined += 1
                problems.append(row)
                if progress:
                    progress.addWarning("blob %s is corrupted: %s" % (
                        name, reason))
            if progress:
                progress.step()
        with s.lock:
            s.blobs.recalcMetadataFile('photo')
            s.blobs.recalcMetadataFile('video')
            s.saveLinkMap()
        if progress:
            progress.setMessage(
                "Проверка архива завершена: файлов %d, проблем %d" % (
                    checked, len(problems)))
        return {'checked': checked, 'problems': problems,
                'problemsCount': len(problems),
                'quarantined': quarantined}

    # ----- storage summary -----

    def blobSize(s, kind='photo'):
        path = "%s/metadata.json" % s.blobDirPath(kind)
        data = s._readJson(path, renameBroken=False)
        if isinstance(data, dict) and isinstance(data.get('size'), int):
            return data['size']
        total = 0
        for name in s.blobs.physicalFor(kind).values():
            try:
                total += os.path.getsize(s.blobs.blobPath(name, kind=kind))
            except OSError:
                pass
        return total

    def saveStatsSnapshot(s, force=False):
        # 12.x/D42: daily snapshot of the storage sizes (.cache/stats.json)
        path = s.statsPath()
        today = datetime.date.today().isoformat()
        data = s._readJson(path, renameBroken=False)
        if not isinstance(data, dict):
            data = {}
        history = data.get('history')
        if not isinstance(history, list):
            history = []
        if history and history[-1].get('date') == today:
            if not force:
                return data
        row = {'date': today,
               'photos': {'count': len(s.blobs.physical),
                          'size': s.blobSize('photo')},
               'videos': {'count': len(s.blobs.physicalVideo),
                          'size': s.blobSize('video')}}
        if history and history[-1].get('date') == today:
            history[-1] = row
        else:
            history.append(row)
        data = {'history': history[-90:], 'updated': now()}
        try:
            s.writeJson(path, data)
        except Exception as e:
            s.log.err("can't write stats snapshot: %s" % e)
        return data

    def statusWarnings(s, free, limit, videoSize):
        # 6.4.1: quota and free disk space threshold warnings
        rows = []
        if limit:
            percent = int(videoSize * 100 / limit)
            warnPercent = confInt(s.conf.photoalbum, 'videoWarnPercent',
                                  80)
            if videoSize >= limit:
                rows.append({'level': 'error', 'code': 'videoQuotaFull',
                             'text': 'квота видео исчерпана, новые '
                                     'видео не загружаются'})
            elif warnPercent and percent >= warnPercent:
                rows.append({
                    'level': 'warning', 'code': 'videoQuota',
                    'text': 'видео занимает %d%% квоты (%s из %s)' % (
                        percent, humanSize(videoSize),
                        humanSize(limit))})
        reserve = s.blobs.reserve()
        if reserve and free is not None:
            if free < reserve:
                rows.append({
                    'level': 'error', 'code': 'diskNoReserve',
                    'text': 'на диске нет резерва, загрузка остановлена: '
                            'свободно %s' % humanSize(free)})
            elif free < reserve * 2:
                rows.append({
                    'level': 'warning', 'code': 'diskLow',
                    'text': 'на диске заканчивается место: свободно %s' % (
                        humanSize(free))})
        return rows

    def summary(s, access=None):
        # D8: folder and album counters count only objects visible to the
        # user; physical blob counters describe the whole storage.
        # While a long task holds Albums.lock the last snapshot is
        # returned, so the status page keeps working.
        access = s.accessFor(access)
        if not s._snapshotLock():
            cached = s._snapshotCached('summary', access)
            return cached if cached is not None else {}
        try:
            photoCount = len(s.blobs.physical)
            videoCount = len(s.blobs.physicalVideo)
            photoSize = s.blobSize('photo')
            videoSize = s.blobSize('video')
            visibleFolders = [f for f in list(s.folders.values())
                              if access.visible(f)]
            folderCount = len(visibleFolders)
            albumCount = 0
            for folder in visibleFolders:
                if any(access.photoVisible(folder, linkName)
                       for linkName in folder.links):
                    albumCount += 1
            folderWarnings = list(s.warnings)
        finally:
            s.lock.release()
        limit = s.blobs.quotaLimit()
        percent = 0
        if limit:
            percent = min(int(videoSize * 100 / limit), 100)
        free = s.blobs.freeSpace()
        warnings = s.statusWarnings(free, limit, videoSize)
        for text in folderWarnings[:50]:
            # 17.10: the path of the bad file or folder is the absolute
            # one (from the storage root), the status page shows it in
            # a frame with a copy button
            warnings.append({'level': 'warning', 'code': 'actualize',
                             'text': str(text),
                             'path': getattr(text, 'path', '') or ''})
        total = s.blobs.diskTotal()
        result = {'blobCount': photoCount + videoCount,
                'blobSize': photoSize + videoSize,
                'blobPhotoSize': photoSize,
                'blobVideoSize': videoSize,
                'photos': {'count': photoCount, 'size': photoSize},
                'videos': {'count': videoCount, 'size': videoSize,
                           'limit': limit, 'percent': percent},
                'freeSpace': free,
                'freeSpaceText': (humanSize(free) if free is not None
                                  else ''),
                'reserve': s.blobs.reserve(),
                'diskTotal': total,
                'diskSize': total,
                'folderCount': folderCount,
                'foldersCount': folderCount,
                'albumCount': albumCount,
                'albumsCount': albumCount,
                  'warningsCount': len(warnings),
                  'warnings': warnings[:100]}
        s._snapshotStore('summary', result, access)
        return result

    def __repr__(s):
        text = "Albums (%d folders):\n" % len(s.folders)
        for path in sorted(s.folders.keys()):
            text += "\t%s\n" % s.folders[path]
        return text


from Albums_Blobs import AlbumsBlobs
Albums.Blobs = AlbumsBlobs

from Albums_Folder import AlbumsFolder
Albums.Folder = AlbumsFolder

from Albums_Tree import AlbumsTree
Albums.Tree = AlbumsTree

from Albums_Access import AlbumsAccess
Albums.Access = AlbumsAccess
