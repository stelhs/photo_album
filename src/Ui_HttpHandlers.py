import os
from HttpServer import *
from Exceptions import *
from Albums_Blobs import AlbumsBlobs


class UiHttpHandlers():
    def __init__(s, ui):
        s.ui = ui
        s.pa = ui.pa
        s.users = s.pa.users
        s.albums = s.pa.albums
        s.conf = s.pa.conf
        s.httpServer = ui.httpServer

        s.httpServer.setReqHandler("GET", "/api/setup", s.setup)
        s.httpServer.setReqHandler("POST", "/api/login", s.login)
        s.httpServer.setReqHandler("GET", "/api/logout", s.logout)
        s.httpServer.setReqHandler("GET", "/api/user", s.user)

        s.httpServer.setReqHandler("GET", "/api/folders", s.foldersList)
        s.httpServer.setReqHandler("GET", "/api/folder", s.folder)
        s.httpServer.setReqHandler("POST", "/api/folder", s.folderCreate)
        s.httpServer.setReqHandler("POST", "/api/folder/update", s.folderUpdate)
        s.httpServer.setReqHandler("POST", "/api/folder/delete", s.folderDelete)
        s.httpServer.setReqHandler("POST", "/api/folder/date", s.folderDate)
        s.httpServer.setReqHandler("POST", "/api/folder/share", s.folderShare)

        s.httpServer.setReqHandler("POST", "/api/folder/photo", s.photoUpload,
                                   errLog=True)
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
        s.httpServer.setReqHandler("POST", "/api/photos/tags", s.photosTags)

        s.httpServer.setReqHandler("GET", "/api/search", s.search)

        s.httpServer.setReqHandler("GET", "/api/status", s.status)
        s.httpServer.setReqHandler("POST", "/api/status/actualize",
                                   s.statusActualize)
        s.httpServer.setReqHandler("POST", "/api/status/sync", s.statusSync)
        s.httpServer.setReqHandler("POST", "/api/status/restore",
                                   s.statusRestore)


    def userByConn(s, conn):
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


    def setup(s, args, conn):
        setup = {}
        files = []
        tplDir = "%s/tpl" % s.conf.photoalbum['web_www']
        try:
            for item in os.listdir(tplDir):
                itemPath = os.path.join(tplDir, item)
                if os.path.isfile(itemPath):
                    files.append(item)
        except FileNotFoundError:
            raise HttpHandlerError("directory %s not found" % tplDir)
        except PermissionError:
            raise HttpHandlerError("directory %s permission denied" % tplDir)

        templates = {}
        for fileName in files:
            templates[fileName] = fileGetContent("%s/%s" % (tplDir, fileName))
        setup['templates'] = templates
        return setup


    def login(s, args, conn):
        try:
            authData = conn.bodyJson()
            login = authData['login']
            password = authData['password']
            user = s.users.userByLoginAndPassword(login, password)
            if not user.isEnabled():
                raise HttpHandlerError("User locked", "userCredentialsErr")
            authCode = s.users.randomAuthCode()
            user.setAuthCode(authCode)
            conn.setCookie("authCode", authCode)
            return {'userInfo': user.publicInfo()}
        except KeyError as e:
            raise HttpHandlerError("field %s is absent" % e)
        except UserNotRegistredError as e:
            raise HttpHandlerError(e, "userCredentialsErr")


    def logout(s, args, conn):
        user = s.userByConn(conn)
        user.clearAuthCode()
        conn.removeCookie("authCode")


    def user(s, args, conn):
        user = s.userByConn(conn)
        return {"userInfo": user.publicInfo()}


    # ----- folders -----

    def foldersList(s, args, conn):
        user = s.userByConn(conn)
        return {'folders': s.albums.foldersList()}


    def folder(s, args, conn):
        user = s.userByConn(conn)
        path = s.albums.normalizePath(args.get('path', ''))
        if not path:
            folders = [s.albums.folderBrief(folder)
                       for folder in s.albums.rootFolders()]
            return {'folder': {'path': '', 'parentPath': None,
                               'name': 'Все папки',
                               'displayPath': '/', 'description': '',
                               'tags': [],
                               'shareToken': None, 'photoCount': 0,
                               'childCount': len(folders), 'folders': folders,
                               'photos': []}}
        try:
            folder = s.albums.folderByPath(path)
        except FolderNotFound as e:
            raise HttpHandlerError(e, "notFound")
        return {'folder': s.albums.folderDict(folder)}


    def folderCreate(s, args, conn):
        user = s.userByConn(conn)
        data = conn.bodyJson()
        try:
            folder = s.albums.createFolder(data.get('parentPath', ''),
                                           data.get('name', ''),
                                           data.get('description', ''),
                                           data.get('tags', []))
        except FolderNotFound as e:
            raise HttpHandlerError(e, "notFound")
        except AlbumError as e:
            raise HttpHandlerError(e)
        return {'folder': s.albums.folderBrief(folder),
                'path': folder.path()}


    def folderUpdate(s, args, conn):
        user = s.userByConn(conn)
        data = conn.bodyJson()
        path = data.get('path', args.get('path', ''))
        name = data['name'] if 'name' in data else None
        description = data['description'] if 'description' in data else None
        tags = data['tags'] if 'tags' in data else None
        parentPath = data.get('parentPath') if 'parentPath' in data else None
        try:
            folder = s.albums.folderByPath(path)
            oldPath = folder.path()
            folder = s.albums.updateFolder(path, name=name,
                                           description=description,
                                           tags=tags,
                                           parentPath=parentPath)
        except FolderNotFound as e:
            raise HttpHandlerError(e, "notFound")
        except AlbumError as e:
            raise HttpHandlerError(e)
        return {'folder': s.albums.folderDict(folder),
                'path': folder.path(),
                'moved': folder.path() != oldPath}


    def folderDelete(s, args, conn):
        user = s.userByConn(conn)
        data = conn.bodyJson()
        try:
            s.albums.deleteFolder(data.get('path', ''))
        except FolderNotFound as e:
            raise HttpHandlerError(e, "notFound")
        except AlbumError as e:
            raise HttpHandlerError(e)
        return {}


    def folderDate(s, args, conn):
        user = s.userByConn(conn)
        try:
            folder = s.albums.createDateFolder()
        except AlbumError as e:
            raise HttpHandlerError(e)
        return {'folder': s.albums.folderBrief(folder),
                'path': folder.path()}


    def folderShare(s, args, conn):
        user = s.userByConn(conn)
        data = conn.bodyJson()
        enable = bool(data.get('enable', True))
        path = data.get('path', '')
        try:
            if enable:
                token = s.albums.shareEnable(path)
            else:
                s.albums.shareDisable(path)
                token = None
        except FolderNotFound as e:
            raise HttpHandlerError(e, "notFound")
        return {'shareToken': token,
                'link': ('/s/%s' % token) if token else None}


    # ----- photos -----

    def photoUpload(s, args, conn):
        user = s.userByConn(conn)
        path = args.get('path', '')
        name = args.get('name', 'photo.jpg')
        try:
            mime = conn.header('Content-Type').split(';')[0].strip()
        except HttpConnectionHeaderError:
            mime = ''
        if not mime or mime == 'application/json':
            mime = 'application/octet-stream'
        try:
            photo = s.albums.uploadPhoto(path, name, conn.bodyBytes(), mime)
        except FolderNotFound as e:
            raise HttpHandlerError(e, "notFound")
        except UploadError as e:
            raise HttpHandlerError(e)
        except PhotoError as e:
            raise HttpHandlerError(e)
        except Exception as e:
            s.pa.log.err("photo upload error: %s" % e)
            raise HttpHandlerError("can't save photo: %s" % e)
        return {'photo': photo}


    def photo(s, args, conn):
        try:
            user = s.userByConn(conn)
        except HttpHandlerError:
            # photos are displayed by <img>, browser can't show json error.
            # Send 404 instead of json body with 200 status.
            raise HttpHandlerError("Authorization required", "authErr")
        hash = str(args.get('hash', ''))
        if not AlbumsBlobs.HASH_RE.match(hash):
            raise HttpHandlerError("photo is not found", "notFound")
        path = None
        mime = None
        if args.get('size') == 'thumb' and s.albums.blobs.ensureThumb(hash):
            path = s.albums.blobs.thumbPath(hash)
            mime = 'image/jpeg'
        else:
            path = s.albums.blobs.blobPathByHash(hash)
            if path:
                ext = os.path.splitext(path)[1].lstrip('.')
                mime = (s.albums.blobs.meta(hash).get('mime') or
                        s.albums.blobs.mimeByExt(ext))
        if not path:
            raise HttpHandlerError("photo is not found", "notFound")
        try:
            data = fileGetBinary(path)
        except FileError as e:
            raise HttpHandlerError(e, "notFound")
        return Response(data, mime)


    def photoFolders(s, args, conn):
        user = s.userByConn(conn)
        hash = str(args.get('hash', ''))
        if not AlbumsBlobs.HASH_RE.match(hash):
            raise HttpHandlerError("photo is not found", "notFound")
        return {'folders': s.albums.photoFolders(hash)}


    def photoUpdate(s, args, conn):
        user = s.userByConn(conn)
        data = conn.bodyJson()
        hash = data.get('hash', '')
        try:
            meta = s.albums.updatePhotoMeta(
                hash,
                description=(data['description']
                             if 'description' in data else None),
                tags=data['tags'] if 'tags' in data else None,
                origName=data['origName'] if 'origName' in data else None)
        except PhotoNotFound as e:
            raise HttpHandlerError(e, "notFound")
        except PhotoError as e:
            raise HttpHandlerError(e)
        return {'hash': hash, 'photo': meta}


    def photosTags(s, args, conn):
        user = s.userByConn(conn)
        data = conn.bodyJson()
        try:
            rows = s.albums.setPhotosTags(data.get('hashes', []),
                                          data.get('tags', []))
        except PhotoError as e:
            raise HttpHandlerError(e)
        return {'updated': len(rows)}


    def photoDelete(s, args, conn):
        user = s.userByConn(conn)
        data = conn.bodyJson()
        try:
            s.albums.deleteLink(data.get('path', ''), data.get('linkName', ''))
        except FolderNotFound as e:
            raise HttpHandlerError(e, "notFound")
        except PhotoNotFound as e:
            raise HttpHandlerError(e, "notFound")
        except PhotoError as e:
            raise HttpHandlerError(e)
        return {}


    def photosCopy(s, args, conn):
        user = s.userByConn(conn)
        data = conn.bodyJson()
        try:
            result = s.albums.copyPhotos(data.get('path', ''),
                                         data.get('targetPath', ''),
                                         data.get('linkNames', []))
        except FolderNotFound as e:
            raise HttpHandlerError(e, "notFound")
        except PhotoNotFound as e:
            raise HttpHandlerError(e, "notFound")
        except PhotoError as e:
            raise HttpHandlerError(e)
        return result


    def photosMove(s, args, conn):
        user = s.userByConn(conn)
        data = conn.bodyJson()
        try:
            result = s.albums.movePhotos(data.get('path', ''),
                                         data.get('targetPath', ''),
                                         data.get('linkNames', []))
        except FolderNotFound as e:
            raise HttpHandlerError(e, "notFound")
        except PhotoNotFound as e:
            raise HttpHandlerError(e, "notFound")
        except PhotoError as e:
            raise HttpHandlerError(e)
        return result


    # ----- search -----

    def search(s, args, conn):
        user = s.userByConn(conn)
        query = args.get('q', '')
        try:
            limit = int(args.get('limit', 200))
            offset = int(args.get('offset', 0))
        except ValueError:
            raise HttpHandlerError("limit/offset must be integer")
        limit = max(1, min(limit, 1000))
        return s.albums.search(query, limit, offset)


    # ----- status -----

    def status(s, args, conn):
        user = s.userByConn(conn)
        return s.pa.status.state()


    def statusActualize(s, args, conn):
        user = s.userByConn(conn)
        try:
            task = s.pa.status.startActualize()
        except StatusBusy as e:
            raise HttpHandlerError(e, "busy")
        return {'task': task, 'status': s.pa.status.state()}


    def statusSync(s, args, conn):
        user = s.userByConn(conn)
        try:
            task = s.pa.status.startSync()
        except StatusBusy as e:
            raise HttpHandlerError(e, "busy")
        return {'task': task, 'status': s.pa.status.state()}


    def statusRestore(s, args, conn):
        user = s.userByConn(conn)
        try:
            task = s.pa.status.startRestore()
        except StatusBusy as e:
            raise HttpHandlerError(e, "busy")
        return {'task': task, 'status': s.pa.status.state()}
