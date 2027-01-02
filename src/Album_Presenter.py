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
            for linkName in s.orderedLinks(album.links.keys()):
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

    def photoDict(s, linkName, compact=False, access=None):
        """One media row of the album (a photo or a video tile).

        Args:
            linkName (str): the name of the link in the album.
            compact (bool): True for the row of a list (todo5 2.2): only
                the fields the tile and the photo edit card read; the
                fields of the «Сведения» panel (blob, mime, added,
                updated, createdBy) are left out, they come from
                GET /api/media/<hash>/info.
            access (AlbumsAccess or None): the visibility and permission
                rules of the user; when it is given the row carries
                canDelete and canEdit (the pencil and the bin of the
                viewer, 11.3.2), None leaves them out.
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
            preview = poster
        else:
            thumb = '/api/media/%s?size=thumb' % hash
            # 21.2: the viewer shows the 1280 px preview, not the original
            preview = '/api/media/%s?size=preview' % hash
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
               # 11.2: who added the file - the caption under the tile
               'createdByLogin': s.albums.userLogin(meta.get('createdBy')),
               'url': '/api/media/%s' % hash,
               # 11.13: the direct address of the file (its blob name)
               'blobUrl': '/photos/%s' % blobName,
               'thumb': thumb,
               'preview': preview}
        if kind == 'video':
            row['poster'] = poster
            row['duration'] = meta.get('duration')
            row['codec'] = meta.get('codec')
            row['unknownContainer'] = bool(meta.get('unknownContainer'))
            # 12.8: the container of the video ("avi", "mkv", "mp4"):
            # the caption of the viewer names it together with the codec
            row['container'] = s.blobs.videoContainer(meta, ext)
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
        if compact:
            for name in ('blob', 'mime', 'added', 'updated', 'createdBy'):
                row.pop(name, None)
        if access is not None:
            # 11.3.2: the viewer shows the bin only to the author of the
            # photo and to the administrator, the pencil to those who may
            # change its description and tags (6.6)
            access = s.albums.accessFor(access)
            row['canDelete'] = access.canDeletePhoto(album, hash)
            row['canEdit'] = access.canEditPhotoMeta(hash)
        return row

    def mediaDate(s, album, linkName):
        """The shooting date of the media of a link (11.18).

        The date comes from the metadata of the file itself: the EXIF
        date of a photo (dateTaken) or the recording date of a video
        (dateRecorded). Both are ISO strings ("2017-10-23T20:16:54"),
        so the text order is the time order.

        Args:
            album (Album): the album that holds the link.
            linkName (str): the name of the link in the album.
        Returns:
            str: the ISO date of the file, "" when the metadata has no
                date.
        """
        blobName = album.links.get(linkName) or ''
        hash = str(blobName).split('.')[0]
        kind = s.blobs.kindOfBlob(blobName)
        meta = s.blobs.meta(hash, kind=kind)
        info = meta.get('video') if kind == 'video' else meta.get('exif')
        if not isinstance(info, dict):
            return ''
        key = 'dateRecorded' if kind == 'video' else 'dateTaken'
        return str(info.get(key) or '').strip()

    def mediaSortKey(s, album, linkName):
        """The display order of the media rows of an album (11.18).

        The owner's requirement: the photos and the videos of an album
        are shown by the shooting date of the file, the earliest first.
        A file without a date goes after the dated ones, by name.

        Args:
            album (Album): the album that holds the link.
            linkName (str): the name of the link in the album.
        Returns:
            tuple: (0 for a dated file, 1 for an undated one, the ISO
                date, the link name in lower case).
        """
        date = s.mediaDate(album, linkName)
        return (0 if date else 1, date, str(linkName).lower())

    def orderedLinks(s, linkNames, album=None):
        """The links of one kind of media in the display order (11.18).

        Args:
            linkNames (list): the link names of the album (photos or
                videos).
            album (Album or None): the album that holds the links; the
                own one of the presenter when None.
        Returns:
            list: the same names sorted by mediaSortKey: the earliest
                dates first, the files without a date at the end.
        """
        album = album or s.album
        return sorted(list(linkNames),
                      key=lambda name: s.mediaSortKey(album, name))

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

    def albumDict(s, photos=True, access=None, offset=0, limit=0):
        """The full JSON of the album page (todo5 2.1, 2.4).

        The rows of photos and of videos are given in portions: the
        phone page never asks for the rows of 456 photos at once (they
        were also sent twice: photos/videos and the field media, which
        is gone). *Total fields always carry the full counters, so the
        page shows «N фото» without loading every row.

        Args:
            photos (bool): include the rows of photos and videos.
            access (AlbumsAccess or None): the visibility rules; None
                means full access.
            offset (int): how many rows of each list to skip (0 for the
                first portion).
            limit (int): how many rows of each list to return; 0 means
                all rows (the console and the tests use it).
        Returns:
            dict: the album with its subalbums, the portion of media,
                breadcrumbs and the permissions of the user.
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
            photoLinks = []
            videoLinks = []
            for linkName in sorted(album.links.keys()):
                if not access.photoVisible(album, linkName):
                    continue
                blobName = album.links.get(linkName) or ''
                if s.blobs.kindOfBlob(blobName) == 'video':
                    videoLinks.append(linkName)
                else:
                    photoLinks.append(linkName)
            # 11.18: the rows of the page go by the shooting date of the
            # file, the earliest first (the owner's requirement)
            photoLinks = s.orderedLinks(photoLinks)
            videoLinks = s.orderedLinks(videoLinks)
            offset = max(int(offset or 0), 0)
            limit = int(limit or 0)
            data['photosTotal'] = len(photoLinks)
            data['videosTotal'] = len(videoLinks)
            data['mediaTotal'] = len(photoLinks) + len(videoLinks)
            data['offset'] = offset
            data['limit'] = limit
            data['photos'] = [s.photoDict(name, compact=True,
                                          access=access)
                              for name in s.sliceRows(photoLinks, offset,
                                                      limit)]
            data['videos'] = [s.photoDict(name, compact=True,
                                          access=access)
                              for name in s.sliceRows(videoLinks, offset,
                                                      limit)]
        # todo5 3.4: the archive toolbar blocks of the page came from a
        # second request (/api/archives) before the page was drawn; the
        # rows are small and cheap now (short cache of the service), so
        # the page gets them in one answer and one round trip
        data['archives'] = s.albums.archives().list(access)
        hidden = access.hiddenCounts(album)
        data['hiddenContent'] = bool(hidden['photos'] or hidden['folders'])
        data['hiddenPhotos'] = hidden['photos'] if access.isAdmin() else None
        data['hiddenFolders'] = (hidden['folders'] if access.isAdmin()
                                 else None)
        # 11.24/11.25: the tile "Смотреть всё" of the folder page: the
        # number of the photos and of the videos of the subfolders and
        # the cover of them
        if data.get('childCount'):
            info = album.deepMediaInfo(access)
            data['allPhotosCount'] = info['photos']
            data['allVideosCount'] = info['videos']
            data['allMediaCount'] = info['photos'] + info['videos']
            data['allCover'] = info['cover']
        else:
            data['allPhotosCount'] = 0
            data['allVideosCount'] = 0
            data['allMediaCount'] = 0
            data['allCover'] = None
        data['canModify'] = access.canModifyFolder(album)
        data['canCreate'] = access.canCreate(album.path())
        data['canUpload'] = data['canCreate']
        data['isAdmin'] = access.isAdmin()
        data['readOnly'] = access.readOnly()
        return data

    @staticmethod
    def sliceRows(rows, offset, limit):
        """One portion of a list (todo5 2.4).

        Args:
            rows (list): the full ordered list of link names.
            offset (int): how many rows to skip.
            limit (int): how many rows to return; 0 means all.
        Returns:
            list: the requested portion of the list.
        """
        if limit <= 0:
            return rows[offset:]
        return rows[offset:offset + limit]

    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())
