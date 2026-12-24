from Exceptions import *
from common import *


class AlbumsAccess():
    # Per-user view of the albums tree: visibility of folders and photos
    # (privacy levels and available folders list), write permissions
    # (read_only, ownership) and hidden content counters. One instance is
    # created per request; user=None means full access (internal code).
    def __init__(s, albums, user=None):
        s.albums = albums
        s.user = user

    def userId(s):
        return s.user.id() if s.user is not None else None

    def isAdmin(s):
        return s.user is None or s.user.isAdmin()

    def showSuperprivate(s):
        if s.user is None:
            return True
        return s.user.showSuperprivate()

    def canViewPrivate(s):
        return s.isAdmin() or s.user.canViewPrivate()

    def readOnly(s):
        if s.user is None:
            return False
        return s.user.readOnly()

    def cacheKey(s):
        # Key of the read-only snapshots cached by Albums for the
        # status page: a cached answer is given only to the same kind
        # of access (privacy options and folder scope matter)
        user = s.user
        if user is None:
            return 'all'
        try:
            folders = ','.join(user.folders() or [])
        except Exception:
            folders = ''
        return '%s|%s|%s|%s|%s|%s' % (
            user.id(), int(s.isAdmin()), int(s.showSuperprivate()),
            int(s.canViewPrivate()), int(s.readOnly()), folders)

    # ----- visibility (6.3, 6.4, 6.8) -----

    def privacyVisible(s, privacy):
        privacy = privacy or 'public'
        if privacy == 'public':
            return True
        if privacy == 'private':
            return s.canViewPrivate()
        if privacy == 'superPrivate':
            return s.isAdmin() and s.showSuperprivate()
        return False

    def folderInScope(s, path):
        if s.isAdmin():
            return True
        folders = s.user.folders()
        if not folders:
            return True
        for item in folders:
            if path == item or path.startswith(item + '/'):
                return True
        return False

    def folderVisible(s, folder):
        if not s.folderInScope(folder.path()):
            return False
        parts = folder.path().split('/')
        # read the in-memory map without waiting for Albums.lock: the
        # status page must answer while actualization holds the lock
        for i in range(len(parts)):
            subPath = '/'.join(parts[:i + 1])
            row = s.albums.folders.get(subPath)
            if row is not None and not s.privacyVisible(row.privacy()):
                return False
        return True

    def blobVisible(s, hash):
        meta = s.albums.blobs.meta(hash)
        return s.privacyVisible(meta.get('privacy'))

    def photoVisible(s, folder, linkName):
        blobName = folder.links.get(linkName)
        if not blobName:
            return False
        if not s.folderVisible(folder):
            return False
        return s.blobVisible(blobName.split('.')[0])

    def hasRealContent(s, folder):
        return bool(folder.links) or bool(
            s.albums.childFolders(folder.path()))

    def visible(s, folder):
        # 6.8: a folder with content is shown only if at least one object
        # in it is visible; a really empty folder is shown too.
        if not s.folderVisible(folder):
            return False
        if not s.hasRealContent(folder):
            return True
        for linkName in folder.links:
            if s.photoVisible(folder, linkName):
                return True
        for child in s.albums.childFolders(folder.path()):
            if s.visible(child):
                return True
        return False

    def hiddenCounts(s, folder):
        # Objects of the subtree hidden from the user (Q29 warning).
        result = {'photos': 0, 'folders': 0}
        s._hiddenCounts(folder, result)
        return result

    def _hiddenCounts(s, folder, result):
        for linkName in folder.links:
            if not s.photoVisible(folder, linkName):
                result['photos'] += 1
        for child in s.albums.childFolders(folder.path()):
            if not s.visible(child):
                result['folders'] += 1
            else:
                s._hiddenCounts(child, result)

    # ----- write permissions (6.5, 6.6) -----

    def canCreate(s, parentPath=''):
        if s.readOnly():
            return False
        if not parentPath:
            # restricted folders list means only those folders and their
            # subtrees are available, the root itself is not (6.4)
            return s.isAdmin() or not s.user.folders()
        try:
            folder = s.albums.folderByPath(parentPath)
        except FolderNotFound:
            return False
        return s.visible(folder)

    def canModifyFolder(s, folder):
        # rename, move, delete, description, tags, sharing
        if s.readOnly():
            return False
        if not s.visible(folder):
            return False
        if s.isAdmin():
            return True
        createdBy = folder.createdBy()
        return createdBy is not None and createdBy == s.userId()

    def canChangePrivacy(s):
        return s.isAdmin()

    def canDeletePhoto(s, folder, hash):
        # 6.6: folder creator, blob author or administrator
        if s.readOnly():
            return False
        if not s.visible(folder):
            return False
        if s.isAdmin():
            return True
        createdBy = folder.createdBy()
        if createdBy is not None and createdBy == s.userId():
            return True
        meta = s.albums.blobs.meta(hash)
        author = meta.get('createdBy')
        return author is not None and author == s.userId()

    def canEditPhotoMeta(s, hash):
        # description, tags and origName: administrator or blob author
        if s.readOnly():
            return False
        if not s.blobVisible(hash):
            return False
        if s.isAdmin():
            return True
        meta = s.albums.blobs.meta(hash)
        author = meta.get('createdBy')
        return author is not None and author == s.userId()

    def __repr__(s):
        return "AlbumsAccess(%s)" % (
            s.user.login() if s.user is not None else 'internal')
