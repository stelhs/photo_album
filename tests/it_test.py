# -*- coding: utf-8 -*-
# Integration test of the media storage API (todo3): video, quota,
# archives, public links, Range requests, security.
#
# Run:  python3 tests/it_test.py
# The test starts its own server in an isolated working directory
# (PA_TEST_WORK, /tmp/photoalbum_it_test by default) on port
# PA_TEST_PORT (18095) and never touches the real storage/.
import io
import json
import os
import shutil
import sys
import tempfile
import time
import zipfile
import http.client

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HERE = os.path.dirname(os.path.abspath(__file__))
WORK = os.environ.get('PA_TEST_WORK') or os.path.join(
    tempfile.gettempdir(), 'photoalbum_it_test')
if HERE not in sys.path:
    sys.path.insert(0, HERE)
from testlib import pick_port, prepare_work
PORT = pick_port(18095, 'PA_TEST_PORT')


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


def check(name, cond, extra=''):
    COUNTER[0] += 1
    if cond:
        print('ok   %s' % name)
    else:
        FAILED.append(name)
        print('FAIL %s %s' % (name, str(extra)[:400]))


def waitIdle(client, timeout=60):
    # 17.9: the site answers 503 maintenance while a long task runs, so
    # a test that started a task has to wait for its end
    end = time.time() + timeout
    out = None
    while time.time() < end:
        st, out = client.json('GET', '/api/task')
        if st == 200 and not out.get('maintenance'):
            return out
        time.sleep(0.1)
    return None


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


    def req(s, method, path, body=None, headers=None, csrf=True):
        conn = http.client.HTTPConnection('127.0.0.1', PORT,
                                          timeout=60)
        h = dict(headers or {})
        if csrf:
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


admin = Client()
anon = Client()

# ----- setup / login / csrf -----
st, out = admin.json('GET', '/api/setup')
check('setup', st == 200, (st, out))
st, out = admin.json('POST', '/api/login',
                     {'login': 'admin', 'password': 'admin'},
                     csrf=False,
                     headers={'Origin': 'http://127.0.0.1:%d' % PORT})
check('login without csrf header (exempt)', st == 200 and
      out.get('userInfo', {}).get('login') == 'admin', (st, out))
st, out = anon.json('POST', '/api/folder', {'name': 'NoCsrf'}, csrf=False)
check('csrf 403', st == 403 and out.get('errCode') == 'csrf', (st, out))
st, out = anon.json('POST', '/api/folder', {'name': 'NoCsrf'},
                    csrf=False,
                    headers={'Origin': 'http://evil.example'})
check('csrf cross origin 403', st == 403, (st, out))
st, out = admin.json('GET', '/api/user')
check('user admin', st == 200 and out.get('userInfo', {}).get('isAdmin'),
      (st, out))

# ----- folders -----
st, out = admin.json('POST', '/api/folder', {'name': 'alb1'})
check('folder create', st == 200 and out.get('path') == 'alb1',
      (st, out))
st, out = admin.json('POST', '/api/folder',
                     {'name': 'Sub', 'parentPath': 'alb1'})
check('subfolder create', st == 200 and
      out.get('path') == 'alb1/sub',
      (st, out))

# ----- upload check (6.6) -----
st, out = admin.json('POST', '/api/upload/check',
                     {'name': 'clip.mp4', 'size': len(CLIP),
                      'parentPath': 'alb1'})
check('upload/check video ok', st == 200 and out.get('ok') and
      out.get('kind') == 'video' and
      out.get('maxSize') == pa.conf.photoalbum['maxVideoSize'],
      (st, out))
st, out = admin.json('POST', '/api/upload/check',
                     {'name': 'clip.mp4', 'size': 20000000000,
                      'parentPath': 'alb1'})
check('upload/check too large', st == 200 and not out.get('ok') and
      out.get('reason') == 'tooLarge', (st, out))
st, out = admin.json('POST', '/api/upload/check',
                     {'name': 'x.png', 'size': 100,
                      'parentPath': 'alb1'})
check('upload/check photo', st == 200 and out.get('ok') and
      out.get('kind') == 'photo', (st, out))

# ----- uploads -----
st, out = admin.json('POST', '/api/folder/photo?name=clip.mp4&path=alb1',
                     CLIP, headers={'Content-Type': 'video/mp4'})
check('video upload', st == 200 and out.get('kind') == 'video' and
      len(out.get('hash') or '') == 64, (st, out))
videoHash = out.get('hash')
check('video poster/duration present',
      bool(out.get('poster')) and (out.get('duration') or 0) > 1.5,
      out)
st, out = admin.json('POST', '/api/folder/photo?name=img.png&path=alb1',
                     PNG, headers={'Content-Type': 'image/png'})
check('photo upload', st == 200 and out.get('kind') == 'photo' and
      len(out.get('hash') or '') == 64, (st, out))
photoHash = out.get('hash')
# 4.4: photo sizes are computed also on a streamed upload (no
# body in memory) - otherwise the viewer stretches the photo
photoMedia = out.get('photo') or {}
check('photo size after streaming upload',
      photoMedia.get('width') == 16 and photoMedia.get('height') == 16,
      out)
