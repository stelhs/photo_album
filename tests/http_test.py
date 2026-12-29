# -*- coding: utf-8 -*-
# quick standalone check of the patched HttpServer
import sys, os, json, time, socket, threading, gzip
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
import tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
from testlib import pick_ports
TMPDIR = tempfile.mkdtemp(prefix='pa_http_test_')
os.chdir(ROOT)
sys.path.insert(0, os.path.join(ROOT, 'lib'))
sys.path.insert(0, 'lib')
from HttpServer import *
from Task import Task

PORT, PORT2 = pick_ports(2, 18099, 'PA_HTTP_TEST_PORT')
tmpf = os.path.join(TMPDIR, 'range_test.bin')
with open(tmpf, 'wb') as f:
    f.write(b'0123456789abcdef' * 100)   # 1600 bytes
size = os.path.getsize(tmpf)

srv = HttpServer('127.0.0.1', PORT, wwwDir='www')
srv.setCsrfProtect(True, exempt=['/api/form'])
events = []
srv.setSecurityCb(lambda kind, detail: events.append((kind, detail)))


def hJson(args, conn):
    return {'method': 'json', 'q': args}


def hPost(args, conn):
    return {'len': len(conn.bodyBytes()), 'xrw':
            conn.headerOr('X-Requested-With', '')}


def hFile(args, conn):
    return FileResponse(tmpf, 'application/octet-stream',
                        downloadName='тест файл.bin',
                        cacheControl='private, max-age=3600',
                        etag='abc123')


def hUpload(args, conn):
    total = 0
    while True:
        chunk = conn.readChunk(4096)
        if not chunk:
            break
        total += len(chunk)
    return {'total': total}


def hBigJson(args, conn):
    return {'rows': ['row-%d' % i for i in range(400)]}


def hCookie(args, conn):
    conn.setCookie('sid', 'v')
    return {'ok': 1}


srv.setReqHandler('GET', '/api/json', hJson, retJson=True)
srv.setReqHandler('POST', '/api/post', hPost, retJson=True)
srv.setReqHandler('POST', '/api/form', hPost, retJson=True)
srv.setReqHandler('GET', '/api/file', hFile, retJson=False)
srv.setReqHandler('POST', '/api/upload', hUpload, retJson=True)
srv.setReqHandler('GET', '/api/cookie', hCookie, retJson=True)
srv.setReqHandler('GET', '/api/bigjson', hBigJson, retJson=True)


def req(raw):
    s = socket.create_connection(('127.0.0.1', PORT), timeout=10)
    s.sendall(raw)
    data = b''
    s.settimeout(3)
    try:
        while True:
            b = s.recv(65536)
            if not b:
                break
            data += b
    except Exception:
        pass
    s.close()
    return data


def head(body):
    return body.split(b'\r\n\r\n', 1)[0]


fails = []


def check(name, cond, extra=''):
    print(('ok   ' if cond else 'FAIL ') + name + (' ' + str(extra)
                                                  if not cond else ''))
    if not cond:
        fails.append(name)


# 1. json + headers
r = req(b'GET /api/json?a=1 HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n')
h = head(r).decode('latin-1')
body = r.split(b'\r\n\r\n', 1)[1]
check('json 200', h.startswith('HTTP/1.1 200 OK'))
check('nosniff', 'X-Content-Type-Options: nosniff' in h)
check('referrer', 'Referrer-Policy: same-origin' in h)
check('json no-store', 'Cache-Control: private, no-store' in h)
check('json body', json.loads(body.decode())['q'] == {'a': '1'})

# 2. csrf: POST without header -> 403
r = req(b'POST /api/post HTTP/1.1\r\nHost: x\r\nContent-Length: 4\r\n'
        b'Connection: close\r\n\r\nabcd')
check('csrf 403', head(r).startswith(b'HTTP/1.1 403 Forbidden'),
      head(r)[:120])
check('csrf json', b'csrf' in r)

# 3. POST with X-Requested-With
r = req(b'POST /api/post HTTP/1.1\r\nHost: x\r\nX-Requested-With: '
        b'XMLHttpRequest\r\nContent-Length: 4\r\nConnection: close\r\n'
        b'\r\nabcd')
check('csrf ok', head(r).startswith(b'HTTP/1.1 200 OK'), head(r)[:150])
check('body read', json.loads(r.split(b'\r\n\r\n', 1)[1].decode())['len']
      == 4)

