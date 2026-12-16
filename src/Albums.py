import os
import re
import shutil
import uuid
import threading
import json
import datetime
from Exceptions import *
from common import *
from Album import Album


class Albums():
    class Index():
        # In-memory search index: for thousands of albums full scan of
        # album.json files is too slow, so index is loaded once and
        # updated on album changes. Words of title, description, tags
        # and photo original names are stored.
        def __init__(s):
            s.items = {}  # album id -> {'tokens': set(), 'text': str}
            s.lock = threading.RLock()


        def update(s, album):
            words = set()
            for text in [album.title(), album.description()] + album.tags():
                words.update(Albums.tokenize(text))
            for photo in album.photos:
                words.update(Albums.tokenize(photo.origName()))
                words.update(Albums.tokenize(photo.description()))
            with s.lock:
                s.items[album.id()] = {'words': words,
                                       'text': words and ' '.join(words) or ''}


        def remove(s, album):
            with s.lock:
                s.items.pop(album.id(), None)


        def match(s, albumId, tokens):
            with s.lock:
                item = s.items.get(albumId)
            if not item:
                return False
            for token in tokens:
                found = False
                for word in item['words']:
                    if token in word:
                        found = True
                        break
                if not found:
                    return False
            return True


    @staticmethod
    def tokenize(text):
        text = str(text).lower()
        words = re.findall(r'[0-9a-zA-Zа-яёА-ЯЁ_\-]+', text)
        return set(words)


    def __init__(s, pa):
        s.pa = pa
        s.conf = pa.conf
        s.log = pa.log
        s.list = []
        s.lock = threading.RLock()
        s.index = Albums.Index()
        s.load()


    def dirPath(s):
        return "%s/albums" % s.conf.photoalbum['storageDir']


    def thumbsDirPath(s):
        # Thumbnails live outside of albums/, in a helper directory with
        # the same subdirectory names as albums/. It may be deleted at any
        # time: it is recreated lazily when thumbnails are needed and is
        # synchronised with albums/ on load.
        return "%s/albums_thumbs" % s.conf.photoalbum['storageDir']


    def syncThumbs(s):
        # Remove everything in albums_thumbs/ that does not belong to an
        # existing album directory.
        thumbsDir = s.thumbsDirPath()
        if not os.path.isdir(thumbsDir):
            return
        known = set(album.dirName() for album in s.list)
        try:
            entries = os.listdir(thumbsDir)
        except OSError as e:
            s.log.err("can't list %s: %s" % (thumbsDir, e))
            return
        for entry in entries:
            if entry in known:
                continue
            path = "%s/%s" % (thumbsDir, entry)
            try:
                if os.path.isdir(path) and not os.path.islink(path):
                    shutil.rmtree(path)
                else:
                    os.remove(path)
                s.log.info("thumbs: removed stale %s" % path)
            except OSError as e:
                s.log.err("can't remove stale %s: %s" % (path, e))


    def load(s):
        dirPath = s.dirPath()
        if not os.path.isdir(dirPath):
            os.makedirs(dirPath, exist_ok=True)
            try:
                s.syncThumbs()
            except Exception as e:
                s.log.err("thumbs sync error: %s" % e)
            return

        with s.lock:
            for dirName in sorted(os.listdir(dirPath)):
                albumDir = "%s/%s" % (dirPath, dirName)
                if not os.path.isdir(albumDir):
                    continue
                metaFile = "%s/album.json" % albumDir
                try:
                    data = json.loads(fileGetContent(metaFile))
                except (FileError, json.JSONDecodeError) as e:
                    s.log.err("album %s is not loaded: %s" % (dirName, e))
                    continue
                album = Album(s, data.get('id', dirName), dirName, data)
                try:
                    # directory name must match the album title
                    album.renameDir()
                except Exception as e:
                    s.log.err("album %s: dir rename error: %s" % (dirName, e))
                try:
                    album.migrateThumbs()
                except Exception as e:
                    s.log.err("album %s: thumbs migration error: %s" % (dirName, e))
                s.list.append(album)
                s.index.update(album)

        try:
            s.syncThumbs()
        except Exception as e:
            s.log.err("thumbs sync error: %s" % e)


    def albumById(s, albumId):
        with s.lock:
            for album in s.list:
                if album.id() == albumId:
                    return album
        raise AlbumNotFound("album %s is not found" % albumId)


    def albumByShareToken(s, token):
        with s.lock:
            for album in s.list:
                if album.shareToken() and album.shareToken() == token:
                    return album
        raise AlbumNotFound("album with share token is not found")


    def albumByTitle(s, title):
        for album in s.list:
            if album.title() == title:
                return album
        return None


    # Transliteration map for album directory names. Directory names are
    # in latin: cyrillic letters are replaced by latin, forbidden and URL
    # unfriendly characters are replaced by '-'.
    TRANSLIT = {
        'а': 'a', 'б': 'b', 'в': 'v', 'г': 'g', 'д': 'd', 'е': 'e',
        'ё': 'e', 'ж': 'zh', 'з': 'z', 'и': 'i', 'й': 'y', 'к': 'k',
        'л': 'l', 'м': 'm', 'н': 'n', 'о': 'o', 'п': 'p', 'р': 'r',
        'с': 's', 'т': 't', 'у': 'u', 'ф': 'f', 'х': 'h', 'ц': 'c',
        'ч': 'ch', 'ш': 'sh', 'щ': 'sch', 'ъ': '', 'ы': 'y', 'ь': '',
        'э': 'e', 'ю': 'yu', 'я': 'ya',
        'і': 'i', 'ї': 'yi', 'є': 'ye', 'ґ': 'g', 'ў': 'u',
    }

    @staticmethod
    def transliterate(text):
        out = []
        for ch in str(text):
            low = ch.lower()
            tr = Albums.TRANSLIT.get(low)
            if tr is None:
                out.append(ch)
                continue
            if ch.isupper() and tr:
                tr = tr[0].upper() + tr[1:]
            out.append(tr)
        return ''.join(out)

    @staticmethod
    def titleToDirName(title):
        name = Albums.transliterate(title).strip().lower()
        # only latin letters, digits, '-' and '_' are allowed in directory
        # name: such names are safe for filesystem and URL
        name = re.sub(r'[^a-z0-9_\-]+', '-', name)
        name = re.sub(r'-+', '-', name).strip('-_')
        if not name:
            name = 'album'
        return name[:64]


    def uniqueDirName(s, title, excludeDirName=None):
        baseName = Albums.titleToDirName(title)
        dirName = baseName
        n = 2
        while dirName != excludeDirName and os.path.exists("%s/%s" % (s.dirPath(), dirName)):
            dirName = "%s-%d" % (baseName, n)
            n += 1
        return dirName


    @staticmethod
    def defaultTitle():
        # Default album title is current date. If such album is already
        # exists (for example two albums are uploaded in the same minute),
        # index is added: "16.12.2026 14:30 (2)"
        return datetime.datetime.now().strftime('%d.%m.%Y %H:%M')


    def uniqueTitle(s, title):
        if not s.albumByTitle(title):
            return title
        n = 2
        while s.albumByTitle("%s (%d)" % (title, n)):
            n += 1
        return "%s (%d)" % (title, n)


    def create(s, title, description='', tags=None):
        title = str(title).strip()
        defaultTitle = False
        if not title:
            title = s.uniqueTitle(Albums.defaultTitle())
            defaultTitle = True

        with s.lock:
            if not defaultTitle:
                if s.albumByTitle(title):
                    raise AlbumAlreadyExisted("album '%s' is already exists" % title)
            dirName = s.uniqueDirName(title)

            albumDir = "%s/%s" % (s.dirPath(), dirName)
            os.makedirs(albumDir, exist_ok=True)
            album = Album(s, uuid.uuid4().hex[:12], dirName)
            s.list.append(album)
            album.setMeta(title, description, tags)
            s.index.update(album)
            return album


    def delete(s, albumId):
        with s.lock:
            album = s.albumById(albumId)
            s.list.remove(album)
            s.index.remove(album)
            album.destroy()


    def touchIndex(s, album):
        s.index.update(album)


    def search(s, query='', limit=200, offset=0):
        tokens = []
        for token in Albums.tokenize(query):
            tokens.append(token.lower())

        with s.lock:
            albums = list(s.list)

        if tokens:
            albums = [a for a in albums if s.index.match(a.id(), tokens)]

        albums.sort(key=lambda a: a.updated(), reverse=True)
        total = len(albums)
        albums = albums[offset:offset + limit]
        return albums, total


    def searchPhotos(s, query='', limit=200, offset=0):
        # Search separate photos: by file name and description of a photo
        # and by album title, description and tags.
        tokens = [token.lower() for token in Albums.tokenize(query)]
        if not tokens:
            return [], 0

        with s.lock:
            albums = list(s.list)

        matches = []
        for album in albums:
            words = set()
            for text in [album.title(), album.description()] + album.tags():
                words.update(Albums.tokenize(text))
            with album._lock:
                photos = list(album.photos)
            for photo in photos:
                photoWords = set(words)
                photoWords.update(Albums.tokenize(photo.origName()))
                photoWords.update(Albums.tokenize(photo.description()))
                found = True
                for token in tokens:
                    if not any(token in word for word in photoWords):
                        found = False
                        break
                if found:
                    matches.append((album, photo))

        matches.sort(key=lambda item: item[1].added(), reverse=True)
        total = len(matches)
        matches = matches[offset:offset + limit]
        return matches, total


    def __repr__(s):
        text = "Albums (%d):\n" % len(s.list)
        for album in s.list:
            text += "\t%s\n" % album
        return text
