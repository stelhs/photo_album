import os
from HttpServer import *
from Exceptions import *
from Albums_Blobs import AlbumsBlobs


class UiShareHandlers():
    # Public access by share link. No authorization required: access is
    # granted by unguessable shareToken of folder metadata.json.
    def __init__(s, ui):
        s.ui = ui
        s.pa = ui.pa
        s.albums = s.pa.albums
        s.conf = s.pa.conf
        s.httpServer = ui.httpServer

        s.httpServer.setReqHandler("GET", "/s/{shareToken}", s.sharePage,
                                   retJson=False)
        s.httpServer.setReqHandler("GET", "/api/share/{shareToken}", s.folder)
        s.httpServer.setReqHandler(
            "GET", "/api/share/{shareToken}/photo/{hash}", s.photo,
            retJson=False)


    def sharePage(s, args, conn):
        shareFile = "%s/share.html" % s.conf.photoalbum['web_www']
        try:
            content = fileGetBinary(shareFile)
        except FileError as e:
            raise HttpHandlerError("share page is not found: %s" % e)
        return Response(content, "text/html; charset=utf-8")


    def folderByToken(s, token):
        try:
            return s.albums.folderByShareToken(token)
        except FolderNotFound:
            raise HttpHandlerError("folder is not found", "notFound")


    def folder(s, args, conn):
        folder = s.folderByToken(args['shareToken'])
        return {'folder': s.albums.publicFolderDict(folder)}


    def photo(s, args, conn):
        folder = s.folderByToken(args['shareToken'])
        hash = str(args.get('hash', ''))
        if not AlbumsBlobs.HASH_RE.match(hash):
            raise HttpHandlerError("photo is not found", "notFound")
        # Only photos linked in this shared folder are available
        if not any(blobName.split('.')[0] == hash
                   for blobName in folder.links.values()):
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