# 3b. X-CSRF header instead
r = req(b'POST /api/post HTTP/1.1\r\nHost: x\r\nX-CSRF: 1\r\n'
        b'Content-Length: 2\r\nConnection: close\r\n\r\nab')
check('x-csrf ok', head(r).startswith(b'HTTP/1.1 200 OK'))

# 3c. cross-origin denied even with the header
r = req(b'POST /api/post HTTP/1.1\r\nHost: x\r\nOrigin: http://evil.com'
        b'\r\nX-Requested-With: XMLHttpRequest\r\nContent-Length: 0\r\n'
        b'Connection: close\r\n\r\n')
check('cross-origin 403', head(r).startswith(b'HTTP/1.1 403 Forbidden'))

# 3d. exempt path without the header (login form)
r = req(b'POST /api/form HTTP/1.1\r\nHost: x\r\nOrigin: http://x\r\n'
        b'Content-Length: 2\r\nConnection: close\r\n\r\nab')
check('exempt ok', head(r).startswith(b'HTTP/1.1 200 OK'), head(r)[:120])

# 4. file without Range
r = req(b'GET /api/file HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n')
h = head(r).decode('latin-1')
b = r.split(b'\r\n\r\n', 1)[1]
check('file 200', h.startswith('HTTP/1.1 200 OK'))
check('accept-ranges', 'Accept-Ranges: bytes' in h)
check('file size', len(b) == size, len(b))
check('file body', b == open(tmpf, 'rb').read())
check('etag', 'ETag: "abc123"' in h)
check('cache-control', 'Cache-Control: private, max-age=3600' in h)
check('disposition', 'Content-Disposition: attachment; filename="' in h
      and 'filename*=UTF-8' in h)

# 5. Range: bytes=10-19
r = req(b'GET /api/file HTTP/1.1\r\nHost: x\r\nRange: bytes=10-19\r\n'
        b'Connection: close\r\n\r\n')
h = head(r).decode('latin-1')
b = r.split(b'\r\n\r\n', 1)[1]
check('206', h.startswith('HTTP/1.1 206 Partial Content'), h[:60])
check('content-range', 'Content-Range: bytes 10-19/%d' % size in h)
check('range len', len(b) == 10, len(b))
check('range data', b == open(tmpf, 'rb').read()[10:20])

# 5b. bytes=1500-
r = req(b'GET /api/file HTTP/1.1\r\nHost: x\r\nRange: bytes=1500-\r\n'
        b'Connection: close\r\n\r\n')
b = r.split(b'\r\n\r\n', 1)[1]
check('open range', len(b) == 100 and b == open(tmpf, 'rb').read()[1500:])

# 5c. bytes=-50 (suffix)
r = req(b'GET /api/file HTTP/1.1\r\nHost: x\r\nRange: bytes=-50\r\n'
        b'Connection: close\r\n\r\n')
b = r.split(b'\r\n\r\n', 1)[1]
check('suffix range', len(b) == 50 and b == open(tmpf, 'rb').read()[-50:])

# 5d. bad range
r = req(b'GET /api/file HTTP/1.1\r\nHost: x\r\nRange: bytes=5000-\r\n'
        b'Connection: close\r\n\r\n')
h = head(r).decode('latin-1')
check('416', h.startswith('HTTP/1.1 416'), h[:60])
check('416 range hdr', 'Content-Range: bytes */%d' % size in h)

# 5e. garbage range
r = req(b'GET /api/file HTTP/1.1\r\nHost: x\r\nRange: xxx\r\n'
        b'Connection: close\r\n\r\n')
check('416 garbage', head(r).startswith(b'HTTP/1.1 416'))

# 5f. If-None-Match
r = req(b'GET /api/file HTTP/1.1\r\nHost: x\r\nIf-None-Match: "abc123"'
        b'\r\nConnection: close\r\n\r\n')
check('304', head(r).startswith(b'HTTP/1.1 304 Not Modified'),
      head(r)[:60])

# 6. streaming upload
payload = b'x' * 100000
r = req(b'POST /api/upload HTTP/1.1\r\nHost: x\r\nX-Requested-With: '
        b'XMLHttpRequest\r\nContent-Length: %d\r\nConnection: close\r\n'
        b'\r\n' % len(payload) + payload)
