import os
import threading

from Exceptions import *
from BlobName import BlobName


class Link():
    """One link of an album to a blob: the symlink inside the folder.

    A link knows its album directory, its name and the blob file it
    points at. Creating, replacing and removing the symlink file is the
    own work of the link (22.4): the album code asks for a Link instead
    of working with os.symlink.
    """

    def __init__(s, albums, albumAbs, name, blobName, warnings=None):
        """Binds the link to its album directory and its blob.

        Args:
            albums (Albums): the albums collection (it gives the blobs).
            albumAbs (str): absolute path of the album folder.
            name (str): the name of the link (the file in the folder).
            blobName (BlobName or str): the blob file name.
            warnings (list or None): the list to report problems to.
        Returns:
            Link: the new entity.
        """
        s._name = str(name)
        s.albums = albums
        s.blobs = albums.blobs
        s.log = albums.log
        s.albumAbs = albumAbs
        s.blobName = str(blobName)
        s.warnings = warnings

    def name(s):
        return s._name

    def path(s):
        """The full path of the symlink on the disk.

        Returns:
            str: "<album dir>/<link name>".
        """
        return "%s/%s" % (s.albumAbs, s._name)

    def blob(s):
        """The blob the link points at.

        Returns:
            Photo or Video: the blob object.
        """
        return s.blobs.byName(s.blobName)

    def hash(s):
        """The hash of the blob the link points at.

        Returns:
            BlobHash: sha256 of the blob content.
        """
        return BlobName(s.blobName).hash()

    def exists(s):
        """Whether the symlink is present on the disk.

        Returns:
            bool: True when the link file is there.
        """
        return os.path.lexists(s.path())

    def target(s):
        """The relative target the symlink should point at.

        Returns:
            str: the relative path from the album folder to the blob.
        """
        kind = s.blobs.kindOfBlob(s.blobName)
        return os.path.relpath(s.blobs.blobPath(s.blobName, kind=kind),
                               s.albumAbs)

    def create(s, warnings=None):
        """Creates the symlink; an existing file is not overwritten.

        Args:
            warnings (list or None): the list to report problems to.
        Returns:
            bool: True when the link was created.
        """
        warnings = s.warnings if warnings is None else warnings
        if os.path.lexists(s.path()):
            if warnings is not None:
                s.albums.warn(warnings, "файл %s уже существует" % s.path(),
                              s.path())
            return False
        return s.replace(warnings)

    def replace(s, warnings=None):
        """Creates or replaces the symlink atomically (22.4.1).

        Args:
            warnings (list or None): the list to report problems to.
        Returns:
            bool: True when the link is in place.
        """
        warnings = s.warnings if warnings is None else warnings
        tmpPath = "%s/.%s.link.%d_%d" % (s.albumAbs, s._name, os.getpid(),
                                         threading.get_ident())
        try:
            os.symlink(s.target(), tmpPath)
            os.replace(tmpPath, s.path())
        except OSError as e:
            try:
                if os.path.lexists(tmpPath):
                    os.remove(tmpPath)
            except OSError:
                pass
            if warnings is not None:
                s.albums.warn(warnings, "can't create link %s: %s" % (
                    s.path(), e), s.path())
            return False
        return True

    def remove(s):
        """Removes the symlink file; only our own link is removed (22.4.2).

        Returns:
            None
        Raises:
            PhotoError: the file is not a link to a blob of the storage,
                or it cannot be removed.
        """
        linkPath = s.path()
        try:
            if os.path.islink(linkPath):
                if s.albums._linkTargetBlobName(s.albumAbs, linkPath) is None:
                    raise PhotoError(
                        "link %s does not belong to the storage" % s._name)
            if os.path.lexists(linkPath):
                os.remove(linkPath)
        except PhotoError:
            raise
        except OSError as e:
            raise PhotoError("can't delete link %s: %s" % (s._name, e))

    def validate(s):
        """Checks that the symlink points at a blob of this storage.

        Returns:
            dict or None: the parsed target (blobName, kind, place) or
            None when the file is not a link to a blob.
        """
        return s.albums._linkTargetBlobName(s.albumAbs, s.path())

    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())
