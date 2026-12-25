import json
import os
import re
import select
import shlex
import shutil
import socket
import subprocess
from Exceptions import *
from common import *
from Task import Task
from ExternalChanges import ExternalChanges


class Sync():
    # 13.7, 13.8: storage synchronisation with rsync over SSH.
    # The role is set in configs/photoalbum.conf, section "sync":
    #   "role": "server" (default) - server: nothing to sync with,
    #           there is no "Synchronize" button;
    #   "role": "client" - client: takes the storage from the server
    #           and sends up what the server does not have yet.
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
    # Not synchronised: local derived and service files
    # (video posters live in .cache/posters, 4.7)
    COMMON_EXCLUDES = ['.cache', '.tmp', 'archives', 'audit.log',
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

    def name(s):
        return s._name

    def syncConf(s):
        """Synchronizes the conf.
        Returns:
            dict: the sync conf
        """
        conf = s.conf.photoalbum.get('sync', {})
        if not isinstance(conf, dict):
            conf = {}
        return conf

    def role(s, conf=None):
        """Returns the role.

        Args:
            conf (dict): the "photoalbum" section of the configuration file
        Returns:
            str: the role
        """
        if conf is None:
            conf = s.syncConf()
        role = str(conf.get('role', 'server') or 'server').strip().lower()
        if role not in Sync.ROLES:
            return 'server'
        return role

    def isClient(s):
        """Answers whether the object is client.
        Returns:
            bool: True when the object is client
        """
        return s.role() == 'client'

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
            res = subprocess.run(cmd, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT,
                                 text=True, errors='replace')
        except Exception as e:
            s.log.err("can't put %s on the server: %s" % (relName, e))
            return False
        if res.returncode != 0:
            s.log.err("can't put %s on the server: %s" % (
                relName, (res.stdout or '').strip()[-300:]))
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
            res = subprocess.run(cmd, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT,
                                 stdin=subprocess.DEVNULL, text=True,
                                 errors='replace', timeout=20)
        except Exception as e:
            s.log.err("can't create the remote .cache: %s" % e)
            return False
        return res.returncode == 0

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
            res = subprocess.run(cmd, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT,
                                 stdin=subprocess.DEVNULL, text=True,
                                 errors='replace', timeout=20)
        except Exception as e:
            s.log.err("can't remove %s on the server: %s" % (relName, e))
            return False
        if res.returncode != 0:
            s.log.err("can't remove %s on the server: %s" % (
                relName, (res.stdout or '').strip()[-300:]))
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
                "sync is not configured: set %s in configs/photoalbum.conf"
                % ', '.join(missing))
        return conf

    def configured(s):
        """Returns the configured.
        Returns:
            bool: True or False: the answer of the check "configured"
        """
        try:
            s.checkConfig()
            return True
        except SyncError:
            return False

    def statePath(s):
        """Returns the state path.
        Returns:
            str: the state path
        """
        return os.path.join(s.albums.cacheDirPath(), 'sync.json')

    def readState(s):
        """Reads the state.
        Returns:
            dict: the read state
        """
        try:
            with open(s.statePath(), 'r', encoding='utf-8') as f:
                data = json.load(f)
        except Exception:
            return {}
        return data if isinstance(data, dict) else {}

    def writeState(s, lastSync, files=None):
        """Writes the state.

        Args:
            lastSync (int or None): the unix time of the last synchronization
            files (list): the files of the tree
        """
        # The state keeps the time of the sync and the manifest: every
        # file the server had at that moment. A later run mirrors only
        # the deletions of these files, so a file that was never on the
        # server is never deleted locally.
        data = {'lastSync': lastSync}
        if isinstance(files, dict):
            data['files'] = files
        try:
            os.makedirs(s.albums.cacheDirPath(), exist_ok=True)
            with open(s.statePath(), 'w', encoding='utf-8') as f:
                json.dump(data, f)
        except OSError as e:
            s.log.err("can't write sync state: %s" % e)


    def info(s):
        """Returns the info.
        Returns:
            dict: the info
        """
        conf = s.syncConf()
        return {'role': s.role(conf),
                'configured': s.configured(),
                'host': str(conf.get('host', '') or '').strip(),
                'user': str(conf.get('user', '') or '').strip(),
                'storagePath': str(conf.get('storagePath', '') or '').strip(),
                'localPath': s.localPath(conf),
                'allowDownloadVideo': s.allowDownloadVideo(conf)}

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
            res = subprocess.run(cmd, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT,
                                 stdin=subprocess.DEVNULL, text=True,
                                 errors='replace', timeout=20)
        except subprocess.TimeoutExpired:
            raise SyncError(
                "SSH connection to %s timed out: the host does not "
                "answer as an SSH server - check sync.host and "
                "sync.port (SSH is usually 22, the web port is not "
                "SSH)" % s.sshAddress(conf))
        except OSError as e:
            raise SyncError("can't run ssh: %s" % e)
        out = (res.stdout or '').strip()
        if res.returncode != 0 or 'ok' not in out:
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
               '--stats', '-e', ' '.join(s.sshArgs(conf))]
        if push:
            cmd += ['--ignore-existing']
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

    def run(s, progress=None):
        """Runs the object.

        Args:
            progress (StatusProgress): the progress of the running task: it
                                       reports the steps and stops the task on
                                       cancel
        Returns:
            dict: the run
        """
        conf = s.syncConf()
        if s.role(conf) != 'client':
            raise SyncError(
                "sync is disabled for the server role: set "
                "\"role\": \"client\" in the \"sync\" section of "
                "configs/photoalbum.conf")
        conf = s.checkConfig(conf)
        local = s.localPath(conf)
        os.makedirs(local, exist_ok=True)
        if progress:
            progress.reset()
            progress.setMessage("Проверка SSH-соединения: %s" % (
                s.sshAddress(conf)))
        s.checkSsh(conf)
        # 17.10: the server closes its site while the files are moved;
        # the lock is a heartbeat, so a broken client cannot leave the
        # site closed and the "finish" message opens it at once
        startedAt = now()
        lockTask = s.startLock(conf, startedAt)
        try:
            result = s.runWork(conf, progress, startedAt)
        finally:
            s.stopLock(lockTask, conf)
        return result

    def runWork(s, conf, progress, startedAt):
        """The transfers of one synchronization run (inside the lock).

        Args:
            conf (dict): the "sync" section of the configuration file.
            progress (StatusProgress): the progress of the running task.
            startedAt (int): unix time when the synchronization started.
        Returns:
            dict: what was downloaded, uploaded and deleted.
        """
        local = s.localPath(conf)
        if progress:
            progress.setMessage("Актуализация перед синхронизацией")
        s.albums.actualize(progress)
        state = s.readState()
        manifest = state.get('files')
        if not isinstance(manifest, dict):
            # an old state file has no manifest: nothing is deleted
            # locally on this run, the local files go up instead
            manifest = {}
        if progress:
            progress.setMessage("Сравнение файлов: локально и на сервере")
        pushExcludes = s.excludes(conf, push=True)
        remote = s.files.remoteList(conf, pushExcludes)
        localFiles = s.files.localList(conf, pushExcludes)
        plan = s.files.plan(conf, remote, localFiles, manifest)
        for warning in plan['warnings']:
            if progress:
                progress.addWarning(warning)
        if progress:
            progress.setMessage(
                "Файлов: локально %d, на сервере %d, к отправке %d, "
                "удалено на сервере %d" % (
                    len(localFiles), len(remote), len(plan['push']),
                    len(plan['gone'])))
        push = {'files': 0, 'bytes': 0, 'deleted': 0}
        if plan['push']:
            if progress:
                progress.setMessage(
                    "Отправка на сервер: файлов %d (%s)" % (
                        len(plan['push']),
                        humanSize(s.pushBytes(conf, plan['push']))))
                progress.setTotal(len(plan['push']))
                progress.setCurrent(0)
            push = s.runPhase("Отправка на сервер", conf, push=True,
                              progress=progress, filesFrom=plan['push'])
        elif progress:
            progress.setMessage("Отправка на сервер: на сервере уже "
                                "есть все локальные файлы")
        pull = s.runPhase("Получение с сервера", conf, push=False,
                          progress=progress)
        if plan['gone'] and progress:
            progress.setMessage(
                "Удалено на сервере файлов: %d — переношу в корзину "
                ".cache/sync_trash" % len(plan['gone']))
        deleted = s.files.deleteLocal(conf, plan['gone'])
        s.writeState(now(), s.files.manifest(conf,
                                             s.excludes(conf, push=False)))
        if push['files']:
            # 13.9: new files are picked up by the server itself
            if progress:
                progress.setMessage("Уведомление сервера о новых "
                                    "файлах")
            s.notifyServer(conf)
        if progress:
            progress.reset()
            progress.setMessage("Актуализация после синхронизации")
        s.albums.actualize(progress)
        result = {
            'downloadedFiles': pull['files'],
            'downloadedBytes': pull['bytes'],
            'uploadedFiles': push['files'],
            'uploadedBytes': push['bytes'],
            'deleted': deleted,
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
                "(%s), отправлено %d файлов (%s), удалено локально %d%s" % (
                    int(result['duration']),
                    result['downloadedFiles'],
                    humanSize(result['downloadedBytes']),
                    result['uploadedFiles'],
                    humanSize(result['uploadedBytes']),
                    result['deleted'],
                    ('' if result['allowDownloadVideo'] else
                     ', видео с сервера не скачиваются')))
        return result

    def notifyServer(s, conf):
        """Notifies the server.

        Args:
            conf (dict): the "photoalbum" section of the configuration file
        Returns:
            bool: True or False: the answer of the check "notify server"
        """
        # 13.9: tell the server that files changed - put a request file
        # into its .cache/: the server will run "Actualize" itself.
        # A notification error never breaks the synchronisation.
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
        except Exception as e:
            s.log.err("can't notify server about changes: %s" % e)
            return False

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
            progress.reset()
            progress.setMessage("%s: подключение к %s..." % (
                label, s.sshAddress(conf)))
        state = {'percent': 0, 'total': 0, 'done': 0, 'files': 0,
                 'speed': '', 'eta': ''}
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
        s.parseStat(line, stats)
        if progress and ('Number of' in line or 'Total' in line):
            progress.setMessage("%s: %s" % (label, line.strip()))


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
