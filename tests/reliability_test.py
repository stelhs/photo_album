# -*- coding: utf-8 -*-
# Reliability checks (22.11 todo3): aborted upload, no free space,
# broken metadata, interrupted migration, archive check.
#
# Run:  python3 tests/reliability_test.py
import json
import os
import shutil
import socket
import sys
import tempfile
import time
import http.client

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HERE = os.path.dirname(os.path.abspath(__file__))
WORK = os.environ.get('PA_TEST_WORK') or os.path.join(
    tempfile.gettempdir(), 'photoalbum_reliability_test')
if HERE not in sys.path:
    sys.path.insert(0, HERE)
from testlib import pick_port, prepare_work
PORT = pick_port(18096, 'PA_TEST_PORT')


def prepare():
    # working directory: symlinks to the project code + own config
    # (testlib forces storageDir inside the work dir and drops the disk
    # reserve, so a test never touches the real storage of the machine)
    prepare_work(WORK, port=PORT)


prepare()
os.chdir(WORK)
sys.path.insert(0, os.path.join(WORK, 'lib'))
sys.path.insert(0, os.path.join(WORK, 'src'))

from Application import Application

pa = Application()
PORT = int(pa.conf.photoalbum['web_port'])
FAILED = []
COUNTER = [0]
with open(os.path.join(HERE, 'fixtures', 'clip.mp4'), 'rb') as f:
    CLIP = f.read()
with open(os.path.join(HERE, 'fixtures', 'test.png'), 'rb') as f:
    PNG = f.read()
STORAGE = os.path.join(WORK, 'storage')


def check(name, cond, extra=''):
    COUNTER[0] += 1
    if cond:
        print('ok   %s' % name)
    else:
        FAILED.append(name)
        print('FAIL %s %s' % (name, str(extra)[:400]))


