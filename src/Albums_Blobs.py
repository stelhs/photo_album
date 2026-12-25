import os
import io
import re
import json
import time
import shutil
import hashlib
import threading
import subprocess
from Exceptions import *
from common import *


class AlbumsBlobs():
    # Flat storage of physical media files: photos live in blob_photo/,
    # videos in blob_video/ (see 4 of todo3). Blob file name is sha256 of
    # the content plus the extension determined by the content type.
    # Metadata is stored next to the blob in <hash>.json.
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
    PRIVACY_LEVELS = ('public', 'private', 'superPrivate')
    KINDS = ('photo', 'video')
    TEMP_PREFIX = 'upload_'
    # 5.11: the parse version of the exif/video blocks: a block
    # with an older version is read again once
    META_VERSION = 1
    META_KEYS = {'photo': 'exif', 'video': 'video'}
    MAX_META_WARNINGS = 20

    def __init__(s, albums):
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

    # ----- paths -----

    def dirPath(s, kind='photo'):
        return s.albums.blobDirPath(kind)

    def conflictsDirPath(s):
        return s.albums.conflictsDirPath()

    def thumbsDirPath(s):
        return s.albums.thumbsDirPath()

    def postersDirPath(s):
        return s.albums.postersDirPath()

    def tmpDirPath(s):
        return s.albums.tmpDirPath()

    def blobPath(s, blobName, kind=None):
        if kind is None:
            kind = AlbumsBlobs.kindOfBlob(blobName)
        return "%s/%s" % (s.dirPath(kind), blobName)

    def metaPath(s, hash, kind=None):
        return "%s/%s.json" % (s.dirPath(kind or 'photo'), hash)

    def thumbPath(s, hash):
        return "%s/%s.jpg" % (s.thumbsDirPath(), hash)

    def posterPath(s, hash):
        return "%s/%s.jpg" % (s.postersDirPath(), hash)

    @staticmethod
    def writeJson(path, data, sync=True):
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
        # 21.11: drops the metadata cache and starts a new generation.
        # Every write of a <hash>.json, the orphans cleanup and the
        # actualization call it, so a cached answer is never stale
        with s.lock:
            s._metaCache = {}
            s._metaResult = {}
            s._metaGen += 1

    def metaJson(s, hash, kind, renameBroken=True):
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
        mime = str(mime or '').lower()
        if mime.startswith('image/'):
            return 'photo'
        if mime.startswith('video/'):
            return 'video'
        return None

    @staticmethod
    def kindOfBlob(blobName):
        # 21.11: called for every link of every folder; no path helpers
        # here, only the extension after the last dot
        name = str(blobName or '').lower()
        dot = name.rfind('.')
        if dot >= 0 and name[dot + 1:] in AlbumsBlobs.VIDEO_EXTS:
            return 'video'
        return 'photo'

    @staticmethod
    def kindForExt(ext):
        ext = str(ext or '').lower()
        if ext in AlbumsBlobs.VIDEO_EXTS:
            return 'video'
        if ext in AlbumsBlobs.IMAGE_EXTS:
            return 'photo'
        return None

    def physicalFor(s, kind='photo'):
        if kind == 'video':
            return s.physicalVideo
        return s.physical

    def _setPhysical(s, kind, physical):
        if kind == 'video':
            s.physicalVideo = physical
        else:
            s.physical = physical

    def allPhysical(s):
        result = dict(s.physical)
        result.update(s.physicalVideo)
        return result

    def scanPhysical(s, kind='photo'):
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
        result = {}
        for kind in AlbumsBlobs.KINDS:
            result.update(s.scanPhysical(kind))
        return result

    def blobNameByHash(s, hash, kind=None):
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
        name = s.blobNameByHash(hash, kind=kind)
        if not name:
            return None
        return s.blobPath(name, kind=kind)

    def exists(s, hash, kind=None):
        return s.blobNameByHash(hash, kind=kind) is not None

    @staticmethod
    def sniffMime(body):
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
        return AlbumsBlobs.EXT_MIME.get(str(ext).lower(),
                                        'application/octet-stream')

    def kindForMedia(s, body, origName='', mime=''):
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
        try:
            with open(path, 'rb') as f:
                return f.read(512)
        except OSError:
            return b''

    def isImageFile(s, path):
        head = s._sniffHead(path)
        mime = AlbumsBlobs.sniffMime(head)
        if mime and mime.startswith('image/'):
            return True
        if mime:
            return False
        ext = os.path.splitext(path)[1].lstrip('.').lower()
        return ext in AlbumsBlobs.IMAGE_EXTS

    def isVideoFile(s, path):
        head = s._sniffHead(path)
        mime = AlbumsBlobs.sniffMime(head)
        if mime and mime.startswith('video/'):
            return True
        if mime:
            return False
        ext = os.path.splitext(path)[1].lstrip('.').lower()
        return ext in AlbumsBlobs.VIDEO_EXTS

    def isMediaFile(s, path):
        return s.isImageFile(path) or s.isVideoFile(path)

    def mediaKindOfFile(s, path):
        # Kind of a file on disk ('photo', 'video') or None
        head = s._sniffHead(path)
        kind = s.kindForMedia(head, path)
        return kind

    # ----- metadata -----

    @staticmethod
    def normalizeTags(tags):
        if tags is None:
            return []
        if isinstance(tags, str):
            tags = tags.replace(',', ' ').split()
        result = []
        for tag in tags:
            tag = str(tag).strip()
            if tag and tag not in result:
                result.append(tag)
        return result

    @staticmethod
    def defaultMeta(blobName=''):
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
            if privacy not in AlbumsBlobs.PRIVACY_LEVELS:
                privacy = 'public'
            result['privacy'] = privacy
            for key in ('exif', 'video'):
                if isinstance(data.get(key), dict):
                    result[key] = data[key]
            if data.get('metaVersion') is not None:
                try:
                    result['metaVersion'] = int(data['metaVersion'])
                except (TypeError, ValueError):
                    pass
        if kind == 'video':
            result['kind'] = 'video'
        return result

    def hasMeta(s, hash, kind='photo'):
        return os.path.isfile(s.metaPath(hash, kind))

    def saveMeta(s, hash, data, kind='photo', touch=True, sync=True):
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
                if privacy not in AlbumsBlobs.PRIVACY_LEVELS:
                    raise PhotoError(
                        "invalid privacy level: %s" % privacy)
                meta['privacy'] = privacy
            return s.saveMeta(hash, meta, kind=kind)

    # ----- space control (see 6 of todo3) -----

    def freeSpace(s):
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
        try:
            return shutil.disk_usage(s.albums.storageDir()).total
        except OSError:
            return None

    def reserve(s):
        return confInt(s.conf.photoalbum, 'minFreeDiskSpace', 1000000000)

    def quotaLimit(s):
        return confInt(s.conf.photoalbum, 'videoStorageLimit',
                       21474836480)

    def kindUsed(s, kind='photo'):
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
        return s.kindUsed('video')

    def quotaLeft(s):
        limit = s.quotaLimit()
        if not limit:
            return None
        return max(limit - s.videoUsed(), 0)

    def maxSizeFor(s, kind='photo'):
        if kind == 'video':
            return confInt(s.conf.photoalbum, 'maxVideoSize',
                           10737418240)
        return confInt(s.conf.photoalbum, 'maxPhotoSize', 40000000)

    def checkSizeLimit(s, size, kind='photo', origName=''):
        maxSize = s.maxSizeFor(kind)
        if maxSize and size > maxSize:
            raise UploadError(
                "file is too large: %s (maximum %s)" % (
                    humanSize(size), humanSize(maxSize)),
                code='tooLarge')

    def checkSpace(s, size, kind='photo', origName=''):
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
        # Full pre-check of one file: size limit, quota, free space.
        s.checkSizeLimit(size, kind)
        s.checkSpace(size, kind)

    # ----- writing blobs -----

    def _storeBody(s, hash, blobName, body, origName='', mime='',
                   checkLimit=False, createdBy=None, kind=None):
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
        ext = s.extForBody(body, origName, mime or '')
        if ext:
            return ext
        raise UploadError("unsupported file type: %s" % (
            origName or 'file'), code='unsupportedType')

    def importBytes(s, origName, body, mime=None, checkLimit=True,
                    createdBy=None):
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
        blobName = "%s.%s" % (hash, ext)
        with s.lock:
            meta = s._storeBody(hash, blobName, body, origName=origName,
                                mime=mime, checkLimit=checkLimit,
                                createdBy=createdBy, kind=kind)
            if kind == 'video' and not sniffed:
                meta['unknownContainer'] = True
                meta = s.saveMeta(hash, meta, kind=kind)
            return hash, blobName, meta

    def _precheckStream(s, contentLength, origName, mime, kind):
        # Fast refusal by Content-Length before the body is read (6.2.3)
        if contentLength:
            s.checkSizeLimit(contentLength, kind, origName)
            s.checkSpace(contentLength, kind, origName)

    def importStream(s, readChunk, contentLength, origName, mime='',
                     createdBy=None):
        # Streaming upload (7.4): the request body is written into a
        # temporary file in storage/.tmp/ with sha256 and size counted on
        # the fly. readChunk(n) returns bytes, b'' at the end of the body
        # and None on a broken connection. Returns dict with keys
        # hash, blobName, kind, meta, duplicate, size.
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
                                          kind)
                        zeroKindChecked = True
                    size += len(chunk)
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
            return {'hash': hash, 'blobName': blobName, 'kind': kind,
                    'meta': meta, 'duplicate': duplicate, 'size': size}
        finally:
            try:
                if os.path.isfile(tmpName):
                    os.remove(tmpName)
            except OSError:
                pass

    @staticmethod
    def warnCbCall(warnCb, text, path=None):
        # 17.10: a warning callback may take the absolute path of the
        # bad file as a second argument; a plain list.append still works
        if not warnCb:
            return
        try:
            warnCb(text, path)
        except TypeError:
            warnCb(text)


    def importFile(s, srcPath, origName=None, warnCb=None, checkLimit=False):
        # Import a real media file from albums (actualization).
        # Returns tuple (hash, blobName) or None if file is not imported.
        origName = origName or os.path.basename(srcPath)
        try:
            with open(srcPath, 'rb') as f:
                body = f.read()
        except OSError as e:
            AlbumsBlobs.warnCbCall(
                warnCb, "не удалось прочитать файл %s: %s" % (srcPath, e),
                srcPath)
            return None
        if not body:
            return None
        ext = s.extForBody(body, origName, '')
        if not ext:
            return None
        sniffed = AlbumsBlobs.sniffMime(body)
        kind = (AlbumsBlobs.kindForMime(sniffed) if sniffed else None)
        if kind is None:
            kind = AlbumsBlobs.kindForExt(ext) or 'photo'
        hash = hashlib.sha256(body).hexdigest()
        blobName = "%s.%s" % (hash, ext)
        with s.lock:
            try:
                exist = os.path.isfile(s.blobPath(blobName, kind=kind))
                if not exist:
                    if kind == 'video' and checkLimit:
                        s.checkSizeLimit(len(body), kind, origName)
                    s.checkSpace(len(body), kind, origName)
                s._storeBody(hash, blobName, body, origName=origName,
                             mime=sniffed or AlbumsBlobs.mimeByExt(ext),
                             kind=kind)
                if kind == 'video' and sniffed is None:
                    meta = s.meta(hash, kind=kind)
                    meta['unknownContainer'] = True
                    s.saveMeta(hash, meta, kind=kind)
            except Exception as e:
                AlbumsBlobs.warnCbCall(
                    warnCb, "ошибка импорта %s: %s" % (srcPath, e), srcPath)
                return None
            try:
                os.remove(srcPath)
            except OSError as e:
                AlbumsBlobs.warnCbCall(
                    warnCb, "не удалось удалить исходный файл %s: %s" % (
                        srcPath, e), srcPath)
        return hash, blobName

    # ----- video info and posters (see 4.7) -----

    def _probeTools(s):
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
        for attempt in (pos, 0.0):
            try:
                if os.path.isfile(tmpName):
                    os.remove(tmpName)
            except OSError:
                pass
            args = [s.ffmpeg, '-v', 'error', '-ss', '%.2f' % attempt,
                    '-i', path, '-frames:v', '1', '-vf', 'scale=480:-2',
                    '-q:v', '4', '-y', tmpName]
            out = s._runTool(args, timeout=10)
            if (out is not None and os.path.isfile(tmpName) and
                    os.path.getsize(tmpName) > 0):
                try:
                    os.replace(tmpName, posterPath)
                except OSError as e:
                    s.log.err("can't place poster %s: %s" % (posterPath, e))
                    return None
                return posterName
            if not attempt:
                break
        try:
            if os.path.isfile(tmpName):
                os.remove(tmpName)
        except OSError:
            pass
        return None

    # ----- conflicts, orphans, metadata files -----

    def resolveConflicts(s, warnCb=None):
        # Unison conflict copies of blob metadata: keep record with the
        # largest 'updated', move others to .cache/conflicts/.
        conflictsDir = s.conflictsDirPath()
        for kind in AlbumsBlobs.KINDS:
            s._resolveConflictsDir(kind, conflictsDir, warnCb)

    def _resolveConflictsDir(s, kind, conflictsDir, warnCb=None):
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
                             s.posterPath(hash)]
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

    def recalcMetadataFile(s, kind='photo'):
        # blob_photo|blob_video/metadata.json is a local cache of the
        # directory size. It is not synchronised and is not a source of
        # truth (see 4.4).
        directory = s.dirPath(kind)
        phys = s.physicalFor(kind)
        total = 0
        blobs = {}
        for hash, name in phys.items():
            path = s.blobPath(name, kind=kind)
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
        return AlbumsBlobs.META_KEYS.get(kind, 'exif')


    def metaBlockDone(s, meta, kind):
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
        if force:
            return True
        data = s.metaJson(hash, kind, renameBroken=False)
        if not isinstance(data, dict):
            return True
        return not s.metaBlockDone(data, kind)


    def pendingMeta(s, force=False):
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
        return len(s.pendingMeta(force=force))


    def fillMeta(s, force=False, progress=None, warnCb=None):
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
        with s.lock:
            if kind is None:
                name = s.blobNameByHash(hash)
                kind = AlbumsBlobs.kindOfBlob(name or '')
            else:
                name = s.blobNameByHash(hash, kind=kind)
            paths = [s.metaPath(hash, kind), s.thumbPath(hash),
                     s.posterPath(hash)]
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
                          s.posterPath(hash)):
                try:
                    if os.path.isfile(extra):
                        os.remove(extra)
                except OSError:
                    pass
            s.metaCacheClear()
        return dest

    # ----- photo thumbnails and sizes -----

    def ensureThumb(s, hash):
        thumbPath = s.thumbPath(hash)
        if os.path.isfile(thumbPath):
            return True
        blobPath = s.blobPathByHash(hash, kind='photo')
        if not blobPath:
            return False
        try:
            with open(blobPath, 'rb') as f:
                body = f.read()
        except OSError as e:
            s.log.err("can't read blob %s: %s" % (blobPath, e))
            return False
        try:
            from PIL import Image, ImageOps
        except Exception:
            return False
        try:
            thumbSize = confInt(s.conf.photoalbum, 'thumbSize', 480)
            img = Image.open(io.BytesIO(body))
            img = ImageOps.exif_transpose(img)
            if img.mode not in ('RGB', 'L'):
                img = img.convert('RGB')
            img.thumbnail((thumbSize, thumbSize))
            os.makedirs(s.thumbsDirPath(), exist_ok=True)
            tmpName = "%s.tmp.%d" % (thumbPath, os.getpid())
            img.save(tmpName, 'JPEG', quality=82)
            os.replace(tmpName, thumbPath)
            return True
        except Exception as e:
            s.log.info("can't make thumbnail for %s: %s" % (hash, e))
            return False

    def imageSizeFromFile(s, path, maxBytes=262144):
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


from Albums_Blobs_Exif import AlbumsBlobsExif
AlbumsBlobs.Exif = AlbumsBlobsExif


from Albums_Blobs_VideoMeta import AlbumsBlobsVideoMeta
AlbumsBlobs.VideoMeta = AlbumsBlobsVideoMeta
