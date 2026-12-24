import json
import os
import re
import shutil
import subprocess
from Exceptions import *
from common import *
from ExternalChanges import ExternalChanges


class Sync():
    # 13.7, 13.8: storage synchronisation with rsync over SSH.
    # The role is set in configs/photoalbum.conf, section "sync":
    #   "role": "server" (default) - server: nothing to sync with,
    #           there is no "Synchronize" button;
    #   "role": "client" - client: takes the storage from the server
    #           and sends up what the server does not have yet.
    # The server is the source of truth: on pull local files are
    # brought to the server state (extra ones are deleted), on push
    # only files missing on the server are sent.
    ROLES = ('server', 'client')
    # Not synchronised: local derived and service files
    # (video posters live in .cache/posters, 4.7)
    COMMON_EXCLUDES = ['.cache', '.tmp', 'archives', 'audit.log',
                       'tree.json', 'blob_photo/metadata.json',
                       'blob_video/metadata.json']
    def __init__(s, pa):
        s.pa = pa
        s.conf = pa.conf
        s.log = pa.log
        s.albums = pa.albums

    def syncConf(s):
        conf = s.conf.photoalbum.get('sync', {})
        if not isinstance(conf, dict):
            conf = {}
        return conf

    def role(s, conf=None):
        if conf is None:
            conf = s.syncConf()
        role = str(conf.get('role', 'server') or 'server').strip().lower()
        if role not in Sync.ROLES:
            return 'server'
        return role

    def isClient(s):
        return s.role() == 'client'

    def includeVideo(s, conf=None):
        if conf is None:
            conf = s.syncConf()
        value = conf.get('includeVideo', True)
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in ('1', 'true', 'yes', 'on',
                                              'да')

    def localPath(s, conf=None):
        if conf is None:
            conf = s.syncConf()
        value = str(conf.get('localPath', '') or '').strip()
        if not value:
            return s.albums.storageDir()
        if not os.path.isabs(value):
            value = os.path.join(s.albums.storageDir(), value)
        return os.path.abspath(value)

    def remoteAuthority(s, conf):
        host = str(conf.get('host', '') or '').strip()
        user = str(conf.get('user', '') or '').strip()
        return "%s@%s" % (user, host) if user else host

    def checkConfig(s, conf=None):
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
        try:
            s.checkConfig()
            return True
        except SyncError:
            return False

    def statePath(s):
        return os.path.join(s.albums.cacheDirPath(), 'sync.json')

    def readState(s):
        try:
            with open(s.statePath(), 'r', encoding='utf-8') as f:
                data = json.load(f)
        except Exception:
            return {}
        return data if isinstance(data, dict) else {}

    def writeState(s, lastSync):
        try:
            os.makedirs(s.albums.cacheDirPath(), exist_ok=True)
            with open(s.statePath(), 'w', encoding='utf-8') as f:
                json.dump({'lastSync': lastSync}, f)
        except OSError as e:
            s.log.err("can't write sync state: %s" % e)


    def info(s):
        conf = s.syncConf()
        return {'role': s.role(conf),
                'configured': s.configured(),
                'host': str(conf.get('host', '') or '').strip(),
                'user': str(conf.get('user', '') or '').strip(),
                'storagePath': str(conf.get('storagePath', '') or '').strip(),
                'localPath': s.localPath(conf),
                'includeVideo': s.includeVideo(conf)}

    def excludes(s, conf, push=False):
        items = list(Sync.COMMON_EXCLUDES)
        if not s.includeVideo(conf):
            items.append('blob_video')
        for item in (conf.get('excludes') or []):
            item = str(item).strip()
            if item and item not in items:
                items.append(item)
        return items

    def sshArgs(s, conf):
        args = ['ssh', '-o', 'BatchMode=yes',
                '-o', 'StrictHostKeyChecking=accept-new']
        port = str(conf.get('port', '') or '').strip()
        if port:
            args += ['-p', port]
        key = str(conf.get('sshKey', '') or '').strip()
        if key:
            args += ['-i', os.path.expanduser(key)]
        return args

    def rsyncBinary(s):
        found = shutil.which('rsync')
        if not found:
            raise SyncError("rsync is not installed (needed for sync)")
        return found

    def buildCommand(s, conf, push=False):
        # push=True: local -> server (only new local files, the list
        #   goes through --files-from); push=False: server -> local
        #   (extra local files are deleted)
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
        else:
            cmd += ['--delete']
        for item in s.excludes(conf, push=push):
            cmd += ['--exclude=%s' % item]
        cmd += [src, dst]
        return cmd

    def excludedRel(s, rel, excludes):
        # rel - path inside the storage with '/' separators
        parts = rel.split('/')
        for item in excludes:
            item = item.strip('/')
            if rel == item or rel.startswith(item + '/'):
                return True
            if len(parts) > 1 and parts[0] == item:
                return True
        return False

    def pushList(s, conf, since):
        # 13.7: only what appeared or changed on the client after the
        # previous synchronisation goes up to the server
        local = s.localPath(conf)
        excludes = s.excludes(conf, push=True)
        rows = []
        if not os.path.isdir(local):
            return rows
        for root, dirs, files in os.walk(local):
            dirs[:] = [d for d in dirs if d != '.git']
            for name in files:
                path = os.path.join(root, name)
                rel = os.path.relpath(path, local).replace(os.sep, '/')
                if s.excludedRel(rel, excludes):
                    continue
                try:
                    mtime = os.lstat(path).st_mtime
                except OSError:
                    continue
                if mtime <= since:
                    continue
                rows.append(rel)
        rows.sort()
        return rows

    def run(s, progress=None):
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
            progress.setMessage("Актуализация перед синхронизацией")
        s.albums.actualize(progress)
        state = s.readState()
        since = state.get('lastSync')
        push = {'files': 0, 'bytes': 0, 'deleted': 0}
        if since:
            # 13.7: the server is the source of truth; we send up only what
            # appeared on the client after the previous synchronisation
            filesFrom = s.pushList(conf, since)
            if filesFrom:
                push = s.runPhase("Отправка на сервер", conf,
                                  push=True, progress=progress,
                                  filesFrom=filesFrom)
            elif progress:
                progress.setMessage("Отправка на сервер: нечего "
                                    "отправлять")
        elif progress:
            progress.setMessage("Первая синхронизация: только "
                                "получение с сервера")
        pull = s.runPhase("Получение с сервера", conf, push=False,
                          progress=progress)
        s.writeState(now())
        if push['files']:
            # 13.9: new files are picked up by the server itself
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
            'deleted': pull['deleted'],
            'copied': pull['files'] + push['files'],
            'runs': 2,
            'host': str(conf.get('host', '')),
            'localPath': local,
            'storagePath': str(conf.get('storagePath', ''))}
        if progress:
            progress.setMessage(
                "Синхронизация завершена: получено %d файлов (%s), "
                "отправлено %d файлов (%s), удалено локально %d" % (
                    result['downloadedFiles'],
                    humanSize(result['downloadedBytes']),
                    result['uploadedFiles'],
                    humanSize(result['uploadedBytes']),
                    result['deleted']))
        return result

    def notifyServer(s, conf):
        # 13.9: tell the server that files changed - put a request file
        # into its .cache/: the server will run "Actualize" itself.
        # A notification error never breaks the synchronisation.
        try:
            rsync = s.rsyncBinary()
            localFile = os.path.join(s.albums.cacheDirPath(),
                                     ExternalChanges.REQUEST_NAME)
            os.makedirs(s.albums.cacheDirPath(), exist_ok=True)
            with open(localFile, 'w', encoding='utf-8') as f:
                f.write(str(now()))
            remote = "%s:%s/.cache/%s" % (
                s.remoteAuthority(conf),
                str(conf.get('storagePath', '')).rstrip('/'),
                ExternalChanges.REQUEST_NAME)
            cmd = [rsync, '-a', '-e', ' '.join(s.sshArgs(conf)),
                   localFile, remote]
            res = subprocess.run(cmd, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT,
                                 text=True, errors='replace')
            try:
                os.remove(localFile)
            except OSError:
                pass
            if res.returncode != 0:
                s.log.err("can't notify server about changes: %s" %
                          res.stdout.strip())
                return False
            return True
        except Exception as e:
            s.log.err("can't notify server about changes: %s" % e)
            return False

    def runPhase(s, label, conf, push=False, progress=None,
                 filesFrom=None):
        # One rsync phase: parse --info=progress2 and --stats
        cmd = s.buildCommand(conf, push=push)
        if filesFrom is not None:
            cmd.append('--files-from=-')
        s.log.info("sync %s: %s" % (label, ' '.join(cmd)))
        if progress:
            progress.reset()
            progress.setMessage("%s: подготовка..." % label)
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
        for raw in proc.stdout:
            line = raw.rstrip('\r\n')
            if not line.strip():
                continue
            stats['lines'].append(line)
            if len(stats['lines']) > 200:
                del stats['lines'][:100]
            if s.parseProgress(line, state):
                s.updateProgress(label, state, progress)
                continue
            s.parseStat(line, stats)
            if progress and ('Number of' in line or 'Total' in line):
                progress.setMessage("%s: %s" % (label, line.strip()))
        rc = proc.wait()
        stats['rc'] = rc
        if rc != 0:
            tail = '; '.join(stats['lines'][-3:])
            raise SyncError("rsync (%s) exited with code %d: %s" % (
                label, rc, tail))
        if progress:
            progress.setMessage(
                "%s: готово — файлов %d (%s), удалено %d" % (
                    label, stats['files'], humanSize(stats['bytes']),
                    stats['deleted']))
        s.log.info("sync %s done: files %d, bytes %d, deleted %d" % (
            label, stats['files'], stats['bytes'], stats['deleted']))
        return stats

    def parseProgress(s, line, state):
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
        if not progress:
            return
        if state['total']:
            progress.setTotal(state['total'])
        if state['done']:
            progress.setCurrent(state['done'])
        parts = ["%s: %d%%" % (label, state['percent'])]
        if state['total']:
            parts.append("файлов %d из %d" % (state['done'], state['total']))
        if state['files']:
            parts.append("передано %d" % state['files'])
        if state['speed']:
            parts.append(state['speed'])
        if state['eta']:
            parts.append("осталось %s" % state['eta'])
        progress.setMessage(', '.join(parts))

    def parseStat(s, line, stats):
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
