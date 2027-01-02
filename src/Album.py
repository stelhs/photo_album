import os
import uuid
import threading

from Exceptions import *
from common import *


class Album():
    """One album of the storage: the entity of the album tree (27.x).

    An album is a directory of storage/albums/<slug path> with its own
    metadata.json (display name, description, tags, privacy, sharing),
    the links to the media blobs (Album.Links) and the relations with
    the neighbouring albums: parent() and children(). Every album knows
    its parent and its subalbums itself, so the tree of albums is built
    from the albums, not by a separate tree object.

    The parts of an album live next to it in their own files and are
    reached as Album.<Part> (27.x, section 20 of the design rules):

      Album.Folder    (src/Album_Folder.py)    the directory on the disk:
                                               paths, metadata.json, make,
                                               rename, remove
      Album.Archive   (src/Album_Archive.py)   the ZIP archive of the album
      Album.Presenter (src/Album_Presenter.py) the JSON of the album page
      Album.Link      (src/Album_Link.py)      one link: the symlink to a
                                               blob inside the folder
      Album.Links     (src/Album_Links.py)     the links of the album
      Album.Meta      (src/Album_Meta.py)      the metadata of a media blob
                                               (<hash>.json)
      Album.Tags      (src/Album_Tags.py)      the tags of an album or of a
                                               media blob
      Album.Privacy   (src/Album_Privacy.py)   the privacy level
      Album.Blob      (src/Album_Blob.py)      the base of the media
      Album.Photo     (src/Album_Photo.py)     a photo: a media blob with
                                               image properties
      Album.Video     (src/Album_Video.py)     a video: a media blob with
                                               video properties

    The collection that owns the albums is Albums (src/Albums.py): it
    creates and deletes albums, moves them to another parent, and keeps
    the map of all albums of the storage.
    """

    def __init__(s, albums, path, meta=None):
        """Creates the album object of one directory of the storage.

        Args:
            albums (Albums): the collection that owns the album.
            path (str): the slug path of the album ("bunkery/granit");
                an empty path is the storage root, it is not an album.
            meta (dict or None): the fields of metadata.json; when None
                the album starts with the default fields.
        Returns:
            Album: the new album object.
        """
        s.albums = albums
        s.pa = albums.pa
        s.conf = albums.conf
        s.log = albums.log
        s._lock = threading.RLock()
        s._path = str(path or '')
        # the tree of albums: every album points at its parent and keeps
        # the list of its children (Albums.linkTree wires them up)
        s._parent = None
        s._children = []
        s._presenter = None
        # _name is the name of the album directory (a latin slug, the
        # same as the folder on the disk); _title is the display name
        # the interface shows (Russian, from metadata.json "name")
        s._name = os.path.basename(s._path) if s._path else ''
        s._title = s._name
        s._description = ''
        s._tags = []
        s._shareToken = None
        s._shareExpired = None
        s._shareSubfolders = True
        s._shareCreatedBy = None
        s._shareCreated = None
        s._createdBy = None
        s._privacy = 'public'
        # the directory of the album on the disk and its metadata.json
        s.folder = Album.Folder(s)
        # link name -> blob file name (Album.Links)
        s.links = Album.Links(s)
        if isinstance(meta, dict):
            s.loadMeta(meta)

    # ----- path of the album -----

    def path(s):
        """The slug path of the album ("bunkery/granit").

        Returns:
            str: the path relative to storage/albums.
        """
        return s._path

    def setPath(s, path):
        """Sets a new slug path (used when the album is renamed or moved).

        The name of the album (name()) follows the last segment of the
        path: the album is its directory on the disk.

        Args:
            path (str): the new slug path of the album.
        """
        with s._lock:
            s._path = str(path or '')
            s._name = os.path.basename(s._path) if s._path else ''

    def parentPath(s):
        """The slug path of the parent album ("" for a root album).

        Returns:
            str: the slug path of the parent or an empty string.
        """
        return s.folder.parentDirPath()

    def dirName(s):
        """The name of the album directory on the disk ("granit").

        The same as name(): an album is named by its directory.

        Returns:
            str: the last segment of the slug path.
        """
        return s.name()

    def absPath(s):
        """The full path of the album directory on the disk.

        Returns:
            str: "<storage>/albums/<slug path>".
        """
        return s.folder.absPath()

    def metaPath(s):
        """The full path of the metadata.json file of the album.

        Returns:
            str: "<album directory>/metadata.json".
        """
        return s.folder.metaPath()

    # ----- metadata.json: the fields of the album -----

    def loadMeta(s, data):
        """Reads the fields of the album out of a metadata dictionary.

        Unknown values are dropped: a broken or old metadata.json gives
        the album the default fields instead of an error.

        Args:
            data (dict): the content of metadata.json.
        """
        if data.get('name') is not None:
            s._title = str(data.get('name')).strip() or s._name
        if data.get('description') is not None:
            s._description = str(data.get('description'))
        if data.get('tags') is not None:
            s._tags = [str(tag).strip()
                       for tag in data.get('tags', []) if str(tag).strip()]
        s._shareToken = data.get('shareToken') or None
        expired = data.get('shareExpired')
        try:
            s._shareExpired = int(expired) if expired is not None else None
        except (TypeError, ValueError):
            s._shareExpired = None
        s._shareSubfolders = bool(data.get('shareSubfolders', True))
        shareCreatedBy = data.get('shareCreatedBy')
        try:
            s._shareCreatedBy = (int(shareCreatedBy)
                                 if shareCreatedBy is not None else None)
        except (TypeError, ValueError):
            s._shareCreatedBy = None
        shareCreated = data.get('shareCreated')
        try:
            s._shareCreated = (int(shareCreated)
                               if shareCreated is not None else None)
        except (TypeError, ValueError):
            s._shareCreated = None
        createdBy = data.get('createdBy')
        try:
            s._createdBy = int(createdBy) if createdBy is not None else None
        except (TypeError, ValueError):
            s._createdBy = None
        s._privacy = Album.Privacy(data.get('privacy'))

    def metaDict(s):
        """The fields of the album as they go to metadata.json.

        Returns:
            dict: name, description, tags, share settings, author and
                privacy of the album.
        """
        return {'name': s._title,
                'description': s._description,
                'tags': s.tags().toList(),
                'shareToken': s._shareToken,
                'shareExpired': s._shareExpired,
                'shareSubfolders': s._shareSubfolders,
                'shareCreatedBy': s._shareCreatedBy,
                'shareCreated': s._shareCreated,
                'createdBy': s._createdBy,
                'privacy': s._privacy}

    def saveMeta(s):
        """Writes the fields of the album into its metadata.json.

        Only metadata.json is written here; the links of the album are
        the symlink files themselves (see Album.Link).
        """
        with s._lock:
            s.folder.writeMeta(s.metaDict())

    def name(s):
        """The name of the album: the latin directory on the disk.

        This is the slug name ("granit"): it is what Albums.byName()
        takes as a part of the path ("bunkery/granit"). The name shown
        in the interface is title().

        Returns:
            str: the last segment of the slug path of the album.
        """
        return s._name

    def title(s):
        """The display name of the album: what the interface shows.

        It is the Russian (human) name of the album from metadata.json
        ("name"); the directory on the disk is its latin slug (name()).

        Returns:
            str: the title of the album, the slug name when the
                metadata has no title.
        """
        return s._title

    def setTitle(s, title):
        """Sets the display name of the album (shown in the interface).

        The directory on the disk is renamed separately (Albums renames
        it when the slug of the title changes).

        Args:
            title (str): the new display name of the album.
        """
        with s._lock:
            s._title = str(title)

    def description(s):
        return s._description

    def setDescription(s, description):
        """Sets the description of the album.

        Args:
            description (str): the new description text.
        """
        with s._lock:
            s._description = str(description)

    def tags(s):
        """The tags of the album (an Album.Tags value object).

        Returns:
            AlbumTags: the tags in the order they were given.
        """
        return Album.Tags(s._tags)

    def setTags(s, tags):
        """Replaces the tags of the album.

        Args:
            tags (list or str): the new tags (a list or a line with
                commas); they are normalized by Album.Tags.
        """
        with s._lock:
            s._tags = Album.Tags(tags).toList()

    def shareToken(s):
        return s._shareToken

    def setShareToken(s, token):
        """Sets the public link token of the album.

        Args:
            token (str or None): the random token of the public link,
                None when the album is not shared.
        """
        with s._lock:
            s._shareToken = token

    def shareExpired(s):
        return s._shareExpired

    def setShareExpired(s, expired):
        """Sets the moment the public link stops working.

        Args:
            expired (int or None): unix time of the end of the link; 0
                means "without a time limit", None means "not shared".
        """
        with s._lock:
            if expired is None:
                s._shareExpired = None
            else:
                s._shareExpired = int(expired)

    def shareSubfolders(s):
        return s._shareSubfolders

    def setShareSubfolders(s, value):
        """Sets whether the public link shows the subalbums too.

        Args:
            value (bool): True to show the subalbums of the album.
        """
        with s._lock:
            s._shareSubfolders = bool(value)

    def shareCreatedBy(s):
        return s._shareCreatedBy

    def setShareCreatedBy(s, value):
        """Sets the author of the public link of the album.

        Args:
            value (int or None): the id of the user who opened the link.
        """
        with s._lock:
            s._shareCreatedBy = value

    def shareCreated(s):
        return s._shareCreated

    def setShareCreated(s, value):
        """Sets the moment the public link of the album was opened.

        Args:
            value (int or None): unix time of the moment.
        """
        with s._lock:
            s._shareCreated = value

    def createdBy(s):
        return s._createdBy

    def setCreatedBy(s, createdBy):
        """Sets the author of the album.

        Args:
            createdBy (int or None): the id of the user who created the
                album.
        """
        with s._lock:
            s._createdBy = createdBy

    def privacy(s):
        """The privacy level of the album.

        Returns:
            AlbumPrivacy: public, private or superPrivate.
        """
        return Album.Privacy(s._privacy)

    def setPrivacy(s, privacy):
        """Sets the privacy level of the album.

        Args:
            privacy (str): "public", "private" or "superPrivate".
        Raises:
            AlbumError: the value is not one of the three levels.
        """
        privacy = str(privacy or 'public')
        if privacy not in Album.Privacy.LEVELS:
            raise AlbumError("invalid privacy level: %s" % privacy)
        with s._lock:
            s._privacy = Album.Privacy(privacy)

    # ----- the tree of albums: parent and children -----

    def parent(s):
        """The parent album of this album.

        Returns:
            Album or None: the album above this one, None for a top level
                album.
        """
        return s._parent

    def children(s):
        """The subalbums of this album.

        Returns:
            list: Album objects of the next level, sorted by their
                display names.
        """
        rows = list(s._children)
        rows.sort(key=lambda album: album.title().lower())
        return rows

    def setParent(s, parent):
        """Moves the album (with its subalbums) into another parent.

        The album changes its place on the disk and its slug path: this
        is the directory move of Albums.updateAlbum(parentPath=...).

        Args:
            parent (Album, str or None): the new parent album, its slug
                path or None/"" for the top level of the storage.
        Returns:
            Album: the same album after the move (its path changed).
        Raises:
            AlbumError: the album is moved into itself or into one of
                its own subalbums.
        """
        if parent is None:
            parentPath = ''
        elif isinstance(parent, Album):
            parentPath = parent.path()
        else:
            parentPath = str(parent)
        return s.albums.updateAlbum(s._path, parentPath=parentPath)

    def attachTo(s, parent):
        """Remembers the parent album (wiring, called by Albums).

        Args:
            parent (Album or None): the album above this one.
        """
        s._parent = parent

    def addChild(s, child):
        """Adds a subalbum to the children of this album (wiring).

        Args:
            child (Album): the subalbum of this album.
        """
        if child not in s._children:
            s._children.append(child)

    def removeChild(s, child):
        """Removes a subalbum from the children of this album (wiring).

        Args:
            child (Album): the subalbum that is no longer inside.
        """
        if child in s._children:
            s._children.remove(child)

    def clearChildren(s):
        """Forgets all subalbums of this album (before rewiring)."""
        s._children = []

    def subtree(s):
        """This album and all its subalbums, recursively.

        Returns:
            list: Album objects of the whole subtree, this album first.
        """
        rows = [s]
        for child in s.children():
            rows.extend(child.subtree())
        return rows

    def deepMediaLinks(s, access=None):
        """All photos and videos of this album and its subfolders (11.25).

        The walk of the "view all" page and of its viewer: this album
        first, then the subfolders one by one (children sorted by their
        names); inside a folder the photos go by the shooting date of
        the file, then the videos by their date (the same order as the
        folder page shows them). A folder the user cannot see (and its
        whole subtree) is skipped.

        Args:
            access (AlbumsAccess or None): the visibility rules of the
                user; None means full access.
        Returns:
            list: tuples (Album, "photo" or "video", linkName) in the
                display order.
        """
        access = s.albums.accessFor(access)
        rows = []

        def walk(album):
            if not access.visible(album):
                return
            byKind = {'photo': [], 'video': []}
            for linkName in sorted(album.links.keys()):
                if not access.photoVisible(album, linkName):
                    continue
                blobName = album.links.get(linkName) or ''
                kind = s.albums.blobs.kindOfBlob(blobName)
                if kind in byKind:
                    byKind[kind].append(linkName)
            presenter = album.presenter()
            for kind in ('photo', 'video'):
                for linkName in presenter.orderedLinks(byKind[kind]):
                    rows.append((album, kind, linkName))
            for child in album.children():
                walk(child)

        walk(s)
        return rows

    def deepPhotoLinks(s, access=None):
        """All photos of this album and its subfolders (11.24).

        The order of the walk of the "view all" mode: the photos of
        this album first, then the subfolders one by one (children
        sorted by their names), and inside a folder the photos go by the
        shooting date of the file (the same order as the folder page).
        A folder the user cannot see (and its whole subtree) is skipped,
        videos are not listed: the mode is about the photos.

        Args:
            access (AlbumsAccess or None): the visibility rules of the
                user; None means full access.
        Returns:
            list: tuples (Album, linkName) in the display order.
        """
        rows = []
        for album, kind, linkName in s.deepMediaLinks(access):
            if kind == 'photo':
                rows.append((album, linkName))
        return rows

    def deepVideoLinks(s, access=None):
        """All videos of this album and its subfolders (11.25).

        The same walk as deepMediaLinks (the folder first, the subfolders
        by their names, the videos of a folder by their date), videos
        only: the viewer of the "view all" page lists them.

        Args:
            access (AlbumsAccess or None): the visibility rules of the
                user; None means full access.
        Returns:
            list: tuples (Album, linkName) in the display order.
        """
        rows = []
        for album, kind, linkName in s.deepMediaLinks(access):
            if kind == 'video':
                rows.append((album, linkName))
        return rows

    def deepMediaInfo(s, access=None):
        """How many photos and videos the subfolders keep and their cover
        (11.25).

        The light walk for the tile "Смотреть всё": no rows are built, only
        the counts of the photos and of the videos of the subfolders (the
        album itself is not counted - its own media are right there on the
        page) and the thumbnail of the first found media of a subfolder,
        which becomes the background of the tile.

        Args:
            access (AlbumsAccess or None): the visibility rules of the
                user; None means full access.
        Returns:
            dict: {"photos": int, "videos": int, "cover": str or None}.
        """
        access = s.albums.accessFor(access)
        found = {'photos': 0, 'videos': 0, 'album': None, 'name': None}

        def walk(album):
            if not access.visible(album):
                return
            for linkName in sorted(album.links.keys()):
                if not access.photoVisible(album, linkName):
                    continue
                blobName = album.links.get(linkName) or ''
                kind = s.albums.blobs.kindOfBlob(blobName)
                if kind == 'photo':
                    found['photos'] += 1
                elif kind == 'video':
                    found['videos'] += 1
                else:
                    continue
                if found['name'] is None:
                    found['album'] = album
                    found['name'] = linkName
            for child in album.children():
                walk(child)

        for child in s.children():
            walk(child)
        cover = None
        if found['name'] is not None:
            row = found['album'].presenter().photoDict(
                found['name'], compact=True, access=access)
            cover = row.get('thumb')
        return {'photos': found['photos'], 'videos': found['videos'],
                'cover': cover}

    def deepPhotosInfo(s, access=None):
        """How many photos the subfolders keep and the cover of them.

        The light walk for the tile "Смотреть всё" of the folder page:
        no rows are built, only the number of the photos of the
        subfolders (the album itself is not counted - its own photos are
        right there on the page) and the thumbnail of the first found
        photo of a subfolder, which becomes the background of the tile.

        Args:
            access (AlbumsAccess or None): the visibility rules of the
                user; None means full access.
        Returns:
            tuple: (int count, str or None thumb address of the cover).
        """
        access = s.albums.accessFor(access)
        found = {'count': 0, 'album': None, 'name': None}

        def walk(album):
            if not access.visible(album):
                return
            for linkName in sorted(album.links.keys()):
                if not access.photoVisible(album, linkName):
                    continue
                blobName = album.links.get(linkName) or ''
                if s.albums.blobs.kindOfBlob(blobName) == 'video':
                    continue
                found['count'] += 1
                if found['name'] is None:
                    found['album'] = album
                    found['name'] = linkName
            for child in album.children():
                walk(child)

        for child in s.children():
            walk(child)
        cover = None
        if found['name'] is not None:
            row = found['album'].presenter().photoDict(
                found['name'], compact=True, access=access)
            cover = row.get('thumb')
        return found['count'], cover

    def breadcrumbs(s):
        """The path from the root of the storage down to this album.

        Returns:
            list: dictionaries {'name': display name, 'path': slug path}
                for every level, the root of the storage is not included.
        """
        rows = []
        parts = s.path().split('/') if s.path() else []
        for i in range(len(parts)):
            subPath = '/'.join(parts[:i + 1])
            row = s.albums.albums.get(subPath)
            rows.append({'name': row.title() if row else parts[i],
                         'path': subPath})
        return rows

    def depth(s):
        """How deep the album is in the tree of albums.

        Returns:
            int: 0 for a top level album, 1 for its subalbum and so on.
        """
        return len([part for part in s.path().split('/') if part]) - 1

    # ----- the links of the album and its media -----

    def linkHash(s, linkName):
        """The hash of the blob behind one link of the album.

        Args:
            linkName (str): the name of the link inside the album.
        Returns:
            str or None: the sha256 hash of the blob, None when the
                album has no such link.
        """
        blobName = s.links.get(linkName)
        if not blobName:
            return None
        return blobName.split('.')[0]

    def blobHashes(s):
        """The hashes of all blobs the album links to.

        Returns:
            list: sha256 hashes, one per link (a blob may be linked
                more than once).
        """
        return [blobName.split('.')[0] for blobName in s.links.values()]

    def hasBlob(s, blobName):
        """Whether the album links to a blob with that file name.

        Args:
            blobName (str): the file name of the blob ("<hash>.jpg").
        Returns:
            bool: True when the album has a link to that blob.
        """
        return blobName in s.links.values()

    def linkForBlob(s, blobName):
        """The link of this album that points to a blob (17.18).

        One blob is linked by one symlink per album: a second link to
        the same blob would only double the same photo in the folder.
        Every path that adds a link asks this first.

        Args:
            blobName (str): the file name of the blob ("<hash>.jpg").
        Returns:
            str or None: the name of the existing link, None when the
                album has no link to that blob.
        """
        for name, linkedBlob in s.links.items():
            if linkedBlob == blobName:
                return name
        return None

    def uploadMedia(s, origName, readChunk, contentLength=0, mime='',
                    createdBy=None):
        """Puts one media file (photo or video) into this album.

        The file comes as a stream (7.4.2): the caller gives a function
        that reads the next chunk, so a big video does not have to fit
        into memory. The kind of media is decided by the content of the
        file, not by its name.

        Args:
            origName (str): the name of the link the user wants; it is
                cleaned to a safe link name.
            readChunk (callable): reads the next chunk of the body:
                readChunk(size) returns bytes, b'' at the end.
            contentLength (int): the size of the file in bytes (0 when
                unknown).
            mime (str): the content type declared by the client ("" when
                unknown: the type is sniffed from the content).
            createdBy (int or None): the id of the user who uploads.
        Returns:
            dict: the tile row of the new link (AlbumPresenter.photoDict)
                with 'link' (the link name) and 'duplicate' (True when
                the album already had this very blob).
        Raises:
            UploadError: not a photo or a video, too big, no free space.
            PhotoError: the link file cannot be created.
        """
        # 7.4/7.5: streaming upload of one media file into the album;
        # returns the media row plus link and duplicate flags
        linkNameOrig = s.albums.cleanLinkName(origName or 'media')
        # 22.12: receiving a file (network + writing to .tmp) goes
        # WITHOUT the common lock: otherwise a big video upload would
        # block every other albums request
        result = s.albums.blobs.importStream(readChunk, contentLength,
                                             linkNameOrig, mime,
                                             createdBy)
        blobName = result['blobName']
        with s.albums.lock:
            row = None
            for linkName, linkedBlob in s.links.items():
                if linkedBlob == blobName:
                    row = s.presenter().photoDict(linkName)
                    break
            if row is None:
                linkName = s.albums.uniqueLinkName(linkNameOrig, s.links)
                if not s.albums._createSymlink(s, linkName, blobName):
                    raise PhotoError("can't create link %s" % linkName)
                s.links[linkName] = blobName
                row = s.presenter().photoDict(linkName)
            s.albums.saveTree()
            s.albums.saveLinkMap()
            s.albums.blobs.recalcMetadataFile(result['kind'])
            row['duplicate'] = bool(result['duplicate'])
            row['link'] = row['name']
            return row

    def linkBlob(s, hash, origName, createdBy=None):
        """Links a blob that is already in the storage (13.4.4).

        The file is not uploaded again: the client sends only the hash of
        a file the storage already has, and the folder gets a link to
        that very blob (17.18: one blob is linked by one symlink per
        album).

        Args:
            hash (str): the sha256 hash of the file content.
            origName (str): the name of the link the user wants; it is
                cleaned to a safe link name.
            createdBy (int or None): the id of the user who uploads (the
                blob keeps its own author, the link has none).
        Returns:
            dict: the tile row of the link (AlbumPresenter.photoDict)
                with 'link' and 'duplicate' (True: the album already had
                this very blob).
        Raises:
            BlobHashError: the hash is not a sha256 hash.
            BlobNotFound: the storage has no blob with that hash.
            PhotoError: the link file cannot be created.
        """
        value = Album.Blob.Hash.parse(str(hash or '').strip().lower())
        if value is None:
            raise BlobHashError("not a blob hash: %s" % hash)
        blobName = s.albums.blobs.blobNameByHash(str(value))
        if not blobName:
            # 29.12: the hash of an old video that was converted here
            # points at the converted blob (convertedFrom in its meta)
            converted = s.albums.blobs.convertedSuccessor(str(value))
            if converted:
                blobName = converted
        if not blobName:
            raise BlobNotFound("blob %s is not in the storage" % value)
        kind = s.albums.blobs.kindOfBlob(blobName)
        linkNameOrig = s.albums.cleanLinkName(origName or 'media')
        with s.albums.lock:
            linkName = s.linkForBlob(blobName)
            if linkName is None:
                linkName = s.albums.uniqueLinkName(linkNameOrig, s.links)
                if not s.albums._createSymlink(s, linkName, blobName):
                    raise PhotoError("can't create link %s" % linkName)
                s.links[linkName] = blobName
            s.albums.saveTree()
            s.albums.saveLinkMap()
            s.albums.blobs.recalcMetadataFile(kind)
            row = s.presenter().photoDict(linkName)
            row['duplicate'] = True
            row['link'] = row['name']
            return row

    def uploadPhoto(s, origName, body, mime='', createdBy=None):
        """Puts one photo (a whole body in memory) into this album.

        Used for small photos of the API (uploadPhoto) and by scripts;
        a video or a big file goes through uploadMedia().

        Args:
            origName (str): the name of the link the user wants.
            body (bytes): the whole content of the photo.
            mime (str): the content type declared by the client ("" when
                unknown).
            createdBy (int or None): the id of the user who uploads.
        Returns:
            dict: the tile row of the link (AlbumPresenter.photoDict);
                an upload of a blob the album already has returns the
                row of the existing link.
        Raises:
            UploadError: not a photo, too big, no free space.
        """
        linkNameOrig = s.albums.cleanLinkName(origName or 'photo')
        with s.albums.lock:
            hash, blobName, meta = s.albums.blobs.importBytes(
                linkNameOrig, body, mime, createdBy=createdBy)
            for linkName, linkedBlob in s.links.items():
                if linkedBlob == blobName:
                    # the photo is already in the album: upload is
                    # idempotent
                    return s.presenter().photoDict(linkName)
            linkName = s.albums.uniqueLinkName(linkNameOrig, s.links)
            if not s.albums._createSymlink(s, linkName, blobName):
                raise PhotoError("can't create link %s" % linkName)
            s.links[linkName] = blobName
            s.albums.saveTree()
            return s.presenter().photoDict(linkName)

    def removeLink(s, linkName):
        """Removes one link of the album (the blob itself stays).

        Args:
            linkName (str): the name of the link inside the album.
        Raises:
            PhotoNotFound: the album has no link with that name.
        """
        with s.albums.lock:
            linkName = str(linkName)
            if linkName not in s.links:
                raise PhotoNotFound("photo %s is not found in folder /%s" % (
                                    linkName, s.path()))
            s.albums._removeLinkFile(s, linkName)
            s.albums.saveTree()

    # ----- the links of the album for the console and for scripts -----

    def albumOf(s, value):
        """The album from an album object or from its name.

        Args:
            value (Album or str): the album itself or its path
                ("bunkery/granit").
        Returns:
            Album: the album object.
        """
        if isinstance(value, Album):
            return value
        return s.albums.byName(value)

    def subfolder(s, name):
        """A subalbum by its slug or by its display name.

        Args:
            name (str): the name (or the slug) of the subalbum.
        Returns:
            Album: the subalbum of this album.
        Raises:
            FolderNotFound: the album has no such subalbum.
        """
        return s.albums.byName('%s/%s' % (s._path, name) if s._path else name)

    def createSubalbum(s, title, description='', tags=None, createdBy=None):
        """Creates a subalbum inside this album.

        The title is the display name ("Пляж"); the name of the new album
        on the disk (its slug, "plyazh") is made by Albums.

        Args:
            title (str): the display name of the new album.
            description (str): what is inside the new album.
            tags (list or None): the tags of the new album.
            createdBy (int or None): the id of the user of the record.
        Returns:
            Album: the new subalbum.
        """
        return s.albums.createAlbum(s._path, title, description, tags,
                                     createdBy=createdBy)

    def createSubfolder(s, title, description='', tags=None, createdBy=None):
        """Creates a subalbum inside this album (alias createSubalbum).

        Args:
            title (str): the display name of the new album.
            description (str): what is inside the new album.
            tags (list or None): the tags of the new album.
            createdBy (int or None): the id of the user of the record.
        Returns:
            Album: the new subalbum.
        """
        return s.createSubalbum(title, description, tags, createdBy)

    def link(s, name):
        """The Album.Link object of a link name.

        Args:
            name (str): the name of the link inside the album.
        Returns:
            AlbumLink: the link object.
        Raises:
            LinkNotFound: the album has no link with that name.
        """
        return s.links.link(name)

    def photo(s, name):
        """The photo or the video behind one link.

        Args:
            name (str): the name of the link inside the album.
        Returns:
            Album.Photo or Album.Video: the media object (meta(), hash(),
                path(), links() and remove() are there).
        """
        return s.links.link(name).blob()

    def media(s, kind=None):
        """The blobs of the album: photos, videos or all of them.

        Args:
            kind (str or None): 'photo', 'video' or None for both.
        Returns:
            list: Album.Photo or Album.Video objects sorted by link
                names.
        """
        rows = []
        for link in s.links.links():
            blob = link.blob()
            if kind is None or blob.kind() == kind:
                rows.append(blob)
        return rows

    def photos(s):
        """The photos of the album, sorted by link names.

        Returns:
            list: Album.Photo objects of the links of the album.
        """
        return s.media('photo')

    def videos(s):
        """The videos of the album, sorted by link names.

        Returns:
            list: Album.Video objects of the links of the album.
        """
        return s.media('video')

    def linkNames(s, kind=None):
        """The link names of the album, sorted.

        Args:
            kind (str or None): 'photo', 'video' or None for both.
        Returns:
            list: the names of the links.
        """
        rows = []
        for link in s.links.links():
            if kind is None or link.blob().kind() == kind:
                rows.append(link.name())
        return rows

    def addPhoto(s, filePath, name=None, createdBy=None):
        """Uploads a local file into the album (a photo or a video).

        The kind is decided by the content of the file, as for an
        upload from the browser; the file is read in chunks (7.4.2),
        so a big video does not have to fit in memory.

        Args:
            filePath (str): the path of the local file.
            name (str or None): the link name in the album; the file name
                of the local file by default.
            createdBy (int or None): the id of the user of the record.
        Returns:
            AlbumLink: the new link of the album (its blob is
                link.blob()).
        Raises:
            FileError: the file cannot be read.
            UploadError: not a photo or a video, too big, no free space.
        """
        absPath = os.path.abspath(os.path.expanduser(str(filePath)))
        if not os.path.isfile(absPath):
            raise FileError("file %s is not found" % absPath)
        linkName = str(name or os.path.basename(absPath))
        size = os.path.getsize(absPath)
        with open(absPath, 'rb') as f:
            row = s.uploadMedia(linkName, f.read, size,
                                createdBy=createdBy)
        return s.links.link(row['name'])

    def addPhotos(s, filePaths, createdBy=None):
        """Uploads several local files into the album.

        Args:
            filePaths (list): the paths of the local files.
            createdBy (int or None): the id of the user of the record.
        Returns:
            list: the new AlbumLink objects in the order of the files.
        """
        return [s.addPhoto(path, createdBy=createdBy) for path in filePaths]

    def addFolder(s, folderPath, createdBy=None):
        """Uploads every media file of a local folder into the album.

        Files that are not photos or videos are skipped.

        Args:
            folderPath (str): the path of the local folder.
            createdBy (int or None): the id of the user of the record.
        Returns:
            list: the new AlbumLink objects of the files that were
                taken.
        Raises:
            FileError: the folder is not found.
        """
        absPath = os.path.abspath(os.path.expanduser(str(folderPath)))
        if not os.path.isdir(absPath):
            raise FileError("folder %s is not found" % absPath)
        rows = []
        for name in sorted(os.listdir(absPath)):
            filePath = os.path.join(absPath, name)
            if not os.path.isfile(filePath):
                continue
            if not s.albums.blobs.isMediaFile(filePath):
                continue
            rows.append(s.addPhoto(filePath, createdBy=createdBy))
        return rows

    def removePhoto(s, name):
        """Removes a link from the album (the blob itself stays).

        Args:
            name (str): the name of the link inside the album.
        Raises:
            PhotoNotFound: the album has no link with that name.
        """
        s.removeLink(name)

    def setPhotoMeta(s, name, description=None, tags=None, origName=None,
                     privacy=None):
        """Changes the metadata of the blob behind one link.

        The metadata belongs to the blob, not to the album: the change
        is visible in every album that links to this blob.

        Args:
            name (str): the name of the link inside the album.
            description (str or None): the new description.
            tags (list or None): the new tags.
            origName (str or None): the new original file name.
            privacy (str or None): the new privacy level.
        Returns:
            AlbumMeta: the metadata of the blob after the change.
        """
        return s.albums.updatePhotoMeta(s.links.link(name).hash(),
                                        description=description, tags=tags,
                                        origName=origName, privacy=privacy)

    # ----- copying and moving the links between albums -----

    def copyLinksTo(s, targetAlbum, linkNames):
        """Copies the links of this album into another album.

        Only the links (symlinks) are copied: the blob and its metadata
        are shared by both albums.

        Args:
            targetAlbum (Album or str): the album to copy into.
            linkNames (list): the names of the links to copy.
        Returns:
            dict: the answer of Albums.copyPhotos: 'links' (the new
                names), 'copied', 'moved', 'skipped', 'sourcePath',
                'targetPath', 'sourceEmpty'.
        Raises:
            PhotoError: no names given.
            PhotoNotFound: the album has no such link.
        """
        return s._transferLinks(s.albumOf(targetAlbum), linkNames, move=False)

    def moveLinksTo(s, targetAlbum, linkNames):
        """Moves the links of this album into another album.

        The links are created in the target album and removed here; the
        blob itself stays in the storage.

        Args:
            targetAlbum (Album or str): the album to move into.
            linkNames (list): the names of the links to move.
        Returns:
            dict: the answer of Albums.movePhotos: 'links' (the new
                names), 'moved', 'copied', 'skipped', 'sourcePath',
                'targetPath', 'sourceEmpty'.
        Raises:
            PhotoError: no names given.
            PhotoNotFound: the album has no such link.
        """
        return s._transferLinks(s.albumOf(targetAlbum), linkNames, move=True)

    def _transferLinks(s, target, linkNames, move):
        """Creates the links in another album and optionally removes them.

        New links keep the source link names; a collision in the target
        album gets a "~2", "~3" suffix. A blob the target album already
        has is skipped (copying is idempotent); a move removes the
        source link in that case.

        Args:
            target (Album): the album to copy or move into.
            linkNames (list): the names of the links.
            move (bool): True to remove the links from this album.
        Returns:
            dict: 'links' (names created in the target), 'copied',
                'moved', 'skipped', 'sourcePath', 'targetPath',
                'sourceEmpty' (the album has no links and no subalbums).
        """
        linkNames = [str(name) for name in (linkNames or [])]
        if not linkNames:
            raise PhotoError("no photos selected")
        with s.albums.lock:
            for linkName in linkNames:
                if linkName not in s.links:
                    raise PhotoNotFound("photo %s is not found in folder "
                                        "/%s" % (linkName, s.path()))
            created = []
            skipped = []
            if s.path() == target.path():
                # 17.18: copying or moving into the same folder changes
                # nothing: the links are already there (no second
                # symlink to the same blob, no error for the user)
                skipped = list(linkNames)
            else:
                for linkName in linkNames:
                    blobName = s.links[linkName]
                    if target.hasBlob(blobName):
                        # 17.18: the album already links this blob (maybe
                        # under another name): it is skipped, never a
                        # second symlink
                        skipped.append(linkName)
                        if move:
                            s.albums._removeLinkFile(s, linkName)
                        continue
                    newName = s.albums.uniqueLinkName(linkName, target.links)
                    if not s.albums._createSymlink(target, newName,
                                                   blobName):
                        raise PhotoError("can't create link %s" % newName)
                    target.links[newName] = blobName
                    created.append(newName)
                    if move:
                        s.albums._removeLinkFile(s, linkName)
            s.albums.saveTree()
            return {'links': created,
                    'copied': 0 if move else len(created),
                    'moved': len(created) if move else 0,
                    'skipped': skipped,
                    'sourcePath': s.path(),
                    'targetPath': target.path(),
                    'sourceEmpty': not s.links and not s.children()}

    def copyTo(s, targetAlbum, linkNames=None):
        """Copies the media of the album into another album.

        Args:
            targetAlbum (Album or str): the album to copy into.
            linkNames (list or None): the links to copy; all of them by
                default.
        Returns:
            dict: the answer of Albums.copyPhotos (links, copied,
                skipped, targetPath).
        """
        names = (list(linkNames) if linkNames else
                 [link.name() for link in s.links.links()])
        return s.copyLinksTo(targetAlbum, names)

    def copyPhotoTo(s, name, targetAlbum):
        """Copies one photo of the album into another album.

        Args:
            name (str): the name of the link inside the album.
            targetAlbum (Album or str): the album to copy into.
        Returns:
            dict: the answer of Albums.copyPhotos.
        """
        return s.copyTo(targetAlbum, [name])

    def moveTo(s, targetAlbum, linkNames=None):
        """Moves the media of the album into another album.

        Args:
            targetAlbum (Album or str): the album to move into.
            linkNames (list or None): the links to move; all of them by
                default.
        Returns:
            dict: the answer of Albums.movePhotos (links, moved,
                skipped).
        """
        names = (list(linkNames) if linkNames else
                 [link.name() for link in s.links.links()])
        return s.moveLinksTo(targetAlbum, names)

    def movePhotoTo(s, name, targetAlbum):
        """Moves one photo of the album into another album.

        Args:
            name (str): the name of the link inside the album.
            targetAlbum (Album or str): the album to move into.
        Returns:
            dict: the answer of Albums.movePhotos.
        """
        return s.moveTo(targetAlbum, [name])

    # ----- public link (sharing) -----

    def share(s, subfolders=True, userId=None):
        """Opens a public link to the album.

        Every call gives a new token and a new lifetime; the mode "with
        the subalbums" is fixed until the link is closed (12.1, 20.3.7).

        Args:
            subfolders (bool): show the subalbums of the album too.
            userId (int or None): the id of the user who opened the link.
        Returns:
            str: the 32 hex digits of the new share token.
        """
        with s.albums.lock:
            s.setShareToken(uuid.uuid4().hex)
            lifetime = s.albums.shareLifetime()
            s.setShareExpired(0 if lifetime <= 0 else now() + lifetime)
            s.setShareSubfolders(bool(subfolders))
            s.setShareCreatedBy(userId)
            s.setShareCreated(now())
            s.saveMeta()
            return s.shareToken()

    def unshare(s):
        """Closes the public link of the album.

        Returns:
            str or None: the old share token, None when the album was
                not shared.
        """
        with s.albums.lock:
            token = s.shareToken()
            s.setShareToken(None)
            s.setShareExpired(None)
            s.setShareCreatedBy(None)
            s.setShareCreated(None)
            s.saveMeta()
            return token

    def shareActive(s):
        """Whether the public link of the album works right now.

        Returns:
            bool: True when the album is shared and the link is not
                expired (an endless link has shareExpired == 0).
        """
        # 18.1: legacy shareToken without shareExpired is expired;
        # shareExpired == 0 means "without time limit" (12.1)
        if not s.shareToken():
            return False
        expired = s.shareExpired()
        if expired is None:
            return False
        if expired == 0:
            return True
        return now() < expired

    # ----- the album itself: rename, edit, delete -----

    def rename(s, title, description=None, tags=None, privacy=None):
        """Renames the album: sets a new display title.

        The latin slug of the album (its name() and the directory on the
        disk) follows the title: "Гранит 2" -> "granit-2".

        Args:
            title (str): the new display name of the album.
            description (str or None): the new description.
            tags (list or None): the new tags.
            privacy (str or None): the new privacy level.
        Returns:
            Album: the album with its new path.
        """
        return s.albums.updateAlbum(s._path, title=title,
                                    description=description, tags=tags,
                                    privacy=privacy)

    def edit(s, title=None, description=None, tags=None, privacy=None):
        """Changes the fields of the album (each one that is given).

        The console form of Albums.updateAlbum(): the directory on the
        disk is renamed when the slug of the new title changes.

        Args:
            title (str or None): the new display name.
            description (str or None): the new description.
            tags (list or None): the new tags.
            privacy (str or None): the new privacy level.
        Returns:
            Album: the album after the change.
        """
        return s.albums.updateAlbum(s._path, title=title,
                                    description=description, tags=tags,
                                    privacy=privacy)

    def delete(s):
        """Deletes the album with its links (the blobs stay in storage).

        Returns:
            None: the album is removed from the memory and the disk.
        """
        s.albums.deleteAlbum(s._path)

    def canDelete(s):
        """Whether the album may be deleted (it is empty).

        Returns:
            bool: True when the album has no links and no subalbums.
        """
        return not s.links and not s.children()

    def hasForeignMedia(s, userId):
        """Whether the album has media uploaded by another user.

        Args:
            userId (int or None): the id of the user who asks.
        Returns:
            bool: True when some blob of the album belongs to another
                user (20.1.1: such an album cannot be shared by a user).
        """
        for album in s.subtree():
            for linkName, blobName in album.links.items():
                meta = s.albums.blobs.meta(blobName.split('.')[0])
                author = meta.get('createdBy')
                if author is not None and author != userId:
                    return True
        return False

    def videoSize(s, access=None):
        """The total size of the videos of the album and its subalbums.

        Args:
            access (AlbumsAccess or None): the visibility rules; None
                means full access (internal code and the console).
        Returns:
            int: the size in bytes of the visible videos.
        """
        # Total size of the folder videos including subfolders (6.7.2)
        access = s.albums.accessFor(access)
        total = 0
        for linkName, blobName in s.links.items():
            if s.albums.blobs.kindOfBlob(blobName) != 'video':
                continue
            if not access.photoVisible(s, linkName):
                continue
            try:
                total += os.path.getsize(
                    s.albums.blobs.blobPath(blobName, kind='video'))
            except OSError:
                pass
        for child in s.children():
            if access.visible(child):
                total += child.videoSize(access)
        return total

    # ----- archives of the album (Album.Archive) -----

    def archive(s, kind='photos', subfolders=True, user=None, access=None):
        """Starts packing the album into a ZIP archive.

        The packing itself is done in the background by the archives
        service of the storage (Albums.Archives, 14.x).

        Args:
            kind (str): 'photos' or 'videos'.
            subfolders (bool): pack the subalbums of the album too.
            user (UsersUser or None): the user who asked for the archive.
            access (AlbumsAccess or None): the visibility rules.
        Returns:
            Album.Archive: the archive of the album (its state, id and
                download link).
        Raises:
            ArchiveError: the kind is not 'photos' or 'videos'.
            UploadError: there is not enough free disk space.
        """
        state = s.albums.archives().create(kind, s.path(), subfolders,
                                           user=user, access=access)
        return Album.Archive(s, state)

    def archives(s):
        """The archives of this album (newest first).

        Returns:
            list: Album.Archive objects of the archives made from this
                album (the archives made by a public link are not here).
        """
        rows = []
        for state in s.albums.archives().list():
            if state.get('source') == 'share':
                continue
            if state.get('path') != s.path():
                continue
            rows.append(Album.Archive(s, state))
        return rows

    # ----- the JSON presentation of the album (Album.Presenter) -----

    def presenter(s):
        """The JSON presenter of this album.

        Returns:
            AlbumPresenter: the presenter bound to this album
                (albumBrief, albumDict, photoDict, albumCover).
        """
        if s._presenter is None:
            s._presenter = Album.Presenter(s)
        return s._presenter

    def info(s):
        """The brief of the album as the interface shows it.

        Returns:
            dict: path, name, description, tags, privacy, counters and
                the cover of the album.
        """
        return s.presenter().albumBrief()

    def show(s):
        """Prints the album content as a table (for the console).

        Returns:
            str: the text that was printed.
        """
        row = s.presenter().albumBrief()
        lines = ['%s  [%s]  folders: %d, photos: %d, videos: %d' % (
            row['name'], row['path'] or '/', row['childCount'],
            row['photoCount'], row['videoCount'])]
        if row['description']:
            lines.append('  description: %s' % row['description'])
        if row['tags']:
            lines.append('  tags: %s' % ', '.join(row['tags']))
        if row['privacy'] != 'public':
            lines.append('  privacy: %s' % row['privacy'])
        rows = [('name', 'kind', 'size', 'hash', 'tags')]
        for link in s.links.links():
            blob = link.blob()
            meta = blob.meta()
            rows.append((link.name(), blob.kind(),
                         humanSize(meta.get('size', 0)),
                         str(blob.hash())[:12],
                         ', '.join(meta.get('tags', []))))
        widths = [max(len(str(row[i])) for row in rows) for i in range(5)]
        for row in rows:
            lines.append('  ' + '  '.join(
                str(row[i]).ljust(widths[i]) for i in range(5)).rstrip())
        text = '\n'.join(lines)
        print(text)
        return text

    def __repr__(s):
        return "%s:%s (%s, %d links)" % (type(s).__name__, s.name(),
                                         s._path, len(s.links))


from Album_Folder import AlbumFolder
Album.Folder = AlbumFolder

from Album_Presenter import AlbumPresenter
Album.Presenter = AlbumPresenter

from Album_Archive import AlbumArchive
Album.Archive = AlbumArchive

from Album_Link import AlbumLink
Album.Link = AlbumLink

from Album_Links import AlbumLinks
Album.Links = AlbumLinks

from Album_Tags import AlbumTags
Album.Tags = AlbumTags

from Album_Privacy import AlbumPrivacy
Album.Privacy = AlbumPrivacy

from Album_Meta import AlbumMeta
Album.Meta = AlbumMeta

from Album_Blob import AlbumBlob
Album.Blob = AlbumBlob

from Album_Photo import AlbumPhoto
Album.Photo = AlbumPhoto

from Album_Video import AlbumVideo
Album.Video = AlbumVideo

# 27.x: the media of the album know their metadata, tags and privacy
# through the base entity as well: Album.Photo.Meta, Album.Video.Tags...
Album.Blob.Meta = AlbumMeta
Album.Blob.Tags = AlbumTags
Album.Blob.Privacy = AlbumPrivacy
