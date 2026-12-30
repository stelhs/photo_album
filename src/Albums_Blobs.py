import os
import io
import re
import json
import time
import base64
import shutil
import hashlib
import threading
import subprocess
from Exceptions import *
from common import *
from Album import Album


class AlbumsBlobs():
    # Flat storage of physical media files: photos live in blob_photo/,
    # videos in blob_video/ (see 4 of todo3). Blob file name is sha256 of
    # the content plus the extension determined by the content type.
    # Metadata is stored next to the blob in <hash>.json.
    """The collection of the media blobs of the storage (Blobs, 27.x).

    Owns the flat blob storage: blob_photo/ for photos, blob_video/ for
    videos, <hash>.json metadata next to every blob, thumbnails and
    posters in .cache/. Scans the files, imports media (bytes, stream,
    file), keeps the metadata cache, checks quotas and free space,
    verifies and quarantines broken blobs, removes orphans. Gives out
    the blob objects (byName, byHash, all): Album.Photo or Album.Video.
    """
    MIME_EXT = {'image/jpeg': 'jpg',
                'image/png': 'png',
                'image/gif': 'gif',
                'image/webp': 'webp',
                'image/bmp': 'bmp',
                'video/mp4': 'mp4',
                'video/webm': 'webm',
                'video/ogg': 'ogv',
                'video/quicktime': 'mov',
                'video/x-matroska': 'mkv',
                'video/x-msvideo': 'avi',
                'video/3gpp': '3gp'}
    EXT_MIME = {'jpg': 'image/jpeg',
                'jpeg': 'image/jpeg',
                'png': 'image/png',
                'gif': 'image/gif',
                'webp': 'image/webp',
                'bmp': 'image/bmp',
                'mp4': 'video/mp4',
                'm4v': 'video/mp4',
                'webm': 'video/webm',
                'ogv': 'video/ogg',
                'mov': 'video/quicktime',
                'mkv': 'video/x-matroska',
                'avi': 'video/x-msvideo',
                '3gp': 'video/3gpp'}
    IMAGE_EXTS = set(('jpg', 'jpeg', 'png', 'gif', 'webp', 'bmp'))
    VIDEO_EXTS = set(('mp4', 'm4v', 'webm', 'ogv', 'mov', 'mkv', 'avi',
                      '3gp'))
    BLOB_RE = re.compile(r'^([0-9a-f]{64})\.([a-z0-9]{1,5})$')
    HASH_RE = re.compile(r'^[0-9a-f]{64}$')
    CONFLICT_RE = re.compile(r'^([0-9a-f]{64})\.json\.conflict-.*$')
    META_SUFFIX = '.json'
    KINDS = ('photo', 'video')
    TEMP_PREFIX = 'upload_'
    # 5.11: the parse version of the exif/video blocks: a block
    # with an older version is read again once
    META_VERSION = 1
    META_KEYS = {'photo': 'exif', 'video': 'video'}
    MAX_META_WARNINGS = 20
    # 21.2: how many thumbnails/previews are made at once and how long a
    # request waits for its turn before it gets the placeholder
    IMAGE_THREADS = 3
    IMAGE_WAIT = 3.0
    # 21.7: the viewer of the photos waits for its image longer than the
    # tiles: a preview of the photo on the screen is better late than the
    # 16x16 placeholder (AlbumsBlobs.ImagePool)
    IMAGE_WAIT_PRIORITY = 20.0
    # sizes of the image qualities (JPEG): the tile thumb and the viewer
    # preview (todo5 1.2)
    THUMB_QUALITY = 82
    PREVIEW_QUALITY = 80
    # 21.2: the answer to a ?size= request while the image is not ready
    # yet: a 16x16 dark JPEG (the colour of a tile), ~630 bytes; it is
    # never cached (no-store) so the browser asks again later
    PLACEHOLDER_B64 = (
        '/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAA0JCgsKCA0LCgsODg0PEyAVExIS'
        'EyccHhcgLikxMC4pLSwzOko+MzZGNywtQFdBRkxOUlNSMj5aYVpQYEpRUk//'
        '2wBDAQ4ODhMREyYVFSZPNS01T09PT09PT09PT09PT09PT09PT09PT09PT09P'
        'T09PT09PT09PT09PT09PT09PT09PT0//wAARCAAQABADASIAAhEBAxEB/8QA'
        'HwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUF'
        'BAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkK'
        'FhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1'
        'dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXG'
        'x8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEB'
        'AQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAEC'
        'AxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRom'
        'JygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOE'
        'hYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU'
        '1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwDiKKKK2Mj/'
        '2Q==')

    def __init__(s, albums):
        """Creates the object.

        Args:
            albums (Albums): the collection of all albums of the storage
        """
        s._name = 'blobs'
        s.albums = albums
        s.pa = albums.pa
        s.conf = albums.conf
        s.log = albums.log
        s.lock = threading.RLock()
        s.physical = {}       # photo hash -> blob file name
        s.physicalVideo = {}  # video hash -> blob file name
        s.probeChecked = False
        s.ffmpeg = None
        s.ffprobe = None
        s.exif = AlbumsBlobs.Exif(s)
        s.videoMeta = AlbumsBlobs.VideoMeta(s)
        # 21.11: parsed blob metadata kept in memory (see metaJson)
        s._metaCache = {}
        s._metaResult = {}
        s._metaGen = 0
        # 21.2: at most IMAGE_THREADS image generations at once: a phone
        # asks for a whole screen of thumbnails at a time and Pillow is
        # CPU-heavy on a small server; 21.7: the viewer of the photos has
        # a priority lane in that queue
        s._imagePool = AlbumsBlobs.ImagePool(AlbumsBlobs.IMAGE_THREADS)
        s._imageTool = None

    def name(s):
        return s._name

    # ----- paths -----

    def dirPath(s, kind='photo'):
        """Returns the dir path.

        Args:
            kind (str): the kind of media: "photo", "video" or None for both
        Returns:
            str: the dir path
        """
        return s.albums.blobDirPath(kind)

    def conflictsDirPath(s):
        """Returns the conflicts dir path.
        Returns:
            str: the conflicts dir path
        """
        return s.albums.conflictsDirPath()

    def thumbsDirPath(s):
        """Returns the thumbs dir path.
        Returns:
            str: the thumbs dir path
        """
        return s.albums.thumbsDirPath()

    def postersDirPath(s):
        """Returns the posters dir path.
        Returns:
            str: the posters dir path
        """
        return s.albums.postersDirPath()

    def tmpDirPath(s):
        """Returns the tmp dir path.
        Returns:
            str: the tmp dir path
        """
        return s.albums.tmpDirPath()

    def blobPath(s, blobName, kind=None):
        """Returns the blob path.

        Args:
            blobName (str): the blob name.
            kind (str): the kind of media: "photo", "video" or None for both
        Returns:
            str: the blob path
        """
        if kind is None:
            kind = AlbumsBlobs.kindOfBlob(blobName)
        return "%s/%s" % (s.dirPath(kind), blobName)

    def metaPath(s, hash, kind=None):
        """Returns the meta path.

        Args:
            hash (str): the sha256 hash of the blob content (64 hex digits)
            kind (str): the kind of media: "photo", "video" or None for both
        Returns:
            str: the meta path
        """
        return "%s/%s.json" % (s.dirPath(kind or 'photo'), hash)

    def thumbPath(s, hash):
        """The cache file of the tile thumbnail of a photo.

        Args:
            hash (str): the sha256 hash of the blob content (64 hex digits)
        Returns:
            str: "<storage>/.cache/thumbs-<thumbSize>/<hash>.jpg".
        """
        return "%s/%s.jpg" % (s.thumbsDirPath(), hash)

    def previewPath(s, hash):
        """The cache file of the viewer preview of a photo.

        Args:
            hash (str): the sha256 hash of the blob content (64 hex digits)
        Returns:
            str: "<storage>/.cache/previews-<previewSize>/<hash>.jpg".
        """
        return "%s/%s.jpg" % (s.previewsDirPath(), hash)

    def previewsDirPath(s):
        """The directory of the viewer previews of the current size.

        Returns:
            str: "<storage>/.cache/previews-<previewSize>".
        """
        return s.albums.previewsDirPath()

    def placeholderJpeg(s):
        """The tiny JPEG given for a ?size= request that is not ready yet.

        Returns:
            bytes: a 16x16 dark JPEG of about 630 bytes (todo5 1.4): the
                size of a tile answer must never be the original photo.
        """
        return base64.b64decode(AlbumsBlobs.PLACEHOLDER_B64)

    def posterPath(s, hash):
        """Returns the poster path.

        Args:
            hash (str): the sha256 hash of the blob content (64 hex digits)
        Returns:
            str: the poster path
        """
        return "%s/%s.jpg" % (s.postersDirPath(), hash)

    @staticmethod
    def writeJson(path, data, sync=True):
        """Writes the json.

        Args:
            path (str): the slug path of an album ("bunkery/granit"), "" for
                        the storage root
            data (dict): a plain dictionary of fields (the JSON of a file or of
                         a request)
            sync (bool): True to write the file to the disk at once (fsync)
        """
        content = json.dumps(data, indent=4, ensure_ascii=False)
        if sync:
            filePutAtomic(path, content)
            return
        # Bulk metadata fill (8.7): the same atomic replace over a
        # neighbour file, but without fsync. The blocks are derived data:
        # after a power loss the next actualization reads them again.
        tmpName = "%s.tmp_%d_%d" % (path, os.getpid(),
                                    threading.get_ident())
        try:
            with open(tmpName, 'w', encoding='utf-8') as f:
                f.write(content)
            os.replace(tmpName, path)
        except OSError as e:
            try:
                if os.path.exists(tmpName):
                    os.remove(tmpName)
            except OSError:
                pass
            raise FileError("writeJson(%s) error: %s" % (path, e)) from e

    def metaCacheClear(s):
        """Returns the meta cache clear.
        """
        # 21.11: drops the metadata cache and starts a new generation.
        # Every write of a <hash>.json, the orphans cleanup and the
        # actualization call it, so a cached answer is never stale
        with s.lock:
            s._metaCache = {}
            s._metaResult = {}
            s._metaGen += 1

    def metaJson(s, hash, kind, renameBroken=True):
        """Returns the meta json.

        Args:
            hash (str): the sha256 hash of the blob content (64 hex digits)
            kind (str): the kind of media: "photo", "video" or None for both
            renameBroken (bool): True to move a broken file aside and tell the
                                 log
        Returns:
            str: the meta json
        """
        # 21.11: blob metadata is asked for on every request (privacy of
        # a link, covers, sizes, the status page). On a 19 GB storage on
        # NFS that is thousands of small file reads per click, so the
        # parsed file is cached until the next metadata write
        key = (kind, hash)
        with s.lock:
            gen = s._metaGen
            row = s._metaCache.get(key)
        if row is not None and row[0] == gen:
            return row[1]
        data = s._readJsonFile(s.metaPath(hash, kind),
                               renameBroken=renameBroken)
        with s.lock:
            if gen == s._metaGen:
                s._metaCache[key] = (gen, data)
        return data

    def _readJsonFile(s, path, renameBroken=True):
        """Reads the json file.

        Args:
            path (str): the slug path of an album ("bunkery/granit"), "" for
                        the storage root
            renameBroken (bool): True to move a broken file aside and tell the
                                 log
        Returns:
            str: the read json file
        """
        if not os.path.isfile(path):
            return None
        try:
            return json.loads(fileGetContent(path))
        except (FileError, json.JSONDecodeError, ValueError) as e:
            s.log.err("json %s is broken: %s" % (path, e))
            if renameBroken:
                try:
                    os.replace(path, "%s.broken.%d" % (path, now()))
                except OSError:
                    pass
            return None

    # ----- kinds and mime -----

    @staticmethod
    def kindForMime(mime):
        """Returns the kind for mime.

        Args:
            mime (str): the content type ("image/jpeg"); "" to sniff it from
                        the content
        Returns:
            str: the kind for mime
        """
        mime = str(mime or '').lower()
        if mime.startswith('image/'):
            return 'photo'
        if mime.startswith('video/'):
            return 'video'
        return None

    @staticmethod
    def kindOfBlob(blobName):
        """Returns the kind of blob.

        Args:
            blobName (str): the blob name.
        Returns:
            str: the kind of blob
        """
        # 21.11: called for every link of every folder; no path helpers
        # here, only the extension after the last dot
        name = str(blobName or '').lower()
        dot = name.rfind('.')
        if dot >= 0 and name[dot + 1:] in AlbumsBlobs.VIDEO_EXTS:
            return 'video'
        return 'photo'

    @staticmethod
    def kindForExt(ext):
        """Returns the kind for ext.

        Args:
            ext (str): the file extension in lower case ("jpg", "png")
        Returns:
            str: the kind for ext
        """
        ext = str(ext or '').lower()
        if ext in AlbumsBlobs.VIDEO_EXTS:
            return 'video'
        if ext in AlbumsBlobs.IMAGE_EXTS:
            return 'photo'
        return None

    def physicalFor(s, kind='photo'):
        """Returns the physical for.

        Args:
            kind (str): the kind of media: "photo", "video" or None for both
        Returns:
            dict: the physical for
        """
        if kind == 'video':
            return s.physicalVideo
        return s.physical

    def _setPhysical(s, kind, physical):
        """Sets the physical.

        Args:
            kind (str): the kind of media: "photo", "video" or None for both
            physical (dict): the map hash -> blob file name on the disk
        """
        if kind == 'video':
            s.physicalVideo = physical
        else:
            s.physical = physical

    def allPhysical(s):
        """Returns the all physical.
        Returns:
            dict: the all physical
        """
        result = dict(s.physical)
        result.update(s.physicalVideo)
        return result

    def scanPhysical(s, kind='photo'):
        """Scans the physical.

        Args:
            kind (str): the kind of media: "photo", "video" or None for both
        Returns:
            dict: the scan physical
        """
        # Scan blob_photo/ or blob_video/ directory for physical blobs.
        with s.lock:
            physical = {}
            directory = s.dirPath(kind)
            os.makedirs(directory, exist_ok=True)
            exts = (AlbumsBlobs.VIDEO_EXTS if kind == 'video'
                    else AlbumsBlobs.IMAGE_EXTS)
            try:
                entries = list(os.scandir(directory))
            except OSError as e:
                s.log.err("can't list %s: %s" % (directory, e))
                entries = []
            for entry in entries:
                if (entry.is_symlink() or
                        not entry.is_file(follow_symlinks=False)):
                    continue
                m = AlbumsBlobs.BLOB_RE.match(entry.name)
                if not m or m.group(2) not in exts:
                    continue
                physical[m.group(1)] = entry.name
            s._setPhysical(kind, physical)
            s.metaCacheClear()
            return dict(physical)

    def scanAllPhysical(s):
        """Scans the all physical.
        Returns:
            dict: the scan all physical
        """
        result = {}
        for kind in AlbumsBlobs.KINDS:
            result.update(s.scanPhysical(kind))
        return result

    def byName(s, blobName):
        """Returns the by name.

        Args:
            blobName (str): the blob name.
        Returns:
            str: the by name
        """
        # 27.x: the blob object of a file name ("<hash>.<ext>")
        name = Album.Blob.Name.parse(blobName)
        if name is None:
            raise BlobNameError("not a blob name: %s" % blobName)
        if s.kindOfBlob(str(name)) == 'video':
            return Album.Video(s, name)
        return Album.Photo(s, name)

    def byHash(s, hash, kind=None):
        """Returns the by hash.

        Args:
            hash (str): the sha256 hash of the blob content (64 hex digits)
            kind (str): the kind of media: "photo", "video" or None for both
        Returns:
            Album.Blob.Hash: the by hash
        """
        # 27.x: the blob object of a hash; a photo or a video by its kind
        value = Album.Blob.Hash.parse(hash)
        if value is None:
            raise BlobHashError("not a blob hash: %s" % hash)
        blobName = s.blobNameByHash(hash, kind=kind)
        if not blobName:
            raise BlobNotFound("blob %s is not in the storage" % hash)
        if kind == 'video' or s.kindOfBlob(blobName) == 'video':
            return Album.Video(s, blobName)
        return Album.Photo(s, blobName)

    def all(s, kind=None):
        """Returns the all.

        Args:
            kind (str): the kind of media: "photo", "video" or None for both
        Returns:
            list: the all
        """
        # 27.x: every physical blob as an object (photo or video)
        rows = []
        for blobName in list(s.physicalFor(kind or 'photo').values()) \
                if kind else (list(s.physical.values()) +
                              list(s.physicalVideo.values())):
            rows.append(s.byName(blobName))
        rows.sort(key=lambda blob: str(blob.blobName()))
        return rows

    def blobNameByHash(s, hash, kind=None):
        """Returns the blob name by hash.

        Args:
            hash (str): the sha256 hash of the blob content (64 hex digits)
            kind (str): the kind of media: "photo", "video" or None for both
        Returns:
            Album.Blob.Hash: the blob name by hash
        """
        kinds = (kind,) if kind else AlbumsBlobs.KINDS
        for item in kinds:
            name = s.physicalFor(item).get(hash)
            if name:
                return name
        for item in kinds:
            directory = s.dirPath(item)
            try:
                names = os.listdir(directory)
            except OSError:
                names = []
            for fileName in names:
                m = AlbumsBlobs.BLOB_RE.match(fileName)
                if m and m.group(1) == hash:
                    return fileName
        return None

    def blobPathByHash(s, hash, kind=None):
        """Returns the blob path by hash.

        Args:
            hash (str): the sha256 hash of the blob content (64 hex digits)
            kind (str): the kind of media: "photo", "video" or None for both
        Returns:
            Album.Blob.Hash: the blob path by hash
        """
        name = s.blobNameByHash(hash, kind=kind)
        if not name:
            return None
        return s.blobPath(name, kind=kind)

    def exists(s, hash, kind=None):
        """Returns the exists.

        Args:
            hash (str): the sha256 hash of the blob content (64 hex digits)
            kind (str): the kind of media: "photo", "video" or None for both
        Returns:
            bool: True or False: the answer of the check "exists"
        """
        return s.blobNameByHash(hash, kind=kind) is not None

    @staticmethod
    def sniffMime(body):
        """Returns the sniff mime.

        Args:
            body (bytes): the whole content of the small file
        Returns:
            str: the sniff mime
        """
        if not body:
            return None
        if body[:2] == b'\xff\xd8':
            return 'image/jpeg'
        if body[:8] == b'\x89PNG\r\n\x1a\n':
            return 'image/png'
        if body[:6] in (b'GIF87a', b'GIF89a'):
            return 'image/gif'
        if body[:4] == b'RIFF' and body[8:12] == b'WEBP':
            return 'image/webp'
        if body[:2] == b'BM':
            return 'image/bmp'
        return AlbumsBlobs.sniffVideoMime(body)

    @staticmethod
    def sniffVideoMime(body):
        """Returns the sniff video mime.

        Args:
            body (bytes): the whole content of the small file
        Returns:
            str: the sniff video mime
        """
        if not body:
            return None
        if len(body) >= 12 and body[4:8] == b'ftyp':
            brand = body[8:12]
            if brand[:3] == b'3g':
                return 'video/3gpp'
            if brand == b'qt  ':
                return 'video/quicktime'
            return 'video/mp4'
        if body[:4] == b'\x1a\x45\xdf\xa3':
            if b'webm' in body[:64]:
                return 'video/webm'
            return 'video/x-matroska'
        if body[:4] == b'RIFF' and body[8:12] == b'AVI ':
            return 'video/x-msvideo'
        if body[:4] == b'OggS':
            if b'theora' in body[:512]:
                return 'video/ogg'
            return None
        return None

    @staticmethod
    def mimeByExt(ext):
        """Returns the mime by ext.

        Args:
            ext (str): the file extension in lower case ("jpg", "png")
        Returns:
            str: the mime by ext
        """
        return AlbumsBlobs.EXT_MIME.get(str(ext).lower(),
                                        'application/octet-stream')

    def kindForMedia(s, body, origName='', mime=''):
        """Returns the kind for media.

        Args:
            body (bytes): the whole content of the small file
            origName (str): the orig name.
            mime (str): the content type ("image/jpeg"); "" to sniff it from
                        the content
        Returns:
            str: the kind for media
        """
        # Kind of a media file by content, then by name extension, then
        # by declared mime type (see 7.3).
        sniffed = AlbumsBlobs.sniffMime(body or b'')
        if sniffed:
            return AlbumsBlobs.kindForMime(sniffed)
        ext = os.path.splitext(str(origName))[1].lstrip('.').lower()
        kind = AlbumsBlobs.kindForExt(ext)
        if kind:
            return kind
        return AlbumsBlobs.kindForMime(mime)

    def extForBody(s, body, origName='', mime=''):
        """Returns the ext for body.

        Args:
            body (bytes): the whole content of the small file
            origName (str): the orig name.
            mime (str): the content type ("image/jpeg"); "" to sniff it from
                        the content
        Returns:
            str or None: the ext for body
        """
        sniffed = AlbumsBlobs.sniffMime(body)
        if sniffed:
            return AlbumsBlobs.MIME_EXT[sniffed]
        ext = os.path.splitext(str(origName))[1].lstrip('.').lower()
        if ext in AlbumsBlobs.IMAGE_EXTS:
            return 'jpg' if ext == 'jpeg' else ext
        if ext in AlbumsBlobs.VIDEO_EXTS:
            return 'ogv' if ext == 'ogv' else ext
        if mime in AlbumsBlobs.MIME_EXT:
            return AlbumsBlobs.MIME_EXT[mime]
        return None

    def _sniffHead(s, path):
        """Returns the sniff head.

        Args:
            path (str): the slug path of an album ("bunkery/granit"), "" for
                        the storage root
        Returns:
            bytes: the first bytes of the file (or b"" when the file cannot be
                   read)
        """
        try:
            with open(path, 'rb') as f:
                return f.read(512)
        except OSError:
            return b''

    def isImageFile(s, path):
        """Answers whether the object is image file.

        Args:
            path (str): the slug path of an album ("bunkery/granit"), "" for
                        the storage root
        Returns:
            bool: True when the object is image file
        """
        head = s._sniffHead(path)
        mime = AlbumsBlobs.sniffMime(head)
        if mime and mime.startswith('image/'):
            return True
        if mime:
            return False
        ext = os.path.splitext(path)[1].lstrip('.').lower()
        return ext in AlbumsBlobs.IMAGE_EXTS

    def isVideoFile(s, path):
        """Answers whether the object is video file.

        Args:
            path (str): the slug path of an album ("bunkery/granit"), "" for
                        the storage root
        Returns:
            bool: True when the object is video file
        """
        head = s._sniffHead(path)
        mime = AlbumsBlobs.sniffMime(head)
        if mime and mime.startswith('video/'):
            return True
        if mime:
            return False
        ext = os.path.splitext(path)[1].lstrip('.').lower()
        return ext in AlbumsBlobs.VIDEO_EXTS

    def isMediaFile(s, path):
        """Answers whether the object is media file.

        Args:
            path (str): the slug path of an album ("bunkery/granit"), "" for
                        the storage root
        Returns:
            bool: True when the object is media file
        """
        return s.isImageFile(path) or s.isVideoFile(path)

    def mediaKindOfFile(s, path):
        """Returns the media kind of file.

        Args:
            path (str): the slug path of an album ("bunkery/granit"), "" for
                        the storage root
        Returns:
            str: the media kind of file
        """
        # Kind of a file on disk ('photo', 'video') or None
        head = s._sniffHead(path)
        kind = s.kindForMedia(head, path)
        return kind

    # ----- metadata -----

    @staticmethod
    def normalizeTags(tags):
        """Returns the normalize tags.

        Args:
            tags (list or str): the tags (a list or a line with commas); None
                                keeps the current ones
        Returns:
            list: the normalize tags
        """
        # 27.x: left for the old callers, the rules live in Album.Tags
        return Album.Tags(tags).toList()

    def convertedSuccessor(s, hash, kind=None):
        """The converted blob an old video file already has (29.12).

        A video converted by «Конвертация видео» keeps the hash of its
        source in its metadata (convertedFrom). When the same old file
        comes again (a folder copied in by the client of a
        synchronization, an upload from the browser, a link by a hash),
        the converted blob is used instead of storing a second copy of
        the same video.

        Args:
            hash (str): the sha256 hash of the uploaded/imported file.
            kind (str): the kind of the media ("video"); None means any.
        Returns:
            str or None: the blob name of the converted file, None when
                the hash is not a known converted original.
        """
        if kind not in (None, 'video'):
            return None
        try:
            convert = s.albums.videoConvert()
        except Exception:
            return None
        try:
            return convert.convertedFor(hash)
        except Exception as e:
            s.log.err("can't check the converted originals: %s" % e)
            return None

    @staticmethod
    def videoContainer(meta, ext=''):
        """The container of a video blob (12.8).

        The video block of the metadata knows the container it parsed
        ("mp4", "mkv", "avi"); a file the parser did not understand
        (unknownContainer) has no container to name, so the caption
        stays without it. A blob without the video block at all falls
        back to its file extension.

        Args:
            meta (dict): the metadata of the video blob.
            ext (str): the extension of the blob file ("mp4").
        Returns:
            str: the container name in lower case, "" when unknown.
        """
        video = meta.get('video')
        if isinstance(video, dict) and video.get('container'):
            return str(video['container'])
        if meta.get('unknownContainer'):
            return ''
        return str(ext or '')

    @staticmethod
    def defaultMeta(blobName=''):
        """Returns the default meta.

        Args:
            blobName (str): the blob name.
        Returns:
            dict: the default meta
        """
        ext = os.path.splitext(blobName)[1].lstrip('.')
        return {'origName': '',
                'mime': AlbumsBlobs.mimeByExt(ext),
                'size': 0,
                'added': now(),
                'updated': now(),
                'description': '',
                'tags': [],
                'createdBy': None,
                'privacy': 'public'}

    @staticmethod
    def defaultVideoMeta(blobName=''):
        """Returns the default video meta.

        Args:
            blobName (str): the blob name.
        Returns:
            dict: the default video meta
        """
        meta = AlbumsBlobs.defaultMeta(blobName)
        meta['kind'] = 'video'
        meta['duration'] = None
        meta['width'] = None
        meta['height'] = None
        meta['poster'] = None
        meta['codec'] = None
        meta['unknownContainer'] = False
        return meta

    def meta(s, hash, renameBroken=True, kind=None):
        """Returns the meta.

        Args:
            hash (str): the sha256 hash of the blob content (64 hex digits)
            renameBroken (bool): True to move a broken file aside and tell the
                                 log
            kind (str): the kind of media: "photo", "video" or None for both
        Returns:
            dict: the meta
        """
        # 21.11: the full answer is cached too: the status page and a
        # folder list ask for the metadata of every link (privacy,
        # covers, sizes) and building it from the defaults each time is
        # the second half of the cost on a big storage. Callers get a
        # copy: a few of them change the dict before saving it
        key = (kind, hash)
        with s.lock:
            gen = s._metaGen
            row = s._metaResult.get(key)
        if row is not None and row[0] == gen:
            return dict(row[1])
        result = s.buildMeta(hash, renameBroken=renameBroken, kind=kind)
        with s.lock:
            if gen == s._metaGen:
                s._metaResult[key] = (gen, result)
        return dict(result)

    def buildMeta(s, hash, renameBroken=True, kind=None):
        """Builds the meta.

        Args:
            hash (str): the sha256 hash of the blob content (64 hex digits)
            renameBroken (bool): True to move a broken file aside and tell the
                                 log
            kind (str): the kind of media: "photo", "video" or None for both
        Returns:
            dict: the build meta
        """
        if kind is None:
            kind = AlbumsBlobs.kindOfBlob(s.blobNameByHash(hash) or '')
        data = s.metaJson(hash, kind, renameBroken=renameBroken)
        if kind == 'video':
            result = AlbumsBlobs.defaultVideoMeta(
                s.blobNameByHash(hash, kind=kind) or '')
        else:
            result = AlbumsBlobs.defaultMeta(
                s.blobNameByHash(hash, kind=kind) or '')
        if isinstance(data, dict):
            for key in ('origName', 'mime', 'description', 'codec',
                        'poster', 'kind'):
                if key in data and data[key] is not None:
                    result[key] = str(data[key])
            for key in ('size', 'width', 'height', 'added', 'updated'):
                if key in data and data[key] is not None:
                    try:
                        result[key] = int(data[key])
                    except (TypeError, ValueError):
                        pass
            if 'duration' in data and data['duration'] is not None:
                try:
                    result['duration'] = float(data['duration'])
                except (TypeError, ValueError):
                    pass
            if 'unknownContainer' in data:
                result['unknownContainer'] = bool(data['unknownContainer'])
            result['tags'] = AlbumsBlobs.normalizeTags(data.get('tags', []))
            createdBy = data.get('createdBy')
            try:
                result['createdBy'] = (int(createdBy)
                                       if createdBy is not None else None)
            except (TypeError, ValueError):
                result['createdBy'] = None
            privacy = str(data.get('privacy') or 'public')
            if privacy not in Album.Privacy.LEVELS:
                privacy = 'public'
            result['privacy'] = privacy
            for key in ('exif', 'video'):
                if isinstance(data.get(key), dict):
                    result[key] = data[key]
            # 12.10: a blob that came out of the video conversion keeps
            # the hash of its source in the metadata (todo6 10.1 Ш5);
            # 11.23: a turned photo keeps the hash it was turned from
            for key in ('convertedFrom', 'convertedAt', 'rotatedFrom',
                        'rotatedAt'):
                if data.get(key) not in (None, ''):
                    result[key] = data[key]
            if data.get('metaVersion') is not None:
                try:
                    result['metaVersion'] = int(data['metaVersion'])
                except (TypeError, ValueError):
                    pass
        if kind == 'video':
            result['kind'] = 'video'
        return result

    def metaObject(s, hash, kind=None, renameBroken=True):
        """Returns the meta object.

        Args:
            hash (str): the sha256 hash of the blob content (64 hex digits)
            kind (str): the kind of media: "photo", "video" or None for both
            renameBroken (bool): True to move a broken file aside and tell the
                                 log
        Returns:
            AlbumMeta: the meta object
        """
        # 27.x: the metadata of a blob as an Album.Meta value object
        return Album.Meta(s.meta(hash, renameBroken=renameBroken,
                                 kind=kind))

    def hasMeta(s, hash, kind='photo'):
        """Answers whether the object has meta.

        Args:
            hash (str): the sha256 hash of the blob content (64 hex digits)
            kind (str): the kind of media: "photo", "video" or None for both
        Returns:
            bool: True when the object has meta
        """
        return os.path.isfile(s.metaPath(hash, kind))

    def saveMeta(s, hash, data, kind='photo', touch=True, sync=True):
        """Saves the meta.

        Args:
            hash (str): the sha256 hash of the blob content (64 hex digits)
            data (dict): a plain dictionary of fields (the JSON of a file or of
                         a request)
            kind (str): the kind of media: "photo", "video" or None for both
            touch (bool): True to update the moment of the change
            sync (bool): True to write the file to the disk at once (fsync)
        Returns:
            dict: the save meta
        """
        # touch=False keeps "updated": it is the time of a user edit,
        # filling the metadata blocks (8.6) is not an edit
        data = dict(data)
        data['tags'] = AlbumsBlobs.normalizeTags(data.get('tags', []))
        if touch:
            data['updated'] = now()
        with s.lock:
            s.writeJson(s.metaPath(hash, kind), data, sync=sync)
            s.metaCacheClear()
        return data

    def ensureMeta(s, hash, blobName, origName='', mime='', body=None,
                   createdBy=None, kind=None):
        """Ensures the meta.

        Args:
            hash (str): the sha256 hash of the blob content (64 hex digits)
            blobName (str): the blob name.
            origName (str): the orig name.
            mime (str): the content type ("image/jpeg"); "" to sniff it from
                        the content
            body (bytes): the whole content of the small file
            createdBy (int or None): the id of the user of the record
            kind (str): the kind of media: "photo", "video" or None for both
        Returns:
            dict: the ensure meta
        """
        if kind is None:
            kind = AlbumsBlobs.kindOfBlob(blobName)
        if s.hasMeta(hash, kind):
            meta = s.meta(hash, kind=kind)
            if s.metaBlockDone(meta, kind):
                return meta
            # the metadata file exists, but the exif/video block is not
            # read yet: fill it now (8.7)
            return s.fillMetaOf(meta, hash, kind, blobName=blobName,
                                body=body)
        if kind == 'video':
            meta = AlbumsBlobs.defaultVideoMeta(blobName)
        else:
            meta = AlbumsBlobs.defaultMeta(blobName)
        meta['origName'] = origName or (blobName or '')
        # createdBy is the author of the first upload only (answer 5)
        meta['createdBy'] = createdBy
        ext = os.path.splitext(blobName)[1].lstrip('.')
        meta['mime'] = mime or AlbumsBlobs.mimeByExt(ext)
        path = s.blobPath(blobName, kind=kind)
        if kind == 'video':
            if path and os.path.isfile(path):
                meta['size'] = os.path.getsize(path)
            meta.update(s.videoInfo(blobName, kind=kind))
        elif body is not None:
            meta['size'] = len(body)
            w, h = s.imageSize(body)
            if w and h:
                w, h = s.orientationSize(body, w, h)
                meta['width'] = w
                meta['height'] = h
            meta.update(s.metaBlocks('photo', blobName, body=body))
        else:
            if path and os.path.isfile(path):
                meta['size'] = os.path.getsize(path)
            meta.update(s.metaBlocks('photo', blobName, body=None))
        meta['metaVersion'] = AlbumsBlobs.META_VERSION
        meta['added'] = now()
        meta['updated'] = now()
        return s.saveMeta(hash, meta, kind=kind)

    def updateMeta(s, hash, description=None, tags=None, origName=None,
                   privacy=None, kind=None):
        """Updates the meta.

        Args:
            hash (str): the sha256 hash of the blob content (64 hex digits)
            description (str or None): the description text; None keeps the
                                       current one
            tags (list or str): the tags (a list or a line with commas); None
                                keeps the current ones
            origName (str): the orig name.
            privacy (str or None): the privacy level: "public", "private" or
                                   "superPrivate"; None keeps the current one
            kind (str): the kind of media: "photo", "video" or None for both
        Returns:
            dict: the update meta
        """
        with s.lock:
            if kind is None:
                kind = AlbumsBlobs.kindOfBlob(s.blobNameByHash(hash) or '')
            meta = s.meta(hash, kind=kind)
            if description is not None:
                meta['description'] = str(description).strip()
            if tags is not None:
                meta['tags'] = AlbumsBlobs.normalizeTags(tags)
            if origName is not None and str(origName).strip():
                meta['origName'] = str(origName).strip()
            if privacy is not None:
                privacy = str(privacy)
                if privacy not in Album.Privacy.LEVELS:
                    raise PhotoError(
                        "invalid privacy level: %s" % privacy)
                meta['privacy'] = privacy
            return s.saveMeta(hash, meta, kind=kind)

    # ----- space control (see 6 of todo3) -----

    def freeSpace(s):
        """Returns the free space.
        Returns:
            int or None: the free space
        """
        try:
            usage = shutil.disk_usage(s.albums.storageDir())
            return usage.free
        except OSError:
            try:
                usage = shutil.disk_usage(s.dirPath())
                return usage.free
            except OSError:
                return None

    def diskTotal(s):
        """Returns the disk total.
        Returns:
            int: the disk total
        """
        try:
            return shutil.disk_usage(s.albums.storageDir()).total
        except OSError:
            return None

    def reserve(s):
        """Returns the reserve.
        Returns:
            int: the reserve
        """
        return confInt(s.conf.photoalbum, 'minFreeDiskSpace', 1000000000)

    def quotaLimit(s):
        """Returns the quota limit.
        Returns:
            int: the quota limit
        """
        return confInt(s.conf.photoalbum, 'videoStorageLimit',
                       21474836480)

    def kindUsed(s, kind='photo'):
        """Returns the kind used.

        Args:
            kind (str): the kind of media: "photo", "video" or None for both
        Returns:
            int: the kind used
        """
        # Total size of the real blob files of the directory (6.1.1)
        directory = s.dirPath(kind)
        exts = (AlbumsBlobs.VIDEO_EXTS if kind == 'video'
                else AlbumsBlobs.IMAGE_EXTS)
        total = 0
        try:
            entries = list(os.scandir(directory))
        except OSError:
            return 0
        for entry in entries:
            if entry.is_symlink() or not entry.is_file(follow_symlinks=False):
                continue
            m = AlbumsBlobs.BLOB_RE.match(entry.name)
            if not m or m.group(2) not in exts:
                continue
            try:
                total += entry.stat(follow_symlinks=False).st_size
            except OSError:
                pass
        return total

    def videoUsed(s):
        """Returns the video used.
        Returns:
            int: the video used
        """
        return s.kindUsed('video')

    def quotaLeft(s):
        """Returns the quota left.
        Returns:
            int: the quota left
        """
        limit = s.quotaLimit()
        if not limit:
            return None
        return max(limit - s.videoUsed(), 0)

    def maxSizeFor(s, kind='photo'):
        """Returns the max size for.

        Args:
            kind (str): the kind of media: "photo", "video" or None for both
        Returns:
            int: the max size for
        """
        if kind == 'video':
            return confInt(s.conf.photoalbum, 'maxVideoSize',
                           10737418240)
        return confInt(s.conf.photoalbum, 'maxPhotoSize', 40000000)

    def checkSizeLimit(s, size, kind='photo', origName=''):
        """Checks the size limit.

        Args:
            size (int): the size in bytes
            kind (str): the kind of media: "photo", "video" or None for both
            origName (str): the orig name.
        """
        maxSize = s.maxSizeFor(kind)
        if maxSize and size > maxSize:
            raise UploadError(
                "file is too large: %s (maximum %s)" % (
                    humanSize(size), humanSize(maxSize)),
                code='tooLarge')

    def checkSpace(s, size, kind='photo', origName=''):
        """Checks the space.

        Args:
            size (int): the size in bytes
            kind (str): the kind of media: "photo", "video" or None for both
            origName (str): the orig name.
        """
        # Video quota (6.1.3) and free disk reserve (6.3.2) checks
        size = int(size or 0)
        if kind == 'video':
            limit = s.quotaLimit()
            if limit:
                used = s.videoUsed()
                if used + size > limit:
                    raise UploadError(
                        "not enough space in the video storage: need %s, "
                        "available %s (quota %s)" % (
                            humanSize(size),
                            humanSize(max(limit - used, 0)),
                            humanSize(limit)),
                        code='videoQuotaExceeded')
        free = s.freeSpace()
        if free is None:
            return
        reserve = s.reserve()
        if reserve and free - size < reserve:
            raise UploadError(
                "not enough free disk space: need %s, "
                "free %s, reserve %s" % (
                    humanSize(size), humanSize(free),
                    humanSize(reserve)),
                code='noFreeSpace')
        if free < size:
            raise UploadError(
                "not enough free disk space: need %s, "
                "free %s, reserve %s" % (
                    humanSize(size), humanSize(free),
                    humanSize(reserve)),
                code='notEnoughDisk')

    def checkUpload(s, size, kind, foldered=True):
        """Checks the upload.

        Args:
            size (int): the size in bytes
            kind (str): the kind of media: "photo", "video" or None for both
            foldered (bool): True when the album folder must exist for the
                             upload
        """
        # Full pre-check of one file: size limit, quota, free space.
        s.checkSizeLimit(size, kind)
        s.checkSpace(size, kind)

    # ----- writing blobs -----

    def _storeBody(s, hash, blobName, body, origName='', mime='',
                   checkLimit=False, createdBy=None, kind=None):
        """Stores the body.

        Args:
            hash (str): the sha256 hash of the blob content (64 hex digits)
            blobName (str): the blob name.
            body (bytes): the whole content of the small file
            origName (str): the orig name.
            mime (str): the content type ("image/jpeg"); "" to sniff it from
                        the content
            checkLimit (bool): True to check the size limit of the upload
            createdBy (int or None): the id of the user of the record
            kind (str): the kind of media: "photo", "video" or None for both
        Returns:
            dict: the store body
        """
        if not body:
            raise UploadError("file is empty: %s" % (origName or blobName))
        if kind is None:
            kind = AlbumsBlobs.kindOfBlob(blobName)
        if checkLimit:
            s.checkSizeLimit(len(body), kind, origName)
        path = s.blobPath(blobName, kind=kind)
        if not os.path.isfile(path):
            s.checkSpace(len(body), kind, origName)
            os.makedirs(s.dirPath(kind), exist_ok=True)
            tmpName = "%s.tmp.%d_%d" % (path, os.getpid(),
                                        threading.get_ident())
            with open(tmpName, 'wb') as f:
                f.write(body)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmpName, path)
        s.physicalFor(kind)[hash] = blobName
        sniffed = (AlbumsBlobs.sniffMime(body) or mime or
                   AlbumsBlobs.mimeByExt(
                       os.path.splitext(blobName)[1].lstrip('.')))
        meta = s.ensureMeta(hash, blobName, origName=origName,
                            mime=sniffed, body=body, createdBy=createdBy,
                            kind=kind)
        return meta

    def _extOrError(s, body, origName, mime):
        """Returns the ext or error.

        Args:
            body (bytes): the whole content of the small file
            origName (str): the orig name.
            mime (str): the content type ("image/jpeg"); "" to sniff it from
                        the content
        Returns:
            str: the ext or error
        """
        ext = s.extForBody(body, origName, mime or '')
        if ext:
            return ext
        raise UploadError("unsupported file type: %s" % (
            origName or 'file'), code='unsupportedType')

    def importBytes(s, origName, body, mime=None, checkLimit=True,
                    createdBy=None):
        """Imports the bytes.

        Args:
            origName (str): the orig name.
            body (bytes): the whole content of the small file
            mime (str): the content type ("image/jpeg"); "" to sniff it from
                        the content
            checkLimit (bool): True to check the size limit of the upload
            createdBy (int or None): the id of the user of the record
        Returns:
            tuple: the import bytes
        """
        # Import bytes as a blob (used by small uploads and tests).
        # Returns tuple (hash, blobName, meta).
        if not body:
            raise UploadError("file is empty: %s" % (origName or 'file'))
        ext = s._extOrError(body, origName, mime)
        sniffed = AlbumsBlobs.sniffMime(body)
        kind = (AlbumsBlobs.kindForMime(sniffed) if sniffed else None)
        if kind is None:
            kind = AlbumsBlobs.kindForExt(ext) or 'photo'
        if not sniffed:
            mime = mime or AlbumsBlobs.mimeByExt(ext)
        else:
            mime = sniffed
        hash = hashlib.sha256(body).hexdigest()
        converted = s.convertedSuccessor(hash, kind)
        if converted:
            # 29.12: this very video is in the storage already converted
            newHash = converted.split('.')[0]
            return newHash, converted, s.meta(newHash, kind='video')
        blobName = "%s.%s" % (hash, ext)
        with s.lock:
            meta = s._storeBody(hash, blobName, body, origName=origName,
                                mime=mime, checkLimit=checkLimit,
                                createdBy=createdBy, kind=kind)
            if kind == 'video' and not sniffed:
                meta['unknownContainer'] = True
                meta = s.saveMeta(hash, meta, kind=kind)
            return hash, blobName, meta

    def _precheckStream(s, contentLength, origName, mime, kind,
                        checkLimit=True):
        """Returns the precheck stream.

        Args:
            contentLength (int): the content length.
            origName (str): the orig name.
            mime (str): the content type ("image/jpeg"); "" to sniff it from
                        the content
            kind (str): the kind of media: "photo", "video" or None for both
            checkLimit (bool): False to skip the upload size limit (17.21)
        """
        # Fast refusal by Content-Length before the body is read (6.2.3)
        if contentLength:
            if checkLimit:
                s.checkSizeLimit(contentLength, kind, origName)
            s.checkSpace(contentLength, kind, origName)

    def importStream(s, readChunk, contentLength, origName, mime='',
                     createdBy=None, checkLimit=True):
        """Imports the stream.

        Args:
            readChunk (callable): the read chunk.
            contentLength (int): the content length.
            origName (str): the orig name.
            mime (str): the content type ("image/jpeg"); "" to sniff it from
                        the content
            createdBy (int or None): the id of the user of the record
            checkLimit (bool): False to import a file that is already in the
                storage even when it is over the upload size limit (17.21: a
                real file of albums/ is moved into the blob store)
        Returns:
            dict: the import stream
        """
        # Streaming upload (7.4): the request body is written into a
        # temporary file in storage/.tmp/ with sha256 and size counted on
        # the fly. readChunk(n) returns bytes, b'' at the end of the body
        # and None on a broken connection. Returns dict with keys
        # hash, sourceHash, blobName, kind, meta, duplicate, size.
        tmpDir = s.tmpDirPath()
        os.makedirs(tmpDir, exist_ok=True)
        tmpName = os.path.join(tmpDir, "%s%d_%d_%d" % (
            AlbumsBlobs.TEMP_PREFIX, os.getpid(),
            threading.get_ident(), nowMs()))
        digest = hashlib.sha256()
        size = 0
        head = b''
        kind = None
        zeroKindChecked = False
        try:
            with open(tmpName, 'wb') as f:
                while True:
                    chunk = readChunk(262144)
                    if chunk is None:
                        raise UploadError(
                            "upload aborted: %s" % (
                                origName or 'file'),
                            code='uploadAborted')
                    if not chunk:
                        break
                    if not head:
                        head = chunk[:512]
                        kind = s.kindForMedia(head, origName, mime)
                        if kind is None:
                            sniffed = AlbumsBlobs.sniffMime(head)
                            if sniffed is None:
                                raise UploadError(
                                    "unsupported file type: %s" % (
                                        origName or 'file'),
                                    code='unsupportedType')
                        s._precheckStream(contentLength, origName, mime,
                                          kind, checkLimit)
                        zeroKindChecked = True
                    size += len(chunk)
                    if checkLimit:
                        s.checkSizeLimit(size, kind, origName)
                    digest.update(chunk)
                    f.write(chunk)
                f.flush()
                os.fsync(f.fileno())
            if kind is None:
                raise UploadError(
                    "unsupported file type: %s" % (
                        origName or 'file'), code='unsupportedType')
            if size == 0:
                raise UploadError("file is empty: %s" % (
                    origName or 'file'))
            sniffed = AlbumsBlobs.sniffMime(head)
            ext = s.extForBody(head, origName, mime or '')
            if not ext:
                raise UploadError(
                    "unsupported file type: %s" % (
                        origName or 'file'), code='unsupportedType')
            if sniffed:
                kind = AlbumsBlobs.kindForMime(sniffed) or kind
            hash = digest.hexdigest()
            blobName = "%s.%s" % (hash, ext)
            converted = s.convertedSuccessor(hash, kind)
            if converted:
                # 29.12: the same video is already converted here: the
                # folder gets a link to that blob, the old file is not
                # stored (the temporary file is removed in finally)
                newHash = converted.split('.')[0]
                return {'hash': newHash, 'sourceHash': hash,
                        'blobName': converted,
                        'kind': 'video', 'meta': s.meta(newHash,
                                                        kind='video'),
                        'duplicate': True, 'size': size}
            with s.lock:
                duplicate = s.exists(hash, kind)
                if not duplicate:
                    # repeat the checks by the real size (7.4.4)
                    s.checkSpace(size, kind, origName)
                target = s.blobPath(blobName, kind=kind)
                if not os.path.isfile(target):
                    os.makedirs(s.dirPath(kind), exist_ok=True)
                    try:
                        os.replace(tmpName, target)
                    except OSError:
                        shutil.move(tmpName, target)
                    # 22.3.2: the size is read back from disk
                    try:
                        onDisk = os.path.getsize(target)
                    except OSError:
                        onDisk = -1
                    if onDisk != size:
                        raise UploadError(
                            "file write error %s: wrote %d of %d" % (
                                origName or blobName, onDisk, size),
                            code='writeError')
                s.physicalFor(kind)[hash] = blobName
                meta = s.ensureMeta(hash, blobName, origName=origName,
                                    mime=sniffed or mime or
                                    AlbumsBlobs.mimeByExt(ext),
                                    createdBy=createdBy, kind=kind)
                if kind == 'video' and sniffed is None:
                    meta['unknownContainer'] = True
                    meta = s.saveMeta(hash, meta, kind=kind)
                if kind == 'photo' and not meta.get('width'):
                    # 4.4: the body was never in memory here, so the
                    # dimensions are read from the stored file
                    meta = s.fillPhotoSize(hash, meta, kind=kind)
            return {'hash': hash, 'sourceHash': hash, 'blobName': blobName,
                    'kind': kind, 'meta': meta, 'duplicate': duplicate,
                    'size': size}
        finally:
            try:
                if os.path.isfile(tmpName):
                    os.remove(tmpName)
            except OSError:
                pass

    @staticmethod
    def warnCbCall(warnCb, text, path=None):
        """Returns the warn cb call.

        Args:
            warnCb (callable): the warn cb.
            text (str): the text to work with
            path (str): the slug path of an album ("bunkery/granit"), "" for
                        the storage root
        """
        # 17.10: a warning callback may take the absolute path of the
        # bad file as a second argument; a plain list.append still works
        if not warnCb:
            return
        try:
            warnCb(text, path)
        except TypeError:
            warnCb(text)


    def importFile(s, srcPath, origName=None, warnCb=None, checkLimit=False):
        """Imports a real media file of albums/ into the blob store.

        The file is read and hashed by chunks (17.21): a video of a few
        gigabytes is copied, never loaded into memory, so the
        actualization imports it on a small machine too. The whole work
        is done by importStream: the same way as an upload from the
        browser (a temporary file in storage/.tmp/, sha256 and size
        counted on the fly, then an atomic move into blob_photo/ or
        blob_video/). The source file is removed only after the blob is
        in place.

        Args:
            srcPath (str): the full path of the real file in albums/.
            origName (str or None): the name of the file in its album (the
                name of the file on the disk when None).
            warnCb (callable): the callback that takes the text of a warning
                and the path of the bad file (None - no warnings).
            checkLimit (bool): True to refuse a file over the upload size
                limit of the configuration.
        Returns:
            tuple or None: (hash, blobName) of the blob of the file, None
                when the file is not a media file, is empty or could not
                be imported.
        """
        origName = origName or os.path.basename(srcPath)
        try:
            size = os.path.getsize(srcPath)
            handle = open(srcPath, 'rb')
        except OSError as e:
            AlbumsBlobs.warnCbCall(
                warnCb, "не удалось прочитать файл %s: %s" % (srcPath, e),
                srcPath)
            return None

        def readChunk(n):
            return handle.read(n)

        try:
            if not size:
                return None
            try:
                result = s.importStream(readChunk, size, origName,
                                        checkLimit=checkLimit)
            except UploadError as e:
                # an empty file, a file of an unknown type or a file that
                # could not be written: the same as before, a warning and
                # the file stays where it is
                if e.code() not in ('unsupportedType',):
                    AlbumsBlobs.warnCbCall(
                        warnCb, "ошибка импорта %s: %s" % (srcPath, e),
                        srcPath)
                return None
        except OSError as e:
            AlbumsBlobs.warnCbCall(
                warnCb, "ошибка импорта %s: %s" % (srcPath, e), srcPath)
            return None
        finally:
            try:
                handle.close()
            except OSError:
                pass
        # 29.12: the file is the source of a video already converted here:
        # the blob of that video takes the link, the old file is removed
        hash = result.get('hash')
        blobName = result.get('blobName')
        try:
            os.remove(srcPath)
        except OSError as e:
            AlbumsBlobs.warnCbCall(
                warnCb, "не удалось удалить исходный файл %s: %s" % (
                    srcPath, e), srcPath)
        return hash, blobName

    # ----- video info and posters (see 4.7) -----

    def _probeTools(s):
        """Probes the tools.
        """
        if s.probeChecked:
            return
        s.probeChecked = True
        mode = confStr(s.conf.photoalbum, 'videoPosters', 'auto')
        if mode == 'off':
            return
        for name in ('ffmpeg', 'ffprobe'):
            try:
                found = shutil.which(name)
            except Exception:
                found = None
            if name == 'ffmpeg':
                s.ffmpeg = found
            else:
                s.ffprobe = found

    def _runTool(s, args, timeout=10):
        """Runs the tool.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
            timeout (int or None): how many seconds to wait; None means without
                                   a limit
        Returns:
            str or None: the run tool
        """
        try:
            res = subprocess.run(args, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL,
                                 timeout=timeout)
        except Exception as e:
            s.log.info("tool %s error: %s" % (args[0], e))
            return None
        if res.returncode != 0:
            return None
        return res.stdout

    def _ffprobeJson(s, path):
        """Returns the ffprobe json.

        Args:
            path (str): the slug path of an album ("bunkery/granit"), "" for
                        the storage root
        Returns:
            str: the ffprobe json
        """
        # the whole ffprobe answer (5.11): parsed JSON or None
        out = s._runTool([s.ffprobe, '-v', 'error', '-print_format',
                          'json', '-show_format', '-show_streams', path])
        if not out:
            return None
        try:
            data = json.loads(out.decode('utf-8', 'replace'))
        except ValueError:
            return None
        return data if isinstance(data, dict) else None


    def _ffprobeInfo(s, path):
        """Returns the ffprobe info.

        Args:
            path (str): the slug path of an album ("bunkery/granit"), "" for
                        the storage root
        Returns:
            dict: the ffprobe info
        """
        data = s._ffprobeJson(path) or {}
        result = {}
        fmt = data.get('format') or {}
        streams = data.get('streams') or []
        if fmt.get('duration') is not None:
            try:
                result['duration'] = round(float(fmt['duration']), 3)
            except (TypeError, ValueError):
                pass
        for stream in streams:
            if stream.get('codec_type') != 'video':
                continue
            for key in ('width', 'height'):
                if stream.get(key) is not None:
                    try:
                        result[key] = int(stream[key])
                    except (TypeError, ValueError):
                        pass
            if stream.get('codec_name'):
                result['codec'] = str(stream['codec_name'])
            break
        return result

    def _durationByHeader(s, path):
        """Returns the duration by header.

        Args:
            path (str): the slug path of an album ("bunkery/granit"), "" for
                        the storage root
        Returns:
            float or None: the duration by header
        """
        # Simple MP4/MOV duration parsing (mvhd box), see 4.7.2
        try:
            with open(path, 'rb') as f:
                head = f.read(65536)
        except OSError:
            return None
        i = head.find(b'mvhd')
        if i < 0 or len(head) < i + 36:
            return None
        version = head[i + 4]
        try:
            if version == 1:
                timescale = int.from_bytes(head[i + 24:i + 28], 'big')
                duration = int.from_bytes(head[i + 28:i + 36], 'big')
            else:
                timescale = int.from_bytes(head[i + 16:i + 20], 'big')
                duration = int.from_bytes(head[i + 20:i + 24], 'big')
        except Exception:
            return None
        if not timescale:
            return None
        return round(duration / timescale, 3)

    def videoInfo(s, blobName, kind='video'):
        """Returns the video info.

        Args:
            blobName (str): the blob name.
            kind (str): the kind of media: "photo", "video" or None for both
        Returns:
            dict: the video info
        """
        # Video metadata taken from ffprobe (if available) or the file
        # header; a poster is generated when ffmpeg is available.
        result = {'duration': None, 'width': None, 'height': None,
                  'codec': None, 'poster': None,
                  'unknownContainer': False}
        path = s.blobPath(blobName, kind=kind)
        if not os.path.isfile(path):
            return result
        hash = os.path.splitext(blobName)[0]
        data = s.metaJson(hash, kind, renameBroken=False)
        if isinstance(data, dict):
            for key in ('duration', 'width', 'height', 'codec', 'poster',
                        'unknownContainer'):
                if data.get(key) is not None:
                    result[key] = data[key]
        s._probeTools()
        probe = s._ffprobeJson(path) if s.ffprobe else None
        block = s.videoMeta.fromFile(path, probe=probe)
        result['video'] = block
        for key in ('duration', 'width', 'height', 'codec'):
            if block.get(key) is not None:
                result[key] = block[key]
        if result['duration'] is None:
            result['duration'] = s._durationByHeader(path)
        poster = s.ensurePoster(hash, blobName, kind=kind,
                                duration=result.get('duration'))
        if poster:
            result['poster'] = poster
        return result

    def ensurePoster(s, hash, blobName=None, kind='video', duration=None):
        """Ensures the poster.

        Args:
            hash (str): the sha256 hash of the blob content (64 hex digits)
            blobName (str): the blob name.
            kind (str): the kind of media: "photo", "video" or None for both
            duration (float or None): the length of the video in seconds
        Returns:
            str or None: the ensure poster
        """
        posterName = "%s.jpg" % hash
        posterPath = s.posterPath(hash)
        if os.path.isfile(posterPath):
            return posterName
        s._probeTools()
        if not s.ffmpeg:
            return None
        if blobName is None:
            blobName = s.blobNameByHash(hash, kind=kind)
        if not blobName:
            return None
        path = s.blobPath(blobName, kind=kind)
        if not os.path.isfile(path):
            return None
        pos = 1.0
        if duration and duration > 0:
            pos = min(1.0, max(float(duration) * 0.1, 0.1))
        posterDir = s.postersDirPath()
        try:
            os.makedirs(posterDir, exist_ok=True)
        except OSError:
            return None
        tmpName = "%s.tmp.%d_%d.jpg" % (posterPath, os.getpid(),
                                        threading.get_ident())
        # 29.12: ffmpeg 9 (sr90.org) refuses to scale the frames of a
        # converted mp4 whose colour description is unknown ("swscaler:
        # Unsupported input ... csp:unknown"): the input colour options
        # tell it plain BT.709 and the poster is made; without them the
        # frame comes out only unscaled, so those attempts go last
        attempts = [(pos, True, True), (pos, False, True),
                    (0.0, False, True), (pos, True, False),
                    (pos, False, False), (0.0, False, False)]
        for attempt, scale, colors in attempts:
            try:
                if os.path.isfile(tmpName):
                    os.remove(tmpName)
            except OSError:
                pass
            args = [s.ffmpeg, '-v', 'error']
            if colors:
                args += ['-color_primaries', 'bt709',
                         '-color_trc', 'bt709', '-colorspace', 'bt709']
            args += ['-ss', '%.2f' % attempt, '-i', path,
                     '-frames:v', '1']
            if scale:
                args += ['-vf', 'scale=480:-2']
            args += ['-q:v', '4', '-y', tmpName]
            started = time.time()
            out = s._runTool(args, timeout=10)
            if (out is not None and os.path.isfile(tmpName) and
                    os.path.getsize(tmpName) > 0):
                try:
                    os.replace(tmpName, posterPath)
                except OSError as e:
                    s.log.err("can't place poster %s: %s" % (posterPath, e))
                    return None
                return posterName
            if time.time() - started >= 8.0:
                # 29.12: ffmpeg was killed by the timeout: a slow or
                # hanging decoder, other arguments will not help either
                break
        try:
            if os.path.isfile(tmpName):
                os.remove(tmpName)
        except OSError:
            pass
        return None

    # ----- conflicts, orphans, metadata files -----

    def resolveConflicts(s, warnCb=None):
        """Resolves the conflicts.

        Args:
            warnCb (callable): the warn cb.
        """
        # Unison conflict copies of blob metadata: keep record with the
        # largest 'updated', move others to .cache/conflicts/.
        conflictsDir = s.conflictsDirPath()
        for kind in AlbumsBlobs.KINDS:
            s._resolveConflictsDir(kind, conflictsDir, warnCb)

    def _resolveConflictsDir(s, kind, conflictsDir, warnCb=None):
        """Resolves the conflicts dir.

        Args:
            kind (str): the kind of media: "photo", "video" or None for both
            conflictsDir (str): the directory for the conflicting files
            warnCb (callable): the warn cb.
        """
        directory = s.dirPath(kind)
        try:
            entries = sorted(os.listdir(directory))
        except OSError:
            return
        groups = {}
        for name in entries:
            m = AlbumsBlobs.CONFLICT_RE.match(name)
            if not m:
                continue
            hash = m.group(1)
            groups.setdefault(hash, []).append(name)
        for hash, names in groups.items():
            mainName = "%s.json" % hash
            mainPath = "%s/%s" % (directory, mainName)
            candidates = []
            if os.path.isfile(mainPath):
                data = s._readJsonFile(mainPath, renameBroken=False)
                if isinstance(data, dict):
                    candidates.append((data.get('updated', 0), mainName,
                                       mainPath, data))
            for name in names:
                path = "%s/%s" % (directory, name)
                data = s._readJsonFile(path, renameBroken=False)
                if isinstance(data, dict):
                    candidates.append((data.get('updated', 0), name, path,
                                       data))
            if not candidates:
                continue
            candidates.sort(key=lambda row: (row[0], row[1] == mainName))
            best = candidates[-1]
            os.makedirs(conflictsDir, exist_ok=True)
            for row in candidates:
                if row[1] == best[1]:
                    continue
                dest = "%s/%s" % (conflictsDir, row[1])
                try:
                    os.replace(row[2], dest)
                except OSError as e:
                    s.log.err("can't move conflict %s: %s" % (row[2], e))
            if best[1] != mainName:
                try:
                    if os.path.isfile(mainPath):
                        oldPath = "%s/%s.old.%d" % (conflictsDir, mainName,
                                                    now())
                        os.replace(mainPath, oldPath)
                    os.replace(best[2], mainPath)
                except OSError as e:
                    s.log.err("can't apply conflict resolution for %s: %s" % (
                              hash, e))
                    continue
            s.metaCacheClear()
            AlbumsBlobs.warnCbCall(
                warnCb,
                "разрешён конфликт метаданных %s %s: оставлена запись "
                "с updated=%s" % ('видео' if kind == 'video' else 'фото',
                                  hash, best[0]),
                s.metaPath(hash, kind))

    def cleanupOrphans(s, usedPhoto, usedVideo=None, warnCb=None,
                       progress=None):
        """Cleans the orphans.

        Args:
            usedPhoto (set): the hashes of the photos in use
            usedVideo (set): the hashes of the videos in use
            warnCb (callable): the warn cb.
            progress (StatusProgress): the progress of the running task: it
                                       reports the steps and stops the task on
                                       cancel
        Returns:
            int: the cleanup orphans
        """
        # Delete physical blobs, metadata and posters which are not
        # referenced by any folder link.
        removed = 0
        if usedVideo is None and isinstance(usedPhoto, dict):
            usedVideo = usedPhoto.get('video', set())
            usedPhoto = usedPhoto.get('photo', set())
        used = {'photo': set(usedPhoto or ()),
                'video': set(usedVideo or ())}
        total = (len(s.physicalFor('photo')) +
                 len(s.physicalFor('video')))
        checked = 0
        with s.lock:
            for kind in AlbumsBlobs.KINDS:
                phys = s.physicalFor(kind)
                for hash, name in list(phys.items()):
                    checked += 1
                    if progress:
                        progress.step()
                        if checked % 25 == 1 or checked == total:
                            progress.setMessage(
                                "Проверка сирот: %d из %d" % (
                                    checked, total))
                    if hash in used[kind]:
                        continue
                    paths = [s.blobPath(name, kind=kind),
                             s.metaPath(hash, kind), s.thumbPath(hash),
                             s.previewPath(hash), s.posterPath(hash)]
                    for path in paths:
                        try:
                            if os.path.isfile(path):
                                os.remove(path)
                        except OSError as e:
                            s.log.err("can't remove orphan %s: %s" % (
                                path, e))
                    phys.pop(hash, None)
                    removed += 1
                # metadata for non-existing blobs
                directory = s.dirPath(kind)
                try:
                    entries = list(os.listdir(directory))
                except OSError:
                    entries = []
                for name in entries:
                    if not name.endswith('.json'):
                        continue
                    if name == 'metadata.json':
                        continue
                    hash = name[:-5]
                    if not AlbumsBlobs.HASH_RE.match(hash):
                        continue
                    if hash in phys:
                        continue
                    try:
                        os.remove("%s/%s" % (directory, name))
                    except OSError as e:
                        s.log.err("can't remove orphan metadata %s: %s" % (
                            name, e))
            s.metaCacheClear()
            # posters of non-existing videos
            try:
                posters = list(os.listdir(s.postersDirPath()))
            except OSError:
                posters = []
            for name in posters:
                if not name.endswith('.jpg'):
                    continue
                hash = name[:-4]
                if not AlbumsBlobs.HASH_RE.match(hash):
                    continue
                if hash in used['video']:
                    continue
                try:
                    os.remove("%s/%s" % (s.postersDirPath(), name))
                except OSError as e:
                    s.log.err("can't remove orphan poster %s: %s" % (
                        name, e))
        return removed

    def cleanupStray(s, maxAge=3600):
        """Removes the stale temporary files of the blob store (17.9).

        rsync writes a file to a neighbour temporary name
        (".<name>.XXXXXX") and renames it when the whole file arrived.
        A killed synchronization may leave such a name in blob_photo/,
        blob_video/ or posters/. Such names are never a part of the
        storage (scanPhysical skips them), so they are only junk: the
        stale ones (older than maxAge) are removed here. Dot files of
        albums/ are not touched: that is the owner's area.

        Args:
            maxAge (int): the age in seconds after which a stray file is
                removed (0 - any age).
        Returns:
            int: how many files were removed.
        """
        directories = [s.dirPath('photo'), s.dirPath('video'),
                       s.postersDirPath()]
        border = now() - maxAge
        removed = 0
        for directory in directories:
            try:
                entries = list(os.scandir(directory))
            except OSError:
                continue
            for entry in entries:
                if not entry.name.startswith('.'):
                    continue
                try:
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    if (maxAge and
                            entry.stat().st_mtime > border):
                        continue
                    os.remove(entry.path)
                    removed += 1
                except OSError as e:
                    s.log.info("can't remove stray %s: %s" % (
                        entry.path, e))
        return removed

    def recalcMetadataFile(s, kind='photo', progress=None):
        """Recalculates the metadata file.

        Args:
            kind (str): the kind of media: "photo", "video" or None for both
            progress (StatusProgress or None): the progress of the running
                task: one step per blob (17.13: the sizes of the blobs on
                a slow disk are read for a long time, the window of the
                task must show how far it is)
        Returns:
            str: the recalc metadata file
        """
        # blob_photo|blob_video/metadata.json is a local cache of the
        # directory size. It is not synchronised and is not a source of
        # truth (see 4.4).
        directory = s.dirPath(kind)
        phys = s.physicalFor(kind)
        total = 0
        blobs = {}
        for hash, name in phys.items():
            path = s.blobPath(name, kind=kind)
            if progress:
                progress.step()
            try:
                size = os.path.getsize(path)
            except OSError:
                continue
            total += size
            if kind == 'video':
                entry = {'size': size, 'kind': 'video'}
                meta = s.meta(hash, renameBroken=False, kind=kind)
                for key in ('duration', 'width', 'height'):
                    if meta.get(key) is not None:
                        entry[key] = meta[key]
                blobs[name] = entry
        path = "%s/metadata.json" % directory
        data = s._readJsonFile(path, renameBroken=True)
        if (isinstance(data, dict) and data.get('size') == total and
                data.get('count') == len(phys) and 'updated' in data):
            return data
        data = {'size': total, 'updated': now(), 'count': len(phys)}
        if kind == 'video':
            data['kind'] = 'video'
            data['blobs'] = blobs
        s.writeJson(path, data)
        return data

    # ----- metadata blocks: exif of photos, video of videos (5.11) -----

    @staticmethod
    def metaKey(kind):
        """Returns the meta key.

        Args:
            kind (str): the kind of media: "photo", "video" or None for both
        Returns:
            str: the meta key
        """
        return AlbumsBlobs.META_KEYS.get(kind, 'exif')


    def metaBlockDone(s, meta, kind):
        """Returns the meta block done.

        Args:
            meta (dict): the metadata of a blob or of an album
            kind (str): the kind of media: "photo", "video" or None for both
        Returns:
            bool: True or False: the answer of the check "meta block done"
        """
        # 8.1, 8.5: the block is read when the key is there (an empty
        # dict means "read, nothing found") and the parse version is
        # not older than META_VERSION
        if not isinstance(meta, dict):
            return False
        if not isinstance(meta.get(AlbumsBlobs.metaKey(kind)), dict):
            return False
        try:
            version = int(meta.get('metaVersion') or 0)
        except (TypeError, ValueError):
            version = 0
        return version >= AlbumsBlobs.META_VERSION


    def metaBlocks(s, kind, blobName, body=None):
        """Returns the meta blocks.

        Args:
            kind (str): the kind of media: "photo", "video" or None for both
            blobName (str): the blob name.
            body (bytes): the whole content of the small file
        Returns:
            dict: the meta blocks
        """
        # 5.11: read the blocks from the blob file itself. The
        # blob is only read, never written. A missing or unreadable
        # file raises: the caller then writes nothing and the next run
        # tries again (8.7).
        path = s.blobPath(blobName, kind=kind)
        if kind == 'video':
            try:
                with open(path, 'rb') as f:
                    f.read(1)
            except OSError as e:
                raise PhotoError("can't read blob %s: %s" % (blobName, e))
            s._probeTools()
            probe = s._ffprobeJson(path) if s.ffprobe else None
            return {'video': s.videoMeta.fromFile(path, probe=probe)}
        if body is None:
            try:
                with open(path, 'rb') as f:
                    body = f.read(AlbumsBlobs.Exif.HEAD_BYTES)
            except OSError as e:
                raise PhotoError("can't read blob %s: %s" % (blobName, e))
        return {'exif': s.exif.fromBody(body)}


    def fillMetaOf(s, meta, hash, kind, blobName=None, body=None):
        """Fills the meta of.

        Args:
            meta (dict): the metadata of a blob or of an album
            hash (str): the sha256 hash of the blob content (64 hex digits)
            kind (str): the kind of media: "photo", "video" or None for both
            blobName (str): the blob name.
            body (bytes): the whole content of the small file
        Returns:
            dict: the fill meta of
        """
        # 8.6: the block is written into <hash>.json, "updated" stays
        meta = dict(meta)
        if blobName is None:
            blobName = s.blobNameByHash(hash, kind=kind)
        if not blobName:
            return meta
        meta.update(s.metaBlocks(kind, blobName, body=body))
        meta['metaVersion'] = AlbumsBlobs.META_VERSION
        return s.saveMeta(hash, meta, kind=kind, touch=False, sync=False)


    def needMeta(s, hash, kind, force=False):
        """Answers whether the object needs meta.

        Args:
            hash (str): the sha256 hash of the blob content (64 hex digits)
            kind (str): the kind of media: "photo", "video" or None for both
            force (bool): True to redo the work even when it looks done
        Returns:
            bool: True when the object needs meta
        """
        if force:
            return True
        data = s.metaJson(hash, kind, renameBroken=False)
        if not isinstance(data, dict):
            return True
        return not s.metaBlockDone(data, kind)


    def pendingMeta(s, force=False):
        """Returns the pending meta.

        Args:
            force (bool): True to redo the work even when it looks done
        Returns:
            list: the pending meta
        """
        # 8.4: the blobs of the physical storage without the block
        rows = []
        for kind in AlbumsBlobs.KINDS:
            physical = s.physicalFor(kind)
            if not physical:
                physical = s.scanPhysical(kind)
            for hash, blobName in sorted(physical.items()):
                if s.needMeta(hash, kind, force=force):
                    rows.append((kind, hash, blobName))
        return rows


    def countPendingMeta(s, force=False):
        """Counts the pending meta.

        Args:
            force (bool): True to redo the work even when it looks done
        Returns:
            int: the count pending meta
        """
        return len(s.pendingMeta(force=force))


    def fillMeta(s, force=False, progress=None, warnCb=None):
        """Fills the meta.

        Args:
            force (bool): True to redo the work even when it looks done
            progress (StatusProgress): the progress of the running task: it
                                       reports the steps and stops the task on
                                       cancel
            warnCb (callable): the warn cb.
        Returns:
            dict: the fill meta
        """
        # 8.7: read the exif/video blocks for the blobs that have
        # none (or whose parse version is older). force=True rereads
        # every block.
        rows = s.pendingMeta(force=force)
        total = len(rows)
        result = {'total': total, 'read': 0, 'errors': 0,
                  'warnings': 0, 'suppressed': 0}
        if progress:
            progress.setMessage("Чтение метаданных: 0 из %d" % total)
        for i, (kind, hash, blobName) in enumerate(rows):
            if progress:
                progress.setMessage("Чтение метаданных: %d из %d" % (
                    i + 1, total))
            try:
                meta = s.meta(hash, kind=kind)
                s.fillMetaOf(meta, hash, kind, blobName=blobName)
                result['read'] += 1
            except Exception as e:
                result['errors'] += 1
                message = "не удалось прочитать метаданные %s: %s" % (
                    blobName, e)
                s.log.info("fillMeta: %s" % message)
                if (warnCb and
                        result['warnings'] < AlbumsBlobs.MAX_META_WARNINGS):
                    result['warnings'] += 1
                    AlbumsBlobs.warnCbCall(warnCb, message,
                                           s.blobPath(blobName, kind=kind))
                else:
                    result['suppressed'] += 1
            if progress:
                progress.step()
        if warnCb and result['suppressed']:
            AlbumsBlobs.warnCbCall(
                warnCb, "и ещё %d ошибок чтения метаданных" %
                result['suppressed'])
        s.log.info("fillMeta: total %d, read %d, errors %d" % (
            total, result['read'], result['errors']))
        return result


    def removeBlob(s, hash, kind=None):
        """Removes the blob.

        Args:
            hash (str): the sha256 hash of the blob content (64 hex digits)
            kind (str): the kind of media: "photo", "video" or None for both
        """
        with s.lock:
            if kind is None:
                name = s.blobNameByHash(hash)
                kind = AlbumsBlobs.kindOfBlob(name or '')
            else:
                name = s.blobNameByHash(hash, kind=kind)
            paths = [s.metaPath(hash, kind), s.thumbPath(hash),
                     s.previewPath(hash), s.posterPath(hash)]
            if name:
                paths.insert(0, s.blobPath(name, kind=kind))
            for path in paths:
                try:
                    if os.path.isfile(path):
                        os.remove(path)
                except OSError as e:
                    s.log.err("can't remove %s: %s" % (path, e))
            s.physicalFor(kind).pop(hash, None)
            s.metaCacheClear()

    def verifyBlob(s, hash, kind='photo', renameBroken=True):
        """Verifies the blob.

        Args:
            hash (str): the sha256 hash of the blob content (64 hex digits)
            kind (str): the kind of media: "photo", "video" or None for both
            renameBroken (bool): True to move a broken file aside and tell the
                                 log
        Returns:
            tuple: the verify blob
        """
        # Full sha256 verification of one blob (22.3.3)
        with s.lock:
            name = s.blobNameByHash(hash, kind=kind)
        if not name:
            return False, 'файл отсутствует'
        path = s.blobPath(name, kind=kind)
        digest = hashlib.sha256()
        try:
            with open(path, 'rb') as f:
                while True:
                    chunk = f.read(1048576)
                    if not chunk:
                        break
                    digest.update(chunk)
        except OSError as e:
            return False, 'не читается: %s' % e
        if digest.hexdigest() != hash:
            return False, 'содержимое не совпадает с именем (sha256)'
        return True, ''

    def quarantineBlob(s, hash, kind='photo'):
        """Quarantines the blob.

        Args:
            hash (str): the sha256 hash of the blob content (64 hex digits)
            kind (str): the kind of media: "photo", "video" or None for both
        Returns:
            str or None: the quarantine blob
        """
        # Move a broken blob out of the storage (see 22.3.1)
        directory = s.albums.quarantineDirPath()
        try:
            os.makedirs(directory, exist_ok=True)
        except OSError as e:
            s.log.err("can't create quarantine %s: %s" % (directory, e))
            return None
        with s.lock:
            name = s.blobNameByHash(hash, kind=kind)
            if not name:
                return None
            src = s.blobPath(name, kind=kind)
            dest = "%s/%s" % (directory, name)
            try:
                os.replace(src, dest)
            except OSError:
                try:
                    shutil.move(src, dest)
                except Exception as e:
                    s.log.err("can't quarantine %s: %s" % (src, e))
                    return None
            s.physicalFor(kind).pop(hash, None)
            for extra in (s.metaPath(hash, kind), s.thumbPath(hash),
                          s.previewPath(hash), s.posterPath(hash)):
                try:
                    if os.path.isfile(extra):
                        os.remove(extra)
                except OSError:
                    pass
            s.metaCacheClear()
        return dest

    # ----- photo thumbnails, previews and sizes -----

    def imageTool(s):
        """Which tool makes thumbnails on this machine (21.2).

        Returns:
            str: "pillow" when Pillow is importable, "ffmpeg" when the
                ffmpeg binary is in PATH, an empty string when neither is
                available (no thumbnails then: ?size= answers with the
                placeholder). The answer is remembered: the check runs
                once per process.
        """
        if s._imageTool is None:
            try:
                from PIL import Image, ImageOps
                s._imageTool = 'pillow'
            except Exception:
                s._imageTool = 'ffmpeg' if shutil.which('ffmpeg') else ''
        return s._imageTool

    def imageSettings(s, kind):
        """The side and the JPEG quality of a thumbnail kind.

        Args:
            kind (str): "thumb" for a tile or "preview" for the viewer.
        Returns:
            tuple: (int side in pixels, int quality).
        """
        if kind == 'preview':
            return s.albums.previewSize(), AlbumsBlobs.PREVIEW_QUALITY
        return s.albums.thumbSize(), AlbumsBlobs.THUMB_QUALITY

    def imagePath(s, hash, kind):
        """The cache file of a thumbnail kind.

        Args:
            hash (str): the sha256 hash of the blob content (64 hex digits)
            kind (str): "thumb" for a tile or "preview" for the viewer.
        Returns:
            str: the path inside .cache/thumbs-<size>/ or previews-<size>/.
        """
        if kind == 'preview':
            return s.previewPath(hash)
        return s.thumbPath(hash)

    def imagePool(s):
        """The pool of the image generations of the blobs (21.7).

        Returns:
            AlbumsBlobsImagePool: the limit of the thumbnails and previews
                made at once with the priority lane of the viewer.
        """
        return s._imagePool

    def ensureThumb(s, hash, priority=False):
        """Makes the tile thumbnail of a photo when it is missing (21.2).

        The thumbnail is made on the request itself and only once: the
        file stays in the cache (the directory is named after the size),
        an existing file is never rebuilt (actualization does not touch
        thumbnails).

        Args:
            hash (str): the sha256 hash of the blob content (64 hex digits)
            priority (bool): True for the viewer of the photos: the
                request goes before the ordinary ones in the queue of
                the generations and waits for its turn longer (21.7).
        Returns:
            bool: True when the thumbnail file is there after the call,
                False when it could not be made (no tool, busy, broken
                file): the caller answers with the placeholder.
        """
        return s.ensureImage(hash, 'thumb', priority)

    def ensurePreview(s, hash, priority=False):
        """Makes the viewer preview (1280 px) of a photo (21.2).

        Args:
            hash (str): the sha256 hash of the blob content (64 hex digits)
            priority (bool): True for the viewer of the photos: the
                request goes before the ordinary ones in the queue of
                the generations (21.7).
        Returns:
            bool: True when the preview file is there after the call.
        """
        return s.ensureImage(hash, 'preview', priority)

    def ensureImage(s, hash, kind='thumb', priority=False):
        """Makes a thumbnail of the given kind when it is missing (21.2).

        Args:
            hash (str): the sha256 hash of the blob content (64 hex digits)
            kind (str): "thumb" (tile) or "preview" (viewer).
            priority (bool): True for the viewer of the photos: such a
                request is served before the ordinary ones that wait in
                the queue now and waits for its turn longer (21.7).
        Returns:
            bool: True when the file is in the cache after the call.
        """
        path = s.imagePath(hash, kind)
        if os.path.isfile(path):
            return True
        tool = s.imageTool()
        if not tool:
            return False
        blobPath = s.blobPathByHash(hash, kind='photo')
        if not blobPath or not os.path.isfile(blobPath):
            return False
        wait = (AlbumsBlobs.IMAGE_WAIT_PRIORITY if priority
                else AlbumsBlobs.IMAGE_WAIT)
        if not s._imagePool.acquire(priority=priority, timeout=wait):
            return False
        try:
            if os.path.isfile(path):
                return True
            size, quality = s.imageSettings(kind)
            if tool == 'pillow':
                return s.makeImagePillow(blobPath, path, size, quality)
            return s.makeImageFfmpeg(blobPath, path, size, quality)
        finally:
            s._imagePool.release()

    def makeImagePillow(s, blobPath, outPath, size, quality):
        """Writes a JPEG thumbnail with Pillow (21.2).

        The JPEG is decoded at the smallest scale that still covers the
        wanted side (Image.draft), so a 12 Mp photo costs a fraction of a
        full decode.

        Args:
            blobPath (str): the full path of the blob file.
            outPath (str): the cache file to write.
            size (int): the largest side in pixels.
            quality (int): the JPEG quality (1..95).
        Returns:
            bool: True when the file is written.
        """
        tmpName = "%s.tmp.%d_%d" % (outPath, os.getpid(),
                                    threading.get_ident())
        try:
            from PIL import Image, ImageOps
            os.makedirs(os.path.dirname(outPath), exist_ok=True)
            with Image.open(blobPath) as src:
                try:
                    src.draft('RGB', (size, size))
                except Exception:
                    pass
                img = ImageOps.exif_transpose(src)
                if img.mode not in ('RGB', 'L'):
                    img = img.convert('RGB')
                img.thumbnail((size, size))
                # 21.2: the thumbnail is drawn on a clean canvas: EXIF,
                # comments and other blocks of the original are not
                # copied into it (a phone photo carries kilobytes of them
                # and the cache file must stay small)
                clean = Image.new(img.mode, img.size)
                clean.paste(img)
                clean.save(tmpName, 'JPEG', quality=quality)
            os.replace(tmpName, outPath)
            return True
        except Exception as e:
            try:
                if os.path.isfile(tmpName):
                    os.remove(tmpName)
            except OSError:
                pass
            s.log.info("can't make image %s for %s: %s" % (
                os.path.basename(outPath), os.path.basename(blobPath), e))
            return False

    def makeImageFfmpeg(s, blobPath, outPath, size, quality):
        """Writes a JPEG thumbnail with ffmpeg (the fallback, 21.2).

        Args:
            blobPath (str): the full path of the blob file.
            outPath (str): the cache file to write.
            size (int): the largest side in pixels.
            quality (int): the JPEG quality of the project (mapped to
                the -q:v scale of ffmpeg).
        Returns:
            bool: True when the file is written.
        """
        ffmpeg = shutil.which('ffmpeg')
        if not ffmpeg:
            return False
        tmpName = "%s.tmp.%d_%d.jpg" % (outPath, os.getpid(),
                                        threading.get_ident())
        qv = '4' if quality >= 80 else '5'
        scale = ("scale='min(%d,iw)':'min(%d,ih)':"
                 "force_original_aspect_ratio=decrease" % (size, size))
        cmd = [ffmpeg, '-v', 'error', '-y', '-i', blobPath, '-vf', scale,
               '-frames:v', '1', '-q:v', qv, tmpName]
        try:
            os.makedirs(os.path.dirname(outPath), exist_ok=True)
            res = subprocess.run(cmd, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT,
                                 stdin=subprocess.DEVNULL, timeout=30)
        except Exception as e:
            s.log.info("ffmpeg failed for %s: %s" % (blobPath, e))
            return False
        try:
            if res.returncode != 0 or not os.path.isfile(tmpName):
                if os.path.isfile(tmpName):
                    os.remove(tmpName)
                return False
            os.replace(tmpName, outPath)
            return True
        except OSError as e:
            s.log.info("can't store image %s: %s" % (outPath, e))
            return False

    def prepareThumbs(s, album=None, kind=None):
        """Warms up thumbnails and previews of one album from the console.

        Not a background task (todo5 1.3): thumbnails are made on request;
        this helper only does the same work for a whole album in advance
        (for example before showing it to guests).

        Args:
            album (Album or str or None): the album or its slug path; None
                means every album of the storage.
            kind (str or None): "thumb", "preview" or None for both.
        Returns:
            dict: {"thumbs": made thumbs, "previews": made previews,
                "failed": how many images could not be made}.
        """
        if album is None:
            albums = list(s.albums.albums.values())
        elif isinstance(album, str):
            albums = [s.albums.byName(album)]
        else:
            albums = [album]
        kinds = [kind] if kind else ['thumb', 'preview']
        result = {'thumbs': 0, 'previews': 0, 'failed': 0}
        for item in albums:
            for linkName in sorted(item.links.keys()):
                blobName = item.links.get(linkName) or ''
                if s.kindOfBlob(blobName) != 'photo':
                    continue
                hash = blobName.split('.')[0]
                for one in kinds:
                    if s.ensureImage(hash, one):
                        result['thumbs' if one == 'thumb' else 'previews'] += 1
                    else:
                        result['failed'] += 1
        return result

    def imageSizeFromFile(s, path, maxBytes=262144):
        """Returns the image size from file.

        Args:
            path (str): the slug path of an album ("bunkery/granit"), "" for
                        the storage root
            maxBytes (int): the largest size in bytes
        Returns:
            str: the image size from file
        """
        # 4.4: dimensions of a photo file. The streaming upload
        # writes the file to disk, so only its head is read (EXIF
        # and SOF of a JPEG are in the first blocks).
        try:
            with open(path, 'rb') as f:
                head = f.read(maxBytes)
        except OSError:
            return (None, None)
        w, h = (None, None)
        try:
            w, h = s.imageSizeByHeader(head)
        except Exception:
            w, h = (None, None)
        if w and h:
            try:
                return s.orientationSize(head, w, h)
            except Exception:
                return (w, h)
        try:
            from PIL import Image
            with Image.open(path) as img:
                w, h = img.size
                try:
                    orientation = img.getexif().get(0x0112, 1)
                except Exception:
                    orientation = 1
                if orientation in (5, 6, 7, 8):
                    return (h, w)
                return (w, h)
        except Exception:
            return (None, None)


    def fillPhotoSize(s, hash, meta, kind='photo'):
        """Fills the photo size.

        Args:
            hash (str): the sha256 hash of the blob content (64 hex digits)
            meta (dict): the metadata of a blob or of an album
            kind (str): the kind of media: "photo", "video" or None for both
        Returns:
            int: the fill photo size
        """
        # width/height are missing for photos imported by the
        # streaming path (before the fix) - restore them once
        if not meta or meta.get('width') and meta.get('height'):
            return meta
        if kind != 'photo':
            return meta
        blobName = meta.get('blob') or s.physicalFor(kind).get(hash)
        if not blobName:
            return meta
        w, h = s.imageSizeFromFile(s.blobPath(blobName, kind=kind))
        if not w or not h:
            return meta
        meta = dict(meta)
        meta['width'] = w
        meta['height'] = h
        return s.saveMeta(hash, meta, kind=kind)


    def imageSize(s, body):
        """Returns the image size.

        Args:
            body (bytes): the whole content of the small file
        Returns:
            int: the image size
        """
        try:
            w, h = s.imageSizeByHeader(body)
            if w and h:
                return (w, h)
        except Exception:
            pass
        try:
            from PIL import Image
            img = Image.open(io.BytesIO(body))
            return img.size
        except Exception:
            return (None, None)

    def imageSizeByHeader(s, body):
        """Returns the image size by header.

        Args:
            body (bytes): the whole content of the small file
        Returns:
            tuple: the image size by header
        """
        if body[:8] == b'\x89PNG\r\n\x1a\n' and len(body) >= 24:
            return (int.from_bytes(body[16:20], 'big'),
                    int.from_bytes(body[20:24], 'big'))
        if body[:6] in (b'GIF87a', b'GIF89a') and len(body) >= 10:
            return (int.from_bytes(body[6:8], 'little'),
                    int.from_bytes(body[8:10], 'little'))
        if body[:2] == b'\xff\xd8':
            i = 2
            while i < len(body) - 9:
                if body[i] != 0xff:
                    i += 1
                    continue
                marker = body[i + 1]
                if marker in (0xd8, 0x01) or 0xd0 <= marker <= 0xd7:
                    i += 2
                    continue
                segLen = int.from_bytes(body[i + 2:i + 4], 'big')
                if 0xc0 <= marker <= 0xcf and marker not in (0xc4, 0xc8, 0xcc):
                    h = int.from_bytes(body[i + 5:i + 7], 'big')
                    w = int.from_bytes(body[i + 7:i + 9], 'big')
                    return (w, h)
                i += 2 + segLen
        if body[:4] == b'RIFF' and body[8:12] == b'WEBP' and len(body) >= 30:
            chunk = body[12:16]
            if chunk == b'VP8 ':
                w = int.from_bytes(body[26:28], 'little') & 0x3fff
                h = int.from_bytes(body[28:30], 'little') & 0x3fff
                return (w, h)
            if chunk == b'VP8L':
                b = int.from_bytes(body[21:25], 'little')
                return ((b & 0x3fff) + 1, ((b >> 14) & 0x3fff) + 1)
            if chunk == b'VP8X':
                w = int.from_bytes(body[24:27], 'little') + 1
                h = int.from_bytes(body[27:30], 'little') + 1
                return (w, h)
        return (None, None)

    def orientationSize(s, body, width, height):
        """Returns the orientation size.

        Args:
            body (bytes): the whole content of the small file
            width (int): the width of the image in pixels
            height (int): the height of the image in pixels
        Returns:
            int: the orientation size
        """
        if body[:2] != b'\xff\xd8':
            return (width, height)
        try:
            from PIL import Image
            img = Image.open(io.BytesIO(body))
            exif = img.getexif()
            orientation = exif.get(0x0112, 1)
            if orientation in (5, 6, 7, 8):
                return (height, width)
        except Exception:
            pass
        return (width, height)




    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())

from Albums_Blobs_Exif import AlbumsBlobsExif
AlbumsBlobs.Exif = AlbumsBlobsExif


from Albums_Blobs_VideoMeta import AlbumsBlobsVideoMeta
AlbumsBlobs.VideoMeta = AlbumsBlobsVideoMeta


from Albums_Blobs_ImagePool import AlbumsBlobsImagePool
AlbumsBlobs.ImagePool = AlbumsBlobsImagePool
