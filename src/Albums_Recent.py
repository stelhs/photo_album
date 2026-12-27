from Exceptions import *
from common import *


class AlbumsRecent():
    """The "Recently added" section: the last folders with their files (17.17).

    Collects the folders of the storage that got new media last (by the
    moment the newest file was added), with the clickable path to each
    of them, who added the files and when, and a short list of the
    newest files of the folder to look at them at once.
    """
    # 17.17: how many folders the section shows and how many files of
    # one folder are given at once
    FOLDERS_LIMIT = 20
    FILES_LIMIT = 24

    def __init__(s, albums):
        """Binds the service to the albums collection.

        Args:
            albums (Albums): the collection to read.
        Returns:
            AlbumsRecent: the service object.
        """
        s._name = 'recent'
        s.albums = albums
        s.blobs = albums.blobs
        s.pa = albums.pa
        s.log = albums.log

    def name(s):
        return s._name

    def userLogin(s, userId):
        """The login of a user by its number (17.17).

        Args:
            userId (int or None): the number of the user, None when the
                record has no author.
        Returns:
            str: the login of the user, '' when it is unknown.
        """
        if userId is None:
            return ''
        try:
            return s.pa.users.userById(userId).login()
        except Exception:
            return ''

    def folders(s, limit=None, filesLimit=None, access=None):
        """The last folders that got new files (17.17).

        Args:
            limit (int or None): how many folders to return, the default
                is AlbumsRecent.FOLDERS_LIMIT.
            filesLimit (int or None): how many newest files of a folder
                to return, the default is AlbumsRecent.FILES_LIMIT.
            access (AlbumsAccess or None): the visibility rules.
        Returns:
            list: the rows of the folders, the newest first: path, name,
                displayPath, breadcrumbs, added, createdBy,
                createdByLogin, photoCount, videoCount, filesTotal,
                files (the newest ones) and more (how many are left).
        """
        access = s.albums.accessFor(access)
        limit = int(limit or AlbumsRecent.FOLDERS_LIMIT)
        filesLimit = int(filesLimit or AlbumsRecent.FILES_LIMIT)
        with s.albums.lock:
            albums = list(s.albums.albums.values())
        rows = []
        for album in albums:
            if not access.visible(album):
                continue
            row = s.folderRow(album, access, filesLimit)
            if row is None:
                continue
            rows.append(row)
        rows.sort(key=lambda item: (item.get('added') or 0,
                                    item.get('path') or ''), reverse=True)
        return rows[:limit]

    def folderRow(s, album, access, filesLimit):
        """One folder of the "Recently added" section (17.17).

        Args:
            album (Album): the folder of the storage.
            access (AlbumsAccess): the visibility rules of the user.
            filesLimit (int): how many newest files to return.
        Returns:
            dict or None: the row of the folder, None when the user may
                not see any of its files.
        """
        files = []
        for linkName, blobName in album.links.items():
            try:
                if not access.photoVisible(album, linkName):
                    continue
            except Exception:
                continue
            hash = blobName.split('.')[0]
            kind = s.blobs.kindOfBlob(blobName)
            meta = s.blobs.meta(hash, kind=kind)
            files.append({'name': linkName, 'hash': hash, 'kind': kind,
                          'added': meta.get('added'),
                          'createdBy': meta.get('createdBy'),
                          'size': meta.get('size', 0)})
        if not files:
            return None
        files.sort(key=lambda item: (item.get('added') or 0,
                                     item.get('name') or ''), reverse=True)
        newest = files[0]
        for item in files[:filesLimit]:
            item['createdByLogin'] = s.userLogin(item.get('createdBy'))
            hash = item['hash']
            if item['kind'] == 'video':
                item['poster'] = s.albums.posterUrl(hash)
                item['thumb'] = item['poster']
            else:
                item['thumb'] = '/api/media/%s?size=thumb' % hash
        photoCount = len([item for item in files
                          if item.get('kind') != 'video'])
        return {'path': album.path(),
                'name': album.title(),
                'displayPath': s.albums.displayPath(album.path()),
                'breadcrumbs': album.breadcrumbs(),
                'added': newest.get('added'),
                'createdBy': newest.get('createdBy'),
                'createdByLogin': s.userLogin(newest.get('createdBy')),
                'photoCount': photoCount,
                'videoCount': len(files) - photoCount,
                'filesTotal': len(files),
                'files': files[:filesLimit],
                'more': max(len(files) - filesLimit, 0)}

    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())