body = r.split(b'\r\n\r\n', 1)[1]
check('stream upload', json.loads(body.decode())['total'] == len(payload),
      body[:80])

# 6b. chunked upload
chunked = b''
part = b'y' * 3000
chunked += b'%x\r\n' % len(part) + part + b'\r\n'
chunked += b'0\r\n\r\n'
r = req(b'POST /api/upload HTTP/1.1\r\nHost: x\r\nX-CSRF: 1\r\n'
        b'Transfer-Encoding: chunked\r\nConnection: close\r\n\r\n' +
        chunked)
body = r.split(b'\r\n\r\n', 1)[1]
check('chunked upload', json.loads(body.decode())['total'] == 3000,
      body[:80])

# 7. cookie flags
r = req(b'GET /api/cookie HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n')
h = head(r).decode('latin-1')
check('cookie httponly', 'HttpOnly' in h and 'SameSite=Lax' in h)
check('cookie no secure over http', 'Secure' not in h)

# 8. static white list
r = req(b'GET /index.html HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n')
h = head(r).decode('latin-1')
check('static html', h.startswith('HTTP/1.1 200 OK'), h[:60])
check('x-frame', 'X-Frame-Options: SAMEORIGIN' in h)
# 21.5: a text asset is gzipped, carries the version ETag and is cached
# for a year when the URL has the version (?v=)
r = req(b'GET /js/common.js HTTP/1.1\r\nHost: x\r\n'
        b'Accept-Encoding: gzip\r\nConnection: close\r\n\r\n')
h = head(r).decode('latin-1')
body = r.split(b'\r\n\r\n', 1)[1]
version = ''
for row in h.split('\r\n'):
    if row.lower().startswith('etag:'):
        version = row.split(':', 1)[1].strip().strip('"')
commonRaw = os.path.getsize(os.path.join(ROOT, 'www', 'js', 'common.js'))
check('static js is gzipped (21.5)',
      'Content-Encoding: gzip' in h and 'Content-Type: text/javascript' in h
      and len(body) < commonRaw * 0.6 and version != '',
      (h[:300], len(body), commonRaw))
r = req(('GET /js/common.js?v=%s HTTP/1.1\r\nHost: x\r\n'
         'Connection: close\r\n\r\n' % version).encode())
h = head(r).decode('latin-1')
check('a versioned static file is immutable for a year (21.5)',
      'max-age=31536000' in h and 'immutable' in h, h[:300])
r = req(('GET /js/common.js HTTP/1.1\r\nHost: x\r\n'
         'If-None-Match: "%s"\r\nConnection: close\r\n\r\n'
         % version).encode())
check('a static file revalidates into 304 (21.5)',
      head(r).startswith(b'HTTP/1.1 304'), head(r)[:60])
htmlBody = r_index = None
r = req(b'GET /index.html HTTP/1.1\r\nHost: x\r\n'
        b'Connection: close\r\n\r\n')
indexHtml = r.split(b'\r\n\r\n', 1)[1].decode('utf-8', 'replace')
check('the page gets the version in its asset urls (21.5)',
      ('js/Ui.js?v=' + version) in indexHtml and
      ('css/ui.css?v=' + version) in indexHtml, indexHtml[:300])
r = req(b'GET /js/ModFolder.js HTTP/1.1\r\nHost: x\r\n'
        b'Connection: close\r\n\r\n')
jsText = r.split(b'\r\n\r\n', 1)[1].decode('utf-8', 'replace')
check('js module imports carry the version too (21.5)',
      ('./PhotoViewer.js?v=' + version) in jsText, jsText[:200])
r = req(b'GET /../configs/photoalbum.conf HTTP/1.1\r\nHost: x\r\n'
        b'Connection: close\r\n\r\n')
check('traversal', head(r).startswith(b'HTTP/1.1 404'), head(r)[:60])
check('traversal cb', any(e[0] == 'pathTraversal' for e in events), events)

# 9. header limits
big = b'X-A: ' + b'z' * 40000 + b'\r\n'
r = req(b'GET /api/json HTTP/1.1\r\nHost: x\r\n' + big +
        b'Connection: close\r\n\r\n')
check('431 big header', head(r).startswith(b'HTTP/1.1 431'), head(r)[:60])

