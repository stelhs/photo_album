from Exceptions import *
from common import *


class AlbumsAccess():
    # Per-user view of the albums tree: visibility of folders and photos
    # (privacy levels and available folders list), write permissions
    # (read_only, ownership) and hidden content counters. One instance is
    # created per request; user=None means full access (internal code).
    """The visibility and permission policy of one request (6.3-6.6).

    Built per request for a user (or without a user for the internal
    code): answers whether a folder or a photo is visible, whether the
    user may create, rename, delete or edit an object, and counts the
    objects hidden from the user. Holds no domain state: only the
    albums collection and the user of the request.
    """
    def __init__(s, albums, user=None):
        """Creates the object.

        Args:
            albums (Albums): the collection of all albums of the storage
            user (UsersUser): the user of the request
        """
        s.albums = albums
        s.user = user
        s._name = 'access:%s' % (s.user.login() if s.user else 'internal')

    def name(s):
        return s._name

    def userId(s):
        """Returns the user id.
        Returns:
            int: the user id
        """
        return s.user.id() if s.user is not None else None

    def isAdmin(s):
        """Answers whether the object is admin.
        Returns:
            bool: True when the object is admin
        """
        return s.user is None or s.user.isAdmin()

    def showSuperprivate(s):
        """Returns the show superprivate.
        Returns:
            bool: True or False: the answer of the check "show superprivate"
        """
        if s.user is None:
            return True
        return s.user.showSuperprivate()

    def canViewPrivate(s):
        """Answers whether it can view private.
        Returns:
            bool: True when can view private
        """
        return s.isAdmin() or s.user.canViewPrivate()

    def readOnly(s):
        """Reads the only.
        Returns:
            bool: True or False: the answer of the check "read only"
        """
        if s.user is None:
            return False
        return s.user.readOnly()

    def cacheKey(s):
        """Returns the cache key.
        Returns:
            str: the cache key
        """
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
        """Returns the privacy visible.

        Args:
            privacy (str or None): the privacy level: "public", "private" or
                                   "superPrivate"; None keeps the current one
        Returns:
            bool: True or False: the answer of the check "privacy visible"
        """
        privacy = privacy or 'public'
        if privacy == 'public':
            return True
        if privacy == 'private':
            return s.canViewPrivate()
        if privacy == 'superPrivate':
            return s.isAdmin() and s.showSuperprivate()
        return False

    def folderInScope(s, path):
        """Returns the folder in scope.

        Args:
            path (str): the slug path of an album ("bunkery/granit"), "" for
                        the storage root
        Returns:
            bool: True or False: the answer of the check "folder in scope"
        """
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
        """Returns the folder visible.

        Args:
            folder (Album): the album (one directory of storage/albums)
        Returns:
            bool: True or False: the answer of the check "folder visible"
        """
        if not s.folderInScope(folder.path()):
            return False
        parts = folder.path().split('/')
        # read the in-memory map without waiting for Albums.lock: the
        # status page must answer while actualization holds the lock
        for i in range(len(parts)):
            subPath = '/'.join(parts[:i + 1])
            row = s.albums.albums.get(subPath)
            if row is not None and not s.privacyVisible(row.privacy()):
                return False
        return True

    def blobVisible(s, hash):
        """Returns the blob visible.

        Args:
            hash (str): the sha256 hash of the blob content (64 hex digits)
        Returns:
            bool: True or False: the answer of the check "blob visible"
        """
        meta = s.albums.blobs.meta(hash)
        return s.privacyVisible(meta.get('privacy'))

    def photoVisible(s, folder, linkName):
        """Returns the photo visible.

        Args:
            folder (Album): the album (one directory of storage/albums)
            linkName (str): the link name.
        Returns:
            bool: True or False: the answer of the check "photo visible"
        """
        blobName = folder.links.get(linkName)
        if not blobName:
            return False
        if not s.folderVisible(folder):
            return False
        return s.blobVisible(blobName.split('.')[0])

    def hasRealContent(s, folder):
        """Answers whether the object has real content.

        Args:
            folder (Album): the album (one directory of storage/albums)
        Returns:
            bool: True when the object has real content
        """
        return bool(folder.links) or bool(
            s.albums.childAlbums(folder.path()))

    def visible(s, folder):
        """Returns the visible.

        Args:
            folder (Album): the album (one directory of storage/albums)
        Returns:
            bool: True or False: the answer of the check "visible"
        """
        # 6.8: a folder with content is shown only if at least one object
        # in it is visible; a really empty folder is shown too.
        if not s.folderVisible(folder):
            return False
        if not s.hasRealContent(folder):
            return True
        for linkName in folder.links:
            if s.photoVisible(folder, linkName):
                return True
        for child in s.albums.childAlbums(folder.path()):
            if s.visible(child):
                return True
        return False

    def hiddenCounts(s, folder):
        """Returns the hidden counts.

        Args:
            folder (Album): the album (one directory of storage/albums)
        Returns:
            dict: how many photos and subalbums are hidden from this user
        """
        # Objects of the subtree hidden from the user (Q29 warning).
        result = {'photos': 0, 'folders': 0}
        s._hiddenCounts(folder, result)
        return result

    def _hiddenCounts(s, folder, result):
        """Returns the hidden counts.

        Args:
            folder (Album): the album (one directory of storage/albums)
            result (dict): the dictionary with the fields of the result
        """
        for linkName in folder.links:
            if not s.photoVisible(folder, linkName):
                result['photos'] += 1
        for child in s.albums.childAlbums(folder.path()):
            if not s.visible(child):
                result['folders'] += 1
            else:
                s._hiddenCounts(child, result)

    # ----- write permissions (6.5, 6.6) -----

    def canCreate(s, parentPath=''):
        """Answers whether it can create.

        Args:
            parentPath (str): the slug path of the parent album ("" for the
                              storage root)
        Returns:
            bool: True when can create
        """
        if s.readOnly():
            return False
        if not parentPath:
            # restricted folders list means only those folders and their
            # subtrees are available, the root itself is not (6.4)
            return s.isAdmin() or not s.user.folders()
        try:
            folder = s.albums.albumByPath(parentPath)
        except FolderNotFound:
            return False
        return s.visible(folder)

    def canModifyFolder(s, folder):
        """Answers whether it can modify folder.

        Args:
            folder (Album): the album (one directory of storage/albums)
        Returns:
            bool: True when can modify folder
        """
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
        """Answers whether it can change privacy.
        Returns:
            bool: True when can change privacy
        """
        return s.isAdmin()

    def canDeletePhoto(s, folder, hash):
        """Answers whether it can delete photo.

        Args:
            folder (Album): the album (one directory of storage/albums)
            hash (str): the sha256 hash of the blob content (64 hex digits)
        Returns:
            bool: True when can delete photo
        """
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
        """Answers whether it can edit photo meta.

        Args:
            hash (str): the sha256 hash of the blob content (64 hex digits)
        Returns:
            bool: True when can edit photo meta
        """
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
        return "%s:%s" % (type(s).__name__, s.name())
