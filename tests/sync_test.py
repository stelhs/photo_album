# -*- coding: utf-8 -*-
# Storage synchronisation checks (13.7, 13.8, 18.x): configuration,
# the state file and the manifest, the rsync output parsers, the file
# lists and a full run of Sync.run. SSH is replaced by a local
# directory, so no server and no network are needed.
#
# Run: python3 tests/sync_test.py
# Uses its own working directory (PA_TEST_WORK) and never touches the
# real storage/ directory.
import hashlib
import json
import urllib.request
import os
import time
import re
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
from testlib import (start_photoalbum, Checker, read_bytes, write_bytes,
                     write_json, read_json, dir_names, pick_port)

WORK = os.environ.get('PA_TEST_WORK') or os.path.join(
    tempfile.gettempdir(), 'photoalbum_sync_test')
PORT = pick_port(18098, 'PA_TEST_PORT')
REMOTE = os.path.join(WORK, 'remote')


def confHook(conf):
    # the client role with a filled host/storagePath; the ssh calls
    # themselves are replaced by local paths below
    # the config comments mention the server role as well, so the
    # replacement is done for every occurrence of the key
    conf = re.sub(r'("role":[ \t]*)"server"', r'\1"client"', conf)
    conf = conf.replace('"host": ""', '"host": "127.0.0.1"', 1)
    conf = conf.replace('"user": ""', '"user": "syncuser"', 1)
    conf = conf.replace('"port": ""', '"port": "22"', 1)
    conf = re.sub(r'"storagePath": ""',
                  '"storagePath": "%s"' % REMOTE, conf, count=1)
    return conf


shutil.rmtree(REMOTE, ignore_errors=True)
os.makedirs(REMOTE, exist_ok=True)
pa, _ = start_photoalbum(WORK, port=PORT, startUi=False, confHook=confHook)
ck = Checker()

with open(os.path.join(HERE, 'fixtures', 'test.jpg'), 'rb') as f:
    JPG = f.read()
with open(os.path.join(HERE, 'fixtures', 'test.png'), 'rb') as f:
    PNG = f.read()
with open(os.path.join(HERE, 'fixtures', 'clip.mp4'), 'rb') as f:
    CLIP = f.read()

from Sync import Sync, SyncError, StatusCancelled
from Sync_Files import SyncFiles
from Task import Task as TaskLibTask

sync = Sync(pa)
LOCAL = pa.albums.storageDir()


# ----- ssh-free sync: rsync works locally between the two trees -----

def localRemoteList(s, conf, excludes):
    rows = {}
    if not os.path.isdir(REMOTE):
        return rows
    for root, dirs, files in os.walk(REMOTE):
        relRoot = os.path.relpath(root, REMOTE).replace(os.sep, '/')
        keep = []
        for name in dirs:
            rel = name if relRoot == '.' else relRoot + '/' + name
            if s.excluded(rel, excludes):
                continue
            keep.append(name)
        dirs[:] = keep
        for name in files:
            path = os.path.join(root, name)
            rel = os.path.relpath(path, REMOTE).replace(os.sep, '/')
            if s.excluded(rel, excludes):
                continue
            rows[rel] = os.path.getsize(path)
    return rows


def localBuildCommand(s, conf, push=False):
    rsync = s.rsyncBinary()
    remote = REMOTE.rstrip('/') + '/'
    local = s.localPath(conf).rstrip('/') + '/'
    src, dst = (local, remote) if push else (remote, local)
    cmd = [rsync, '-a', '--no-inc-recursive', '--info=progress2',
           '--stats']
    if push:
        cmd += ['--ignore-existing']
    for item in s.excludes(conf, push=push):
        cmd += ['--exclude=%s' % item]
    cmd += [src, dst]
    return cmd


notified = []


def fakeCheckSsh(s, conf):
    return True


def fakeNotifyServer(s, conf, progress=None):
    notified.append(1)
    return True


# 17.9: the real buildCommand is kept for the checks of its options
realBuildCommand = Sync.buildCommand
Sync.checkSsh = fakeCheckSsh
Sync.notifyServer = fakeNotifyServer
Sync.buildCommand = localBuildCommand
SyncFiles.remoteList = localRemoteList


