import datetime
import threading
import socket
import select
import ssl
import json
import time
import urllib.parse
from Task import *
from Syslog import *
from common import *

class HttpHandlerError(Exception):
    def __init__(s, msg, errCode=""):
        s.errCode = errCode
        super().__init__(msg)


    def code(s):
        return s.errCode


class Response():
    # Response with own content type and status. Http url handler can return
    # it instead of serializable data to send binary content (images, files)
    # or response with specific status.
    def __init__(s, data="", contentType="text/plain", status="200 OK",
                 headers=None):
        s._data = data
        s._contentType = contentType
        s._status = status
        s._headers = headers


    def data(s):
        return s._data


    def contentType(s):
        return s._contentType


    def status(s):
        return s._status


    def headers(s):
        return s._headers


class HttpServerError(Exception):
    pass

class HttpConnection(Exception):
    pass

class HttpConnectionHeaderError(HttpConnection):
    pass

class HttpConnectionCookieError(HttpConnection):
    pass

class HttpConnectionBodyError(HttpConnection):
    pass

class HttpConnectionSslError(HttpConnection):
    pass


class HttpServer():
    # Connection socket read timeout in seconds. Also used as idle timeout
    # for keep-alive connections.
    readTimeout = 120
    # Maximum time (seconds) to wait while client accepts responce data.
    # Slow clients (phone over wifi) may take a long time for big photo.
    writeTimeout = 120

    def __init__(s, host, port, wwwDir=None,
                 serverCertFile=None, serverKeyFile=None, clientCertFile=None,
                 maxBodySize=None):
        s._host = host
        s._port = port
        s._wwwDir = wwwDir
        s._isHttps = True if serverCertFile else False
        s._serverCertFile = serverCertFile
        s._serverKeyFile = serverKeyFile
        s._clientCertFile = clientCertFile
        s._maxBodySize = maxBodySize

        s.log = Syslog("http_server_%s:%d" % (host, port))

        s._listenedSock = None
        s._connections = []
        s._lock = threading.Lock()
        s._bindError = None

        s._task = Task('http_server_%s:%d' % (host, port), s.taskDo)
        s._task.start()
        s._reqHandlers = []

        # Wait for listen socket to be opened. Otherwise bind/listen error
        # (port is busy, wrong cert and so on) leaves silently dead server.
        for i in range(50):
            if s._listenedSock or s._bindError:
                break
            time.sleep(0.1)

        if s._bindError:
            s._task.remove()
            raise HttpServerError("can't listen %s:%s: %s" % (
                                  host, port, s._bindError))

        if not s._listenedSock:
            s._task.remove()
            raise HttpServerError("can't listen %s:%s: timeout" % (host, port))


    def addr(s):
        return "http%s://%s:%s" % ('s' if s._isHttps else '',s._host, s._port)


    def setReqHandler(s, method, url, cb, requiredFields=[], retJson=True, errLog=False):
        reqHandler = HttpServer.ReqHandler(method, url, cb, requiredFields, retJson, errLog)
        s._reqHandlers.append(reqHandler)
        return reqHandler


    def reqHandlers(s):
        return s._reqHandlers


    def wwwDir(s):
        return s._wwwDir


    def connections(s):
        return s._connections


    def taskDo(s):
        s._listenedSock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s._listenedSock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s._listenedSock.settimeout(1.0)
        try:
            s._listenedSock.bind((s._host, s._port))
            s._listenedSock.listen(50)
        except Exception as e:
            s._bindError = e
            s.log.err("bind %s:%s error: %s" % (s._host, s._port, e))
            s._listenedSock.close()
            s._listenedSock = None
            return

        if s._isHttps:
            sslCtx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            sslCtx.load_cert_chain(certfile=s._serverCertFile, keyfile=s._serverKeyFile)
            if s._clientCertFile:
                sslCtx.load_verify_locations(cafile=s._clientCertFile)
                sslCtx.verify_mode = ssl.CERT_REQUIRED

        while 1:
            Task.sleep(0)
            while 1:
                Task.sleep(0)
                try:
                    conn, addr = s._listenedSock.accept()
                except socket.error:
                    if not s._listenedSock:
                        return
                    continue
                except Exception as e:
                    s.log.err("accept error: %s" % e)
                    Task.sleep(100)
                    continue
                break

            if not s._listenedSock:
                return

            if s._isHttps:
                try:
                    # Handshake is made in connection task. Connection that
                    # doesn't complete handshake doesn't block server.
                    conn = sslCtx.wrap_socket(conn, server_side=True,
                                              do_handshake_on_connect=False)
                except ssl.SSLError as e:
                    s.log.err("client %s: SSL handshake failed: %s" % (addr, e))
                    continue

            httpConn = HttpServer.Connection(s, conn, addr, s._wwwDir, s._isHttps)
            with s._lock:
                s._connections.append(httpConn)
            httpConn.run()


    @staticmethod
    def parseHttpRequest(req):
        endPos = req.find("\r\n\r\n")
        if endPos == -1:
            endPos = req.find("\n\n")
            if endPos == -1:
                return None
            header = req[:endPos]
            body = req[endPos + 2:]
        else:
            header = req[:endPos]
            body = req[endPos + 4:]

        if not body:
            body = None

        lines = header.split("\n")
        if not len(lines):
            return None

        parts = lines[0].split()
        if len(parts) != 3:
            return None

        method, url, version = parts

        attrs = []
        for line in lines[1:]:
            if not line.strip():
                continue

            row = line.split(":", 1)
            if len(row) < 2:
                continue
            name = row[0].strip()
            val = row[1].strip()
            attrs.append((name, val))

        return (method, url, version, attrs, body)


    @staticmethod
    def parseHttpResponce(resp):
        parts = resp.split("\r\n\r\n")
        if not len(parts):
            return

        header = parts[0]
        body = None
        if len(parts) > 1:
            body = parts[1]

        lines = header.split("\n")
        if not len(lines):
            return None

        if not len(lines):
            return None

        parts = lines[0].split()
        if len(parts) < 3:
            return None

        version = parts[0]
        code = parts[1]

        attrs = []
        for line in lines[1:]:
            if not line.strip():
                continue

            row = line.split(":", 1)
            if len(row) < 2:
                continue
            name = row[0].strip()
            val = row[1].strip()
            attrs.append((name, val))

        return (version, code, attrs, body)


    @staticmethod
    def parseParamsString(line):
        args = {}
        for keyVal in line.split("&"):
            if not keyVal:
                continue
            row = keyVal.split("=", 1)
            if len(row) < 2:
                continue
            key, val = row
            args[urllib.parse.unquote_plus(key)] = urllib.parse.unquote_plus(val)
        return args


    @staticmethod
    def urlDecode(s):
        return urllib.parse.unquote(s)


    @staticmethod
    def urlToRegex(url):
        # Url can contain {name} placeholders. Value matched by placeholder
        # is stored to request args under the 'name' key. Placeholder
        # {name:any} matches the rest of the path including slashes.
        import re
        pattern = ""
        for part in re.split(r'(\{\w+(?::\w+)?\})', url):
            if not part:
                continue
            if part.startswith('{') and part.endswith('}'):
                name = part[1:-1]
                if ':any' in name:
                    name = name.split(':')[0]
                    pattern += "(?P<%s>.+)" % name
                else:
                    pattern += "(?P<%s>[^/]+)" % name
            else:
                pattern += re.escape(part)
        return re.compile("^%s$" % pattern)


    def __repr__(s):
        msg = "HttpServer: %s\n" % s.addr()
        for h in s._reqHandlers:
            msg += "\t%s %s\n" % (h.method, h.url)
        return msg


    def destroy(s):
        print("destroy HttpServer")
        s._task.remove()
        with s._lock:
            connections = s._connections

        for conn in connections:
            conn.close()
        if s._listenedSock:
            s._listenedSock.shutdown(socket.SHUT_RDWR)
            s._listenedSock.close()
        s._listenedSock = None


    class ReqHandler():
        def __init__(s, method, url, handler, requiredFields, retJson, errLog):
            s.method = method
            s.url = url
            s.handler = handler
            s.requiredFields = requiredFields
            s.retJson = retJson
            s.errLog = errLog
            s.urlRegex = HttpServer.urlToRegex(url)
            if errLog:
                s.log = Syslog("HttpServer.ReqHandler %s" % url)


        def match(s, method, url):
            if method != s.method:
                return None
            return s.urlRegex.match(url)


        def call(s, conn, args):
            m = s.urlRegex.match(conn.url())
            if m:
                for key, val in m.groupdict().items():
                    args[key] = HttpServer.urlDecode(val)
            for f in s.requiredFields:
                if f not in args:
                    return json.dumps({'status': 'error',
                                       'reason': "filed '%s' is absent in %s request" % (
                                       f, s.method)})

            try:
                ret = None
                ret = s.handler(args, conn)
                content = ret
            except HttpHandlerError as e:
                if s.errLog:
                    s.log.err("HttpHandlerError: %s" % e)
                body = json.dumps({'status': 'error',
                                   'reason': '%s' % e,
                                   'errCode': e.code()})
                status = '200 OK'
                if e.code() == 'authErr':
                    status = '401 Unauthorized'
                elif e.code() == 'notFound':
                    status = '404 Not Found'
                if s.retJson == False:
                    # non-json handlers (browser requests <img>, files):
                    # error must have http error status, not json 200
                    return Response(body, 'application/json', status)
                return body
            except KeyError as e:
                # missed field in request args or json body
                err = json.dumps({'status': 'error',
                                  'reason': "field '%s' is absent" % e})
                return err
            except json.decoder.JSONDecodeError as e:
                return json.dumps({'status': 'error',
                                   'reason': "json decode error: %s" % e})
            if isinstance(ret, Response):
                return ret
            try:
                if s.retJson:
                    if not ret:
                        ret = {}
                    ret['status'] = 'ok'
                    content = json.dumps(ret)
                return content
            except TypeError as e:
                err = "Http url handler %s return not seriable data.\n" \
                      "Error: %s.\n" \
                      "Data: %s" % (s.url, e, ret if ret else '')
                if s.errLog:
                    s.log.err(err)
                return json.dumps({'status': 'error',
                                   'reason': err})


        def __repr__(s):
            return "HttpServer.ReqHandler:%s" % s.url



    class Connection():
        def __init__(s, server, conn, remoteAddr, wwwDir=None,
                     isHttps=False):
            s._server = server
            s._conn = conn
            s._wwwDir = wwwDir
            s._isHttps = isHttps
            s._remoteAddr = remoteAddr
            s._name = "%s:%d" % (remoteAddr[0], remoteAddr[1])
            s.log = Syslog("http_connection_%s:%d" % (remoteAddr[0], remoteAddr[1]))
            s.log.mute('debug')

            s.respHeaders = []
            s._keep_alive = False
            s._task = Task("http_connection_%s:%d" % (remoteAddr[0], remoteAddr[1]),
                           s.taskDo, autoremove=True)
            s._headers = []
            s._body = ""
            s._bodyBytes = b""
            s._url = ""


        def name(s):
            return s._name


        def url(s):
            return s._url


        def remoteAddr(s):
            return "%s:%s" % (s._remoteAddr[0], s._remoteAddr[1])


        def headers(s):
            return s._headers


        def header(s, name):
            name = name.lower()
            for key, val in s._headers:
                if key.lower() == name:
                    return val
            raise HttpConnectionHeaderError('header %s has absent in request' % name)


        def body(s):
            return s._body


        def bodyBytes(s):
            return s._bodyBytes


        def bodyJson(s):
            try:
                return json.loads(s._body)
            except json.decoder.JSONDecodeError as e:
                raise HttpHandlerError("Json decode error: %s. Body: %s" % (
                                       e, s._body))


        def setCookie(s, key, val, path='/', max_age=94608000):
            s.setHeader("Set-Cookie: %s=%s; path=%s; Max-Age=%s" % (key, val, path, max_age))


        def removeCookie(s, key):
            s.setHeader("Set-Cookie: %s=delete; Max-Age=-1" % key)


        def cookies(s):
            cookies = []
            for key, val in s.headers():
                if key != 'Cookie':
                    continue

                items = val.split(';')
                for item in items:
                    key, val = item.split('=')
                    cookies.append((key.strip(), val.strip()))
            return cookies


        def cookie(s, name):
            for key, val in s.cookies():
                if key == name:
                    return val
            raise HttpConnectionCookieError('cookie %s has absent in request' % name)


        def setHeader(s, row):
            s.respHeaders.append(row)


        def run(s):
            s._task.start()


        def task(s):
            return s._task


        def clientCrt(s):
            try:
                crt = {}
                crt['subject'] = {}
                crt['issuer'] = {}

                c = s._conn.getpeercert()
                if not c:
                    return None

                for item in c['subject']:
                    key = item[0][0]
                    val = item[0][1]
                    crt['subject'][key] = val

                for item in c['issuer']:
                    key = item[0][0]
                    val = item[0][1]
                    crt['issuer'][key] = val

                crt['version'] = c['version']
                crt['serialNumber'] = c['serialNumber']
                crt['notBefore'] = datetime.datetime.strptime(c['notBefore'], '%b %d %H:%M:%S %Y %Z')
                crt['notAfter'] = datetime.datetime.strptime(c['notAfter'], '%b %d %H:%M:%S %Y %Z')
                return crt
            except KeyError as e:
                return None


        def clientCrtDateCheck(s, crt):
            now = datetime.datetime.now()
            if now >= crt['notAfter']:
                raise HttpConnectionSslError('Client certificate has expired')
            if now < crt['notBefore']:
                raise HttpConnectionSslError('Client certificate has not yet entered into force')


        def recvSome(s):
            # Returns bytes or None if connection is closed/error.
            # b'' means "no data yet".
            # Poll with select (nonblocking check) and read with blocking
            # recv, so kernel gives data as soon as it arrives.
            try:
                readable, _, _ = select.select([s._conn], [], [], 0.2)
            except Exception as e:
                s.log.debug("select error: %s" % e)
                return None
            if not readable:
                return b''
            try:
                data = s._conn.recv(65536)
            except (socket.timeout, ssl.SSLWantReadError, ssl.SSLWantWriteError, BlockingIOError):
                return b''
            except Exception as e:
                s.log.debug("recv error: %s" % e)
                return None
            if not data:
                return None
            return data


        def taskDo(s):
            if s._isHttps:
                try:
                    s._conn.settimeout(10)
                    s._conn.do_handshake()
                    s._conn.settimeout(0.2)
                except Exception as e:
                    s.log.err('client %s: SSL handshake failed: %s' % (s.remoteAddr(), e))
                    s.close()
                    return
                try:
                    crt = s.clientCrt()
                    if crt:
                        s.clientCrtDateCheck(crt)
                except HttpConnectionSslError as e:
                    s.log.err('client certificate incorrect: %s' % e)
                    s.close()
                    return
            else:
                try:
                    s._conn.settimeout(0.2)
                except Exception:
                    pass

            buf = b''
            lastActivity = time.time()
            while 1:
                Task.sleep(0)

                headerEnd = buf.find(b'\r\n\r\n')
                if headerEnd == -1:
                    data = s.recvSome()
                    if data is None:
                        s.close()
                        return
                    if data:
                        buf += data
                        lastActivity = time.time()
                        continue
                    if time.time() - lastActivity > HttpServer.readTimeout:
                        s.close()
                        return
                    continue

                headerText = buf[:headerEnd].decode('latin-1')
                rest = buf[headerEnd + 4:]

                try:
                    parts = HttpServer.parseHttpRequest(headerText + "\r\n\r\n")
                    method, url, version, s._headers, _ = parts
                except (IndexError, TypeError):
                    s.close()
                    return

                contentLen = 0
                try:
                    contentLen = int(s.header('Content-Length'))
                except (HttpConnectionHeaderError, ValueError):
                    pass

                maxBody = s._server._maxBodySize
                if maxBody and contentLen > maxBody:
                    s.log.err("%s %s: body %d bytes exceeds limit %d" % (
                              method, url, contentLen, maxBody))
                    s.respSend("413 Payload Too Large",
                               "Payload Too Large", "text/plain", keepAlive=False)
                    s.close()
                    return

                while len(rest) < contentLen:
                    data = s.recvSome()
                    if data is None:
                        s.close()
                        return
                    if data:
                        rest += data
                        lastActivity = time.time()
                        continue
                    if time.time() - lastActivity > HttpServer.readTimeout:
                        s.close()
                        return

                s._bodyBytes = rest[:contentLen]
                buf = rest[contentLen:]
                # body() stays text (compatible with existed code), binary data
                # is available by bodyBytes()
                try:
                    s._body = s._bodyBytes.decode('utf-8')
                except UnicodeDecodeError:
                    s._body = s._bodyBytes.decode('latin-1')

                s.log.debug("%s %s" % (method, url))
                page, args = s.parseUrl(url)
                if not args:
                    args = {}
                s._url = page

                s._keep_alive = False
                try:
                    if s.header('Connection').lower() == 'keep-alive':
                        s._keep_alive = True
                except HttpConnectionHeaderError:
                    pass

                try:
                    if s.header('Content-Type').split(';')[0].strip() == 'application/x-www-form-urlencoded':
                        postArgs = HttpServer.parseParamsString(s._body)
                        args.update(postArgs)
                except HttpConnectionHeaderError:
                    pass

                requestProcessed = False
                content = None
                for reqHandler in s._server.reqHandlers():
                    if reqHandler.match(method, page):
                        requestProcessed = True
                        content = reqHandler.call(s, args)
                        break

                if requestProcessed:
                    if isinstance(content, Response):
                        s.respSend(content.status(), content.data(),
                                   content.contentType(),
                                   headers=content.headers())
                    else:
                        s.log.debug('response 200 OK')
                        s.respOk(content)
                else:
                    if not s._wwwDir:
                        s.log.debug('url %s: 404 ERROR' % url)
                        s.resp404()
                    else:
                        s.serveStatic(page)

                if s._keep_alive:
                    lastActivity = time.time()
                    continue

                s.close()
                return


        def serveStatic(s, page):
            if page == '/':
                page = 'index.html'

            wwwDir = os.path.abspath(s._wwwDir)
            fileName = os.path.abspath(os.path.join(wwwDir, page.lstrip('/')))
            if not fileName.startswith(wwwDir + os.sep) and fileName != wwwDir:
                s.log.debug('url %s: path traversal denied' % page)
                s.resp404()
                return

            if not os.path.isfile(fileName):
                s.log.debug('url %s: 404 ERROR' % page)
                s.resp404()
                return

            content = fileGetBinary(fileName)
            s.log.debug('response 200 OK, file "%s" is exist' % fileName)
            mimeType = s.mimeTypeByFileName(fileName)
            s.respOk(content, mimeType)


        def close(s):
            if not s._conn:
                return
            try:
                s._conn.close()
            except Exception:
                pass
            s._conn = None
            s._task.remove()
            with s._server._lock:
                if s in s._server._connections:
                    s._server._connections.remove(s)


        def mimeTypeByFileName(s, fileName):
            types = {"jpeg": "image/jpeg",
                     "jpg": "image/jpeg",
                     "png": "image/png",
                     "gif": "image/gif",
                     "webp": "image/webp",
                     "bmp": "image/bmp",
                     "svg": "image/svg+xml",
                     "ico": "image/x-icon",
                     "html": "text/html",
                     "htm": "text/html",
                     "js": "text/javascript",
                     "mjs": "text/javascript",
                     "css": "text/css",
                     "json": "application/json",
                     "txt": "text/plain",
                     "xml": "text/xml",
                     "map": "application/json",
                     "woff": "font/woff",
                     "woff2": "font/woff2",
                     "mp4": "video/mp4",
                     };

            ext = os.path.splitext(fileName)[1].lstrip('.').lower()
            if ext in types:
                return types[ext]
            return "application/octet-stream";


        def parseUrl(s, url):
            parts = url.split("?", 1)
            if not parts:
                return None

            if len(parts) == 1:
                return (parts[0], None)

            page = parts[0]
            args = HttpServer.parseParamsString(parts[1])
            return (page, args)


        def respSend(s, status, data = "", ctype = "text/plain",
                     headers = None, keepAlive = None):
            if not s._conn:
                return

            if str(type(data)) == "<class 'str'>":
                data = data.encode('utf-8')

            if not isinstance(data, bytes):
                raise HttpServerError("response data must be bytes or str")

            header = "HTTP/1.1 %s\r\n" % status
            header += "Content-Type: %s\r\n" % ctype
            for row in s.respHeaders:
                header += "%s\r\n" % row
            if headers:
                for row in headers:
                    header += "%s\r\n" % row
            header += "Content-Length: %d\r\n" % len(data)
            if keepAlive is None:
                keepAlive = s._keep_alive
            if keepAlive:
                header += "Connection: Keep-Alive\r\n"
            else:
                header += "Connection: close\r\n"
            header += "\r\n"
            headerBytes = header.encode('utf-8')
            try:
                s.sendAll(headerBytes + data)
            except Exception as e:
                s.log.err("respSend error: %s" % e)
            s.respHeaders = []


        def sendAll(s, data):
            # Socket timeout 0.2s is used to poll input in the receive loop;
            # it must not abort sending of large/binary responce to a slow
            # client (mobile phone over wifi). So send with select and
            # write timeout, independent from the poll timeout.
            view = memoryview(data)
            sent = 0
            total = len(data)
            deadline = time.time() + HttpServer.writeTimeout
            while sent < total:
                if not s._conn:
                    raise HttpServerError("connection is closed")
                if s._conn.fileno() < 0:
                    raise HttpServerError("connection is closed")
                _, writable, _ = select.select([], [s._conn], [], 0.2)
                if s._conn.fileno() < 0:
                    raise HttpServerError("connection is closed")
                if not writable:
                    if time.time() > deadline:
                        raise TimeoutError("write timeout %ds exceeded" % HttpServer.writeTimeout)
                    continue
                try:
                    n = s._conn.send(view[sent:])
                except (socket.timeout, ssl.SSLWantWriteError, ssl.SSLWantReadError):
                    if time.time() > deadline:
                        raise TimeoutError("write timeout %ds exceeded" % HttpServer.writeTimeout)
                    continue
                if n <= 0:
                    raise ConnectionError("connection closed by client")
                sent += n
                deadline = time.time() + HttpServer.writeTimeout


        def respOk(s, data = "", ctype = "text/plain"):
            s.respSend("200 OK", data, ctype)


        def respBadRequest(s, data = ""):
            s.respSend("400 Bad Request", data, "text/plain", keepAlive=False)


        def resp404(s):
            s.respSend("404 Page Not Found", "404 Page not found",
                       "text/plain", keepAlive=False)


        def __repr__(s):
            return "HttpServer.Connection: %s" % s.name()



