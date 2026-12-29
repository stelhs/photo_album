import datetime
import threading
import socket
import select
import ssl
import json
import time
import gzip
import hashlib
import re
import urllib.parse
from Task import *
from Syslog import *
from common import *

class HttpHandlerError(Exception):
    """An error of an API handler: a text plus a machine code (errCode).

    The code is what the client sees in the JSON answer and what
    HttpServer turns into the HTTP status (authErr 401, notFound 404,
    accessDenied 403, ...).
    """

    def __init__(s, msg, errCode=""):
        """Stores the message and the machine code of the answer.

        Args:
            msg (str): the text of the error for the log.
            errCode (str): the errCode of the JSON answer.
        Returns:
            HttpHandlerError: the new error object.
        """
        super().__init__(msg)
        s._name = type(s).__name__
        s.errCode = errCode

    def name(s):
        """The class name of the error.

        Returns:
            str: the identifier of the error.
        """
        return s._name

    def code(s):
        """The machine code of the answer.

        Returns:
            str: the errCode that goes to the JSON answer.
        """
        return s.errCode

    def __repr__(s):
        return "%s:%s" % (s.name(), s.errCode or str(s))


class Response():
    # Response with own content type and status. Http url handler can return
    # it instead of serializable data to send binary content (images, files)
    # or response with specific status.
    """An HTTP response with a body kept in memory.

    The data, the content type, the status line and the extra headers
    of a JSON or text answer of the server; HttpServer sends it to the
    client (with gzip and keep-alive when it is possible).
    """
    def __init__(s, data="", contentType="text/plain", status="200 OK",
                 headers=None):
        """Creates the object.

        Args:
            data (dict): a plain dictionary of fields (the JSON of a file or of
                         a request)
            contentType (str): the content type of the answer
            status (Status): the manager of the long running tasks
            headers (dict): the headers of the request or of the answer
        """
        s._name = 'response'
        s._data = data
        s._contentType = contentType
        s._status = status
        s._headers = headers

    def name(s):
        return s._name


    def data(s):
        return s._data


    def contentType(s):
        return s._contentType


    def status(s):
        return s._status


    def headers(s):
        return s._headers




    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())

class FileResponse():
    # Response that streams a file from disk instead of keeping it in
    # memory. Supports HTTP Range (10.8) and Content-Disposition (21.5).
    # Reverse compatible: without Range a file is sent as 200 OK.
    """An HTTP response that streams a file from the disk.

    A file response of the server: the path, the content type, the
    status, the extra headers, the download name, the cache control
    and the ETag; supports the Range requests, 304 and 416 of the
    media routes.
    """
    def __init__(s, path, contentType="application/octet-stream",
                 status="200 OK", headers=None, downloadName=None,
                 cacheControl=None, etag=None):
        """Creates the object.

        Args:
            path (str): the slug path of an album ("bunkery/granit"), "" for
                        the storage root
            contentType (str): the content type of the answer
            status (Status): the manager of the long running tasks
            headers (dict): the headers of the request or of the answer
            downloadName (str or None): the file name the browser saves the
                                        answer as
            cacheControl (str or None): the value of the Cache-Control header
            etag (str or None): the ETag of the file for the 304 answers
        """
        s._path = path
        s._name = 'file:%s' % path
        s._contentType = contentType
        s._status = status
        s._headers = headers
        s._downloadName = downloadName
        s._cacheControl = cacheControl
        s._etag = etag

    def name(s):
        return s._name


    def path(s):
        return s._path


    def contentType(s):
        return s._contentType


    def status(s):
        return s._status


    def headers(s):
        return s._headers


    def downloadName(s):
        return s._downloadName


    def cacheControl(s):
        return s._cacheControl


    def etag(s):
        return s._etag




    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())

class HttpServerError(Exception):
    """A broken server state: bad route, bad answer, failed listen."""

    def __init__(s, *args):
        """Stores the message of the error.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
        Returns:
            HttpServerError: the new error object.
        """
        super().__init__(*args)
        s._name = type(s).__name__

    def name(s):
        """The class name of the error.

        Returns:
            str: the identifier of the error.
        """
        return s._name

    def __repr__(s):
        return "%s:%s" % (s.name(), str(s))


class HttpConnection(Exception):
    """A broken client connection: a subclass names the broken part.

    The connection Task catches it to answer with the matching HTTP
    status (400 for a bad head, a bad cookie or a bad body, 500 for a
    failed TLS handshake) and closes the socket.
    """

    def __init__(s, *args):
        """Stores the message of the error.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
        Returns:
            HttpConnection: the new error object.
        """
        super().__init__(*args)
        s._name = type(s).__name__

    def name(s):
        """The class name of the error.

        Returns:
            str: the identifier of the error.
        """
        return s._name

    def __repr__(s):
        return "%s:%s" % (s.name(), str(s))


class HttpConnectionHeaderError(HttpConnection):
    """The request head is broken: too long, too many headers, bad URL."""
class HttpConnectionCookieError(HttpConnection):
    """The Cookie header cannot be parsed."""
class HttpConnectionBodyError(HttpConnection):
    """The body of the request is broken: bad length, bad chunk, cut off."""
class HttpConnectionSslError(HttpConnection):
    """The TLS handshake of the connection failed."""