class Progress():
    # stand-in for StatusProgress: records what the sync reports
    def __init__(s):
        s.messages = []
        s.warnings = []
        s.total = None
        s.current = 0
        s.resets = 0
        # 17.12: the phases of the task (beginPhase/endPhase)
        s.phases = []
        s.bytes = 0
        s.percent = None
        s.file = ''
        # 17.14: the plan of the stages of the task and their shares
        s.planRowsData = []
        s.rebalanced = 0

    def reset(s, total=None):
        s.total = total
        s.current = 0
        s.resets += 1

    def setTotal(s, total):
        s.total = total
        if s.phases and s.phases[-1].get('state') == 'running':
            s.phases[-1]['total'] = total

    def setCurrent(s, value):
        s.current = value
        if s.phases and s.phases[-1].get('state') == 'running':
            s.phases[-1]['current'] = value

    def step(s, n=1):
        s.current += n

    def checkCancelled(s):
        return None

    def setMessage(s, message):
        s.messages.append(str(message))

    def addWarning(s, warning):
        s.warnings.append(str(warning))

    # 17.14: the plan is declared once, as the real object does it
    def plan(s, rows):
        if s.planRowsData:
            return None
        for row in rows or []:
            s.planRowsData.append({'name': str(row[0]),
                                   'weight': float(row[1]),
                                   'state': 'waiting'})
        return s.planRowsData

    def rebalance(s, weights):
        # 17.14: the waiting stages share the weight they had
        named = [row for row in s.planRowsData
                 if row['state'] == 'waiting' and row['name'] in weights]
        total = sum(max(float(weights[row['name']]), 0.0) for row in named)
        shared = sum(row['weight'] for row in named)
        if not named or total <= 0:
            return False
        for row in named:
            row['weight'] = shared * max(float(weights[row['name']]),
                                         0.0) / total
        s.rebalanced += 1
        return True

    def beginPhase(s, name, total=None, bytesTotal=None, text='',
                   fromPath='', toPath='', level=None):
        row = {'name': name, 'state': 'running', 'total': total,
               'bytesTotal': bytesTotal, 'current': 0, 'bytes': 0,
               'text': text, 'from': fromPath, 'to': toPath,
               'percent': None, 'file': ''}
        s.phases.append(row)
        s.messages.append(str(name))
        return row

    def endPhase(s, state='done', text=None):
        for row in reversed(s.phases):
            if row.get('state') == 'running':
                row['state'] = state
                if text is not None:
                    row['text'] = text
                return row
        return None

    def phaseBytes(s, add=0, total=None):
        s.bytes += add
        if s.phases and s.phases[-1].get('state') == 'running':
            s.phases[-1]['bytes'] = s.phases[-1].get('bytes', 0) + add

    def phasePercent(s, value):
        s.percent = value

    def phaseFile(s, name):
        s.file = name


# ===== configuration and state file =====

ck.section('sync: configuration and state (13.10: several servers)')
conf = sync.serverConf()
ck.check('a client entry is recognised',
         sync.role() == 'client' and sync.isClient() and
         sync.serverNames() == ['server'] and
         sync.defaultServer() == 'server' and
         sync.role({'role': 'server'}) == 'server' and
         sync.role({'role': 'unknown'}) == 'server')
ck.check('configured client passes checkConfig',
         sync.configured() and sync.checkConfig(conf) is conf)
ck.check('remoteAuthority and sshAddress use user@host and the port',
         sync.remoteAuthority(conf) == 'syncuser@127.0.0.1' and
         sync.sshAddress(conf) == 'syncuser@127.0.0.1:22' and
         sync.remoteAuthority({'host': 'h'}) == 'h',
         (sync.remoteAuthority(conf), sync.sshAddress(conf)))
info = sync.info()
ck.check('info describes the client configuration',
         info.get('role') == 'client' and info.get('configured') is True
         and info.get('host') == '127.0.0.1' and
         info.get('user') == 'syncuser' and
         info.get('storagePath') == REMOTE and
         info.get('localPath') == os.path.abspath(LOCAL) and
         info.get('allowDownloadVideo') is False and
         info.get('default') == 'server' and
         len(info.get('servers') or []) == 1 and
         info['servers'][0].get('name') == 'server' and
         info['servers'][0].get('configured') is True, info)
for bad, expected in (({}, 'sync.host'),
                      ({'host': 'h'}, 'sync.storagePath')):
    try:
        sync.checkConfig(bad)
        missingErr = ''
    except SyncError as e:
        missingErr = str(e)
    ck.check('checkConfig reports %s' % expected,
             expected in missingErr and 'not configured' in missingErr,
             missingErr)
serverRoleErr = ''
savedSync = sync.conf.photoalbum['sync']
sync.conf.photoalbum['sync'] = dict(savedSync)
sync.conf.photoalbum['sync']['server'] = dict(
    savedSync['server'], role='server')
try:
    sync.run(Progress())
    serverRoleErr = ''
except SyncError as e:
    serverRoleErr = str(e)
finally:
    sync.conf.photoalbum['sync'] = savedSync
ck.check('run() refuses the server role',
         'disabled for the server role' in serverRoleErr, serverRoleErr)

# 13.10: several servers in one "sync" section: the client chooses the
# server in the "Status" page, every server keeps its own manifest
savedSync = sync.conf.photoalbum['sync']
sync.conf.photoalbum['sync'] = {
    'sr90_local': dict(savedSync['server'], host='127.0.0.1'),
    'sr90': dict(savedSync['server'], host='192.168.0.3',
                 storagePath=REMOTE),
    'boss': dict(savedSync['server'], role='server', host='10.0.0.9',
                 storagePath='')}
ck.check('serverNames lists the client entries in the config order',
         sync.serverNames() == ['sr90_local', 'sr90'] and
         sync.defaultServer() == 'sr90_local' and
         sync.isClient() and sync.role() == 'client',
         (sync.serverNames(), sync.defaultServer()))
ck.check('serverConf gives the settings of the chosen server',
         sync.serverConf('sr90').get('host') == '192.168.0.3' and
         sync.serverConf().get('host') == '127.0.0.1' and
         sync.resolveServer('sr90') == 'sr90' and
         sync.resolveServer() == 'sr90_local')
try:
    sync.serverConf('nope')
    missingServerErr = ''
except SyncError as e:
    missingServerErr = str(e)
ck.check('an unknown server name is an error',
         'no server "nope"' in missingServerErr, missingServerErr)
ck.check('a server role entry is not a server to sync with',
         sync.configured('boss') is False and
         sync.configured('sr90') is True and
         sync.configured() is True)
