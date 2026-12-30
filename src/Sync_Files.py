import os
import time
import shutil
from Exceptions import *
from common import *


class SyncFiles():
    # 13.7, 13.8: the file lists of the client and of the server and
    # the plan of one synchronisation run. The local list is read from
    # the file system, the remote one by "rsync --list-only" over the
    # same SSH (no data is transferred). The plan says what goes up to
    # the server and what may be deleted locally.
    """The file lists and the synchronisation plan (13.7).

    Reads the local file list by walking the storage, the server list
    by rsync --list-only over the same SSH, keeps the manifest of the
    last successful run and decides what goes up to the server and
    which local files are the deletions of the server (to the sync
    trash, never just away).
    """
    def __init__(s, sync):
        """Creates the object.

        Args:
            sync (bool): True to write the file to the disk at once (fsync)
        """
        s._name = 'syncFiles'
        s.sync = sync
        s.pa = sync.pa
        s.log = sync.log

    def name(s):
        return s._name


    @staticmethod
    def hidden(rel):
        """Whether the path is a service or a temporary file (17.9).

        rsync writes a file to a temporary name next to the target
        (".<name>.XXXXXX") and renames it when the whole file has
        arrived. A killed transfer may leave such a name behind: it is
        not a part of the storage. No dot names take part in the
        synchronization at all (rsync gets --exclude=.* for the same
        reason).

        Args:
            rel (str): the path relative to the storage root.
        Returns:
            bool: True when any part of the path starts with a dot.
        """
        for part in str(rel or '').split('/'):
            if part.startswith('.'):
                return True
        return False

    def excluded(s, rel, excludes):
        """Returns the excluded.

        Args:
            rel (str): the path relative to the album directory
            excludes (list): the patterns of the files to skip
        Returns:
            bool: True or False: the answer of the check "excluded"
        """
        # rel - path inside the storage with '/' separators
        # 17.9: dot names (rsync temp files, service files) never sync
        if s.hidden(rel):
            return True
        parts = rel.split('/')
        for item in excludes:
            item = item.strip('/')
            if not item or item == '.*':
                continue
            if rel == item or rel.startswith(item + '/'):
                return True
            if len(parts) > 1 and parts[0] == item:
                return True
        return False


    def localList(s, conf, excludes):
        """Returns the local list.

        Args:
            conf (dict): the "photoalbum" section of the configuration file
            excludes (list): the patterns of the files to skip
        Returns:
            list: the local list
        """
        # rel path -> [size, mtime] of every local file that takes part
        # in the synchronisation
        local = s.sync.localPath(conf)
        rows = {}
        if not os.path.isdir(local):
            return rows
        for root, dirs, files in os.walk(local):
            relRoot = os.path.relpath(root, local).replace(os.sep, '/')
            keep = []
            for name in dirs:
                rel = name if relRoot == '.' else relRoot + '/' + name
                if name == '.git' or s.excluded(rel, excludes):
                    continue
                keep.append(name)
            dirs[:] = keep
            for name in files:
                path = os.path.join(root, name)
                rel = os.path.relpath(path, local).replace(os.sep, '/')
                if s.excluded(rel, excludes):
                    continue
                try:
                    st = os.lstat(path)
                except OSError:
                    continue
                rows[rel] = [st.st_size, int(st.st_mtime)]
        return rows


    def remoteList(s, conf, excludes):
        """Returns the remote list.

        Args:
            conf (dict): the "photoalbum" section of the configuration file
            excludes (list): the patterns of the files to skip
        Returns:
            list: the remote list
        """
        # rel path -> size of every file on the server; the listing is
        # done by the remote rsync, so a wrong path or a broken SSH
        # fails here, before anything is changed on either side
        rsync = s.sync.rsyncBinary()
        remote = "%s:%s/" % (s.sync.remoteAuthority(conf),
                             str(conf.get('storagePath', '')).rstrip('/'))
        cmd = [rsync, '-r', '--list-only', '--8-bit-output',
               '-e', ' '.join(s.sync.sshArgs(conf))]
        for item in excludes:
            cmd += ['--exclude=%s' % item]
        cmd.append(remote)
        s.log.info("sync list: %s" % ' '.join(cmd))
        try:
            code, text = s.sync.runCommand(cmd, timeout=180,
                                           errors='surrogateescape')
        except StatusCancelled:
            # 17.9: "Stop" kills the listing at once
            raise
        except OSError as e:
            raise SyncError("can't run rsync: %s" % e)
        if code == -1:
            raise SyncError(
                "can't read the file list of the server %s: timeout" % (
                    s.sync.sshAddress(conf)))
        if code != 0:
            tail = '; '.join(text.strip().split('\n')[-3:])
            hint = s.sync.sshHint(conf, text)
            message = "rsync (Список файлов на сервере) exited with " \
                      "code %d: %s" % (code, tail)
            if hint:
                message += ". " + hint
            raise SyncError(message)
        return s.parseList(text)


    def parseList(s, text):
        """Parses the list.

        Args:
            text (str): the text to work with
        Returns:
            list: the parse list
        """
        # "rsync --list-only" lines look like this:
        # "-rw-r--r--   1,234 2026/12/24 13:16:00 albums/one/photo.jpg"
        rows = {}
        for line in text.split('\n'):
            line = line.rstrip('\r')
            if not line or len(line) < 12:
                continue
            parts = line.split(None, 4)
            if len(parts) < 5:
                continue
            perms, size, date, _, name = parts
            if len(perms) != 10 or perms[0] not in '-l' or '/' not in date:
                continue
            if name in ('.', '..'):
                continue
            if ' -> ' in name:
                name = name.split(' -> ', 1)[0]
            # 17.9: a temporary file of a killed transfer is not a part
            # of the storage
            if s.hidden(name):
                continue
            try:
                rows[name] = int(size.replace(',', '').replace('.', ''))
            except ValueError:
                rows[name] = 0
        return rows


    def videoRel(s, rel):
        """Returns the video rel.

        Args:
            rel (str): the path relative to the album directory
        Returns:
            bool: True or False: the answer of the check "video rel"
        """
        # a blob in blob_video/ or a video link inside an album folder
        if rel.startswith('blob_video/'):
            return True
        low = rel.lower()
        for ext in (getattr(s.pa.albums.blobs, 'VIDEO_EXTS', []) or []):
            if low.endswith('.' + str(ext).lower()):
                return True
        return False


    def pullVisible(s, conf, remote):
        """Returns the pull visible.

        Args:
            conf (dict): the "photoalbum" section of the configuration file
            remote (str): the path of the remote (server) side
        Returns:
            dict: the pull visible
        """
        # what a pull can bring in: videos only with allowDownloadVideo
        if s.sync.allowDownloadVideo(conf):
            return dict(remote)
        rows = {}
        for rel, size in remote.items():
            if not s.videoRel(rel):
                rows[rel] = size
        return rows


    def plan(s, conf, remote, local, manifest):
        """Returns the plan.

        Args:
            conf (dict): the "photoalbum" section of the configuration file
            remote (str): the path of the remote (server) side
            local (str): the path of the local (client) side
            manifest (dict): what the server had after the last sync
        Returns:
            list: the plan
        """
        # 13.7: the server is the source of truth, but local data is
        # never thrown away:
        #   * the server has the file - the pull takes care of it;
        #   * the server has no such file - it was created locally (or
        #     changed locally after a server deletion): push it up;
        #   * the server had the file at the last sync (manifest) and
        #     deleted it since, while the local copy is untouched: the
        #     deletion is mirrored locally.
        # A file is deleted locally only when it is listed in the
        # manifest, so an empty server or a wrong sync.storagePath
        # cannot wipe the local storage.
        allowVideo = s.sync.allowDownloadVideo(conf)
        view = s.pullVisible(conf, remote)
        rows = {'push': [], 'gone': [], 'warnings': []}
        for rel in sorted(local):
            if rel in remote:
                continue
            if allowVideo or not s.videoRel(rel):
                if manifest.get(rel) == local[rel]:
                    rows['gone'].append(rel)
                    continue
            rows['push'].append(rel)
        if manifest and not view:
            # the server storage has lost every file: mirroring that
            # would wipe the local copy, so nothing is deleted and the
            # files go up to the server instead
            rows['push'] += rows['gone']
            rows['push'].sort()
            rows['gone'] = []
            rows['warnings'].append(
                "хранилище на сервере пустое: локально ничего не удалено, "
                "на сервер уходят все локальные файлы (%d) - проверьте "
                "sync.host и sync.storagePath" % len(local))
        return rows


    def manifest(s, conf, excludes):
        """Returns the manifest.

        Args:
            conf (dict): the "photoalbum" section of the configuration file
            excludes (list): the patterns of the files to skip
        Returns:
            list: the manifest
        """
        # What the server has after the run, with the local size and
        # time: after a successful pull the local copy matches the
        # server, so the next run can tell a server deletion from a
        # local change (and never deletes a file the server never had)
        remote = s.remoteList(conf, excludes)
        local = s.localList(conf, excludes)
        rows = {}
        for rel, stat in local.items():
            if rel in remote:
                rows[rel] = stat
        return rows


    def trashPath(s, local):
        """Returns the trash path.

        Args:
            local (str): the path of the local (client) side
        Returns:
            str: the trash path
        """
        # .cache/sync_trash/<time>/: the files mirrored as deleted are
        # moved here instead of being unlinked, so a wrong sync.host
        # or sync.storagePath can be undone by hand
        return os.path.join(local, '.cache', 'sync_trash',
                            time.strftime('%Y%m%d-%H%M%S'))


    def pruneTrash(s, local):
        """Prunes the trash.

        Args:
            local (str): the path of the local (client) side
        """
        # Keep the five newest trash folders only
        root = os.path.join(local, '.cache', 'sync_trash')
        try:
            names = sorted(os.listdir(root))
        except OSError:
            return
        for name in names[:-5]:
            shutil.rmtree(os.path.join(root, name), ignore_errors=True)


    def deleteLocal(s, conf, rels):
        """Deletes the local.

        Args:
            conf (dict): the "photoalbum" section of the configuration file
            rels (list): the relative paths of the files
        Returns:
            int: the delete local
        """
        # Mirror the deletions the server made: the files are moved to
        # the trash and the folders that became empty are removed; the
        # storage root itself is never removed
        local = os.path.abspath(s.sync.localPath(conf))
        if not rels:
            return 0
        trash = s.trashPath(local)
        deleted = 0
        for rel in rels:
            path = os.path.join(local, rel.replace('/', os.sep))
            target = os.path.join(trash, rel.replace('/', os.sep))
            try:
                os.makedirs(os.path.dirname(target), exist_ok=True)
                shutil.move(path, target)
            except (OSError, shutil.Error) as e:
                s.log.err("can't move %s to the sync trash: %s" % (path, e))
                continue
            deleted += 1
            folder = os.path.dirname(path)
            while os.path.abspath(folder) != local:
                try:
                    os.rmdir(folder)
                except OSError:
                    break
                folder = os.path.dirname(folder)
        s.pruneTrash(local)
        return deleted



    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())
