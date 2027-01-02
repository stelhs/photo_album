import hashlib
import os
import re
import threading
import time
from HttpServer import *
from Exceptions import *
from Albums_Blobs import AlbumsBlobs
from Albums_Access import AlbumsAccess
from common import confInt



TplBlockMarkRe = re.compile(
    r'^<!--\s*(START|END)\s+BLOCK\s*:\s*\S+\s*-->$', re.S)
TplCommentRe = re.compile(r'<!--.*?-->', re.S)


def tplStripComments(content):
    # Comments are stripped from templates sent to the UI: they are
    # documentation for the template author only. Block markers
    # (<!-- START BLOCK: name --> / <!-- END BLOCK: name -->) are not
    # comments for the template engine and are kept as is.
    def repl(match):
        if TplBlockMarkRe.match(match.group(0)):
            return match.group(0)
        return ''
    return TplCommentRe.sub(repl, content)


class UiHttpHandlers():
    # 17.9: the endpoints that stay open while the site is closed for
    # maintenance (the shell, the session and the task window)
    """All the /api/* routes of the private part of the site (23.x).

    The HTTP controller of the application: sessions and users,
    folders and media, uploads, archives, shares, the status page and
    the tasks. Every handler checks the right of the user, calls the
    domain objects (albums, blobs, users, archives, status) and
    answers with their JSON; while a maintenance task runs it closes
    the site for everybody but the initiator of the task.
    """
    MAINTENANCE_OPEN = ('/api/setup', '/api/user', '/api/login',
                        '/api/logout', '/api/task', '/api/task/stop',
                        '/photos/{name}', '/posters/{name}',
                        '/api/videoconvert/state')

    def __init__(s, ui):
        """Creates the object.

        Args:
            ui (Ui): the HTTP layer: the server and the handlers
        """
        s._name = 'httpHandlers'
        # 21.5: the templates are read once and kept until a file changes
        s._tplLock = threading.Lock()
        s._tplCache = {}
        s.ui = ui
        s.pa = ui.pa
        s.users = s.pa.users
        s.albums = s.pa.albums
        s.conf = s.pa.conf
        s.httpServer = ui.httpServer
        # 21.6: security counters for the status page and for the
        # login attempt limit (21.3.3)
        s.loginFails = {}
        s.security = {'events': [], 'blockedIps': 0, 'loginBlocked': 0}
        s.pa.security = s.security

        s.httpServer.setReqHandler("GET", "/api/setup", s.setup)
        s.httpServer.setReqHandler("POST", "/api/login", s.login)
        s.httpServer.setReqHandler("GET", "/api/logout", s.logout)
        s.httpServer.setReqHandler("GET", "/api/user", s.user)

        s.httpServer.setReqHandler("GET", "/api/users", s.usersList)
        s.httpServer.setReqHandler("POST", "/api/users", s.userCreate)
        s.httpServer.setReqHandler("POST", "/api/user/update", s.userUpdate)
        s.httpServer.setReqHandler("POST", "/api/user/delete", s.userDelete)
        s.httpServer.setReqHandler("POST", "/api/user/password",
                                   s.userPassword)
        s.httpServer.setReqHandler("POST", "/api/user/superprivate",
                                   s.userSuperprivate)
        s.httpServer.setReqHandler("GET", "/api/audit", s.auditList)

        s.httpServer.setReqHandler("GET", "/api/folders", s.albumsList)
        # 11.24: all photos of a folder and its subfolders ("Смотреть всё")
        s.httpServer.setReqHandler("GET", "/api/folder/all-photos",
                                   s.folderAllPhotos)
        # 11.25: the page "Смотреть всё": the folders of the subtree with
        # their photos and videos, and the videos of the whole subtree
        s.httpServer.setReqHandler("GET", "/api/folder/all-media",
                                   s.folderAllMedia)
        s.httpServer.setReqHandler("GET", "/api/folder/all-videos",
                                   s.folderAllVideos)
        # 17.17: the "Recently added" section: the last folders and their
        # newest files
        s.httpServer.setReqHandler("GET", "/api/recent", s.recent)
        s.httpServer.setReqHandler("GET", "/api/folder", s.folder)
        s.httpServer.setReqHandler("POST", "/api/folder", s.folderCreate)
        s.httpServer.setReqHandler("POST", "/api/folder/update", s.folderUpdate)
        s.httpServer.setReqHandler("POST", "/api/folder/delete", s.folderDelete)
        s.httpServer.setReqHandler("POST", "/api/folder/date", s.folderDate)
        s.httpServer.setReqHandler("POST", "/api/folder/share", s.folderShare)

        s.httpServer.setReqHandler("POST", "/api/folder/photo", s.photoUpload,
                                   errLog=True, streamBody=True)
        s.httpServer.setReqHandler("POST", "/api/folder/photo/link",
                                   s.photoLink)
        s.httpServer.setReqHandler("POST", "/api/folder/photo/delete",
                                   s.photoDelete)
        s.httpServer.setReqHandler("POST", "/api/folder/photos/copy",
                                   s.photosCopy)
        s.httpServer.setReqHandler("POST", "/api/folder/photos/move",
                                   s.photosMove)

        s.httpServer.setReqHandler("GET", "/api/photo/{hash}", s.photo,
                                   retJson=False)
        s.httpServer.setReqHandler("GET", "/api/photo/{hash}/folders",
                                   s.photoFolders)
        s.httpServer.setReqHandler("POST", "/api/photo/update", s.photoUpdate)
        # 11.23: turn the photo by 90 degrees (the card of the photo)
        s.httpServer.setReqHandler("POST", "/api/photo/rotate", s.photoRotate)
        s.httpServer.setReqHandler("POST", "/api/photos/tags", s.photosTags)

        s.httpServer.setReqHandler("GET", "/api/search", s.search)
        # 15.5: the existing tags for the choice and the autocompletion
        s.httpServer.setReqHandler("GET", "/api/tags", s.tags)

        s.httpServer.setReqHandler("GET", "/api/task", s.task)
        s.httpServer.setReqHandler("POST", "/api/task/stop", s.taskStop)
        s.httpServer.setReqHandler("GET", "/api/status", s.status)
        s.httpServer.setReqHandler("POST", "/api/status/actualize",
                                   s.statusActualize)
        s.httpServer.setReqHandler("POST", "/api/status/sync", s.statusSync)
        s.httpServer.setReqHandler("POST", "/api/status/warning/delete",
                                   s.statusWarningDelete)
        # 13.9.2: the explicit request of the sync client: the storage
        # changed from outside, start "Actualize"
        s.httpServer.setReqHandler("POST", "/api/actualize/request",
                                   s.actualizeRequest)
        s.httpServer.setReqHandler("POST", "/api/status/restore",
                                   s.statusRestore)
        s.httpServer.setReqHandler("POST", "/api/status/integrity",
                                   s.statusIntegrity)
        # 29.12: the client keeps no videos: the button «Удалить все
        # видео» of the "Storage" block (client role only)
        s.httpServer.setReqHandler("POST", "/api/status/videos/delete",
                                   s.statusDeleteVideos)
        # 12.10: the background task of the video conversion (todo6)
        s.httpServer.setReqHandler("POST", "/api/status/videoconvert",
                                   s.statusVideoConvert)
        s.httpServer.setReqHandler("GET", "/api/videoconvert/state",
                                   s.videoConvertState)

        # 15.2: media, archives and shares
        s.httpServer.setReqHandler("POST", "/api/upload/check",
                                   s.uploadCheck)
        s.httpServer.setReqHandler("GET", "/api/media/{hash}/info",
                                   s.mediaInfo)
        # 11.13: the direct address of a blob: <origin>/photos/<hash>.<ext>
        s.httpServer.setReqHandler("GET", "/photos/{name}", s.photoAddress,
                                   retJson=False)
        # 12.11: the poster of a video for the preview of a link
        s.httpServer.setReqHandler("GET", "/posters/{name}", s.posterAddress,
                                   retJson=False)
        s.httpServer.setReqHandler("GET", "/api/media/{hash}", s.media,
                                   retJson=False)
        s.httpServer.setReqHandler("GET", "/api/poster/{hash}", s.poster,
                                   retJson=False)
        s.httpServer.setReqHandler("DELETE", "/api/media/{hash}",
                                   s.mediaDelete)
        s.httpServer.setReqHandler("GET", "/api/archives", s.archivesList)
        s.httpServer.setReqHandler("POST", "/api/archive", s.archiveCreate)
        s.httpServer.setReqHandler("DELETE", "/api/archive/{id}",
                                   s.archiveDelete)
        s.httpServer.setReqHandler("GET", "/api/archive/{id}/download",
                                   s.archiveDownload, retJson=False)
        s.httpServer.setReqHandler("GET", "/api/shares", s.sharesList)
        s.httpServer.setReqHandler("POST", "/api/share/close", s.shareClose)

    def name(s):
        return s._name


    # ----- maintenance mode (17.9) -----

    def enableMaintenance(s):
        """Enables the maintenance.
        Returns:
            None: None: the method changes the stored data or the files and
                  returns nothing
        """
        # Wraps every registered handler: while a blocking task runs
        # (actualization, synchronization, restore, archive check) the
        # site answers at once with the maintenance error instead of
        # waiting for the albums lock. Only the window endpoints and the
        # session helpers stay open; the pages and the static files are
        # served as usual and the client shows the window.
        for item in s.httpServer.reqHandlers():
            if getattr(item, 'maintenanceWrapped', False):
                continue
            original = item.handler
            url = item.url
            def handler(args, conn, _orig=original, _url=url):
                return s.maintenanceGuard(_orig, args, conn, _url)
            item.handler = handler
            item.maintenanceWrapped = True


    def maintenanceOpenUrl(s, url):
        """Returns the maintenance open url.

        Args:
            url (str): the url of the request
        Returns:
            bool: True when the url stays open while a long task closes the
                site
        """
        if url in UiHttpHandlers.MAINTENANCE_OPEN:
            return True
        # 17.21: the public pages of the share links keep working: they
        # are read only and change nothing in the storage, so a visitor
        # of a shared folder sees the album and not a "technical work"
        # screen while the storage is being actualized or synchronized
        if url == '/s' or url.startswith('/s/'):
            return True
        if url == '/api/share' or url.startswith('/api/share/'):
            return True
        return False


    def isInitiator(s, conn, task):
        """Answers whether the object is initiator.

        Args:
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
            task (dict): the task row of the status page data
        Returns:
            bool: True when the object is initiator
        """
        if task.get('userId') is None:
            return False
        try:
            user = s.userByConn(conn)
            return int(user.id()) == int(task.get('userId'))
        except (HttpHandlerError, TypeError, ValueError):
            return False


    def maintenanceGuard(s, original, args, conn, url):
        """Returns the maintenance guard.

        Args:
            original (str): the original text or name
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
            url (str): the url of the request
        Returns:
            dict: the maintenance guard
        """
        # 13.9, 17.10: the outside changes are checked here, at the
        # request itself - there is no timer: a client sync lock closes
        # the site and a client actualize request starts "Actualize"
        s.pa.externalChanges.check()
        task = s.pa.status.maintenanceTask()
        if task is None:
            return original(args, conn)
        if s.maintenanceOpenUrl(url):
            return original(args, conn)
        if url == '/api/status' and s.isInitiator(conn, task):
            return original(args, conn)
        if s.isInitiator(conn, task):
            raise HttpHandlerError(
                "the site is busy: %s is running" % (
                    task.get('title') or task.get('name')), "maintenance")
        raise HttpHandlerError(
            "technical work in progress: the site is unavailable for a "
            "few minutes", "maintenance")


    # ----- helpers -----

    def userByConn(s, conn):
        """Returns the user by conn.

        Args:
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            UsersUser or None: the user by conn
        """
        try:
            authCode = conn.cookie("authCode")
            user = s.users.userByAuthCode(authCode)
            user.touch()
            return user
        except HttpConnectionCookieError:
            raise HttpHandlerError("User authCode not found in cookies",
                                   "authErr")
        except UserNotAuthorized:
            raise HttpHandlerError("User authCode incorrect", "authErr")


    def userAccess(s, conn):
        """Returns the user access.

        Args:
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            tuple: the user access
        """
        user = s.userByConn(conn)
        return user, AlbumsAccess(s.albums, user)


    def accessFromConn(s, conn):
        """Returns the access from conn.

        Args:
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            AlbumsAccess: the access from conn
        """
        user = s.userByConn(conn)
        return AlbumsAccess(s.albums, user)


    def adminOnly(s, user):
        """Returns the admin only.

        Args:
            user (UsersUser): the user of the request
        """
        if not user.isAdmin():
            raise HttpHandlerError("access denied", "accessDenied")


    def audit(s, user, action, target='', details=None, superPrivate=False,
              login=None):
        """Writes to the audit journal: the object.

        Args:
            user (UsersUser): the user of the request
            action (str): the kind of the audit event
            target (str): the object the action was applied to
            details (dict): the extra fields of the record (the JSON of the
                            audit entry)
            superPrivate (bool): True for the objects only an administrator may
                                 see
            login (str): the login of the user
        """
        s.pa.audit.log(user, action, target, details=details,
                       superPrivate=superPrivate, login=login)


    def visibleFolder(s, access, path):
        """Returns the visible folder.

        Args:
            access (AlbumsAccess): the visibility and permission rules of the
                                   user
            path (str): the slug path of an album ("bunkery/granit"), "" for
                        the storage root
        Returns:
            Album: the visible folder
        """
        path = s.albums.normalizePath(path)
        try:
            folder = s.albums.albumByPath(path)
        except FolderNotFound:
            raise HttpHandlerError("folder is not found", "notFound")
        if not access.visible(folder):
            raise HttpHandlerError("folder is not found", "notFound")
        return folder


    def folderForModify(s, access, path):
        """Returns the folder for modify.

        Args:
            access (AlbumsAccess): the visibility and permission rules of the
                                   user
            path (str): the slug path of an album ("bunkery/granit"), "" for
                        the storage root
        Returns:
            Album: the folder for modify
        """
        folder = s.visibleFolder(access, path)
        if not access.canModifyFolder(folder):
            raise HttpHandlerError("access denied", "accessDenied")
        return folder


    def parentForCreate(s, access, parentPath):
        """Returns the parent for create.

        Args:
            access (AlbumsAccess): the visibility and permission rules of the
                                   user
            parentPath (str): the slug path of the parent album ("" for the
                              storage root)
        Returns:
            str: the parent for create
        """
        parentPath = s.albums.normalizePath(parentPath)
        if parentPath:
            s.visibleFolder(access, parentPath)
        if not access.canCreate(parentPath):
            raise HttpHandlerError("access denied", "accessDenied")
        return parentPath


    def visibleBlob(s, access, hash):
        """Returns the visible blob.

        Args:
            access (AlbumsAccess): the visibility and permission rules of the
                                   user
            hash (str): the sha256 hash of the blob content (64 hex digits)
        Returns:
            str: the visible blob
        """
        hash = str(hash or '')
        if not AlbumsBlobs.HASH_RE.match(hash):
            raise HttpHandlerError("photo is not found", "notFound")
        if not s.albums.blobs.exists(hash):
            raise HttpHandlerError("photo is not found", "notFound")
        if not access.blobVisible(hash):
            raise HttpHandlerError("photo is not found", "notFound")
        if not s.albums.photoFolders(hash, access):
            raise HttpHandlerError("photo is not found", "notFound")
        return hash


    def blobIsSuper(s, hash):
        """Returns the blob is super.

        Args:
            hash (str): the sha256 hash of the blob content (64 hex digits)
        Returns:
            bool: True or False: the answer of the check "blob is super"
        """
        try:
            meta = s.albums.blobs.meta(hash)
        except Exception:
            return False
        return meta.get('privacy') == 'superPrivate'


    def isSuperPath(s, path):
        """Answers whether the object is super path.

        Args:
            path (str): the slug path of an album ("bunkery/granit"), "" for
                        the storage root
        Returns:
            bool: True when the object is super path
        """
        if not path:
            return False
        parts = path.split('/')
        for i in range(len(parts)):
            row = s.albums.albums.get('/'.join(parts[:i + 1]))
            if row is not None and row.privacy() == 'superPrivate':
                return True
        return False


    def subtreeSuper(s, path):
        """Returns the subtree super.

        Args:
            path (str): the slug path of an album ("bunkery/granit"), "" for
                        the storage root
        Returns:
            bool: True or False: the answer of the check "subtree super"
        """
        # True if the folder or any object in its subtree is superPrivate
        with s.albums.lock:
            rows = list(s.albums.albums.items())
        for rowPath, folder in rows:
            if rowPath != path and not rowPath.startswith(path + '/'):
                continue
            if folder.privacy() == 'superPrivate':
                return True
            for linkName, blobName in folder.links.items():
                if s.blobIsSuper(blobName.split('.')[0]):
                    return True
        return False


    # ----- helpers: common values -----

    def boolValue(s, value, default=False):
        """Returns the bool value.

        Args:
            value (any): the value from the request (text, number or flag)
            default (any): the value that is taken when the field is absent
        Returns:
            bool: True or False: the answer of the check "bool value"
        """
        if value is None:
            return default
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return bool(value)
        return str(value).strip().lower() in ('1', 'true', 'yes', 'on',
                                              'да')

    def securityEvent(s, kind, detail=''):
        """Returns the security event.

        Args:
            kind (str): the kind of media: "photo", "video" or None for both
            detail (dict): the extra fields of the record
        """
        # 21.6.1, 21.6.3: short list of security events for the status
        # page; the full record goes to audit and syslog
        s.security['events'].insert(0, {'time': now(), 'kind': str(kind),
                                        'detail': str(detail)[:200]})
        if len(s.security['events']) > 50:
            del s.security['events'][50:]
        s.pa.log.err("security %s: %s" % (kind, detail))

    def blobKind(s, hash):
        """Returns the blob kind.

        Args:
            hash (str): the sha256 hash of the blob content (64 hex digits)
        Returns:
            str: the blob kind
        """
        name = s.albums.blobs.blobNameByHash(hash)
        if not name:
            return None
        return s.albums.blobs.kindOfBlob(name) or 'photo'

    def visibleMedia(s, access, hash):
        """Returns the visible media.

        Args:
            access (AlbumsAccess): the visibility and permission rules of the
                                   user
            hash (str): the sha256 hash of the blob content (64 hex digits)
        Returns:
            str: the visible media
        """
        hash = str(hash or '')
        if not AlbumsBlobs.HASH_RE.match(hash):
            raise HttpHandlerError("file is not found", "notFound")
        if not s.albums.blobs.exists(hash):
            raise HttpHandlerError("file is not found", "notFound")
        if not access.blobVisible(hash):
            raise HttpHandlerError("file is not found", "notFound")
        if not s.albums.photoFolders(hash, access):
            raise HttpHandlerError("file is not found", "notFound")
        return hash

    def blobMime(s, path, kind):
        """Returns the blob mime.

        Args:
            path (str): the slug path of an album ("bunkery/granit"), "" for
                        the storage root
            kind (str): the kind of media: "photo", "video" or None for both
        Returns:
            str: the blob mime
        """
        # 21.5.1: content type is defined by the file content, not by
        # the name from the request
        blobs = s.albums.blobs
        try:
            with open(path, 'rb') as f:
                head = f.read(1024)
        except OSError:
            head = b''
        mime = ''
        if kind == 'video':
            mime = blobs.sniffVideoMime(head) or ''
        if not mime:
            mime = blobs.sniffMime(head) or ''
        if not mime:
            ext = os.path.splitext(path)[1].lstrip('.').lower()
            mime = blobs.mimeByExt(ext)
        if not mime:
            mime = 'application/octet-stream'
        return mime

    def downloadNameFor(s, hash, linkName=None):
        """Returns the download name for.

        Args:
            hash (str): the sha256 hash of the blob content (64 hex digits)
            linkName (str): the link name.
        Returns:
            str: the download name for
        """
        blobs = s.albums.blobs
        kind = s.blobKind(hash)
        meta = blobs.meta(hash, kind=kind)
        blobName = blobs.blobNameByHash(hash) or ''
        ext = os.path.splitext(blobName)[1].lstrip('.').lower()
        name = ''
        if linkName:
            name = s.albums.cleanLinkName(str(linkName))
        if not name:
            name = s.albums.cleanLinkName(
                meta.get('origName') or ('media.' + (ext or 'bin')))
        if ext and not name.lower().endswith('.' + ext):
            name = "%s.%s" % (name, ext)
        return name

    def mediaResponse(s, hash, args, access=None):
        """Returns the answer of a media route (21.2).

        ?size=thumb (tile, 320 px) and ?size=preview (viewer, 1280 px)
        answer with the cached image of that size, made on this very
        request when it is missing; a request that cannot wait for the
        image (no Pillow/ffmpeg, the generation pool is busy) gets a tiny
        placeholder with no-store instead of the original photo: those
        routes never send the original. Without ?size the original blob
        is streamed (video with Range). Answering the original was the
        reason a phone page loaded gigabytes of photos (todo5 1).
        ?priority=1 (21.7) marks the requests of the viewer of the
        photos: their image is generated before the thumbnails of the
        tiles and the request waits for the generation longer.

        Args:
            hash (str): the sha256 hash of the blob content (64 hex digits)
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            access (AlbumsAccess): the visibility and permission rules of the
                                   user
        Returns:
            HttpServer.FileResponse or HttpServer.Response: the media
                answer: a file of the cache or of the storage, or the
                placeholder picture.
        """
        blobs = s.albums.blobs
        kind = s.blobKind(hash)
        size = str(args.get('size') or '')
        if size in ('thumb', 'preview'):
            # 21.7: the viewer of the photos marks its requests: the
            # generation of its image goes before the tiles' thumbnails
            priority = s.boolValue(args.get('priority'))
            return s.mediaSizeResponse(hash, kind, size, priority)
        path = blobs.blobPathByHash(hash)
        if not path or not os.path.isfile(path):
            raise HttpHandlerError("file is not found", "notFound")
        downloadName = None
        if s.boolValue(args.get('download')):
            downloadName = s.downloadNameFor(hash, args.get('name'))
        return FileResponse(
            path, s.blobMime(path, kind),
            cacheControl='private, max-age=31536000, immutable',
            downloadName=downloadName)

    def mediaSizeResponse(s, hash, kind, size, priority=False):
        """The answer of a ?size=thumb or ?size=preview media request.

        The file name of every media answer is the sha256 of the content,
        so the browser may keep it forever (immutable). The placeholder
        is never cached: the browser asks again later and gets the
        finished thumbnail.

        Args:
            hash (str): the sha256 hash of the blob content (64 hex digits)
            kind (str): the kind of media: "photo" or "video".
            size (str): "thumb" or "preview".
            priority (bool): True when the request comes from the viewer
                of the photos (?priority=1): its image is made before
                the thumbnails of the tiles and the request waits for
                the generation longer (21.7).
        Returns:
            HttpServer.FileResponse or HttpServer.Response: the cached
                image (200) or the placeholder (200, no-store).
        """
        blobs = s.albums.blobs
        immutable = 'private, max-age=31536000, immutable'
        if kind == 'photo':
            ready = (blobs.ensurePreview(hash, priority)
                     if size == 'preview' else
                     blobs.ensureThumb(hash, priority))
            if ready:
                path = blobs.imagePath(hash, size)
                if os.path.isfile(path):
                    return FileResponse(path, 'image/jpeg',
                                        cacheControl=immutable)
        else:
            # A video has a poster frame instead of a thumbnail (8.4)
            path = blobs.posterPath(hash)
            if not os.path.isfile(path):
                try:
                    blobs.ensurePoster(hash)
                except Exception as e:
                    s.pa.log.err("poster error for %s: %s" % (hash, e))
                path = blobs.posterPath(hash)
            if os.path.isfile(path):
                return FileResponse(path, 'image/jpeg',
                                    cacheControl=immutable)
        return Response(blobs.placeholderJpeg(), 'image/jpeg',
                        headers=['Cache-Control: no-store'])

    # ----- auth -----

    def setup(s, args, conn):
        """The setup of the client: templates, config and the user (21.5).

        The answer carries the version of the templates and the user of
        the request (so the first page load needs one request, not two:
        /api/user is not asked separately). When the client already has
        that version of the templates (it sends ?v=<version>), the
        templates are left out of the answer: a repeated page load is a
        tiny answer instead of 85 KB of templates. The templates
        themselves are cached in memory until a template file changes.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            dict: the setup: version, config, userInfo (when logged in)
                and templates (unless the client already has them).
        """
        setup = {}
        version = s.templatesVersion()
        setup['version'] = version
        known = str(args.get('v') or '')
        if known != version:
            setup['templates'] = s.templatesDict()
        setup['config'] = {
            'maxPhotoSize': confInt(s.conf.photoalbum, 'maxPhotoSize',
                                    40000000),
            'maxVideoSize': confInt(s.conf.photoalbum, 'maxVideoSize',
                                    10737418240),
            'videoStorageLimit': confInt(s.conf.photoalbum,
                                         'videoStorageLimit', 21474836480),
            'videoWarnPercent': confInt(s.conf.photoalbum,
                                        'videoWarnPercent', 80),
            'videoShareMaxSize': confInt(s.conf.photoalbum,
                                         'videoShareMaxSize', 209715200),
            'shareArchiveMaxSize': confInt(s.conf.photoalbum,
                                           'shareArchiveMaxSize',
                                           1073741824),
            'minFreeDiskSpace': confInt(s.conf.photoalbum,
                                        'minFreeDiskSpace', 1000000000),
            # 21.2: the viewer shows the preview size in the caption
            'thumbSize': confInt(s.conf.photoalbum, 'thumbSize', 320),
            'previewSize': confInt(s.conf.photoalbum, 'previewSize',
                                   1280)}
        # 19.10: the public address of the site (web_public_url): the
        # pages build the links they copy from it
        try:
            setup['config']['publicUrl'] = s.pa.ui.publicUrl()
        except Exception:
            setup['config']['publicUrl'] = ''
        syncInfo = s.pa.status.syncInfo()
        setup['config']['syncRole'] = syncInfo.get('role', 'server')
        setup['config']['syncConfigured'] = bool(
            syncInfo.get('configured'))
        # 13.10: the servers this machine may synchronise with (name,
        # configured); the "Status" page shows them in a drop-down list
        setup['config']['syncServers'] = [
            {'name': row.get('name', ''),
             'configured': bool(row.get('configured')),
             'host': row.get('host', '')}
            for row in (syncInfo.get('servers') or [])
            if row.get('role') == 'client']
        setup['config']['syncDefault'] = syncInfo.get('default', '')
        # 21.5: the user comes with the setup (one round trip instead of
        # the separate GET /api/user on the first page load)
        try:
            setup['userInfo'] = s.userByConn(conn).publicInfo()
        except HttpHandlerError:
            pass
        return setup

    def templatesVersion(s):
        """The version of the templates and the static assets (21.5).

        It is the same version that HttpServer puts into the asset URLs
        of the pages (?v=<version>): one hash of all text files of
        www/. It changes when a template, a script or a style is edited,
        so the client knows when its stored copy of the templates is
        stale.

        Args:
            none
        Returns:
            str: the version of the static assets (16 hex digits).
        """
        return s.httpServer.staticVersion()

    def templatesDict(s):
        """The texts of all templates for the client (21.5).

        Returns:
            dict: file name -> template text with the comments stripped.
                Read once and kept in memory: the templates do not change
                while the program runs (the version covers an edit).
        """
        version = s.templatesVersion()
        with s._tplLock:
            if s._tplCache.get('version') == version:
                return s._tplCache.get('templates') or {}
        tplDir = "%s/tpl" % s.conf.photoalbum['web_www']
        try:
            names = sorted(os.listdir(tplDir))
        except FileNotFoundError:
            raise HttpHandlerError("directory %s not found" % tplDir)
        except PermissionError:
            raise HttpHandlerError("directory %s permission denied" % tplDir)
        templates = {}
        for fileName in names:
            itemPath = os.path.join(tplDir, fileName)
            if os.path.isfile(itemPath):
                templates[fileName] = tplStripComments(
                    fileGetContent(itemPath))
        with s._tplLock:
            s._tplCache = {'version': version, 'templates': templates}
        return templates


    def login(s, args, conn):
        """Logs in: the object.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            str: the login
        """
        try:
            authData = conn.bodyJson()
            login = authData['login']
            password = authData['password']
        except KeyError as e:
            raise HttpHandlerError("field %s is absent" % e)
        except (ValueError, TypeError) as e:
            raise HttpHandlerError("login data is incorrect: %s" % e)
        # 18.1: the failures are counted per device (a cookie of the
        # login page), not per IP: a phone that mistyped the password
        # five times must not lock the same user out on the computer of
        # the same home network. The IP itself is blocked only after
        # LOGIN_IP_FAILS failures (a brute force without cookies).
        loginKey = s.users.loginKey(login)
        ipKey = s.loginIpKey(conn)
        deviceKey = "%s|%s" % (loginKey, s.loginDeviceKey(conn))
        ipLeft = s.loginBlockLeft(ipKey)
        blocked = max(s.loginBlockLeft(deviceKey), ipLeft)
        if blocked:
            s.securityEvent('loginBlocked', deviceKey)
            raise HttpHandlerError(
                "слишком много попыток входа, подождите %d с" % (
                    int(blocked)), "authErr")
        found = s.users.userByLoginRc(login)
        if (found is None or not found.isEnabled() or
                found.encPassword() != s.users.sha256(password)):
            s.audit(found, 'loginFail', target=str(login),
                    details={'login': str(login)}, login=str(login))
            fails = s.loginFail(deviceKey)
            s.loginFail(ipKey, s.LOGIN_IP_FAILS, s.LOGIN_IP_BLOCK)
            s.securityEvent('loginFail', deviceKey)
            # 21.6.2: the answer is delayed, the delay grows with the
            # number of failures
            time.sleep(min(0.5 * fails, 2.0))
            if found is not None and not found.isEnabled():
                raise HttpHandlerError("User locked", "userCredentialsErr")
            raise HttpHandlerError("Login or password is not correct",
                                   "userCredentialsErr")
        user = found
        # 18.1: a successful login clears the failures of the device and
        # of the IP: it is the same user, just the right password
        s.loginFails.pop(deviceKey, None)
        s.loginFails.pop(ipKey, None)
        authCode = s.users.randomAuthCode()
        user.setAuthCode(authCode)
        conn.setCookie("authCode", authCode)
        s.audit(user, 'login', target=user.login())
        return {'userInfo': user.publicInfo()}


    # 18.1: the blocking thresholds: 5 failures of one device lock that
    # device for 5 minutes; 30 failures from one IP (a script without
    # cookies) lock the whole IP for 10 minutes
    LOGIN_FAILS = 5
    LOGIN_BLOCK = 300
    LOGIN_IP_FAILS = 30
    LOGIN_IP_BLOCK = 600
    DEVICE_COOKIE = 'paDevice'


    def loginDeviceKey(s, conn):
        """The identifier of the device of the login form (18.1).

        A cookie of its own, set by the login page: every device of the
        same user has its own counter of the failed logins, so the
        mistakes of one device never block the others. A client without
        cookies gets the IP as its key.

        Args:
            conn (HttpServer.Connection): the client connection: the
                request body, the cookies and the answer
        Returns:
            str: the key of the device.
        """
        try:
            device = str(conn.cookie(s.DEVICE_COOKIE) or '').strip()
        except Exception:
            device = ''
        if not device:
            device = s.users.randomAuthCode()[:24]
            try:
                conn.setCookie(s.DEVICE_COOKIE, device)
            except Exception:
                device = ''
        if device:
            return "%s|%s" % (device, s.remoteIp(conn))
        return "%s" % s.remoteIp(conn)


    def loginIpKey(s, conn):
        """The key of the failed logins of the whole IP (18.1).

        Args:
            conn (HttpServer.Connection): the client connection: the
                request body, the cookies and the answer
        Returns:
            str: the key of the IP.
        """
        return "ip|%s" % s.remoteIp(conn)


    def remoteIp(s, conn):
        """Returns the remote ip.

        Args:
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            str: the remote ip
        """
        try:
            addr = conn.remoteAddr()
        except Exception:
            return ''
        if ':' in addr:
            return addr.rsplit(':', 1)[0]
        return addr

    def loginBlockLeft(s, key):
        """Logs in: block left.

        Args:
            key (str): the key of the field
        Returns:
            int: the login block left
        """
        row = s.loginFails.get(key)
        if not row:
            return 0
        left = (row.get('blockedUntil') or 0) - now()
        if left > 0:
            return left
        return 0

    def loginFail(s, key, limit=None, block=None):
        """Logs in: fail.

        Args:
            key (str): the key of the device or of the IP
            limit (int or None): how many failures block the key, by
                default LOGIN_FAILS
            block (int or None): how many seconds the key stays blocked,
                by default LOGIN_BLOCK
        Returns:
            int: the login fail
        """
        # 21.3.3, 18.1: 5 failures of one device (or 30 of one IP) give
        # LOGIN_BLOCK (LOGIN_IP_BLOCK) seconds of blocking
        limit = int(limit or s.LOGIN_FAILS)
        block = int(block or s.LOGIN_BLOCK)
        row = s.loginFails.get(key) or {'count': 0, 'last': 0,
                                        'blockedUntil': 0}
        if row.get('last') and now() - row['last'] > 300:
            row['count'] = 0
        row['count'] = (row.get('count') or 0) + 1
        row['last'] = now()
        if row['count'] >= limit:
            row['blockedUntil'] = now() + block
            row['count'] = 0
            s.security['loginBlocked'] = (
                s.security.get('loginBlocked', 0) + 1)
        s.loginFails[key] = row
        return row['count'] or limit


    def logout(s, args, conn):
        """Logs out: the object.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        """
        # only this session is finished: other devices stay
        # authorized
        user = s.userByConn(conn)
        try:
            authCode = conn.cookie("authCode")
        except HttpConnectionCookieError:
            authCode = None
        if authCode:
            user.removeAuthCode(authCode)
        else:
            user.clearAuthCode()
        conn.removeCookie("authCode")


    def user(s, args, conn):
        """Returns the user.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            dict: the user
        """
        user = s.userByConn(conn)
        return {"userInfo": user.publicInfo()}


    # ----- users (13.4) -----

    def usersList(s, args, conn):
        """Returns the users list.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            list: the users list
        """
        user, access = s.userAccess(conn)
        s.adminOnly(user)
        return {'users': [row.adminInfo() for row in s.users.list]}


    def adminCount(s):
        """Returns the admin count.
        Returns:
            int: the admin count
        """
        return sum(1 for row in s.users.list if row.isAdmin())


    def userCreate(s, args, conn):
        """Returns the user create.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            dict: the user create
        """
        user, access = s.userAccess(conn)
        s.adminOnly(user)
        data = conn.bodyJson()
        password = data.get('password') or ''
        generated = None
        if not str(password):
            generated = s.users.randomPassword()
            password = generated
        options = data.get('options') if isinstance(
            data.get('options'), dict) else {}
        try:
            newUser = s.users.register(data.get('name', ''),
                                       data.get('login', ''), password,
                                       quiet=True, options=options)
        except UserNotRegistredError as e:
            raise HttpHandlerError(e)
        if data.get('is_enabled') is False:
            s.users.updateUser(newUser.id(), isEnabled=False)
        s.audit(user, 'userCreate', str(newUser.id()),
                details={'login': newUser.login(),
                         'name': newUser.name(),
                         'options': newUser.options()})
        return {'user': newUser.adminInfo(), 'password': generated}


    def userUpdate(s, args, conn):
        """Returns the user update.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            dict: the user update
        """
        user, access = s.userAccess(conn)
        s.adminOnly(user)
        data = conn.bodyJson()
        try:
            target = s.users.userById(data.get('id'))
        except UserNotRegistredError as e:
            raise HttpHandlerError(e, "notFound")
        options = data.get('options') if isinstance(
            data.get('options'), dict) else None
        isEnabled = data.get('is_enabled') if 'is_enabled' in data else None
        wasAdmin = target.isAdmin()
        newIsAdmin = wasAdmin
        if options is not None and 'is_admin' in options:
            newIsAdmin = bool(options['is_admin'])
        if wasAdmin and s.adminCount() <= 1:
            if (not newIsAdmin) or (isEnabled is not None and
                                    not bool(isEnabled)):
                raise HttpHandlerError("can't change the last "
                                       "administrator", "accessDenied")
        password = data.get('password') or None
        try:
            target = s.users.updateUser(
                target.id(), name=data.get('name'),
                login=data.get('login'), password=password,
                isEnabled=isEnabled, options=options)
        except UserNotRegistredError as e:
            raise HttpHandlerError(e)
        details = {'login': target.login(), 'name': target.name(),
                   'is_enabled': target.isEnabled(),
                   'options': target.options(),
                   'passwordChanged': bool(password)}
        s.audit(user, 'userUpdate', str(target.id()), details=details)
        return {'user': target.adminInfo()}


    def userDelete(s, args, conn):
        """Returns the user delete.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            dict: the user delete
        """
        user, access = s.userAccess(conn)
        s.adminOnly(user)
        data = conn.bodyJson()
        try:
            target = s.users.userById(data.get('id'))
        except UserNotRegistredError as e:
            raise HttpHandlerError(e, "notFound")
        if target.id() == user.id():
            raise HttpHandlerError("can't delete yourself")
        if target.isAdmin() and s.adminCount() <= 1:
            raise HttpHandlerError("can't delete the last administrator")
        info = target.adminInfo()
        s.users.deleteUser(target.id())
        s.audit(user, 'userDelete', str(info['id']),
                details={'login': info['login'], 'name': info['name']})
        return {}


    def userPassword(s, args, conn):
        """Returns the user password.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            dict: the user password
        """
        user = s.userByConn(conn)
        data = conn.bodyJson()
        oldPassword = data.get('oldPassword') or ''
        newPassword = data.get('newPassword') or ''
        if not oldPassword or not newPassword:
            raise HttpHandlerError("specify the old and the new password")
        if user.encPassword() != s.users.sha256(oldPassword):
            raise HttpHandlerError("the old password is incorrect",
                                   "userCredentialsErr")
        user.changePassword(newPassword, keepAuthCode=True)
        s.audit(user, 'userPassword', str(user.id()), details={})
        return {'userInfo': user.publicInfo()}


    def userSuperprivate(s, args, conn):
        """Returns the user superprivate.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            dict: the user superprivate
        """
        user = s.userByConn(conn)
        s.adminOnly(user)
        data = conn.bodyJson()
        if 'value' in data:
            value = bool(data['value'])
        elif 'show_superprivate' in data:
            value = bool(data['show_superprivate'])
        else:
            value = not user.showSuperprivate()
        user.setShowSuperprivate(value)
        s.audit(user, 'userSuperprivate', str(user.id()),
                details={'show_superprivate': user.showSuperprivate()})
        return {'userInfo': user.publicInfo()}


    def auditList(s, args, conn):
        """Writes to the audit journal: list.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            list: the audit list
        """
        user, access = s.userAccess(conn)
        s.adminOnly(user)
        try:
            limit = int(args.get('limit', 100))
            offset = int(args.get('offset', 0))
        except (TypeError, ValueError):
            raise HttpHandlerError("limit/offset must be integer")
        return s.pa.audit.entries(
            limit=limit, offset=offset, userId=args.get('userId'),
            action=args.get('action'), fromT=args.get('from'),
            toT=args.get('to'), access=access)


    # ----- folders -----

    def albumsList(s, args, conn):
        """Returns the folders list.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            list: the folders list
        """
        user, access = s.userAccess(conn)
        return {'folders': s.albums.albumsList(access)}


    def recent(s, args, conn):
        """The last folders that got new files (17.17).

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            dict: {'folders': the rows of the last folders (20 at most),
                every row with its files (24 newest at most)}
        """
        user, access = s.userAccess(conn)
        limit = args.get('limit') or None
        filesLimit = args.get('files') or None
        return {'folders': s.albums.recentFolders(limit, filesLimit, access)}


    def folder(s, args, conn):
        """Returns the folder.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            dict: the folder
        """
        user, access = s.userAccess(conn)
        path = s.albums.normalizePath(args.get('path', ''))
        if not path:
            return {'folder': s.albums.rootDict(access)}
        folder = s.visibleFolder(access, path)
        offset, limit = s.pageArgs(args)
        return {'folder': s.albums.albumDict(folder, access=access,
                                              offset=offset, limit=limit)}

    def folderAllPhotos(s, args, conn):
        """The photos of a folder and all its subfolders (11.24).

        GET /api/folder/all-photos?path=&offset=&limit= feeds the viewer
        of the "Смотреть всё" tile: the same rows as the tiles of the
        folder page, the albums of the subtree one after another, the
        photos of each album by the shooting date. The rows come in
        portions of 500 like the folder page.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            dict: {'photos': [rows], 'total': N, 'path': the folder}.
        """
        user, access = s.userAccess(conn)
        path = s.albums.normalizePath(args.get('path', ''))
        if not path:
            return {'photos': [], 'total': 0, 'path': ''}
        folder = s.visibleFolder(access, path)
        offset, limit = s.pageArgs(args)
        page = s.albums.deepPhotos(folder, access, offset=offset,
                                   limit=limit)
        page['path'] = path
        return page

    def folderAllMedia(s, args, conn):
        """The folders of a subtree with their photos and videos (11.25).

        GET /api/folder/all-media?path=&offset=&limit= is the page
        "Смотреть всё": the folders of the subtree one after another (the
        folder itself first, then the subfolders by their names), every
        folder with the path (breadcrumbs), its photos by the shooting
        date and then its videos by their date. The rows come in portions
        of 100 (like the folder page); a portion may cut a folder in the
        middle - the client joins the rows of one folder path together.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            dict: {'groups': [group rows], 'total': N, 'offset': offset,
                'path': the folder, 'folder': the header of the folder}.
        """
        user, access = s.userAccess(conn)
        path = s.albums.normalizePath(args.get('path', ''))
        if not path:
            return {'groups': [], 'total': 0, 'offset': 0, 'path': '',
                    'folder': {'path': '', 'name': 'Альбомы',
                               'displayPath': '/', 'breadcrumbs': []}}
        folder = s.visibleFolder(access, path)
        offset, limit = s.pageArgs(args)
        page = s.albums.deepMedia(folder, access, offset=offset,
                                  limit=limit)
        page['path'] = path
        page['folder'] = {'path': folder.path(),
                          'name': folder.title(),
                          'displayPath': s.albums.displayPath(folder.path()),
                          'breadcrumbs': folder.breadcrumbs()}
        return page

    def folderAllVideos(s, args, conn):
        """The videos of a folder and all its subfolders (11.25).

        GET /api/folder/all-videos?path=&offset=&limit= feeds the video
        viewer of the "Смотреть всё" page: the same rows as the video
        tiles of the folder page, the folders of the subtree one after
        another, the videos of each folder by their date; every row
        remembers its folder (folderPath/folderName).

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            dict: {'videos': [rows], 'total': N, 'path': the folder}.
        """
        user, access = s.userAccess(conn)
        path = s.albums.normalizePath(args.get('path', ''))
        if not path:
            return {'videos': [], 'total': 0, 'path': ''}
        folder = s.visibleFolder(access, path)
        offset, limit = s.pageArgs(args)
        page = s.albums.deepVideos(folder, access, offset=offset,
                                   limit=limit)
        page['path'] = path
        return page

    def pageArgs(s, args):
        """The pagination of a media list from the query string (21.3).

        The page asks for 100 rows at a time and loads the next portion
        while scrolling (todo5 2.4): a folder of 456 photos never comes
        as one 250 KB answer and a phone never builds 456 tiles at once.

        Args:
            args (dict): the parameters of the HTTP request (the query
                string and the groups of the route).
        Returns:
            tuple: (int offset, int limit): 0 and 100 by default; a
                limit of 0 (the edit page asks for `limit=0`) means all
                rows; the limit is capped at 500 rows.
        """
        try:
            offset = int(args.get('offset', 0))
        except (TypeError, ValueError):
            offset = 0
        if 'limit' in args and str(args.get('limit')) != '':
            try:
                limit = int(args.get('limit'))
            except (TypeError, ValueError):
                limit = 100
        else:
            limit = 100
        if offset < 0:
            offset = 0
        if limit > 500:
            limit = 500
        return offset, limit


    def folderCreate(s, args, conn):
        """Returns the folder create.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            dict: the folder create
        """
        user, access = s.userAccess(conn)
        data = conn.bodyJson()
        parentPath = s.parentForCreate(access, data.get('parentPath', ''))
        # 13.4.6: the folder of an upload is made by the client before the
        # first file goes; an empty name with dateTitle makes the folder
        # with the date and the time (Albums.defaultTitle)
        title = data.get('name', '')
        if not str(title or '').strip() and s.boolValue(data.get('dateTitle')):
            title = s.albums.uniqueTitle(s.albums.defaultTitle(),
                                         parentPath)
        try:
            folder = s.albums.createAlbum(parentPath, title,
                                           data.get('description', ''),
                                           data.get('tags', []),
                                           createdBy=user.id())
        except FolderNotFound as e:
            raise HttpHandlerError(e, "notFound")
        except AlbumError as e:
            raise HttpHandlerError(e)
        s.audit(user, 'folderCreate', folder.path(),
                details={'name': folder.title(), 'parentPath': parentPath},
                superPrivate=s.isSuperPath(folder.path()))
        return {'folder': s.albums.albumBrief(folder, access),
                'path': folder.path()}


    def folderUpdate(s, args, conn):
        """Returns the folder update.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            dict: the folder update
        """
        user, access = s.userAccess(conn)
        data = conn.bodyJson()
        path = data.get('path', args.get('path', ''))
        name = data['name'] if 'name' in data else None
        description = data['description'] if 'description' in data else None
        tags = data['tags'] if 'tags' in data else None
        parentPath = data.get('parentPath') if 'parentPath' in data else None
        privacy = data['privacy'] if 'privacy' in data else None
        if privacy is not None and not access.canChangePrivacy():
            raise HttpHandlerError("access denied", "accessDenied")
        folder = s.folderForModify(access, path)
        oldPath = folder.path()
        oldName = folder.title()
        oldParent = folder.parentPath()
        oldPrivacy = folder.privacy()
        if parentPath is not None:
            targetParent = s.albums.normalizePath(parentPath)
            if targetParent != oldParent:
                if targetParent:
                    s.visibleFolder(access, targetParent)
                if not access.canCreate(targetParent):
                    raise HttpHandlerError("access denied", "accessDenied")
        if name is not None and not str(name).strip() and \
                not s.boolValue(data.get('dateTitle')):
            raise HttpHandlerError("folder name cannot be empty")
        # 13.4.7: an empty (or missing) name with dateTitle gives the
        # folder the date and the time as its title (like on creation,
        # the upload of the client applies it by "Далее")
        if (name is None or not str(name).strip()) and \
                s.boolValue(data.get('dateTitle')):
            parentForTitle = (oldParent if parentPath is None
                              else s.albums.normalizePath(parentPath))
            name = s.albums.uniqueTitle(s.albums.defaultTitle(),
                                        parentForTitle)
        try:
            folder = s.albums.updateAlbum(oldPath, title=name,
                                           description=description,
                                           tags=tags, parentPath=parentPath,
                                           privacy=privacy)
        except FolderNotFound as e:
            raise HttpHandlerError(e, "notFound")
        except AlbumError as e:
            raise HttpHandlerError(e)
        newPath = folder.path()
        superFlag = s.subtreeSuper(newPath) or oldPrivacy == 'superPrivate'
        if folder.title() != oldName:
            s.audit(user, 'folderRename', newPath,
                    details={'old': oldName, 'new': folder.title(),
                             'oldPath': oldPath},
                    superPrivate=superFlag)
        if folder.parentPath() != oldParent:
            s.audit(user, 'folderMove', newPath,
                    details={'oldParent': oldParent,
                             'newParent': folder.parentPath(),
                             'oldPath': oldPath},
                    superPrivate=superFlag)
        if folder.privacy() != oldPrivacy:
            s.audit(user, 'folderPrivacy', newPath,
                    details={'old': oldPrivacy,
                             'new': folder.privacy()},
                    superPrivate=True)
        return {'folder': s.albums.albumDict(folder, access=access),
                'path': newPath,
                'moved': newPath != oldPath}


    def folderDelete(s, args, conn):
        """Returns the folder delete.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            dict: the folder delete
        """
        user, access = s.userAccess(conn)
        data = conn.bodyJson()
        folder = s.folderForModify(access, data.get('path', ''))
        path = folder.path()
        hidden = access.hiddenCounts(folder)
        hasHidden = bool(hidden['photos'] or hidden['folders'])
        if hasHidden and not bool(data.get('force')):
            if access.isAdmin():
                msg = ("folder contains hidden content: photos %d, "
                       "subfolders %d; pass force=1 to delete it" % (
                           hidden['photos'], hidden['folders']))
            else:
                msg = "folder contains hidden content"
            raise HttpHandlerError(msg, "confirmRequired")
        superFlag = s.subtreeSuper(path)
        name = folder.title()
        try:
            s.albums.deleteAlbum(path)
        except FolderNotFound as e:
            raise HttpHandlerError(e, "notFound")
        except AlbumError as e:
            raise HttpHandlerError(e)
        s.audit(user, 'folderDelete', path,
                details={'name': name, 'hiddenContent': hasHidden},
                superPrivate=superFlag)
        return {}


    def folderDate(s, args, conn):
        """Returns the folder date.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            dict: the folder date
        """
        user, access = s.userAccess(conn)
        s.parentForCreate(access, '')
        try:
            folder = s.albums.createDateAlbum('', createdBy=user.id())
        except AlbumError as e:
            raise HttpHandlerError(e)
        s.audit(user, 'folderCreate', folder.path(),
                details={'name': folder.title(), 'parentPath': ''})
        return {'folder': s.albums.albumBrief(folder, access),
                'path': folder.path()}


    def canShare(s, access, user, folder):
        """Answers whether it can share.

        Args:
            access (AlbumsAccess): the visibility and permission rules of the
                                   user
            user (UsersUser): the user of the request
            folder (Album): the album (one directory of storage/albums)
        Returns:
            bool: True when can share
        """
        # 20.1.1, 20.1.2: the owner of the media (folder creator) or the
        # administrator; a folder with foreign media can't be shared
        if access.isAdmin():
            return True
        if access.readOnly():
            return False
        if not access.canModifyFolder(folder):
            return False
        if s.albums.albumHasForeignMedia(folder.path(), user.id()):
            return False
        return True


    def closeShare(s, folder, user, access):
        """Closes the share.

        Args:
            folder (Album): the album (one directory of storage/albums)
            user (UsersUser): the user of the request
            access (AlbumsAccess): the visibility and permission rules of the
                                   user
        Returns:
            str or None: the close share
        """
        # 20.1.3: only the administrator or the author of the share
        # closes it; archives made by the link are removed (20.5.5)
        if not access.isAdmin() and folder.shareCreatedBy() != user.id():
            raise HttpHandlerError("access denied", "accessDenied")
        path = folder.path()
        superFlag = s.isSuperPath(path)
        token = s.albums.shareDisable(path)
        removed = 0
        try:
            removed = s.pa.status.archives.removeByShareToken(token)
        except Exception as e:
            s.pa.log.err("can't remove share archives: %s" % e)
        s.audit(user, 'folderShareDisable', path,
                details={'archivesRemoved': removed},
                superPrivate=superFlag)
        return token


    def folderShare(s, args, conn):
        """Returns the folder share.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            dict: the folder share
        """
        user, access = s.userAccess(conn)
        data = conn.bodyJson()
        enable = s.boolValue(data.get('enable', True), True)
        folder = s.visibleFolder(access, data.get('path', ''))
        path = folder.path()
        superFlag = s.isSuperPath(path)
        if enable:
            if not s.canShare(access, user, folder):
                raise HttpHandlerError("access denied", "accessDenied")
            if folder.privacy() == 'superPrivate':
                raise HttpHandlerError("access denied", "accessDenied")
            active = s.albums.shareActive(folder)
            wantSub = (data.get('subfolders')
                       if 'subfolders' in data else None)
            if active:
                # 20.3.7: settings of an active share are not changed
                if wantSub is not None:
                    if (s.boolValue(wantSub) !=
                            bool(folder.shareSubfolders())):
                        raise HttpHandlerError(
                            "stop the sharing first, then enable it "
                            "again with the required checkbox")
                return {'shareToken': folder.shareToken(),
                        'link': '/s/%s' % folder.shareToken(),
                        'shareExpired': folder.shareExpired(),
                        'shareSubfolders': bool(folder.shareSubfolders()),
                        'shareActive': True}
            subfolders = (True if wantSub is None
                          else s.boolValue(wantSub))
            try:
                token = s.albums.shareEnable(path, subfolders, user.id())
            except FolderNotFound as e:
                raise HttpHandlerError(e, "notFound")
            s.audit(user, 'folderShareEnable', path,
                    details={'shareExpired': folder.shareExpired(),
                             'shareSubfolders': subfolders},
                    superPrivate=superFlag)
            return {'shareToken': token,
                    'link': '/s/%s' % token,
                    'shareExpired': folder.shareExpired(),
                    'shareSubfolders': bool(folder.shareSubfolders()),
                    'shareActive': True}
        s.closeShare(folder, user, access)
        return {'shareToken': None, 'link': None,
                'shareExpired': None, 'shareSubfolders': None,
                'shareActive': False}


    # ----- photos -----

    def uploadMime(s, conn):
        """Returns the upload mime.

        Args:
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            str: the upload mime
        """
        try:
            mime = conn.header('Content-Type').split(';')[0].strip()
        except HttpConnectionHeaderError:
            mime = ''
        if not mime or mime == 'application/json':
            mime = 'application/octet-stream'
        return mime


    def uploadAction(s, kind):
        """Returns the upload action.

        Args:
            kind (str): the kind of media: "photo", "video" or None for both
        Returns:
            str: the upload action
        """
        # 7.5.9: separate audit actions for photos and videos
        return 'videoUpload' if kind == 'video' else 'photoUpload'

    def uploadResult(s, media, folder, access, path=''):
        """Returns the upload result.

        Args:
            media (str): the kind of media: "photo" or "video"
            folder (Album): the album (one directory of storage/albums)
            access (AlbumsAccess): the visibility and permission rules of the
                                   user
            path (str): the slug path of an album ("bunkery/granit"), "" for
                        the storage root
        Returns:
            dict: the upload result
        """
        # 7.5.10: {hash, kind, name, link, size, duplicate, ...}
        return {'photo': media,
                'media': media,
                'hash': media.get('hash'),
                'kind': media.get('kind', 'photo'),
                'name': media.get('name'),
                'size': media.get('size'),
                'link': media.get('link'),
                'duration': media.get('duration'),
                'poster': media.get('poster'),
                'duplicate': bool(media.get('duplicate')),
                'path': path or folder.path(),
                'folder': s.albums.albumBrief(folder, access)}

    def uploadCheck(s, args, conn):
        """Returns the upload check.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            dict: the upload check
        """
        # 6.6: preliminary check before sending the file body
        user, access = s.userAccess(conn)
        data = conn.bodyJson()
        name = str(data.get('name') or 'media')
        try:
            size = int(data.get('size') or 0)
        except (TypeError, ValueError):
            size = 0
        parentPath = data.get('parentPath')
        if parentPath is None:
            parentPath = data.get('folder', '')
        parentPath = s.albums.normalizePath(parentPath or '')
        if parentPath:
            s.visibleFolder(access, parentPath)
        if not access.canCreate(parentPath):
            raise HttpHandlerError("access denied", "accessDenied")
        blobs = s.albums.blobs
        # 13.4.4: the client hashed the file itself: when the storage
        # already has that very blob, the body is not sent at all - the
        # folder gets a link to the existing file
        fileHash = str(data.get('hash') or '').strip()
        duplicate = False
        if fileHash and blobs.exists(fileHash):
            duplicate = True
        ext = os.path.splitext(name)[1].lstrip('.').lower()
        kind = blobs.kindForExt(ext) or 'photo'
        if duplicate:
            kind = blobs.kindOfBlob(blobs.blobNameByHash(fileHash))
        quota = blobs.quotaLimit()
        used = blobs.videoUsed() if kind == 'video' else 0
        quotaLeft = blobs.quotaLeft() if kind == 'video' else None
        free = blobs.freeSpace()
        reserve = blobs.reserve()
        ok = True
        reason = ''
        message = ''
        # 13.4.4: a file the storage already has is not sent again, so
        # the space and the quota are not checked for it
        if not duplicate:
            try:
                blobs.checkSizeLimit(size, kind, name)
                blobs.checkSpace(size, kind, name)
            except UploadError as e:
                ok = False
                reason = e.code()
                message = str(e)
        return {'ok': ok, 'kind': kind, 'duplicate': duplicate,
                'hash': fileHash if duplicate else '',
                'willTake': size, 'quota': quota, 'used': used,
                'quotaLeft': quotaLeft, 'freeSpace': free,
                'reserve': reserve, 'reason': reason,
                'message': message,
                'usedText': humanSize(used),
                'quotaText': humanSize(quota) if quota else '',
                'quotaLeftText': (humanSize(quotaLeft or 0)
                                  if quota else ''),
                'freeSpaceText': (humanSize(free) if free is not None
                                  else ''),
                'maxSize': blobs.maxSizeFor(kind),
                'name': name, 'size': size}


    def autoVideoConvert(s, media):
        """Starts the conversion after a video has been loaded (2.8).

        The task starts by itself only for a video a browser cannot
        play (the same rule the task itself uses) and only when nothing
        else is running.

        Args:
            media (dict): the JSON row of the loaded file (kind, hash).
        Returns:
            None: the method only asks the status manager for the task.
        """
        if not isinstance(media, dict) or media.get('kind') != 'video':
            return
        status = getattr(s.pa, 'status', None)
        if status is None:
            return
        status.autoStartVideoConvert('upload', hash=media.get('hash'))

    def photoUpload(s, args, conn):
        """Returns the photo upload.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            dict: the photo upload
        """
        # 7.4, 7.5: streaming upload of a photo or a video
        user, access = s.userAccess(conn)
        name = args.get('name', 'media')
        mime = s.uploadMime(conn)
        contentLength = int(getattr(conn, '_contentLength', 0) or 0)
        # 7.4: the flag of the upload into a date album; the pages
        # used to send it as createDateFolder, that name is accepted too
        # (a page kept in the browser cache keeps sending it)
        createDate = s.boolValue(args.get('createDateAlbum',
                                          args.get('createDateFolder')))
        if createDate:
            parentPath = s.parentForCreate(
                access, args.get('parentPath', args.get('path', '')))
            try:
                # 7.4: the folder of the upload is named by the user;
                # an empty name makes the folder with the date and time
                result = s.albums.uploadDateMedia(
                    parentPath, name, conn.readChunk, contentLength, mime,
                    createdBy=user.id(),
                    albumName=args.get('albumName') or None)
            except FolderNotFound as e:
                raise HttpHandlerError(e, "notFound")
            except CodedError as e:
                raise HttpHandlerError(e, e.code())
            except (UploadError, PhotoError, AlbumError) as e:
                raise HttpHandlerError(e)
            except Exception as e:
                s.pa.log.err("media upload error: %s" % e)
                raise HttpHandlerError("can't save the file")
            folder = s.albums.albumByPath(result['path'])
            media = result['media']
            s.audit(user, s.uploadAction(media.get('kind')),
                    folder.path(),
                    details={'hash': media.get('hash'),
                             'size': media.get('size'),
                             'name': media.get('name')},
                    superPrivate=s.isSuperPath(folder.path()))
            return s.uploadResult(media, folder, access,
                                  path=folder.path())
        path = s.albums.normalizePath(args.get('path', ''))
        if not path:
            raise HttpHandlerError("access denied", "accessDenied")
        folder = s.visibleFolder(access, path)
        if not access.canCreate(folder.path()):
            raise HttpHandlerError("access denied", "accessDenied")
        try:
            media = s.albums.uploadMedia(folder.path(), name,
                                         conn.readChunk, contentLength,
                                         mime, createdBy=user.id())
        except FolderNotFound as e:
            raise HttpHandlerError(e, "notFound")
        except CodedError as e:
            raise HttpHandlerError(e, e.code())
        except (UploadError, PhotoError, AlbumError) as e:
            raise HttpHandlerError(e)
        except Exception as e:
            s.pa.log.err("media upload error: %s" % e)
            raise HttpHandlerError("can't save the file")
        s.audit(user, s.uploadAction(media.get('kind')), folder.path(),
                details={'hash': media.get('hash'),
                         'size': media.get('size'),
                         'name': media.get('name')},
                superPrivate=s.isSuperPath(folder.path()))
        s.autoVideoConvert(media)
        return s.uploadResult(media, folder, access)


    def photoLink(s, args, conn):
        """Links a blob that is already in the storage (13.4.4).

        The client sends only the hash of the file (it hashed the file
        itself and asked /api/upload/check first): the body is not sent
        again, the folder gets a link to the existing blob. The answer
        is the same as the answer of an upload (uploadResult).

        Args:
            args (dict): the parameters of the HTTP request (the query
                         string and the groups of the route) or the
                         arguments of the call
            conn (HttpServer.Connection): the client connection: the
                                          request body, the cookies and
                                          the answer
        Returns:
            dict: the link result: media row, path and the folder.
        """
        user, access = s.userAccess(conn)
        data = conn.bodyJson()
        name = str(data.get('name') or 'media')
        hash = str(data.get('hash') or '').strip()
        if not hash:
            raise HttpHandlerError("hash is absent")
        createDate = s.boolValue(data.get('createDateAlbum',
                                          data.get('createDateFolder')))
        if createDate:
            parentPath = s.parentForCreate(
                access, data.get('parentPath', data.get('path', '')))
            try:
                result = s.albums.linkDateMedia(
                    parentPath, hash, name, createdBy=user.id(),
                    albumName=data.get('albumName') or None)
            except FolderNotFound as e:
                raise HttpHandlerError(e, "notFound")
            except CodedError as e:
                raise HttpHandlerError(e, e.code())
            except (BlobHashError, BlobNotFound) as e:
                raise HttpHandlerError(e, "notFound")
            except (UploadError, PhotoError, AlbumError) as e:
                raise HttpHandlerError(e)
            folder = s.albums.albumByPath(result['path'])
            media = result['media']
            s.audit(user, s.uploadAction(media.get('kind')), folder.path(),
                    details={'hash': media.get('hash'),
                             'size': media.get('size'),
                             'name': media.get('name'),
                             'link': True},
                    superPrivate=s.isSuperPath(folder.path()))
            return s.uploadResult(media, folder, access,
                                  path=folder.path())
        path = s.albums.normalizePath(data.get('path', ''))
        if not path:
            raise HttpHandlerError("access denied", "accessDenied")
        folder = s.visibleFolder(access, path)
        if not access.canCreate(folder.path()):
            raise HttpHandlerError("access denied", "accessDenied")
        try:
            media = s.albums.linkMedia(folder.path(), hash, name,
                                       createdBy=user.id())
        except FolderNotFound as e:
            raise HttpHandlerError(e, "notFound")
        except CodedError as e:
            raise HttpHandlerError(e, e.code())
        except (BlobHashError, BlobNotFound) as e:
            raise HttpHandlerError(e, "notFound")
        except (UploadError, PhotoError, AlbumError) as e:
            raise HttpHandlerError(e)
        s.audit(user, s.uploadAction(media.get('kind')), folder.path(),
                details={'hash': media.get('hash'),
                         'size': media.get('size'),
                         'name': media.get('name'),
                         'link': True},
                superPrivate=s.isSuperPath(folder.path()))
        return s.uploadResult(media, folder, access)


    def photo(s, args, conn):
        """Returns the photo.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            HttpServer.FileResponse: the photo
        """
        try:
            user, access = s.userAccess(conn)
        except HttpHandlerError:
            # photos are displayed by <img>, browser can't show json error.
            # Send 404 instead of json body with 200 status.
            raise HttpHandlerError("Authorization required", "authErr")
        hash = str(args.get('hash', ''))
        s.visibleBlob(access, hash)
        # 21.5.5: the file is streamed, not read into memory
        return s.mediaResponse(hash, args)


    def photoAddress(s, args, conn):
        """The direct address of a blob: /photos/<hash>.<ext> (11.13).

        The address is the name of the blob itself (the sha256 of its
        content and the extension of the file), so it never changes and
        never expires; the answer is the file itself (a photo or a video,
        a video with Range) with the type of the file, so the browser
        opens it. No session is asked: the 256-bit hash is the secret of
        the link (the same rule as the public link of a folder). The
        extension in the address is cosmetic - the blob is found by the
        hash.

        Args:
            args (dict): the parameters of the HTTP request (the query
                         string and the groups of the route) or the
                         arguments of the call
            conn (HttpServer.Connection): the client connection: the
                                          request body, the cookies and
                                          the answer
        Returns:
            HttpServer.FileResponse: the blob file.
        """
        name = str(args.get('name') or '')
        hash = name.split('.')[0].strip().lower()
        blobs = s.albums.blobs
        blobName = blobs.blobNameByHash(hash) if hash else None
        if not blobName:
            raise HttpHandlerError("file is not found", "notFound")
        path = blobs.blobPath(blobName)
        if not path or not os.path.isfile(path):
            raise HttpHandlerError("file is not found", "notFound")
        # 12.11: a messenger that builds a link preview (Telegram, Viber,
        # WhatsApp) gets the HTML page with the Open Graph tags; a browser
        # and <img>, <video>, ?raw=1, ?download=1 get the file
        preview = getattr(s.pa, 'preview', None)
        if preview is not None and preview.wantsPage(conn, args):
            return preview.blobPage(hash, blobName, conn)
        kind = blobs.kindOfBlob(blobName)
        size = str(args.get('size') or '').strip()
        if size in ('thumb', 'preview'):
            # 11.18: the small image of a photo without a session: the
            # og:image of a link preview points here (Telegram does not
            # take a multi-megabyte original for a photo preview). The
            # hash is the secret of the address, as for /photos/...
            # itself; priority=True - a one-shot robot waits for the
            # image instead of getting the placeholder
            return s.mediaSizeResponse(hash, kind, size, True)
        return FileResponse(
            path, s.blobMime(path, kind),
            cacheControl='public, max-age=31536000, immutable')

    def posterAddress(s, args, conn):
        """The poster of a video without a session (12.11).

        GET /posters/<hash>.jpg: the picture of the video for the
        og:image of a link preview (Telegram, Viber, WhatsApp fetch the
        image themselves, without the cookies of a session). Like the
        direct address of a blob, the 256-bit hash is the secret of the
        link.

        Args:
            args (dict): the parameters of the HTTP request (the query
                         string and the groups of the route) or the
                         arguments of the call
            conn (HttpServer.Connection): the client connection: the
                                          request body, the cookies and
                                          the answer
        Returns:
            HttpServer.FileResponse: the poster of the video.
        """
        name = str(args.get('name') or '')
        hash = name.split('.')[0].strip().lower()
        blobs = s.albums.blobs
        if not hash or not AlbumsBlobs.HASH_RE.match(hash):
            raise HttpHandlerError("poster is not found", "notFound")
        blobName = blobs.blobNameByHash(hash)
        if not blobName or blobs.kindOfBlob(blobName) != 'video':
            raise HttpHandlerError("poster is not found", "notFound")
        path = blobs.posterPath(hash)
        if not os.path.isfile(path):
            try:
                blobs.ensurePoster(hash)
            except Exception as e:
                s.pa.log.err("poster error for %s: %s" % (hash, e))
            path = blobs.posterPath(hash)
        if not os.path.isfile(path):
            raise HttpHandlerError("poster is not found", "notFound")
        return FileResponse(path, 'image/jpeg',
                            cacheControl='public, max-age=86400')

    # ----- media: photos and videos (10.8, 15.2) -----

    def mediaInfo(s, args, conn):
        """Returns the media info.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            dict: the media info
        """
        # 5.11: the whole metadata of one photo or video file
        # for the info panel: the "exif" or the "video" block
        user, access = s.userAccess(conn)
        hash = s.visibleMedia(access, args.get('hash'))
        return s.albums.mediaInfo(hash, access)


    def media(s, args, conn):
        """Returns the media.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            HttpServer.FileResponse: the media
        """
        try:
            user, access = s.userAccess(conn)
        except HttpHandlerError:
            raise HttpHandlerError("Authorization required", "authErr")
        hash = s.visibleMedia(access, args.get('hash'))
        return s.mediaResponse(hash, args)


    def poster(s, args, conn):
        """Returns the poster.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            HttpServer.FileResponse: the poster
        """
        try:
            user, access = s.userAccess(conn)
        except HttpHandlerError:
            raise HttpHandlerError("Authorization required", "authErr")
        hash = s.visibleMedia(access, args.get('hash'))
        blobs = s.albums.blobs
        path = blobs.posterPath(hash)
        if not os.path.isfile(path):
            try:
                if blobs.kindOfBlob(blobs.blobNameByHash(hash) or '') \
                        == 'video':
                    blobs.ensurePoster(hash)
            except Exception as e:
                s.pa.log.err("poster error for %s: %s" % (hash, e))
            path = blobs.posterPath(hash)
        if not os.path.isfile(path):
            raise HttpHandlerError("poster is not found", "notFound")
        return FileResponse(path, 'image/jpeg',
                            cacheControl='private, max-age=86400')


    def mediaDelete(s, args, conn):
        """Returns the media delete.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            dict: the media delete
        """
        # 13.2.4: full deletion of a video file: the blob, the poster,
        # metadata and every link; the administrator only
        user, access = s.userAccess(conn)
        s.adminOnly(user)
        hash = str(args.get('hash', ''))
        data = {}
        if int(getattr(conn, '_contentLength', 0) or 0) > 0:
            try:
                data = conn.bodyJson()
            except Exception:
                data = {}
        if not AlbumsBlobs.HASH_RE.match(hash):
            raise HttpHandlerError("file is not found", "notFound")
        if not s.albums.blobs.exists(hash):
            raise HttpHandlerError("file is not found", "notFound")
        confirm = s.boolValue(data.get('confirm')) or s.boolValue(
            args.get('confirm'))
        if not confirm:
            folders = s.albums.linkMap().get(hash, [])
            names = []
            for item in folders:
                if isinstance(item, dict):
                    name = item.get('path') or item.get('name') or ''
                else:
                    name = str(item)
                if name:
                    names.append(str(name))
            raise HttpHandlerError(
                "delete the file and all its links? folders: %d%s" % (
                    len(folders),
                    (': ' + ', '.join(names[:5])) if names else ''),
                "confirmRequired")
        try:
            result = s.albums.deleteMediaHash(hash)
        except PhotoNotFound as e:
            raise HttpHandlerError(e, "notFound")
        except CodedError as e:
            raise HttpHandlerError(e, e.code())
        except (PhotoError, AlbumError) as e:
            raise HttpHandlerError(e)
        s.audit(user, 'videoDelete', hash, details=result)
        return result


    def photoFolders(s, args, conn):
        """Returns the photo folders.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            list: the photo folders
        """
        user, access = s.userAccess(conn)
        hash = str(args.get('hash', ''))
        if not AlbumsBlobs.HASH_RE.match(hash):
            raise HttpHandlerError("photo is not found", "notFound")
        if not s.albums.blobs.exists(hash):
            raise HttpHandlerError("photo is not found", "notFound")
        if not access.blobVisible(hash):
            raise HttpHandlerError("photo is not found", "notFound")
        return {'folders': s.albums.photoFolders(hash, access)}


    def photoUpdate(s, args, conn):
        """Returns the photo update.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            dict: the photo update
        """
        user, access = s.userAccess(conn)
        data = conn.bodyJson()
        hash = s.visibleBlob(access, data.get('hash', ''))
        privacy = data['privacy'] if 'privacy' in data else None
        if privacy is not None and not access.canChangePrivacy():
            raise HttpHandlerError("access denied", "accessDenied")
        metaKeys = ('description', 'tags', 'origName')
        hasMeta = any(key in data for key in metaKeys)
        if hasMeta and not access.canEditPhotoMeta(hash):
            raise HttpHandlerError("access denied", "accessDenied")
        oldPrivacy = s.albums.blobs.meta(hash).get('privacy', 'public')
        try:
            meta = s.albums.updatePhotoMeta(
                hash,
                description=(data['description']
                             if 'description' in data else None),
                tags=data['tags'] if 'tags' in data else None,
                origName=data['origName'] if 'origName' in data else None,
                privacy=privacy)
        except PhotoNotFound as e:
            raise HttpHandlerError(e, "notFound")
        except PhotoError as e:
            raise HttpHandlerError(e)
        if hasMeta:
            details = {}
            for key in metaKeys:
                if key in data:
                    details[key] = data[key]
            s.audit(user, 'photoMeta', hash, details=details,
                    superPrivate=(oldPrivacy == 'superPrivate' or
                                  meta.get('privacy') == 'superPrivate'))
        if privacy is not None and meta.get('privacy') != oldPrivacy:
            s.audit(user, 'photoPrivacy', hash,
                    details={'old': oldPrivacy,
                             'new': meta.get('privacy')},
                    superPrivate=True)
        return {'hash': hash, 'photo': meta}


    def photoRotate(s, args, conn):
        """Turns the photo by 90 degrees (11.23, the card of the photo).

        POST /api/photo/rotate {"hash": "<64 hex>", "direction": "cw"|
        "ccw"} turns the picture of the blob, writes it as a new blob
        and moves every link of every folder onto it. The right is the
        same as for the description and the tags of the photo: the
        administrator or the author of the blob.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            dict: the new hash, the new blob name and the JSON row of the
                turned photo as the folder page gives it.
        """
        user, access = s.userAccess(conn)
        data = conn.bodyJson()
        hash = s.visibleBlob(access, data.get('hash', ''))
        if not access.canEditPhotoMeta(hash):
            raise HttpHandlerError("access denied", "accessDenied")
        oldPrivacy = s.albums.blobs.meta(hash).get('privacy', 'public')
        direction = str(data.get('direction') or 'cw').lower()
        try:
            result = s.albums.rotatePhoto(hash, direction)
        except PhotoNotFound as e:
            raise HttpHandlerError(e, "notFound")
        except PhotoError as e:
            raise HttpHandlerError(e)
        newHash = result['hash']
        s.audit(user, 'photoRotate', newHash,
                details={'from': hash, 'direction': direction,
                         'links': result.get('links', 0)},
                superPrivate=(oldPrivacy == 'superPrivate' or
                              result['meta'].get('privacy') ==
                              'superPrivate'))
        # 11.23: the card shows the turned photo at once: the row is the
        # same as a tile of the folder page
        rows = s.albums.photoFolders(newHash, access)
        return {'hash': newHash, 'blob': result['blob'],
                'from': hash, 'direction': direction,
                'photo': result['meta'],
                'folders': rows,
                'preview': '/api/media/%s?size=preview' % newHash,
                'thumb': '/api/media/%s?size=thumb' % newHash,
                'url': '/api/media/%s' % newHash,
                'blobUrl': '/photos/%s' % result['blob'],
                'width': result['meta'].get('width'),
                'height': result['meta'].get('height')}

    def photosTags(s, args, conn):
        """Returns the photos tags.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            dict: the photos tags
        """
        user, access = s.userAccess(conn)
        data = conn.bodyJson()
        hashes = [str(item) for item in (data.get('hashes') or [])]
        allowed = []
        for hash in hashes:
            if (not AlbumsBlobs.HASH_RE.match(hash) or
                    not s.albums.blobs.exists(hash)):
                continue
            if not access.blobVisible(hash):
                raise HttpHandlerError("photo is not found", "notFound")
            if not access.canEditPhotoMeta(hash):
                raise HttpHandlerError("access denied", "accessDenied")
            allowed.append(hash)
        try:
            rows = s.albums.setPhotosTags(allowed, data.get('tags', []))
        except PhotoError as e:
            raise HttpHandlerError(e)
        for hash in allowed:
            s.audit(user, 'photoMeta', hash,
                    details={'tags': data.get('tags', [])},
                    superPrivate=s.blobIsSuper(hash))
        return {'updated': len(rows)}


    def photoDelete(s, args, conn):
        """Returns the photo delete.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            dict: the photo delete
        """
        user, access = s.userAccess(conn)
        data = conn.bodyJson()
        folder = s.visibleFolder(access, data.get('path', ''))
        linkName = str(data.get('linkName', ''))
        blobName = folder.links.get(linkName)
        if blobName is None or not access.photoVisible(folder, linkName):
            raise HttpHandlerError("photo is not found", "notFound")
        hash = blobName.split('.')[0]
        if not access.canDeletePhoto(folder, hash):
            raise HttpHandlerError("access denied", "accessDenied")
        try:
            s.albums.deleteLink(folder.path(), linkName)
        except FolderNotFound as e:
            raise HttpHandlerError(e, "notFound")
        except PhotoNotFound as e:
            raise HttpHandlerError(e, "notFound")
        except PhotoError as e:
            raise HttpHandlerError(e)
        s.audit(user, 'photoDelete', folder.path(),
                details={'linkName': linkName, 'hash': hash},
                superPrivate=(s.isSuperPath(folder.path()) or
                              s.blobIsSuper(hash)))
        return {}


    def photosTransfer(s, args, conn, move):
        """Returns the photos transfer.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
            move (bool): True to remove the source links (a move), False to
                         keep them (a copy)
        Returns:
            dict: the photos transfer
        """
        user, access = s.userAccess(conn)
        data = conn.bodyJson()
        src = s.visibleFolder(access, data.get('path', ''))
        targetPath = data.get('targetPath', '')
        if not str(targetPath or '').strip():
            raise HttpHandlerError("folder is not found", "notFound")
        target = s.visibleFolder(access, targetPath)
        if not access.canCreate(target.path()):
            raise HttpHandlerError("access denied", "accessDenied")
        linkNames = [str(item) for item in (data.get('linkNames') or [])]
        if not linkNames:
            raise HttpHandlerError("no photos selected")
        for linkName in linkNames:
            if (linkName not in src.links or
                    not access.photoVisible(src, linkName)):
                raise HttpHandlerError("photo is not found", "notFound")
        superFlag = (s.isSuperPath(src.path()) or
                     s.isSuperPath(target.path()))
        if move:
            for linkName in linkNames:
                hash = src.links[linkName].split('.')[0]
                if s.blobIsSuper(hash):
                    superFlag = True
                if not access.canDeletePhoto(src, hash):
                    raise HttpHandlerError("access denied", "accessDenied")
        try:
            if move:
                result = s.albums.movePhotos(src.path(), target.path(),
                                             linkNames)
            else:
                result = s.albums.copyPhotos(src.path(), target.path(),
                                             linkNames)
        except FolderNotFound as e:
            raise HttpHandlerError(e, "notFound")
        except PhotoNotFound as e:
            raise HttpHandlerError(e, "notFound")
        except PhotoError as e:
            raise HttpHandlerError(e)
        action = 'photoMove' if move else 'photoCopy'
        details = {'path': src.path(), 'targetPath': target.path(),
                   'linkNames': linkNames, 'links': result.get('links', [])}
        s.audit(user, action, target.path(), details=details,
                superPrivate=superFlag)
        return result


    def photosCopy(s, args, conn):
        """Returns the photos copy.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            dict: the photos copy
        """
        return s.photosTransfer(args, conn, False)


    def photosMove(s, args, conn):
        """Returns the photos move.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            dict: the photos move
        """
        return s.photosTransfer(args, conn, True)


    # ----- search -----

    def search(s, args, conn):
        """Searches the object.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            dict: the search
        """
        user, access = s.userAccess(conn)
        query = args.get('q', '')
        tag = args.get('tag', '')
        try:
            limit = int(args.get('limit', 200))
            offset = int(args.get('offset', 0))
        except ValueError:
            raise HttpHandlerError("limit/offset must be integer")
        limit = max(1, min(limit, 1000))
        return s.albums.search(query, limit, offset, access=access, tag=tag)

    def tags(s, args, conn):
        """The existing tags with how often they are used (15.5).

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            dict: {'tags': [{'name': the tag as it is stored, 'count':
                how many albums and media carry it}, ...]} sorted by the
                tag text.
        """
        user, access = s.userAccess(conn)
        rows = s.albums.tagIndex(access=access)
        return {'tags': [{'name': row['name'], 'count': row['count']}
                         for row in rows]}


    # ----- status -----

    def status(s, args, conn):
        """Returns the status.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            dict: the status
        """
        user, access = s.userAccess(conn)
        return s.pa.status.state(access=access)


    def task(s, args, conn):
        """The light state of the blocking task for the maintenance window.

        GET /api/task answers at once; GET /api/task?wait=<seconds> is the
        long-poll of 21.4: the request is held until the state changes
        (a task started, its progress moved, the task ended, the client
        synchronization lock was armed or released) or the wait is over.
        The phone keeps one quiet request open instead of polling every
        1.5 s and still shows the window at once.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            dict: the task state: {maintenance, task, mine, canStop}
        """
        # 17.9: no locks and no disk reads for the polling route
        user = None
        try:
            user = s.userByConn(conn)
        except HttpHandlerError:
            user = None
        wait = args.get('wait', 0)
        return s.pa.status.waitTaskState(user, wait)


    def taskStop(s, args, conn):
        """Returns the task stop.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            dict: the task stop
        """
        # 17.9: stop the task by hand - only the one who started it
        user, access = s.userAccess(conn)
        state = s.pa.status.taskState(user)
        if not state.get('maintenance'):
            raise HttpHandlerError("no task is running", "busy")
        if not state.get('mine'):
            raise HttpHandlerError("access denied", "accessDenied")
        name = (state.get('task') or {}).get('name') or ''
        try:
            s.pa.status.cancelTask()
        except StatusBusy as e:
            raise HttpHandlerError(e, "busy")
        s.audit(user, 'taskStop', name)
        return s.pa.status.taskState(user)


    def statusActualize(s, args, conn):
        """Returns the status actualize.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            dict: the status actualize
        """
        # 5.1: the long tasks are the administrators' business only
        user, access = s.userAccess(conn)
        s.adminOnly(user)
        try:
            task = s.pa.status.startActualize(user=user)
        except StatusBusy as e:
            raise HttpHandlerError(e, "busy")
        return {'task': task, 'status': s.pa.status.state(
            access=access)}


    def statusWarningDelete(s, args, conn):
        """Deletes a bad file of a warning of the status page (17.10).

        The red cross next to the path of a warning of the actualization
        (a file that is not a photo or a video, a broken link, a conflict
        of metadata.json) deletes that file. Administrators only; the
        file must be inside albums/, the blobs, the archives and the
        cache are never touched. The warning about it goes away at once.

        Args:
            args (dict): the parameters of the HTTP request (the query
                         string and the groups of the route) or the
                         arguments of the call
            conn (HttpServer.Connection): the client connection: the
                                          request body, the cookies and
                                          the answer
        Returns:
            dict: path (the deleted file), text (the text of its warning)
                and removed (how many warnings were dropped).
        """
        user, access = s.userAccess(conn)
        s.adminOnly(user)
        data = conn.bodyJson()
        path = str(data.get('path') or '')
        try:
            result = s.albums.deleteWarningFile(path)
        except AlbumError as e:
            raise HttpHandlerError(e)
        s.audit(user, 'warningFileDelete', path,
                details={'text': result.get('text', '')})
        return result


    def actualizeRequest(s, args, conn):
        """Starts "Actualize" at the explicit request of the sync client.

        The client synchronization sends files into the storage over
        SSH and then asks the server here (13.9.2): the request carries
        the key of the storage in the X-Actualize-Key header (the
        client reads it from .cache/actualize.json over its SSH
        channel), so no session is needed and no stranger can close
        the site with an actualization.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            dict: the task of the actualization or the running task
                when the storage is busy already.
        """
        if not s.pa.externalChanges.checkKey(
                conn.headerOr(s.pa.externalChanges.HEADER, '')):
            raise HttpHandlerError("access denied", "accessDenied")
        try:
            task = s.pa.status.startActualize()
        except StatusBusy:
            # the storage is being actualized already: nothing to do
            return {'task': None, 'busy': True}
        return {'task': task, 'busy': False}


    def statusSync(s, args, conn):
        """Returns the status sync.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            dict: the status sync
        """
        user, access = s.userAccess(conn)
        s.adminOnly(user)
        # 13.10: the server chosen in the list of the "Status" page
        try:
            data = conn.bodyJson()
        except Exception:
            data = {}
        server = ''
        if isinstance(data, dict):
            server = str(data.get('server') or '').strip()
        try:
            task = s.pa.status.startSync(user=user, server=server or None)
        except StatusBusy as e:
            raise HttpHandlerError(e, "busy")
        except SyncError as e:
            info = s.pa.status.syncInfo()
            code = 'syncDisabled' if info.get('role') != 'client' \
                else 'syncNotConfigured'
            raise HttpHandlerError(e, code)
        return {'task': task, 'status': s.pa.status.state(
            access=s.accessFromConn(conn))}


    def statusRestore(s, args, conn):
        """Returns the status restore.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            dict: the status restore
        """
        user, access = s.userAccess(conn)
        s.adminOnly(user)
        try:
            task = s.pa.status.startRestore(user=user)
        except StatusBusy as e:
            raise HttpHandlerError(e, "busy")
        return {'task': task, 'status': s.pa.status.state(
            access=s.accessFromConn(conn))}


    def statusDeleteVideos(s, args, conn):
        """Deletes every video of the storage with all the links (29.12).

        POST /api/status/videos/delete: the administrator on the
        machine of the client role only. The client sends its videos to
        the server with the synchronization and keeps none of them; a
        server has nowhere to send its videos, so the operation is not
        there. The button of the status page asks the owner twice
        before it calls this.

        Args:
            args (dict): the parameters of the HTTP request (the query
                         string and the groups of the route) or the
                         arguments of the call
            conn (HttpServer.Connection): the client connection: the
                                          request body, the cookies and
                                          the answer
        Returns:
            dict: the started task and the state of the status page.
        Raises:
            HttpHandlerError: the machine is not a sync client
                (accessDenied) or another task is running (busy).
        """
        user, access = s.userAccess(conn)
        s.adminOnly(user)
        try:
            info = s.pa.status.syncInfo()
        except Exception:
            info = {}
        if info.get('role') != 'client':
            raise HttpHandlerError(
                "deleting all videos is the operation of the sync client: "
                "this machine is the server (sync.conf, \"role\")",
                "accessDenied")
        try:
            task = s.pa.status.startDeleteVideos(user=user)
        except StatusBusy as e:
            raise HttpHandlerError(e, "busy")
        s.audit(user, 'deleteAllVideos', 'videos')
        return {'task': task, 'status': s.pa.status.state(access=access)}

    def statusIntegrity(s, args, conn):
        """Returns the status integrity.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            dict: the status integrity
        """
        # 22.10.2: "Check archive" task - the administrator only
        user, access = s.userAccess(conn)
        s.adminOnly(user)
        try:
            task = s.pa.status.startIntegrity(user=user)
        except StatusBusy as e:
            raise HttpHandlerError(e, "busy")
        return {'task': task,
                'status': s.pa.status.state(access=access)}


    def statusVideoConvert(s, args, conn):
        """Starts or stops the task «Конвертация видео» (12.10).

        POST /api/status/videoconvert with {"action": "start"|"stop"}:
        the administrators' own, the feature is a server's one (todo6
        2.11) and needs ffmpeg. The start is the same whether the
        conversion has never run or was stopped by the user (the ✕ and
        the ▶ buttons of the status page).

        Args:
            args (dict): the parameters of the HTTP request (the query
                         string and the groups of the route) or the
                         arguments of the call
            conn (HttpServer.Connection): the client connection: the
                                          request body, the cookies and
                                          the answer
        Returns:
            dict: the task row and the state of the status page.
        """
        from Status import Status
        user, access = s.userAccess(conn)
        s.adminOnly(user)
        try:
            data = conn.bodyJson()
        except Exception:
            data = {}
        action = ''
        if isinstance(data, dict):
            action = str(data.get('action') or '').strip().lower()
        if action == 'stop':
            # 12.10: the task is a background one: taskState() does not
            # show it, the name of the running task does
            if s.pa.status.runningTaskName() != Status.VIDEOCONVERT_TASK:
                raise HttpHandlerError("video conversion is not running",
                                       "busy")
            try:
                s.pa.status.cancelTask()
            except StatusBusy as e:
                raise HttpHandlerError(e, "busy")
            s.audit(user, 'taskStop', Status.VIDEOCONVERT_TASK)
            return {'task': None,
                    'status': s.pa.status.state(access=access)}
        try:
            task = s.pa.status.startVideoConvert(user=user)
        except VideoConvertError as e:
            raise HttpHandlerError(str(e), "accessDenied")
        except StatusBusy as e:
            raise HttpHandlerError(e, "busy")
        return {'task': task, 'status': s.pa.status.state(access=access)}

    def videoConvertState(s, args, conn):
        """What the video viewer shows about one video (12.10, 2.9).

        GET /api/videoconvert/state?hash=<hash>: while a video cannot be
        played and the conversion runs, the viewer writes «Идёт
        конвертация: N% (файл 3 из 12)» over the error message. The
        request is made once when the error is shown: no timer runs on
        the pages that are not «Статус» (todo6 2.7).

        Args:
            args (dict): the parameters of the HTTP request (the query
                         string and the groups of the route) or the
                         arguments of the call
            conn (HttpServer.Connection): the client connection: the
                                          request body, the cookies and
                                          the answer
        Returns:
            dict: hash, mode, state, percent, fileIndex, filesTotal,
                filePercent and the line for the viewer.
        """
        hash = str(args.get('hash') or '')
        convert = s.pa.albums.videoConvert()
        if not hash or not convert.enabled():
            return {'hash': hash, 'state': 'none', 'mode': '', 'percent': 0,
                    'fileIndex': 0, 'filesTotal': 0, 'filePercent': 0,
                    'text': ''}
        state = convert.conversionState(hash)
        state['text'] = s.videoConvertText(state)
        return state

    def videoConvertText(s, state):
        """The line of the video viewer about the conversion (2.9).

        Args:
            state (dict): the answer of Albums.VideoConvert.
                conversionState().
        Returns:
            str: the Russian line for the viewer: «Идёт конвертация:
            37% (файл 3 из 12)», «Конвертация в очереди», «Видео
            сконвертировано — перезагрузите страницу» or ''.
        """
        if not state or state.get('state') in (None, 'none', ''):
            return ''
        if state.get('state') == 'running':
            line = 'Идёт конвертация: %d%%' % int(state.get('percent') or 0)
            if state.get('filesTotal'):
                line += ' (файл %d из %d, этот файл — %d%%)' % (
                    int(state.get('fileIndex') or 0),
                    int(state.get('filesTotal') or 0),
                    int(state.get('filePercent') or 0))
            return line
        if state.get('state') == 'waiting':
            return 'Конвертация в очереди (запущена)'
        if state.get('state') == 'done':
            return 'Видео сконвертировано — перезагрузите страницу'
        if state.get('state') == 'error':
            return 'Конвертация не удалась: %s' % (state.get('text') or '')
        return ''

    # ----- archives (14, 15.2) -----

    def archivesList(s, args, conn):
        """Returns the archives list.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            list: the archives list
        """
        user, access = s.userAccess(conn)
        archives = s.pa.status.archives
        archives.cleanExpired()
        return {'archives': archives.list(access)}


    def archiveCreate(s, args, conn):
        """Returns the archive create.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            dict: the archive create
        """
        user, access = s.userAccess(conn)
        data = conn.bodyJson()
        kind = str(data.get('kind') or 'photos')
        path = s.albums.normalizePath(data.get('path', ''))
        subfolders = s.boolValue(data.get('subfolders'), True)
        if path:
            folder = s.visibleFolder(access, path)
            path = folder.path()
        try:
            state = s.pa.status.archives.create(
                kind, path, subfolders, user=user, access=access)
        except ArchiveNotFound as e:
            raise HttpHandlerError(e, "notFound")
        except CodedError as e:
            raise HttpHandlerError(e, e.code())
        except (FolderNotFound, PhotoNotFound):
            raise HttpHandlerError("folder is not found", "notFound")
        except (ArchiveError, AlbumError) as e:
            raise HttpHandlerError(e)
        s.audit(user, 'archiveCreate', path,
                details={'archiveId': state.get('id'),
                         'kind': kind, 'subfolders': subfolders,
                         'size': state.get('bytesTotal'),
                         'name': state.get('name')},
                superPrivate=s.isSuperPath(path))
        return {'id': state.get('id'), 'state': state.get('state'),
                'name': state.get('name'),
                'fileName': state.get('fileName'),
                'archive': state}


    def archiveState(s, args, conn):
        """Returns the archive state.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            dict: the archive state
        """
        user, access = s.userAccess(conn)
        archives = s.pa.status.archives
        id = str(args.get('id', ''))
        try:
            state = archives.get(id)
        except ArchiveNotFound as e:
            raise HttpHandlerError(e, "notFound")
        # 21.1.3: someone else's archive is reported as 404
        if not access.isAdmin() and state.get('userId') != user.id():
            raise HttpHandlerError("archive is not found", "notFound")
        return state


    def archiveDelete(s, args, conn):
        """Returns the archive delete.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            dict: the archive delete
        """
        user, access = s.userAccess(conn)
        state = s.archiveState(args, conn)
        id = state.get('id')
        try:
            s.pa.status.archives.delete(id, user=user,
                                        isAdmin=access.isAdmin())
        except ArchiveNotFound as e:
            raise HttpHandlerError(e, "notFound")
        except CodedError as e:
            raise HttpHandlerError(e, e.code())
        s.audit(user, 'archiveDelete', id,
                details={'name': state.get('name'),
                         'kind': state.get('kind')})
        return {}


    def archiveDownload(s, args, conn):
        """Returns the archive download.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            HttpServer.FileResponse: the archive download
        """
        try:
            user, access = s.userAccess(conn)
        except HttpHandlerError:
            raise HttpHandlerError("Authorization required", "authErr")
        state = s.archiveState(args, conn)
        archives = s.pa.status.archives
        if state.get('state') != 'ready':
            raise HttpHandlerError("archive is not ready yet", "notFound")
        path = archives.zipPath(state.get('id'))
        if not os.path.isfile(path):
            raise HttpHandlerError("archive is not found", "notFound")
        s.audit(user, 'archiveDownload', state.get('id'),
                details={'name': state.get('name')})
        return FileResponse(path, 'application/zip',
                            downloadName=(state.get('fileName') or
                                          state.get('name')))


    # ----- shares (13.4, 15.2) -----

    def sharesList(s, args, conn):
        """Returns the shares list.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            list: the shares list
        """
        user, access = s.userAccess(conn)
        return {'shares': s.albums.sharesList(access)}


    def shareClose(s, args, conn):
        """Shares the close.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            conn (HttpServer.Connection): the client connection: the request
                                          body, the cookies and the answer
        Returns:
            dict: the share close
        """
        # 13.4.2: close a share by the admin or by its author
        user, access = s.userAccess(conn)
        data = conn.bodyJson()
        path = s.albums.normalizePath(data.get('path', ''))
        try:
            folder = s.albums.albumByPath(path)
        except FolderNotFound:
            raise HttpHandlerError("folder is not found", "notFound")
        if not access.isAdmin() and folder.shareCreatedBy() != user.id():
            raise HttpHandlerError("folder is not found", "notFound")
        token = s.closeShare(folder, user, access)
        return {'shareToken': None, 'path': folder.path(),
                'closed': bool(token)}



    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())
