import os
import io
import re
import json
import time
import shutil
import hashlib
import threading
from Exceptions import *
from common import *


class AlbumsBlobs():
    # Flat storage of physical photo files. Blob file name is sha256 of
    # content plus extension determined by content type. Photo metadata
    # is stored next to blob in <hash>.json (without image extension).
    MIME_EXT = {'image/jpeg': 'jpg',
                'image/png': 'png',
                'image/gif': 'gif',
                'image/webp': 'webp',
                'image/bmp': 'bmp'}
    EXT_MIME = {'jpg': 'image/jpeg',
                'jpeg': 'image/jpeg',
                'png': 'image/png',
                'gif': 'image/gif',
                'webp': 'image/webp',
                'bmp': 'image/bmp'}
    IMAGE_EXTS = set(EXT_MIME.keys())
    BLOB_RE = re.compile(r'^([0-9a-f]{64})\.([a-z0-9]{1,5})$')
    HASH_RE = re.compile(r'^[0-9a-f]{64}$')
    CONFLICT_RE = re.compile(r'^([0-9a-f]{64})\.json\.conflict-.*$')
    META_SUFFIX = '.json'
    PRIVACY_LEVELS = ('public', 'private', 'superPrivate')

    def __init__(s, albums):
        s.albums = albums
        s.pa = albums.pa
        s.conf = albums.conf
        s.log = albums.log
        s.lock = threading.RLock()
        s.physical = {}  # blob hash -> blob file name (with extension)

    def dirPath(s):
        return s.albums.blobDirPath()

    def conflictsDirPath(s):
        return s.albums.conflictsDirPath()

    def thumbsDirPath(s):
        return s.albums.thumbsDirPath()

    def blobPath(s, blobName):
        return "%s/%s" % (s.dirPath(), blobName)

    def metaPath(s, hash):
        return "%s/%s.json" % (s.dirPath(), hash)

    def thumbPath(s, hash):
        return "%s/%s.jpg" % (s.thumbsDirPath(), hash)

    @staticmethod
    def writeJson(path, data):
        content = json.dumps(data, indent=4, ensure_ascii=False)
        tmpName = "%s.tmp.%d" % (path, os.getpid())
        filePutContent(tmpName, content)
        os.replace(tmpName, path)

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

    def scanPhysical(s):
        # Scan blob/ directory for physical blobs.
        with s.lock:
            physical = {}
            directory = s.dirPath()
            os.makedirs(directory, exist_ok=True)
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
                if not m or m.group(2) not in AlbumsBlobs.IMAGE_EXTS:
                    continue
                physical[m.group(1)] = entry.name
            s.physical = physical
            return dict(physical)

    def blobNameByHash(s, hash):
        name = s.physical.get(hash)
        if name:
            return name
        for fileName in os.listdir(s.dirPath()):
            m = AlbumsBlobs.BLOB_RE.match(fileName)
            if m and m.group(1) == hash:
                return fileName
        return None

    def blobPathByHash(s, hash):
        name = s.blobNameByHash(hash)
        if not name:
            return None
        return s.blobPath(name)

    def exists(s, hash):
        return s.blobPathByHash(hash) is not None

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
        return None

    @staticmethod
    def mimeByExt(ext):
        return AlbumsBlobs.EXT_MIME.get(str(ext).lower(),
                                        'application/octet-stream')

    def extForBody(s, body, origName='', mime=''):
        sniffed = AlbumsBlobs.sniffMime(body)
        if sniffed:
            return AlbumsBlobs.MIME_EXT[sniffed]
        ext = os.path.splitext(str(origName))[1].lstrip('.').lower()
        if ext in AlbumsBlobs.IMAGE_EXTS:
            return 'jpg' if ext == 'jpeg' else ext
        if mime in AlbumsBlobs.MIME_EXT:
            return AlbumsBlobs.MIME_EXT[mime]
        return None

    def isImageFile(s, path):
        try:
            with open(path, 'rb') as f:
                head = f.read(32)
        except OSError:
            return False
        if AlbumsBlobs.sniffMime(head):
            return True
        ext = os.path.splitext(path)[1].lstrip('.').lower()
        return ext in AlbumsBlobs.IMAGE_EXTS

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

    def meta(s, hash, renameBroken=True):
        data = s._readJsonFile(s.metaPath(hash), renameBroken=renameBroken)
        result = AlbumsBlobs.defaultMeta(s.blobNameByHash(hash) or '')
        if isinstance(data, dict):
            for key in ('origName', 'mime', 'description'):
                if key in data and data[key] is not None:
                    result[key] = str(data[key])
            for key in ('size', 'width', 'height', 'added', 'updated'):
                if key in data and data[key] is not None:
                    try:
                        result[key] = int(data[key])
                    except (TypeError, ValueError):
                        pass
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
        return result

    def hasMeta(s, hash):
        return os.path.isfile(s.metaPath(hash))

    def saveMeta(s, hash, data):
        data = dict(data)
        data['tags'] = AlbumsBlobs.normalizeTags(data.get('tags', []))
        data['updated'] = now()
        with s.lock:
            s.writeJson(s.metaPath(hash), data)
        return data

    def ensureMeta(s, hash, blobName, origName='', mime='', body=None,
                   createdBy=None):
        if s.hasMeta(hash):
            return s.meta(hash)
        meta = AlbumsBlobs.defaultMeta(blobName)
        meta['origName'] = origName or (blobName or '')
        # createdBy is the author of the first upload only (answer 5)
        meta['createdBy'] = createdBy
        ext = os.path.splitext(blobName)[1].lstrip('.')
        meta['mime'] = mime or AlbumsBlobs.mimeByExt(ext)
        if body is not None:
            meta['size'] = len(body)
            w, h = s.imageSize(body)
            if w and h:
                w, h = s.orientationSize(body, w, h)
                meta['width'] = w
                meta['height'] = h
        else:
            path = s.blobPath(blobName)
            if path and os.path.isfile(path):
                meta['size'] = os.path.getsize(path)
        meta['added'] = now()
        meta['updated'] = now()
        return s.saveMeta(hash, meta)

    def updateMeta(s, hash, description=None, tags=None, origName=None,
                   privacy=None):
        with s.lock:
            meta = s.meta(hash)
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
                        "неверный уровень приватности: %s" % privacy)
                meta['privacy'] = privacy
            return s.saveMeta(hash, meta)

    def freeSpace(s):
        try:
            usage = shutil.disk_usage(s.dirPath())
            return usage.free
        except OSError:
            return None

    def _storeBody(s, hash, blobName, body, origName='', mime='',
                   checkLimit=False, createdBy=None):
        if not body:
            raise UploadError("photo file is empty")
        if checkLimit:
            maxSize = s.conf.photoalbum.get('maxPhotoSize', 40000000)
            if len(body) > maxSize:
                raise UploadError("photo %s is too big: %d bytes (max %d)" % (
                                  origName, len(body), maxSize))
        path = s.blobPath(blobName)
        if not os.path.isfile(path):
            free = s.freeSpace()
            if free is not None and free < len(body):
                raise UploadError("not enough free space for %s" % origName)
            os.makedirs(s.dirPath(), exist_ok=True)
            tmpName = "%s.tmp.%d" % (path, os.getpid())
            with open(tmpName, 'wb') as f:
                f.write(body)
                f.flush()
            os.replace(tmpName, path)
        s.physical[hash] = blobName
        sniffed = AlbumsBlobs.sniffMime(body)
        meta = s.ensureMeta(hash, blobName, origName=origName,
                            mime=sniffed or mime, body=body,
                            createdBy=createdBy)
        return meta

    def importBytes(s, origName, body, mime=None, checkLimit=True,
                    createdBy=None):
        # Import bytes as a blob (used for web upload). Returns tuple
        # (hash, blobName, meta).
        if not body:
            raise UploadError("photo file is empty")
        ext = s.extForBody(body, origName, mime or '')
        if not ext:
            raise UploadError("file %s is not a supported image" % origName)
        sniffed = (AlbumsBlobs.sniffMime(body) or mime or
                   AlbumsBlobs.mimeByExt(ext))
        hash = hashlib.sha256(body).hexdigest()
        blobName = "%s.%s" % (hash, ext)
        with s.lock:
            meta = s._storeBody(hash, blobName, body, origName=origName,
                                mime=sniffed, checkLimit=checkLimit,
                                createdBy=createdBy)
            return hash, blobName, meta

    def importFile(s, srcPath, origName=None, warnCb=None):
        # Import a real image file from albums (actualization).
        # Returns tuple (hash, blobName) or None if file is not imported.
        try:
            with open(srcPath, 'rb') as f:
                body = f.read()
        except OSError as e:
            if warnCb:
                warnCb("не удалось прочитать файл %s: %s" % (srcPath, e))
            return None
        if not body:
            return None
        ext = s.extForBody(body, origName or os.path.basename(srcPath), '')
        if not ext:
            return None
        hash = hashlib.sha256(body).hexdigest()
        blobName = "%s.%s" % (hash, ext)
        sniffed = AlbumsBlobs.sniffMime(body) or AlbumsBlobs.mimeByExt(ext)
        with s.lock:
            free = s.freeSpace()
            if free is not None and free < len(body):
                if warnCb:
                    warnCb("недостаточно свободного места для %s" % srcPath)
                return None
            try:
                s._storeBody(hash, blobName, body,
                             origName=origName or os.path.basename(srcPath),
                             mime=sniffed)
            except Exception as e:
                if warnCb:
                    warnCb("ошибка импорта %s: %s" % (srcPath, e))
                return None
            try:
                os.remove(srcPath)
            except OSError as e:
                if warnCb:
                    warnCb("не удалось удалить исходный файл %s: %s" % (
                           srcPath, e))
        return hash, blobName

    def resolveConflicts(s, warnCb=None):
        # Unison conflict copies of photo metadata: keep record with the
        # largest 'updated', move others to .cache/conflicts/.
        directory = s.dirPath()
        conflictsDir = s.conflictsDirPath()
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
            if warnCb:
                warnCb("разрешён конфликт метаданных фото %s: "
                       "оставлена запись с updated=%s" % (hash, best[0]))

    def cleanupOrphans(s, usedHashes, warnCb=None):
        # Delete physical blobs and metadata which are not referenced by
        # any folder link.
        removed = 0
        usedHashes = set(usedHashes)
        with s.lock:
            for hash, name in list(s.physical.items()):
                if hash in usedHashes:
                    continue
                paths = [s.blobPath(name), s.metaPath(hash),
                         s.thumbPath(hash)]
                for path in paths:
                    try:
                        if os.path.isfile(path):
                            os.remove(path)
                    except OSError as e:
                        s.log.err("can't remove orphan %s: %s" % (path, e))
                s.physical.pop(hash, None)
                removed += 1
            # metadata for non-existing blobs
            directory = s.dirPath()
            try:
                entries = list(os.listdir(directory))
            except OSError:
                entries = []
            for name in entries:
                if not name.endswith('.json'):
                    continue
                if name in ('metadata.json',):
                    continue
                hash = name[:-5]
                if not AlbumsBlobs.HASH_RE.match(hash):
                    continue
                if hash in s.physical:
                    continue
                try:
                    os.remove("%s/%s" % (directory, name))
                except OSError as e:
                    s.log.err("can't remove orphan metadata %s: %s" % (name, e))
        return removed

    def recalcMetadataFile(s):
        # blob/metadata.json is a local cache of blob/ size. It is not
        # synchronised and is not a source of truth.
        directory = s.dirPath()
        total = 0
        for hash, name in s.physical.items():
            path = s.blobPath(name)
            try:
                total += os.path.getsize(path)
            except OSError:
                pass
        path = "%s/metadata.json" % directory
        data = s._readJsonFile(path, renameBroken=True)
        if (isinstance(data, dict) and data.get('size') == total and
                'updated' in data):
            return data
        data = {'size': total, 'updated': now()}
        s.writeJson(path, data)
        return data

    def removeBlob(s, hash):
        with s.lock:
            name = s.physical.get(hash) or s.blobNameByHash(hash)
            paths = [s.metaPath(hash), s.thumbPath(hash)]
            if name:
                paths.insert(0, s.blobPath(name))
            for path in paths:
                try:
                    if os.path.isfile(path):
                        os.remove(path)
                except OSError as e:
                    s.log.err("can't remove %s: %s" % (path, e))
            s.physical.pop(hash, None)

    def ensureThumb(s, hash):
        thumbPath = s.thumbPath(hash)
        if os.path.isfile(thumbPath):
            return True
        blobPath = s.blobPathByHash(hash)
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
            thumbSize = s.conf.photoalbum.get('thumbSize', 480)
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