st, out = admin.json('POST', '/api/folder/photo?name=img2.png&path=alb1',
                     PNG, headers={'Content-Type': 'image/png'})
check('duplicate upload', st == 200 and out.get('hash') == photoHash and
      out.get('duplicate'), (st, out))
st, out = admin.json('POST', '/api/folder/photo?name=bad.txt&path=alb1',
                     b'hello', headers={'Content-Type': 'text/plain'})
check('unsupported type', st == 415 and
      out.get('errCode') == 'unsupportedType', (st, out))

# 22.12: receiving a big file does not block other requests
import socket
import threading
slow = socket.create_connection(('127.0.0.1', PORT), timeout=30)
bodyLen = 400000
slowHdr = ('POST /api/folder/photo?name=slow.png&path=alb1 HTTP/1.1\r\n'
           'Host: x\r\nCookie: %s\r\n'
           'X-Requested-With: XMLHttpRequest\r\n'
           'Content-Type: image/png\r\n'
           'Content-Length: %d\r\n'
           'Connection: close\r\n\r\n' % (admin.cookie, bodyLen))
slow.sendall(slowHdr.encode('latin-1') + PNG)


def feedSlow():
    left = bodyLen - len(PNG)
    block = b'\x00' * 4096
    border = time.time() + 3.0
    try:
        while left > 0 and time.time() < border:
            take = min(left, len(block))
            slow.sendall(block[:take])
            left -= take
            time.sleep(0.05)
    except Exception:
        pass


from Task import Task
Task('it_feed_slow', feedSlow).start()
time.sleep(0.4)
t0 = time.time()
st, out = admin.json('GET', '/api/user')
elapsed = time.time() - t0
check('upload does not block other requests',
      st == 200 and elapsed < 1.0, (st, round(elapsed, 3)))
t0 = time.time()
st, out = admin.json('GET', '/api/folder?path=alb1')
elapsed = time.time() - t0
check('folder is readable during upload',
      st == 200 and elapsed < 1.0, (st, round(elapsed, 3)))
try:
    slow.close()
except Exception:
    pass
time.sleep(0.3)

# ----- folder content -----
st, out = admin.json('GET', '/api/folder?path=alb1')
folder = out.get('folder', {})
check('folder videos/photos', st == 200 and len(folder.get('videos', []))
      == 1 and len(folder.get('photos', [])) == 1 and
      folder.get('videoCount') == 1, out)
photoRow = (folder.get('photos') or [{}])[0]
check('photo dims in folder row',
      photoRow.get('width') == 16 and photoRow.get('height') == 16,
      photoRow)
row = (folder.get('videos') or [{}])[0]
check('video row fields', row.get('kind') == 'video' and
      row.get('url') == '/api/media/%s' % videoHash and
      row.get('poster') == '/api/poster/%s' % videoHash and
      row.get('duration'), row)

# ----- media streaming / range -----
st, hdrs, data = admin.req('GET', '/api/media/%s' % videoHash)
check('media full', st == 200 and data == CLIP and
      hdrs.get('accept-ranges') == 'bytes' and
      hdrs.get('content-type') == 'video/mp4' and
      hdrs.get('x-content-type-options') == 'nosniff', (st, hdrs))
etag = hdrs.get('etag')
st, hdrs, data = admin.req('GET', '/api/media/%s' % videoHash,
                           headers={'Range': 'bytes=10-19'})
check('media range 206', st == 206 and data == CLIP[10:20] and
      hdrs.get('content-range') == 'bytes 10-19/%d' % len(CLIP) and
      hdrs.get('content-length') == '10', (st, hdrs, data))
st, hdrs, data = admin.req('GET', '/api/media/%s' % videoHash,
                           headers={'Range': 'bytes=%d-' %
                                    (len(CLIP) - 50)})
check('media suffix-open range', st == 206 and
      data == CLIP[len(CLIP) - 50:], (st, hdrs))
st, hdrs, data = admin.req('GET', '/api/media/%s' % videoHash,
                           headers={'Range': 'bytes=999999999-'})
check('media range 416', st == 416 and
      hdrs.get('content-range') == 'bytes */%d' % len(CLIP),
      (st, hdrs))
st, hdrs, data = admin.req('GET', '/api/media/%s' % videoHash,
                           headers={'If-None-Match': etag or ''})
check('media 304', st == 304 and data == b'', (st, hdrs))
st, hdrs, data = admin.req('GET', '/api/media/%s?download=1&name=my%%20clip.mp4' % videoHash)
check('download disposition', st == 200 and
      'attachment' in (hdrs.get('content-disposition') or '') and
      'my%20clip.mp4' in (hdrs.get('content-disposition') or ''),
      (st, hdrs))
st, hdrs, data = admin.req('GET', '/api/poster/%s' % videoHash)
check('poster jpeg', st == 200 and
      hdrs.get('content-type') == 'image/jpeg' and data[:2] == b'\xff\xd8',
      (st, hdrs, data[:20]))
