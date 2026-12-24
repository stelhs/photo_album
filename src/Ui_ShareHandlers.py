import os
import time
from HttpServer import *
from Exceptions import *
from Albums_Blobs import AlbumsBlobs


class UiShareHandlers():
    # Public access by share link. No authorization required: access is
    # granted by unguessable shareToken of folder metadata.json. Share
    # link shows the shared folder and its subfolders (see 20.3-20.5).
    # Every wrong token is answered with a growing delay (21.6.2).
    MAX_DELAY = 2.0

    def __init__(s, ui):
        s.ui = ui
        s.pa = ui.pa
        s.albums = s.pa.albums
        s.conf = s.pa.conf
        s.httpServer = ui.httpServer
        s.fails = {}

        s.httpServer.setReqHandler("GET", "/s/{shareToken}", s.sharePage,
                                   retJson=False)
        s.httpServer.setReqHandler("GET", "/s/{shareToken}/{relPath:any}",
                                   s.sharePage, retJson=False)
        s.httpServer.setReqHandler("GET", "/api/share/{shareToken}",
                                   s.folder)
        s.httpServer.setReqHandler(
            "GET", "/api/share/{shareToken}/photo/{hash}", s.media,
            retJson=False)
        s.httpServer.setReqHandler(
            "GET", "/api/share/{shareToken}/media/{hash}", s.media,
            retJson=False)
        s.httpServer.setReqHandler(
            "GET", "/api/share/{shareToken}/poster/{hash}", s.poster,
            retJson=False)
        s.httpServer.setReqHandler(
            "POST", "/api/share/{shareToken}/archive", s.archiveCreate)
        s.httpServer.setReqHandler(
            "GET", "/api/share/{shareToken}/archive/{id}",
            s.archiveState)
        s.httpServer.setReqHandler(
            "GET", "/api/share/{shareToken}/archive/{id}/download",
            s.archiveDownload, retJson=False)
        s.httpServer.setReqHandler(
            "DELETE", "/api/share/{shareToken}/archive/{id}",
            s.archiveDelete)


    def handlers(s):
        return s.ui.httpHandlers


    def remoteIp(s, conn):
        try:
            addr = conn.remoteAddr()
        except Exception:
            return ''
        if ':' in addr:
            return addr.rsplit(':', 1)[0]
        return addr


    def noteFail(s, conn, token):
        # 21.6.2: the answer to an invalid token is delayed, the delay
        # grows with the number of failures from the same IP
        ip = s.remoteIp(conn)
        row = s.fails.get(ip) or {'count': 0, 'last': 0}
        if row.get('last') and now() - row['last'] > 300:
            row['count'] = 0
        row['count'] = (row.get('count') or 0) + 1
        row['last'] = now()
        if len(s.fails) > 500:
            s.fails.clear()
        s.fails[ip] = row
        time.sleep(min(0.2 * row['count'], UiShareHandlers.MAX_DELAY))
        try:
            s.pa.audit.log(None, 'accessDenied',
                           '/s/%s' % str(token)[:40],
                           details={'reason': 'badShareToken',
                                    'ip': ip})
        except Exception as e:
            s.pa.log.err("can't audit share fail: %s" % e)
        return row['count']


    def sharePage(s, args, conn):
        token = str(args.get('shareToken', ''))
        try:
            s.folderByToken(token, conn)
        except HttpHandlerError:
            # 12.2: the link may be revoked or expired - the page opens
            # and explains the reason instead of a raw JSON answer
            # (noteFail has already logged the failure and delayed)
            pass
        shareFile = "%s/share.html" % s.conf.photoalbum['web_www']
        if not os.path.isfile(shareFile):
            raise HttpHandlerError("share page is not found", "notFound")
        return FileResponse(shareFile, "text/html; charset=utf-8",
                            cacheControl="no-cache")


    def folderByToken(s, token, conn=None):
        token = str(token or '')
        if not token or len(token) > 128:
            if conn is not None:
                s.noteFail(conn, token)
            raise HttpHandlerError("folder is not found", "notFound")
        try:
            return s.albums.folderByShareToken(token)
        except FolderNotFound as e:
            if conn is not None:
                s.noteFail(conn, token)
            reason = str(e) or "folder is not found"
            raise HttpHandlerError(reason, "notFound")


    def folder(s, args, conn):
        root = s.folderByToken(args['shareToken'], conn)
        try:
            relPath = s.albums.normalizePath(args.get('path', ''))
            data = s.albums.publicFolderDict(root, relPath)
        except FolderNotFound:
            raise HttpHandlerError("folder is not found", "notFound")
        return {'folder': data}


    def photoVisibleInShare(s, root, folder, hash):
        for linkName, blobName in folder.links.items():
            if blobName.split('.')[0] != hash:
                continue
            if s.albums.sharePhotoVisible(root, folder, linkName):
                return True
        return False


    def mediaAllowed(s, root, hash, relPath=''):
        # 20.4.4: only what is visible by the link: the shared folder
        # subtree, its privacy rules, no foreign media, no superPrivate
        relPath = s.albums.normalizePath(relPath)
        rootPath = root.path()
        if relPath:
            fullPath = ("%s/%s" % (rootPath, relPath) if rootPath
                        else relPath)
            with s.albums.lock:
                target = s.albums.folders.get(fullPath)
            if target is None:
                return False
            candidates = [target]
        else:
            with s.albums.lock:
                allFolders = list(s.albums.folders.values())
            candidates = []
            for folder in allFolders:
                if folder.path() == rootPath:
                    candidates.append(folder)
                    continue
                if not rootPath:
                    candidates.append(folder)
                    continue
                if folder.path().startswith(rootPath + '/'):
                    candidates.append(folder)
        for folder in candidates:
            if not s.albums.shareFolderVisible(root, folder):
                continue
            if s.photoVisibleInShare(root, folder, hash):
                return True
        return False


    def media(s, args, conn):
        root = s.folderByToken(args['shareToken'], conn)
        hash = str(args.get('hash', ''))
        if not AlbumsBlobs.HASH_RE.match(hash):
            raise HttpHandlerError("file is not found", "notFound")
        if not s.mediaAllowed(root, hash, args.get('path', '')):
            raise HttpHandlerError("file is not found", "notFound")
        # 10.8, 20.4.2: the same streaming with Range as /api/media
        return s.handlers().mediaResponse(hash, args)


    def poster(s, args, conn):
        root = s.folderByToken(args['shareToken'], conn)
        hash = str(args.get('hash', ''))
        if not AlbumsBlobs.HASH_RE.match(hash):
            raise HttpHandlerError("poster is not found", "notFound")
        if not s.mediaAllowed(root, hash, args.get('path', '')):
            raise HttpHandlerError("poster is not found", "notFound")
        blobs = s.albums.blobs
        path = blobs.posterPath(hash)
        if not os.path.isfile(path):
            try:
                name = blobs.blobNameByHash(hash) or ''
                if blobs.kindOfBlob(name) == 'video':
                    blobs.ensurePoster(hash)
            except Exception as e:
                s.pa.log.err("share poster error for %s: %s" % (hash, e))
            path = blobs.posterPath(hash)
        if not os.path.isfile(path):
            raise HttpHandlerError("poster is not found", "notFound")
        return FileResponse(path, 'image/jpeg',
                            cacheControl='private, max-age=86400')


    def archiveCreate(s, args, conn):
        # 20.5: an archive made from what the link shows
        root = s.folderByToken(args['shareToken'], conn)
        data = {}
        if int(getattr(conn, '_contentLength', 0) or 0) > 0:
            try:
                data = conn.bodyJson()
            except Exception:
                data = {}
        kind = str(data.get('kind') or 'photos')
        subfolders = s.handlers().boolValue(data.get('subfolders'), True)
        relPath = s.albums.normalizePath(data.get('path', ''))
        archives = s.pa.status.archives
        try:
            state = archives.create(kind, '', subfolders, user=None,
                                    access=None, source='share',
                                    shareToken=root.shareToken(),
                                    relPath=relPath)
        except CodedError as e:
            raise HttpHandlerError(e, e.code())
        except FolderNotFound:
            raise HttpHandlerError("folder is not found", "notFound")
        except ArchiveError as e:
            raise HttpHandlerError(e, e.code())
        try:
            s.pa.audit.log(
                None, 'archiveCreate', relPath,
                details={'archiveId': state.get('id'), 'kind': kind,
                         'subfolders': subfolders, 'source': 'share',
                         'size': state.get('bytesTotal'),
                         'name': state.get('name')})
        except Exception as e:
            s.pa.log.err("can't audit share archive: %s" % e)
        return {'id': state.get('id'), 'state': state.get('state'),
                'name': state.get('name'),
                'fileName': state.get('fileName'),
                'archive': state}


    def archiveState(s, args, conn):
        # 20.5.3: the list of archives is not shown, only the state of
        # the archive created by this link
        root = s.folderByToken(args['shareToken'], conn)
        id = str(args.get('id', ''))
        archives = s.pa.status.archives
        try:
            state = archives.getForShare(root.shareToken(), id)
        except ArchiveNotFound as e:
            raise HttpHandlerError(e, "notFound")
        row = {'id': state.get('id'), 'state': state.get('state'),
               'percent': state.get('percent', 0),
               'size': state.get('size'),
               'name': state.get('name'),
               'downloadUrl': ('/api/share/%s/archive/%s/download' % (
                               root.shareToken(), id))}
        return {'archive': row}


    def archiveDelete(s, args, conn):
        # 20.5.3: cancelling a build or deleting a ready share archive
        root = s.folderByToken(args['shareToken'], conn)
        id = str(args.get('id', ''))
        archives = s.pa.status.archives
        try:
            archives.getForShare(root.shareToken(), id)
            archives.delete(id)
        except ArchiveNotFound as e:
            raise HttpHandlerError(e, "notFound")
        except CodedError as e:
            raise HttpHandlerError(e, e.code())
        return {}


    def archiveDownload(s, args, conn):
        # 20.5.3: only the archive of this very link can be downloaded
        root = s.folderByToken(args['shareToken'], conn)
        id = str(args.get('id', ''))
        archives = s.pa.status.archives
        try:
            state = archives.getForShare(root.shareToken(), id)
        except ArchiveNotFound as e:
            raise HttpHandlerError(e, "notFound")
        if state.get('state') != 'ready':
            raise HttpHandlerError("archive is not ready yet", "notFound")
        path = archives.zipPath(id)
        if not os.path.isfile(path):
            raise HttpHandlerError("archive is not found", "notFound")
        return FileResponse(path, 'application/zip',
                            downloadName=(state.get('fileName') or
                                          state.get('name')))
