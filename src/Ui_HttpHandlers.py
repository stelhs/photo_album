import os
from HttpServer import *
from Exceptions import *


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

        s.httpServer.setReqHandler("GET", "/api/albums", s.albumsList)
        s.httpServer.setReqHandler("GET", "/api/search", s.search)
        s.httpServer.setReqHandler("POST", "/api/album", s.albumCreate)
        s.httpServer.setReqHandler("GET", "/api/album/{albumId}", s.albumGet)
        s.httpServer.setReqHandler("POST", "/api/album/{albumId}", s.albumUpdate)
        s.httpServer.setReqHandler("DELETE", "/api/album/{albumId}", s.albumDelete)

        s.httpServer.setReqHandler("POST", "/api/album/{albumId}/photo", s.photoUpload,
                                   errLog=True)
        s.httpServer.setReqHandler("GET", "/api/album/{albumId}/photo/{photoId}",
                                   s.photoGet, retJson=False)
        s.httpServer.setReqHandler("POST", "/api/album/{albumId}/photo/{photoId}",
                                   s.photoUpdate)
        s.httpServer.setReqHandler("DELETE", "/api/album/{albumId}/photo/{photoId}",
                                   s.photoDelete)

        s.httpServer.setReqHandler("POST", "/api/album/{albumId}/share", s.albumShare)


    def userByConn(s, conn):
        try:
            authCode = conn.cookie("authCode")
            user = s.users.userByAuthCode(authCode)
            user.touch()
            return user
        except HttpConnectionCookieError:
            raise HttpHandlerError("User authCode not found in cookies", "authErr")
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


    def albumsList(s, args, conn):
        user = s.userByConn(conn)
        query = args.get('q', '')
        try:
            limit = int(args.get('limit', 200))
            offset = int(args.get('offset', 0))
        except ValueError:
            raise HttpHandlerError("limit/offset must be integer")
        limit = max(1, min(limit, 1000))
        albums, total = s.albums.search(query, limit, offset)
        return {'albums': [a.publicDict(photos=False) for a in albums],
                'total': total,
                'query': query}


    def search(s, args, conn):
        user = s.userByConn(conn)
        query = args.get('q', '')
        try:
            limit = int(args.get('limit', 200))
            offset = int(args.get('offset', 0))
        except ValueError:
            raise HttpHandlerError("limit/offset must be integer")
        limit = max(1, min(limit, 1000))
        albums, albumsTotal = s.albums.search(query, limit, offset)
        photos, photosTotal = s.albums.searchPhotos(query, limit, offset)
        photoRows = []
        for album, photo in photos:
            row = album.photoDict(photo)
            row['albumId'] = album.id()
            row['albumTitle'] = album.title()
            photoRows.append(row)
        return {'albums': [a.publicDict(photos=False) for a in albums],
                'photos': photoRows,
                'total': albumsTotal + photosTotal,
                'albumsTotal': albumsTotal,
                'photosTotal': photosTotal,
                'query': query}


    def albumCreate(s, args, conn):
        user = s.userByConn(conn)
        data = conn.bodyJson()
        title = data.get('title', '')
        try:
            album = s.albums.create(title,
                                    data.get('description', ''),
                                    data.get('tags', ''))
        except AlbumAlreadyExisted as e:
            raise HttpHandlerError(e, "albumAlreadyExisted")
        except AlbumError as e:
            raise HttpHandlerError(e)
        return {'album': album.publicDict(photos=True)}


    def albumGet(s, args, conn):
        user = s.userByConn(conn)
        try:
            album = s.albums.albumById(args['albumId'])
        except AlbumNotFound as e:
            raise HttpHandlerError(e, "notFound")
        return {'album': album.publicDict(photos=True)}


    def albumUpdate(s, args, conn):
        user = s.userByConn(conn)
        try:
            album = s.albums.albumById(args['albumId'])
        except AlbumNotFound as e:
            raise HttpHandlerError(e, "notFound")
        data = conn.bodyJson()
        try:
            album.setMeta(data.get('title'), data.get('description'),
                          data.get('tags'))
        except AlbumError as e:
            raise HttpHandlerError(e)
        s.albums.touchIndex(album)
        return {'album': album.publicDict(photos=True)}


    def albumDelete(s, args, conn):
        user = s.userByConn(conn)
        try:
            s.albums.delete(args['albumId'])
        except AlbumNotFound as e:
            raise HttpHandlerError(e, "notFound")
        return {}


    def photoUpload(s, args, conn):
        user = s.userByConn(conn)
        try:
            album = s.albums.albumById(args['albumId'])
        except AlbumNotFound as e:
            raise HttpHandlerError(e, "notFound")

        name = args.get('name', 'photo.jpg')
        try:
            mime = conn.header('Content-Type').split(';')[0].strip()
        except HttpConnectionHeaderError:
            mime = ''
        if not mime or mime == 'application/json':
            mime = 'application/octet-stream'
        try:
            photo = album.photoAdd(name, conn.bodyBytes(), mime)
        except UploadError as e:
            raise HttpHandlerError(e)
        except Exception as e:
            s.pa.log.err("photo upload error: %s" % e)
            raise HttpHandlerError("can't save photo: %s" % e)
        return {'photo': album.photoDict(photo)}


    def photoGet(s, args, conn):
        try:
            user = s.userByConn(conn)
        except HttpHandlerError:
            # photos are displayed by <img>, browser can't show json error.
            # Send 404 instead of json body with 200 status.
            raise HttpHandlerError("Authorization required", "authErr")
        try:
            album = s.albums.albumById(args['albumId'])
            photo = album.photoById(args['photoId'])
        except (AlbumNotFound, PhotoNotFound) as e:
            raise HttpHandlerError(e, "notFound")

        if args.get('size') == 'thumb' and album.thumbEnsure(photo):
            path = photo.thumbPath()
            mime = 'image/jpeg'
        else:
            path = photo.filePath()
            mime = photo.mime()

        try:
            data = fileGetBinary(path)
        except FileError as e:
            raise HttpHandlerError(e, "notFound")
        return Response(data, mime, headers=None)


    def photoUpdate(s, args, conn):
        user = s.userByConn(conn)
        try:
            album = s.albums.albumById(args['albumId'])
        except AlbumNotFound as e:
            raise HttpHandlerError(e, "notFound")
        data = conn.bodyJson()
        try:
            photo = album.photoSetMeta(args['photoId'],
                                       data.get('description', ''))
        except PhotoNotFound as e:
            raise HttpHandlerError(e, "notFound")
        s.albums.touchIndex(album)
        return {'photo': album.photoDict(photo)}


    def photoDelete(s, args, conn):
        user = s.userByConn(conn)
        try:
            album = s.albums.albumById(args['albumId'])
            album.photoDelete(args['photoId'])
        except AlbumNotFound as e:
            raise HttpHandlerError(e, "notFound")
        except PhotoNotFound as e:
            raise HttpHandlerError(e, "notFound")
        return {}


    def albumShare(s, args, conn):
        user = s.userByConn(conn)
        try:
            album = s.albums.albumById(args['albumId'])
        except AlbumNotFound as e:
            raise HttpHandlerError(e, "notFound")
        data = conn.bodyJson()
        enable = bool(data.get('enable', True))
        if enable:
            token = album.shareEnable()
        else:
            album.shareDisable()
            token = None
        return {'shareToken': token,
                'link': ('/s/%s' % token) if token else None}