# 4.7: posters are derived data in .cache/posters: the directory
# may be removed, posters are recreated (on request and by Actualize)
posterDir = pa.albums.blobs.postersDirPath()
check('poster lives in .cache/posters',
      posterDir == os.path.join(pa.albums.cacheDirPath(), 'posters') and
      os.path.isfile(pa.albums.blobs.posterPath(videoHash)), posterDir)
shutil.rmtree(posterDir, ignore_errors=True)
st, hdrs, data = admin.req('GET', '/api/poster/%s' % videoHash)
check('poster recreated on request',
      st == 200 and data[:2] == b'\xff\xd8' and
      os.path.isfile(pa.albums.blobs.posterPath(videoHash)), st)
shutil.rmtree(posterDir, ignore_errors=True)
res = pa.albums.ensurePosters()
check('actualize recreates posters',
      res.get('created', 0) >= 1 and res.get('errors', 0) == 0 and
      os.path.isfile(pa.albums.blobs.posterPath(videoHash)), res)
st, hdrs, data = admin.req('GET', '/api/media/%s?size=thumb' % photoHash)
check('photo thumb', st == 200 and
      hdrs.get('content-type') in ('image/png', 'image/jpeg') and
      len(data) > 30, (st, hdrs))
st, hdrs, data = anon.req('GET', '/api/media/%s' % videoHash)
check('media without auth 401', st == 401, (st, data[:100]))

# ----- quota (6.3) -----
limit = pa.conf.photoalbum['videoStorageLimit']
pa.conf.photoalbum['videoStorageLimit'] = len(CLIP)
st, out = admin.json('POST', '/api/upload/check',
                     {'name': 'clip2.mp4', 'size': len(CLIP),
                      'parentPath': 'alb1'})
check('quota check exceeded', st == 200 and not out.get('ok') and
      out.get('reason') == 'videoQuotaExceeded', (st, out))
pa.conf.photoalbum['videoStorageLimit'] = 0
st, out = admin.json('POST', '/api/upload/check',
                     {'name': 'clip2.mp4', 'size': len(CLIP),
                      'parentPath': 'alb1'})
check('quota 0 means no limit', out.get('ok'), out)
pa.conf.photoalbum['videoStorageLimit'] = limit
reserve = pa.conf.photoalbum['minFreeDiskSpace']
pa.conf.photoalbum['minFreeDiskSpace'] = 10 ** 18
st, out = admin.json('POST', '/api/upload/check',
                     {'name': 'clip2.mp4', 'size': len(CLIP),
                      'parentPath': 'alb1'})
check('disk reserve check', st == 200 and not out.get('ok') and
      out.get('reason') in ('noFreeSpace', 'notEnoughDisk'), (st, out))
pa.conf.photoalbum['minFreeDiskSpace'] = reserve

# ----- archives (14.x) -----
st, out = admin.json('POST', '/api/archive',
                     {'kind': 'videos', 'path': 'alb1',
                      'subfolders': True})
check('archive create request', st == 200 and out.get('archive'), (st, out))
archiveId = (out.get('archive') or {}).get('id')
for i in range(100):
    st, out = admin.json('GET', '/api/archives')
    rows = out.get('archives', [])
    row = [r for r in rows if r.get('id') == archiveId]
    if row and row[0].get('state') in ('ready', 'error'):
        break
    time.sleep(0.1)
row = [r for r in (out.get('archives') or []) if r.get('id') == archiveId]
check('archive ready', bool(row) and row[0].get('state') == 'ready',
      out)
archRow = row[0] if row else {}
check('archive name',
      (archRow.get('name') or '').startswith('alb1-videos-') and
      archRow.get('name', '').endswith('.zip') and
      archRow.get('canDownload'), archRow)
st, hdrs, data = admin.req('GET', '/api/archive/%s/download' % archiveId)
check('archive download zip', st == 200 and data[:2] == b'PK' and
      'attachment' in (hdrs.get('content-disposition') or '') and
      len(data) > len(CLIP), (st, hdrs, len(data)))
names = zipfile.ZipFile(io.BytesIO(data)).namelist()
check('archive content', any(n.endswith('clip.mp4') for n in names),
      names)
st, out = admin.json('POST', '/api/archive',
                     {'kind': 'videos', 'path': 'alb1'})
check('second archive of same kind reuses the first',
      st == 200 and (out.get('archive') or {}).get('id') == archiveId
      and (out.get('archive') or {}).get('state') == 'ready',
      (st, out))
st, out = admin.json('POST', '/api/archive',
                     {'kind': 'photos', 'path': 'alb1'})
check('second archive create', st == 200, (st, out))
photoArchive = (out.get('archive') or {}).get('id')
st, out = admin.json('DELETE', '/api/archive/%s' % photoArchive)
check('archive delete', st == 200, (st, out))
st, out = admin.json('GET', '/api/archive/%s/download' % photoArchive)
check('deleted archive 404', st == 404, (st, out))
st, out = admin.json('POST', '/api/archive', {'kind': 'videos',
                                              'path': 'missing'})