class Client:
    def __init__(s):
        s.cookie = ''
        s._cookies = {}

    def cookieStore(s):
        """The map of the cookies of the client (18.1).

        Returns:
            dict: the name of a cookie -> its value.
        """
        return s._cookies


    def cookieTake(s, r):
        """Remembers every Set-Cookie pair of the answer (18.1).

        A login answer sets two cookies (authCode and paDevice), so the
        client keeps a map and sends all of them back.

        Args:
            r (http.client.HTTPResponse): the answer of the server.
        Returns:
            None: the method changes the stored cookies.
        """
        store = s.cookieStore()
        for key, val in r.getheaders():
            if key.lower() != 'set-cookie':
                continue
            pair = val.split(';')[0]
            if '=' not in pair:
                continue
            name = pair.split('=', 1)[0].strip()
            store[name] = pair.split('=', 1)[1].strip()
        s.cookie = '; '.join('%s=%s' % (k, v) for k, v in store.items())


    def req(s, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection('127.0.0.1', PORT, timeout=60)
        h = dict(headers or {})
        h.setdefault('X-Requested-With', 'XMLHttpRequest')
        if s.cookie:
            h['Cookie'] = s.cookie
        raw = None
        if body is not None:
            if isinstance(body, (dict, list)):
                raw = json.dumps(body).encode('utf-8')
                h.setdefault('Content-Type', 'application/json')
            elif isinstance(body, bytes):
                raw = body
            else:
                raw = str(body).encode('utf-8')
        conn.request(method, path, body=raw, headers=h)
        r = conn.getresponse()
        data = r.read()
        s.cookieTake(r)
        hdrs = {}
        for k, v in r.getheaders():
            hdrs[k.lower()] = v
        conn.close()
        return r.status, hdrs, data

    def json(s, method, path, body=None, **kw):
        st, hdrs, data = s.req(method, path, body, **kw)
        try:
            out = json.loads(data.decode('utf-8'))
        except Exception:
            out = {'_raw': data[:200]}
        return st, out


def dirNames(path):
    try:
        return sorted(os.listdir(path))
    except OSError:
        return []


admin = Client()
st, out = admin.json('POST', '/api/login',
                     {'login': 'admin', 'password': 'admin'})
check('login', st == 200, (st, out))
st, out = admin.json('POST', '/api/folder', {'name': 'rel'})
check('folder create', st == 200 and out.get('path') == 'rel',
      (st, out))
TMP = os.path.join(STORAGE, '.tmp')

# ----- 22.11.5: blob/ -> blob_photo/ migration is idempotent -----
legacy = os.path.join(STORAGE, 'blob')
os.makedirs(legacy, exist_ok=True)
with open(os.path.join(legacy, 'legacy1.png'), 'wb') as f:
    f.write(PNG)
res = pa.albums.migrateBlobDir()
photoDir = os.path.join(STORAGE, 'blob_photo')
check('migration moved legacy blob',
      res.get('blobFiles') == 1 and
      os.path.isfile(os.path.join(photoDir, 'legacy1.png')) and
      not os.path.exists(legacy), res)
# second run: the duplicate is removed, the new file is moved
os.makedirs(legacy, exist_ok=True)
with open(os.path.join(legacy, 'legacy1.png'), 'wb') as f:
    f.write(PNG)
with open(os.path.join(legacy, 'legacy2.png'), 'wb') as f:
    f.write(PNG)
res = pa.albums.migrateBlobDir()
check('migration repeat is idempotent',
      res.get('blobFiles') == 1 and
      os.path.isfile(os.path.join(photoDir, 'legacy2.png')) and
      not os.path.exists(legacy), res)

# ----- 22.11.1: an aborted upload leaves no garbage -----
videoDir = os.path.join(STORAGE, 'blob_video')
before = dirNames(videoDir)
s = socket.create_connection(('127.0.0.1', PORT), timeout=20)
head = (
    'POST /api/folder/photo?name=broken.mp4&path=rel HTTP/1.1\r\n'
    'Host: 127.0.0.1\r\n'
    'Cookie: %s\r\n'
    'X-Requested-With: XMLHttpRequest\r\n'
    'Content-Type: video/mp4\r\n'
    'Content-Length: 4000000\r\n\r\n' % admin.cookie)
s.sendall(head.encode('ascii'))
s.sendall(CLIP[:2000])
time.sleep(0.3)
s.close()
time.sleep(1.5)
check('aborted upload leaves no blob',
      dirNames(videoDir) == before, dirNames(videoDir))
check('aborted upload leaves no tmp file',
      dirNames(TMP) == [], dirNames(TMP))
st, out = admin.json('GET', '/api/folder?path=rel')
check('aborted upload leaves no link',
      len(out.get('folder', {}).get('videos', [])) == 0, out)

# ----- 22.11.2: not enough free space -----
origUsage = shutil.disk_usage


def fakeUsage(path):
    usage = origUsage(path)
    return type(usage)(usage.total, usage.used + usage.free, 0)


shutil.disk_usage = fakeUsage
try:
    before = dirNames(videoDir)
    st, out = admin.json('POST', '/api/folder/photo?name=clip.mp4&path=rel',
                         CLIP, headers={'Content-Type': 'video/mp4'})
finally:
    shutil.disk_usage = origUsage
check('no free space rejected', st in (507, 500) and
      out.get('errCode') in ('noFreeSpace', 'notEnoughDisk'), (st, out))
check('no free space leaves no blob',
      dirNames(videoDir) == before, dirNames(videoDir))
check('no free space leaves no tmp file',
      dirNames(TMP) == [], dirNames(TMP))
st, out = admin.json('POST', '/api/folder/photo?name=clip.mp4&path=rel',
                     CLIP, headers={'Content-Type': 'video/mp4'})
check('video upload after space restored',
      st == 200 and out.get('kind') == 'video', (st, out))
videoHash = out.get('hash')

# ----- 22.11.4: broken folder metadata.json -----
metaPath = os.path.join(STORAGE, 'albums', 'rel', 'metadata.json')
with open(metaPath, 'w', encoding='utf-8') as f:
    f.write('{broken json')
st, out = admin.json('GET', '/api/folder?path=rel')
check('server alive with broken folder metadata', st == 200, (st, out))
pa.albums.actualize()
broken = [n for n in dirNames(os.path.dirname(metaPath))
          if n.startswith('metadata.json.broken')]
check('broken folder metadata preserved', bool(broken),
      dirNames(os.path.dirname(metaPath)))
st, out = admin.json('GET', '/api/folder?path=rel')
check('folder restored after broken metadata',
      st == 200 and len(out.get('folder', {}).get('videos', [])) == 1,
      out)

# ----- 22.11.4: broken blob metadata.json -----
blobMeta = os.path.join(photoDir, 'metadata.json')
with open(blobMeta, 'w', encoding='utf-8') as f:
    f.write('not a json at all')
try:
    pa.albums.blobs.scanPhysical('photo')
    pa.albums.blobs.recalcMetadataFile('photo')
    ok = True
except Exception as e:
    ok = False
    print('     exception: %s' % e)
check('broken blob metadata does not crash', ok)
broken = [n for n in dirNames(photoDir)
          if n.startswith('metadata.json.broken')]
check('broken blob metadata preserved', bool(broken),
      dirNames(photoDir))
check('blob metadata rebuilt',
      os.path.isfile(blobMeta) and
      os.path.getsize(blobMeta) > 2, dirNames(photoDir))

# ----- 22.11.6 / 22.3.3: archive check -----
report = pa.albums.checkIntegrity()
check('integrity report ok', report.get('problemsCount') == 0 and
      report.get('checked', 0) >= 1, report)
blobFile = None
for name in dirNames(videoDir):
    if name.startswith(videoHash):
        blobFile = os.path.join(videoDir, name)
if blobFile:
    with open(blobFile, 'rb') as f:
        content = f.read()
    with open(blobFile, 'wb') as f:
        f.write(b'X' + content[1:])
    report = pa.albums.checkIntegrity()
    check('corrupted blob detected',
          report.get('problemsCount') == 1 and
          report.get('quarantined') == 1 and
          not os.path.isfile(blobFile), report)
    quar = dirNames(os.path.join(STORAGE, '.cache', 'quarantine'))
    check('corrupted blob moved to quarantine', bool(quar), quar)
else:
    check('corrupted blob detected', False, 'blob file not found')

# ----- 22.11.3: cancelling an archive build leaves no zip -----
st, out = admin.json('POST', '/api/archive',
                     {'kind': 'videos', 'path': 'rel'})
archiveId = (out.get('archive') or {}).get('id')
st, out = admin.json('DELETE', '/api/archive/%s' % archiveId)
check('archive cancel accepted', st == 200, (st, out))
time.sleep(0.5)
archDir = os.path.join(STORAGE, 'archives')
zips = [n for n in dirNames(archDir) if n.endswith('.zip')]
check('cancelled archive leaves no zip', not zips, dirNames(archDir))
check('archives dir has no tmp files',
      not [n for n in dirNames(archDir) if n.endswith('.tmp')],
      dirNames(archDir))

# ----- 22.11.7: moving a folder keeps its symlinks valid -----
st, out = admin.json('POST', '/api/folder', {'name': 'movesrc'})
movesrcPath = out.get('path')
st, out = admin.json('POST', '/api/folder', {'name': 'movedst'})
movedstPath = out.get('path')
st, out = admin.json('POST', '/api/folder',
                     {'parentPath': movesrcPath, 'name': 'shots'})
shotsPath = out.get('path')
st, out = admin.json('POST',
                     '/api/folder/photo?name=move1.png&path=' + shotsPath,
                     PNG, headers={'Content-Type': 'image/png'})
moveHash = (out.get('photo') or {}).get('hash') or out.get('hash')
srcDir = os.path.join(STORAGE, 'albums') + '/' + shotsPath
srcNames = sorted(os.listdir(srcDir)) if os.path.isdir(srcDir) else []
linksBefore = [n for n in srcNames if n.endswith('.png')]
check('folder with photo for move', bool(moveHash) and bool(linksBefore),
      (moveHash, srcNames))
# move a top level folder (=1) into another one (=2)
st, out = admin.json('POST', '/api/folder/update',
                     {'path': shotsPath, 'parentPath': movedstPath})
newPath = out.get('path') or (movedstPath + '/' + shotsPath.split('/')[-1])
newDir = os.path.join(STORAGE, 'albums') + '/' + newPath
entries = sorted(os.listdir(newDir)) if os.path.isdir(newDir) else []
broken = []
for name in entries:
    path = os.path.join(newDir, name)
    if os.path.islink(path) and not os.path.exists(path):
        broken.append(name)
check('moved folder symlinks are valid',
      st == 200 and entries and not broken, (st, out, entries, broken))
blobFile = os.path.join(STORAGE, 'blob_photo',
                        '%s.png' % str(moveHash))
check('moved folder blob is in place', os.path.isfile(blobFile), blobFile)
# actualize after the move loses nothing
pa.albums.actualize()
check('actualize keeps moved photo',
      os.path.isfile(blobFile) and
      not [w for w in pa.albums.warnings if 'move1.png' in w],
      pa.albums.warnings)

# ----- 22.11.8: a link to a wrong blob dir is fixed, blob stays -----
linkName = linksBefore[0]
linkPath = os.path.join(newDir, linkName)
os.unlink(linkPath)
os.symlink('../../blob/%s.png' % str(moveHash), linkPath)
check('broken link created for repair',
      os.path.islink(linkPath) and not os.path.exists(linkPath), linkPath)
pa.albums.actualize()
repaired = os.path.islink(linkPath) and os.path.exists(linkPath)
check('broken symlink repaired by actualize', repaired,
      (os.readlink(linkPath) if os.path.islink(linkPath) else '',
       pa.albums.warnings))
check('blob survives a broken link',
      os.path.isfile(blobFile), blobFile)

# a link to a missing blob: the blob is not removed while some
# link (even broken) points to it, and a warning names the path
ghost = 'f' * 64
ghostLink = os.path.join(newDir, 'ghost.png')
os.symlink('../../blob/%s.png' % ghost, ghostLink)
pa.albums.actualize()
warningsText = '\n'.join(pa.albums.warnings)
check('broken symlink warning names the folder',
      ('/%s' % newPath) in warningsText and 'повреждён' in warningsText,
      warningsText[:400])
os.unlink(ghostLink)

# ----- 13.9: outside changes are picked up by an explicit request -----
extDir = os.path.join(pa.albums.dirPath(), 'external_new')
os.makedirs(extDir, exist_ok=True)
with open(os.path.join(extDir, 'ext.png'), 'wb') as f:
    f.write(PNG)
flagPath = pa.externalChanges.requestPath()
with open(flagPath, 'w', encoding='utf-8') as f:
    f.write('1')
started = pa.externalChanges.check()
seen = False
deadline = time.time() + 15
while time.time() < deadline:
    if 'external_new' in pa.albums.albums:
        seen = True
        break
    time.sleep(0.1)
check('external request flag triggers actualize',
      started and seen and not os.path.isfile(flagPath),
      (started, seen, os.path.isfile(flagPath), pa.albums.warnings))
# 13.9: there is no timer any more: nothing actualizes the storage by
# itself, the request is taken at an HTTP request of the site
from Task import Task as TaskLib
check('external changes have no periodic task',
      TaskLib.taskByName('periodic_task_external_changes') is None)
pa.status.wait(60)
os.makedirs(extDir, exist_ok=True)
with open(os.path.join(extDir, 'ext2.png'), 'wb') as f:
    f.write(PNG)
before = time.time()
time.sleep(3.0)
check('a copied file stays untouched without a request (no timer)',
      not os.path.exists(os.path.join(extDir, '.ext2.png')) and
      not os.path.islink(os.path.join(extDir, 'ext2.png')) and
      os.path.isfile(os.path.join(extDir, 'ext2.png')) and
      time.time() - before >= 3.0)
with open(flagPath, 'w', encoding='utf-8') as f:
    f.write('1')
httpStarted = pa.externalChanges.check()
check('the next HTTP request picks up the request file',
      httpStarted and not os.path.isfile(flagPath),
      (httpStarted, os.path.isfile(flagPath)))
pa.status.wait(60)

# ----- 9.x: a browser session survives a server restart -----
adminUser = pa.users.list[0]
adminUser.setAuthCode('restart-session-code')
with open(pa.users.fileName, encoding='utf-8') as f:
    savedUsers = json.load(f)
ckUser = [row for row in savedUsers.get('users', [])
          if row.get('login') == adminUser.login()]
check('setAuthCode stores the session in users.json',
      bool(ckUser) and 'restart-session-code' in
      [item.get('code') for item in (ckUser[0].get('authCodes') or [])],
      ckUser[:1])
reloaded = pa.users.__class__(pa)
try:
    foundUser = reloaded.userByAuthCode('restart-session-code')
    restoredErr = ''
except Exception as e:
    foundUser = None
    restoredErr = str(e)
check('a saved session is restored by a fresh Users load',
      foundUser is not None and foundUser.login() == adminUser.login() and
      not restoredErr, restoredErr)
try:
    reloaded.userByAuthCode('some-other-code')
    expiredErr = ''
except Exception as e:
    expiredErr = type(e).__name__
check('an unknown session code is rejected',
      expiredErr == 'UserNotAuthorized', expiredErr)
adminUser.removeAuthCode('restart-session-code')
check('logout removes only its own session',
      not adminUser.hasAuthCode('restart-session-code'))

# ----- sync: allowDownloadVideo and ssh error hints -----
from Sync import Sync
sync = Sync(pa)
syncConf = dict(pa.conf.photoalbum.get('sync', {}))
syncConf.update({'role': 'client', 'host': '192.168.0.3',
                 'user': 'photoalbum', 'port': '', 'storagePath': '/x',
                 'allowDownloadVideo': False})
pullEx = sync.excludes(syncConf, push=False)
pushEx = sync.excludes(syncConf, push=True)
check('pull skips videos when allowDownloadVideo is off',
      'blob_video' in pullEx and '*.mp4' in pullEx and
      '*.mov' in pullEx, pullEx)
check('push always sends videos',
      'blob_video' not in pushEx and '*.mp4' not in pushEx, pushEx)
syncConf['allowDownloadVideo'] = True
bothEx = sync.excludes(syncConf, push=False)
check('allowDownloadVideo=true pulls videos',
      'blob_video' not in bothEx and '*.mp4' not in bothEx, bothEx)
syncConf.pop('allowDownloadVideo')
syncConf['includeVideo'] = False
check('old includeVideo key still works',
      'blob_video' in sync.excludes(syncConf, push=False) and
      'blob_video' not in sync.excludes(syncConf, push=True),
      syncConf)
kex = ('kex_exchange_identification: Connection closed by remote host\n'
       'rsync: connection unexpectedly closed (0 bytes received so far)')
hint = sync.sshHint(syncConf, kex)
check('ssh hint explains wrong sync.port',
      'sync.port' in hint and '22' in hint and '192.168.0.3:22' in hint,
      hint)
syncConf['port'] = '4080'
check('ssh hint names the configured port',
      '192.168.0.3:4080' in sync.sshHint(syncConf, kex),
      sync.sshHint(syncConf, kex))
check('ssh hint for rejected key',
      'ssh-copy-id' in sync.sshHint(
          syncConf, 'photoalbum@192.168.0.3: Permission denied (publickey).'),
      sync.sshHint(syncConf, 'Permission denied (publickey)'))

# ----- sync: the plan never deletes a local file the server never had -----
from Sync import SyncFiles
files = Sync.Files(sync)
planConf = {'role': 'client', 'host': '192.168.0.3', 'user': 'photoalbum',
            'port': '', 'storagePath': '/x',
            'allowDownloadVideo': False, 'excludes': []}
plan = files.plan(planConf, {}, {'albums/a/x.jpg': [10, 100]}, {})
check('first sync pushes local files and deletes nothing',
      plan['push'] == ['albums/a/x.jpg'] and plan['gone'] == [] and
      not plan['warnings'], plan)
plan = files.plan(planConf, {},
                  {'albums/a/x.jpg': [10, 1577836800]},
                  {'albums/a/y.jpg': [10, 1577836800]})
check('local file with an old mtime goes up',
      plan['push'] == ['albums/a/x.jpg'] and plan['gone'] == [], plan)
manifest = {'albums/a/x.jpg': [10, 100], 'albums/a/y.jpg': [10, 100],
            'albums/a/z.jpg': [10, 100]}
remote = {'albums/a/y.jpg': 10}
local = {'albums/a/x.jpg': [10, 100], 'albums/a/y.jpg': [10, 100],
         'albums/a/z.jpg': [14, 200]}
plan = files.plan(planConf, remote, local, manifest)
check('server deletion is mirrored, local change is pushed',
      plan['gone'] == ['albums/a/x.jpg'] and
      plan['push'] == ['albums/a/z.jpg'], plan)
plan = files.plan(planConf, {}, {'albums/a/x.jpg': [10, 100]},
                  {'albums/a/x.jpg': [10, 100]})
check('empty server deletes nothing and warns',
      plan['gone'] == [] and plan['push'] == ['albums/a/x.jpg'] and
      len(plan['warnings']) == 1, plan)
videos = {'albums/a/clip.mp4': [10, 100],
          'blob_video/abc.mp4': [20, 100],
          'albums/a/x.jpg': [10, 100],
          'albums/a/y.jpg': [10, 100]}
remote = {'albums/a/y.jpg': 10}
plan = files.plan(planConf, remote, dict(videos), dict(videos))
check('video deleted on the server stays locally',
      plan['gone'] == ['albums/a/x.jpg'] and
      plan['push'] == ['albums/a/clip.mp4', 'blob_video/abc.mp4'], plan)
planConf['allowDownloadVideo'] = True
plan = files.plan(planConf, remote, dict(videos), dict(videos))
check('allowDownloadVideo=true mirrors video deletions',
      sorted(plan['gone']) == ['albums/a/clip.mp4',
                               'albums/a/x.jpg',
                               'blob_video/abc.mp4'] and
      plan['push'] == [], plan)
rows = files.parseList(
    '-rw-r--r--            781 2026/12/24 04:27:00 users.json\n'
    'drwxrwxr-x          4,096 2026/12/24 13:38:05 albums\n'
    'lrwxrwxrwx             85 2026/12/24 13:41:00 albums/one/l.jpg\n'
    '-rw-rw-r--              3 2026/12/24 13:38:05 '
    'albums/\u043f\u0430\u043f\u043a\u0430 \u0441 \u043f\u0440\u043e\u0431\u0435\u043b\u043e\u043c/f 1.jpg\n'
    'sent 209 bytes  received 12 bytes\n')
check('rsync --list-only output is parsed',
      sorted(rows) == sorted(['users.json', 'albums/one/l.jpg',
                             'albums/\u043f\u0430\u043f\u043a\u0430 \u0441 '
                             '\u043f\u0440\u043e\u0431\u0435\u043b\u043e\u043c/f 1.jpg']) and
      rows['users.json'] == 781, rows)
check('pull never passes --delete',
      '--delete' not in sync.buildCommand(planConf, push=False),
      sync.buildCommand(planConf, push=False))
trashRoot = os.path.join(WORK, 'sync_trash_probe')
shutil.rmtree(trashRoot, ignore_errors=True)
os.makedirs(os.path.join(trashRoot, 'albums', 'a'))
with open(os.path.join(trashRoot, 'albums', 'a', 'x.jpg'), 'wb') as f:
    f.write(b'12345')
moved = files.deleteLocal({'localPath': trashRoot}, ['albums/a/x.jpg'])
trashDirs = os.listdir(os.path.join(trashRoot, '.cache', 'sync_trash'))
check('mirrored deletion goes to the trash', moved == 1 and
      len(trashDirs) == 1 and
      os.path.isfile(os.path.join(trashRoot, '.cache', 'sync_trash',
                                  trashDirs[0], 'albums', 'a', 'x.jpg')) and
      not os.path.exists(os.path.join(trashRoot, 'albums', 'a')), trashDirs)

# ----- metadata: exif of photos, video of videos (5.11) -----
sys.path.insert(0, HERE)
import exif_fixture as fx
import hashlib
blobs = pa.albums.blobs
with open(os.path.join(HERE, 'fixtures', 'test.jpg'), 'rb') as f:
    JPG = f.read()
block = blobs.exif.fromBody(fx.jpegWithExif(JPG))
check('exif of a jpeg is parsed',
      block.get('dateTakenRaw') == '2017:10:23 20:16:54' and
      block.get('dateTaken') == '2017-10-23T20:16:54' and
      block.get('cameraMake') == 'OLYMPUS IMAGING CORP.' and
      block.get('cameraModel') == 'XZ-1' and
      block.get('software') == 'Version 1.5' and
      block.get('lens') == '14-42mm F3.5-5.6' and
      block.get('exposure') == '1/60' and
      block.get('fnumber') == 1.8 and block.get('iso') == 100 and
      block.get('focalLength') == 6.0 and
      block.get('focalLength35') == 28 and
      block.get('orientation') == 1 and
      round(block.get('gps', {}).get('lat', 0), 3) == 53.823 and
      round(block.get('gps', {}).get('lon', 0), 3) == 27.687 and
      block.get('gps', {}).get('alt') == 240.5, block)
pngBlock = blobs.exif.fromBody(fx.pngWithExif(PNG))
webpBlock = blobs.exif.fromBody(fx.webpWithExif())
check('exif of a png (eXIf) and a webp (EXIF) is parsed',
      pngBlock.get('cameraModel') == 'XZ-1' and
      pngBlock.get('dateTaken') == '2017-10-23T20:16:54' and
      webpBlock.get('cameraModel') == 'XZ-1', (pngBlock, webpBlock))
check('broken exif gives an empty block',
      blobs.exif.fromBody(fx.jpegWithBrokenExif(JPG)) == {})
check('a photo without exif gives an empty block',
      blobs.exif.fromBody(PNG) == {} or
      'cameraModel' not in (blobs.exif.fromBody(PNG) or {}),
      blobs.exif.fromBody(PNG))
videoPath = os.path.join(WORK, 'clip_probe.mp4')
with open(videoPath, 'wb') as f:
    f.write(CLIP)
video = blobs.videoMeta.fromFile(videoPath)
check('video metadata of an mp4 is read',
      video.get('container') == 'mp4' and
      video.get('codec') == 'h264' and
      video.get('width') == 320 and video.get('height') == 240 and
      video.get('fps') == 25.0 and
      abs((video.get('duration') or 0) - 2.0) < 0.01 and
      video.get('hasAudio') is False and
      (video.get('encoder') or '').startswith('Lavf'), video)
brokenPath = os.path.join(WORK, 'broken_probe.mp4')
with open(brokenPath, 'wb') as f:
    f.write(b'\x00\x00\x00\x18ftypmp42' + b'\x00' * 40)
brokenVideo = blobs.videoMeta.fromFile(brokenPath)
check('a broken video does not raise', isinstance(brokenVideo, dict),
      brokenVideo)
exifBytes = fx.jpegWithExif(JPG)
exifHash, exifName, exifMeta = blobs.importBytes('exif.jpg', exifBytes)
check('upload writes the exif block',
      (exifMeta.get('exif') or {}).get('cameraModel') == 'XZ-1' and
      exifMeta.get('metaVersion') == 1, exifMeta.get('exif'))
metaFile = blobs.metaPath(exifHash, 'photo')
blobFile = blobs.blobPath(exifName, kind='photo')

def readJsonFile(path):
    with open(path, encoding='utf-8') as f:
        return json.load(f)


def writeJsonFile(path, data):
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(data, f)


def blobDigest(path):
    with open(path, 'rb') as f:
        return hashlib.sha256(f.read()).hexdigest()


before = readJsonFile(metaFile)
files = dict(before)
files.pop('exif', None)
files.pop('metaVersion', None)
writeJsonFile(metaFile, files)
fill = blobs.fillMeta()
after = readJsonFile(metaFile)
check('fillMeta reads the missing block only',
      fill.get('total') == 1 and fill.get('read') == 1 and
      (after.get('exif') or {}).get('cameraModel') == 'XZ-1' and
      after.get('metaVersion') == 1, (fill, after.get('exif')))
check('fillMeta keeps the updated time and the blob file',
      after.get('updated') == before.get('updated') and
      blobDigest(blobFile) == exifHash and after.get('width') == 64,
      (after.get('updated'), before.get('updated')))
check('a second fillMeta reads nothing', blobs.fillMeta().get('total') == 0)
empty = dict(after)
empty['exif'] = {}
writeJsonFile(metaFile, empty)
check('an empty exif block means "already read"',
      blobs.fillMeta().get('total') == 0)
old = dict(after)
old['metaVersion'] = 0
writeJsonFile(metaFile, old)
check('an older metaVersion is read again',
      blobs.fillMeta().get('total') == 1 and
      readJsonFile(metaFile).get('metaVersion') == 1)
total = len(blobs.physical) + len(blobs.physicalVideo)
forced = blobs.fillMeta(force=True)
check('fillMeta(force=True) rereads every block',
      forced.get('total') == total and forced.get('read') == total,
      (forced, total))
info = pa.albums.mediaInfo(exifHash)
check('mediaInfo carries the exif block',
      info.get('kind') == 'photo' and
      (info.get('exif') or {}).get('cameraModel') == 'XZ-1', info)
row = pa.albums.mediaInfo(exifHash)
check('mediaInfo has no video block for a photo', 'video' not in row, row)

print()
print('reliability checks: %d, failed: %d' % (COUNTER[0], len(FAILED)))
for name in FAILED:
    print('  FAILED: %s' % name)
sys.stdout.flush()
os._exit(1 if FAILED else 0)
