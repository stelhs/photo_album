import os
import re
from HttpServer import *
from Exceptions import *
from Albums_Blobs import AlbumsBlobs
from Albums_Access import AlbumsAccess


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

        s.httpServer.setReqHandler("GET", "/api/users", s.usersList)
        s.httpServer.setReqHandler("POST", "/api/users", s.userCreate)
        s.httpServer.setReqHandler("POST", "/api/user/update", s.userUpdate)
        s.httpServer.setReqHandler("POST", "/api/user/delete", s.userDelete)
        s.httpServer.setReqHandler("POST", "/api/user/password",
                                   s.userPassword)
        s.httpServer.setReqHandler("POST", "/api/user/superprivate",
                                   s.userSuperprivate)
        s.httpServer.setReqHandler("GET", "/api/audit", s.auditList)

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


    # ----- helpers -----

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


    def userAccess(s, conn):
        user = s.userByConn(conn)
        return user, AlbumsAccess(s.albums, user)


    def accessFromConn(s, conn):
        user = s.userByConn(conn)
        return AlbumsAccess(s.albums, user)


    def adminOnly(s, user):
        if not user.isAdmin():
            raise HttpHandlerError("access denied", "accessDenied")


    def audit(s, user, action, target='', details=None, superPrivate=False,
              login=None):
        s.pa.audit.log(user, action, target, details=details,
                       superPrivate=superPrivate, login=login)


    def visibleFolder(s, access, path):
        path = s.albums.normalizePath(path)
        try:
            folder = s.albums.folderByPath(path)
        except FolderNotFound:
            raise HttpHandlerError("folder is not found", "notFound")
        if not access.visible(folder):
            raise HttpHandlerError("folder is not found", "notFound")
        return folder


    def folderForModify(s, access, path):
        folder = s.visibleFolder(access, path)
        if not access.canModifyFolder(folder):
            raise HttpHandlerError("access denied", "accessDenied")
        return folder


    def parentForCreate(s, access, parentPath):
        parentPath = s.albums.normalizePath(parentPath)
        if parentPath:
            s.visibleFolder(access, parentPath)
        if not access.canCreate(parentPath):
            raise HttpHandlerError("access denied", "accessDenied")
        return parentPath


    def visibleBlob(s, access, hash):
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
        try:
            meta = s.albums.blobs.meta(hash)
        except Exception:
            return False
        return meta.get('privacy') == 'superPrivate'


    def isSuperPath(s, path):
        if not path:
            return False
        parts = path.split('/')
        for i in range(len(parts)):
            row = s.albums.folders.get('/'.join(parts[:i + 1]))
            if row is not None and row.privacy() == 'superPrivate':
                return True
        return False


    def subtreeSuper(s, path):
        # True if the folder or any object in its subtree is superPrivate
        with s.albums.lock:
            rows = list(s.albums.folders.items())
        for rowPath, folder in rows:
            if rowPath != path and not rowPath.startswith(path + '/'):
                continue
            if folder.privacy() == 'superPrivate':
                return True
            for linkName, blobName in folder.links.items():
                if s.blobIsSuper(blobName.split('.')[0]):
                    return True
        return False


    # ----- auth -----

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
            templates[fileName] = tplStripComments(
                fileGetContent("%s/%s" % (tplDir, fileName)))
        setup['templates'] = templates
        return setup


    def login(s, args, conn):
        try:
            authData = conn.bodyJson()
            login = authData['login']
            password = authData['password']
        except KeyError as e:
            raise HttpHandlerError("field %s is absent" % e)
        except (ValueError, TypeError) as e:
            raise HttpHandlerError("login data is incorrect: %s" % e)
        found = s.users.userByLoginRc(login)
        if (found is None or not found.isEnabled() or
                found.encPassword() != s.users.sha256(password)):
            s.audit(found, 'loginFail', target=str(login),
                    details={'login': str(login)}, login=str(login))
            if found is not None and not found.isEnabled():
                raise HttpHandlerError("User locked", "userCredentialsErr")
            raise HttpHandlerError("Login or password is not correct",
                                   "userCredentialsErr")
        user = found
        authCode = s.users.randomAuthCode()
        user.setAuthCode(authCode)
        conn.setCookie("authCode", authCode)
        s.audit(user, 'login', target=user.login())
        return {'userInfo': user.publicInfo()}


    def logout(s, args, conn):
        user = s.userByConn(conn)
        user.clearAuthCode()
        conn.removeCookie("authCode")


    def user(s, args, conn):
        user = s.userByConn(conn)
        return {"userInfo": user.publicInfo()}


    # ----- users (13.4) -----

    def usersList(s, args, conn):
        user, access = s.userAccess(conn)
        s.adminOnly(user)
        return {'users': [row.adminInfo() for row in s.users.list]}


    def adminCount(s):
        return sum(1 for row in s.users.list if row.isAdmin())


    def userCreate(s, args, conn):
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
                raise HttpHandlerError("нельзя изменить последнего "
                                       "администратора", "accessDenied")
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
        user, access = s.userAccess(conn)
        s.adminOnly(user)
        data = conn.bodyJson()
        try:
            target = s.users.userById(data.get('id'))
        except UserNotRegistredError as e:
            raise HttpHandlerError(e, "notFound")
        if target.id() == user.id():
            raise HttpHandlerError("нельзя удалить самого себя")
        if target.isAdmin() and s.adminCount() <= 1:
            raise HttpHandlerError("нельзя удалить последнего администратора")
        info = target.adminInfo()
        s.users.deleteUser(target.id())
        s.audit(user, 'userDelete', str(info['id']),
                details={'login': info['login'], 'name': info['name']})
        return {}


    def userPassword(s, args, conn):
        user = s.userByConn(conn)
        data = conn.bodyJson()
        oldPassword = data.get('oldPassword') or ''
        newPassword = data.get('newPassword') or ''
        if not oldPassword or not newPassword:
            raise HttpHandlerError("укажите старый и новый пароль")
        if user.encPassword() != s.users.sha256(oldPassword):
            raise HttpHandlerError("неверный старый пароль",
                                   "userCredentialsErr")
        user.changePassword(newPassword, keepAuthCode=True)
        s.audit(user, 'userPassword', str(user.id()), details={})
        return {'userInfo': user.publicInfo()}


    def userSuperprivate(s, args, conn):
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

    def foldersList(s, args, conn):
        user, access = s.userAccess(conn)
        return {'folders': s.albums.foldersList(access)}


    def folder(s, args, conn):
        user, access = s.userAccess(conn)
        path = s.albums.normalizePath(args.get('path', ''))
        if not path:
            return {'folder': s.albums.rootDict(access)}
        folder = s.visibleFolder(access, path)
        return {'folder': s.albums.folderDict(folder, access=access)}


    def folderCreate(s, args, conn):
        user, access = s.userAccess(conn)
        data = conn.bodyJson()
        parentPath = s.parentForCreate(access, data.get('parentPath', ''))
        try:
            folder = s.albums.createFolder(parentPath, data.get('name', ''),
                                           data.get('description', ''),
                                           data.get('tags', []),
                                           createdBy=user.id())
        except FolderNotFound as e:
            raise HttpHandlerError(e, "notFound")
        except AlbumError as e:
            raise HttpHandlerError(e)
        s.audit(user, 'folderCreate', folder.path(),
                details={'name': folder.name(), 'parentPath': parentPath},
                superPrivate=s.isSuperPath(folder.path()))
        return {'folder': s.albums.folderBrief(folder, access),
                'path': folder.path()}


    def folderUpdate(s, args, conn):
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
        oldName = folder.name()
        oldParent = folder.parentPath()
        oldPrivacy = folder.privacy()
        if parentPath is not None:
            targetParent = s.albums.normalizePath(parentPath)
            if targetParent != oldParent:
                if targetParent:
                    s.visibleFolder(access, targetParent)
                if not access.canCreate(targetParent):
                    raise HttpHandlerError("access denied", "accessDenied")
        if name is not None and not str(name).strip():
            raise HttpHandlerError("название папки не может быть пустым")
        try:
            folder = s.albums.updateFolder(oldPath, name=name,
                                           description=description,
                                           tags=tags, parentPath=parentPath,
                                           privacy=privacy)
        except FolderNotFound as e:
            raise HttpHandlerError(e, "notFound")
        except AlbumError as e:
            raise HttpHandlerError(e)
        newPath = folder.path()
        superFlag = s.subtreeSuper(newPath) or oldPrivacy == 'superPrivate'
        if folder.name() != oldName:
            s.audit(user, 'folderRename', newPath,
                    details={'old': oldName, 'new': folder.name(),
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
        return {'folder': s.albums.folderDict(folder, access=access),
                'path': newPath,
                'moved': newPath != oldPath}


    def folderDelete(s, args, conn):
        user, access = s.userAccess(conn)
        data = conn.bodyJson()
        folder = s.folderForModify(access, data.get('path', ''))
        path = folder.path()
        hidden = access.hiddenCounts(folder)
        hasHidden = bool(hidden['photos'] or hidden['folders'])
        if hasHidden and not bool(data.get('force')):
            if access.isAdmin():
                msg = ("папка содержит скрытое содержимое: фото %d, "
                       "подпапок %d; передайте force=1 для удаления" % (
                           hidden['photos'], hidden['folders']))
            else:
                msg = "папка содержит скрытое содержимое"
            raise HttpHandlerError(msg, "confirmRequired")
        superFlag = s.subtreeSuper(path)
        name = folder.name()
        try:
            s.albums.deleteFolder(path)
        except FolderNotFound as e:
            raise HttpHandlerError(e, "notFound")
        except AlbumError as e:
            raise HttpHandlerError(e)
        s.audit(user, 'folderDelete', path,
                details={'name': name, 'hiddenContent': hasHidden},
                superPrivate=superFlag)
        return {}


    def folderDate(s, args, conn):
        user, access = s.userAccess(conn)
        s.parentForCreate(access, '')
        try:
            folder = s.albums.createDateFolder('', createdBy=user.id())
        except AlbumError as e:
            raise HttpHandlerError(e)
        s.audit(user, 'folderCreate', folder.path(),
                details={'name': folder.name(), 'parentPath': ''})
        return {'folder': s.albums.folderBrief(folder, access),
                'path': folder.path()}


    def folderShare(s, args, conn):
        user, access = s.userAccess(conn)
        data = conn.bodyJson()
        enable = bool(data.get('enable', True))
        folder = s.folderForModify(access, data.get('path', ''))
        path = folder.path()
        superFlag = s.isSuperPath(path)
        if enable:
            if folder.privacy() == 'superPrivate':
                raise HttpHandlerError("access denied", "accessDenied")
            try:
                token = s.albums.shareEnable(path)
            except FolderNotFound as e:
                raise HttpHandlerError(e, "notFound")
            s.audit(user, 'folderShareEnable', path,
                    details={'shareExpired': folder.shareExpired()},
                    superPrivate=superFlag)
            return {'shareToken': token,
                    'link': '/s/%s' % token,
                    'shareExpired': folder.shareExpired(),
                    'shareActive': True}
        s.albums.shareDisable(path)
        s.audit(user, 'folderShareDisable', path, superPrivate=superFlag)
        return {'shareToken': None, 'link': None,
                'shareExpired': None, 'shareActive': False}


    # ----- photos -----

    def uploadMime(s, conn):
        try:
            mime = conn.header('Content-Type').split(';')[0].strip()
        except HttpConnectionHeaderError:
            mime = ''
        if not mime or mime == 'application/json':
            mime = 'application/octet-stream'
        return mime


    def photoUpload(s, args, conn):
        user, access = s.userAccess(conn)
        name = args.get('name', 'photo.jpg')
        mime = s.uploadMime(conn)
        createDate = str(args.get('createDateFolder', '')).lower() in (
            '1', 'true', 'yes')
        if createDate:
            parentPath = s.parentForCreate(
                access, args.get('parentPath', args.get('path', '')))
            try:
                result = s.albums.uploadDatePhoto(
                    parentPath, name, conn.bodyBytes(), mime,
                    createdBy=user.id())
            except FolderNotFound as e:
                raise HttpHandlerError(e, "notFound")
            except (UploadError, PhotoError) as e:
                raise HttpHandlerError(e)
            except Exception as e:
                s.pa.log.err("photo upload error: %s" % e)
                raise HttpHandlerError("can't save photo: %s" % e)
            folder = s.albums.folderByPath(result['path'])
            photo = result['photo']
            s.audit(user, 'photoUpload', folder.path(),
                    details={'hash': photo['hash'], 'name': photo['name']},
                    superPrivate=s.isSuperPath(folder.path()))
            return {'photo': photo,
                    'path': folder.path(),
                    'folder': s.albums.folderBrief(folder, access)}
        path = s.albums.normalizePath(args.get('path', ''))
        if not path:
            raise HttpHandlerError("access denied", "accessDenied")
        folder = s.visibleFolder(access, path)
        if not access.canCreate(folder.path()):
            raise HttpHandlerError("access denied", "accessDenied")
        try:
            photo = s.albums.uploadPhoto(folder.path(), name,
                                         conn.bodyBytes(), mime,
                                         createdBy=user.id())
        except FolderNotFound as e:
            raise HttpHandlerError(e, "notFound")
        except UploadError as e:
            raise HttpHandlerError(e)
        except PhotoError as e:
            raise HttpHandlerError(e)
        except Exception as e:
            s.pa.log.err("photo upload error: %s" % e)
            raise HttpHandlerError("can't save photo: %s" % e)
        s.audit(user, 'photoUpload', folder.path(),
                details={'hash': photo['hash'], 'name': photo['name']},
                superPrivate=s.isSuperPath(folder.path()))
        return {'photo': photo, 'path': folder.path()}


    def photo(s, args, conn):
        try:
            user, access = s.userAccess(conn)
        except HttpHandlerError:
            # photos are displayed by <img>, browser can't show json error.
            # Send 404 instead of json body with 200 status.
            raise HttpHandlerError("Authorization required", "authErr")
        hash = str(args.get('hash', ''))
        s.visibleBlob(access, hash)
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


    def photosTags(s, args, conn):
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
            raise HttpHandlerError("не выбрано ни одной фотографии")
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
        return s.photosTransfer(args, conn, False)


    def photosMove(s, args, conn):
        return s.photosTransfer(args, conn, True)


    # ----- search -----

    def search(s, args, conn):
        user, access = s.userAccess(conn)
        query = args.get('q', '')
        try:
            limit = int(args.get('limit', 200))
            offset = int(args.get('offset', 0))
        except ValueError:
            raise HttpHandlerError("limit/offset must be integer")
        limit = max(1, min(limit, 1000))
        return s.albums.search(query, limit, offset, access=access)


    # ----- status -----

    def status(s, args, conn):
        user, access = s.userAccess(conn)
        return s.pa.status.state(access=access)


    def statusActualize(s, args, conn):
        user = s.userByConn(conn)
        try:
            task = s.pa.status.startActualize(user=user)
        except StatusBusy as e:
            raise HttpHandlerError(e, "busy")
        return {'task': task, 'status': s.pa.status.state(
            access=s.accessFromConn(conn))}


    def statusSync(s, args, conn):
        user = s.userByConn(conn)
        try:
            task = s.pa.status.startSync(user=user)
        except StatusBusy as e:
            raise HttpHandlerError(e, "busy")
        return {'task': task, 'status': s.pa.status.state(
            access=s.accessFromConn(conn))}


    def statusRestore(s, args, conn):
        user = s.userByConn(conn)
        try:
            task = s.pa.status.startRestore(user=user)
        except StatusBusy as e:
            raise HttpHandlerError(e, "busy")
        return {'task': task, 'status': s.pa.status.state(
            access=s.accessFromConn(conn))}