check('archive unknown folder 404', st == 404, (st, out))

# ----- shares (20.x) -----
st, out = admin.json('POST', '/api/folder/share',
                     {'path': 'alb1', 'enable': True,
                      'subfolders': False})
check('share enable no subfolders', st == 200 and out.get('shareToken')
      and out.get('shareSubfolders') is False and
      out.get('shareActive'), (st, out))
token = out.get('shareToken')
st, out = admin.json('POST', '/api/folder/share',
                     {'path': 'alb1', 'enable': True,
                      'subfolders': True})
check('share change subfolders rejected',
      'stop the sharing' in json.dumps(out, ensure_ascii=False), (st, out))
st, out = anon.json('GET', '/api/share/%s' % token)
sfolder = out.get('folder', {})
check('public share videos', st == 200 and
      len(sfolder.get('videos', [])) == 1 and
      sfolder.get('videos', [{}])[0].get('poster', '').startswith(
          '/api/share/%s/poster/' % token), out)
st, hdrs, data = anon.req('GET', '/api/share/%s/media/%s' %
                          (token, videoHash),
                          headers={'Range': 'bytes=0-99'})
check('share media range', st == 206 and data == CLIP[:100], (st, hdrs))
st, hdrs, data = anon.req('GET', '/api/share/%s/poster/%s' %
                          (token, videoHash))
check('share poster', st == 200 and data[:2] == b'\xff\xd8', (st, hdrs))
st, out = anon.json('POST', '/api/share/%s/archive' % token,
                    {'kind': 'videos'})
check('share archive request', st == 200 and out.get('archive'),
      (st, out))
sid = (out.get('archive') or {}).get('id')
row = []
for i in range(100):
    st, out = anon.json('GET', '/api/share/%s/archive/%s' % (token, sid))
    row = [out.get('archive') or {}]
    if row[0].get('state') in ('ready', 'error'):
        break
    time.sleep(0.1)
check('share archive ready', row[0].get('state') == 'ready', out)
st, hdrs, data = anon.req('GET',
                          '/api/share/%s/archive/%s/download' %
                          (token, sid))
check('share archive download', st == 200 and data[:2] == b'PK',
      (st, hdrs, len(data)))
st, out = anon.json('POST', '/api/share/%s/archive' % token,
                    {'kind': 'photos'})
check('share archive photos request',
      st == 200 and out.get('archive'), (st, out))
shareArchive2 = (out.get('archive') or {}).get('id')
st, out = anon.json('DELETE',
                     '/api/share/%s/archive/%s' % (token, shareArchive2))
check('share archive delete', st == 200, (st, out))
st, hdrs, data = anon.req(
    'GET', '/api/share/%s/archive/%s/download' % (token, shareArchive2))
check('deleted share archive 404', st == 404, (st, hdrs))
st, hdrs, data = anon.req('GET', '/s/%s' % token)
check('share page html', st == 200 and b'<html' in data.lower()[:400],
      (st, hdrs))
st, hdrs, data = anon.req('GET', '/api/share/%s/../../etc/passwd' % token)
check('share traversal rejected', st in (400, 403, 404), (st, data[:100]))
# 20.3: expired link: the page opens (HTML), the API answers
# with the reason, and the folder offers "Share" again
shareFolder = pa.albums.albumByPath('alb1')
shareFolder.setShareExpired(int(time.time()) - 10)
shareFolder.saveMeta()
st, out = anon.json('GET', '/api/share/%s' % token)
check('expired share api reason',
      st == 404 and out.get('errCode') == 'notFound' and
      'expired' in (out.get('reason') or ''), (st, out))
st, hdrs, data = anon.req('GET', '/s/%s' % token)
check('expired share page is html',
      st == 200 and b'<html' in data.lower()[:400], (st, hdrs))
st, out = admin.json('GET', '/api/folder?path=alb1')
check('expired share is not active',
      st == 200 and not (out.get('folder') or {}).get('shareActive'),
      out)
st, out = admin.json('POST', '/api/folder/share',
                     {'path': 'alb1', 'enable': True,
                      'subfolders': False})
check('reshare after expire gives new link',
      st == 200 and out.get('shareToken') and
      out.get('shareToken') != token, (st, out))
token2 = out.get('shareToken')
st, out = anon.json('GET', '/api/share/%s' % token)
check('old link stays dead after reshare', st == 404, (st, out))
st, out = admin.json('GET', '/api/shares')
rows = out.get('shares', [])
row = [r for r in rows if r.get('token') == token2]
check('shares list', st == 200 and bool(row) and
      row[0].get('link') == '/s/%s' % token2 and
      row[0].get('shareSubfolders') is False, out)
st, out = admin.json('POST', '/api/share/close', {'path': 'alb1'})
check('share close', st == 200, (st, out))
st, out = anon.json('GET', '/api/share/%s' % token2)
check('share closed 404', st == 404, (st, out))
st, out = admin.json('GET', '/api/archives')
check('share archives removed on close',
      not [r for r in out.get('archives', [])
           if r.get('token') in (token, token2)], out)

