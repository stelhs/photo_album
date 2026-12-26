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


class AlbumsArchives():
    # Manager of export archives (section 14 of todo3). Every archive is
    # packed by its own Task into archivesDir as <id>.zip, its state and
    # progress are kept in <id>.json next to it.
    """The archives service of the storage (Albums.Archives, 14.x).

    Creates archives of album folders (photos or videos, with or
    without subfolders) in the background, keeps their state files in
    archives/, enforces the limits (size, count per user, lifetime)
    and removes expired archives, including the archives made by a
    public share link.
    """
    ID_RE = re.compile(r'^[0-9a-f]{32}$')
    KIND_NAMES = {'photos': 'фото', 'videos': 'видео'}
    ERROR_TTL = 600
    # 21.5: the folder page asks for the archives with every navigation;
    # the state files are read once per TTL and the cache is dropped on
    # every change (see _cacheClear)
    LIST_TTL = 2.0

    def __init__(s, albums):
        """Creates the archives service of the storage.

        Args:
            albums (Albums): the albums collection that owns the service
                (it gives the config, the log and the albums directory).
        Returns:
            AlbumsArchives: the new archives service.
        """
        s._name = 'archives'
        s.albums = albums
        s.pa = albums.pa
        s.conf = albums.conf
        s.log = albums.log
        s.lock = threading.RLock()
        s.cleanerTask = None
        s._listCache = None
        s._listAt = 0
        s.cleanExpired()
        s.startCleaner()

    def name(s):
        return s._name

    # ----- paths and settings -----

    def dirPath(s):
        """Returns the dir path.
        Returns:
            str: the dir path
        """
        return s.albums.archivesDirPath()

    def metaPath(s, id):
        """Returns the meta path.

        Args:
            id (str): the identifier of the object
        Returns:
            str: the meta path
        """
        return "%s/%s.json" % (s.dirPath(), id)

    def zipPath(s, id):
        """Returns the zip path.

        Args:
            id (str): the identifier of the object
        Returns:
            str: the zip path
        """
        return "%s/%s.zip" % (s.dirPath(), id)

    def lifetime(s):
        """Returns the lifetime.
        Returns:
            int: the lifetime
        """
        return confInt(s.conf.photoalbum, 'archiveLifetime', 86400)

    def perUserLimit(s):
        """Returns the per user limit.
        Returns:
            int: the per user limit
        """
        return confInt(s.conf.photoalbum, 'maxArchivesPerUser', 2)

    def shareMaxSize(s):
        """Shares the max size.
        Returns:
            int: the share max size
        """
        return confInt(s.conf.photoalbum, 'shareArchiveMaxSize',
                       1073741824)

    def shareLimit(s):
        """Shares the limit.
        Returns:
            int: the share limit
        """
        return confInt(s.conf.photoalbum, 'shareArchivesLimit', 3)

    def startCleaner(s):
        """Starts the cleaner.
        """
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
        """Reads the meta.

        Args:
            id (str): the identifier of the object
        Returns:
            dict or None: the read meta
        """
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

    def _cacheClear(s):
        """Drops the cached list of the archives (21.5).

        Returns:
            None: the method only forgets the cached rows, the next
                list() reads the state files again.
        """
        with s.lock:
            s._listCache = None

    def _writeMeta(s, id, state):
        """Writes the meta.

        Args:
            id (str): the identifier of the object
            state (dict): a plain dictionary with the stored state
        """
        s._cacheClear()
        with s.lock:
            try:
                os.makedirs(s.dirPath(), exist_ok=True)
                content = json.dumps(state, indent=4, ensure_ascii=False)
                filePutAtomic(s.metaPath(id), content)
            except Exception as e:
                s.log.err("can't write archive state %s: %s" % (id, e))

    def _listIds(s):
        """Lists the ids.
        Returns:
            list: the list ids
        """
        try:
            names = os.listdir(s.dirPath())
        except OSError:
            return []
        ids = []
        for name in names:
            if not name.endswith('.json'):
                continue
            id = name[:-5]
            if AlbumsArchives.ID_RE.match(id):
                ids.append(id)
        return ids

    def _publicState(s, state):
        """Returns the public state.

        Args:
            state (dict): a plain dictionary with the stored state
        Returns:
            dict: the public state
        """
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
        """Lists the object.

        Args:
            access (AlbumsAccess): the visibility and permission rules of the
                                   user
        Returns:
            list: the rows of the archives, newest first
        """
        # 13.3.1: all archives of the server, newest first. 21.5: the
        # state files are read through a short cache (LIST_TTL): the
        # folder page asks for the archives on every navigation, and
        # they are NFS files on the server
        s.cleanExpired()
        rows = []
        for state in s._rows():
            row = dict(state)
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

    def _rows(s):
        """The public rows of all archives from the short cache (21.5).

        Returns:
            list: the rows (dicts) of the state files, newest first;
                the callers copy the rows before adding the fields of a
                user.
        """
        moment = time.time()
        with s.lock:
            if s._listCache is not None and \
                    moment - s._listAt < AlbumsArchives.LIST_TTL:
                return list(s._listCache)
        rows = []
        for id in s._listIds():
            state = s._readMeta(id)
            if not state:
                continue
            rows.append(s._publicState(state))
        with s.lock:
            s._listCache = rows
            s._listAt = moment
        return list(rows)

    def get(s, id):
        """Returns the object.

        Args:
            id (str): the identifier of the object
        Returns:
            dict: the stored state of the archive
        """
        id = str(id or '')
        if not AlbumsArchives.ID_RE.match(id):
            raise ArchiveNotFound("archive is not found",
                                  code='archiveNotFound')
        state = s._readMeta(id)
        if not state:
            raise ArchiveNotFound("archive is not found",
                                  code='archiveNotFound')
        return state

    def row(s, id):
        """The public row of one archive (with the download url).

        Args:
            id (str): the id of the archive.
        Returns:
            dict: the stored state plus 'downloadUrl' and 'expiresIn'.
        Raises:
            ArchiveNotFound: there is no archive with that id.
        """
        return s._publicState(s.get(id))

    def byName(s, id):
        """An archive by its id (27.x: the console form of get()).

        Args:
            id (str): the archive id.
        Returns:
            dict: the stored state of the archive (the answer of get).
        Raises:
            ArchiveNotFound: there is no archive with that id.
        """
        return s.get(id)

    def getForShare(s, token, id):
        """Returns the for share.

        Args:
            token (str or None): the share token (32 hex digits), None when the
                                 album is not shared
            id (str): the identifier of the object
        Returns:
            dict: the for share
        """
        state = s.get(id)
        if state.get('shareToken') != token:
            raise ArchiveNotFound("archive is not found",
                                  code='archiveNotFound')
        return state

    # ----- creating -----

    def archiveName(s, rootName, kind):
        """Returns the archive name.

        Args:
            rootName (str): the name of the archive root folder
            kind (str): the kind of media: "photo", "video" or None for both
        Returns:
            str: the archive name
        """
        date = datetime.datetime.now().strftime('%Y%m%d')
        suffix = 'videos' if kind == 'videos' else 'photos'
        return "%s-%s-%s.zip" % (rootName or 'photo_album', suffix, date)

    def create(s, kind, path='', subfolders=True, user=None, access=None,
               source='user', shareToken=None, relPath=''):
        """Creates the object.

        Args:
            kind (str): the kind of media: "photo", "video" or None for both
            path (str): the slug path of an album ("bunkery/granit"), "" for
                        the storage root
            subfolders (bool): True to include the subalbums of the album
            user (UsersUser): the user of the request
            access (AlbumsAccess): the visibility and permission rules of the
                                   user
            source (str): where the request came from: "user" or "share"
            shareToken (str or None): the share token of the public link, None
                                      when it is not shared
            relPath (str): the slug path relative to the album directory
        Returns:
            dict: the state of the new archive (id, state, name, progress)
        """
        # 14.6.2: creates the state and starts a Task, returns the state
        if kind not in ('photos', 'videos'):
            raise ArchiveError("invalid archive kind: %s" % kind,
                               code='badRequest')
        albums = s.albums
        mediaKind = 'video' if kind == 'videos' else 'photo'
        if source == 'share':
            tree = albums.shareMediaTree(shareToken, mediaKind, relPath,
                                         subfolders)
            subfolders = bool(subfolders and
                              albums.albumByShareToken(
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
            raise AlbumsArchives.TooLarge(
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
        """Checks the limits.

        Args:
            user (UsersUser): the user of the request
            source (str): where the request came from: "user" or "share"
            shareToken (str or None): the share token of the public link, None
                                      when it is not shared
        """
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
        """Returns the zip dir name.

        Args:
            rootName (str): the name of the archive root folder
            rel (str): the path relative to the album directory
        Returns:
            str: the zip dir name
        """
        rel = s._safeRel(rel)
        if not rel:
            return rootName
        return "%s/%s" % (rootName, rel)

    def _safeRel(s, rel):
        """Returns the safe rel.

        Args:
            rel (str): the path relative to the album directory
        Returns:
            str: the safe rel
        """
        parts = []
        for part in str(rel or '').split('/'):
            part = s._safeName(part)
            if part:
                parts.append(part)
        return '/'.join(parts)

    @staticmethod
    def _safeName(name):
        """Returns the safe name.

        Args:
            name (str): the name (of the link, of the album or of the file it
                        is about)
        Returns:
            str: the safe name
        """
        name = str(name or '')
        name = name.replace('/', '_').replace('\\', '_')
        name = ''.join(ch for ch in name
                       if ord(ch) >= 32 and ord(ch) != 127)
        name = name.strip().strip('.')
        if name in ('.', '..'):
            name = ''
        return name[:200]

    def _progress(s, id, state, done, bytesTotal, filesDone, skipped):
        """Returns the progress.

        Args:
            id (str): the identifier of the object
            state (dict): a plain dictionary with the stored state
            done (int): how many items are already done
            bytesTotal (int): the total size of the files to pack in bytes
            filesDone (int): how many files are already packed
            skipped (int): how many files were skipped
        """
        state['bytesDone'] = done
        state['current'] = filesDone
        if bytesTotal:
            state['percent'] = min(int(done * 100 / bytesTotal), 99)
        state['message'] = 'Сборка архива: %d%%' % state['percent']
        state['skipped'] = skipped
        s._writeMeta(id, state)

    def _build(s, id, tree, kind):
        """Builds the object.

        Args:
            id (str): the identifier of the object
            tree (dict): the media tree: directories and files to pack
            kind (str): the kind of media: "photo", "video" or None for both
        """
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
        """Closes the zip.

        Args:
            zf (zipfile.ZipFile): the open ZIP file to write the entries to
        """
        if zf is None:
            return
        try:
            zf.close()
        except Exception:
            pass

    @staticmethod
    def _removeFile(path):
        """Removes the file.

        Args:
            path (str): the slug path of an album ("bunkery/granit"), "" for
                        the storage root
        """
        try:
            if path and os.path.isfile(path):
                os.remove(path)
        except OSError:
            pass

    # ----- deleting and cancelling -----

    def removeFile(s, id):
        """Removes the file.

        Args:
            id (str): the identifier of the object
        """
        if not id or not AlbumsArchives.ID_RE.match(str(id)):
            return
        s._removeFile(s.zipPath(id))
        s._removeFile("%s.tmp" % s.zipPath(id))
        s._removeFile(s.metaPath(id))
        s._cacheClear()

    def _checkAccess(s, state, user, isAdmin):
        """Checks the access.

        Args:
            state (dict): a plain dictionary with the stored state
            user (UsersUser): the user of the request
            isAdmin (bool): True when the caller is an administrator
        """
        userId = user.id() if user else None
        if isAdmin:
            return
        if state.get('userId') is None or state.get('userId') == userId:
            return
        raise ArchiveError("access to the archive is denied", code='accessDenied')

    def delete(s, id, user=None, isAdmin=False):
        """Deletes the object.

        Args:
            id (str): the identifier of the object
            user (UsersUser): the user of the request
            isAdmin (bool): True when the caller is an administrator
        Returns:
            dict: the delete
        """
        state = s.get(id)
        s._checkAccess(state, user, isAdmin)
        if state.get('state') == 'building':
            s.cancel(id, user=user, isAdmin=isAdmin)
        s.removeFile(id)
        return state

    def cancel(s, id, user=None, isAdmin=False):
        """Returns the cancel.

        Args:
            id (str): the identifier of the object
            user (UsersUser): the user of the request
            isAdmin (bool): True when the caller is an administrator
        Returns:
            bool: True or False: the answer of the check "cancel"
        """
        state = s.get(id)
        s._checkAccess(state, user, isAdmin)
        if state.get('state') != 'building':
            return state
        task = Task.taskByName('archive_%s' % id)
        if task:
            task.stop()
        return state

    def cleanExpired(s):
        """Cleans the expired.
        Returns:
            int: the clean expired
        """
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
                if now() - finished > AlbumsArchives.ERROR_TTL:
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
            if not AlbumsArchives.ID_RE.match(id):
                continue
            if not os.path.isfile(s.metaPath(id)):
                s._removeFile("%s/%s" % (s.dirPath(), name))
        return removed

    def removeByShareToken(s, token):
        """Removes the by share token.

        Args:
            token (str or None): the share token (32 hex digits), None when the
                                 album is not shared
        Returns:
            int: the remove by share token
        """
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
        """Returns the active building.

        Args:
            shareToken (str or None): the share token of the public link, None
                                      when it is not shared
            userId (int or None): the id of the user
        Returns:
            list: the active building
        """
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



    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())