# 10. long url -> 414
r = req(b'GET /api/json?' + b'a=1&' * 4000 + b' HTTP/1.1\r\n'
        b'Host: x\r\nConnection: close\r\n\r\n')
check('414 long url', head(r).startswith(b'HTTP/1.1 414'), head(r)[:60])

# 11. keep-alive still works (two requests on one connection)
print('MARK: creating conn')
s = socket.create_connection(('127.0.0.1', PORT), timeout=5)
s.sendall(b'GET /api/json HTTP/1.1\r\nHost: x\r\nConnection: keep-alive'
          b'\r\n\r\n')
time.sleep(0.3)
print('MARK: sent 1')
d1 = s.recv(65536)
print('MARK: got d1', len(d1), d1[:300])
s.sendall(b'GET /api/json HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n')
time.sleep(0.3)
d2 = b''
try:
    while True:
        part = s.recv(65536)
        if not part:
            break
        d2 += part
except Exception:
    pass
s.close()
check('keep-alive 2 answers',
      d1.count(b'HTTP/1.1 200') == 1 and
      (d1 + d2).count(b'HTTP/1.1 200') == 2, (d1[:40], d2[:40]))

# 11a. HTTP/1.1 keep-alive by default (RFC 7230 6.3): without a
# Connection header the connection stays open after a response
s = socket.create_connection(('127.0.0.1', PORT), timeout=5)
s.sendall(b'GET /api/json HTTP/1.1\r\nHost: x\r\n\r\n')
d1 = s.recv(65536)
s.settimeout(2)
s.sendall(b'GET /api/json HTTP/1.1\r\nHost: x\r\nConnection: close'
          b'\r\n\r\n')
d2 = b''
try:
    while True:
        part = s.recv(65536)
        if not part:
            break
        d2 += part
except Exception:
    pass
s.close()
check('keep-alive is default for HTTP/1.1',
      b'Connection: Keep-Alive' in d1 and
      (d1 + d2).count(b'HTTP/1.1 200') == 2, (d1[:80], d2[:80]))

# 11b. Connection: close closes the connection and answers close
r = req(b'GET /api/json HTTP/1.1\r\nHost: x\r\nConnection: close'
        b'\r\n\r\n')
check('Connection: close is honored',
      b'Connection: close' in head(r), head(r)[-60:])

# 11c. gzip for big text answers (by Accept-Encoding)
r = req(b'GET /api/bigjson HTTP/1.1\r\nHost: x\r\n'
        b'Accept-Encoding: gzip\r\nConnection: close\r\n\r\n')
h = head(r).decode('latin-1')
body = r.split(b'\r\n\r\n', 1)[1]
gzOk = False
try:
    gzOk = len(json.loads(gzip.decompress(body).decode())['rows']) == 400
except Exception:
    pass
check('gzip json answer',
      'Content-Encoding: gzip' in h and gzOk, (h[-120:], len(body)))
r = req(b'GET /api/bigjson HTTP/1.1\r\nHost: x\r\n'
        b'Connection: close\r\n\r\n')
h = head(r).decode('latin-1')
check('no gzip without Accept-Encoding',
      'Content-Encoding: gzip' not in h, h[-120:])

# 11d. A connection closed from its own task must be removed from
# HttpServer._connections; otherwise the server starts answering 503 at
# maxConnections after 200 sequential requests.
manyOk = True
for i in range(230):
    r = req(b'GET /api/json?n=%d HTTP/1.1\r\nHost: x\r\n'
            b'Connection: close\r\n\r\n' % i)
    if not head(r).startswith(b'HTTP/1.1 200 OK'):
        manyOk = False
        break
time.sleep(0.5)
live = len(srv.connections())
check('230 sequential connections are served and cleaned up',
      manyOk and live <= 5, (manyOk, live))

# 12. maxBodySize: a regular handler gets 413, a streaming one
# (streamBody=True) reads the body itself and has no such limit
srv2 = HttpServer('127.0.0.1', PORT2, wwwDir='www',
                   maxBodySize=1000000)
srv2.setCsrfProtect(True)


def hStream(args, conn):
    total = 0
    while True:
        chunk = conn.readChunk(4096)
        if not chunk:
            break
        total += len(chunk)
    return {'total': total}