# ----- status (12.x) -----
st, out = admin.json('GET', '/api/status')
st_dict = out
summary = st_dict.get('summary', {})
check('status summary', st == 200 and
      summary.get('videos', {}).get('count') == 1 and
      summary.get('photos', {}).get('count') == 1 and
      'freeSpace' in summary and
      isinstance(summary.get('warnings'), list), out)
check('status sections', 'videosTop' in st_dict and
      'heavyFolders' in st_dict and 'archives' in st_dict and
      'shares' in st_dict and 'disk' in st_dict and
      'security' in st_dict, list(st_dict.keys()))
st, out = admin.json('GET', '/api/status')
st, out = admin.json('POST', '/api/status/integrity')
check('integrity start', st == 200, (st, out))
waitIdle(admin)

# ----- media delete (10.8.5) -----
st, out = admin.json('DELETE', '/api/media/%s' % photoHash)
check('media delete confirmRequired',
      out.get('errCode') == 'confirmRequired' and
      'alb1' in (out.get('reason') or ''), (st, out))
st, out = admin.json('DELETE', '/api/media/%s?confirm=1' % photoHash)
check('media delete confirmed', st == 200 and
      out.get('status') == 'ok' and out.get('hash') == photoHash and
      out.get('links') == 1, (st, out))
st, out = admin.json('GET', '/api/folder?path=alb1')
check('photo removed from folder',
      len(out.get('folder', {}).get('photos', [])) == 0, out)

# ----- photo and video metadata: exif and video blocks (5.11) -----
sys.path.insert(0, HERE)
import exif_fixture as fx
with open(os.path.join(HERE, 'fixtures', 'test.jpg'), 'rb') as f:
    JPG = f.read()
EXIF_JPG = fx.jpegWithExif(JPG)
st, out = admin.json('POST', '/api/folder/photo?name=exif.jpg&path=alb1',
                     EXIF_JPG, headers={'Content-Type': 'image/jpeg'})
check('photo with exif upload', st == 200 and out.get('kind') == 'photo' and
      len(out.get('hash') or '') == 64, (st, out))
exifHash = out.get('hash')
metaPath = os.path.join(WORK, 'storage', 'blob_photo',
                        '%s.json' % exifHash)
blobMeta = {}
if os.path.isfile(metaPath):
    with open(metaPath, encoding='utf-8') as f:
        blobMeta = json.load(f)
exifBlock = blobMeta.get('exif') or {}
check('exif block is written to <hash>.json',
      exifBlock.get('dateTakenRaw') == '2017:10:23 20:16:54' and
      exifBlock.get('dateTaken') == '2017-10-23T20:16:54' and
      exifBlock.get('cameraMake') == 'OLYMPUS IMAGING CORP.' and
      exifBlock.get('cameraModel') == 'XZ-1' and
      exifBlock.get('exposure') == '1/60' and
      exifBlock.get('fnumber') == 1.8 and
      exifBlock.get('iso') == 100 and
      exifBlock.get('focalLength') == 6.0 and
      exifBlock.get('focalLength35') == 28 and
      exifBlock.get('orientation') == 1 and
      exifBlock.get('software') == 'Version 1.5' and
      blobMeta.get('metaVersion') == 1, exifBlock)
check('exif gps is a pair of degrees and height',
      round(exifBlock.get('gps', {}).get('lat', 0), 3) == 53.823 and
      round(exifBlock.get('gps', {}).get('lon', 0), 3) == 27.687 and
      exifBlock.get('gps', {}).get('alt') == 240.5, exifBlock.get('gps'))
st, out = admin.json('GET', '/api/folder?path=alb1')
row = None
for item in (out.get('folder', {}).get('photos') or []):
    if item.get('hash') == exifHash:
        row = item
check('photo row carries the short metadata',
      row is not None and row.get('hasMeta') is True and
      row.get('dateTaken') == '2017-10-23T20:16:54' and
      row.get('cameraModel') == 'XZ-1', row)
st, out = admin.json('GET', '/api/media/%s/info' % exifHash)
check('media info of a photo', st == 200 and out.get('kind') == 'photo' and
      (out.get('exif') or {}).get('cameraModel') == 'XZ-1' and
      out.get('width') == 64 and out.get('height') == 48 and
      out.get('folders'), (st, out))
st, out = anon.json('GET', '/api/media/%s/info' % exifHash)
check('media info requires login', st == 401, (st, out))
st, out = admin.json('GET', '/api/media/0123456789abcdef/info')
check('media info of a bad hash is notFound', st == 404 and
      out.get('errCode') == 'notFound', (st, out))
st, out = admin.json('GET', '/api/media/%s/info' % videoHash)
videoBlock = out.get('video') or {}
check('media info of a video has the video block',
      st == 200 and out.get('kind') == 'video' and
      videoBlock.get('container') == 'mp4' and
      videoBlock.get('codec') == 'h264' and
      videoBlock.get('width') == 320 and
      videoBlock.get('height') == 240 and
      videoBlock.get('fps') == 25.0 and
      abs((videoBlock.get('duration') or 0) - 2.0) < 0.01 and
      videoBlock.get('hasAudio') is False, (st, videoBlock))