multiInfo = sync.info()
ck.check('info carries the list of the servers for the interface',
         multiInfo.get('role') == 'client' and
         multiInfo.get('default') == 'sr90_local' and
         [r.get('name') for r in multiInfo.get('servers') or []] ==
         ['sr90_local', 'sr90', 'boss'] and
         multiInfo['servers'][2].get('role') == 'server' and
         multiInfo['servers'][2].get('configured') is False and
         sync.info('sr90').get('host') == '192.168.0.3', multiInfo)
ck.check('every server keeps its own state file',
         sync.statePath() == os.path.join(pa.albums.cacheDirPath(),
                                          'sync.sr90_local.json') and
         sync.statePath('sr90') == os.path.join(
             pa.albums.cacheDirPath(), 'sync.sr90.json'))
sync.writeState(1234567890, {'albums/a/photo.jpg': [10, 20]}, 'sr90')
ck.check('the states of two servers do not mix',
         sync.readState('sr90').get('lastSync') == 1234567890 and
         sync.readState('sr90_local') == {}, sync.readState('sr90_local'))
os.remove(sync.statePath('sr90'))
# 7.2: an old flat "sync" section (one server at the top level) is read
# as a single server named 'default'
sync.conf.photoalbum['sync'] = dict(savedSync['server'])
ck.check('an old flat "sync" section keeps working',
         list(sync.syncConf().keys()) == ['default'] and
         sync.serverNames() == ['default'] and
         sync.statePath() == os.path.join(pa.albums.cacheDirPath(),
                                          'sync.json') and
         sync.info().get('host') == '127.0.0.1', sync.syncConf())
sync.conf.photoalbum['sync'] = savedSync

ck.check('readState returns an empty dict without a state file',
         sync.readState() == {}, (sync.statePath(),
                                 os.path.isfile(sync.statePath()),
                                 sync.readState()))
sync.writeState(1234567890, {'albums/a/photo.jpg': [10, 20]})
state = sync.readState()
ck.check('writeState/readState keep the time and the manifest',
         state.get('lastSync') == 1234567890 and
         state.get('files') == {'albums/a/photo.jpg': [10, 20]}, state)
write_bytes(sync.statePath(), b'not a json')
ck.check('readState survives a broken state file', sync.readState() == {})
os.remove(sync.statePath())

# ===== rsync output parsers =====

ck.section('sync: rsync output parsers')
progress = Progress()
line = ('  1,234,567  42%   12.34MB/s    0:01:23 (xfr#12, '
        'to-chk=34/128)')
state = {'percent': 0, 'total': 0, 'done': 0, 'files': 0, 'speed': '',
         'eta': ''}
ck.check('parseProgress reads percent, files and speed',
         sync.parseProgress(line, state) and state['percent'] == 42 and
         state['total'] == 128 and state['done'] == 94 and
         state['files'] == 12 and state['speed'] == '12.34MB/s' and
         state['eta'] == '0:01:23', state)
ck.check('parseProgress ignores non-progress lines',
         sync.parseProgress('Number of files: 128', state) is False and
         sync.parseProgress('', state) is False)
sync.updateProgress('Получение с сервера', state, progress)
ck.check('updateProgress reports the phase, counters and speed',
         progress.total == 128 and progress.current == 94 and
         any('Получение с сервера: 42%' in m for m in progress.messages)
         and any('файлов 94 из 128' in m for m in progress.messages) and
         any('осталось файлов 34' in m for m in progress.messages) and
         any('передано 12' in m for m in progress.messages) and
         any('12.34MB/s' in m for m in progress.messages) and
         any('осталось 0:01:23' in m for m in progress.messages),
         progress.messages[-1])
stats = {'files': 0, 'bytes': 0, 'deleted': 0, 'total': 0, 'lines': [],
         'rc': 0}
for text in ('Number of regular files transferred: 7',
             'Number of deleted files: 2',
             'Total transferred file size: 1,234 bytes',
             'Number of files: 128'):
    sync.parseStat(text, stats)
ck.check('parseStat reads the stats block',
         stats['files'] == 7 and stats['deleted'] == 2 and
         stats['bytes'] == 1234 and stats['total'] == 128, stats)
ck.check('parseStat ignores other lines',
         sync.parseStat('anything else', stats) is None and
         stats['files'] == 7)
ck.section('sync: file lists and the plan')
listed = sync.files.parseList(
    'sending incremental file list\n'
    '-rw-r--r--        1,234 2026/12/24 13:16:00 albums/a/one.jpg\n'
    'lrwxrwxrwx         60 2026/12/24 13:16:00 albums/a/link.jpg -> '
    '../../blob_photo/x.jpg\n'
    'drwxr-xr-x          4,096 2026/12/24 13:16:00 albums/a\n'
    '\n'
    'sent 123 bytes  received 45 bytes\n')
ck.check('parseList reads sizes and link names',
         listed.get('albums/a/one.jpg') == 1234 and
         listed.get('albums/a/link.jpg') == 60 and
         'albums/a' not in listed and
         'sent 123 bytes  received 45 bytes' not in listed, listed)
ck.check('excluded matches whole directories and their content',
         sync.files.excluded('.cache/thumbs/x.jpg', ['.cache']) and
         sync.files.excluded('archives/a.zip', ['archives']) and
         sync.files.excluded('.cache', ['.cache']) and
         # 17.9: no dot names take part in the sync at all
         sync.files.excluded('albums/.cache/x.jpg', ['.cache']) and
         sync.files.hidden('blob_photo/.1234.jpg.AbC123') and
         sync.files.hidden('.tmp') and
         not sync.files.hidden('albums/a/photo.jpg') and
         not sync.files.excluded('albums/a/photo.jpg', ['.cache']))
