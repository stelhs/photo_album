import os

from Exceptions import *
from common import *


class AlbumPresenter():
    """The JSON presenter of one album (Album.Presenter, 27.x).

    Turns one album into the dictionaries the API answers with:
    photoDict (a tile of a photo or a video), albumBrief (a row of an
    album list), albumDict (the whole album page with its subalbums
    and media) and albumCover (the cover of the album). Raw
    dictionaries live only at this boundary: the domain objects stay
    objects everywhere else.
    """

    def __init__(s, album):
        """Binds the presenter to one album.

        Args:
            album (Album): the album to present.
        Returns:
            AlbumPresenter: the new presenter of that album.
        """
        s._name = 'presenter'
        s.album = album
        s.albums = album.albums
        s.blobs = album.albums.blobs
        s.conf = album.conf
        s.log = album.log

    def name(s):
        return s._name

    def albumCover(s, access=None):
        """The cover of the album: its first visible photo (8.5).

        The first visible photo of the album wins; when the album has
        no visible photo, the cover of its first visible subalbum (by
        name) is taken, recursively.

        Args:
            access (AlbumsAccess or None): the visibility rules; None
                means full access.
        Returns:
            str or None: the url of the cover thumbnail, None when the
                album has no visible photo at all.
        """
        access = s.albums.accessFor(access)
        album = s.album
        for kind in ('photo', 'video'):
            for linkName in sorted(album.links.keys()):
                blobName = album.links.get(linkName) or ''
                if s.blobs.kindOfBlob(blobName) != kind:
                    continue
                if access.photoVisible(album, linkName):
                    return s.photoDict(linkName)['thumb']
        for child in album.children():
            if access.visible(child):
                cover = child.presenter().albumCover(access)
                if cover:
                    return cover
        return None

    def photoDict(s, linkName):
        """One media row of the album (a photo or a video tile).

        Args:
            linkName (str): the name of the link in the album.
        Returns:
            dict: the JSON row of the tile (hash, kind, name, size,
                urls, tags, description, exif or video summary).
        Raises:
            PhotoNotFound: the album has no link with that name.
        """
        album = s.album
        blobName = album.links.get(linkName)
        if not blobName:
            raise PhotoNotFound("photo %s is not found in folder /%s" % (
                                linkName, album.path()))
        hash = blobName.split('.')[0]
        kind = s.blobs.kindOfBlob(blobName)
        meta = s.blobs.meta(hash, kind=kind)
        if kind == 'photo' and (not meta.get('width') or
                                 not meta.get('height')):
            # 4.4: photos uploaded before the fix have no size -
            # restore it once so the viewer keeps the aspect ratio
            meta = s.blobs.fillPhotoSize(hash, meta, kind=kind)
        ext = os.path.splitext(blobName)[1].lstrip('.')
        poster = None
        if kind == 'video':
            poster = s.albums.posterUrl(hash)
            thumb = poster
        else:
            thumb = '/api/media/%s?size=thumb' % hash
        row = {'hash': hash,
               'blob': blobName,
               'kind': kind,
               'name': linkName,
               'origName': meta.get('origName') or linkName,
               'mime': meta.get('mime') or s.blobs.mimeByExt(ext),
               'size': meta.get('size', 0),
               'width': meta.get('width'),
               'height': meta.get('height'),
               'added': meta.get('added'),
               'updated': meta.get('updated'),
               'description': meta.get('description', ''),
               'tags': meta.get('tags', []),
               'privacy': meta.get('privacy', 'public'),
               'createdBy': meta.get('createdBy'),
               'url': '/api/media/%s' % hash,
               'thumb': thumb}
        if kind == 'video':
            row['poster'] = poster
            row['duration'] = meta.get('duration')
            row['codec'] = meta.get('codec')
            row['unknownContainer'] = bool(meta.get('unknownContainer'))
        # 5.11: a short summary of the exif/video block - the full
        # block is served by GET /api/media/{hash}/info
        info = meta.get('video') if kind == 'video' else meta.get('exif')
        if not isinstance(info, dict):
            info = {}
        row['hasMeta'] = bool(info)
        row['cameraMake'] = info.get('cameraMake')
        row['cameraModel'] = info.get('cameraModel')
        if kind == 'video':
            row['dateRecorded'] = info.get('dateRecorded')
        else:
            row['dateTaken'] = info.get('dateTaken')
        return row

    def albumBrief(s, access=None):
        """The short JSON form of the album (a row of an album list).

        Args:
            access (AlbumsAccess or None): the visibility rules; None
                means full access.
        Returns:
            dict: path, name, counters, cover and the fields of the
                album (a row of the album list).
        """
        access = s.albums.accessFor(access)
        album = s.album
        children = [child for child in album.children()
                    if access.visible(child)]
        photoCount = 0
        videoCount = 0
        for linkName, blobName in album.links.items():
            if not access.photoVisible(album, linkName):
                continue
            if s.blobs.kindOfBlob(blobName) == 'video':
                videoCount += 1
            else:
                photoCount += 1
        return {'path': album.path(),
                'parentPath': album.parentPath(),
                'dirName': album.dirName(),
                'name': album.title(),
                'displayPath': s.albums.displayPath(album.path()),
                'description': album.description(),
                'tags': album.tags(),
                'privacy': album.privacy(),
                'createdBy': album.createdBy(),
                'photoCount': photoCount,
                'videoCount': videoCount,
                'mediaCount': photoCount + videoCount,
                'videoSize': album.videoSize(access),
                'childCount': len(children),
                'cover': s.albumCover(access)}

    def albumDict(s, photos=True, access=None):
        """The full JSON of the album page.

        Args:
            photos (bool): include the rows of photos and videos.
            access (AlbumsAccess or None): the visibility rules; None
                means full access.
        Returns:
            dict: the album with its subalbums, media, breadcrumbs and
                the permissions of the user.
        """
        access = s.albums.accessFor(access)
        album = s.album
        data = s.albumBrief(access)
        data['shareToken'] = album.shareToken()
        data['shareExpired'] = album.shareExpired()
        data['shareSubfolders'] = album.shareSubfolders()
        data['shareActive'] = album.shareActive()
        data['breadcrumbs'] = album.breadcrumbs()
        data['folders'] = [child.presenter().albumBrief(access)
                           for child in album.children()
                           if access.visible(child)]
        if photos:
            photoRows = []
            videoRows = []
            for linkName in sorted(album.links.keys()):
                if not access.photoVisible(album, linkName):
                    continue
                row = s.photoDict(linkName)
                if row['kind'] == 'video':
                    videoRows.append(row)
                else:
                    photoRows.append(row)
            data['photos'] = photoRows
            data['videos'] = videoRows
            data['media'] = sorted(photoRows + videoRows,
                                   key=lambda row: row['name'].lower())
        hidden = access.hiddenCounts(album)
        data['hiddenContent'] = bool(hidden['photos'] or hidden['folders'])
        data['hiddenPhotos'] = hidden['photos'] if access.isAdmin() else None
        data['hiddenFolders'] = (hidden['folders'] if access.isAdmin()
                                 else None)
        data['canModify'] = access.canModifyFolder(album)
        data['canCreate'] = access.canCreate(album.path())
        data['canUpload'] = data['canCreate']
        data['isAdmin'] = access.isAdmin()
        data['readOnly'] = access.readOnly()
        return data

    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())