st, out = admin.json('GET', '/api/setup')
check('setup serves the info panel templates',
      'w_info_panel.html' in (out.get('templates') or {}) and
      'w_info_row.html' in (out.get('templates') or {}), None)

# 17.9: a task left "running" in status.json by a process that is gone
# must not close the site forever
statePath = pa.status.filePath()
with open(statePath, encoding='utf-8') as f:
    fileState = json.load(f)
stale = {'name': 'actualize', 'title': 'Актуализация',
         'state': 'running', 'started': 1, 'finished': None,
         'message': 'Сканирование', 'current': 0, 'total': None,
         'warnings': [], 'error': None, 'result': None,
         'userId': 1, 'cancelling': False}
fileState['task'] = dict(stale)
pa.status.task = None
with open(statePath, 'w', encoding='utf-8') as f:
    f.write(json.dumps(fileState, ensure_ascii=False))
pa.status.load()
st, out = admin.json('GET', '/api/task')
check('a web task of a restarted server does not close the site',
      st == 200 and out.get('maintenance') is False and
      out.get('task') is None, (st, out))
st, out = admin.json('GET', '/api/status')
check('the stale web task is marked as interrupted',
      (out.get('task') or {}).get('state') == 'error',
      out.get('task'))
# a task started outside the web interface (tools/sync_cli.py): alive
# only while status.json is updated (Status.EXTERNAL_TIMEOUT)
fileState['task'] = dict(stale, userId=None)
fileState['updated'] = int(time.time()) - 1000
pa.status.task = None
pa.status.externalCheckAt = 0
with open(statePath, 'w', encoding='utf-8') as f:
    f.write(json.dumps(fileState, ensure_ascii=False))
pa.status.load()
st, out = admin.json('GET', '/api/task')
check('a silent external task does not close the site',
      st == 200 and out.get('maintenance') is False and
      out.get('task') is None, (st, out))
st, out = admin.json('GET', '/api/status')
check('the silent external task is marked as interrupted',
      (out.get('task') or {}).get('state') == 'error',
      out.get('task'))
pa.status.task = None

# ----- 8.7: the background metadata fill does not block the buttons -----
fastFillMeta = pa.albums.blobs.fillMeta
slowState = {'active': True}


def slowFillMeta(*args, **kwargs):
    progress = kwargs.get('progress')
    if slowState['active'] and progress:
        for i in range(60):
            progress.setMessage('Чтение метаданных: %d из 60' % i)
            time.sleep(0.1)
        return {'total': 60, 'read': 60, 'errors': 0, 'warnings': 0}
    if slowState['active']:
        time.sleep(3)
    return fastFillMeta(*args, **kwargs)


pa.albums.blobs.fillMeta = slowFillMeta
try:
    bgTask = pa.status.startTask('meta', 'Дозаполнение метаданных',
                                 pa.status._taskMetaFill)
    check('background metadata task is started',
          bgTask.get('name') == 'meta' and
          bgTask.get('state') == 'running', bgTask)
    st, out = admin.json('GET', '/api/status')
    check('a background task keeps the buttons enabled',
          st == 200 and out.get('busy') is False and
          (out.get('task') or {}).get('name') == 'meta', out.get('task'))
    st, out = admin.json('GET', '/api/task')
    check('a background task does not close the site',
          st == 200 and out.get('maintenance') is False, (st, out))
    st, out = admin.json('GET', '/api/folders')
    check('the site works while the metadata task runs',
          st == 200, (st, str(out)[:120]))
    st, out = admin.json('POST', '/api/status/actualize')
    check('a task of the user stops the background task and starts',
          st == 200 and (out.get('task') or {}).get('name') == 'actualize'
          and (out.get('task') or {}).get('state') == 'running',
          (st, out.get('task')))
    slowState['active'] = False
    waitIdle(admin)
    # a background task left in status.json by a process that is gone
    # must not block the buttons either
    with open(statePath, encoding='utf-8') as f:
        bgFile = json.load(f)
    bgFile['task'] = {'name': 'meta', 'title': 'Дозаполнение метаданных',
                      'state': 'running', 'started': int(time.time()),
                      'finished': None, 'message': 'Чтение метаданных',
                      'current': 1, 'total': 10, 'warnings': [],
                      'error': None, 'result': None, 'userId': None,
                      'cancelling': False}
    bgFile['updated'] = int(time.time())
    with open(statePath, 'w', encoding='utf-8') as f:
        f.write(json.dumps(bgFile, ensure_ascii=False))
    pa.status.task = None
    pa.status.jobTask = None
    pa.status.load()
    st, out = admin.json('GET', '/api/status')
    check('a stale background task does not disable the buttons',
          st == 200 and out.get('busy') is False and
          (out.get('background') or {}).get('name') == 'meta',
          (out.get('busy'), out.get('background')))
    st, out = admin.json('POST', '/api/status/actualize')
    check('a task starts over a stale background task',
          st == 200 and (out.get('task') or {}).get('name') == 'actualize',
          (st, out))
    slowState['active'] = False
    waitIdle(admin)
    st, out = admin.json('GET', '/api/status')
    check('the user task finishes after the background one was stopped',
          st == 200 and out.get('busy') is False and
          (out.get('task') or {}).get('state') == 'done', out.get('task'))
