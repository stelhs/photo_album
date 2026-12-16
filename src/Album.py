import os
import uuid
import shutil
import threading
import hashlib
import json
from Exceptions import *
from common import *
from Albums_Photo import Photo


class Album():
    def __init__(s, albums, id, dirName, data=None):
        s.albums = albums
        s.pa = albums.pa
        s.conf = s.pa.conf
        s.log = s.pa.log
        s._id = id
        s._dirName = dirName
        s._lock = threading.RLock()
        s._title = ''
        s._description = ''
        s._tags = []
        s._created = now()
        s._updated = now()
        s._shareToken = None
        s.photos = []

        if data:
            s.loadData(data)


    def loadData(s, data):
        s._title = data.get('title', '')
        s._description = data.get('description', '')
        s._tags = data.get('tags', [])
        s._created = data.get('created', s._created)
        s._updated = data.get('updated', s._updated)
        s._shareToken = data.get('shareToken')
        for row in data.get('photos', []):
            s.photos.append(Photo(s, row['id'], row['file'],
                                  row.get('origName', row['file']),
                                  row.get('mime', 'application/octet-stream'),
                                  row.get('size', 0),
                                  row.get('width'), row.get('height'),
                                  row.get('added'), row.get('thumb'),
                                  row.get('description', '')))


    def metaFileName(s):
        return "%s/album.json" % s.dirPath()


    def dirPath(s):
        return "%s/%s" % (s.albums.dirPath(), s._dirName)


    def thumbDirPath(s):
        # Thumbnails are stored in the helper directory albums_thumbs/,
        # in a subdirectory named like the album directory.
        return "%s/%s" % (s.albums.thumbsDirPath(), s._dirName)


    def migrateThumbs(s):
        # Previous versions stored thumbnails inside the album directory:
        # either next to the photos (<id>_thumb.jpg) or in a thumb/
        # subdirectory. Move them to albums_thumbs/<album dir>/ and remove
        # the old locations so albums/ never contains thumbnails.
        names = set()
        for photo in s.photos:
            if photo._thumb:
                names.add(os.path.basename(photo._thumb))

        legacyDir = "%s/thumb" % s.dirPath()
        try:
            entries = os.listdir(s.dirPath())
        except OSError:
            entries = []
        for entry in entries:
            if entry.lower().endswith('.jpg') and '_thumb' in entry:
                names.add(entry)

        if os.path.isdir(legacyDir):
            try:
                names.update(os.listdir(legacyDir))
            except OSError:
                pass

        moved = 0
        for name in sorted(names):
            srcs = ["%s/%s" % (s.dirPath(), name),
                    "%s/%s" % (legacyDir, name)]
            dst = "%s/%s" % (s.thumbDirPath(), name)
            for src in srcs:
                if not os.path.isfile(src):
                    continue
                try:
                    if os.path.exists(dst):
                        os.remove(src)
                        continue
                    os.makedirs(s.thumbDirPath(), exist_ok=True)
                    os.replace(src, dst)
                    moved += 1
                except OSError as e:
                    s.log.err("can't move thumbnail %s: %s" % (src, e))

        if os.path.isdir(legacyDir):
            try:
                if not os.listdir(legacyDir):
                    os.rmdir(legacyDir)
                else:
                    s.log.err("legacy thumb dir %s is not empty" % legacyDir)
            except OSError as e:
                s.log.err("can't remove legacy thumb dir %s: %s" % (legacyDir, e))

        if moved:
            s.log.info("album %s: %d thumbnails moved to %s" % (
                       s._id, moved, s.thumbDirPath()))


    def id(s):
        return s._id


    def dirName(s):
        return s._dirName


    def title(s):
        return s._title


    def description(s):
        return s._description


    def tags(s):
        return list(s._tags)


    def created(s):
        return s._created


    def updated(s):
        return s._updated


    def shareToken(s):
        return s._shareToken


    def setMeta(s, title=None, description=None, tags=None):
        with s._lock:
            oldTitle = s._title
            if title is not None:
                s._title = str(title).strip()
            if description is not None:
                s._description = str(description).strip()
            if tags is not None:
                if isinstance(tags, str):
                    tags = [t.strip() for t in tags.replace(',', ' ').split()]
                s._tags = [str(t).strip() for t in tags if str(t).strip()]
            if s._title and s._title != oldTitle:
                # directory name is built from the album title
                s.renameDir()
            s._updated = now()
            s.save()


    def renameDir(s):
        # Rename the album folder on disk to match the current title:
        # transliterated latin name, '-2', '-3' on conflicts.
        albums = s.albums
        with albums.lock:
            newName = albums.uniqueDirName(s._title, s._dirName)
            if newName == s._dirName:
                return
            oldName = s._dirName
            oldPath = s.dirPath()
            newPath = "%s/%s" % (albums.dirPath(), newName)
            try:
                os.replace(oldPath, newPath)
            except OSError as e:
                s.log.err("can't rename album dir %s to %s: %s" % (
                          oldPath, newPath, e))
                return
            s.log.info("album %s dir renamed: %s -> %s" % (
                       s._id, s._dirName, newName))
            s._dirName = newName
            s.renameThumbDir(oldName, newName)


    def renameThumbDir(s, oldName, newName):
        albums = s.albums
        oldPath = "%s/%s" % (albums.thumbsDirPath(), oldName)
        newPath = "%s/%s" % (albums.thumbsDirPath(), newName)
        if not os.path.isdir(oldPath) or oldPath == newPath:
            return
        try:
            if os.path.exists(newPath):
                shutil.rmtree(newPath)
            os.replace(oldPath, newPath)
        except OSError as e:
            s.log.err("can't rename thumbs dir %s to %s: %s" % (
                      oldPath, newPath, e))


    def thumbEnsure(s, photo):
        # Thumbnails are generated lazily: albums_thumbs/ can be deleted
        # at any time, a missing thumbnail is recreated from the original.
        if photo.hasThumb():
            return True
        try:
            with open(photo.filePath(), 'rb') as f:
                body = f.read()
        except OSError as e:
            s.log.err("photo %s: can't read %s: %s" % (
                      photo.id(), photo.filePath(), e))
            return False
        thumb = s.makeThumb(photo.fileName(), photo.id(), body)
        if not thumb:
            return False
        with s._lock:
            if photo._thumb != thumb:
                photo._thumb = thumb
                s.save()
        return True


    def save(s):
        with s._lock:
            data = {'id': s._id,
                    'title': s._title,
                    'description': s._description,
                    'tags': s._tags,
                    'created': s._created,
                    'updated': s._updated,
                    'shareToken': s._shareToken,
                    'photos': [photo.toDict() for photo in s.photos]}
            content = json.dumps(data, indent=4, ensure_ascii=False)
            tmpName = "%s.tmp" % s.metaFileName()
            filePutContent(tmpName, content)
            os.replace(tmpName, s.metaFileName())


    def photoById(s, photoId):
        for photo in s.photos:
            if photo.id() == photoId:
                return photo
        raise PhotoNotFound("photo %s is absent in album %s" % (photoId, s._id))


    def photoAdd(s, origName, body, mime):
        # body is bytes of uploaded file
        if not body:
            raise UploadError("photo file is empty")
        maxSize = s.conf.photoalbum.get('maxPhotoSize', 40000000)
        if len(body) > maxSize:
            raise UploadError("photo %s is too big: %d bytes (max %d)" % (
                              origName, len(body), maxSize))

        ext = s.photoExt(origName, mime)
        photoId = uuid.uuid4().hex[:16]
        fileName = "%s.%s" % (photoId, ext)
        filePath = "%s/%s" % (s.dirPath(), fileName)

        with s._lock:
            tmpName = "%s.tmp" % filePath
            with open(tmpName, 'wb') as f:
                f.write(body)
                f.flush()
            os.replace(tmpName, filePath)

            width, height = s.imageSize(body)
            thumb = s.makeThumb(fileName, photoId, body)
            if width and height:
                width, height = s.orientationSize(body, width, height)

            photo = Photo(s, photoId, fileName, origName, mime, len(body),
                          width, height, now(), thumb)
            s.photos.append(photo)
            s._updated = now()
            s.save()
            return photo


    def photoSetMeta(s, photoId, description=None):
        with s._lock:
            photo = s.photoById(photoId)
            if description is not None:
                photo.setDescription(description)
            s._updated = now()
            s.save()
            return photo


    def photoExt(s, origName, mime):
        ext = os.path.splitext(origName)[1].lstrip('.').lower()
        ext = ''.join(c for c in ext if c.isalnum())
        if not ext or len(ext) > 5:
            ext = {'image/jpeg': 'jpg',
                   'image/png': 'png',
                   'image/gif': 'gif',
                   'image/webp': 'webp',
                   'image/bmp': 'bmp'}.get(mime, 'bin')
        return ext


    def photoDelete(s, photoId):
        with s._lock:
            photo = s.photoById(photoId)
            s.photos.remove(photo)
            s._updated = now()
            s.save()
            for path in [photo.filePath(), photo.thumbPath()]:
                if path and os.path.isfile(path):
                    try:
                        os.remove(path)
                    except OSError as e:
                        s.log.err("can't remove %s: %s" % (path, e))
            return photo


    def shareEnable(s):
        with s._lock:
            if not s._shareToken:
                s._shareToken = uuid.uuid4().hex
                s._updated = now()
                s.save()
            return s._shareToken


    def shareDisable(s):
        with s._lock:
            s._shareToken = None
            s._updated = now()
            s.save()


    def destroy(s):
        with s._lock:
            path = s.dirPath()
            if os.path.isdir(path):
                shutil.rmtree(path)
            thumbPath = s.thumbDirPath()
            if os.path.isdir(thumbPath):
                try:
                    shutil.rmtree(thumbPath)
                except OSError as e:
                    s.log.err("can't remove thumbs dir %s: %s" % (
                              thumbPath, e))
            s.photos = []


    def imageSize(s, body):
        # Pure python size detection. Returns (width, height) or (None, None)
        try:
            w, h = s.imageSizeByHeader(body)
            if w and h:
                return (w, h)
        except Exception:
            pass

        try:
            from PIL import Image
            import io
            img = Image.open(io.BytesIO(body))
            return img.size
        except Exception:
            return (None, None)


    def imageSizeByHeader(s, body):
        # PNG
        if body[:8] == b'\x89PNG\r\n\x1a\n' and len(body) >= 24:
            return (int.from_bytes(body[16:20], 'big'),
                    int.from_bytes(body[20:24], 'big'))
        # GIF
        if body[:6] in (b'GIF87a', b'GIF89a') and len(body) >= 10:
            return (int.from_bytes(body[6:8], 'little'),
                    int.from_bytes(body[8:10], 'little'))
        # JPEG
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
        # WEBP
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
        # JPEG EXIF orientation 5..8 means image is rotated by 90 degrees
        if body[:2] != b'\xff\xd8':
            return (width, height)
        try:
            from PIL import Image
            import io
            img = Image.open(io.BytesIO(body))
            exif = img.getexif()
            orientation = exif.get(0x0112, 1)
            if orientation in (5, 6, 7, 8):
                return (height, width)
        except Exception:
            pass
        return (width, height)


    def makeThumb(s, fileName, photoId, body):
        try:
            from PIL import Image, ImageOps
            import io
        except Exception:
            return None

        try:
            thumbSize = s.conf.photoalbum.get('thumbSize', 480)
            img = Image.open(io.BytesIO(body))
            img = ImageOps.exif_transpose(img)
            if img.mode not in ('RGB', 'L'):
                img = img.convert('RGB')
            img.thumbnail((thumbSize, thumbSize))
            thumbName = "%s_thumb.jpg" % photoId
            os.makedirs(s.thumbDirPath(), exist_ok=True)
            thumbPath = "%s/%s" % (s.thumbDirPath(), thumbName)
            tmpName = "%s.tmp" % thumbPath
            img.save(tmpName, 'JPEG', quality=82)
            os.replace(tmpName, thumbPath)
            return thumbName
        except Exception as e:
            s.log.info("can't make thumbnail for %s: %s" % (fileName, e))
            return None


    def searchMatch(s, tokens):
        haystack = ' '.join([s._title, s._description, ' '.join(s._tags)] +
                            [p.origName() + ' ' + p.description()
                             for p in s.photos]).lower()
        for token in tokens:
            if token not in haystack:
                return False
        return True


    def coverPhoto(s):
        if not s.photos:
            return None
        return s.photos[-1]


    def publicDict(s, photos=False, shareToken=None):
        d = {'id': s._id,
             'title': s._title,
             'description': s._description,
             'tags': s._tags,
             'created': s._created,
             'updated': s._updated,
             'photoCount': len(s.photos),
             'shareToken': s._shareToken}
        cover = s.coverPhoto()
        if cover:
            d['cover'] = s.photoUrl(cover, 'thumb', shareToken)
        if photos:
            d['photos'] = [s.photoDict(p, shareToken)
                           for p in reversed(s.photos)]
        return d


    def photoUrl(s, photo, size=None, shareToken=None):
        base = "/api/share/%s/photo/%s" % (shareToken, photo.id()) if shareToken \
               else "/api/album/%s/photo/%s" % (s._id, photo.id())
        if size == 'thumb' and photo.hasThumb():
            return base + "?size=thumb"
        return base


    def photoDict(s, photo, shareToken=None):
        return {'id': photo.id(),
                'name': photo.origName(),
                'width': photo.width(),
                'height': photo.height(),
                'size': photo.size(),
                'added': photo.added(),
                'description': photo.description(),
                'url': s.photoUrl(photo, None, shareToken),
                'thumb': s.photoUrl(photo, 'thumb', shareToken),
                'hasThumb': photo.hasThumb()}


    def __repr__(s):
        return "Album %s: '%s' (%d photos)" % (s._id, s._title, len(s.photos))
