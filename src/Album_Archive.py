from Exceptions import *
from common import *


class AlbumArchive():
    """One ZIP archive of one album (Album.Archive, 14.x, 27.x).

    The album packs its photos or its videos into a ZIP; the packing
    itself is done in the background by the archives service of the
    storage (Albums.Archives). This object is that archive as the album
    sees it: its id, its state, the link to download it and the way to
    remove it. Get one with Album.archive(), list them with
    Album.archives().
    """

    def __init__(s, album, state):
        """Wraps the stored state of one archive of the album.

        Args:
            album (Album): the album the archive was made from.
            state (dict): the archive row (id, kind, state, name,
                downloadUrl, sizes and progress).
        Returns:
            AlbumArchive: the new archive object of the album.
        """
        s.album = album
        s.albums = album.albums
        s._state = dict(state or {})
        s._name = str(s._state.get('id') or 'archive')

    def name(s):
        return s._name

    def id(s):
        """The id of the archive (32 hex digits)."""
        return s._state.get('id')

    def kind(s):
        """What is inside the archive: 'photos' or 'videos'."""
        return s._state.get('kind')

    def fileName(s):
        """The name of the ZIP file the user downloads."""
        return s._state.get('fileName') or s._state.get('name')

    def state(s):
        """The stored row of the archive (a copy).

        Returns:
            dict: id, kind, state ('building', 'ready', 'error'),
                path, subfolders, sizes, percent, message, error.
        """
        return dict(s._state)

    def archiveState(s):
        """The state of the packing: 'building', 'ready' or 'error'."""
        return s._state.get('state')

    def ready(s):
        """Whether the ZIP is packed and can be downloaded."""
        return s._state.get('state') == 'ready'

    def downloadUrl(s):
        """The API url that downloads the ZIP archive."""
        return s._state.get('downloadUrl')

    def zipPath(s):
        """The full path of the ZIP file on the disk."""
        return s.albums.archives().zipPath(s.id())

    def refresh(s):
        """Reads the current state of the archive again.

        Returns:
            AlbumArchive: the same object with the new state.
        """
        s._state = s.albums.archives().row(s.id())
        return s

    def remove(s, user=None, isAdmin=True):
        """Removes the archive: its ZIP and its state file.

        Args:
            user (UsersUser or None): the user who removes it.
            isAdmin (bool): True when the caller is an administrator
                (an administrator may remove any archive).
        Returns:
            None: the archive is gone.
        Raises:
            ArchiveNotFound: the archive does not exist anymore.
        """
        s.albums.archives().delete(s.id(), user=user, isAdmin=isAdmin)

    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())