finally:
    slowState['active'] = False
    pa.albums.blobs.fillMeta = fastFillMeta
    waitIdle(admin)

# ----- several simultaneous sessions (login from several devices) -----
mobile = Client()
st, out = mobile.json('POST', '/api/login',
                      {'login': 'admin', 'password': 'admin'})
check('login second device', st == 200 and
      out.get('userInfo', {}).get('login') == 'admin', (st, out))
check('second device has own auth code',
      bool(mobile.cookie) and bool(admin.cookie) and
      mobile.cookie != admin.cookie, (admin.cookie, mobile.cookie))
st, out = admin.json('GET', '/api/user')
check('first device still logged in after second login', st == 200 and
      out.get('userInfo', {}).get('login') == 'admin', (st, out))
# a video upload from the second device does not drop the first
st, out = mobile.json('POST', '/api/folder/photo?name=clip2.mp4&path=alb1',
                      CLIP, headers={'Content-Type': 'video/mp4'})
check('upload from second device', st == 200 and
      out.get('kind') == 'video', (st, out))
st, out = admin.json('GET', '/api/user')
check('first device alive after upload from second', st == 200, (st, out))
# logout on the second device finishes only its own session
st, hdrs, data = mobile.req('GET', '/api/logout')
check('logout second device', st == 200, (st, hdrs))
st, out = mobile.json('GET', '/api/user')
check('second device logged out', st == 401 and
      out.get('errCode') == 'authErr', (st, out))
st, out = admin.json('GET', '/api/user')
check('first device alive after second logout', st == 200, (st, out))

# ----- 17.9: the site is closed while a long task runs -----
st, out = admin.json('GET', '/api/task')
check('task state is idle', st == 200 and out.get('maintenance') is False
      and out.get('task') is None and out.get('canStop') is False,
      (st, out))
st, out = admin.json('POST', '/api/users',
                     {'login': 'bob', 'name': 'Bob',
                      'password': 'bob12345'})
check('regular user created', st == 200, (st, out))
bob = Client()
st, out = bob.json('POST', '/api/login',
                   {'login': 'bob', 'password': 'bob12345'})
check('regular user login', st == 200, (st, out))
st, out = bob.json('GET', '/api/task')
check('task state is idle for a regular user',
      st == 200 and out.get('maintenance') is False, (st, out))
for name in ('actualize', 'sync', 'restore', 'integrity'):
    st, out = bob.json('POST', '/api/status/%s' % name)
    check('regular user cannot start %s' % name,
          st == 403 and out.get('errCode') == 'accessDenied', (st, out))
# a slow actualize: the window between the start and the end of the
# task is long enough to observe the maintenance mode
fastActualize = pa.albums.actualize


def slowActualize(progress=None):
    time.sleep(2)
    return fastActualize(progress)