srv2.setReqHandler('POST', '/api/plain', hPost, retJson=True)
srv2.setReqHandler('POST', '/api/stream', hStream, retJson=True,
                   streamBody=True)


def hStreamHead(args, conn):
    total = 0
    while True:
        chunk = conn.readChunk(65536)
        if not chunk:
            break
        total += len(chunk)
    return {'total': total, 'head': len(conn.bodyBytes())}


srv2.setReqHandler('POST', '/api/streamhead', hStreamHead,
                   retJson=True, streamBody=True)


def req2(raw):
    s = socket.create_connection(('127.0.0.1', PORT2), timeout=10)
    s.sendall(raw)
    data = b''
    s.settimeout(3)
    try:
        while True:
            b = s.recv(65536)
            if not b:
                break
            data += b
    except Exception:
        pass
    s.close()
    return data


bigBody = b'x' * (srv2._maxBodySize + 1000)
r = req2(b'POST /api/plain HTTP/1.1\r\nHost: x\r\n'
         b'X-Requested-With: XMLHttpRequest\r\n'
         b'Content-Length: %d\r\nConnection: close\r\n\r\n' %
         len(bigBody) + bigBody)
check('413 body over limit',
      head(r).startswith(b'HTTP/1.1 413'), head(r)[:60])
r = req2(b'POST /api/stream HTTP/1.1\r\nHost: x\r\n'
         b'X-Requested-With: XMLHttpRequest\r\n'
         b'Content-Length: %d\r\nConnection: close\r\n\r\n' %
         len(bigBody) + bigBody)
ok = head(r).startswith(b'HTTP/1.1 200')
body = r.split(b'\r\n\r\n', 1)[1] if ok else b''
check('streaming handler body over limit',
      ok and json.loads(body.decode())['total'] == len(bigBody),
      (head(r)[:80], body[:80]))

# 13. A streamed body is not kept in memory: bodyBytes() keeps
# only the head (streamHeadSize), otherwise a big video upload
# becomes quadratic in time and eats memory
t0 = time.time()
r = req2(b'POST /api/streamhead HTTP/1.1\r\nHost: x\r\n'
         b'X-Requested-With: XMLHttpRequest\r\n'
         b'Content-Length: %d\r\nConnection: close\r\n\r\n' %
         len(bigBody) + bigBody)
elapsed = time.time() - t0
ok = head(r).startswith(b'HTTP/1.1 200')
body = r.split(b'\r\n\r\n', 1)[1] if ok else b''
info = json.loads(body.decode()) if ok else {}
check('streamed body keeps only the head in memory',
      ok and info.get('total') == len(bigBody) and
      info.get('head', 0) <= srv2.streamHeadSize,
      (head(r)[:80], body[:120]))
check('streamed body is read fast', elapsed < 5, elapsed)

# 19.12: "Expect: 100-continue" (curl sends it for big bodies, Apache
# forwards it to the backend): the server answers 100 Continue at once
# and then takes the body, instead of waiting for it forever
sx = socket.create_connection(('127.0.0.1', PORT), timeout=10)
sx.sendall(b'POST /api/post HTTP/1.1\r\nHost: x\r\n'
           b'X-Requested-With: XMLHttpRequest\r\n'
           b'Expect: 100-continue\r\n'
           b'Content-Length: 11\r\nConnection: close\r\n\r\n')
sx.settimeout(5)
firstParts = b''
try:
    while b'\r\n\r\n' not in firstParts:
        chunk = sx.recv(4096)
        if not chunk:
            break
        firstParts += chunk
except Exception:
    pass
gotContinue = firstParts.startswith(b'HTTP/1.1 100 Continue')
sx.sendall(b'hello world')
rest = b''
try:
    while True:
        chunk = sx.recv(65536)
        if not chunk:
            break
        rest += chunk
except Exception:
    pass
sx.close()
afterHead = rest.split(b'\r\n\r\n', 1)
afterBody = json.loads(afterHead[1].decode()) if len(afterHead) > 1 else {}
check('a request with Expect: 100-continue gets 100 Continue at once',
      gotContinue and afterHead and
      afterHead[0].startswith(b'HTTP/1.1 200') and
      afterBody.get('len') == 11, (firstParts[:60], rest[:120]))

print('FAILS:', fails)
import sys as _s; _s.stdout.flush()
os._exit(1 if fails else 0)
