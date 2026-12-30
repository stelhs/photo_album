import json
import os
import re
import select
import shlex
import shutil
import socket
import ssl
import subprocess
import time
import urllib.error
import urllib.request
from Exceptions import *
from common import *
from Task import Task
from ExternalChanges import ExternalChanges


class Sync():
    # 17.22: how long the client waits for the end of the long task of
    # the server and how often it asks (seconds)
    SITE_WAIT_MAX = 3600
    SITE_WAIT_STEP = 5

    # 17.14: the stages of a synchronization and their shares of the
    # common bar (relative numbers). Every stage always runs (an empty
    # one with its own text), so the bar goes from 0 to 100 once; the
    # shares of the two transfers are rebalanced by the real sizes as
    # soon as the comparison of the files is over
    PLAN = [('Проверка SSH-соединения', 2),
            ('Актуализация перед синхронизацией', 8),
            ('Сравнение файлов: локально и на сервере', 4),
            ('Отправка на сервер (клиент -> сервер)', 34),
            ('Удаление отправленных видео с клиента', 3),
            ('Получение с сервера (сервер -> клиент)', 34),
            ('Удаление лишних файлов', 3),
            ('Уведомление сервера о новых файлах', 1),
            ('Актуализация после синхронизации', 6)]
    # 13.7, 13.8: storage synchronisation with rsync over SSH.
    # The servers are set in configs/sync.conf, section "sync": a map
    # "name of the server" -> settings (7.2, 13.10):
    #   "role": "server" (default) - this machine is the server for
    #           that name: nothing to sync with, no "Synchronize";
    #   "role": "client" - this machine may synchronise with that
    #           server: the client takes the storage from it and sends
    #           up what the server does not have yet.
    # The server is the source of truth: on pull local files get the
    # server content, on push only the files the server has no such
    # file for are sent. Nothing is deleted locally just because the
    # server does not have it: local data goes up to the server, only
    # the deletions the server made since the last sync are mirrored
    # (SyncFiles.plan()).
    """The synchronisation service of the client role (13.7, 13.8, 18.x).

    Pulls the storage of the server over SSH with rsync (the server is
    the source of truth), pushes the files the server does not have
    yet, mirrors the deletions the server made and keeps the local
    manifest, so a local file is never deleted just because the server
    does not have it. Reads the rsync output with a timeout, so the
    task can be stopped while rsync is silent.
    """
    ROLES = ('server', 'client')
    # 7.2, 13.10: the keys of an old flat "sync" section (one server at
    # the top level); a section with them is read as one server named
    # 'default'
    FLAT_KEYS = set(['role', 'host', 'storagePath', 'user', 'localPath'])
    # Not synchronised: local derived and service files
    # (video posters live in .cache/posters, 4.7)
    # 17.9: no dot names are synchronized at all: rsync writes a file
    # to a temporary name next to the target (".<name>.XXXXXX") and a
    # killed transfer may leave one behind; it is not a part of the
    # storage and must never go to the other side
    COMMON_EXCLUDES = ['.*', '.cache', '.tmp', 'archives', 'audit.log',
                       'tree.json', 'blob_photo/metadata.json',
                       'blob_video/metadata.json']
    def __init__(s, pa):
        """Creates the object.

        Args:
            pa (Application): the application object: config, log, users,
                             albums, status and the UI
        """
        s._name = 'sync'
        s.pa = pa
        s.conf = pa.conf
        s.log = pa.log
        s.albums = pa.albums
        s.files = Sync.Files(s)
        # 17.9: the progress of the running task (the ssh commands of
        # the sync stop at once when the user presses "Stop")
        s.progress = None

    def name(s):
        return s._name

    def syncConf(s):
        """The servers of the "sync" section of the configuration (7.2).

        The section is a map "name of the server" -> settings; an old
        flat section (the settings of one server at the top level, as
        it was in photoalbum.conf) is read as one server named
        'default', so an old configuration keeps working.

        Returns:
            dict: the map "name of the server" -> its settings.
        """
        conf = s.conf.photoalbum.get('sync', {})
        if not isinstance(conf, dict):
            conf = {}
        if Sync.FLAT_KEYS & set(conf.keys()):
            return {'default': conf}
        return dict([(str(name), item) for name, item in conf.items()
                     if isinstance(item, dict)])

    def role(s, conf=None):
        """The role of this machine for one server of the section.

        Args:
            conf (dict): the settings of one server of the "sync"
                section; the default server is taken when None
        Returns:
            str: "client" when this machine may synchronise with that
                server, "server" otherwise.
        """
        if conf is None:
            conf = s.syncConf().get(s.defaultServer(), {})
        role = str(conf.get('role', 'server') or 'server').strip().lower()
        if role not in Sync.ROLES:
            return 'server'
        return role

    def serverNames(s):
        """The servers this machine may synchronise with (7.2, 13.10).

        Returns:
            list: the names of the entries of the "sync" section with
                the client role, in the order of the configuration.
        """
        names = []
        for name, conf in s.syncConf().items():
            if s.role(conf) == 'client':
                names.append(name)
        return names

    def defaultServer(s):
        """The name of the server the sync goes to by default.

        Returns:
            str: the first client entry of the "sync" section, '' when
                this machine has no server to synchronise with.
        """
        names = s.serverNames()
        return names[0] if names else ''

    def resolveServer(s, server=None):
        """The name of the server of a run or of a request (13.10).

        Args:
            server (str): the name given by the user or None.
        Returns:
            str: the name of the entry of the "sync" section.
        Raises:
            SyncError: there is no such server in the configuration.
        """
        servers = s.syncConf()
        if server is None or str(server) == '':
            name = s.defaultServer()
            if not name:
                return ''
            return name
        if str(server) not in servers:
            raise SyncError(
                "there is no server \"%s\" in the \"sync\" section of "
                "configs/sync.conf" % server)
        return str(server)

    def serverConf(s, server=None):
        """The settings of one server of the "sync" section.

        Args:
            server (str): the name of the server (the key of the
                section); the default server is taken when None.
        Returns:
            dict: the settings of that server.
        Raises:
            SyncError: there is no such server in the configuration.
        """
        servers = s.syncConf()
        name = s.resolveServer(server)
        conf = servers.get(name)
        if not isinstance(conf, dict):
            raise SyncError(
                "there is no server \"%s\" in the \"sync\" section of "
                "configs/sync.conf" % name)
        return conf

    def isClient(s):
        """Answers whether this machine can synchronise with a server.
        Returns:
            bool: True when the "sync" section has a client entry
        """
        return bool(s.serverNames())

    def boolValue(s, conf, key, default):
        """Returns the bool value.

        Args:
            conf (dict): the "photoalbum" section of the configuration file
            key (str): the key of the field
            default (any): the value that is taken when the option is absent
        Returns:
            bool: True or False: the answer of the check "bool value"
        """
        value = conf.get(key, default)
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in ('1', 'true', 'yes', 'on',
                                              'да')

    def allowDownloadVideo(s, conf=None):
        """Returns the allow download video.

        Args:
            conf (dict): the "photoalbum" section of the configuration file
        Returns:
            bool: True or False: the answer of the check "allow download video"
        """
        # true: videos are pulled from the server to the client too;
        # false (default): videos are never pulled, while videos
        # uploaded on the client are always pushed to the server.
        # The old key includeVideo is accepted as a fallback.
        if conf is None:
            conf = s.syncConf()
        if 'allowDownloadVideo' in conf:
            return s.boolValue(conf, 'allowDownloadVideo', False)
        if 'includeVideo' in conf:
            return s.boolValue(conf, 'includeVideo', False)
        return False

    def videoPatterns(s):
        """Returns the video patterns.
        Returns:
            list: the video patterns
        """
        # Names of video links excluded from a pull when videos are
        # not downloaded from the server (rsync patterns are case
        # sensitive, so the upper case spelling is listed as well)
        exts = sorted(getattr(s.albums.blobs, 'VIDEO_EXTS', []) or [])
        patterns = []
        for ext in exts:
            patterns.append('*.%s' % ext)
            patterns.append('*.%s' % ext.upper())
        return patterns

    # ----- the lock of the site on the server (17.10) -----

    def lockTimeout(s, conf=None):
        """How long the server keeps the site closed without a heartbeat.

        Args:
            conf (dict): the "sync" section of the configuration file
                (its own section when None).
        Returns:
            int: seconds; 60 by default, the site opens by itself when
                the client is gone and does not send a heartbeat.
        """
        if conf is None:
            conf = s.syncConf()
        try:
            value = int(conf.get('lockTimeout', 60))
        except (TypeError, ValueError):
            value = 60
        return value if value >= 10 else 60

    def lockInterval(s, conf=None):
        """How often the client sends the heartbeat of the lock.

        Args:
            conf (dict): the "sync" section of the configuration file
                (its own section when None).
        Returns:
            int: seconds, 20 by default and never more than a half of
                the timeout, so the lock does not drop between two
                heartbeats.
        """
        if conf is None:
            conf = s.syncConf()
        try:
            value = int(conf.get('lockInterval', 20))
        except (TypeError, ValueError):
            value = 20
        limit = s.lockTimeout(conf) // 2
        if value < 1:
            value = 1
        if value > limit:
            value = limit
        return value

    def lockPayload(s, conf, startedAt):
        """The content of the lock file the server reads (17.10).

        Args:
            conf (dict): the "sync" section of the configuration file.
            startedAt (int): unix time when the synchronization started.
        Returns:
            dict: until (the moment the lock ends without a new
                heartbeat), started, title and host (this machine).
        """
        moment = now()
        return {'until': int(moment) + s.lockTimeout(conf),
                # 17.10: the server counts the ttl from the moment the
                # file came, not from this clock: a wrong clock on the
                # client does not shorten (or lengthen) the lock
                'ttl': s.lockTimeout(conf),
                'started': int(startedAt or moment),
                'title': 'Синхронизация с клиентом',
                'host': socket.gethostname()}

    def putRemoteFile(s, conf, localFile, relName):
        """Copies one local file into the .cache/ of the server storage.

        Args:
            conf (dict): the "sync" section of the configuration file.
            localFile (str): the path of the local file to copy.
            relName (str): the name of the file inside .cache/.
        Returns:
            bool: True when the file is on the server.
        """
        remote = "%s:%s/.cache/%s" % (
            s.remoteAuthority(conf),
            str(conf.get('storagePath', '')).rstrip('/'), relName)
        try:
            s.remoteCacheDir(conf)
            cmd = [s.rsyncBinary(), '-a', '-e', ' '.join(s.sshArgs(conf)),
                   localFile, remote]
            code, out = s.runCommand(cmd, timeout=60)
        except StatusCancelled:
            raise
        except Exception as e:
            s.log.err("can't put %s on the server: %s" % (relName, e))
            return False
        if code != 0:
            s.log.err("can't put %s on the server: %s" % (
                relName, out.strip()[-300:]))
            return False
        return True

    def remoteCacheDir(s, conf):
        """Creates the .cache/ directory of the server storage.

        Args:
            conf (dict): the "sync" section of the configuration file.
        Returns:
            bool: True when the directory is there.
        """
        path = "%s/.cache" % str(conf.get('storagePath', '')).rstrip('/')
        cmd = s.sshArgs(conf) + [s.remoteAuthority(conf),
                                 'mkdir -p %s' % shlex.quote(path)]
        try:
            code, out = s.runCommand(cmd, timeout=20)
        except StatusCancelled:
            raise
        except Exception as e:
            s.log.err("can't create the remote .cache: %s" % e)
            return False
        return code == 0

    def removeRemoteFile(s, conf, relName):
        """Removes one file from the .cache/ of the server storage.

        Args:
            conf (dict): the "sync" section of the configuration file.
            relName (str): the name of the file inside .cache/.
        Returns:
            bool: True when the file is gone.
        """
        path = "%s/.cache/%s" % (
            str(conf.get('storagePath', '')).rstrip('/'), relName)
        cmd = s.sshArgs(conf) + [s.remoteAuthority(conf),
                                 'rm -f %s' % shlex.quote(path)]
        try:
            code, out = s.runCommand(cmd, timeout=20)
        except StatusCancelled:
            raise
        except Exception as e:
            s.log.err("can't remove %s on the server: %s" % (relName, e))
            return False
        if code != 0:
            s.log.err("can't remove %s on the server: %s" % (
                relName, out.strip()[-300:]))
            return False
        return True

    def sendLock(s, conf, startedAt):
        """Sends one heartbeat of the site lock to the server (17.10).

        Args:
            conf (dict): the "sync" section of the configuration file.
            startedAt (int): unix time when the synchronization started.
        Returns:
            bool: True when the server has the fresh lock file.
        """
        cacheDir = s.albums.cacheDirPath()
        localFile = os.path.join(cacheDir, ExternalChanges.LOCK_NAME + '.tmp')
        try:
            os.makedirs(cacheDir, exist_ok=True)
            content = json.dumps(s.lockPayload(conf, startedAt),
                                 ensure_ascii=False)
            with open(localFile, 'w', encoding='utf-8') as f:
                f.write(content)
        except OSError as e:
            s.log.err("can't write the sync lock: %s" % e)
            return False
        try:
            return s.putRemoteFile(conf, localFile,
                                   ExternalChanges.LOCK_NAME)
        finally:
            try:
                os.remove(localFile)
            except OSError:
                pass

    def releaseLock(s, conf):
        """Tells the server that the synchronization is over (17.10).

        The site opens at once; when the message is lost the server
        opens the site by itself when the lock expires.

        Args:
            conf (dict): the "sync" section of the configuration file.
        Returns:
            bool: True when the lock file is removed from the server.
        """
        return s.removeRemoteFile(conf, ExternalChanges.LOCK_NAME)

    def startLock(s, conf, startedAt=None):
        """Closes the site on the server for the time of the sync.

        The first heartbeat is sent at once and then every
        lockInterval() seconds: the lock has a watchdog on the server
        side, so a broken client never closes the site forever.

        Args:
            conf (dict): the "sync" section of the configuration file.
            startedAt (int or None): unix time when the sync started.
        Returns:
            Task or None: the periodic task of the heartbeat, None when
                the lock could not be sent.
        """
        if startedAt is None:
            startedAt = now()
        old = Task.taskByName('periodic_task_%s' % s.lockTaskName())
        if old is not None:
            try:
                old.remove()
            except Task.Err:
                pass
        if not s.sendLock(conf, startedAt):
            s.log.err("sync lock was not sent: the site stays open")
            return None
        interval = s.lockInterval(conf) * 1000

        def beat():
            try:
                s.sendLock(conf, startedAt)
            except Exception as e:
                s.log.err("sync lock heartbeat error: %s" % e)

        task = Task.setPeriodic(s.lockTaskName(), interval, beat)
        s.log.info("sync lock: the site is closed on %s for %d s "
                   "(heartbeat every %d s)" % (
                       s.remoteAuthority(conf), s.lockTimeout(conf),
                       s.lockInterval(conf)))
        return task

    def lockTaskName(s):
        """The name of the periodic task of the lock heartbeat.

        Returns:
            str: the task name.
        """
        return 'sync_lock'

    def stopLock(s, task, conf):
        """Opens the site on the server after the synchronization.

        Args:
            task (Task or None): the heartbeat task of startLock().
            conf (dict): the "sync" section of the configuration file.
        Returns:
            None: the method stops the heartbeat, releases the lock
                and returns nothing.
        """
        if task is not None:
            try:
                task.remove()
            except Task.Err as e:
                s.log.err("can't stop the sync lock heartbeat: %s" % e)
        if s.releaseLock(conf):
            s.log.info("sync lock: released on %s" % s.remoteAuthority(conf))

    def localPath(s, conf=None):
        """Returns the local path.

        Args:
            conf (dict): the "photoalbum" section of the configuration file
        Returns:
            str: the local path
        """
        if conf is None:
            conf = s.syncConf()
        value = str(conf.get('localPath', '') or '').strip()
        if not value:
            return s.albums.storageDir()
        if not os.path.isabs(value):
            value = os.path.join(s.albums.storageDir(), value)
        return os.path.abspath(value)

    def remoteAuthority(s, conf):
        """Returns the remote authority.

        Args:
            conf (dict): the "photoalbum" section of the configuration file
        Returns:
            str: the remote authority
        """
        host = str(conf.get('host', '') or '').strip()
        user = str(conf.get('user', '') or '').strip()
        return "%s@%s" % (user, host) if user else host

    def checkConfig(s, conf=None):
        """Checks the config.

        Args:
            conf (dict): the "photoalbum" section of the configuration file
        Returns:
            list: the check config
        """
        if conf is None:
            conf = s.syncConf()
        host = str(conf.get('host', '') or '').strip()
        remotePath = str(conf.get('storagePath', '') or '').strip()
        missing = []
        if not host:
            missing.append('sync.host')
        if not remotePath:
            missing.append('sync.storagePath')
        if missing:
            raise SyncError(
                "sync is not configured: set %s in configs/sync.conf"
                % ', '.join(missing))
        return conf

    def configured(s, server=None):
        """Whether the synchronisation settings are filled in (13.8).

        Args:
            server (str): the name of the server of the "sync"
                section; the default server is taken when None, and
                then the answer is True when at least one client server
                is configured.
        Returns:
            bool: True when host and storagePath are set.
        """
        try:
            if server is None or str(server) == '':
                names = s.serverNames()
                if not names:
                    return False
                return any(s.configured(name) for name in names)
            s.checkConfig(s.serverConf(server))
            return True
        except SyncError:
            return False

    def statePath(s, server=None):
        """The path of the state file of one server (13.8, 13.10).

        Every server keeps its own manifest: the files the server had
        at the last sync differ from server to server. An old flat
        configuration keeps the file .cache/sync.json.

        Args:
            server (str): the name of the server of the "sync"
                section; the default server is taken when None.
        Returns:
            str: the path of the state file of that server.
        """
        name = s.resolveServer(server) if server is None or \
            str(server) == '' else str(server)
        if name in ('', 'default'):
            fileName = 'sync.json'
        else:
            safe = re.sub(r'[^A-Za-z0-9_.-]', '_', name)
            fileName = 'sync.%s.json' % safe
        return os.path.join(s.albums.cacheDirPath(), fileName)

    def readState(s, server=None):
        """Reads the state of one server.

        Args:
            server (str): the name of the server; the default server is
                taken when None.
        Returns:
            dict: the stored state (lastSync, files), empty when there
                is no state file or it is broken.
        """
        try:
            with open(s.statePath(server), 'r', encoding='utf-8') as f:
                data = json.load(f)
        except Exception:
            return {}
        return data if isinstance(data, dict) else {}

    def writeState(s, lastSync, files=None, server=None):
        """Writes the state of one server.

        Args:
            lastSync (int or None): the unix time of the last synchronization
            files (list): the files of the tree
            server (str): the name of the server; the default server is
                taken when None.
        """
        # The state keeps the time of the sync and the manifest: every
        # file the server had at that moment. A later run mirrors only
        # the deletions of these files, so a file that was never on the
        # server is never deleted locally.
        data = {'lastSync': lastSync}
        if isinstance(files, dict):
            data['files'] = files
        # 17.9: the flag of a push the server was not told about yet
        # (setNotifyPending) survives the rewrite of the state
        if s.readState(server).get('notifyPending'):
            data['notifyPending'] = True
        s.writeStateFile(data, server)

    def writeStateFile(s, data, server=None):
        """Writes the state file of one server atomically (17.9).

        The file is written to a neighbour temporary name and renamed
        over the target (filePutAtomic): a killed process never leaves
        a half-written state (a broken state is read as empty and the
        manifest of the last sync would be lost).

        Args:
            data (dict): the state of the server: lastSync, files,
                notifyPending.
            server (str): the name of the server; the default server is
                taken when None.
        Returns:
            bool: True when the file is written.
        """
        try:
            filePutAtomic(s.statePath(server),
                          json.dumps(data, ensure_ascii=False))
            return True
        except FileError as e:
            s.log.err("can't write sync state: %s" % e)
            return False

    def setNotifyPending(s, server=None, pending=True):
        """Remembers that the server was not told about the push (17.9).

        The client asks the server to actualize its storage after a
        push (notifyServer). If the run is killed between the push and
        that request, the next run has nothing to push (the server has
        the files), so without the flag the server would never learn
        about them and they would not appear in the album. The flag is
        written before the push and taken off only after the server
        took the request (or the request file is in place).

        Args:
            server (str): the name of the server; the default server is
                taken when None.
            pending (bool): True - the server has to be told; False -
                the server was told.
        Returns:
            None: the method changes the stored data.
        """
        data = dict(s.readState(server))
        if pending:
            if data.get('notifyPending'):
                return
            data['notifyPending'] = True
        else:
            if not data.get('notifyPending'):
                return
            data.pop('notifyPending', None)
        s.writeStateFile(data, server)


    def info(s, server=None):
        """The synchronisation settings for the status page (13.8, 13.10).

        Args:
            server (str): the name of the server of the "sync"
                section; the default server is taken when None.
        Returns:
            dict: role ("client" when this machine has at least one
                server to synchronise with), configured, the list of the
                servers, the default server name and the settings of the
                chosen one.
        """
        servers = s.syncConf()
        rows = [s.serverRow(name, servers[name]) for name in servers]
        name = s.resolveServer(server) if server is None or \
            str(server) == '' else str(server)
        conf = servers.get(name, {})
        if not isinstance(conf, dict):
            conf = {}
        return {'role': 'client' if s.isClient() else 'server',
                'configured': (s.configured(name) if name
                               else s.configured()),
                'servers': rows,
                'default': s.defaultServer(),
                'server': name,
                'host': str(conf.get('host', '') or '').strip(),
                'user': str(conf.get('user', '') or '').strip(),
                'port': s.sshPort(conf),
                'storagePath': str(conf.get('storagePath', '') or '').strip(),
                'localPath': s.localPath(conf) if conf else '',
                'allowDownloadVideo': s.allowDownloadVideo(conf)}

    def serverRow(s, name, conf):
        """One row of the list of the servers for the interface.

        Args:
            name (str): the name of the server (the key of the "sync"
                section).
            conf (dict): the settings of that server.
        Returns:
            dict: name, role, configured, host, user, port, storagePath.
        """
        role = s.role(conf)
        return {'name': str(name),
                'role': role,
                'configured': (s.configured(str(name)) if role == 'client'
                               else False),
                'host': str(conf.get('host', '') or '').strip(),
                'user': str(conf.get('user', '') or '').strip(),
                'port': s.sshPort(conf),
                'storagePath': str(conf.get('storagePath', '') or '').strip()}

    def excludes(s, conf, push=False):
        """Returns the excludes.

        Args:
            conf (dict): the "photoalbum" section of the configuration file
            push (bool): True to send the files from the client to the server,
                         False to pull them
        Returns:
            list: the excludes
        """
        # Push (client -> server) always sends videos: nothing about
        # blob_video is excluded there. Pull (server -> client) skips
        # videos when allowDownloadVideo is off: the blob directory
        # and the video links inside folders stay untouched locally.
        items = list(Sync.COMMON_EXCLUDES)
        if not push and not s.allowDownloadVideo(conf):
            items.append('blob_video')
            items += s.videoPatterns()
        for item in (conf.get('excludes') or []):
            item = str(item).strip()
            if item and item not in items:
                items.append(item)
        return items

    def sshPort(s, conf):
        """Returns the ssh port.

        Args:
            conf (dict): the "photoalbum" section of the configuration file
        Returns:
            str: the ssh port
        """
        return str(conf.get('port', '') or '').strip() or '22'

    def sshAddress(s, conf):
        """Returns the ssh address.

        Args:
            conf (dict): the "photoalbum" section of the configuration file
        Returns:
            str: the ssh address
        """
        return "%s:%s" % (s.remoteAuthority(conf), s.sshPort(conf))

    def sshHint(s, conf, text):
        """Returns the ssh hint.

        Args:
            conf (dict): the "photoalbum" section of the configuration file
            text (str): the text to work with
        Returns:
            str: the ssh hint
        """
        # Human readable hints for typical rsync/ssh failures
        low = str(text or '').lower()
        address = s.sshAddress(conf)
        if ('kex_exchange_identification' in low or
                'connection closed by remote host' in low or
                'connection reset by peer' in low or
                'banner exchange' in low or
                'invalid packet' in low):
            return ("SSH connection to %s failed: the port is not an "
                    "SSH server - set sync.port to the SSH port "
                    "(usually 22, the web port is not SSH) and check "
                    "sync.host, sync.user and sync.sshKey" % address)
        if ('permission denied' in low or 'publickey' in low or
                'no supported authentication' in low):
            return ("SSH login to %s is rejected: install the key "
                    "(ssh-copy-id %s) or set sync.sshKey" % (
                        address, s.remoteAuthority(conf)))
        if ('no route to host' in low or
                'connection timed out' in low or
                'could not resolve' in low or
                'name or service not known' in low or
                'network is unreachable' in low):
            return "host %s is unreachable or unknown" % address
        if 'rsync: command not found' in low or 'rsync not found' in low:
            return ("rsync is not installed on the server %s"
                    % s.remoteAuthority(conf))
        if ('no such file or directory' in low and
                str(conf.get('storagePath', '')) in low):
            return ("storage path %s does not exist on the server"
                    % conf.get('storagePath', ''))
        return ''

    def sshArgs(s, conf):
        """Returns the ssh args.

        Args:
            conf (dict): the "photoalbum" section of the configuration file
        Returns:
            list: the ssh args
        """
        args = ['ssh', '-o', 'BatchMode=yes',
                '-o', 'StrictHostKeyChecking=accept-new',
                '-o', 'ConnectTimeout=10']
        port = str(conf.get('port', '') or '').strip()
        if port:
            args += ['-p', port]
        key = str(conf.get('sshKey', '') or '').strip()
        if key:
            args += ['-i', os.path.expanduser(key)]
        return args

    def runCommand(s, cmd, timeout=20, progress=None, errors='replace'):
        """Runs a short ssh or rsync command and stops it at once (17.9).

        The command is read while it runs, so the "Stop" button of the
        task cancels it at the same moment: an ssh to a silent host
        never keeps the task stopping for the whole connect timeout.

        Args:
            cmd (list): the command and its arguments.
            timeout (int): how many seconds to wait for the command.
            progress (StatusProgress): the progress of the running
                task; the progress of run() is taken when None.
            errors (str): how the output bytes are decoded.
        Returns:
            tuple: (int: the exit code, str: the output); the code is
                -1 when the command did not finish in time.
        """
        if progress is None:
            progress = s.progress
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT,
                                    stdin=subprocess.DEVNULL)
        except OSError as e:
            raise SyncError("can't run %s: %s" % (cmd[0], e))
        fd = proc.stdout.fileno()
        deadline = time.time() + max(1, int(timeout))
        chunks = []
        try:
            while True:
                ready = select.select([fd], [], [], 0.2)[0]
                if ready:
                    chunk = os.read(fd, 8192)
                    if not chunk:
                        break
                    chunks.append(chunk)
                    continue
                if progress:
                    progress.checkCancelled()
                if proc.poll() is not None:
                    break
                if time.time() > deadline:
                    # the command is silent and late: kill it, the
                    # caller turns -1 into its own timeout message
                    s.killProcess(proc)
                    s.drainOutput(fd, chunks)
                    return -1, b''.join(chunks).decode('utf-8', errors)
        except StatusCancelled:
            # 17.9: the user stopped the task - the process is killed
            # at once, the caller gets StatusCancelled
            s.killProcess(proc)
            raise
        s.drainOutput(fd, chunks)
        return proc.wait(), b''.join(chunks).decode('utf-8', errors)

    def killProcess(s, proc):
        """Kills a child process and waits for it (17.9).

        Args:
            proc (subprocess.Popen): the running child process.
        Returns:
            None: the method kills the process and returns nothing.
        """
        try:
            proc.kill()
        except OSError:
            pass
        try:
            proc.wait(timeout=5)
        except Exception:
            pass

    def drainOutput(s, fd, chunks):
        """Reads what is left in the pipe of a finished command.

        Args:
            fd (int): the file descriptor of the output pipe.
            chunks (list): the output read so far, appended in place.
        Returns:
            None: the method reads the rest of the output and returns
                nothing.
        """
        while True:
            ready = select.select([fd], [], [], 0.1)[0]
            if not ready:
                return
            try:
                chunk = os.read(fd, 8192)
            except OSError:
                return
            if not chunk:
                return
            chunks.append(chunk)

    def checkSsh(s, conf):
        """Checks the ssh.

        Args:
            conf (dict): the "photoalbum" section of the configuration file
        """
        # Quick SSH check before any transfer: gives a clear error
        # (wrong port, rejected key, unreachable host) instead of a
        # silent rsync hang when the port is not an SSH server
        cmd = s.sshArgs(conf) + ['-o', 'ServerAliveInterval=5',
                                 s.remoteAuthority(conf), 'echo ok']
        try:
            code, text = s.runCommand(cmd, timeout=20)
        except StatusCancelled:
            # 17.9: "Stop" kills the ssh at once instead of waiting up
            # to the whole connect timeout of the silent host
            raise
        except OSError as e:
            raise SyncError("can't run ssh: %s" % e)
        if code == -1:
            raise SyncError(
                "SSH connection to %s timed out: the host does not "
                "answer as an SSH server - check sync.host and "
                "sync.port (SSH is usually 22, the web port is not "
                "SSH)" % s.sshAddress(conf))
        out = (text or '').strip()
        if code != 0 or 'ok' not in out:
            hint = s.sshHint(conf, out)
            message = "SSH check to %s failed: %s" % (
                s.sshAddress(conf), out[-300:])
            if hint:
                message += ". " + hint
            raise SyncError(message)
        s.log.info("sync: ssh %s ok" % s.sshAddress(conf))

    def rsyncBinary(s):
        """Returns the rsync binary.
        Returns:
            str: the rsync binary
        """
        found = shutil.which('rsync')
        if not found:
            raise SyncError("rsync is not installed (needed for sync)")
        return found

    def tempDir(s, conf):
        """The scratch directory of the transfer (17.9).

        rsync writes a file to a temporary name and renames it when the
        whole file has arrived. A killed or stopped transfer must not
        leave the temporary files inside the storage (album folders,
        blob directories): the scratch files go to .cache/sync_tmp of
        the local storage, which is not synchronized at all, and the
        directory is wiped at the start of every run.

        Args:
            conf (dict): the settings of the server to synchronise with
        Returns:
            str: the path of the scratch directory.
        """
        local = s.localPath(conf).rstrip('/\\')
        return os.path.join(local, '.cache', 'sync_tmp')

    def clearTempDir(s, conf):
        """Wipes and recreates the scratch directory (17.9).

        Args:
            conf (dict): the settings of the server to synchronise with
        Returns:
            str: the path of the scratch directory.
        """
        path = s.tempDir(conf)
        try:
            shutil.rmtree(path, ignore_errors=True)
        except Exception:
            pass
        try:
            os.makedirs(path, exist_ok=True)
        except OSError as e:
            s.log.err("can't create the sync temp dir %s: %s" % (path, e))
        return path

    def buildCommand(s, conf, push=False):
        """Builds the command.

        Args:
            conf (dict): the "photoalbum" section of the configuration file
            push (bool): True to send the files from the client to the server,
                         False to pull them
        Returns:
            list: the build command
        """
        # push=True: local -> server (only the files the server has no
        #   such file for, the list goes through --files-from);
        # push=False: server -> local. The pull uses no --delete: a
        #   local file the server does not have must never disappear
        #   by itself, the mirrored deletions are explicit
        #   (SyncFiles.deleteLocal()).
        rsync = s.rsyncBinary()
        remote = "%s:%s/" % (s.remoteAuthority(conf),
                             str(conf.get('storagePath', '')).rstrip('/'))
        local = s.localPath(conf).rstrip('/') + '/'
        if push:
            src, dst = local, remote
        else:
            src, dst = remote, local
        cmd = [rsync, '-a', '--no-inc-recursive', '--info=progress2',
               # 17.12: the names of the files go to the window of the
               # task: what is being copied right now
               '--info=name', '--stats',
               '-e', ' '.join(s.sshArgs(conf))]
        if push:
            cmd += ['--ignore-existing']
        else:
            # 17.9: the partial files of a killed pull stay outside the
            # storage (see Sync.tempDir)
            cmd += ['--temp-dir', s.tempDir(conf)]
        for item in s.excludes(conf, push=push):
            cmd += ['--exclude=%s' % item]
        cmd += [src, dst]
        return cmd

    def pushBytes(s, conf, files):
        """Returns the push bytes.

        Args:
            conf (dict): the "photoalbum" section of the configuration file
            files (list): the files of the tree
        Returns:
            int: the push bytes
        """
        # Total size of the files going to the server (progress line)
        local = s.localPath(conf)
        total = 0
        for rel in files:
            try:
                total += os.lstat(os.path.join(local, rel)).st_size
            except OSError:
                pass
        return total

    def run(s, progress=None, server=None):
        """Runs the synchronisation with one server (13.7, 13.8, 13.10).

        Args:
            progress (StatusProgress): the progress of the running task: it
                                       reports the steps and stops the task on
                                       cancel
            server (str): the name of the server of the "sync" section;
                the default server is taken when None
        Returns:
            dict: the counters of the run, its server name, host,
                storagePath, localPath, duration and allowDownloadVideo
        """
        name = s.resolveServer(server)
        if not name:
            raise SyncError(
                "sync is disabled for the server role: set "
                "\"role\": \"client\" for a server in the \"sync\" "
                "section of configs/sync.conf")
        conf = s.serverConf(name)
        if s.role(conf) != 'client':
            raise SyncError(
                "sync is disabled for the server role: set "
                "\"role\": \"client\" for \"%s\" in the \"sync\" "
                "section of configs/sync.conf" % name)
        conf = s.checkConfig(conf)
        local = s.localPath(conf)
        os.makedirs(local, exist_ok=True)
        if progress:
            progress.reset()
            # 17.14: the shares of the whole synchronization are known
            # before the work starts
            progress.plan(s.PLAN)
            progress.beginPhase("Проверка SSH-соединения",
                                text=s.sshAddress(conf))
        s.progress = progress
        try:
            s.checkSsh(conf)
            # 17.22: the server does not actualize while the client
            # writes into its storage: the client waits for the end of
            # the task of the server first
            s.waitServerIdle(conf, progress)
            if progress:
                progress.endPhase('done', text="Соединение с %s есть" % (
                    s.sshAddress(conf)))
            # 17.10: the server closes its site while the files are
            # moved; the lock is a heartbeat, so a broken client cannot
            # leave the site closed and the "finish" message opens it
            # at once
            startedAt = now()
            lockTask = s.startLock(conf, startedAt)
            try:
                result = s.runWork(conf, progress, startedAt, name)
            finally:
                s.stopLock(lockTask, conf)
        finally:
            s.progress = None
        return result

    def runWork(s, conf, progress, startedAt, server=None):
        """The transfers of one synchronization run (inside the lock).

        Args:
            conf (dict): the settings of the server to synchronise with.
            progress (StatusProgress): the progress of the running task.
            startedAt (int): unix time when the synchronization started.
            server (str): the name of the server of the "sync" section.
        Returns:
            dict: what was downloaded, uploaded and deleted.
        """
        local = s.localPath(conf)
        remoteName = "%s:%s" % (s.remoteAuthority(conf),
                                str(conf.get('storagePath', '')).rstrip('/'))
        # 17.9: the scratch files of a pull that was killed or stopped
        # are wiped: nothing temporary ever stays in the storage
        s.clearTempDir(conf)
        if progress:
            # 17.12: every part of the sync is a phase of its own; the
            # actualization inside it goes one level deeper
            progress.beginPhase("Актуализация перед синхронизацией")
        s.albums.actualize(progress)
        if progress:
            progress.endPhase('done')
        state = s.readState(server)
        # 17.9: a previous run pushed the files but did not manage to
        # ask the server for actualization (stopped or killed in
        # between): the flag makes the next run tell it, otherwise the
        # server would never learn about those files
        notifyPending = bool(state.get('notifyPending'))
        manifest = state.get('files')
        if not isinstance(manifest, dict):
            # an old state file has no manifest: nothing is deleted
            # locally on this run, the local files go up instead
            manifest = {}
        if progress:
            progress.beginPhase("Сравнение файлов: локально и на сервере")
        pushExcludes = s.excludes(conf, push=True)
        remote = s.files.remoteList(conf, pushExcludes)
        localFiles = s.files.localList(conf, pushExcludes)
        plan = s.files.plan(conf, remote, localFiles, manifest)
        for warning in plan['warnings']:
            if progress:
                progress.addWarning(warning)
        pullNames = [rel for rel in remote if rel not in plan['gone'] and
                     (rel not in localFiles or
                      localFiles[rel][0] != remote[rel])]
        pullBytes = sum(remote.get(rel, 0) for rel in pullNames)
        pushBytes = s.pushBytes(conf, plan['push']) if plan['push'] else 0
        if progress:
            # 17.14: both transfer stages take the share they had,
            # split by the real sizes of the data
            progress.rebalance({
                'Отправка на сервер (клиент -> сервер)':
                    max(float(pushBytes), 1.0),
                'Получение с сервера (сервер -> клиент)':
                    max(float(pullBytes), 1.0)})
            progress.endPhase(
                'done', text="Локально файлов %d, на сервере %d · "
                             "к отправке %d, к получению %d, удалено на "
                             "сервере %d" % (
                                 len(localFiles), len(remote),
                                 len(plan['push']), len(pullNames),
                                 len(plan['gone'])))
        push = {'files': 0, 'bytes': 0, 'deleted': 0}
        if plan['push']:
            # 17.9: the flag is written BEFORE the push: a run killed
            # between the push and the request to the server leaves it
            # set for the next run
            s.setNotifyPending(server, True)
            if progress:
                progress.beginPhase(
                    "Отправка на сервер (клиент -> сервер)",
                    total=len(plan['push']), bytesTotal=pushBytes,
                    fromPath=local, toPath=remoteName,
                    text="Файлов %d (%s)" % (len(plan['push']),
                                             humanSize(pushBytes)))
            push = s.runPhase("Отправка на сервер", conf, push=True,
                              progress=progress, filesFrom=plan['push'])
            if progress:
                progress.endPhase(
                    'done', text="Передано файлов %d (%s)" % (
                        push.get('files', 0),
                        humanSize(push.get('bytes', 0))))
        elif progress:
            progress.beginPhase(
                "Отправка на сервер (клиент -> сервер)", total=0,
                fromPath=local, toPath=remoteName,
                text="На сервере уже есть все локальные файлы")
            progress.endPhase('done')
        # 29.12: the client keeps no videos: the ones that went to the
        # server are removed here with all their links (the server is
        # the place the videos live in)
        # 17.9: not only the files of this push: a run killed after
        # the push left the videos here, the next run deletes every
        # video blob the server already has
        pushedVideos = s.uploadedVideoHashes(plan['push'])
        if not s.allowDownloadVideo(conf):
            pushedVideos = s.serverVideoHashes(remote, localFiles,
                                               pushedVideos)
        if progress:
            progress.beginPhase(
                "Удаление отправленных видео с клиента",
                total=len(pushedVideos),
                text="Видео, ушедших на сервер: %d" % len(pushedVideos))
        discarded = s.discardUploadedVideos(conf, pushedVideos, progress)
        if progress:
            progress.endPhase(
                'done', text="Удалено видео: %d (%s), ссылок: %d" % (
                    discarded.get('videos', 0),
                    humanSize(discarded.get('bytes', 0)),
                    discarded.get('links', 0)))
        if progress:
            progress.beginPhase(
                "Получение с сервера (сервер -> клиент)",
                total=len(pullNames), bytesTotal=pullBytes,
                fromPath=remoteName, toPath=local,
                text="Файлов %d (%s)" % (len(pullNames),
                                         humanSize(pullBytes)))
        pull = s.runPhase("Получение с сервера", conf, push=False,
                          progress=progress)
        if progress:
            progress.endPhase('done', text="Получено файлов %d (%s)" % (
                pull.get('files', 0), humanSize(pull.get('bytes', 0))))
        if progress:
            progress.beginPhase("Удаление лишних файлов",
                                total=len(plan['gone']),
                                text="Лишних файлов на сервере: %d" % (
                                    len(plan['gone'])))
        deleted = s.files.deleteLocal(conf, plan['gone'])
        if progress:
            progress.endPhase('done', text="Удалено локально: %d" % deleted)
        s.writeState(now(), s.files.manifest(conf,
                                             s.excludes(conf, push=False)),
                     server=server)
        if progress:
            progress.beginPhase("Уведомление сервера о новых файлах",
                                text="POST /api/actualize/request"
                                     if (push['files'] or notifyPending) else
                                     "Новых файлов нет")
        if push['files'] or notifyPending:
            # 13.9.2: the server is asked to actualize its storage by
            # an explicit request (no timer on the server); 17.9: the
            # flag of a previous push stays until the server took it
            if s.notifyServer(conf, progress):
                s.setNotifyPending(server, False)
        if progress:
            progress.endPhase('done')
        if progress:
            progress.beginPhase("Актуализация после синхронизации")
        s.albums.actualize(progress)
        if progress:
            progress.endPhase('done')
        result = {
            'server': str(server or ''),
            'downloadedFiles': pull['files'],
            'downloadedBytes': pull['bytes'],
            'uploadedFiles': push['files'],
            'uploadedBytes': push['bytes'],
            'deleted': deleted,
            'deletedVideos': discarded.get('videos', 0),
            'copied': pull['files'] + push['files'],
            'runs': 1 + (1 if plan['push'] else 0),
            'duration': now() - startedAt,
            'allowDownloadVideo': s.allowDownloadVideo(conf),
            'host': str(conf.get('host', '')),
            'localPath': local,
            'storagePath': str(conf.get('storagePath', ''))}
        if progress:
            progress.setMessage(
                "Синхронизация завершена за %d с: получено %d файлов "
                "(%s), отправлено %d файлов (%s), удалено локально %d, "
                "видео с клиента %d%s" % (
                    int(result['duration']),
                    result['downloadedFiles'],
                    humanSize(result['downloadedBytes']),
                    result['uploadedFiles'],
                    humanSize(result['uploadedBytes']),
                    result['deleted'],
                    result['deletedVideos'],
                    ('' if result['allowDownloadVideo'] else
                     ', видео с сервера не скачиваются')))
        return result

    def uploadedVideoHashes(s, pushed):
        """The video blobs of the push list (29.12).

        The files of the push are the paths of the storage: a video
        blob is "blob_video/<hash>.<ext>" with its metadata in
        "blob_video/<hash>.json". The links inside the albums are not
        needed here: every link of a video blob is removed together
        with the blob (Albums.deleteVideoBlobs).

        Args:
            pushed (list): the relative paths that went to the server.
        Returns:
            list: the sha256 hashes of the video blobs, in the order of
                the list, without repeats.
        """
        hashes = []
        for rel in (pushed or []):
            rel = str(rel or '')
            if not rel.startswith('blob_video/'):
                continue
            name = rel.split('/', 1)[1]
            hash = name.split('.')[0]
            if not re.match(r'^[0-9a-f]{64}$', hash or ''):
                continue
            if hash not in hashes:
                hashes.append(hash)
        return hashes

    def serverVideoHashes(s, remote, localFiles, hashes=None):
        """The video blobs that are on the server and still here (17.9).

        The client keeps no videos (29.12): every video blob the server
        already has is removed from the client after the push. It is
        not only the files of this run: a run that was stopped or
        crashed after the push left them here, and the next run has
        nothing to push (the server has the files) - without this the
        videos would stay on the client forever. A blob is named by its
        content hash, so the same path on both sides is the same file.

        Args:
            remote (dict): the files of the server (path -> size).
            localFiles (dict): the files of the client (path -> stat).
            hashes (list or None): the hashes known so far.
        Returns:
            list: the hashes of the video blobs to remove locally.
        """
        rows = list(hashes or [])
        for rel in sorted(remote or {}):
            if rel not in (localFiles or {}):
                continue
            for hash in s.uploadedVideoHashes([rel]):
                if hash not in rows:
                    rows.append(hash)
        return rows

    def discardUploadedVideos(s, conf, hashes, progress=None):
        """Removes the videos that went to the server from this machine.

        The client of the synchronization keeps no videos: after the
        push the blobs are removed from its storage with every link of
        every album, the metadata and the derived posters and
        thumbnails. Photos and everything else stay as they are.

        With allowDownloadVideo turned on the server sends the videos
        back at the next synchronization: the setting and the removal
        are opposite wishes, the setting wins (a warning is added to
        the task).

        Args:
            conf (dict): the settings of the server the files went to.
            hashes (list): the hashes of the video blobs that were
                pushed.
            progress (StatusProgress or None): the progress of the
                running task: it reports the steps and stops the task on
                cancel.
        Returns:
            dict: what was removed: videos, links, bytes, missing.
        """
        result = {'videos': 0, 'links': 0, 'bytes': 0, 'missing': 0}
        if not hashes:
            return result
        if s.allowDownloadVideo(conf) and progress:
            progress.addWarning(
                "видео удалены с клиента, но allowDownloadVideo включён: "
                "при следующей синхронизации они скачаются обратно")
        try:
            result = s.pa.albums.deleteVideoBlobs(hashes, progress)
        except StatusCancelled:
            raise
        except Exception as e:
            s.log.err("can't remove the uploaded videos: %s" % e)
            if progress:
                progress.addWarning(
                    "не удалось удалить отправленные видео: %s" % e)
            return result
        s.log.info("sync: removed %d videos (%d links, %s) the server has "
                   "now" % (result.get('videos', 0), result.get('links', 0),
                            humanSize(result.get('bytes', 0))))
        return result

    def notifyServer(s, conf, progress=None):
        """Asks the server to actualize its storage after a push (13.9).

        The explicit HTTP request of the client (13.9.2): the key and
        the address of the site live in .cache/actualize.json of the
        server storage and are read over the SSH channel. When the site
        cannot be reached (the web port is closed, no address in the
        storage data) the request file is left in .cache/ and the
        server starts the actualization at its next HTTP request. A
        notification error never breaks the synchronisation.

        Args:
            conf (dict): the settings of the server to synchronise with
            progress (StatusProgress): the progress of the running task
        Returns:
            bool: True when the server was asked.
        """
        try:
            if s.actualizeRequest(conf, progress):
                return True
        except StatusCancelled:
            raise
        except Exception as e:
            s.log.err("can't ask the server for actualization: %s" % e)
        return s.putActualizeFile(conf)

    def putActualizeFile(s, conf):
        """Leaves the actualize request file in the .cache of the server.

        Args:
            conf (dict): the settings of the server to synchronise with
        Returns:
            bool: True when the file is on the server.
        """
        try:
            localFile = os.path.join(s.albums.cacheDirPath(),
                                     ExternalChanges.REQUEST_NAME)
            os.makedirs(s.albums.cacheDirPath(), exist_ok=True)
            with open(localFile, 'w', encoding='utf-8') as f:
                f.write(str(now()))
            ok = s.putRemoteFile(conf, localFile,
                                 ExternalChanges.REQUEST_NAME)
            try:
                os.remove(localFile)
            except OSError:
                pass
            return ok
        except StatusCancelled:
            raise
        except Exception as e:
            s.log.err("can't leave the actualize request: %s" % e)
            return False

    def remoteFileText(s, conf, relName, progress=None):
        """Reads a small file of the .cache of the server storage.

        Args:
            conf (dict): the settings of the server to synchronise with
            relName (str): the name of the file inside .cache/.
            progress (StatusProgress): the progress of the running task
        Returns:
            str or None: the content of the file, None when it cannot
                be read.
        """
        path = "%s/.cache/%s" % (
            str(conf.get('storagePath', '')).rstrip('/'), relName)
        cmd = s.sshArgs(conf) + [s.remoteAuthority(conf),
                                 'cat %s' % shlex.quote(path)]
        code, out = s.runCommand(cmd, timeout=15, progress=progress)
        if code != 0:
            return None
        return out

    def actualizeRequest(s, conf, progress=None):
        """Asks the server to actualize over HTTP (13.9.2).

        The server keeps the key of its storage and the address of its
        site in .cache/actualize.json; the client reads the file over
        its SSH channel and sends POST /api/actualize/request with the
        X-Actualize-Key header.

        Args:
            conf (dict): the settings of the server to synchronise with
            progress (StatusProgress): the progress of the running task
        Returns:
            bool: True when the server took the request.
        """
        text = s.remoteFileText(conf, ExternalChanges.KEY_NAME,
                                progress=progress)
        if not text:
            return False
        target = s.siteTarget(conf, text=text)
        if not target:
            return False
        baseUrl, scheme, key = target
        url = "%s/api/actualize/request" % baseUrl
        request = urllib.request.Request(
            url, data=b'{}', method='POST',
            headers={'Content-Type': 'application/json',
                     'X-Requested-With': 'XMLHttpRequest',
                     ExternalChanges.HEADER: key})
        context = s.siteSslContext(scheme)
        if progress:
            progress.checkCancelled()
        try:
            with urllib.request.urlopen(request, timeout=10,
                                        context=context) as resp:
                resp.read()
        except Exception as e:
            s.log.err("can't ask %s for actualization: %s" % (url, e))
            return False
        s.log.info("sync: asked %s for actualization" % url)
        return True

    def siteTarget(s, conf, text=None, progress=None):
        """The address, the scheme and the key of the site of the server.

        The server keeps them in .cache/actualize.json of its storage;
        the client reads the file over its SSH channel (13.9.2).

        Args:
            conf (dict): the settings of the server to synchronise with.
            text (str or None): the content of the file when it is already
                read; None reads it over SSH.
            progress (StatusProgress): the progress of the running task.
        Returns:
            tuple or None: (base url without the trailing slash, scheme,
                key), None when the address or the key is not there.
        """
        if text is None:
            text = s.remoteFileText(conf, ExternalChanges.KEY_NAME,
                                    progress=progress)
        if not text:
            return None
        try:
            data = json.loads(text)
        except ValueError:
            return None
        if not isinstance(data, dict):
            return None
        key = str(data.get('key') or '')
        if not key:
            return None
        # 19.10: the site with a public address of its own (behind a
        # reverse proxy with TLS, web_public_url) names it in the key
        # file: requests go there, not to "host:port"
        publicUrl = str(data.get('url') or '').strip().rstrip('/')
        if publicUrl:
            return publicUrl, publicUrl.split('://', 1)[0], key
        port = data.get('port')
        scheme = str(data.get('scheme') or 'http')
        host = str(conf.get('host', '') or '').strip()
        if not port or not host:
            return None
        return "%s://%s:%s" % (scheme, host, port), scheme, key

    @staticmethod
    def siteSslContext(scheme):
        """The TLS settings of a request to the site of the server (19.10).

        Args:
            scheme (str): the scheme of the address ("http" or "https").
        Returns:
            ssl.SSLContext or None: the context of an https request with
                an own certificate, None for http.
        """
        if scheme != 'https':
            return None
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        return context

    def waitServerIdle(s, conf, progress=None):
        """Waits until the server finishes its long task (17.22).

        A server that is actualizing its storage must not be written to
        at the same time: the scan would see half of the new files and
        report broken links. The client asks the site of the server
        (GET /api/task, it needs no login) and waits while a long task
        runs; the stop button of the task stops the wait at once. A site
        that cannot be reached over HTTP is no reason to refuse the
        synchronization: the request file and the server lock protect
        the storage anyway.

        Args:
            conf (dict): the settings of the server to synchronise with.
            progress (StatusProgress): the progress of the running task.
        Returns:
            bool: True when the client had to wait.
        """
        target = s.siteTarget(conf, progress=progress)
        if not target:
            return False
        baseUrl, scheme, key = target
        url = "%s/api/task" % baseUrl
        context = s.siteSslContext(scheme)
        deadline = now() + Sync.SITE_WAIT_MAX
        waiting = False
        try:
            while True:
                if progress:
                    progress.checkCancelled()
                data = None
                try:
                    request = urllib.request.Request(
                        url, headers={'X-Requested-With':
                                      'XMLHttpRequest'})
                    with urllib.request.urlopen(request, timeout=10,
                                                context=context) as resp:
                        data = json.loads(resp.read().decode('utf-8'))
                except Exception as e:
                    s.log.info("sync: can't ask %s about its tasks (%s): "
                               "going on" % (url, e))
                    return waiting
                busy = isinstance(data, dict) and data.get('maintenance')
                if not busy:
                    break
                if not waiting:
                    waiting = True
                    if progress:
                        # 17.22: the stranger is not told what exactly is
                        # going on, the client shows a neutral line
                        progress.beginPhase(
                            "Ожидание сервера",
                            text="На сервере идёт длительная операция — "
                                 "ждём её окончания")
                if now() > deadline:
                    s.log.err("sync: the server is busy for too long, "
                              "going on")
                    break
                s.waitSecond(progress)
        finally:
            if waiting and progress:
                progress.endPhase('done', text="Сервер свободен")
        if waiting:
            s.log.info("sync: the server finished its task, going on")
        return waiting

    def waitSecond(s, progress=None):
        """Sleeps one step of the wait, ready to stop (17.22).

        Args:
            progress (StatusProgress): the progress of the running task.
        Returns:
            None: the method waits.
        """
        endAt = time.time() + Sync.SITE_WAIT_STEP
        while time.time() < endAt:
            if progress:
                progress.checkCancelled()
            time.sleep(0.2)

    def runPhase(s, label, conf, push=False, progress=None,
                 filesFrom=None):
        """Runs the phase.

        Args:
            label (str): the name of the phase for the progress message
            conf (dict): the "photoalbum" section of the configuration file
            push (bool): True to send the files from the client to the server,
                         False to pull them
            progress (StatusProgress): the progress of the running task: it
                                       reports the steps and stops the task on
                                       cancel
            filesFrom (list): the relative paths of the files to take
        Returns:
            dict: the run phase
        """
        # One rsync phase: parse --info=progress2 and --stats
        cmd = s.buildCommand(conf, push=push)
        if filesFrom is not None:
            cmd.append('--files-from=-')
        s.log.info("sync %s: %s" % (label, ' '.join(cmd)))
        if progress:
            # 17.12: the phase itself is opened by the caller; here only
            # the line of the phase moves on
            progress.setMessage("%s: подключение к %s..." % (
                label, s.sshAddress(conf)))
        state = {'percent': 0, 'total': 0, 'done': 0, 'files': 0,
                 'speed': '', 'eta': '', 'bytes': 0, 'bytesSent': 0,
                 'file': ''}
        stats = {'files': 0, 'bytes': 0, 'deleted': 0, 'total': 0,
                 'lines': [], 'rc': 0}
        try:
            proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                stdin=(subprocess.PIPE if filesFrom is not None
                       else subprocess.DEVNULL),
                text=True, errors='replace')
        except OSError as e:
            raise SyncError("can't start rsync: %s" % e)
        if filesFrom is not None:
            try:
                proc.stdin.write('\n'.join(filesFrom) + '\n')
                proc.stdin.close()
            except OSError as e:
                s.log.err("can't send file list to rsync: %s" % e)
        try:
            done = s.readRsync(proc, label, state, stats, progress)
        except StatusCancelled:
            # 17.9: the user stopped the task - the rsync process is
            # killed at once, the partial files stay in the storage
            try:
                proc.kill()
            except OSError:
                pass
            try:
                proc.wait(timeout=5)
            except Exception:
                pass
            raise
        rc = proc.wait()
        stats['rc'] = rc
        if rc != 0:
            tail = '; '.join(stats['lines'][-3:])
            hint = s.sshHint(conf, '\n'.join(stats['lines']))
            message = "rsync (%s) exited with code %d: %s" % (
                label, rc, tail)
            if hint:
                message += ". " + hint
            if progress:
                progress.setMessage("%s: ошибка (%s)" % (
                    label, hint or ("код %d" % rc)))
            raise SyncError(message)
        if progress:
            progress.setMessage(
                "%s: готово — файлов %d (%s), удалено %d" % (
                    label, stats['files'], humanSize(stats['bytes']),
                    stats['deleted']))
        s.log.info("sync %s done: files %d, bytes %d, deleted %d" % (
            label, stats['files'], stats['bytes'], stats['deleted']))
        return stats

    def readRsync(s, proc, label, state, stats, progress):
        """Reads the rsync.

        Args:
            proc (subprocess.Popen): the running rsync process to read from
            label (str): the name of the phase for the progress message
            state (dict): a plain dictionary with the stored state
            stats (dict): the counters collected so far
            progress (StatusProgress): the progress of the running task: it
                                       reports the steps and stops the task on
                                       cancel
        """
        # The progress lines of rsync (Sync.runPhase). The output is
        # read with a timeout: rsync is silent while it builds the
        # file list, and the "Stop" request must be noticed at once
        # (17.9), not only when the next progress line arrives
        fd = proc.stdout.fileno()
        pending = ''
        while True:
            ready = select.select([fd], [], [], 0.5)[0]
            if not ready:
                if progress:
                    progress.checkCancelled()
                if proc.poll() is not None:
                    break
                continue
            chunk = os.read(fd, 8192)
            if not chunk:
                break
            pending += chunk.decode('utf-8', 'replace')
            lines = re.split(r'[\r\n]', pending)
            pending = lines.pop()
            for line in lines:
                s.rsyncLine(line, label, state, stats, progress)
        s.rsyncLine(pending, label, state, stats, progress)


    def rsyncLine(s, line, label, state, stats, progress):
        """Returns the rsync line.

        Args:
            line (str): one line of the text to parse
            label (str): the name of the phase for the progress message
            state (dict): a plain dictionary with the stored state
            stats (dict): the counters collected so far
            progress (StatusProgress): the progress of the running task: it
                                       reports the steps and stops the task on
                                       cancel
        """
        # One line of the rsync output (Sync.readRsync)
        line = line.rstrip('\r\n')
        if not line.strip():
            return
        stats['lines'].append(line)
        if len(stats['lines']) > 200:
            del stats['lines'][:100]
        if s.parseProgress(line, state):
            s.updateProgress(label, state, progress)
            return
        if s.isFileName(line):
            # 17.12: rsync --info=name: the file it is copying now
            state['file'] = line.strip()
            if progress:
                progress.phaseFile(state['file'])
            return
        s.parseStat(line, stats)
        if progress and ('Number of' in line or 'Total' in line):
            progress.setMessage("%s: %s" % (label, line.strip()))

    def isFileName(s, line):
        """Answers whether the rsync line is the name of a file (17.12).

        Args:
            line (str): one line of the output of rsync.
        Returns:
            bool: True when the line is the name of the file that rsync
                copies now (--info=name), False for the messages and the
                statistics of rsync.
        """
        text = line.strip()
        if not text or '%' in text:
            return False
        for prefix in ('Number of ', 'Total ', 'sent ', 'total size ',
                       'Literal ', 'Matched ', 'File list ', 'created ',
                       'Created ', 'Deleted ', 'Times ', 'Transferring ',
                       'sending ', 'receiving ', 'delta-transmission ',
                       'done', 'rsync:', 'cannot ', 'skipping ',
                       'IO error', 'link_stat', 'total:'):
            if text.startswith(prefix):
                return False
        return ('/' in text) or ('.' in text)


    def parseProgress(s, line, state):
        """Parses the progress.

        Args:
            line (str): one line of the text to parse
            state (dict): a plain dictionary with the stored state
        Returns:
            bool: True or False: the answer of the check "parse progress"
        """
        # An rsync --info=progress2 line:
        # "  1,234,567  42%   12.34MB/s    0:01:23 (xfr#12, to-chk=34/128)"
        if '%' not in line or 'B/s' not in line:
            return False
        m = re.search(r'(\d+)%', line)
        if not m:
            return False
        state['percent'] = int(m.group(1))
        # 17.12: the number before the per cent is how many bytes have
        # been transferred so far
        m = re.search(r'^\s*([\d,]+)\s+\d+%', line)
        if m:
            try:
                state['bytes'] = int(m.group(1).replace(',', ''))
            except ValueError:
                state['bytes'] = 0
        m = re.search(r'to-chk=(\d+)/(\d+)', line)
        if m:
            left = int(m.group(1))
            total = int(m.group(2))
            state['total'] = total
            state['done'] = max(0, total - left)
        m = re.search(r'\(xfr#(\d+)', line)
        if m:
            state['files'] = int(m.group(1))
        m = re.search(r'([\d.]+[kMG]?B/s)', line)
        state['speed'] = m.group(1) if m else ''
        m = re.search(r'(\d+:\d+:\d+)\s*\(', line)
        state['eta'] = m.group(1) if m else ''
        return True

    def updateProgress(s, label, state, progress):
        """Updates the progress.

        Args:
            label (str): the name of the phase for the progress message
            state (dict): a plain dictionary with the stored state
            progress (StatusProgress): the progress of the running task: it
                                       reports the steps and stops the task on
                                       cancel
        """
        if not progress:
            return
        if state['total']:
            progress.setTotal(state['total'])
        if state['done']:
            progress.setCurrent(state['done'])
        if state.get('bytes'):
            # 17.12: the bytes go to the phase bar of the window
            delta = max(state['bytes'] - state.get('bytesSent', 0), 0)
            state['bytesSent'] = state['bytes']
            progress.phaseBytes(add=delta)
        if state.get('percent'):
            progress.phasePercent(state['percent'])
        parts = ["%s: %d%%" % (label, state['percent'])]
        if state['total']:
            parts.append("файлов %d из %d" % (state['done'], state['total']))
            left = max(state['total'] - state['done'], 0)
            parts.append("осталось файлов %d" % left)
        if state['files']:
            parts.append("передано %d" % state['files'])
        if state['speed']:
            parts.append(state['speed'])
        if state['eta']:
            parts.append("осталось %s" % state['eta'])
        progress.setMessage(', '.join(parts))

    def parseStat(s, line, stats):
        """Parses the stat.

        Args:
            line (str): one line of the text to parse
            stats (dict): the counters collected so far
        """
        # rsync --stats totals: numbers may have thousand separators
        # ("59,171 bytes")
        text = line.strip()
        try:
            raw = text.split(':', 1)[1].strip().split()[0]
            value = int(raw.replace(',', '').replace('.', ''))
        except (ValueError, IndexError):
            return
        if text.startswith('Number of regular files transferred:'):
            stats['files'] = value
        elif text.startswith('Number of deleted files:'):
            stats['deleted'] = value
        elif text.startswith('Total transferred file size:'):
            stats['bytes'] = value
        elif text.startswith('Number of files:'):
            stats['total'] = value




    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())

from Sync_Files import SyncFiles
Sync.Files = SyncFiles
