import os

from Album_Blob_Hash import AlbumBlobHash
from Album_Blob_Name import AlbumBlobName


class AlbumBlob():
    """One media blob of the storage: a photo or a video (Album.Blob).

    Album.Blob (27.x) is the base entity of the media of the photo
    album: a file of blob_photo/ or blob_video/ named by the sha256 of
    its content (4.2, 6.2). It knows its name and its hash as value
    objects of the blob itself — Album.Blob.Name and Album.Blob.Hash
    (Album_Blob.py) — its metadata (Album.Meta) and what can be done
    with the file itself: check, quarantine, remove. The kind of media
    is added by the subclasses — Album.Photo and Album.Video.
    A blob knows nothing about album folders: the reverse links are
    asked from the albums collection through links().
    """

    def __init__(s, blobs, blobName):
        """Binds the blob to the collection and its file name.

        Args:
            blobs (AlbumsBlobs): the collection that owns the blob.
            blobName (AlbumBlobName or str): "<hash>.<ext>".
        Returns:
            AlbumBlob: the new entity.
        """
        s.blobs = blobs
        s.albums = blobs.albums
        s.log = blobs.log
        name = AlbumBlobName.parse(blobName) or AlbumBlobName(blobName)
        s._name = name

    def name(s):
        return s._name

    def blobName(s):
        """The file name of the blob.

        Returns:
            AlbumBlobName: "<hash>.<ext>".
        """
        return s._name

    def hash(s):
        """The identity of the blob.

        Returns:
            AlbumBlobHash: sha256 of the content.
        """
        return AlbumBlobHash(s._name.hash())

    def ext(s):
        """The file extension of the blob.

        Returns:
            str: the extension in lower case.
        """
        return s._name.ext()

    def kind(s):
        """The kind of media of the blob.

        Returns:
            str: 'photo' or 'video'.
        """
        return s.blobs.kindOfBlob(str(s._name))

    def path(s):
        """The full path of the blob file on the disk.

        Returns:
            str: absolute path inside blob_photo/ or blob_video/.
        """
        return s.blobs.blobPath(s._name, kind=s.kind())

    def metaPath(s):
        """The full path of the metadata file of the blob.

        Returns:
            str: absolute path of "<dir>/<hash>.json".
        """
        return s.blobs.metaPath(s.hash(), s.kind())

    def exists(s):
        """Whether the blob file is on the disk.

        Returns:
            bool: True when the file is there.
        """
        return os.path.isfile(s.path())

    def meta(s):
        """The metadata of the blob.

        Returns:
            Meta: the metadata with the defaults of the kind applied.
        """
        return s.blobs.meta(s.hash(), kind=s.kind())

    def saveMeta(s, meta, touch=True, sync=True):
        """Stores changed metadata of the blob.

        Args:
            meta (Meta or dict): the metadata to write.
            touch (bool): mark the moment of the user edit.
            sync (bool): fsync the file (False for bulk fills).
        Returns:
            dict: the metadata as it was written.
        """
        return s.blobs.saveMeta(s.hash(), meta, kind=s.kind(), touch=touch,
                                sync=sync)

    def size(s):
        """The size of the blob file.

        Returns:
            int: bytes; 0 when the file is unreadable.
        """
        try:
            return os.path.getsize(s.path())
        except OSError:
            return 0

    def verify(s):
        """Checks the content of the blob against its hash (22.3.3).

        Returns:
            tuple: (bool: ok, str: reason when it is broken).
        """
        return s.blobs.verifyBlob(s.hash(), kind=s.kind())

    def quarantine(s):
        """Moves a broken blob out of the storage (22.3.1).

        Returns:
            str or None: the path of the quarantined file, None when the
            blob could not be moved.
        """
        return s.blobs.quarantineBlob(s.hash(), kind=s.kind())

    def remove(s):
        """Removes the blob file with its metadata, thumbnail, poster.

        Returns:
            None
        """
        return s.blobs.removeBlob(s.hash(), kind=s.kind())

    def links(s):
        """The album links that point at this blob.

        Returns:
            list: dictionaries {'path': album path, 'linkName': name}.
        """
        return s.albums.linksOfBlob(s.hash())

    def linkCount(s):
        """How many album links point at this blob.

        Returns:
            int: the number of links.
        """
        return len(s.links())

    def updateMeta(s, **kwargs):
        """Changes the editable fields of the metadata.

        Args:
            **kwargs: description, tags, origName, privacy.
        Returns:
            dict: the changed metadata.
        """
        return s.blobs.updateMeta(s.hash(), **kwargs)

    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())


# 27.x: the hash and the name are parts of the blob itself, each one in
# its own file (5.x): the code and the console read them as
# Album.Blob.Hash and Album.Blob.Name
AlbumBlob.Hash = AlbumBlobHash
AlbumBlob.Name = AlbumBlobName
