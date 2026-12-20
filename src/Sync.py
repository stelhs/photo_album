import os
import subprocess
from Exceptions import *
from common import *


class Sync():
    # Storage synchronisation by one Unison over SSH (two equal peers),
    # according to the order: local actualize, Unison, local actualize,
    # Unison. Excludes local derivative files from synchronisation.
    # 13.7, 13.8: users.json is synchronised now, audit.log is local
    LOCAL_EXCLUDES = ['Path tree.json',
                      'Path blob/metadata.json',
                      'Path .cache',
                      'Path audit.log']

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

    def buildCommand(s, conf=None):
        if conf is None:
            conf = s.syncConf()
        host = str(conf.get('host', '')).strip()
        user = str(conf.get('user', '')).strip()
        remotePath = str(conf.get('storagePath', '')).strip()
        sshKey = str(conf.get('sshKey', '')).strip()
        if not host or not remotePath:
            raise SyncError("Синхронизация не настроена: укажите sync.host и "
                            "sync.storagePath в configs/photoalbum.conf")
        authority = "%s@%s" % (user, host) if user else host
        if remotePath.startswith('/'):
            remote = "ssh://%s//%s" % (authority, remotePath.strip('/'))
        else:
            remote = "ssh://%s/%s" % (authority, remotePath)
        local = s.albums.storageDir()
        cmd = ['unison', local, remote, '-batch', '-auto', '-times']
        excludes = list(Sync.LOCAL_EXCLUDES)
        for item in (conf.get('excludes') or []):
            item = str(item).strip()
            if item and item not in excludes:
                excludes.append(item)
        for item in excludes:
            cmd += ['-ignore', item]
        if sshKey:
            cmd += ['-sshcmd', 'ssh -i %s' % sshKey]
        return cmd

    def checkConfig(s):
        conf = s.syncConf()
        host = str(conf.get('host', '')).strip()
        remotePath = str(conf.get('storagePath', '')).strip()
        if not host or not remotePath:
            raise SyncError("Синхронизация не настроена: укажите sync.host и "
                            "sync.storagePath в configs/photoalbum.conf")
        return conf

    def run(s, progress=None):
        conf = s.checkConfig()
        cmd = s.buildCommand(conf)
        if progress:
            progress.setMessage("Актуализация перед синхронизацией")
        s.albums.actualize(progress)
        run1 = s.runUnison(cmd, progress)
        if progress:
            progress.setMessage("Актуализация после синхронизации")
        s.albums.actualize(progress)
        run2 = s.runUnison(cmd, progress)
        result = {'copied': run1['copied'] + run2['copied'],
                  'deleted': run1['deleted'] + run2['deleted'],
                  'conflicts': run1['conflicts'] + run2['conflicts'],
                  'runs': 2}
        if progress:
            progress.setMessage(
                "Синхронизация завершена: перенесено %d, удалено %d, "
                "конфликтов %d" % (result['copied'], result['deleted'],
                                   len(result['conflicts'])))
        return result

    def runUnison(s, cmd, progress=None):
        result = {'copied': 0, 'deleted': 0, 'conflicts': [], 'lines': 0}
        if progress:
            progress.setMessage("Unison")
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True,
                                    errors='replace')
        except OSError as e:
            raise SyncError("не удалось запустить unison: %s" % e)
        for line in proc.stdout:
            line = line.rstrip()
            if not line.strip():
                continue
            result['lines'] += 1
            if progress:
                progress.step()
            low = line.strip().lower()
            if 'conflict' in low:
                result['conflicts'].append(line.strip())
            if (low.startswith('deleted') or low.startswith('deleting') or
                    low.startswith('removed')):
                result['deleted'] += 1
            elif low.startswith(('copied', 'new file', 'new dir', 'renamed',
                                 'updated', 'props changed')):
                result['copied'] += 1
            elif '---->' in line or '<----' in line:
                result['copied'] += 1
            if progress and ('---->' in line or '<----' in line or
                             'conflict' in low):
                progress.setMessage(line.strip()[:200])
        rc = proc.wait()
        s.log.info("unison finished: code %d, lines %d, copied %d, "
                   "deleted %d, conflicts %d" % (
                       rc, result['lines'], result['copied'],
                       result['deleted'],
                   len(result['conflicts'])))
        if rc != 0:
            raise SyncError("Unison завершился с кодом %d" % rc)
        return result
