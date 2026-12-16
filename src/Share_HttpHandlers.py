from HttpServer import *
from Exceptions import *


class ShareHttpHandlers():
    # Public access by share link. No authorization required: access is
    # granted by unguessable shareToken of album.
    def __init__(s, ui):
        s.ui = ui
        s.pa = ui.pa
        s.albums = s.pa.albums
        s.conf = s.pa.conf
        s.httpServer = ui.httpServer

        s.httpServer.setReqHandler("GET", "/s/{shareToken}", s.sharePage, retJson=False)
        s.httpServer.setReqHandler("GET", "/api/share/{shareToken}", s.albumGet)
        s.httpServer.setReqHandler("GET", "/api/share/{shareToken}/photo/{photoId}",
                                   s.photoGet, retJson=False)


    def sharePage(s, args, conn):
        shareFile = "%s/share.html" % s.conf.photoalbum['web_www']
        try:
            content = fileGetBinary(shareFile)
        except FileError as e:
            raise HttpHandlerError("share page is not found: %s" % e)
        return Response(content, "text/html; charset=utf-8")


    def albumByToken(s, token):
        try:
            return s.albums.albumByShareToken(token)
        except AlbumNotFound:
            raise HttpHandlerError("album is not found", "notFound")


    def albumGet(s, args, conn):
        album = s.albumByToken(args['shareToken'])
        token = album.shareToken()
        data = album.publicDict(photos=False, shareToken=token)
        data['photos'] = [album.photoDict(p, token) for p in reversed(album.photos)]
        return {'album': data}


    def photoGet(s, args, conn):
        album = s.albumByToken(args['shareToken'])
        try:
            photo = album.photoById(args['photoId'])
        except PhotoNotFound as e:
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
        return Response(data, mime)