class HttpServer():
    # Connection socket read timeout in seconds. Also used as idle timeout
    # for keep-alive connections.
    """The HTTP/1.1 server of the project (19.x).

    Owns the listening socket, the routes (setReqHandler), the
    connections (a Task per connection), the parsing of the request
    head and the body (a plain one and a streamed upload), the CSRF
    and Origin checks, gzip, keep-alive, the Range/ETag responses, the
    static files and the security headers. Nested classes Response and
    FileResponse are the answers of a handler.
    """
    readTimeout = 120
    # Maximum time (seconds) to wait while client accepts responce data.
    # Slow clients (phone over wifi) may take a long time for big photo.
    writeTimeout = 120
    # 21.4.1, 21.4.2: input limits and DoS protection (defaults, no
    # configuration keys - D57)
    maxHeaderSize = 32768
    maxHeaderCount = 100
    maxUrlSize = 8192
    maxParams = 200
    maxConnections = 200
    # Compression of text answers (json, html): a 74 KB /api/setup
    # body is ~8 KB gzipped, which matters over wifi / LAN.
    gzipEnabled = True
    gzipMinSize = 1024
    gzipTypes = {'application/json', 'text/json', 'text/html',
                 'text/plain', 'text/css', 'application/javascript',
                 'text/javascript', 'image/svg+xml'}
    # 21.5: text files served through serveStatic with the version query
    compressExts = {'html', 'htm', 'js', 'mjs', 'css', 'svg'}
    # max size of a text asset kept in memory for sending (gzip and the
    # version rewriting); bigger files are streamed as they are
    staticMaxSize = 1048576
    # how long the computed static version and the rewritten bodies are
    # remembered (a file edit is noticed within this time)
    staticTtl = 2.0
    # the version is put into the URLs of the pages: ?v=<version>
    staticVersionParam = 'v'
    # 7.4.2: how much of a streamed body (readChunk) is kept in
    # memory for bodyBytes()/body(). The rest is never buffered:
    # media uploads may be gigabytes.
    streamHeadSize = 65536
    # 21.3.2: None - Secure cookie flag is set when the request came
    # over HTTPS; True/False - forced by the application config (D36)
    secureCookies = None
    # 21.5.4: static files are served only with these extensions
    jsonContentType = True
    staticExts = {'html', 'htm', 'js', 'mjs', 'css', 'json', 'txt',
                  'xml', 'map', 'woff', 'woff2', 'svg', 'png', 'jpg',
                  'jpeg', 'gif', 'webp', 'ico', 'bmp', 'mp4'}

    def __init__(s, host, port, wwwDir=None,
                 serverCertFile=None, serverKeyFile=None, clientCertFile=None,
                 maxBodySize=None):
        """Creates the object.

        Args:
            host (str): the address to listen on ("0.0.0.0" is every interface)
            port (int): the TCP port to listen on
            wwwDir (str or None): the directory with the static files of the
                                  client
            serverCertFile (str): the PEM file with the server certificate
            serverKeyFile (str): the PEM file with the private key of the
                                 server
            clientCertFile (str or None): the PEM file with the client
                                          certificate (mutual TLS)
            maxBodySize (int): the largest size of the request body in bytes
        """
        s._host = host
        s._port = port
        s._wwwDir = wwwDir
        s._isHttps = True if serverCertFile else False
        s._serverCertFile = serverCertFile
        s._serverKeyFile = serverKeyFile
        s._clientCertFile = clientCertFile
        s._maxBodySize = maxBodySize
        s._name = 'http:%s:%s' % (host, port)

        s.log = Syslog("http_server_%s:%d" % (host, port))

        s._listenedSock = None
        s._connections = []
        s._lock = threading.Lock()
        s._bindError = None

        s._task = Task('http_server_%s:%d' % (host, port), s.taskDo)
        s._task.start()
        s._reqHandlers = []
        # 21.5: the static assets version and the rewritten bodies
        s._staticVer = None
        s._staticVerAt = 0
        s._staticLock = threading.Lock()
        s._staticBodyCache = {}
        s._csrfProtect = False
        s._csrfExempt = []
        s._securityCb = None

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

    def name(s):
        return s._name

    # ----- static assets: version, gzip and cache (21.5) -----

    def staticVersion(s):
        """The version of the static assets of the site (21.5).

        The pages get the version in the URLs of their scripts, styles and
        of the JS imports (?v=<version>): the browser may keep the files
        for a year, and an edited file gets a new URL at once. The
        version is a short hash of the names, sizes and mtimes of all
        files of the www directory; it is remembered for staticTtl seconds.

        Returns:
            str: the version (16 hex digits).
        """
        moment = time.time()
        if s._staticVer is not None and \
                moment - s._staticVerAt < HttpServer.staticTtl:
            return s._staticVer
        wwwDir = os.path.abspath(s._wwwDir or 'www')
        parts = []
        for root, dirs, files in os.walk(wwwDir):
            dirs.sort()
            for name in sorted(files):
                ext = os.path.splitext(name)[1].lstrip('.').lower()
                if ext not in HttpServer.compressExts:
                    continue
                path = os.path.join(root, name)
                try:
                    st = os.stat(path)
                except OSError:
                    continue
                rel = os.path.relpath(path, wwwDir).replace(os.sep, '/')
                parts.append("%s:%d:%d" % (rel, st.st_size,
                                           int(st.st_mtime)))
        digest = hashlib.sha1("|".join(parts).encode('utf-8')).hexdigest()
        s._staticVer = digest[:16]
        s._staticVerAt = moment
        return s._staticVer

    def staticBody(s, fileName, ext):
        """The text of a static asset with the versioned URLs (21.5).

        HTML pages get ?v=<version> on their scripts and styles; JS
        modules get the same query on their relative imports (and on
        dynamic import(...) specifiers), so the whole module graph is
        versioned by the page URL. The rewritten text is kept in memory
        until the file or the version changes.

        Args:
            fileName (str): the full path of the file inside www/.
            ext (str): the extension of the file in lower case.
        Returns:
            bytes or None: the text of the file (UTF-8) or None when the
                file is missing or too big to keep in memory.
        """
        try:
            st = os.stat(fileName)
        except OSError:
            return None
        if st.st_size > HttpServer.staticMaxSize:
            return None
        version = s.staticVersion()
        key = (fileName, int(st.st_mtime), st.st_size, version)
        with s._staticLock:
            cached = s._staticBodyCache.get(key)
        if cached is not None:
            return cached
        try:
            with open(fileName, 'r', encoding='utf-8') as f:
                text = f.read()
        except OSError:
            return None
        suffix = "?%s=%s" % (HttpServer.staticVersionParam, version)
        if ext in ('html', 'htm'):
            text = HttpServer.versionHtml(text, suffix)
        elif ext in ('js', 'mjs'):
            text = HttpServer.versionJs(text, suffix)
        body = text.encode('utf-8')
        with s._staticLock:
            if len(s._staticBodyCache) > 128:
                s._staticBodyCache = {}
            s._staticBodyCache[key] = body
        return body

    @staticmethod
    def versionHtml(text, suffix):
        """Puts the version into the asset URLs of an HTML page (21.5).

        Args:
            text (str): the page text.
            suffix (str): the query to add ("?v=<version>").
        Returns:
            str: the page text with versioned src/href of local assets.
        """
        def repl(m):
            attr, url = m.group(1), m.group(2)
            if '://' in url or url.startswith(('#', 'data:', '//')):
                return m.group(0)
            if '?' in url:
                return m.group(0)
            if not re.match(r'^(/?)(js|css|vendor|img)/', url):
                return m.group(0)
            return '%s="%s%s"' % (attr, url, suffix)
        return re.sub(r'(src|href)="([^"]+)"', repl, text)

    @staticmethod
    def versionJs(text, suffix):
        """Puts the version into the relative imports of a JS module (21.5).

        Args:
            text (str): the module text.
            suffix (str): the query to add ("?v=<version>").
        Returns:
            str: the module text with versioned relative imports.
        """
        def repl(m):
            return m.group(1) + m.group(2) + suffix + m.group(3)
        pattern = ("((?:from\\s+|import\\s*\\(\\s*)" +
                   "['\"])(\\.{1,2}/[^'\"]+\\.js)(['\"])")
        return re.sub(pattern, repl, text)

    def addr(s):
        """Returns the addr.
        Returns:
            str: the addr
        """
        return "http%s://%s:%s" % ('s' if s._isHttps else '',s._host, s._port)


    def setReqHandler(s, method, url, cb, requiredFields=[], retJson=True,
                      errLog=False, streamBody=False):
        """Sets the req handler.

        Args:
            method (str): the HTTP method: GET, POST, ...
            url (str): the url of the request
            cb (callable): the function to call back
            requiredFields (list): the fields of the request that must be
                                   present
            retJson (bool): True when the handler answers with JSON
            errLog (bool): True to write the errors of the handler to the log
            streamBody (bool): True when the handler reads the body as a stream
        Returns:
            HttpServer.ReqHandler: the req handler after the change
        """
        # streamBody=True: the handler reads the request body itself
        # (readChunk), so the common maxBodySize limit does not
        # apply - the handler checks its own limit
        reqHandler = HttpServer.ReqHandler(method, url, cb, requiredFields,
                                           retJson, errLog, streamBody)
        s._reqHandlers.append(reqHandler)
        return reqHandler


    def reqHandlers(s):
        return s._reqHandlers


    def setCsrfProtect(s, flag=True, exempt=[]):
        """Sets the csrf protect.

        Args:
            flag (bool): the boolean flag to set
            exempt (list): the urls that are exempt from the check
        """
        # 21.3.1: reverse compatible - protection is off by default,
        # the application turns it on
        s._csrfProtect = bool(flag)
        s._csrfExempt = list(exempt or [])


    def csrfProtect(s):
        return s._csrfProtect


    def csrfExempt(s):
        return s._csrfExempt


    def setSecurityCb(s, cb):
        """Sets the security cb.

        Args:
            cb (callable): the function to call back
        """
        # 21.6.1: application callback to write security events to audit
        s._securityCb = cb


    def securityEvent(s, kind, detail):
        """Returns the security event.

        Args:
            kind (str): the kind of media: "photo", "video" or None for both
            detail (dict): the extra fields of the record
        """
        if not s._securityCb:
            return
        try:
            s._securityCb(kind, detail)
        except Exception as e:
            s.log.err("security callback error: %s" % e)


    def wwwDir(s):
        return s._wwwDir


    def connections(s):
        return s._connections


    def taskDo(s):
        """Returns the task do.
        """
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

            # LAN latency: disable Nagle, otherwise every small
            # write waits for the delayed ACK (~40 ms per packet)
            try:
                conn.setsockopt(socket.IPPROTO_TCP,
                                socket.TCP_NODELAY, 1)
            except Exception:
                pass

            if HttpServer.maxConnections:
                with s._lock:
                    connCount = len(s._connections)
                if connCount >= HttpServer.maxConnections:
                    s.log.err("too many connections (%d), refusing %s" % (
                              connCount, addr))
                    try:
                        conn.sendall(b"HTTP/1.1 503 Service Unavailable"
                                     b"\r\nContent-Length: 0"
                                     b"\r\nConnection: close\r\n\r\n")
                    except Exception:
                        pass
                    try:
                        conn.close()
                    except Exception:
                        pass
                    continue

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
        """Parses the http request.

        Args:
            req (dict): the parsed request: method, url, headers, body
        Returns:
            dict or None: the parse http request
        """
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
        """Parses the http responce.

        Args:
            resp (HttpClient.Response): the answer of the server
        Returns:
            dict or None: the parse http responce
        """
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
        """Parses the params string.

        Args:
            line (str): one line of the text to parse
        Returns:
            str: the parse params string
        """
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
        """Returns the url decode.
        Returns:
            str: the url decode
        """
        return urllib.parse.unquote(s)


    @staticmethod
    def parseRangeHeader(value, size):
        """Parses the range header.

        Args:
            value (str or None): the header value of the Range request
            size (int): the size in bytes
        Returns:
            tuple or None: the parse range header
        """
        # 10.8: bytes=start-end, bytes=start-, bytes=-suffix.
        # Returns (start, end) or None for an invalid range.
        try:
            if size <= 0:
                return None
            value = str(value or '').strip()
            if not value.lower().startswith('bytes='):
                return None
            spec = value[6:].strip()
            if ',' in spec:
                # only the first range is honoured
                spec = spec.split(',')[0].strip()
            if '-' not in spec:
                return None
            startStr, endStr = spec.split('-', 1)
            startStr = startStr.strip()
            endStr = endStr.strip()
            if startStr == '':
                if endStr == '':
                    return None
                suffix = int(endStr)
                if suffix <= 0:
                    return None
                if suffix > size:
                    suffix = size
                start = size - suffix
                end = size - 1
            else:
                start = int(startStr)
                if start < 0 or start >= size:
                    return None
                if endStr == '':
                    end = size - 1
                else:
                    end = int(endStr)
                if end >= size:
                    end = size - 1
                if end < start:
                    return None
            if start < 0 or end < 0 or end >= size:
                return None
            return (start, end)
        except (ValueError, TypeError):
            return None


    @staticmethod
    def contentDisposition(fileName):
        """Returns the content disposition.

        Args:
            fileName (str): the name of the file
        Returns:
            str: the content disposition
        """
        # 14.4.3, 21.5.1: attachment with the original name
        name = os.path.basename(str(fileName or ''))
        name = name.replace('\r', '').replace('\n', '')
        quoted = urllib.parse.quote(name, safe='')
        asciiName = name.encode('ascii', 'replace').decode('ascii')
        asciiName = asciiName.replace('\\', '_')
        asciiName = asciiName.replace('"', "'").replace('?', '_')
        return "attachment; filename=\"%s\"; filename*=UTF-8''%s" % (
            asciiName, quoted)


    @staticmethod
    def urlToRegex(url):
        """Returns the url to regex.

        Args:
            url (str): the url of the request
        Returns:
            str: the url to regex
        """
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
        return "%s:%s" % (type(s).__name__, s.name())


    def destroy(s):
        """Returns the destroy.
        """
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
        def __init__(s, method, url, handler, requiredFields, retJson, errLog,
                     streamBody=False):
            s.method = method
            s.url = url
            s.handler = handler
            s.requiredFields = requiredFields
            s.retJson = retJson
            s.errLog = errLog
            s.streamBody = bool(streamBody)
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
                elif e.code() in ('notFound', 'archiveNotFound'):
                    status = '404 Not Found'
                elif e.code() == 'accessDenied':
                    status = '403 Forbidden'
                elif e.code() == 'tooLarge':
                    status = '413 Payload Too Large'
                elif e.code() in ('noFreeSpace', 'notEnoughDisk'):
                    status = '507 Insufficient Storage'
                elif e.code() == 'unsupportedType':
                    status = '415 Unsupported Media Type'
                elif e.code() == 'badRequest':
                    status = '400 Bad Request'
                elif e.code() == 'archiveBusy':
                    status = '409 Conflict'
                elif e.code() == 'archiveExpired':
                    status = '410 Gone'
                elif e.code() == 'maintenance':
                    status = '503 Service Unavailable'
                # errors are answered with a json body and the http
                # status of the error code
                return Response(body, 'application/json', status)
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
            # lazy request body reading (7.4.2, 21.5.5)
            s._contentLength = 0
            s._bodyRemaining = 0
            s._bodyBuf = b""
            s._pipeBuf = b""
            s._bodyCached = None
            s._bodyStreamed = False
            s._chunked = False
            s._chunkDone = False
            s._chunkBuf = b""
            s._chunkLeft = 0
            s._lastBodyActivity = time.time()


        def name(s):
            return s._name


        def url(s):
            return s._url


        def queryValue(s, name, default=""):
            """One query parameter of the request.

            Args:
                name (str): the name of the parameter.
                default (any): the answer when the parameter is absent.
            Returns:
                any: the value of the parameter or the default.
            """
            args = getattr(s, '_queryArgs', None) or {}
            value = args.get(name, default)
            return default if value is None else value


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


        def headerOr(s, name, default=""):
            try:
                return s.header(name)
            except HttpConnectionHeaderError:
                return default


        def securityEvent(s, kind, detail):
            # 21.6.1: security events go to the application audit log
            s._server.securityEvent(kind, detail)


        @staticmethod
        def isJsonText(data):
            if not isinstance(data, str):
                return False
            head = data.lstrip()[:1]
            return head in ('{', '[')


        def body(s):
            if s._bodyCached is None:
                s.bodyBytes()
            return s._body


        def bodyBytes(s):
            # Reads the whole body (small json/form bodies). Big media
            # bodies are read in chunks by readChunk() (7.4.2).
            if s._bodyCached is not None:
                return s._bodyCached
            if s._bodyStreamed:
                # the body was read by readChunk(): only its head
                # is kept in memory (streamHeadSize)
                s._bodyCached = s._bodyBytes
                try:
                    s._body = s._bodyCached.decode('utf-8')
                except UnicodeDecodeError:
                    s._body = s._bodyCached.decode('latin-1')
                return s._bodyCached
            chunks = []
            if s._chunked:
                while True:
                    chunk = s._readChunked(65536)
                    if not chunk:
                        break
                    chunks.append(chunk)
            else:
                if s._bodyBuf:
                    data = s._bodyBuf
                    s._bodyBuf = b""
                    s._bodyRemaining -= len(data)
                    chunks.append(data)
                while s._bodyRemaining > 0:
                    chunk = s._readBodyPart(65536)
                    if not chunk:
                        break
                    chunks.append(chunk)
            s._bodyCached = b"".join(chunks)
            s._bodyBytes = s._bodyCached
            try:
                s._body = s._bodyCached.decode('utf-8')
            except UnicodeDecodeError:
                s._body = s._bodyCached.decode('latin-1')
            return s._bodyCached


        def bodyPending(s):
            if s._chunked:
                return not s._chunkDone
            return s._bodyRemaining > 0


        def readChunk(s, maxSize=65536):
            # Streams the request body. Returns bytes, b'' when the body
            # is fully read, None if the connection is broken or the
            # idle timeout is exceeded (7.4.2, 22.3.2).
            # The body is NOT kept in memory: only its head
            # (streamHeadSize bytes) is stored for bodyBytes()/body().
            # Accumulating the whole body here made a 200 MB video
            # upload quadratic (repeated copies and decoding) and
            # kept the file in memory.
            s._bodyStreamed = True
            if s._chunked:
                data = s._readChunked(maxSize)
            else:
                data = s._readBodyPart(maxSize)
            if data is None:
                return None
            if data and len(s._bodyBytes) < HttpServer.streamHeadSize:
                keep = HttpServer.streamHeadSize - len(s._bodyBytes)
                s._bodyBytes += data[:keep]
            return data


        def _readBodyPart(s, maxSize):
            if s._bodyRemaining <= 0:
                return b""
            if not s._bodyBuf:
                while not s._bodyBuf:
                    data = s.recvSome()
                    if data is None:
                        return None
                    if data:
                        need = s._bodyRemaining - len(s._bodyBuf)
                        s._bodyBuf += data[:need]
                        s._pipeBuf += data[need:]
                        s._lastBodyActivity = time.time()
                        break
                    if time.time() - s._lastBodyActivity > \
                            HttpServer.readTimeout:
                        return None
                    Task.sleep(0)
            take = min(maxSize, len(s._bodyBuf), s._bodyRemaining)
            data = s._bodyBuf[:take]
            s._bodyBuf = s._bodyBuf[take:]
            s._bodyRemaining -= take
            return data


        def _readChunked(s, maxSize):
            # Decodes Transfer-Encoding: chunked bodies (21.4.3).
            s._bodyStreamed = True
            while True:
                if s._chunkDone:
                    return b""
                if s._chunkLeft > 0:
                    while not s._chunkBuf:
                        data = s.recvSome()
                        if data is None:
                            return None
                        if data:
                            s._chunkBuf = data
                            s._lastBodyActivity = time.time()
                            break
                        if time.time() - s._lastBodyActivity > \
                                HttpServer.readTimeout:
                            return None
                        Task.sleep(0)
                    take = min(maxSize, len(s._chunkBuf), s._chunkLeft)
                    data = s._chunkBuf[:take]
                    s._chunkBuf = s._chunkBuf[take:]
                    s._chunkLeft -= take
                    if s._chunkLeft == 0:
                        if s._readChunkCrlf() is None:
                            return None
                    return data
                pos = s._chunkBuf.find(b"\r\n")
                if pos == -1:
                    if len(s._chunkBuf) > 1024:
                        return None
                    data = s.recvSome()
                    if data is None:
                        return None
                    if data:
                        s._chunkBuf += data
                        s._lastBodyActivity = time.time()
                        continue
                    if time.time() - s._lastBodyActivity > \
                            HttpServer.readTimeout:
                        return None
                    Task.sleep(0)
                    continue
                line = s._chunkBuf[:pos].decode('latin-1')
                s._chunkBuf = s._chunkBuf[pos + 2:]
                line = line.split(';')[0].strip()
                try:
                    size = int(line, 16)
                except ValueError:
                    return None
                if size < 0:
                    return None
                if size == 0:
                    # trailers and the final empty line
                    s._chunkDone = True
                    s._chunkBuf = b""
                    s._chunkLeft = 0
                    return b""
                s._chunkLeft = size


        def _readChunkCrlf(s):
            while len(s._chunkBuf) < 2:
                data = s.recvSome()
                if data is None:
                    return None
                if data:
                    s._chunkBuf += data
                    s._lastBodyActivity = time.time()
                    continue
                if time.time() - s._lastBodyActivity > \
                        HttpServer.readTimeout:
                    return None
                Task.sleep(0)
            if s._chunkBuf[:2] == b"\r\n":
                s._chunkBuf = s._chunkBuf[2:]
            return True


        def csrfOk(s, method, page):
            # 21.3.1: POST/DELETE need X-Requested-With: XMLHttpRequest
            # or X-CSRF; Origin/Referer are checked when present.
            if not s._server.csrfProtect():
                return True
            if method not in ('POST', 'PUT', 'DELETE', 'PATCH'):
                return True
            if not s.originOk():
                return False
            if page in s._server.csrfExempt():
                return True
            if s.headerOr('X-Requested-With', '').strip().lower() == \
                    'xmlhttprequest':
                return True
            if s.headerOr('X-CSRF', '').strip():
                return True
            return False


        def originOk(s):
            origin = s.headerOr('Origin', '').strip()
            referer = s.headerOr('Referer', '').strip()
            if not origin and not referer:
                return True
            host = s.headerOr('Host', '').strip().lower()
            if not host:
                return False
            for value in (origin, referer):
                if not value:
                    continue
                try:
                    parts = urllib.parse.urlsplit(value)
                except ValueError:
                    return False
                if parts.netloc.lower() != host:
                    return False
            return True


        def bodyJson(s):
            # The body is read lazily, so get it before decoding
            try:
                return json.loads(s.body())
            except json.decoder.JSONDecodeError as e:
                raise HttpHandlerError("Json decode error: %s. Body: %s" % (
                                       e, s._body))


        def secureCookies(s):
            # 21.3.2, D36: Secure cookie flag
            if HttpServer.secureCookies is None:
                if s._isHttps:
                    return True
                # 19.10: the site behind a reverse proxy with TLS: the
                # proxy tells the scheme of the request it took
                try:
                    forwarded = str(
                        s.headerOr('X-Forwarded-Proto', '') or '')
                except Exception:
                    forwarded = ''
                return forwarded.split(',')[0].strip().lower() == 'https'
            return bool(HttpServer.secureCookies)


        def setCookie(s, key, val, path='/', max_age=94608000):
            row = "%s=%s; path=%s; Max-Age=%s; HttpOnly; SameSite=Lax" % (
                key, val, path, max_age)
            if s.secureCookies():
                row += "; Secure"
            s.setHeader("Set-Cookie: %s" % row)


        def removeCookie(s, key):
            row = "%s=delete; path=/; Max-Age=0; HttpOnly; SameSite=Lax" % key
            if s.secureCookies():
                row += "; Secure"
            s.setHeader("Set-Cookie: %s" % row)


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
                readable, _, _ = select.select([s._conn], [], [], 1.0)
            except Exception as e:
                s.log.debug("select error: %s" % e)
                return None
            if not readable:
                return b''
            try:
                data = s._conn.recv(65536)
            except (socket.timeout, ssl.SSLWantReadError,
                    ssl.SSLWantWriteError, BlockingIOError):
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
                    s.log.err('client %s: SSL handshake failed: %s' % (
                              s.remoteAddr(), e))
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
            s._pipeBuf = b''
            lastActivity = time.time()
            while 1:
                Task.sleep(0)
                if not buf and s._pipeBuf:
                    buf = s._pipeBuf
                    s._pipeBuf = b''

                headerEnd = buf.find(b'\r\n\r\n')
                if headerEnd == -1:
                    if len(buf) > HttpServer.maxHeaderSize:
                        s.log.err("header too large (> %d)" % (
                                  HttpServer.maxHeaderSize))
                        s.securityEvent('headerTooLarge', '%s' % s.remoteAddr())
                        s.respSend("431 Request Header Fields Too Large",
                                   "Request Header Fields Too Large",
                                   "text/plain", keepAlive=False)
                        s.close()
                        return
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

                if headerEnd > HttpServer.maxHeaderSize:
                    s.log.err("header too large (%d)" % headerEnd)
                    s.securityEvent('headerTooLarge', '%s' % s.remoteAddr())
                    s.respSend("431 Request Header Fields Too Large",
                               "Request Header Fields Too Large",
                               "text/plain", keepAlive=False)
                    s.close()
                    return

                headerText = buf[:headerEnd].decode('latin-1')
                rest = buf[headerEnd + 4:]
                buf = b''

                try:
                    parts = HttpServer.parseHttpRequest(headerText + "\r\n\r\n")
                    method, url, version, s._headers, _ = parts
                except (IndexError, TypeError):
                    s.close()
                    return

                if len(s._headers) > HttpServer.maxHeaderCount:
                    s.log.err("too many headers (%d)" % len(s._headers))
                    s.securityEvent('headerTooLarge',
                                    '%s %s' % (method, url[:100]))
                    s.respSend("431 Request Header Fields Too Large",
                               "Request Header Fields Too Large",
                               "text/plain", keepAlive=False)
                    s.close()
                    return

                if len(url) > HttpServer.maxUrlSize:
                    s.log.err("url too long (%d)" % len(url))
                    s.securityEvent('urlTooLong', url[:200])
                    s.respSend("414 URI Too Long", "URI Too Long",
                               "text/plain", keepAlive=False)
                    s.close()
                    return

                # The body is not read here: a handler reads it either
                # into memory by bodyBytes()/body() or streams it by
                # readChunk() (7.4.2, 21.5.5)
                s._bodyCached = None
                s._bodyStreamed = False
                s._body = ""
                s._bodyBytes = b""
                s._chunked = False
                s._chunkDone = False
                s._chunkBuf = b""
                s._chunkLeft = 0

                contentLen = 0
                try:
                    contentLen = int(s.header('Content-Length'))
                    if contentLen < 0:
                        contentLen = 0
                except (HttpConnectionHeaderError, ValueError):
                    contentLen = 0

                try:
                    if 'chunked' in s.header('Transfer-Encoding').lower():
                        s._chunked = True
                except HttpConnectionHeaderError:
                    pass

                s.log.debug("%s %s" % (method, url))
                page, args = s.parseUrl(url)
                if not args:
                    args = {}
                s._queryArgs = args
                if len(args) > HttpServer.maxParams:
                    s.log.err("%s %s: too many query params (%d)" % (
                              method, url, len(args)))
                    s.securityEvent('tooManyParams',
                                    '%s %s' % (method, url[:100]))
                    s.respSend("400 Bad Request", "Too many query params",
                               "text/plain", keepAlive=False)
                    s.close()
                    return
                s._url = page

                maxBody = s._server._maxBodySize
                if (maxBody and not s._chunked and contentLen > maxBody and
                        not s.streamingHandler(method, page)):
                    s.log.err("%s %s: body %d bytes exceeds limit %d" % (
                              method, url, contentLen, maxBody))
                    s.securityEvent('bodyTooLarge',
                                    '%s %s %d' % (method, url, contentLen))
                    s.respSend("413 Payload Too Large",
                               "Payload Too Large", "text/plain", keepAlive=False)
                    s.close()
                    return

                # 19.12: RFC 7231 5.1.1: a client may ask "Expect:
                # 100-continue" and wait for the answer before sending
                # the body (curl sends it for bodies over 1 KB, Apache
                # forwards the header to the backend). Without the
                # answer the client, the proxy and the server wait for
                # each other until the read timeout.
                try:
                    expectHeader = str(s.header('Expect') or '').lower()
                except HttpConnectionHeaderError:
                    expectHeader = ''
                if '100-continue' in expectHeader and contentLen > 0:
                    if s._conn:
                        try:
                            s._conn.sendall(b"HTTP/1.1 100 Continue\r\n\r\n")
                        except OSError as e:
                            s.log.err("can't answer 100 Continue: %s" % e)
                            s.close()
                            return

                s._contentLength = contentLen
                s._bodyRemaining = contentLen
                if s._chunked:
                    s._bodyBuf = b""
                    s._chunkBuf = rest
                    s._pipeBuf = b""
                else:
                    s._bodyBuf = rest[:contentLen]
                    s._pipeBuf = rest[contentLen:]
                s._lastBodyActivity = time.time()

                # RFC 7230 6.3: HTTP/1.1 keeps the connection open
                # unless "Connection: close" is sent; HTTP/1.0 needs
                # an explicit "keep-alive". Earlier only the literal
                # "keep-alive" header kept it open, so curl, nginx and
                # any client that relies on the default opened a new
                # TCP connection for every request (+1 RTT each).
                s._keep_alive = (str(version) == 'HTTP/1.1')
                try:
                    connHeader = s.header('Connection').lower()
                    if 'close' in connHeader:
                        s._keep_alive = False
                    elif 'keep-alive' in connHeader:
                        s._keep_alive = True
                except HttpConnectionHeaderError:
                    pass

                # 21.3.1: CSRF protection for changing requests
                if not s.csrfOk(method, page):
                    s.log.err("%s %s: csrf check failed" % (method, url))
                    s.securityEvent('csrf', '%s %s' % (method, url[:100]))
                    s.respSend("403 Forbidden",
                               json.dumps({
                                   'status': 'error',
                                   'reason': 'request rejected: X-Requested-With '
                                             'header is required',
                                   'errCode': 'csrf'}),
                               "application/json", keepAlive=False)
                    s.close()
                    return

                try:
                    if s.header('Content-Type').split(';')[0].strip() == 'application/x-www-form-urlencoded':
                        postArgs = HttpServer.parseParamsString(s.body())
                        args.update(postArgs)
                except HttpConnectionHeaderError:
                    pass

                requestProcessed = False
                content = None
                for reqHandler in s._server.reqHandlers():
                    if reqHandler.match(method, page):
                        requestProcessed = True
                        try:
                            content = reqHandler.call(s, args)
                        except Exception as e:
                            # 22.5.4: an unexpected error must not leave
                            # the client without an answer
                            s.log.err("handler %s %s error: %s" % (
                                      method, page, e))
                            try:
                                s.serverError(e)
                            except Exception:
                                pass
                            s.close()
                            return
                        break

                if requestProcessed:
                    if isinstance(content, FileResponse):
                        s.respSendFile(content)
                    elif isinstance(content, Response):
                        s.respSend(content.status(), content.data(),
                                   content.contentType(),
                                   headers=content.headers())
                    else:
                        s.log.debug('response 200 OK')
                        ctype = "text/plain"
                        if (HttpServer.jsonContentType and
                                s.isJsonText(content)):
                            # 21.5.1: content type by the actual data
                            ctype = "application/json"
                        s.respOk(content, ctype)
                else:
                    if not s._wwwDir:
                        s.log.debug('url %s: 404 ERROR' % url)
                        s.resp404()
                    else:
                        s.serveStatic(page)

                if s._chunked or s.bodyPending():
                    # the body was not read by the handler: the
                    # connection can't be reused (21.4.2)
                    s._keep_alive = False

                if s._keep_alive:
                    lastActivity = time.time()
                    continue

                s.close()
                return


        def streamingHandler(s, method, page):
            # 7.4.2, 21.5.5: handlers reading the body as a stream (photo
            # and video uploads) check the file size themselves
            for reqHandler in s._server.reqHandlers():
                if reqHandler.streamBody and reqHandler.match(method, page):
                    return True
            return False


        def serverError(s, e):
            # 500 answer without details of the exception
            body = json.dumps({'status': 'error',
                               'reason': 'internal server error',
                               'errCode': 'serverError'})
            s.respSend("500 Internal Server Error", body,
                       "application/json", keepAlive=False)


        def serveStatic(s, page):
            # 21.5.4: only files inside www/ with an allowed extension
            if page == '/':
                page = 'index.html'

            wwwDir = os.path.abspath(s._wwwDir)
            fileName = os.path.abspath(os.path.join(wwwDir, page.lstrip('/')))
            if not fileName.startswith(wwwDir + os.sep) and fileName != wwwDir:
                s.log.debug('url %s: path traversal denied' % page)
                s.securityEvent('pathTraversal', page[:200])
                s.resp404()
                return

            ext = os.path.splitext(fileName)[1].lstrip('.').lower()
            if ext not in HttpServer.staticExts:
                s.log.debug('url %s: extension "%s" is denied' % (page, ext))
                s.securityEvent('staticDenied', page[:200])
                s.resp404()
                return

            if not os.path.isfile(fileName):
                s.log.debug('url %s: 404 ERROR' % page)
                s.resp404()
                return

            s.log.debug('response 200 OK, file "%s" is exist' % fileName)
            mimeType = s.mimeTypeByFileName(fileName)
            ext = os.path.splitext(fileName)[1].lstrip('.').lower()
            if ext in HttpServer.compressExts:
                # 21.5: text assets are sent compressed and with a cache
                # header; the URLs inside the pages carry ?v=<version>, so
                # the browser may keep them for a year (immutable) and a
                # changed file gets a new URL
                body = s._server.staticBody(fileName, ext)
                if body is None:
                    s.resp404()
                    return
                version = s._server.staticVersion()
                given = str(s.queryValue(HttpServer.staticVersionParam) or '')
                headers = []
                if given and given == version:
                    headers.append(
                        "Cache-Control: public, max-age=31536000, immutable")
                else:
                    headers.append("Cache-Control: no-cache")
                headers.append('ETag: "%s"' % version)
                # 21.5: a text asset asked again without the version (?v=)
                # is revalidated by its ETag: the answer is an empty 304
                inm = s.headerOr('If-None-Match', '').strip('" ')
                if inm and inm == version:
                    s.respSend("304 Not Modified", b"",
                               "%s; charset=utf-8" % mimeType, headers)
                    return
                s.respSend("200 OK", body,
                           "%s; charset=utf-8" % mimeType, headers)
                return
            cacheControl = ("public, max-age=86400" if ext in ('png', 'jpg',
                                                              'jpeg', 'gif',
                                                              'webp', 'svg',
                                                              'ico', 'woff',
                                                              'woff2')
                            else "no-cache")
            s.respSendFile(FileResponse(fileName, mimeType,
                                        cacheControl=cacheControl))


        def close(s):
            conn = s._conn
            s._conn = None
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
            task = s._task
            if task is not None and Task.currTask() is not task:
                # Closed from outside (server destroy, another thread):
                # stop the connection task as well. From the task's own
                # thread it is autoremove and ends after close() returns.
                try:
                    task.remove()
                except Exception:
                    pass
            # Always unregister the connection, even when the socket is
            # already closed: otherwise _connections grows on every
            # request and the server starts answering 503 at
            # maxConnections.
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
                     "m4v": "video/mp4",
                     "webm": "video/webm",
                     "mov": "video/quicktime",
                     "mkv": "video/x-matroska",
                     "avi": "video/x-msvideo",
                     "ogv": "video/ogg",
                     "3gp": "video/3gpp",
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


        def securityHeaders(s, ctype, rows):
            # 21.5.1, D50: protective headers for every response
            have = set()
            for row in rows:
                have.add(row.split(':', 1)[0].strip().lower())
            result = []
            if 'x-content-type-options' not in have:
                result.append("X-Content-Type-Options: nosniff")
            if 'referrer-policy' not in have:
                result.append("Referrer-Policy: same-origin")
            mime = str(ctype).split(';')[0].strip().lower()
            if mime == 'text/html' and 'x-frame-options' not in have:
                result.append("X-Frame-Options: SAMEORIGIN")
            if mime == 'application/json' and 'cache-control' not in have:
                # 21.5.6: private api data is never cached
                result.append("Cache-Control: private, no-store")
            return result


        def respSendHead(s, status, ctype, length, headers=None,
                         keepAlive=None):
            if not s._conn:
                return None
            rows = list(s.respHeaders)
            s.respHeaders = []
            if headers:
                for row in headers:
                    rows.append(row)
            for row in s.securityHeaders(ctype, rows):
                rows.append(row)
            header = "HTTP/1.1 %s\r\n" % status
            header += "Content-Type: %s\r\n" % ctype
            for row in rows:
                header += "%s\r\n" % row
            header += "Content-Length: %d\r\n" % length
            if keepAlive is None:
                keepAlive = s._keep_alive
            if keepAlive:
                header += "Connection: Keep-Alive\r\n"
            else:
                header += "Connection: close\r\n"
            header += "\r\n"
            return header.encode('utf-8')


        def respSend(s, status, data = "", ctype = "text/plain",
                     headers = None, keepAlive = None):
            if not s._conn:
                return

            if str(type(data)) == "<class 'str'>":
                data = data.encode('utf-8')

            if not isinstance(data, bytes):
                raise HttpServerError("response data must be bytes or str")

            extra = list(headers) if headers else []
            if s.gzipPossible(ctype, data):
                try:
                    data = gzip.compress(data, 6)
                    extra.append("Content-Encoding: gzip")
                    extra.append("Vary: Accept-Encoding")
                except Exception as e:
                    s.log.debug("gzip error: %s" % e)
            headerBytes = s.respSendHead(status, ctype, len(data),
                                         extra, keepAlive)
            if headerBytes is None:
                return
            try:
                s.sendAll(headerBytes + data)
            except Exception as e:
                s.log.err("respSend error: %s" % e)


        def gzipPossible(s, ctype, data):
            if not HttpServer.gzipEnabled:
                return False
            if len(data) < HttpServer.gzipMinSize:
                return False
            mime = str(ctype).split(';')[0].strip().lower()
            if mime not in HttpServer.gzipTypes:
                return False
            enc = s.headerOr('Accept-Encoding', '').lower()
            return 'gzip' in enc


        def respSendFile(s, fr):
            # 10.8, 21.5.5: streams a file from disk in blocks with HTTP
            # Range support
            if not s._conn:
                return
            path = fr.path()
            try:
                st = os.stat(path)
            except OSError:
                s.resp404()
                return
            if not os.path.isfile(path):
                s.resp404()
                return
            size = st.st_size
            ctype = fr.contentType()
            status = fr.status()

            headers = []
            if fr.headers():
                for row in fr.headers():
                    headers.append(row)
            headers.append("Accept-Ranges: bytes")
            etag = fr.etag()
            if not etag:
                etag = '%x-%x' % (int(st.st_mtime), size)
            headers.append('ETag: "%s"' % etag)
            if fr.cacheControl():
                headers.append("Cache-Control: %s" % fr.cacheControl())
            if fr.downloadName():
                headers.append("Content-Disposition: %s" % (
                    HttpServer.contentDisposition(fr.downloadName())))

            # 21.5.6: cheap revalidation of an unchanged blob
            inm = s.headerOr('If-None-Match', '')
            if inm and inm.strip('" ').split('-')[0] == etag.split('-')[0]:
                rows = list(s.respHeaders)
                s.respHeaders = []
                headers += s.securityHeaders(ctype, rows)
                head = "HTTP/1.1 304 Not Modified\r\n"
                for row in rows:
                    head += "%s\r\n" % row
                for row in headers:
                    head += "%s\r\n" % row
                head += "\r\n"
                try:
                    s.sendAll(head.encode('utf-8'))
                except Exception as e:
                    s.log.err("respSendFile 304 error: %s" % e)
                return

            start = 0
            end = size - 1
            rangeHeader = s.headerOr('Range', '')
            if rangeHeader:
                parsed = HttpServer.parseRangeHeader(rangeHeader, size)
                if parsed is None:
                    s.log.debug("bad Range header: %s" % rangeHeader)
                    s.securityEvent('badRange', rangeHeader[:100])
                    headers.append("Content-Range: bytes */%d" % size)
                    s.respSend("416 Range Not Satisfiable", "",
                               "text/plain", headers=headers,
                               keepAlive=False)
                    return
                start, end = parsed
                status = "206 Partial Content"
                headers.append("Content-Range: bytes %d-%d/%d" % (
                    start, end, size))

            length = (end - start + 1) if size > 0 else 0
            head = s.respSendHead(status, ctype, length, headers)
            if head is None:
                return
            if length <= 0:
                try:
                    s.sendAll(head)
                except Exception as e:
                    s.log.err("respSendFile head error: %s" % e)
                return
            try:
                with open(path, 'rb') as f:
                    f.seek(start)
                    left = length
                    # Header and the first block go in one send: two
                    # separate sends cost an extra round trip for
                    # every static file, photo and video over LAN
                    block = f.read(min(65536, left))
                    s.sendAll(head + block)
                    left -= len(block)
                    while left > 0:
                        Task.sleep(0)
                        block = f.read(min(65536, left))
                        if not block:
                            break
                        s.sendAll(block)
                        left -= len(block)
            except Exception as e:
                s.log.err("respSendFile body error: %s" % e)
                # the header is already sent: the only correct way is to
                # break the connection, so the client sees a short body
                s._keep_alive = False
                s.close()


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



