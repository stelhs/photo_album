import os
import json
import shutil

from Exceptions import *
from common import *


class AlbumFolder():
    """The directory of one album on the disk (Album.Folder, 27.x).

    An album is a directory storage/albums/<slug path>. This part knows
    the paths of that directory, reads and writes its metadata.json and
    creates, renames or removes the directory itself. What the album
    means (display name, description, tags, privacy, sharing, links) is
    kept by the album itself (src/Album.py); the files of the links are
    owned by Album.Link (src/Album_Link.py).
    """

    def __init__(s, album):
        """Binds the folder part to its album.

        Args:
            album (Album): the album that owns this directory.
        Returns:
            AlbumFolder: the new part object.
        """
        s._name = 'folder'
        s.album = album
        s.albums = album.albums
        s.log = album.log

    def name(s):
        return s._name

    def path(s):
        """The slug path of the album directory ("bunkery/granit").

        Returns:
            str: the path of the album relative to storage/albums.
        """
        return s.album.path()

    def dirName(s):
        """The name of the album directory on the disk ("granit").

        Returns:
            str: the last segment of the slug path.
        """
        return os.path.basename(s.album.path())

    def parentDirPath(s):
        """The slug path of the parent album ("" for a root album).

        Returns:
            str: the path of the parent album or an empty string.
        """
        path = s.album.path()
        if '/' in path:
            return path.rsplit('/', 1)[0]
        return ''

    def absPath(s):
        """The full path of the album directory on the disk.

        Returns:
            str: "<storage>/albums/<slug path>".
        """
        return "%s/%s" % (s.albums.dirPath(), s.album.path())

    def metaPath(s):
        """The full path of the metadata.json file of the album.

        Returns:
            str: "<album directory>/metadata.json".
        """
        return "%s/metadata.json" % s.absPath()

    def exists(s):
        """Whether the directory of the album is on the disk.

        Returns:
            bool: True when the directory exists.
        """
        return os.path.isdir(s.absPath())

    def readMeta(s):
        """Reads metadata.json of the album from the disk.

        A broken file is moved aside (".broken.<time>") and reported to
        the log, so the album starts with the default fields.

        Returns:
            dict or None: the fields of metadata.json, None when the
                file is absent or broken.
        """
        metaPath = s.metaPath()
        if not os.path.isfile(metaPath):
            return None
        try:
            data = json.loads(fileGetContent(metaPath))
        except (FileError, json.JSONDecodeError, ValueError) as e:
            # 22.11.4: the broken file is kept as metadata.json.broken.<time>
            # so that nothing is lost, the album starts with the defaults
            s.log.err("metadata.json of /%s is broken: %s" % (
                s.album.path(), e))
            try:
                os.replace(metaPath, "%s.broken.%d" % (metaPath, now()))
            except OSError:
                pass
            return None
        if not isinstance(data, dict):
            s.log.err("metadata.json of /%s has a wrong format" % (
                s.album.path()))
            return None
        return data

    def writeMeta(s, data):
        """Writes the fields of the album into its metadata.json.

        Args:
            data (dict): the fields (Album.metaDict()).
        """
        path = s.metaPath()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        s.albums.writeJson(path, data)

    def create(s):
        """Creates the album directory on the disk.

        Raises:
            AlbumError: the directory cannot be created (no rights, a
                file with that name is in the way).
        """
        try:
            os.makedirs(s.absPath(), exist_ok=False)
        except OSError as e:
            raise AlbumError("can't create folder %s: %s" % (
                s.absPath(), e))

    def ensure(s):
        """Makes sure the album directory exists on the disk.

        Raises:
            AlbumError: the directory cannot be created.
        """
        try:
            os.makedirs(s.absPath(), exist_ok=True)
        except OSError as e:
            raise AlbumError("can't create folder %s: %s" % (
                s.absPath(), e))

    def rename(s, newAbsPath):
        """Moves the album directory to another place on the disk.

        Args:
            newAbsPath (str): the new full path of the directory.
        Raises:
            AlbumError: the directory cannot be moved.
        """
        try:
            os.replace(s.absPath(), newAbsPath)
        except OSError as e:
            raise AlbumError("can't move folder: %s" % e)

    def removeTree(s):
        """Removes the album directory with everything inside.

        Raises:
            AlbumError: the directory cannot be removed.
        """
        try:
            shutil.rmtree(s.absPath())
        except OSError as e:
            s.log.err("can't remove folder %s: %s" % (s.absPath(), e))
            raise AlbumError("can't delete folder: %s" % e)

    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())