ck.check('17.9: a killed transfer never leaves temp files in the lists '
         'or in the transfer command',
         '.*' in sync.excludes(conf, push=False) and
         '.*' in sync.excludes(conf, push=True) and
         'blob_photo/.abc.jpg.Xy12Z' not in sync.files.parseList(
             '-rw-r--r--   1,234 2026/12/30 12:00:00 '
             'blob_photo/.abc.jpg.Xy12Z\n'
             '-rw-r--r--   1,234 2026/12/30 12:00:00 '
             'blob_photo/abc.jpg\n') and
         sync.files.parseList(
             '-rw-r--r--   1,234 2026/12/30 12:00:00 '
             'blob_photo/.abc.jpg.Xy12Z\n') == {})
pullCmd = realBuildCommand(sync, conf, push=False)
pushCmd = realBuildCommand(sync, conf, push=True)
ck.check('17.9: the pull writes its scratch files to .cache/sync_tmp, '
         'the push does not change the command',
         '--temp-dir' in pullCmd and
         pullCmd[pullCmd.index('--temp-dir') + 1].endswith(
             os.path.join('.cache', 'sync_tmp')) and
         '--exclude=.*' in pullCmd and '--exclude=.*' in pushCmd and
         '--temp-dir' not in pushCmd, (pullCmd, pushCmd))
excludes = sync.excludes(conf, push=False)
ck.check('excludes drop the service directories and video blobs',
         '.cache' in excludes and 'archives' in excludes and
         'blob_video' in excludes and 'blob_photo' not in excludes,
         excludes)
ck.check('excludes keep video blobs when allowDownloadVideo is on',
         'blob_video' not in sync.excludes(
             dict(conf, allowDownloadVideo=True), push=False) and
         'blob_video' not in sync.excludes(conf, push=True))

# ===== full run: pull, push, mirrored deletions =====

ck.section('sync: full run between two local storages')
# the server storage looks like a real one: a blob and a symlink to it
serverHash = hashlib.sha256(JPG).hexdigest()
write_bytes(os.path.join(REMOTE, 'blob_photo', '%s.jpg' % serverHash), JPG)
os.makedirs(os.path.join(REMOTE, 'albums', 'server-album'), exist_ok=True)
os.symlink('../../blob_photo/%s.jpg' % serverHash,
           os.path.join(REMOTE, 'albums', 'server-album', 'photo.jpg'))
progress = Progress()
result = sync.run(progress)
localPhoto = os.path.join(LOCAL, 'albums', 'server-album', 'photo.jpg')
ck.check('a full run pulls the server files to the client',
         os.path.islink(localPhoto) and os.path.exists(localPhoto) and
         os.path.isfile(os.path.join(LOCAL, 'blob_photo',
                                     '%s.jpg' % serverHash)) and
         result['downloadedFiles'] >= 1 and result['duration'] >= 0 and
         result['host'] == '127.0.0.1' and
         result['storagePath'] == REMOTE and
         result['allowDownloadVideo'] is False, result)
ck.check('the run reports its phases in the progress',
         any('Проверка SSH-соединения' in m for m in progress.messages)
         and any('Получение с сервера' in m for m in progress.messages)
         and any('Синхронизация завершена' in m for m in progress.messages),
         progress.messages)
phaseNames = [row['name'] for row in progress.phases]
ck.check('the sync is a list of phases with their own bars (17.12)',
         any('Проверка SSH-соединения' in n for n in phaseNames) and
         any('Актуализация перед синхронизацией' in n for n in phaseNames) and
         any('Сравнение файлов' in n for n in phaseNames) and
         any('Отправка на сервер' in n for n in phaseNames) and
         any('Получение с сервера' in n for n in phaseNames) and
         any('Актуализация после синхронизации' in n for n in phaseNames) and
         all(row['state'] in ('done', 'running') for row in progress.phases),
         phaseNames)
pushPhase = [row for row in progress.phases
             if row['name'].startswith('Отправка на сервер')][0]
pullPhase = [row for row in progress.phases
             if row['name'].startswith('Получение с сервера')][0]
ck.check('a transfer phase tells where from and where to and its size',
         pushPhase['from'] == LOCAL and pushPhase['to'].endswith(REMOTE) and
         pullPhase['from'].endswith(REMOTE) and pullPhase['to'] == LOCAL and
         pullPhase['bytesTotal'] > 0 and pullPhase['total'] >= 1,
         (pushPhase, pullPhase))
ck.check('the sync declares the plan of its stages with shares (17.14)',
         len(progress.planRowsData) == len(Sync.PLAN) and
         [row['name'] for row in progress.planRowsData] ==
         [row[0] for row in Sync.PLAN] and
         sum(row['weight'] for row in progress.planRowsData) > 0,
         progress.planRowsData)
ck.check('the transfer stages are rebalanced by the real sizes (17.14)',
         progress.rebalanced >= 1 and
         pushPhase['name'] == 'Отправка на сервер (клиент -> сервер)' and
         [row for row in progress.planRowsData
          if row['name'] == pushPhase['name']][0]['weight'] > 0,
         progress.planRowsData)