pa.albums.actualize = slowActualize
try:
    st, out = admin.json('POST', '/api/status/actualize')
    check('actualize start', st == 200 and
          (out.get('task') or {}).get('state') == 'running', (st, out))
    st, out = admin.json('GET', '/api/task')
    task = out.get('task') or {}
    check('task window state for the initiator', st == 200 and
          out.get('maintenance') is True and out.get('mine') is True and
          out.get('canStop') is True and task.get('name') == 'actualize'
          and task.get('title') == 'Актуализация', (st, out))
    st, out = bob.json('GET', '/api/task')
    check('task window state for another user', st == 200 and
          out.get('maintenance') is True and out.get('mine') is False and
          out.get('canStop') is False, (st, out))
    st, out = anon.json('GET', '/api/task')
    check('task window state for an anonymous user', st == 200 and
          out.get('maintenance') is True and out.get('mine') is False,
          (st, out))
    st, out = bob.json('GET', '/api/folders')
    check('the site is closed for a user during actualize',
          st == 503 and out.get('errCode') == 'maintenance', (st, out))
    st, out = anon.json('GET', '/api/folders')
    check('the site is closed for an anonymous user during actualize',
          st == 503 and out.get('errCode') == 'maintenance', (st, out))
    st, out = admin.json('GET', '/api/folders')
    check('the site is closed for the initiator too',
          st == 503 and out.get('errCode') == 'maintenance', (st, out))
    st, out = admin.json('GET', '/api/status')
    check('the initiator still sees the status page data',
          st == 200 and 'summary' in out, (st, out))
    st, out = anon.json('GET', '/api/status')
    check('the status page data is closed for an anonymous user',
          st == 503 and out.get('errCode') == 'maintenance', (st, out))
    st, hdrs, data = anon.req('GET', '/', csrf=False)
    check('the page itself is served during maintenance (the window '
          'is drawn by the page)',
          st == 200 and b'<html' in data[:400].lower(), (st, data[:80]))
    st, out = bob.json('POST', '/api/task/stop')
    check('another user cannot stop the task',
          st == 403 and out.get('errCode') == 'accessDenied', (st, out))
    st, out = admin.json('POST', '/api/task/stop')
    check('stop request accepted', st == 200 and
          (out.get('task') or {}).get('cancelling') is True, (st, out))
    for _ in range(100):
        st, out = admin.json('GET', '/api/task')
        if not out.get('maintenance'):
            break
        time.sleep(0.1)
    check('the task stops and the site opens again',
          st == 200 and out.get('maintenance') is False and
          out.get('task') is None, (st, out))
    st, out = admin.json('GET', '/api/status')
    check('the stopped task state is cancelled',
          (out.get('task') or {}).get('state') == 'cancelled' and
          (out.get('task') or {}).get('message') ==
          'Остановлено пользователем', (st, out.get('task')))
    st, out = bob.json('GET', '/api/folders')
    check('the site works for a user after the stop', st == 200, (st, out))
    paths = [row.get('path') for row in (out.get('folders') or [])]
    check('the folder list is still valid after the stop',
          'alb1' in paths, paths)
    st, out = admin.json('POST', '/api/task/stop')
    check('nothing to stop when the site is idle',
          out.get('status') == 'error' and out.get('errCode') == 'busy',
          (st, out))
    st, out = admin.json('POST', '/api/status/actualize')
    check('the task can be started again after the stop',
          st == 200 and (out.get('task') or {}).get('state') == 'running',
          (st, out))
    for _ in range(200):
        st, out = admin.json('GET', '/api/task')
        if not out.get('maintenance'):
            break
        time.sleep(0.1)
    st, out = admin.json('GET', '/api/status')
    check('the task started again finishes', st == 200 and
          (out.get('task') or {}).get('state') == 'done',
          (st, out.get('task')))
finally:
    pa.albums.actualize = fastActualize

# ----- logout -----
st, hdrs, data = admin.req('GET', '/api/logout')
check('logout', st == 200, (st, hdrs))
st, out = admin.json('GET', '/api/user')
check('logged out device is unauthorized', st == 401 and
      out.get('errCode') == 'authErr', (st, out))

# ----- 17.9: актуализация — уже после старта веб-сервера -----
# (требование владельца: при запуске сначала поднимается сайт, а
# сканирование хранилища идёт после, как задача Status: администратор
# заходит и видит окно задачи с фазами актуализации)
from Status import Status
work2 = WORK + '_defer'
port2 = pick_port(18093, 'PA_TEST_DEFER_PORT')
prepare_work(work2, port=port2)
# на диске уже лежит папка с фото: её найдёт фоновая актуализация
os.makedirs(os.path.join(work2, 'storage', 'albums', 'rasklad'),
            exist_ok=True)
with open(os.path.join(work2, 'storage', 'albums', 'rasklad',
                       'defer-photo.png'), 'wb') as f:
    f.write(PNG)
os.chdir(work2)
seenStarts = []
realStart = Status.startActualize

def spyStart(self, user=None):
    seenStarts.append({'user': user, 'albums': len(self.pa.albums.albums)})
    return realStart(self, user)

Status.startActualize = spyStart
try:
    pa2 = Application(deferActualize=True)
finally:
    Status.startActualize = realStart
check('17.9: при отложенной актуализации хранилище до старта сервера не '
      'сканируется',
      len(seenStarts) == 1 and seenStarts[0]['user'] is None and
      seenStarts[0]['albums'] == 0, seenStarts)
conn2 = http.client.HTTPConnection('127.0.0.1', port2, timeout=60)
conn2.request('GET', '/api/setup')
r2 = conn2.getresponse()
setupData = r2.read()
setupStatus = r2.status
conn2.close()
check('17.9: сайт отвечает сразу после старта (актуализация идёт '
      'задачей)',
      setupStatus == 200 and b'"config"' in setupData,
      (setupStatus, setupData[:120]))
endAt = time.time() + 60
while time.time() < endAt and pa2.status.maintenanceTask() is not None:
    time.sleep(0.1)
check('17.9: фоновая актуализация старта находит папку с диска',
      pa2.status.maintenanceTask() is None and
      'rasklad' in pa2.albums.albums, sorted(pa2.albums.albums))
conn2 = http.client.HTTPConnection('127.0.0.1', port2, timeout=60)
conn2.request('GET', '/api/setup')
r2 = conn2.getresponse()
setupData = r2.read()
conn2.close()
check('17.9: после актуализации сайт открыт',
      r2.status == 200 and b'"config"' in setupData, r2.status)
try:
    pa2.destroy()
except Exception:
    pass
os.chdir(WORK)
shutil.rmtree(work2, ignore_errors=True)

print()
print('checks: %d, failed: %d' % (COUNTER[0], len(FAILED)))
for name in FAILED:
    print('  FAILED: %s' % name)
sys.stdout.flush()
os._exit(1 if FAILED else 0)
