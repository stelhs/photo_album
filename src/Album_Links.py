from Exceptions import *
from Album_Link import AlbumLink
from Album_Blob import AlbumBlobName


class AlbumLinks(dict):
    """The links of one album: link name -> blob file name (6.3).

    Album.Links (27.x) is the links collection of an album: it is a
    dict, because the storage layout and the JSON of the API keep that
    shape, with the operations of the album on top: get the
    Album.Link object of a name, add and remove a pair, find the links
    of a blob hash, take the links of one media kind.
    """

    def __init__(s, album=None, items=None):
        """Creates the collection of one album.

        Args:
            album (Album or None): the album that owns the links.
            items (dict or None): link name -> blob file name.
        Returns:
            AlbumLinks: the new collection.
        """
        s._name = 'links'
        super().__init__(items or {})
        s.album = album

    def name(s):
        return s._name

    def albums(s):
        """The albums collection of the storage.

        Returns:
            Albums or None: None for an ownerless collection.
        """
        return s.album.albums if s.album is not None else None

    def albumAbs(s):
        """The absolute path of the album folder.

        Returns:
            str: the folder path, empty for an ownerless collection.
        """
        return s.album.absPath() if s.album is not None else ''

    def link(s, name):
        """The Album.Link object of a link name (27.x: data or an
        exception).

        Args:
            name (str): the name of the link inside the folder.
        Returns:
            AlbumLink: the link object.
        Raises:
            LinkNotFound: the album has no link with that name.
        """
        item = s.find(name)
        if item is None:
            raise LinkNotFound("link %s is not found in the album" % name)
        return item

    def find(s, name):
        """The Album.Link object of a link name, or None when there is
        none.

        Args:
            name (str): the name of the link inside the folder.
        Returns:
            AlbumLink or None: None when the album has no such link.
        """
        blobName = s.get(name)
        if not blobName or s.album is None:
            return None
        return AlbumLink(s.album, name, blobName)

    def byName(s, name):
        """The Link object of a link name (27.x: the console form).

        Args:
            name (str): the name of the link inside the album.
        Returns:
            AlbumLink: the link object.
        Raises:
            LinkNotFound: the album has no link with that name.
        """
        return s.link(name)

    def links(s):
        """All links of the album as Link objects, by name.

        Returns:
            list: AlbumLink objects sorted by their names.
        """
        rows = []
        for name in sorted(s.keys()):
            item = s.find(name)
            if item is not None:
                rows.append(item)
        return rows

    def add(s, name, blobName):
        """Adds a pair to the collection (the symlink is Link.create()).

        Args:
            name (str): the name of the link.
            blobName (AlbumBlobName or str): the blob file name.
        Returns:
            AlbumLink or None: the new link object.
        """
        s[str(name)] = str(blobName)
        return s.find(name)

    def remove(s, name):
        """Removes a pair from the collection (the file is Link.remove()).

        Args:
            name (str): the name of the link.
        Returns:
            str or None: the blob name that was removed.
        """
        return s.pop(name, None)

    def rename(s, oldName, newName):
        """Renames a pair inside the collection.

        Args:
            oldName (str): the current name of the link.
            newName (str): the wanted name.
        Returns:
            AlbumLink or None: the renamed link, None when there was no
                such.
        """
        blobName = s.pop(oldName, None)
        if blobName is None:
            return None
        s[str(newName)] = blobName
        return s.find(newName)

    def hashes(s):
        """The hashes of all blobs the album links to.

        Returns:
            list: AlbumBlobHash values, one per link.
        """
        return [AlbumBlobName(name).hash() for name in s.values()]

    def blobNames(s):
        """The blob file names of all links.

        Returns:
            list: the values of the collection.
        """
        return list(s.values())

    def byHash(s, hash):
        """The links that point at one blob (one blob may be linked more
        than once, 6.4).

        Args:
            hash (AlbumBlobHash or str): the hash of the blob.
        Returns:
            list: AlbumLink objects of that blob.
        """
        hash = str(hash)
        rows = []
        for name, blobName in s.items():
            if AlbumBlobName(blobName).hash() == hash:
                rows.append(s.find(name))
        return rows

    def ofKind(s, kind):
        """The links of one media kind.

        Args:
            kind (str): 'photo' or 'video'.
        Returns:
            list: AlbumLink objects of that kind.
        """
        rows = []
        for name, blobName in s.items():
            blobs = s.album.albums.blobs
            if blobs.kindOfBlob(blobName) == kind:
                rows.append(s.find(name))
        return rows

    def count(s):
        """How many links the album has.

        Returns:
            int: the number of links.
        """
        return len(s)

    def toDict(s):
        """The pairs as a plain dictionary (the storage format).

        Returns:
            dict: link name -> blob file name.
        """
        return dict(s)



    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())