ck.check('the pulled folder is actualized after the sync',
         'server-album' in pa.albums.albums and
         pa.albums.albums['server-album'].links.get('photo.jpg') ==
         '%s.jpg' % serverHash,
         (sorted(pa.albums.albums),
          dir_names(os.path.join(LOCAL, 'albums', 'server-album'))))
state = sync.readState()
ck.check('the state file keeps the time and the server manifest',
         isinstance(state.get('lastSync'), int) and
         'albums/server-album/photo.jpg' in (state.get('files') or {}) and
         'blob_photo/%s.jpg' % serverHash in (state.get('files') or {}),
         sorted(state.get('files') or {}))
sync.run(Progress())
again = sync.run(Progress())
ck.check('a repeated run transfers nothing',
         again['downloadedFiles'] == 0 and again['uploadedFiles'] == 0 and
         again['deleted'] == 0, again)
# the client has a new photo: it goes up to the server
write_bytes(os.path.join(LOCAL, 'albums', 'server-album',
                         'client-photo.png'), PNG)
progress = Progress()
pushed = sync.run(progress)
remoteLink = os.path.join(REMOTE, 'albums', 'server-album',
                          'client-photo.png')
ck.check('a new client file is pushed to the server',
         os.path.lexists(remoteLink) and pushed['uploadedFiles'] >= 1 and
         notified, (pushed, notified, dir_names(
             os.path.join(REMOTE, 'albums', 'server-album'))))
ck.check('the pushed video-free blob is on the server as well',
         os.path.isfile(os.path.join(REMOTE, 'blob_photo',
                                     '%s.png' % hashlib.sha256(PNG)
                                     .hexdigest())),
         dir_names(os.path.join(REMOTE, 'blob_photo')))
# the server deletes the photo (the link and its blob): the client
# mirrors the deletion of the link and the actualize cleans the blob
os.remove(os.path.join(REMOTE, 'albums', 'server-album', 'photo.jpg'))
os.remove(os.path.join(REMOTE, 'blob_photo', '%s.jpg' % serverHash))
deleted = sync.run(Progress())
trashDir = os.path.join(LOCAL, '.cache', 'sync_trash')


def trashFiles(path):
    rows = []
    for root, dirs, files in os.walk(path):
        for name in files:
            rows.append(os.path.relpath(os.path.join(root, name), path))
    return rows


ck.check('a server deletion is mirrored locally (the link is gone)',
         deleted['deleted'] >= 1 and not os.path.lexists(localPhoto),
         deleted)
ck.check('the deleted link goes to the sync trash, not away',
         any(name.endswith('albums/server-album/photo.jpg')
             for name in trashFiles(trashDir)), trashFiles(trashDir))
ck.check('the blob of the mirrored deletion is cleaned by the actualize',
         not os.path.isfile(os.path.join(LOCAL, 'blob_photo',
                                         '%s.jpg' % serverHash)),
         dir_names(os.path.join(LOCAL, 'blob_photo')))
# a local file the server never had is pushed, never deleted
orphan = os.path.join(LOCAL, 'albums', 'server-album', 'local-only.jpg')
write_bytes(orphan, JPG)
localOnly = sync.run(Progress())
ck.check('a local file missing on the server is sent up, not deleted',
         os.path.lexists(orphan) and
         os.path.lexists(os.path.join(REMOTE, 'albums', 'server-album',
                                      'local-only.jpg')) and
         localOnly['uploadedFiles'] >= 1 and localOnly['deleted'] == 0,
         localOnly)

# 29.12: the client keeps no videos - the ones it sent to the server are
# removed from its own storage with all their links
clipHash = hashlib.sha256(CLIP).hexdigest()
pa.albums.uploadPhoto('server-album', 'client-clip.mp4', CLIP, 'video/mp4')
ck.check('29.12: the client has a video of its own before the sync',
         os.path.isfile(os.path.join(LOCAL, 'blob_video',
                                     '%s.mp4' % clipHash)) and
         os.path.lexists(os.path.join(LOCAL, 'albums', 'server-album',
                                      'client-clip.mp4')),
         dir_names(os.path.join(LOCAL, 'blob_video')))
progress = Progress()
videoPush = sync.run(progress)
remoteClip = os.path.join(REMOTE, 'blob_video', '%s.mp4' % clipHash)
remoteClipLink = os.path.join(REMOTE, 'albums', 'server-album',
                              'client-clip.mp4')
ck.check('29.12: the video went to the server with its metadata and link',
         os.path.isfile(remoteClip) and
         os.path.isfile(os.path.join(REMOTE, 'blob_video',
                                     '%s.json' % clipHash)) and
         os.path.islink(remoteClipLink) and os.path.exists(remoteClipLink) and
         videoPush['uploadedFiles'] >= 1, (videoPush, dir_names(
             os.path.join(REMOTE, 'blob_video'))))
ck.check('29.12: the client removed the video it sent with all the links',
         videoPush['deletedVideos'] == 1 and
         not os.path.isfile(os.path.join(LOCAL, 'blob_video',
                                         '%s.mp4' % clipHash)) and
         not os.path.isfile(os.path.join(LOCAL, 'blob_video',
                                         '%s.json' % clipHash)) and
         not os.path.lexists(os.path.join(LOCAL, 'albums', 'server-album',
                                          'client-clip.mp4')) and
         'client-clip.mp4' not in
         (pa.albums.albums['server-album'].links or {}),
         (videoPush, dir_names(os.path.join(LOCAL, 'blob_video'))))
ck.check('29.12: the photos of the client stay where they were',
         os.path.isfile(os.path.join(LOCAL, 'blob_photo',
                                     '%s.png' % hashlib.sha256(PNG)
                                     .hexdigest())),
         dir_names(os.path.join(LOCAL, 'blob_photo')))
ck.check('29.12: the run reports the removal as a phase of its own',
         any('Удаление отправленных видео' in row['name'] and
             row['state'] == 'done' for row in progress.phases) and
         any('видео с клиента 1' in m for m in progress.messages),
         ([row['name'] for row in progress.phases], progress.messages))
afterVideo = sync.run(Progress())
ck.check('29.12: the video does not come back and is not sent twice',
         afterVideo['deletedVideos'] == 0 and
         afterVideo['uploadedFiles'] == 0 and
         not os.path.isfile(os.path.join(LOCAL, 'blob_video',
                                         '%s.mp4' % clipHash)) and
         os.path.isfile(remoteClip), afterVideo)

# ===== 17.9: атомарность: что будет, если синхронизацию прервать =====

ck.section('17.9: an interrupted synchronization leaves no mess')
# (a) временные файлы rsync ("<имя>.XXXXXX") — не часть хранилища
localTemp = os.path.join(LOCAL, 'blob_photo',
                         '.%s.jpg.Q1w2E3' % serverHash)
remoteTemp = os.path.join(REMOTE, 'albums', 'server-album',
                          '.photo.jpg.Z9x8')
write_bytes(localTemp, b'partial local')
write_bytes(remoteTemp, b'partial remote')
sync.run(Progress())
ck.check('17.9: temp files of a killed transfer are never pushed or '
         'pulled',
         os.path.isfile(localTemp) and os.path.isfile(remoteTemp) and
         not os.path.exists(os.path.join(
             REMOTE, 'blob_photo', '.%s.jpg.Q1w2E3' % serverHash)) and
         not os.path.exists(os.path.join(
             LOCAL, 'albums', 'server-album', '.photo.jpg.Z9x8')),
         (dir_names(os.path.join(REMOTE, 'blob_photo')),
          dir_names(os.path.join(LOCAL, 'albums', 'server-album'))))
os.remove(localTemp)
os.remove(remoteTemp)
# (b) флаг «серверу не сказали об отправке» переживает обрыв
notifiedBefore = len(notified)
sync.setNotifyPending(pending=True)
ck.check('17.9: the pending server notification is kept in the sync state',
         sync.readState().get('notifyPending') is True and
         read_json(sync.statePath()).get('notifyPending') is True)
noPush = sync.run(Progress())
ck.check('17.9: the next run tells the server about the interrupted push '
         'even when there is nothing to send',
         noPush['uploadedFiles'] == 0 and
         len(notified) == notifiedBefore + 1 and
         not sync.readState().get('notifyPending'),
         (noPush.get('uploadedFiles'), notifiedBefore, len(notified),
          sync.readState().get('notifyPending')))
# (c) видео, оставшееся на клиенте после оборванной отправки
pa.albums.uploadPhoto('server-album', 'leftover-clip.mp4', CLIP,
                      'video/mp4')
write_bytes(os.path.join(REMOTE, 'blob_video', '%s.mp4' % clipHash), CLIP)
write_bytes(os.path.join(REMOTE, 'blob_video', '%s.json' % clipHash),
            read_bytes(os.path.join(LOCAL, 'blob_video',
                                    '%s.json' % clipHash)))
remoteLeftLink = os.path.join(REMOTE, 'albums', 'server-album',
                              'leftover-clip.mp4')
if not os.path.lexists(remoteLeftLink):
    os.symlink('../../blob_video/%s.mp4' % clipHash, remoteLeftLink)
leftoverRun = sync.run(Progress())
ck.check('17.9: a video left on the client by an interrupted run is '
         'removed by the next run (the server already has it)',
         leftoverRun['uploadedFiles'] == 0 and
         leftoverRun['deletedVideos'] == 1 and
         not os.path.isfile(os.path.join(LOCAL, 'blob_video',
                                         '%s.mp4' % clipHash)) and
         os.path.isfile(remoteClip), leftoverRun)

# ===== 17.10: the client closes the site on the server while it syncs =====

ck.section('sync: the site lock on the server')

REMOTE_CACHE = os.path.join(REMOTE, '.cache')


def fakeRemoteCacheDir(s, conf):
    os.makedirs(REMOTE_CACHE, exist_ok=True)
    return True


lockSends = []


def fakePutRemoteFile(s, conf, localFile, relName):
    dest = os.path.join(REMOTE_CACHE, relName)
    os.makedirs(REMOTE_CACHE, exist_ok=True)
    shutil.copyfile(localFile, dest)
    if relName == 'sync.lock':
        lockSends.append(read_json(dest))
    return True


def fakeRemoveRemoteFile(s, conf, relName):
    path = os.path.join(REMOTE_CACHE, relName)
    if os.path.isfile(path):
        os.remove(path)
    return True


Sync.remoteCacheDir = fakeRemoteCacheDir
Sync.putRemoteFile = fakePutRemoteFile
Sync.removeRemoteFile = fakeRemoveRemoteFile

lockPath = os.path.join(REMOTE_CACHE, 'sync.lock')
ck.check('the lock is off by 60 s by default and beats every 20 s',
         sync.lockTimeout(conf) == 60 and sync.lockInterval(conf) == 20,
         (sync.lockTimeout(conf), sync.lockInterval(conf)))
ck.check('the heartbeat is never longer than a half of the timeout',
         sync.lockTimeout({'lockTimeout': 30}) == 30 and
         sync.lockInterval({'lockTimeout': 30,
                            'lockInterval': 40}) == 15 and
         sync.lockTimeout({'lockTimeout': 5}) == 60 and
         sync.lockInterval({'lockInterval': 0}) == 1 and
         sync.lockInterval({'lockInterval': 'x'}) == 20)
payload = sync.lockPayload(conf, 1000)
ck.check('the lock payload carries until, started, title and host',
         payload.get('until', 0) > int(time.time()) + 30 and
         payload.get('started') == 1000 and
         payload.get('title') == 'Синхронизация с клиентом' and
         bool(payload.get('host')), payload)
startedAt = int(time.time())
lockTask = sync.startLock(conf, startedAt)
lockData = read_json(lockPath) if os.path.isfile(lockPath) else {}
ck.check('startLock puts the lock file on the server at once',
         isinstance(lockTask, TaskLibTask) and
         os.path.isfile(lockPath) and
         lockData.get('until', 0) > int(time.time()) and
         lockData.get('started') == startedAt and bool(lockSends),
         lockData)
sync.stopLock(lockTask, conf)
ck.check('stopLock removes the lock file and its heartbeat task',
         not os.path.exists(lockPath) and
         TaskLibTask.taskByName('periodic_task_sync_lock') is None)

ranWithLock = []
origRunWork = Sync.runWork


def spyRunWork(s, conf, progress, startedAt, server=None):
    row = read_json(lockPath) if os.path.isfile(lockPath) else None
    ranWithLock.append(row)
    return origRunWork(s, conf, progress, startedAt, server)


Sync.runWork = spyRunWork
newFile = os.path.join(LOCAL, 'albums', 'server-album', 'lock-check.jpg')
write_bytes(newFile, JPG + b'lock')
lockRun = sync.run(Progress())
ck.check('the lock is on the server for the whole run',
         len(ranWithLock) == 1 and ranWithLock[0] is not None and
         ranWithLock[0].get('until', 0) > int(time.time()) and
         lockRun['uploadedFiles'] >= 1, ranWithLock)
ck.check('the finish signal removes the lock at once',
         not os.path.exists(lockPath), lockSends[-1:])
failedRunErr = ''


def brokenRunWork(s, conf, progress, startedAt, server=None):
    raise SyncError('sync broke in the middle')


Sync.runWork = brokenRunWork
try:
    sync.run(Progress())
except SyncError as e:
    failedRunErr = str(e)
finally:
    Sync.runWork = origRunWork
ck.check('a broken sync still releases the lock (the finish signal)',
         'sync broke' in failedRunErr and
         not os.path.exists(lockPath), failedRunErr)

# ===== 17.9: the "Stop" button kills a silent ssh at once =====

ck.section('sync: stopping a silent ssh command at once (17.9)')


class CancelProgress(Progress):
    # the progress of a task the user has just stopped
    def checkCancelled(s):
        raise StatusCancelled("the task was stopped by the user")


cancelStart = time.time()
try:
    sync.runCommand(['sleep', '20'], timeout=30,
                    progress=CancelProgress())
    cancelErr = ''
except StatusCancelled as e:
    cancelErr = str(e)
ck.check('a silent ssh/rsync command is killed at once on cancel',
         'stopped by the user' in cancelErr and
         time.time() - cancelStart < 5.0,
         (cancelErr, time.time() - cancelStart))
code, outText = sync.runCommand(['echo', 'ok'], timeout=10)
ck.check('runCommand returns the exit code and the output',
         code == 0 and outText.strip() == 'ok', (code, outText))
timedCode, timedOut = sync.runCommand(['sleep', '20'], timeout=1)
ck.check('a command that does not answer in time is killed',
         timedCode == -1, (timedCode, timedOut))

# 13.9.2: the actualization is asked over HTTP with the key of the storage
origRemoteText = Sync.remoteFileText


def noKeyFile(s, conf, relName, progress=None):
    return None


Sync.remoteFileText = noKeyFile
try:
    asked = sync.actualizeRequest(conf)
finally:
    Sync.remoteFileText = origRemoteText
ck.check('without the key file of the storage the HTTP request is not sent',
         asked is False, asked)
cacheFile = os.path.join(REMOTE_CACHE, 'actualize.request')
if os.path.isfile(cacheFile):
    os.remove(cacheFile)
putFile = sync.putActualizeFile(conf)
ck.check('the request file of the fallback is left in .cache of the server',
         putFile is True and os.path.isfile(cacheFile) and
         (not os.path.isfile(os.path.join(pa.albums.cacheDirPath(),
                                          'actualize.request'))),
         (putFile, os.path.isfile(cacheFile)))
os.remove(cacheFile)

# ===== the sync task and the status page data =====

ck.section('sync: task and status')
task = pa.status.startSync()
ck.check('startSync starts the sync task',
         task.get('name') == 'sync' and task.get('title') ==
         'Синхронизация' and task.get('state') == 'running', task)
finished = pa.status.wait(120)
ck.check('the sync task finishes without an error',
         (finished.get('task') or {}).get('state') == 'done' and
         (finished.get('task') or {}).get('error') is None,
         finished.get('task'))
lastSync = finished.get('lastSync') or {}
ck.check('the status page gets lastSync with the counters',
         lastSync.get('state') == 'done' and
         isinstance(lastSync.get('downloadedFiles'), int) and
         isinstance(lastSync.get('uploadedFiles'), int) and
         lastSync.get('host') == '127.0.0.1' and
         lastSync.get('storagePath') == REMOTE and
         lastSync.get('message') == 'Синхронизация завершена', lastSync)
syncInfo = finished.get('sync') or {}
ck.check('the status page gets the sync configuration',
         syncInfo.get('role') == 'client' and
         syncInfo.get('configured') is True, syncInfo)
taskTitle = pa.status.taskTitle()
ck.check('taskTitle returns the title of the last task',
         taskTitle == 'Синхронизация', taskTitle)

# ===== 29.12: the button «Удалить все видео» of the client =====

ck.section('29.12: all videos of the client are deleted with their links')
pa.albums.uploadPhoto('server-album', 'second-clip.mp4', CLIP + b'2',
                      'video/mp4')
secondHash = hashlib.sha256(CLIP + b'2').hexdigest()
photoHash = hashlib.sha256(PNG).hexdigest()
ck.check('29.12: the client has a video and a photo before the removal',
         os.path.isfile(os.path.join(LOCAL, 'blob_video',
                                     '%s.mp4' % secondHash)) and
         os.path.isfile(os.path.join(LOCAL, 'blob_photo',
                                     '%s.png' % photoHash)) and
         os.path.lexists(os.path.join(LOCAL, 'albums', 'server-album',
                                      'second-clip.mp4')))
removed = pa.albums.deleteAllVideos()
ck.check('29.12: deleteAllVideos removes the videos and their links only',
         removed.get('videos') == 1 and removed.get('links', 0) >= 1 and
         removed.get('bytes', 0) == len(CLIP + b'2') and
         not os.path.isfile(os.path.join(LOCAL, 'blob_video',
                                         '%s.mp4' % secondHash)) and
         not os.path.isfile(os.path.join(LOCAL, 'blob_video',
                                         '%s.json' % secondHash)) and
         not os.path.lexists(os.path.join(LOCAL, 'albums', 'server-album',
                                          'second-clip.mp4')) and
         'second-clip.mp4' not in
         (pa.albums.albums['server-album'].links or {}) and
         os.path.isfile(os.path.join(LOCAL, 'blob_photo',
                                     '%s.png' % photoHash)) and
         pa.albums.blobs.physicalVideo == {}, (removed, dir_names(
             os.path.join(LOCAL, 'blob_video'))))
ck.check('29.12: the task «Удалить все видео» runs and reports its result',
         pa.status.startDeleteVideos().get('name') == 'deleteVideos',
         pa.status.taskTitle())
deleteDone = pa.status.wait(60)
ck.check('29.12: the task finishes done with the counters',
         (deleteDone.get('task') or {}).get('state') == 'done' and
         (deleteDone.get('task') or {}).get('name') == 'deleteVideos' and
         'videos' in ((deleteDone.get('task') or {}).get('result') or {}),
         deleteDone.get('task'))

# ===== 17.22: the client waits for the long task of the server =====

ck.section('17.22: the client does not write while the server actualizes')
target = sync.siteTarget({}, text=json.dumps(
    {'key': 'k-1', 'url': 'https://album.example.org/', 'port': 4080}),
    progress=None)
ck.check('17.22: the site address comes from the key file',
         target == ('https://album.example.org', 'https', 'k-1'), target)
ck.check('17.22: without a key there is no address',
         sync.siteTarget({}, text='{"port": 4080}',
                         progress=None) is None and
         sync.siteTarget({}, text='not json', progress=None) is None and
         sync.siteTarget({'host': 'srv', 'storagePath': '/s'},
                         text=json.dumps({'key': 'k', 'port': 4080}),
                         progress=None) ==
         ('http://srv:4080', 'http', 'k'))

askedUrls = []
answers = [{'maintenance': True, 'task': {'state': 'running'}},
           {'maintenance': True, 'task': {'state': 'running'}},
           {'maintenance': False}]


class FakeAnswer():
    def __init__(self, payload):
        self.payload = payload

    def read(self):
        return json.dumps(self.payload).encode('utf-8')

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


origUrlopen = urllib.request.urlopen
origTarget = Sync.siteTarget


def fakeUrlopen(request, timeout=None, context=None):
    askedUrls.append(request.full_url)
    payload = answers.pop(0) if answers else {'maintenance': False}
    return FakeAnswer(payload)


try:
    Sync.siteTarget = lambda self, conf, text=None, progress=None: (
        'https://album.example.org', 'https', 'k-1')
    urllib.request.urlopen = fakeUrlopen
    Sync.SITE_WAIT_STEP = 0
    waited = sync.waitServerIdle(conf)
finally:
    urllib.request.urlopen = origUrlopen
    Sync.siteTarget = origTarget
ck.check('17.22: the client asks the site and waits for the end of the '
         'task',
         waited is True and
         askedUrls == ['https://album.example.org/api/task'] * 3,
         (waited, askedUrls))
ck.check('17.22: a free server starts the sync without waiting',
         sync.waitServerIdle(conf) is False)


def brokenUrlopen(request, timeout=None, context=None):
    raise OSError('network is down')


try:
    urllib.request.urlopen = brokenUrlopen
    offline = sync.waitServerIdle(conf)
finally:
    urllib.request.urlopen = origUrlopen
ck.check('17.22: a site that cannot be reached does not stop the sync',
         offline is False)

ck.finish('sync checks')
