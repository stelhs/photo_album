import os
import io
import re
import hmac
import shutil
import uuid
import json
import hashlib
import datetime
import threading
import urllib.parse
from Exceptions import *
from common import *
from Albums_Warning import AlbumsWarning


class Albums():
    # 17.14: the stages of the actualization and their shares of the
    # common bar (relative numbers). Every stage is always run (even an
    # empty one, with a text that says so), so the bar is even and never
    # steps back; the poster stage is added by the task of "Status"
    PLAN = [('Подготовка: подсчёт файлов', 1),
            ('Сканирование альбомов', 22),
            ('Проверка сирот', 14),
            ('Чтение метаданных EXIF и видео', 18),
            ('Размеры фото-блобов', 18),
            ('Размеры видео-блобов', 8),
            ('Сборка дерева и карты ссылок', 5),
            ('Статистика хранилища', 2)]
    # 21.5: the fields of a row of the picker list (albumsList)
    LIST_FIELDS = ('path', 'parentPath', 'dirName', 'name', 'displayPath',
                   'photoCount', 'videoCount', 'childCount', 'cover',
                   'privacy')

    # Filesystem-first photo storage. storage/albums is the folder tree
    # (slug directory names + symlinks to blobs), storage/blob is a flat
    # directory of physical photos named by content hash. All in-memory
    # structures are derived from the filesystem by actualize().

    """The collection of the albums of the storage (27.x).

    Owns the map of the albums (slug path -> Album) and the work that
    is about the storage as a whole: actualization, migrations,
    integrity checks, search, the access policy factory and the thin
    delegates to the parts it owns.

    The albums are Album objects (src/Album.py): every album knows its
    own parent and its own subalbums (Album.parent/children/setParent),
    so the tree of albums is built by the albums themselves - this
    collection only keeps the map and wires the albums to each other
    after every change (linkTree()).

    Parts of the collection (files Albums_*.py, classes Albums*):

      Albums.Blobs    (Albums_Blobs.py)    the registry of media blobs
      Albums.Access   (Albums_Access.py)   the visibility rules of a user
      Albums.Summary  (Albums_Summary.py)  the data of the status page
      Albums.Archives (Albums_Archives.py) the ZIP archives service
      Albums.Warning  (Albums_Warning.py)  a warning of an actualization
    """
    TREE_VERSION = 1

    TRANSLIT = {
        'а': 'a', 'б': 'b', 'в': 'v', 'г': 'g', 'д': 'd', 'е': 'e',
        'ё': 'e', 'ж': 'zh', 'з': 'z', 'и': 'i', 'й': 'y', 'к': 'k',
        'л': 'l', 'м': 'm', 'н': 'n', 'о': 'o', 'п': 'p', 'р': 'r',
        'с': 's', 'т': 't', 'у': 'u', 'ф': 'f', 'х': 'h', 'ц': 'c',
        'ч': 'ch', 'ш': 'sh', 'щ': 'sch', 'ъ': '', 'ы': 'y', 'ь': '',
        'э': 'e', 'ю': 'yu', 'я': 'ya',
        'і': 'i', 'ї': 'yi', 'є': 'ye', 'ґ': 'g', 'ў': 'u',
    }

    def __init__(s, pa, actualize=True):
        """Creates the collection of the albums of the storage.

        Args:
            pa (Application): the application object (config, log,
                users, status and the other parts it owns).
            actualize (bool): scan the storage now (True) or leave it
                to the caller (False, 17.9: the server starts first and
                the actualization runs as the task of Status).
        """
        s._name = 'albums'
        s.pa = pa
        s.conf = pa.conf
        s.log = pa.log
        s.lock = threading.RLock()
        # 17.21: the actualization is one at a time (a second one waits
        # for the first), but it does NOT hold s.lock for the whole run:
        # readers (the public pages of the share links, the task window)
        # must not wait minutes for the scan to end
        s.actualizeLock = threading.RLock()
        s.albums = {}  # slug path -> Album
        s.warnings = []
        s.blobs = Albums.Blobs(s)
        # the snapshot of the links of all albums (tree.json): None
        # until the first save, see saveTree()/treeLoad()
        s._tree = None
        s._treeLock = threading.RLock()
        # the archives service is created on the first use (it starts
        # its cleaner task and needs the albums to be ready)
        s._archives = None
        # 12.10: the service of the video conversion (created on the
        # first use, see videoConvert())
        s._videoConvert = None
        s.migration = s.migrateBlobDir()
        # read-only snapshots of the status page (summary, videos
        # top, shares): kept per access kind, see _snapshotCached()
        s._snapshots = {}
        # 21.5: the short cache of the picker list (albumsList)
        s._briefCache = {}
        s.overview = Albums.Summary(s)
        # 17.17: the "Recently added" section reads the last folders
        s.recent = Albums.Recent(s)
        s.ensureDirs()
        s.migrateLegacyPosters()
        s.cleanupTmp()
        # the startup actualization does not read exif/video metadata:
        # that is done in the background by the "Дозаполнение метаданных"
        # task (8.7), so the program starts at once
        if actualize:
            s.actualize(meta=False)
            s.saveStatsSnapshot()

    def name(s):
        return s._name

    # ----- paths -----

    def storageDir(s):
        """Returns the storage dir.
        Returns:
            str: the storage dir
        """
        return os.path.abspath(s.conf.photoalbum['storageDir'])

    def dirPath(s):
        """Returns the dir path.
        Returns:
            str: the dir path
        """
        # albums tree
        return "%s/albums" % s.storageDir()

    def _storageSubPath(s, key, default):
        """Returns the storage sub path.

        Args:
            key (str): the key of the field
            default (any): the value that is taken when the option is absent
        Returns:
            str: the storage sub path
        """
        # Relative paths are counted from storageDir, an absolute path is
        # allowed too and is reported to the log (4.2.3)
        value = confStr(s.conf.photoalbum, key, default) or default
        if os.path.isabs(value):
            absPath = os.path.abspath(value)
            if not absPath.startswith(s.storageDir() + os.sep):
                logged = getattr(s, '_loggedPaths', None)
                if logged is None:
                    logged = set()
                    s._loggedPaths = logged
                if key not in logged:
                    logged.add(key)
                    s.log.info("конфигурация %s вне storage: %s" % (
                        key, absPath))
            return absPath
        norm = os.path.normpath(value).lstrip('/')
        if norm == '..' or norm.startswith('../'):
            norm = default
        return "%s/%s" % (s.storageDir(), norm)

    def blobPhotoDirPath(s):
        """Returns the blob photo dir path.
        Returns:
            str: the blob photo dir path
        """
        return s._storageSubPath('photoBlobDir', 'blob_photo')

    def blobVideoDirPath(s):
        """Returns the blob video dir path.
        Returns:
            str: the blob video dir path
        """
        return s._storageSubPath('videoBlobDir', 'blob_video')

    def blobDirPath(s, kind='photo'):
        """Returns the blob dir path.

        Args:
            kind (str): the kind of media: "photo", "video" or None for both
        Returns:
            str: the blob dir path
        """
        # 4.2.4: blobDirPath() without arguments is the photo directory
        if str(kind) == 'video':
            return s.blobVideoDirPath()
        return s.blobPhotoDirPath()

    def blobPath(s, hash, ext, kind='photo'):
        """Returns the blob path.

        Args:
            hash (str): the sha256 hash of the blob content (64 hex digits)
            ext (str): the file extension in lower case ("jpg", "png")
            kind (str): the kind of media: "photo", "video" or None for both
        Returns:
            str: the blob path
        """
        return "%s/%s.%s" % (s.blobDirPath(kind), hash, ext)

    def archives(s):
        """The archives service of the storage (Albums.Archives, 14.x).

        Created on the first use: the service starts its cleaner task,
        so it is not created while the collection itself is built.

        Returns:
            AlbumsArchives: the service that builds the ZIP archives.
        """
        if s._archives is None:
            with s.lock:
                if s._archives is None:
                    s._archives = Albums.Archives(s)
        return s._archives

    def videoConvert(s):
        """The video conversion service of the storage (12.10).

        Created on the first use: the service reads the journal of the
        last run and the configuration, nothing is started here.

        Returns:
            AlbumsVideoConvert: the service that converts the videos.
        """
        if s._videoConvert is None:
            with s.lock:
                if s._videoConvert is None:
                    s._videoConvert = Albums.VideoConvert(s)
        return s._videoConvert

    def archivesDirPath(s):
        """Returns the archives dir path.
        Returns:
            str: the archives dir path
        """
        return s._storageSubPath('archivesDir', 'archives')

    def postersDirPath(s):
        """Returns the posters dir path.
        Returns:
            str: the posters dir path
        """
        # 4.7: video posters are the same temporary cache as thumbs:
        # the directory may be removed, posters are recreated
        return "%s/posters" % s.cacheDirPath()

    def legacyBlobDirPath(s):
        """Returns the legacy blob dir path.
        Returns:
            str: the legacy blob dir path
        """
        return "%s/blob" % s.storageDir()

    def tmpDirPath(s):
        """Returns the tmp dir path.
        Returns:
            str: the tmp dir path
        """
        return "%s/.tmp" % s.storageDir()

    def cacheDirPath(s):
        """Returns the cache dir path.
        Returns:
            str: the cache dir path
        """
        return "%s/.cache" % s.storageDir()

    def thumbSize(s):
        """The side of a tile thumbnail in pixels (config thumbSize).

        Returns:
            int: the largest side of the thumbnail; 320 by default. Part
                of the directory name of the cache (see thumbsDirPath),
                so a changed size starts a new cache directory.
        """
        return confInt(s.conf.photoalbum, 'thumbSize', 320)

    def previewSize(s):
        """The largest side of the viewer preview in pixels (previewSize).

        Returns:
            int: the largest side of the preview; 1280 by default.
        """
        return confInt(s.conf.photoalbum, 'previewSize', 1280)

    def thumbsDirPath(s):
        """The directory of the tile thumbnails of the current size.

        Returns:
            str: "<storage>/.cache/thumbs-<thumbSize>": the directory is
                named after the size, so a changed thumbSize uses a new
                empty directory and the thumbnails are made again by the
                requests themselves (no manual cleanup of .cache).
        """
        return "%s/thumbs-%d" % (s.cacheDirPath(), s.thumbSize())

    def previewsDirPath(s):
        """The directory of the viewer previews of the current size.

        Returns:
            str: "<storage>/.cache/previews-<previewSize>".
        """
        return "%s/previews-%d" % (s.cacheDirPath(), s.previewSize())

    def conflictsDirPath(s):
        """Returns the conflicts dir path.
        Returns:
            str: the conflicts dir path
        """
        return "%s/conflicts" % s.cacheDirPath()

    def quarantineDirPath(s):
        """Quarantines the dir path.
        Returns:
            str: the quarantine dir path
        """
        return "%s/quarantine" % s.cacheDirPath()

    def linkMapPath(s):
        """Returns the link map path.
        Returns:
            str: the link map path
        """
        return "%s/linkmap.json" % s.cacheDirPath()

    def statsPath(s):
        """Returns the stats path.
        Returns:
            str: the stats path
        """
        return "%s/stats.json" % s.cacheDirPath()

    def ensureDirs(s):
        """Ensures the dirs.
        """
        paths = [s.dirPath(), s.blobPhotoDirPath(), s.blobVideoDirPath(),
                 s.archivesDirPath(), s.tmpDirPath(),
                 s.thumbsDirPath(), s.previewsDirPath(),
                 s.conflictsDirPath(), s.quarantineDirPath()]
        for path in paths:
            os.makedirs(path, exist_ok=True)

    @staticmethod
    def writeJson(path, data):
        """Writes the json.

        Args:
            path (str): the slug path of an album ("bunkery/granit"), "" for
                        the storage root
            data (dict): a plain dictionary of fields (the JSON of a file or of
                         a request)
        """
        content = json.dumps(data, indent=4, ensure_ascii=False)
        filePutAtomic(path, content)

    def _readJson(s, path, renameBroken=True):
        """Reads the json.

        Args:
            path (str): the slug path of an album ("bunkery/granit"), "" for
                        the storage root
            renameBroken (bool): True to move a broken file aside and tell the
                                 log
        Returns:
            str: the read json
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

    # ----- storage migration and temporary files -----

    def migrateBlobDir(s):
        """Returns the migrate blob dir.
        Returns:
            str: the migrate blob dir
        """
        # 4.5: automatic blob/ -> blob_photo/ migration, idempotent
        legacy = s.legacyBlobDirPath()
        target = s.blobPhotoDirPath()
        result = {'blobFiles': 0, 'refs': 0, 'from': legacy, 'to': target,
                  'performed': False}
        if not os.path.isdir(legacy):
            return result
        moved = 0
        if not os.path.exists(target):
            try:
                os.makedirs(os.path.dirname(target), exist_ok=True)
                os.rename(legacy, target)
                moved = len([n for n in os.listdir(target)
                             if not n.endswith('.json')])
            except OSError as e:
                s.log.info("can't rename %s -> %s: %s" % (
                    legacy, target, e))
                os.makedirs(target, exist_ok=True)
                moved = s._moveLegacyFiles(legacy, target)
        else:
            moved = s._moveLegacyFiles(legacy, target)
        try:
            if os.path.isdir(legacy) and not os.listdir(legacy):
                os.rmdir(legacy)
        except OSError as e:
            s.log.info("can't remove legacy dir %s: %s" % (legacy, e))
        if moved:
            s.log.info("migrated %d blob files: %s -> %s" % (
                moved, legacy, target))
        result['blobFiles'] = moved
        result['performed'] = True
        return result

    def legacyPostersDirPath(s):
        """Returns the legacy posters dir path.
        Returns:
            str: the legacy posters dir path
        """
        # before posters were moved to .cache/posters they lived in
        # storage/posters (4.7)
        return "%s/posters" % s.storageDir()

    def migrateLegacyPosters(s):
        """Returns the migrate legacy posters.
        Returns:
            int: the migrate legacy posters
        """
        # 4.7: the legacy storage/posters directory is moved to
        # .cache/posters (idempotent, without calling ffmpeg)
        legacy = s.legacyPostersDirPath()
        target = s.postersDirPath()
        if not os.path.isdir(legacy):
            return 0
        try:
            os.makedirs(target, exist_ok=True)
        except OSError as e:
            s.log.err("can't create posters dir %s: %s" % (target, e))
            return 0
        moved = 0
        try:
            names = sorted(os.listdir(legacy))
        except OSError:
            return 0
        for name in names:
            src = "%s/%s" % (legacy, name)
            dest = "%s/%s" % (target, name)
            if not os.path.isfile(src) or os.path.exists(dest):
                continue
            try:
                os.replace(src, dest)
                moved += 1
            except OSError as e:
                s.log.err("can't move poster %s: %s" % (src, e))
        # the legacy directory is removed when nothing is left in it
        try:
            if os.path.isdir(legacy) and not os.listdir(legacy):
                os.rmdir(legacy)
        except OSError as e:
            s.log.info("can't remove legacy dir %s: %s" % (legacy, e))
        if moved:
            s.log.info("migrated %d posters: %s -> %s" % (
                moved, legacy, target))
        return moved

    def _moveLegacyFiles(s, legacy, target):
        """Moves the legacy files.

        Args:
            legacy (str): the path of the old directory
            target (str): the object the action was applied to
        Returns:
            int: the move legacy files
        """
        moved = 0
        try:
            names = sorted(os.listdir(legacy))
        except OSError:
            return 0
        for name in names:
            src = "%s/%s" % (legacy, name)
            dest = "%s/%s" % (target, name)
            try:
                if not os.path.isfile(src) or os.path.islink(src):
                    continue
            except OSError:
                continue
            if os.path.exists(dest):
                # duplicate: blob_photo/ copy is kept (4.5.2)
                try:
                    os.remove(src)
                except OSError as e:
                    s.log.info("can't remove duplicate %s: %s" % (src, e))
                continue
            try:
                shutil.move(src, dest)
                moved += 1
            except Exception as e:
                s.log.err("can't move %s -> %s: %s" % (src, dest, e))
        return moved

    def cleanupTmp(s, maxAge=0):
        """Cleans the tmp.

        Args:
            maxAge (int): the max age.
        Returns:
            int: the cleanup tmp
        """
        # 22.6.1: temporary upload files are removed on start and
        # during actualization (only stale ones there)
        directory = s.tmpDirPath()
        removed = 0
        if not os.path.isdir(directory):
            return 0
        border = now() - maxAge
        try:
            entries = list(os.scandir(directory))
        except OSError:
            return 0
        for entry in entries:
            try:
                if not entry.is_file(follow_symlinks=False):
                    continue
                if maxAge and entry.stat().st_mtime > border:
                    continue
                os.remove(entry.path)
                removed += 1
            except OSError as e:
                s.log.info("can't remove tmp %s: %s" % (entry.path, e))
        return removed

    # ----- naming helpers -----

    @staticmethod
    def normalizeTags(tags):
        """Returns the normalize tags.

        Args:
            tags (list or str): the tags (a list or a line with commas); None
                                keeps the current ones
        Returns:
            list: the normalize tags
        """
        # 27.x: the rules live in Album.Tags
        return Album.Tags(tags).toList()

    @staticmethod
    def tokenize(text):
        """Returns the tokenize.

        Args:
            text (str): the text to work with
        Returns:
            set: the tokenize
        """
        text = str(text).lower()
        return set(re.findall(r'[0-9a-zA-Zа-яёА-ЯЁ_\-]+', text))

    @staticmethod
    def transliterate(text):
        """Returns the transliterate.

        Args:
            text (str): the text to work with
        Returns:
            str: the transliterate
        """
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
        """Returns the title to dir name.

        Args:
            title (str): the display title of the album
        Returns:
            str: the title to dir name
        """
        name = Albums.transliterate(title).strip().lower()
        name = re.sub(r'[^a-z0-9_\-]+', '-', name)
        name = re.sub(r'-+', '-', name).strip('-_')
        if not name:
            name = 'album'
        return name[:64]

    @staticmethod
    def defaultTitle():
        """Returns the default title.
        Returns:
            str: the default title
        """
        return datetime.datetime.now().strftime('%d.%m.%Y %H:%M')

    @staticmethod
    def cleanLinkName(name):
        """Cleans the link name.

        Args:
            name (str): the name (of the link, of the album or of the file it
                        is about)
        Returns:
            str: the clean link name
        """
        name = str(name).replace('\\', '/')
        name = os.path.basename(name)
        name = ''.join(ch for ch in name
                       if ch != '/' and ord(ch) >= 32 and ord(ch) != 127)
        name = name.strip()
        return name or 'photo'

    @staticmethod
    def uniqueLinkName(name, existing):
        """Returns the unique link name.

        Args:
            name (str): the name (of the link, of the album or of the file it
                        is about)
            existing (list): the names that are already taken
        Returns:
            str: the unique link name
        """
        if name not in existing:
            return name
        base, ext = os.path.splitext(name)
        n = 2
        while True:
            candidate = "%s~%d%s" % (base, n, ext)
            if candidate not in existing:
                return candidate
            n += 1

    @staticmethod
    def warn(warnings, text, path=None):
        """Returns the warn.

        Args:
            warnings (list): the list to report the problems to
            text (str): the text to work with
            path (str): the slug path of an album ("bunkery/granit"), "" for
                        the storage root
        Returns:
            AlbumsWarning: the warn
        """
        item = AlbumsWarning(text, path)
        warnings.append(item)
        return item

    def uniqueDirName(s, parentAbs, title, excludeDirName=None):
        """Returns the unique dir name.

        Args:
            parentAbs (str): the full path of the parent album directory
            title (str): the display title of the album
            excludeDirName (str or None): the directory name that is not taken
                                          for the new name
        Returns:
            str: the unique dir name
        """
        baseName = Albums.titleToDirName(title)
        dirName = baseName
        n = 2
        while (dirName != excludeDirName and
                os.path.exists("%s/%s" % (parentAbs, dirName))):
            dirName = "%s-%d" % (baseName, n)
            n += 1
        return dirName

    def uniqueTitle(s, title, parentPath=''):
        """Returns the unique title.

        Args:
            title (str): the display title of the album
            parentPath (str): the slug path of the parent album ("" for the
                              storage root)
        Returns:
            str: the unique title
        """
        if not s.albumByTitle(parentPath, title):
            return title
        n = 2
        while s.albumByTitle(parentPath, "%s (%d)" % (title, n)):
            n += 1
        return "%s (%d)" % (title, n)

    def normalizePath(s, path):
        """Returns the normalize path.

        Args:
            path (str): the slug path of an album ("bunkery/granit"), "" for
                        the storage root
        Returns:
            str: the normalize path
        """
        path = str(path or '').strip()
        parts = [p for p in path.split('/') if p and p != '.']
        if any(p == '..' for p in parts):
            raise FolderNotFound("wrong folder path: %s" % path)
        return '/'.join(parts)

    def albumByPath(s, path):
        """Returns the folder by path.

        Args:
            path (str): the slug path of an album ("bunkery/granit"), "" for
                        the storage root
        Returns:
            Album: the album with that slug path
        """
        path = s.normalizePath(path)
        with s.lock:
            folder = s.albums.get(path)
        if not folder:
            raise FolderNotFound("folder '%s' is not found" % path)
        return folder

    def albumByTitle(s, parentPath, title):
        """The subalbum with that display title ("Гранит").

        Args:
            parentPath (str): the slug path of the parent album ("" for
                the storage root).
            title (str): the display name of the album (its title, not
                the latin name).
        Returns:
            Album or None: the album with that title, None when there is
                none.
        """
        for album in s.childAlbums(parentPath):
            if album.title() == title:
                return album
        return None

    def byName(s, name):
        """An album by its name: the slug path of the albums (27.x).

        The lookup form of the python console (see
        project_architecture.txt): the name of an album is the name of
        its directory on the disk (Album.name()), so byName() takes the
        slug path ("bunkery/granit"). For convenience a path written
        with display titles is understood too (album.title(): "Бункеры /
        Гранит"), and a mixed path works as well.

        Args:
            name (str): the name path of the album ("bunkery/granit").
        Returns:
            Album: the album with that name.
        Raises:
            FolderNotFound: the album is not in the storage; the message
                names the children of the deepest album that was found.
        """
        text = str(name or '').strip()
        parts = [part.strip() for part in text.split('/') if part.strip()]
        if not parts:
            raise FolderNotFound("album name is empty")
        with s.lock:
            album = s.albums.get('/'.join(parts))
            if album is not None:
                return album
            # not a name path: walk the parts by name (slug) or by title
            parentPath = ''
            for part in parts:
                subPath = '%s/%s' % (parentPath, part) if parentPath else part
                child = s.albums.get(subPath)
                if child is None:
                    child = s.albumByTitle(parentPath, part)
                if child is None:
                    raise FolderNotFound("album '%s' is not found; %s" % (
                        text, s.childrenHint(parentPath)))
                parentPath = child.path()
            return s.albums[parentPath]

    def childrenHint(s, parentPath):
        """The children of a folder as a hint for a failed lookup.

        Args:
            parentPath (str): the slug path of the parent folder ('' is
                the storage root).
        Returns:
            str: the available albums or a note that there are none.
        """
        rows = []
        for folder in s.childAlbums(parentPath):
            rows.append('%s (%s)' % (folder.path(), folder.title()))
        if not rows:
            place = '/' + parentPath if parentPath else 'the storage'
            return "%s has no albums" % place
        if len(rows) > 20:
            rows = rows[:20] + ['...']
        return "available: %s" % ', '.join(rows)

    def paths(s):
        """All album paths of the storage, sorted.

        Returns:
            list: slug paths ("bunkery", "bunkery/granit"), the form
                Albums.byName() takes.
        """
        with s.lock:
            return sorted(s.albums.keys())

    def linkTree(s):
        """Wires the albums of the map to each other: parent and children.

        Every album keeps its own parent and its own subalbums, so the
        tree of albums is built by the albums themselves - there is no
        separate tree object. Called after every change of the map:
        actualization, creating, moving or deleting an album.
        """
        with s.lock:
            folders = list(s.albums.values())
        for folder in folders:
            folder.clearChildren()
            folder.attachTo(None)
        for folder in folders:
            parentPath = folder.parentPath()
            if not parentPath:
                continue
            parent = s.albums.get(parentPath)
            if parent is None or parent is folder:
                continue
            folder.attachTo(parent)
            parent.addChild(folder)

    def rootAlbums(s):
        """The top level albums of the storage (no parent album).

        Returns:
            list: Album objects sorted by their display names.
        """
        rows = [folder for folder in list(s.albums.values())
                if folder.parent() is None]
        rows.sort(key=lambda album: album.title().lower())
        return rows

    def childAlbums(s, path):
        """The subalbums of one level of the storage.

        Args:
            path (str): the slug path of the parent album ("" is the
                storage root).
        Returns:
            list: Album objects sorted by their display names, empty
                when the album is not found or has no subalbums.
        """
        path = s.normalizePath(path)
        if not path:
            return s.rootAlbums()
        folder = s.albums.get(path)
        if folder is None:
            return []
        return folder.children()

    def displayPath(s, path):
        """Returns the display path.

        Args:
            path (str): the slug path of an album ("bunkery/granit"), "" for
                        the storage root
        Returns:
            str: the display path
        """
        path = s.normalizePath(path)
        names = []
        if path:
            parts = path.split('/')
            for i in range(len(parts)):
                subPath = '/'.join(parts[:i + 1])
                folder = s.albums.get(subPath)
                names.append(folder.title() if folder else parts[i])
        return ' / '.join(names)

    def accessFor(s, access):
        """Returns the access for.

        Args:
            access (AlbumsAccess): the visibility and permission rules of the
                                   user
        Returns:
            AlbumsAccess: the access rules: the same object or full access for
                          None
        """
        # access=None means full access (internal code, console, tests)
        if access is None:
            return Albums.Access(s, None)
        return access

    def _snapshotKey(s, key, access=None, extra=None):
        """Returns the snapshot key.

        Args:
            key (str): the key of the field
            access (AlbumsAccess): the visibility and permission rules of the
                                   user
            extra (dict): the extra fields of the audit entry
        Returns:
            tuple: the key of the snapshot: the kind, the access rules and the
                   extra fields
        """
        cacheKey = ''
        if access is not None:
            try:
                cacheKey = access.cacheKey()
            except Exception:
                cacheKey = ''
        return (key, cacheKey, extra)

    def _snapshotCached(s, key, access=None, extra=None):
        """Returns the snapshot cached.

        Args:
            key (str): the key of the field
            access (AlbumsAccess): the visibility and permission rules of the
                                   user
            extra (dict): the extra fields of the audit entry
        Returns:
            any: the stored snapshot or None when there is no such one
        """
        return s._snapshots.get(s._snapshotKey(key, access, extra))

    def _snapshotStore(s, key, value, access=None, extra=None):
        """Returns the snapshot store.

        Args:
            key (str): the key of the field
            value (any): the value to remember under that key
            access (AlbumsAccess): the visibility and permission rules of the
                                   user
            extra (dict): the extra fields of the audit entry
        """
        s._snapshots[s._snapshotKey(key, access, extra)] = value

    def _snapshotLock(s):
        """Returns the snapshot lock.
        Returns:
            bool: True when the lock was taken (the caller reads the storage
                  and stores a fresh snapshot)
        """
        # Long tasks (actualization) hold Albums.lock for seconds or
        # minutes; the status page polls /api/status every couple of
        # seconds and must not hang. When the lock is busy the caller
        # returns the last known snapshot instead.
        return s.lock.acquire(blocking=False)

    def breadcrumbs(s, album):
        """Returns the breadcrumbs.

        Args:
            album (Album): the album (one directory of storage/albums)
        Returns:
            list: the breadcrumbs
        """
        # the breadcrumbs are the way from the root down to the album
        return album.breadcrumbs()

    def albumCover(s, album, access):
        """Returns the album cover.

        Args:
            album (Album): the album (one directory of storage/albums)
            access (AlbumsAccess): the visibility and permission rules of the
                                   user
        Returns:
            str or None: the album cover
        """
        # 27.x: the JSON presentation lives in Album.Presenter
        return album.presenter().albumCover(access)

    def posterUrl(s, hash):
        """Returns the poster url.

        Args:
            hash (str): the sha256 hash of the blob content (64 hex digits)
        Returns:
            str: the poster url
        """
        # 8.4: the poster is a derived file in .cache/posters: the
        # metadata of a video synced from a client says "poster", but
        # the cache is not synchronised and a server without ffmpeg
        # cannot make one - then there is no poster to show
        if not os.path.isfile(s.blobs.posterPath(hash)):
            return None
        return '/api/poster/%s' % hash

    def shareLifetime(s):
        """Shares the lifetime.
        Returns:
            int: the share lifetime
        """
        try:
            value = int(s.conf.photoalbum.get('shareLifetime', 86400))
        except (TypeError, ValueError):
            value = 86400
        return value

    def shareActive(s, album):
        """Whether the public link of the album works right now.

        Args:
            album (Album): the album to check.
        Returns:
            bool: True when the album is shared and the link is not
                expired.
        """
        return album.shareActive()

    def repathSubtree(s, oldPath, newPath):
        """Returns the repath subtree.

        Args:
            oldPath (str): the slug path the album had before
            newPath (str): the slug path the album takes after the change
        """
        # Move folder objects of a subtree to new paths after directory move.
        with s.lock:
            moved = []
            for path in list(s.albums.keys()):
                if path == oldPath or path.startswith(oldPath + '/'):
                    moved.append(path)
            moved.sort(key=lambda p: len(p))
            for path in moved:
                folder = s.albums.pop(path)
                suffix = path[len(oldPath):]
                folder.setPath(newPath + suffix)
                s.albums[newPath + suffix] = folder
            # the albums keep their parent and children objects, so the
            # wiring stays valid; the moved album may get a new parent,
            # linkTree() of updateAlbum() rewires it


    # ----- actualization (scan and self-repair) -----

    def _countAlbumEntries(s):
        """Counts the album entries.
        Returns:
            tuple: the count album entries
        """
        # Pre-count of the actualize work for the progress bar: the
        # number of folders and of entries (links and files) under
        # albums/, metadata.json is skipped like in _scanDir()
        folders = 0
        entries = 0
        for root, dirs, files in os.walk(s.dirPath()):
            folders += 1
            for name in files:
                if (name == 'metadata.json' or
                        name.startswith('metadata.json.conflict')):
                    continue
                entries += 1
        return folders, entries

    def actualize(s, progress=None, meta=True):
        """Returns the actualize.

        Args:
            progress (StatusProgress): the progress of the running task: it
                                       reports the steps and stops the task on
                                       cancel
            meta (dict): the metadata of a blob or of an album
        Returns:
            list: the warnings of the actualization (AlbumsWarning objects with
                  the paths of the bad files)
        """
        # Scan albums/, import real image files into blob/, validate
        # links, create/normalize folder metadata, resolve photo metadata
        # conflicts, remove orphaned blobs, rebuild tree.json.
        # The progress bar covers the whole run: one step per folder,
        # per entry of albums/ and per blob plus six final phases.
        warnings = []
        s.metaStats = {'total': 0, 'read': 0, 'errors': 0, 'warnings': 0}
        # 17.21: the long scan does not hold the collection lock: the
        # share pages stay open while the storage is actualized, the
        # other requests are refused by the maintenance guard anyway
        with s.actualizeLock:
            s.ensureDirs()
            s._keepHashes = {'photo': set(), 'video': set()}
            if progress:
                progress.reset()
                # 17.14: the shares of the whole actualization are known
                # before the work starts: the common bar goes 0 -> 100
                # once and never jumps back when a stage turns out big
                progress.plan(s.PLAN)
                progress.beginPhase("Подготовка: подсчёт файлов")
            s.blobs.scanPhysical('photo')
            s.blobs.scanPhysical('video')
            blobsCount = (len(s.blobs.physical) +
                          len(s.blobs.physicalVideo))
            foldersTotal, entriesTotal = s._countAlbumEntries()
            pendingMeta = s.blobs.countPendingMeta()
            total = (max(foldersTotal - 1, 0) + entriesTotal +
                     blobsCount + pendingMeta + 6)
            if progress:
                # 17.12: every part of the actualization is a phase of
                # its own with its own bar; the old counters show the
                # whole run (one step per entry, per blob and per
                # metadata read plus the final phases)
                progress.endPhase('done', text="Папок %d, файлов %d, "
                                  "блобов %d, метаданных к чтению %d" % (
                                      max(foldersTotal - 1, 0),
                                      entriesTotal, blobsCount,
                                      pendingMeta))
                progress.setTotal(total)
                progress.setCurrent(0)
                progress.beginPhase(
                    "Сканирование альбомов", total=entriesTotal,
                    text="Сканирование albums: папок %d, файлов %d, "
                         "блобов %d" % (max(foldersTotal - 1, 0),
                                        entriesTotal, blobsCount))
            s._scanState = {'folders': 0, 'foldersTotal': foldersTotal,
                            'entries': 0, 'entriesTotal': entriesTotal}
            folders = {}
            try:
                s._scanDir(s.dirPath(), None, progress, warnings,
                           folders)
            finally:
                s._scanState = None
            # 17.21: the new map of the albums replaces the old one in
            # one short step under the collection lock: a reader sees
            # either the old storage or the new one, never a half one
            with s.lock:
                s.albums = folders
            s.linkTree()
            if progress:
                progress.step()
                progress.endPhase('done', text="Сканирование albums: "
                                  "папок %d, файлов %d" % (
                                      max(foldersTotal - 1, 0),
                                      entriesTotal))
            s.blobs.resolveConflicts(
                warnCb=lambda text, path=None: Albums.warn(
                    warnings, text, path))
            used = {'photo': set(), 'video': set()}
            for folder in folders.values():
                for blobName in folder.links.values():
                    kind = s.blobs.kindOfBlob(blobName)
                    used[kind].add(blobName.split('.')[0])
            # 22.11: blobs referenced even by broken symlinks are not
            # treated as orphans
            for kind in ('photo', 'video'):
                used[kind] |= s._keepHashes.get(kind, set())
            if progress:
                progress.beginPhase("Проверка сирот", total=blobsCount,
                                    text="Блобов: %d" % blobsCount)
            s.blobs.cleanupOrphans(
                used['photo'], used['video'],
                warnCb=lambda text, path=None: Albums.warn(
                    warnings, text, path),
                progress=progress)
            if progress:
                progress.endPhase('done')
            # 8.7: the exif/video blocks of the blobs that have
            # none are read here, one step per blob
            if meta:
                rows = s.blobs.pendingMeta()
                if progress and len(rows) != pendingMeta:
                    total += len(rows) - pendingMeta
                    progress.setTotal(total)
                if progress:
                    progress.beginPhase("Чтение метаданных EXIF и видео",
                                        total=len(rows),
                                        text="К чтению: %d" % len(rows))
                s.metaStats = s.blobs.fillMeta(
                    progress=progress,
                    warnCb=lambda text, path=None: Albums.warn(
                        warnings, text, path))
                if progress:
                    progress.endPhase(
                        'done', text="Прочитано: %d, ошибок: %d" % (
                            s.metaStats.get('read', 0),
                            s.metaStats.get('errors', 0)))
            # 29.12: an old-format video that was converted here may come
            # again (a folder copied in by the client of a
            # synchronization, a file dropped into albums/): its hash is
            # known (convertedFrom), so the links move onto the converted
            # blob and no second copy of the same video appears
            try:
                deduped = s.videoConvert().dedup(progress=progress)
                if deduped:
                    s.log.info("actualize: %d known video originals mapped "
                               "onto their converted blobs" % deduped)
            except Exception as e:
                s.log.err("can't dedup the converted videos: %s" % e)
            # 17.13: the sizes of the blobs are read one file at a time
            # (thousands of files on a network disk - the last phase of
            # the actualization used to hang at 99% with no words about
            # what it was doing), so every part tells how far it is
            if progress:
                progress.beginPhase("Размеры фото-блобов",
                                    total=len(s.blobs.physical),
                                    text="Читаю размеры файлов: %d" % (
                                        len(s.blobs.physical)))
            s.blobs.recalcMetadataFile('photo', progress=progress)
            if progress:
                progress.endPhase('done', text="Фото-блобов: %d" % (
                    len(s.blobs.physical)))
                progress.beginPhase("Размеры видео-блобов",
                                    total=len(s.blobs.physicalVideo),
                                    text="Читаю размеры файлов: %d" % (
                                        len(s.blobs.physicalVideo)))
            s.blobs.recalcMetadataFile('video', progress=progress)
            if progress:
                progress.endPhase('done', text="Видео-блобов: %d" % (
                    len(s.blobs.physicalVideo)))
                progress.beginPhase("Сборка дерева и карты ссылок", total=4,
                                    text="tree.json и linkmap.json")
            s.treeReset()
            s.saveTree()
            if progress:
                progress.setMessage("Дерево ссылок: tree.json")
                progress.step()
            s.cleanupTmp(3600)
            # 17.9: temporary files of a killed synchronization
            # (".<name>.XXXXXX" of rsync) are junk in the blob store
            s.blobs.cleanupStray(3600)
            if progress:
                progress.setMessage("Уборка .tmp/")
                progress.step()
            s.saveLinkMap()
            if progress:
                progress.endPhase('done')
                progress.beginPhase("Статистика хранилища", total=2,
                                    text="Снимок размеров .cache/stats.json")
                progress.step()
            s.saveStatsSnapshot()
            if progress:
                progress.endPhase('done', text="Снимок статистики записан")
            s.warnings = warnings
            for warning in warnings:
                s.log.info("actualize: %s" % warning)
            s.log.info("actualize: %d folders, %d blobs, %d warnings" % (
                       len(folders),
                       len(s.blobs.physical) + len(s.blobs.physicalVideo),
                       len(warnings)))
            if s.migration and s.migration.get('performed'):
                s.log.info("storage migration: %s" % s.migration)
            if progress:
                progress.setMessage(
                    "Актуализация завершена: папок %d, метаданные: "
                    "прочитано %d, не удалось %d, предупреждений %d" % (
                        len(folders), s.metaStats.get('read', 0),
                        s.metaStats.get('errors', 0), len(warnings)))
        return warnings

    def ensurePosters(s, progress=None):
        """Ensures the posters.

        Args:
            progress (StatusProgress): the progress of the running task: it
                                       reports the steps and stops the task on
                                       cancel
        Returns:
            dict: the counters: total, created, errors, skipped
        """
        # 4.7: posters live in .cache/posters and are derived data:
        # when the directory is gone, they are recreated.
        # Calling ffmpeg for every video is heavy, so it is done
        # by the "Actualize" task.
        names = []
        for hash, blobName in sorted(s.blobs.physicalVideo.items()):
            names.append((hash, blobName))
        created = 0
        errors = 0
        total = len(names)
        s.blobs._probeTools()
        if progress:
            progress.setTotal(total)
            progress.setCurrent(0)
            progress.setMessage("Постеры видео: 0 из %d" % total)
        if not s.blobs.ffmpeg:
            # without ffmpeg no posters are made: this is not an error
            return {'total': total, 'created': 0, 'errors': 0,
                    'skipped': total}
        for i, (hash, blobName) in enumerate(names):
            if not os.path.isfile(s.blobs.posterPath(hash)):
                info = s.blobs._readJsonFile(
                    s.blobs.metaPath(hash, 'video'),
                    renameBroken=False) or {}
                try:
                    poster = s.blobs.ensurePoster(
                        hash, blobName, kind='video',
                        duration=info.get('duration'))
                except Exception as e:
                    s.log.err("can't make poster %s: %s" % (hash, e))
                    poster = None
                if poster:
                    created += 1
                else:
                    errors += 1
            if progress:
                progress.setCurrent(i + 1)
                if (i + 1) % 5 == 0 or i + 1 == total:
                    progress.setMessage("Постеры видео: %d из %d" % (
                        i + 1, total))
        return {'total': total, 'created': created, 'errors': errors,
                'skipped': 0}

    def _linkTargetBlobName(s, dirAbs, linkPath):
        """Returns the link target blob name.

        Args:
            dirAbs (str): the full path of the directory on the disk
            linkPath (str): the full path of the symlink file on the disk
        Returns:
            str: the link target blob name
        """
        # 4.3.3: a link belongs to the storage when its target is a blob
        # file with a valid name. The blob directory path may be
        # outdated (the old blob/ dir after the migration, or a folder
        # moved to another level): such links are repaired.
        try:
            target = os.readlink(linkPath)
        except OSError:
            return None
        if os.path.isabs(target):
            absTarget = os.path.normpath(target)
        else:
            absTarget = os.path.normpath(os.path.join(dirAbs, target))
        blobName = os.path.basename(absTarget)
        row = Albums.Blobs.BLOB_RE.match(blobName)
        if not row:
            return None
        exts = Albums.Blobs.IMAGE_EXTS | Albums.Blobs.VIDEO_EXTS
        if row.group(2) not in exts:
            return None
        kind = s.blobs.kindOfBlob(blobName)
        targetDir = os.path.dirname(absTarget)
        place = 'broken'
        if targetDir == os.path.normpath(s.blobDirPath(kind)):
            place = 'ok'
        elif targetDir == os.path.normpath(s.legacyBlobDirPath()):
            place = 'legacy'
        return {'blobName': blobName, 'kind': kind,
                'legacy': place == 'legacy', 'place': place,
                'target': target}


    def albumAtAbs(s, dirAbs):
        """The album object of one directory of the storage.

        Args:
            dirAbs (str): the full path of the album directory on the disk.
        Returns:
            Album: the album that owns that directory.
        """
        rel = os.path.relpath(dirAbs, s.dirPath()).replace(os.sep, '/')
        if rel == '.':
            rel = ''
        return Album(s, rel)

    @staticmethod
    def linkNameIn(links, blobName):
        """The link of the folder that points to a blob (17.18).

        Args:
            links (dict): the links of one folder: name -> blob file name.
            blobName (str): the file name of the blob ("<hash>.jpg").
        Returns:
            str or None: the name of the link that already points to this
                blob, None when the folder has none.
        """
        for name, linkedBlob in links.items():
            if linkedBlob == blobName:
                return name
        return None

    @staticmethod
    def linkNameKeeper(oldName, newName):
        """Which of the two links to one blob stays (17.18).

        The shorter name stays (it is the original one, without the
        " (1)" / "-copy" suffix of a file manager: "PC301622.JPG" wins
        over "Copy (1) PC301622.JPG"), with the same length the
        alphabetically first one wins, so the choice is always the same.

        Args:
            oldName (str): the name of the link that is already there.
            newName (str): the name of the second link.
        Returns:
            str: the name to keep.
        """
        first, second = str(oldName), str(newName)
        if first == second:
            return first
        return min(first, second, key=lambda name: (len(name), name))

    def _dropDuplicateLink(s, album, links, previous, blobName, entryName,
                           relPath, absPath):
        """Keeps one link per blob in a folder while scanning (17.18).

        Args:
            album (Album): the album being scanned.
            links (dict): the links of that folder so far: name -> blob.
            previous (str): the name of the link that already points to
                this blob.
            blobName (str): the blob file name.
            entryName (str): the name of the second link.
            relPath (str): the path of the folder for the message.
            absPath (str): the absolute path of the folder.
        Returns:
            tuple: (keeper name, loser name) - the link that stays and
                the link that was removed from the disk.
        """
        keeper = Albums.linkNameKeeper(previous, entryName)
        loser = entryName if keeper == previous else previous
        links.pop(loser, None)
        links[keeper] = blobName
        try:
            Album.Link(album, loser, blobName).remove()
        except (PhotoError, OSError):
            pass
        return keeper, loser

    def _createSymlink(s, album, linkName, blobName, warnings=None):
        """Creates the symlink of an album.

        Args:
            album (Album): the album whose directory gets the link.
            linkName (str): the link name.
            blobName (str): the blob name.
            warnings (list): the list to report the problems to
        Returns:
            bool: True or False: the answer of the check "create symlink"
        """
        # 27.x: the symlink work is the Album.Link's own business
        return Album.Link(album, linkName, blobName).create(warnings)

    def _replaceSymlink(s, album, linkName, blobName, warnings=None):
        """Creates or replaces the symlink of an album (22.4.1).

        Args:
            album (Album): the album whose directory gets the link.
            linkName (str): the link name.
            blobName (str): the blob name.
            warnings (list): the list to report the problems to
        Returns:
            bool: True or False: the answer of the check "replace symlink"
        """
        return Album.Link(album, linkName, blobName).replace(warnings)

    def _linkObject(s, album, linkName):
        """Returns the link object.

        Args:
            album (Album): the album (one directory of storage/albums)
            linkName (str): the link name.
        Returns:
            AlbumLink or None: the link object
        """
        # 27.x: the Album.Link object of a link of an album
        blobName = album.links.get(linkName)
        if not blobName:
            return None
        return Album.Link(album, linkName, blobName)

    def _keepHash(s, kind, hash):
        """Returns the keep hash.

        Args:
            kind (str): the kind of media: "photo", "video" or None for both
            hash (str): the sha256 hash of the blob content (64 hex digits)
        """
        # 22.11: blobs referenced even by broken symlinks are not
        # treated as orphans and are never removed
        keep = getattr(s, '_keepHashes', None)
        if keep is None:
            keep = {'photo': set(), 'video': set()}
            s._keepHashes = keep
        if kind in keep:
            keep[kind].add(hash)


    def _scanDir(s, currentAbs, parentNewRel, progress, warnings, albums):
        """Walks the albums directory and builds the Album objects.

        One directory of storage/albums is one Album: its metadata.json is
        read by Album.Folder (readMeta), its directory is renamed to the
        slug of its title when the name on the disk differs (6.1), the
        media files are imported into the blob storage and the links are
        checked. The finished Album objects are put into the map given by
        the caller.

        Args:
            currentAbs (str): the full path of the directory being scanned.
            parentNewRel (str): the slug path of the parent album (None
                for the top level of the storage).
            progress (StatusProgress): the progress of the running task:
                it reports the steps and stops the task on cancel.
            warnings (list): the list to report the problems to.
            albums (dict): the map slug path -> Album to fill in.
        """
        isRoot = parentNewRel is None
        if isRoot:
            parentNewRel = ''
        # 4.5.4: the metadata of the album is read and its directory is
        # renamed before the content is walked, so the warnings show the
        # final path; both are the work of Album.Folder (readMeta/rename)
        meta = None
        album = None
        # 6.1: the title of the album is the human name; the directory
        # itself is always a latin slug of it
        title = os.path.basename(currentAbs)
        if not isRoot:
            dirName = os.path.basename(currentAbs)
            relGuess = ("%s/%s" % (parentNewRel, dirName) if parentNewRel
                        else dirName)
            album = Album(s, relGuess, None)
            meta = album.folder.readMeta()
            if meta is not None and meta.get('name') is not None:
                title = str(meta.get('name'))
            title = title.strip() or dirName
            # a manual folder copied into albums/ may have no
            # metadata.json yet: it is renamed too, and the raw
            # directory name becomes the title in the metadata below
            desired = Albums.titleToDirName(title)
            if desired != dirName:
                # the album's own directory is not taken: otherwise a
                # slug with a -2 suffix would move to -3 on every run
                newDirName = s.uniqueDirName(os.path.dirname(currentAbs),
                                             title, excludeDirName=dirName)
                newAbs = "%s/%s" % (os.path.dirname(currentAbs),
                                    newDirName)
                try:
                    album.folder.rename(newAbs)
                    currentAbs = newAbs
                    s.migration['renames'] = (
                        s.migration.get('renames', 0) + 1)
                except AlbumError as e:
                    Albums.warn(warnings, "не удалось переименовать папку "
                                "%s в %s: %s" % (dirName, newDirName, e),
                                "%s" % currentAbs)
        newDirName = os.path.basename(currentAbs)
        if isRoot:
            newRel = ''
            relPath = '/'
        else:
            newRel = ("%s/%s" % (parentNewRel, newDirName)
                      if parentNewRel else newDirName)
            relPath = newRel
            album.setPath(newRel)
        state = getattr(s, '_scanState', None)
        if progress:
            if state:
                state['folders'] += 1
                progress.setMessage(
                    "Папки %d из %d · файлы %d из %d · /%s" % (
                        state['folders'], state['foldersTotal'],
                        state['entries'], state['entriesTotal'],
                        relPath))
            else:
                progress.setMessage("Сканирование /%s" % relPath)
        try:
            entries = sorted(os.scandir(currentAbs), key=lambda e: e.name)
        except OSError as e:
            Albums.warn(warnings, "не удалось прочитать папку /%s: %s" % (
                relPath, e), currentAbs)
            return
        links = {}
        subdirs = []
        for entry in entries:
            entryName = entry.name
            if entryName == 'metadata.json':
                continue
            path = "%s/%s" % (currentAbs, entryName)
            if entryName.startswith('metadata.json.conflict'):
                Albums.warn(warnings,
                            "конфликт метаданных папки /%s: %s "
                            "(требуется ручное решение)" % (
                                relPath, entryName), path)
                continue
            if entry.is_symlink():
                target = s._linkTargetBlobName(currentAbs, path)
                if target is None:
                    try:
                        rawTarget = os.readlink(path)
                    except OSError:
                        rawTarget = ''
                    Albums.warn(warnings,
                                "симлинк %s в папке /%s повреждён: "
                                "цель «%s» не является файлом блоба" % (
                                    entryName, relPath, rawTarget), path)
                    continue
                blobName = target['blobName']
                hash = blobName.split('.')[0]
                s._keepHash(target['kind'], hash)
                exists = s.blobs.exists(hash, kind=target['kind'])
                if target['place'] == 'ok':
                    if not exists:
                        Albums.warn(warnings,
                                    "симлинк %s в папке /%s: файл блоба "
                                    "%s отсутствует, ожидает "
                                    "синхронизации" % (
                                        entryName, relPath, blobName),
                                    path)
                elif exists:
                    # 4.5.3: the link points to an old place (blob/ or a
                    # directory of a wrong level) - relink it to the blob
                    if s._replaceSymlink(album, entryName, blobName,
                                         warnings):
                        s.migration['refs'] = (
                            s.migration.get('refs', 0) + 1)
                else:
                    Albums.warn(warnings,
                                "симлинк %s в папке /%s повреждён: файл "
                                "блоба %s не найден" % (
                                    entryName, relPath, blobName), path)
                    continue
                # 17.18: one blob - one link per folder
                previous = Albums.linkNameIn(links, blobName)
                if previous is None:
                    links[entryName] = blobName
                else:
                    keeper, loser = s._dropDuplicateLink(
                        album, links, previous, blobName, entryName,
                        relPath, currentAbs)
                    Albums.warn(warnings,
                                "дубликат ссылки в папке /%s: «%s» и «%s» "
                                "ведут на один блоб, оставлена «%s»" % (
                                    relPath, previous, entryName, keeper),
                                "%s/%s" % (currentAbs, loser))
            elif entry.is_dir(follow_symlinks=False):
                subdirs.append(entryName)
            elif entry.is_file(follow_symlinks=False):
                if s.blobs.isMediaFile(path):
                    if progress:
                        if state:
                            progress.setMessage(
                                "Импорт %s · файлы %d из %d" % (
                                    entryName, state['entries'],
                                    state['entriesTotal']))
                        else:
                            progress.setMessage("Импорт %s" % entryName)
                    result = s.blobs.importFile(
                        path, origName=entryName,
                        warnCb=lambda text, warnPath=None: Albums.warn(
                            warnings, text, warnPath or path),
                        checkLimit=True)
                    if result:
                        hash, blobName = result
                        # 17.18: a folder holds one link per blob; a
                        # second file with the same content is not a
                        # second photo in the folder
                        previous = Albums.linkNameIn(links, blobName)
                        if previous is None:
                            linkName = Albums.uniqueLinkName(entryName,
                                                             links)
                            if s._createSymlink(album, linkName, blobName,
                                                warnings):
                                links[linkName] = blobName
                        else:
                            keeper = Albums.linkNameKeeper(previous,
                                                           entryName)
                            if keeper == entryName:
                                # the clean name wins: link it again
                                s._dropDuplicateLink(
                                    album, links, previous, blobName,
                                    entryName, relPath, currentAbs)
                                if s._createSymlink(album, entryName,
                                                    blobName, warnings):
                                    links[entryName] = blobName
                            Albums.warn(warnings,
                                        "дубликат файла в папке /%s: «%s» "
                                        "совпадает по содержимому с «%s» "
                                        "(тот же блоб); лишняя копия "
                                        "удалена" % (relPath, entryName,
                                                     previous),
                                        "%s/%s" % (currentAbs, entryName))
                    else:
                        Albums.warn(warnings,
                                    "не удалось импортировать файл %s "
                                    "в папке /%s" % (entryName, relPath),
                                    path)
                elif not entryName.startswith('.'):
                    Albums.warn(warnings,
                                "файл %s в папке /%s не является фото "
                                "или видео" % (entryName, relPath), path)
            if progress:
                progress.step()
                if state:
                    state['entries'] += 1

        if isRoot:
            for sub in subdirs:
                s._scanDir("%s/%s" % (currentAbs, sub), '', progress,
                           warnings, albums)
            return

        needMeta = False
        if meta is None:
            # a manual folder got minimal metadata: the title is the name
            # of the directory it had on disk (6.1)
            meta = {'name': title, 'description': '', 'tags': [],
                    'shareToken': None, 'shareExpired': None,
                    'shareSubfolders': True}
            needMeta = True
        album.loadMeta(meta)
        if needMeta:
            try:
                album.folder.writeMeta({
                    'name': meta.get('name', newDirName),
                    'description': meta.get('description', ''),
                    'tags': Albums.normalizeTags(meta.get('tags', [])),
                    'shareToken': meta.get('shareToken'),
                    'shareExpired': meta.get('shareExpired'),
                    'shareSubfolders': meta.get('shareSubfolders', True),
                    'createdBy': meta.get('createdBy'),
                    'privacy': meta.get('privacy', 'public')})
            except Exception as e:
                Albums.warn(warnings,
                            "не удалось записать metadata.json в /%s: %s" % (
                                relPath, e),
                            "%s/metadata.json" % currentAbs)
        album.links = Album.Links(album, links)
        albums[newRel] = album
        # 17.21: the album becomes visible to the readers (the public
        # pages of the share links) at once, not only after the whole
        # scan: at the start of the server the map is empty until the
        # scan ends. The parent is always registered before its
        # subfolders, so the path of the album is already there
        with s.lock:
            s.albums[newRel] = album
        # the folder itself was already counted as an entry of its parent
        for sub in subdirs:
            s._scanDir("%s/%s" % (currentAbs, sub), newRel, progress,
                       warnings, albums)

    def treeFilePath(s):
        """The path of the snapshot of the links (storage/tree.json).

        Returns:
            str: "<storage>/tree.json".
        """
        return "%s/tree.json" % s.storageDir()

    def treeLoad(s):
        """Reads the snapshot of the links from tree.json.

        A broken or foreign file is reported to the log and moved aside
        (".broken.<time>"), so it never stops the work.

        Returns:
            dict or None: {'version', 'generated', 'folders'}; None
                when tree.json is absent or broken.
        """
        path = s.treeFilePath()
        if not os.path.isfile(path):
            return None
        try:
            data = json.loads(fileGetContent(path))
        except (FileError, json.JSONDecodeError, ValueError) as e:
            s.log.err("tree.json is broken: %s" % e)
            try:
                os.replace(path, "%s.broken.%d" % (path, now()))
            except OSError:
                pass
            return None
        if (not isinstance(data, dict) or
                not isinstance(data.get('folders'), dict)):
            s.log.err("tree.json has wrong format")
            return None
        return data

    def treeData(s):
        """The links of all albums as they were saved in tree.json.

        Returns:
            dict: slug path -> list of {'name': link name, 'blob': blob
                file name}; an empty dict when tree.json is absent or
                broken.
        """
        data = s.treeLoad()
        if not data:
            return {}
        return data.get('folders', {})

    def treeSnapshot(s):
        """The links of all albums of the storage right now.

        Returns:
            dict: slug path -> list of {'name': link name, 'blob': blob
                file name}, sorted by link names.
        """
        rows = {}
        for path, folder in list(s.albums.items()):
            rows[path] = [{'name': linkName, 'blob': folder.links[linkName]}
                          for linkName in sorted(folder.links.keys())]
        return rows

    def treeReset(s):
        """Forgets the in-memory copy of tree.json (before rebuilding it)."""
        with s._treeLock:
            s._tree = s.treeLoad()

    def saveTree(s):
        """Writes tree.json when the links of the albums changed.

        The snapshot is a derivative of the albums: it is used to bring
        back lost symlinks (restoreLinks) and is never a source of truth.

        Returns:
            bool: True when the file was rewritten.
        """
        # 21.5: the links of the albums changed - the picker list cache
        # is stale
        s._briefCache = {}
        rows = s.treeSnapshot()
        with s._treeLock:
            tree = s._tree or {}
            if (rows == tree.get('folders') and
                    tree.get('version') == Albums.TREE_VERSION):
                return False
            s._tree = {'version': Albums.TREE_VERSION,
                       'generated': now(),
                       'folders': rows}
            path = s.treeFilePath()
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmpName = "%s.tmp" % path
            filePutContent(tmpName, json.dumps(s._tree, indent=4,
                                               ensure_ascii=False))
            os.replace(tmpName, path)
            return True

    # ----- folder operations -----

    def createAlbum(s, parentPath, title, description='', tags=None,
                    createdBy=None):
        """Creates a new album inside a parent album.

        The display title is given by the user ("Отпуск 2024"); the name
        of the album on the disk is its latin slug (name(), "otpusk-2024"),
        made unique in that parent. The directory itself and its
        metadata.json are created by Album.Folder (create()/writeMeta()).

        Args:
            parentPath (str): the slug path of the parent album ("" for
                the storage root).
            title (str): the display name of the new album (Russian).
            description (str): what is inside the new album.
            tags (list or str): the tags of the new album.
            createdBy (int or None): the id of the user of the record.
        Returns:
            Album: the new album.
        Raises:
            AlbumError: the title is empty or the directory cannot be
                created.
        """
        parentPath = s.normalizePath(parentPath)
        title = str(title or '').strip()
        if not title:
            raise AlbumError("album title cannot be empty")
        with s.lock:
            parentAbs = s.dirPath()
            if parentPath:
                parentAbs = s.albumByPath(parentPath).absPath()
            dirName = s.uniqueDirName(parentAbs, title)
            path = "%s/%s" % (parentPath, dirName) if parentPath else dirName
            meta = {'name': title,
                    'description': str(description or '').strip(),
                    'tags': Albums.normalizeTags(tags),
                    'shareToken': None,
                    'shareExpired': None,
                    'shareSubfolders': True,
                    'createdBy': createdBy,
                    'privacy': 'public'}
            album = Album(s, path, meta)
            album.folder.create()
            album.saveMeta()
            s.albums[path] = album
            s.linkTree()
            s.saveTree()
            return album

    def createDateAlbum(s, parentPath='', createdBy=None):
        """Creates the date folder.

        Args:
            parentPath (str): the slug path of the parent album ("" for the
                              storage root)
            createdBy (int or None): the id of the user of the record
        Returns:
            Album: the create date folder
        """
        parentPath = s.normalizePath(parentPath)
        with s.lock:
            title = s.uniqueTitle(Albums.defaultTitle(), parentPath)
            return s.createAlbum(parentPath, title, createdBy=createdBy)

    def albumCanDelete(s, path):
        """Whether the album may be deleted (it is empty).

        Args:
            path (str): the slug path of the album.
        Returns:
            bool: True when the album has no links and no subalbums.
        """
        return s.albumByPath(path).canDelete()

    def updateAlbum(s, path, title=None, description=None, tags=None,
                    parentPath=None, privacy=None):
        """Renames an album, edits its fields or moves it to another parent.

        When the display title changes, the latin slug of the album (its
        name and the name of the directory on the disk) follows the
        title: the directory is renamed by Album.Folder (rename()), all
        the subalbums and the links are repathed. The move to another
        parent is the same operation with parentPath.

        Args:
            path (str): the slug path of the album ("bunkery/granit").
            title (str or None): the new display name; None keeps the
                current title.
            description (str or None): the new description; None keeps
                the current one.
            tags (list or str or None): the new tags; None keeps the
                current ones.
            parentPath (str or None): the slug path of the new parent
                album ("" is the storage root); None keeps the parent.
            privacy (str or None): the new privacy level: "public",
                "private" or "superPrivate"; None keeps the current one.
        Returns:
            Album: the same album after the change (its path may differ).
        Raises:
            AlbumError: the title is empty, the album is moved into
                itself or its own subalbum, or the directory cannot be
                moved.
        """
        with s.lock:
            folder = s.albumByPath(path)
            oldPath = folder.path()
            oldParent = folder.parentPath()
            oldAbs = folder.absPath()
            newTitle = (folder.title() if title is None
                        else str(title).strip())
            if not newTitle:
                raise AlbumError("album title cannot be empty")
            if description is not None:
                folder.setDescription(str(description).strip())
            if tags is not None:
                folder.setTags(tags)
            if privacy is not None:
                folder.setPrivacy(privacy)
            if parentPath is None:
                targetParent = oldParent
            else:
                targetParent = s.normalizePath(parentPath)
            if targetParent:
                if (targetParent == oldPath or
                        targetParent.startswith(oldPath + '/')):
                    raise AlbumError("can't move an album into "
                                     "itself or its own subalbum")
                targetParentAlbum = s.albumByPath(targetParent)
                targetParentAbs = targetParentAlbum.absPath()
            else:
                targetParentAbs = s.dirPath()
            parentChanged = targetParent != oldParent
            if (not parentChanged and
                    Albums.titleToDirName(newTitle) == folder.name()):
                newAbs = oldAbs
            else:
                exclude = folder.name() if not parentChanged else None
                dirName = s.uniqueDirName(targetParentAbs, newTitle,
                                          excludeDirName=exclude)
                newAbs = "%s/%s" % (targetParentAbs, dirName)
                if newAbs != oldAbs:
                    folder.folder.rename(newAbs)
                    # blob links are relative: when the nesting level
                    # changes their target shifts - create them again
                    s._relinkTree(newAbs)
            folder.setTitle(newTitle)
            dirName = os.path.basename(newAbs)
            newPath = ("%s/%s" % (targetParent, dirName) if targetParent
                       else dirName)
            if newPath != oldPath:
                s.repathSubtree(oldPath, newPath)
            folder.saveMeta()
            s.linkTree()
            s.saveTree()
            return folder

    def _relinkTree(s, folderAbs):
        """Returns the relink tree.

        Args:
            folderAbs (str): the full path of the album directory on the disk
        Returns:
            int: the relink tree
        """
        # 4.3.4: relink the folder and all its subfolders to their
        # blobs (after the folder was moved to another level)
        fixed = 0
        for root, dirs, files in os.walk(folderAbs):
            for name in files + dirs:
                path = "%s/%s" % (root, name)
                if not os.path.islink(path):
                    continue
                try:
                    target = os.readlink(path)
                except OSError:
                    continue
                blobName = os.path.basename(os.path.normpath(target))
                if not Albums.Blobs.BLOB_RE.match(blobName):
                    continue
                kind = s.blobs.kindOfBlob(blobName)
                if not s.blobs.exists(blobName.split('.')[0],
                                      kind=kind):
                    continue
                if s._replaceSymlink(s.albumAtAbs(root), name, blobName):
                    fixed += 1
        if fixed:
            s.log.info("relinked %d symlinks in %s" % (fixed, folderAbs))
        return fixed


    def deleteAlbum(s, path):
        """Deletes the folder.

        Args:
            path (str): the slug path of an album ("bunkery/granit"), "" for
                        the storage root
        """
        with s.lock:
            folder = s.albumByPath(path)
            prefix = folder.path()
            for rowPath in list(s.albums.keys()):
                if rowPath == prefix or rowPath.startswith(prefix + '/'):
                    s.albums.pop(rowPath, None)
            s.linkTree()
            folder.folder.removeTree()
            s.saveTree()

    def uploadMedia(s, path, origName, readChunk, contentLength=0,
                    mime='', createdBy=None):
        """Puts one media file into an album (Album.uploadMedia).

        Args:
            path (str): the slug path of the album.
            origName (str): the link name the user wants.
            readChunk (callable): reads the next chunk of the body;
                readChunk(size) returns bytes, b'' at the end.
            contentLength (int): the size of the file in bytes (0 when
                unknown).
            mime (str): the content type declared by the client ("" when
                unknown).
            createdBy (int or None): the id of the user who uploads.
        Returns:
            dict: the tile row of the new link plus 'link' and
                'duplicate'.
        """
        return s.albumByPath(path).uploadMedia(origName, readChunk,
                                                contentLength, mime,
                                                createdBy)

    def uploadPhoto(s, path, origName, body, mime='', createdBy=None):
        """Puts one photo into an album (Album.uploadPhoto).

        Args:
            path (str): the slug path of the album.
            origName (str): the link name the user wants.
            body (bytes): the whole content of the photo.
            mime (str): the content type declared by the client ("" when
                unknown).
            createdBy (int or None): the id of the user who uploads.
        Returns:
            dict: the tile row of the link (an upload of a blob the
                album already has returns the row of the existing link).
        """
        return s.albumByPath(path).uploadPhoto(origName, body, mime,
                                                createdBy)

    def linkMedia(s, path, hash, origName, createdBy=None):
        """Links an existing blob to an album (Album.linkBlob, 13.4.4).

        Args:
            path (str): the slug path of the album.
            hash (str): the sha256 hash of the file content.
            origName (str): the name of the link the user wants.
            createdBy (int or None): the id of the user who links it.
        Returns:
            dict: the tile row of the new link plus 'link' and
                'duplicate'.
        """
        return s.albumByPath(path).linkBlob(hash, origName, createdBy)

    def linkDateMedia(s, parentPath, hash, origName, createdBy=None,
                      albumName=None):
        """Links an existing blob inside a NEW folder (13.4.4).

        The folder is made the same way as the folder of an upload
        (uploadDateMedia): its name is the name typed by the user or the
        date and the time; the file body is not sent again.

        Args:
            parentPath (str): the slug path of the parent album ("" for
                the storage root).
            hash (str): the sha256 hash of the file content.
            origName (str): the name of the link the user wants.
            createdBy (int or None): the id of the user who links it.
            albumName (str or None): the name of the new folder; None or
                empty makes the folder with today's date and time.
        Returns:
            dict: the photo row, the folder brief and the path.
        """
        parentPath = s.normalizePath(parentPath)
        linkNameOrig = Albums.cleanLinkName(origName or 'media')
        value = Album.Blob.Hash.parse(str(hash or '').strip().lower())
        if value is None:
            raise BlobHashError("not a blob hash: %s" % hash)
        with s.lock:
            if parentPath:
                s.albumByPath(parentPath)
            blobName = s.blobs.blobNameByHash(str(value))
            if not blobName:
                raise BlobNotFound("blob %s is not in the storage" % value)
            kind = s.blobs.kindOfBlob(blobName)
            title = s.uniqueTitle(s.uploadAlbumTitle(albumName),
                                  parentPath)
            folder = s.createAlbum(parentPath, title,
                                   createdBy=createdBy)
            # 17.18: one blob - one link per folder
            linkName = folder.linkForBlob(blobName)
            if linkName is None:
                linkName = Albums.uniqueLinkName(linkNameOrig, folder.links)
                if not s._createSymlink(folder, linkName, blobName):
                    raise PhotoError("can't create link %s" % linkName)
                folder.links[linkName] = blobName
            s.saveTree()
            s.saveLinkMap()
            s.blobs.recalcMetadataFile(kind)
            row = s.photoDict(folder, linkName)
            row['duplicate'] = True
            row['link'] = row['name']
            return {'photo': row, 'media': row,
                    'folder': s.albumBrief(folder),
                    'path': folder.path()}

    def userLogin(s, userId):
        """The login of a user by its number (17.17, 13.4.4).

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

    def uploadDateMedia(s, parentPath, origName, readChunk,
                        contentLength=0, mime='', createdBy=None,
                        albumName=None):
        """Returns the upload date media.

        Args:
            parentPath (str): the slug path of the parent album ("" for the
                              storage root)
            origName (str): the orig name.
            readChunk (callable): the read chunk.
            contentLength (int): the content length.
            mime (str): the content type ("image/jpeg"); "" to sniff it from
                        the content
            createdBy (int or None): the id of the user of the record
            albumName (str or None): the name of the new folder; None or
                empty makes the folder with today's date and time
        Returns:
            dict: the upload date media
        """
        # D1: the date folder is created only after a successful import
        parentPath = s.normalizePath(parentPath)
        linkNameOrig = Albums.cleanLinkName(origName or 'media')
        # 22.12: the file is received without the common lock (see
            # uploadMedia)
        if parentPath:
            s.albumByPath(parentPath)
        result = s.blobs.importStream(readChunk, contentLength,
                                      linkNameOrig, mime, createdBy)
        blobName = result['blobName']
        with s.lock:
            title = s.uniqueTitle(s.uploadAlbumTitle(albumName),
                                  parentPath)
            folder = s.createAlbum(parentPath, title,
                                    createdBy=createdBy)
            # 17.18: one blob - one link per folder
            linkName = folder.linkForBlob(blobName)
            if linkName is None:
                linkName = Albums.uniqueLinkName(linkNameOrig, folder.links)
                if not s._createSymlink(folder, linkName, blobName):
                    raise PhotoError("can't create link %s" % linkName)
                folder.links[linkName] = blobName
            s.saveTree()
            s.saveLinkMap()
            s.blobs.recalcMetadataFile(result['kind'])
            row = s.photoDict(folder, linkName)
            row['duplicate'] = bool(result['duplicate'])
            row['link'] = row['name']
            return {'photo': row, 'media': row,
                    'folder': s.albumBrief(folder),
                    'path': folder.path()}

    def uploadAlbumTitle(s, albumName):
        """The title of the folder for an upload (7.4).

        Args:
            albumName (str or None): the name typed by the user in the
                upload window; None or blank means the folder with the
                date and the time.
        Returns:
            str: the title of the new folder.
        """
        name = str(albumName or '').strip()
        if name:
            return name
        return Albums.defaultTitle()

    def uploadDatePhoto(s, parentPath, origName, body, mime='',
                        createdBy=None, albumName=None):
        """Returns the upload date photo.

        Args:
            parentPath (str): the slug path of the parent album ("" for the
                              storage root)
            origName (str): the orig name.
            body (bytes): the whole content of the small file
            mime (str): the content type ("image/jpeg"); "" to sniff it from
                        the content
            createdBy (int or None): the id of the user of the record
            albumName (str or None): the name of the new folder; None or
                empty makes the folder with today's date and time
        Returns:
            dict: the upload date photo
        """
        # D1: the date folder is created only after a successful import
        # of the first file, so a failed upload leaves no empty folder.
        parentPath = s.normalizePath(parentPath)
        linkNameOrig = Albums.cleanLinkName(origName or 'photo')
        with s.lock:
            if parentPath:
                s.albumByPath(parentPath)
            hash, blobName, meta = s.blobs.importBytes(
                linkNameOrig, body, mime, createdBy=createdBy)
            title = s.uniqueTitle(s.uploadAlbumTitle(albumName),
                                  parentPath)
            folder = s.createAlbum(parentPath, title,
                                    createdBy=createdBy)
            # 17.18: one blob - one link per folder
            linkName = folder.linkForBlob(blobName)
            if linkName is None:
                linkName = Albums.uniqueLinkName(linkNameOrig, folder.links)
                if not s._createSymlink(folder, linkName, blobName):
                    raise PhotoError("can't create link %s" % linkName)
                folder.links[linkName] = blobName
            s.saveTree()
            return {'photo': s.photoDict(folder, linkName),
                    'folder': s.albumBrief(folder),
                    'path': folder.path()}

    def _removeLinkFile(s, album, linkName):
        """Removes the link file.

        Args:
            album (Album): the album (one directory of storage/albums)
            linkName (str): the link name.
        """
        # 22.4.2 / 27.x: the symlink file is the business of Album.Link
        blobName = album.links.get(linkName) or ''
        Album.Link(album, linkName, blobName).remove()
        album.links.pop(linkName, None)

    def deleteLink(s, path, linkName):
        """Removes one link of the album (Album.removeLink).

        Only the symlink is deleted; the blob and its metadata stay
        until the actualization.

        Args:
            path (str): the slug path of the album.
            linkName (str): the name of the link inside the album.
        Raises:
            PhotoNotFound: the album has no link with that name.
        """
        s.albumByPath(path).removeLink(linkName)

    def copyPhotos(s, srcPath, targetPath, linkNames):
        """Copies the links of one album into another (Album.copyLinksTo).

        Args:
            srcPath (str): the slug path of the album to copy from.
            targetPath (str): the slug path of the album to copy into.
            linkNames (list): the names of the links to copy.
        Returns:
            dict: 'links' (the new names), 'copied', 'moved',
                'skipped', 'sourcePath', 'targetPath', 'sourceEmpty'.
        """
        return s.albumByPath(srcPath).copyLinksTo(targetPath, linkNames)

    def movePhotos(s, srcPath, targetPath, linkNames):
        """Moves the links of one album into another (Album.moveLinksTo).

        Args:
            srcPath (str): the slug path of the album to move from.
            targetPath (str): the slug path of the album to move into.
            linkNames (list): the names of the links to move.
        Returns:
            dict: 'links' (the new names), 'moved', 'copied',
                'skipped', 'sourcePath', 'targetPath', 'sourceEmpty'.
        """
        return s.albumByPath(srcPath).moveLinksTo(targetPath, linkNames)

    def updatePhotoMeta(s, hash, description=None, tags=None, origName=None,
                        privacy=None):
        """Updates the photo meta.

        Args:
            hash (str): the sha256 hash of the blob content (64 hex digits)
            description (str or None): the description text; None keeps the
                                       current one
            tags (list or str): the tags (a list or a line with commas); None
                                keeps the current ones
            origName (str): the orig name.
            privacy (str or None): the privacy level: "public", "private" or
                                   "superPrivate"; None keeps the current one
        Returns:
            AlbumMeta: the metadata of the blob after the change
        """
        hash = str(hash)
        if not Albums.Blobs.HASH_RE.match(hash):
            raise PhotoNotFound("photo %s is not found" % hash)
        with s.lock:
            if not s.blobs.exists(hash):
                raise PhotoNotFound("photo %s is not found" % hash)
            return s.blobs.updateMeta(hash, description=description,
                                      tags=tags, origName=origName,
                                      privacy=privacy)

    ROTATE_STEPS = {'cw': 1, 'ccw': -1}

    def rotatePhoto(s, hash, direction='cw'):
        """Turns a photo blob by 90 degrees and relinks every folder (11.23).

        The card of the photo has two buttons with arrows (clockwise and
        counter-clockwise): the owner's photos are often stored on
        their side. The pixels of the file change, so the blob changes:
        the turned picture is written as a new blob with its own sha256
        name, every link of every album that pointed at the old blob is
        moved onto the new one, the old blob and its thumbnails are
        removed. Steps:

        1. the picture is brought to its upright look first (the EXIF
           orientation is applied), then turned - otherwise a photo
           with an orientation tag would turn twice;
        2. a JPEG is written with quality 100 and without the
           orientation tag (the pixels are upright now); the rest of
           the metadata of the file (date, camera, GPS) stays; PNG and
           WebP keep their format;
        3. the metadata of the blob (description, tags, privacy,
           author, the exif block) moves onto the new blob with the new
           size and the swapped width and height;
        4. the old blob, its metadata and its thumbnails are removed.

        Args:
            hash (str): the sha256 hash of the blob content (64 hex
                digits).
            direction (str): "cw" to turn clockwise, "ccw" to turn
                counter-clockwise.
        Returns:
            dict: the hash and the blob name of the turned blob and its
                metadata.
        Raises:
            PhotoNotFound: the blob is not a photo of the storage.
            PhotoError: the picture cannot be turned (no Pillow, the
                format is not supported, the file is not an image).
        """
        hash = str(hash or '')
        if not AlbumsBlobs.HASH_RE.match(hash):
            raise PhotoNotFound("photo %s is not found" % hash)
        step = Albums.ROTATE_STEPS.get(str(direction or 'cw').lower())
        if step is None:
            raise PhotoError("unknown rotation direction: %s" %
                             str(direction))
        with s.lock:
            blobName = s.blobs.blobNameByHash(hash, kind='photo')
            if not blobName or s.blobs.kindOfBlob(blobName) != 'photo':
                raise PhotoNotFound("photo %s is not found" % hash)
            ext = os.path.splitext(blobName)[1].lstrip('.').lower()
            oldPath = s.blobs.blobPath(blobName, kind='photo')
            try:
                with open(oldPath, 'rb') as f:
                    body = f.read()
            except OSError as e:
                raise PhotoError("can't read the photo: %s" % e)
            newBody, width, height = Albums.turnImage(body, ext, step)
            newHash = hashlib.sha256(newBody).hexdigest()
            newBlobName = "%s.%s" % (newHash, ext)
            target = s.blobs.blobPath(newBlobName, kind='photo')
            os.makedirs(os.path.dirname(target), exist_ok=True)
            tmpName = "%s.tmp.%d_%d" % (target, os.getpid(),
                                        threading.get_ident())
            with open(tmpName, 'wb') as f:
                f.write(newBody)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmpName, target)
            # 11.23: the metadata of the new blob is written before the
            # links move: a crash in between leaves a ready blob with its
            # metadata and the links still on the old one
            meta = dict(s.blobs.meta(hash, kind='photo') or {})
            exif = meta.get('exif')
            if isinstance(exif, dict):
                exif = dict(exif)
                exif.pop('orientation', None)
                meta['exif'] = exif
            meta['size'] = len(newBody)
            meta['width'] = width
            meta['height'] = height
            meta['mime'] = s.blobs.mimeByExt(ext)
            meta['rotatedFrom'] = hash
            meta['rotatedAt'] = now()
            s.blobs.saveMeta(newHash, meta, kind='photo')
            with s.blobs.lock:
                physical = s.blobs.physicalFor('photo')
                physical[newHash] = newBlobName
            # 11.23: every link of every folder moves onto the new blob
            moved = 0
            for album in list(s.albums.values()):
                for linkName in list(album.links.keys()):
                    if (album.links.get(linkName) or '') != blobName:
                        continue
                    if not s._replaceSymlink(album, linkName,
                                             newBlobName):
                        continue
                    album.links[linkName] = newBlobName
                    moved += 1
            with s.blobs.lock:
                s.blobs.physicalFor('photo').pop(hash, None)
            # the old blob, its metadata and its thumbnails go away: the
            # cache of the new one is built when it is asked for
            for path in (oldPath, s.blobs.metaPath(hash, 'photo'),
                         s.blobs.thumbPath(hash),
                         s.blobs.previewPath(hash)):
                try:
                    if os.path.isfile(path):
                        os.remove(path)
                except OSError as e:
                    s.log.err("can't remove %s: %s" % (path, e))
            s.blobs.metaCacheClear()
            s._snapshots.clear()
            s._briefCache.clear()
            s.linkTree()
            s.saveTree()
            s.saveLinkMap()
        s.log.info("photo %s turned %s: %s -> %s (%d links)" % (
            hash[:12], step > 0 and 'cw' or 'ccw', hash[:12],
            newHash[:12], moved))
        return {'hash': newHash, 'blob': newBlobName, 'meta': meta,
                'links': moved}

    @staticmethod
    def turnImage(body, ext, step=1):
        """Turns the picture of a photo file by 90 degrees (11.23).

        Args:
            body (bytes): the content of the photo file.
            ext (str): the file extension in lower case ("jpg", "png",
                "webp").
            step (int): 1 for clockwise, -1 for counter-clockwise.
        Returns:
            tuple: (bytes of the new file, int width, int height).
        Raises:
            PhotoError: Pillow is missing, the format is not supported or
                the file cannot be read as an image.
        """
        try:
            from PIL import Image, ImageOps
        except Exception:
            raise PhotoError("can't turn the photo: Pillow is not "
                             "installed")
        try:
            with Image.open(io.BytesIO(body)) as src:
                # 11.23: the upright look first, then the turn: a photo
                # with an orientation tag must not be turned twice
                img = ImageOps.exif_transpose(src)
                img.load()
                method = (getattr(Image, 'Transpose', Image).ROTATE_270
                          if step > 0 else
                          getattr(Image, 'Transpose', Image).ROTATE_90)
                out = img.transpose(method)
                buf = io.BytesIO()
                exif = out.info.get('exif')
                if ext in ('jpg', 'jpeg'):
                    # 11.23: the owner's rule - quality 100, the pixels
                    # are upright so the orientation tag is not needed
                    kwargs = {'quality': 100, 'subsampling': 0}
                    if exif:
                        kwargs['exif'] = exif
                    if out.mode not in ('RGB', 'L'):
                        out = out.convert('RGB')
                    out.save(buf, 'JPEG', **kwargs)
                elif ext == 'png':
                    if out.mode not in ('RGB', 'RGBA', 'L', 'LA', 'P'):
                        out = out.convert('RGBA')
                    out.save(buf, 'PNG')
                elif ext in ('webp', 'bmp', 'tiff', 'tif'):
                    if out.mode not in ('RGB', 'RGBA', 'L'):
                        out = out.convert('RGB')
                    fmt = {'webp': 'WEBP', 'bmp': 'BMP',
                           'tiff': 'TIFF', 'tif': 'TIFF'}[ext]
                    kwargs = ({'quality': 100} if fmt == 'WEBP' else {})
                    out.save(buf, fmt, **kwargs)
                else:
                    raise PhotoError(
                        "can't turn a photo of this type: %s" % ext)
                width, height = out.size
        except PhotoError:
            raise
        except Exception as e:
            raise PhotoError("can't turn the photo: %s" % e)
        return buf.getvalue(), width, height

    def setPhotosTags(s, hashes, tags):
        """Sets the photos tags.

        Args:
            hashes (list): the hashes.
            tags (list or str): the tags (a list or a line with commas); None
                                keeps the current ones
        Returns:
            list: the photos tags after the change
        """
        with s.lock:
            result = []
            for hash in (hashes or []):
                hash = str(hash)
                if (not Albums.Blobs.HASH_RE.match(hash) or
                        not s.blobs.exists(hash)):
                    continue
                result.append(s.blobs.updateMeta(hash, tags=tags))
            return result

    def mediaInfo(s, hash, access=None):
        """Returns the media info.

        Args:
            hash (str): the sha256 hash of the blob content (64 hex digits)
            access (AlbumsAccess): the visibility and permission rules of the
                                   user
        Returns:
            dict: the metadata of one media file: common fields plus the exif
                  or video block
        """
        # 5.11: the whole metadata of one media file: the "exif" block
        # of a photo or the "video" block of a video
        access = s.accessFor(access)
        kind = s.blobs.kindOfBlob(s.blobs.blobNameByHash(hash) or '')
        blobName = s.blobs.blobNameByHash(hash, kind=kind) or ''
        meta = s.blobs.meta(hash, kind=kind)
        if kind == 'photo' and (not meta.get('width') or
                                 not meta.get('height')):
            meta = s.blobs.fillPhotoSize(hash, meta, kind=kind)
        ext = os.path.splitext(blobName)[1].lstrip('.')
        infoKey = s.blobs.metaKey(kind)
        block = meta.get(infoKey)
        return {'hash': hash,
                'kind': kind,
                'name': meta.get('origName') or blobName,
                'origName': meta.get('origName') or blobName,
                'description': meta.get('description', ''),
                'tags': meta.get('tags', []),
                'size': meta.get('size', 0),
                'mime': meta.get('mime') or s.blobs.mimeByExt(ext),
                'width': meta.get('width'),
                'height': meta.get('height'),
                'added': meta.get('added'),
                'privacy': meta.get('privacy', 'public'),
                'folders': [item['displayPath'] for item in
                            s.photoFolders(hash, access)],
                infoKey: block if isinstance(block, dict) else {}}


    def linksOfBlob(s, hash):
        """Returns the links of blob.

        Args:
            hash (str): the sha256 hash of the blob content (64 hex digits)
        Returns:
            list: the links of all albums that point at the blob
        """
        # 27.x: the links of all albums that point at this blob:
        # [{'path': album path, 'linkName': link name}]
        hash = str(hash)
        rows = []
        for folder in list(s.albums.values()):
            for linkName, blobName in folder.links.items():
                if Album.Blob.Name(blobName).hash() == hash:
                    rows.append({'path': folder.path(),
                                 'linkName': linkName})
        rows.sort(key=lambda row: (row['path'], row['linkName']))
        return rows

    def deepPhotos(s, album, access=None, offset=0, limit=0):
        """The photos of an album and its subfolders for the viewer (11.24).

        The rows of the "view all" mode: the same rows as the tiles of
        the folder page (minus the fields the tile does not read), the
        albums of the subtree one after another, the photos of each
        album by the shooting date. Every row remembers its folder.

        Args:
            album (Album): the album the mode was started from.
            access (AlbumsAccess or None): the visibility rules of the
                user; None means full access.
            offset (int): how many rows to skip (0 for the first
                portion).
            limit (int): how many rows to return; 0 means all rows.
        Returns:
            dict: {'photos': [rows], 'total': N}.
        """
        access = s.accessFor(access)
        links = album.deepPhotoLinks(access)
        offset = max(int(offset or 0), 0)
        limit = int(limit or 0)
        page = links[offset:offset + limit] if limit else links[offset:]
        rows = []
        for item, linkName in page:
            row = item.presenter().photoDict(linkName, compact=True,
                                             access=access)
            # 11.24: the viewer of the mode shows where the photo is from
            row['folderPath'] = item.path()
            row['folderName'] = item.title()
            rows.append(row)
        return {'photos': rows, 'total': len(links)}

    def deepMedia(s, album, access=None, offset=0, limit=0):
        """Groups of folders with their photos and videos for the "view all"
        page (11.25).

        The page shows every folder of the subtree in turn: the path of
        the folder, its photos and then its videos. The rows are the same
        as the tiles of the folder page (minus the fields the tile does
        not read); the order of the walk is Album.deepMediaLinks: the
        album itself first, then the subfolders by their names, and
        inside a folder the photos by the shooting date, then the videos
        by their date. A portion may cut a folder in the middle: the
        client joins the rows of the same folder path together.

        Args:
            album (Album): the album the page was opened on.
            access (AlbumsAccess or None): the visibility rules of the
                user; None means full access.
            offset (int): how many media rows to skip (0 for the first
                portion).
            limit (int): how many rows to return; 0 means all rows.
        Returns:
            dict: {"groups": [group rows], "total": N, "offset": offset}.
        """
        access = s.accessFor(access)
        links = album.deepMediaLinks(access)
        offset = max(int(offset or 0), 0)
        limit = int(limit or 0)
        page = links[offset:offset + limit] if limit else links[offset:]
        totals = {}
        counts = {'photos': 0, 'videos': 0}
        for item, kind, linkName in links:
            row = totals.setdefault(item.path(), {'photos': 0, 'videos': 0})
            row[kind + 's'] += 1
            counts[kind + 's'] += 1
        groups = []
        byPath = {}
        for item, kind, linkName in page:
            path = item.path()
            group = byPath.get(path)
            if group is None:
                group = s.deepMediaGroupRow(item, totals.get(path) or {})
                byPath[path] = group
                groups.append(group)
            row = item.presenter().photoDict(linkName, compact=True,
                                             access=access)
            row['folderPath'] = path
            row['folderName'] = item.title()
            group[kind + 's'].append(row)
        return {'groups': groups, 'total': len(links), 'offset': offset,
                'photosTotal': counts['photos'],
                'videosTotal': counts['videos']}

    def deepMediaGroupRow(s, album, totals):
        """The header row of one folder of the "view all" page (11.25).

        The path of the folder (the crumbs the page turns into links), its
        name and the counts of its photos and videos in the whole walk.

        Args:
            album (Album): the album of the group.
            totals (dict): {"photos": int, "videos": int} of the folder.
        Returns:
            dict: the group row with empty "photos" and "videos" lists.
        """
        return {'path': album.path(),
                'name': album.title(),
                'dirName': album.dirName(),
                'displayPath': s.displayPath(album.path()),
                'breadcrumbs': album.breadcrumbs(),
                'photosTotal': int((totals or {}).get('photos') or 0),
                'videosTotal': int((totals or {}).get('videos') or 0),
                'photos': [],
                'videos': []}

    def deepVideos(s, album, access=None, offset=0, limit=0):
        """The videos of an album and its subfolders for the viewer (11.25).

        The rows of the viewer of the "view all" page: the same rows as
        the video tiles of the folder page, the folders of the subtree
        one after another, the videos of each folder by their date. Every
        row remembers its folder.

        Args:
            album (Album): the album the mode was started from.
            access (AlbumsAccess or None): the visibility rules of the
                user; None means full access.
            offset (int): how many rows to skip (0 for the first
                portion).
            limit (int): how many rows to return; 0 means all rows.
        Returns:
            dict: {"videos": [rows], "total": N}.
        """
        access = s.accessFor(access)
        links = album.deepVideoLinks(access)
        offset = max(int(offset or 0), 0)
        limit = int(limit or 0)
        page = links[offset:offset + limit] if limit else links[offset:]
        rows = []
        for item, linkName in page:
            row = item.presenter().photoDict(linkName, compact=True,
                                             access=access)
            row['folderPath'] = item.path()
            row['folderName'] = item.title()
            rows.append(row)
        return {'videos': rows, 'total': len(links)}

    def photoFolders(s, hash, access=None):
        """Returns the photo folders.

        Args:
            hash (str): the sha256 hash of the blob content (64 hex digits)
            access (AlbumsAccess): the visibility and permission rules of the
                                   user
        Returns:
            list: the albums the photo is in (display paths)
        """
        access = s.accessFor(access)
        hash = str(hash)
        rows = []
        with s.lock:
            for folder in s.albums.values():
                for linkName, blobName in folder.links.items():
                    if blobName.split('.')[0] == hash:
                        if (access.visible(folder) and
                                access.photoVisible(folder, linkName)):
                            rows.append({'path': folder.path(),
                                         'name': folder.title(),
                                         'displayPath':
                                             s.displayPath(folder.path()),
                                         'linkName': linkName,
                                         # 11.10: the path as a chain of
                                         # links for the panel of the viewer
                                         'breadcrumbs':
                                             folder.breadcrumbs()})
                        break
            for row in rows:
                row['displayPath'] = s.displayPath(row['path'])
        rows.sort(key=lambda r: r['displayPath'].lower())
        return rows


    # ----- public dicts, search, share -----

    def deleteWarningFile(s, path):
        """Deletes a bad file the actualization warned about (17.10).

        The status page shows the full path of a file the actualization
        complained about (a file that is not a photo or a video, a broken
        link, a conflict of metadata.json) with a copy button and a red
        cross: the cross deletes that file. Only a file inside albums/ is
        deleted: the blobs, the archives and the cache belong to the
        program. The warning about the file is dropped from the list at
        once, so the status page shows the new state without a full
        actualization.

        Args:
            path (str): the absolute path of the file, the same string
                the warning carries.
        Returns:
            dict: path (the deleted file), text (the text of its warning)
                and removed (how many warnings were dropped).
        Raises:
            AlbumError: the path is outside the albums directory, it is
                not a file there or it is the metadata.json of a folder.
        """
        root = os.path.realpath(s.dirPath())
        target = os.path.abspath(str(path or ''))
        real = os.path.realpath(target)
        if not target or not real.startswith(root + os.sep):
            raise AlbumError("файл вне хранилища альбомов: %s" % path)
        if os.path.basename(target) == 'metadata.json':
            raise AlbumError("metadata.json папки не удаляется отсюда")
        if not os.path.lexists(target):
            raise AlbumError("файла нет: %s" % path)
        if os.path.isdir(target) and not os.path.islink(target):
            raise AlbumError("это папка, а не файл: %s" % path)
        text = ''
        with s.lock:
            for warning in list(s.warnings):
                if (getattr(warning, 'path', '') or '') == target:
                    text = str(warning)
                    break
            try:
                os.remove(target)
            except OSError as e:
                raise AlbumError("не удалось удалить %s: %s" % (path, e))
            removed = 0
            left = []
            for warning in s.warnings:
                if (getattr(warning, 'path', '') or '') == target:
                    removed += 1
                    continue
                left.append(warning)
            s.warnings = left
        s.log.info("warning file deleted: %s" % target)
        return {'path': target, 'text': text, 'removed': removed}

    def photoDict(s, album, linkName, compact=False, access=None):
        """Returns the photo dict (the row of one media tile).

        Args:
            album (Album): the album (one directory of storage/albums)
            linkName (str): the link name.
            compact (bool): True for the short row of a list (todo5 2.2).
            access (AlbumsAccess or None): the visibility and permission
                rules of the user; when it is given the row carries
                canDelete and canEdit.
        Returns:
            dict: the JSON row of one media tile
        """
        return album.presenter().photoDict(linkName, compact, access)

    def albumVideoSize(s, album, access=None):
        """The total size of the videos of the album and its subalbums.

        Args:
            album (Album): the album to measure.
            access (AlbumsAccess or None): the visibility rules; None
                means full access.
        Returns:
            int: the size in bytes of the visible videos.
        """
        return album.videoSize(access)

    def albumBrief(s, album, access=None):
        """Returns the album brief.

        Args:
            album (Album): the album (one directory of storage/albums)
            access (AlbumsAccess): the visibility and permission rules of the
                                   user
        Returns:
            dict: the short JSON row of the album
        """
        return album.presenter().albumBrief(access)

    def albumDict(s, album, photos=True, access=None, offset=0, limit=0):
        """Returns the album dict (one portion of its media rows).

        Args:
            album (Album): the album (one directory of storage/albums)
            photos (bool): True to include the rows of photos and videos
            access (AlbumsAccess): the visibility and permission rules of the
                                   user
            offset (int): how many rows of each list to skip.
            limit (int): how many rows of each list to return; 0 means
                all rows.
        Returns:
            dict: the JSON of the album page
        """
        return album.presenter().albumDict(photos, access, offset, limit)

    def rootDict(s, access=None):
        """The JSON of the storage root (the "All folders" page).

        Args:
            access (AlbumsAccess or None): the visibility rules; None
                means full access.
        Returns:
            dict: the root row with its top level albums and the
                permissions of the user.
        """
        access = s.accessFor(access)
        children = [folder for folder in s.rootAlbums()
                    if access.visible(folder)]
        canCreate = access.canCreate('')
        return {'path': '', 'parentPath': None, 'dirName': '',
                'name': 'Все папки', 'displayPath': '/',
                'description': '', 'tags': [],
                'privacy': 'public', 'createdBy': None,
                'shareToken': None, 'shareExpired': None,
                'shareSubfolders': True,
                'shareActive': False,
                # 12.3: the root has no crumb of its own, otherwise the
                # address line showed "Albums / /"
                'breadcrumbs': [],
                'photoCount': 0, 'videoCount': 0, 'mediaCount': 0,
                'videoSize': 0,
                'childCount': len(children),
                'cover': None,
                'folders': [s.albumBrief(child, access)
                            for child in children],
                'photos': [], 'videos': [], 'media': [],
                'photosTotal': 0, 'videosTotal': 0, 'mediaTotal': 0,
                'offset': 0, 'limit': 0,
                'archives': s.archives().list(access),
                'hiddenContent': False, 'hiddenPhotos': 0,
                'hiddenFolders': 0,
                'canModify': False, 'canCreate': canCreate,
                'canUpload': canCreate,
                'isAdmin': access.isAdmin(),
                'readOnly': access.readOnly()}

    LIST_TTL = 2.0

    def albumsList(s, access=None):
        """The flat list of the albums for the pickers (21.5).

        Every row is a short albumBrief (the fields the folder picker and
        the user page read; the «Сведения» fields are not needed there).
        The answer is cached for LIST_TTL seconds per access: the list
        walked all links of all albums and took ~0.4 s on a 3000 photo
        storage, while the pickers ask for it on every open. The cache is
        dropped on saveTree/saveLinkMap (an album or its links changed).

        Args:
            access (AlbumsAccess): the visibility and permission rules of the
                                   user
        Returns:
            list: the folders list, sorted by the display path.
        """
        access = s.accessFor(access)
        key = s._snapshotKey('albumsList', access)
        moment = time.time()
        with s.lock:
            cached = s._briefCache.get(key)
            if cached is not None and moment - cached[0] < Albums.LIST_TTL:
                return list(cached[1])
        with s.lock:
            folders = list(s.albums.values())
        rows = []
        for folder in folders:
            if not access.visible(folder):
                continue
            brief = s.albumBrief(folder, access)
            rows.append({name: brief.get(name) for name in
                         Albums.LIST_FIELDS})
        rows.sort(key=lambda r: (r.get('displayPath') or '').lower())
        with s.lock:
            s._briefCache[key] = (moment, rows)
        return list(rows)

    def tagIndex(s, access=None):
        """The existing tags with how often they are used (15.5, 11.3).

        The list is built from the tags of the albums (metadata.json)
        and of the media (the metadata of the blobs): it is what the
        interface offers for the choice and the autocompletion, so a
        new tag is typed in the same words as the existing ones.

        Args:
            access (AlbumsAccess): the visibility and permission rules
                of the user; None means full access.
        Returns:
            list: rows {'name': the tag as it is stored (the first
                spelling), 'key': the comparison text, 'count': how
                many albums and media carry it}, sorted by the key.
        """
        access = s.accessFor(access)
        rows = {}

        def addTag(tag):
            key = Album.Tags.key(tag)
            if not key:
                return
            row = rows.get(key)
            if row is None:
                rows[key] = {'name': str(tag).strip(), 'key': key,
                             'count': 1}
            else:
                row['count'] += 1

        with s.lock:
            folders = list(s.albums.values())
        for folder in folders:
            if access.visible(folder):
                for tag in folder.tags():
                    addTag(tag)
            if not access.folderVisible(folder):
                continue
            for linkName, blobName in list(folder.links.items()):
                if not access.photoVisible(folder, linkName):
                    continue
                kind = s.blobs.kindOfBlob(blobName)
                hash = str(blobName).split('.')[0]
                for tag in (s.blobs.meta(hash, kind=kind).get('tags') or []):
                    addTag(tag)
        return sorted(rows.values(), key=lambda r: r['key'])

    def search(s, query='', limit=200, offset=0, access=None, tag=None):
        """Searches the object.

        Args:
            query (str): the text to look for
            limit (int): how many rows to return at most
            offset (int): how many rows to skip from the start
            access (AlbumsAccess): the visibility and permission rules of the
                                   user
            tag (str): show only the objects with that tag (15.5); a
                       query that starts with "#" is the same thing
        Returns:
            dict: the rows of the found albums and media with the totals
        """
        # 11.1: simple case-insensitive substring search over the whole
        # query, without splitting into words; hidden objects are excluded.
        # 15.5: a tag narrows the result to the objects that carry it
        # (case-insensitive, "ё" is "е"); the query "#тег" is a tag too.
        access = s.accessFor(access)
        query = str(query or '').strip()
        tag = str(tag or '').strip()
        if not tag and query.startswith('#'):
            tag = query[1:].strip()
            query = ''
        tagKey = Album.Tags.key(tag)
        needle = query.lower()

        def matches(words):
            if not needle:
                return True
            for word in words:
                if needle in str(word).lower():
                    return True
            return False

        def hasTag(tags):
            if not tagKey:
                return True
            for item in (tags or []):
                if Album.Tags.key(item) == tagKey:
                    return True
            return False

        with s.lock:
            folders = list(s.albums.values())

        folderRows = []
        for folder in folders:
            if not access.visible(folder):
                continue
            words = [folder.title(), folder.description()]
            words.extend(folder.tags())
            words.extend(s.displayPath(folder.path()).split('/'))
            if matches(words) and hasTag(folder.tags()):
                folderRows.append(s.albumBrief(folder, access))
        folderRows.sort(key=lambda r: r['displayPath'].lower())
        foldersTotal = len(folderRows)

        photoRows = []
        videoRows = []
        with s.lock:
            for folder in folders:
                if not access.folderVisible(folder):
                    continue
                for linkName in sorted(folder.links.keys()):
                    if not access.photoVisible(folder, linkName):
                        continue
                    row = s.photoDict(folder, linkName)
                    words = [linkName, row.get('origName', ''),
                             row.get('description', '')]
                    words.extend(row.get('tags', []))
                    if not matches(words) or not hasTag(row.get('tags', [])):
                        continue
                    row['folderPath'] = folder.path()
                    row['folderName'] = folder.title()
                    row['folderDisplayPath'] = s.displayPath(folder.path())
                    if row['kind'] == 'video':
                        videoRows.append(row)
                    else:
                        photoRows.append(row)
        sorter = (lambda r: (r.get('folderDisplayPath', '').lower(),
                             r['name']))
        photoRows.sort(key=sorter)
        videoRows.sort(key=sorter)
        photosTotal = len(photoRows)
        videosTotal = len(videoRows)
        mediaRows = photoRows + videoRows

        return {'folders': folderRows[offset:offset + limit],
                'photos': photoRows[offset:offset + limit],
                'videos': videoRows[offset:offset + limit],
                'media': mediaRows[offset:offset + limit],
                'foldersTotal': foldersTotal,
                'photosTotal': photosTotal,
                'videosTotal': videosTotal,
                'total': foldersTotal + photosTotal + videosTotal,
                'tag': tag,
                'query': query}

    def shareEnable(s, path, subfolders=True, userId=None):
        """Opens a public link to the album (Album.share).

        Args:
            path (str): the slug path of the album.
            subfolders (bool): show the subalbums of the album too.
            userId (int or None): the id of the user who opened the link.
        Returns:
            str: the 32 hex digits of the new share token.
        """
        return s.albumByPath(path).share(subfolders, userId)

    def shareDisable(s, path):
        """Closes the public link of the album (Album.unshare).

        Args:
            path (str): the slug path of the album.
        Returns:
            str or None: the old share token, None when the album was
                not shared.
        """
        return s.albumByPath(path).unshare()

    def sharesList(s, access=None):
        """Returns the shares list.

        Args:
            access (AlbumsAccess): the visibility and permission rules of the
                                   user
        Returns:
            list: the shares list
        """
        # 13.4: all folders with an active share. The administrator sees
        # every share, a user - the shares he created (D8)
        access = s.accessFor(access)
        userId = access.userId()
        isAdmin = access.isAdmin()
        if not s._snapshotLock():
            cached = s._snapshotCached('shares', access)
            return cached if cached is not None else []
        try:
            folders = list(s.albums.values())
        finally:
            s.lock.release()
        rows = []
        for folder in folders:
            token = folder.shareToken()
            if not token:
                continue
            if not s.shareActive(folder):
                continue
            author = folder.shareCreatedBy()
            if not isAdmin and author != userId:
                continue
            expired = folder.shareExpired()
            rows.append({
                'path': folder.path(),
                'name': folder.title(),
                'displayPath': s.displayPath(folder.path()),
                # 13.4: the address of the shared album as clickable
                # breadcrumbs (the same links as in the album tree)
                'breadcrumbs': folder.breadcrumbs(),
                'token': token,
                'link': '/s/%s' % token,
                'shareEnabled': True,
                'shareSubfolders': folder.shareSubfolders(),
                'shareMode': ('с подпапками' if folder.shareSubfolders()
                              else 'только папка'),
                'shareCreated': folder.shareCreated(),
                'shareCreatedBy': author,
                'shareCreatedByLogin': s._loginById(author),
                'shareExpired': expired,
                'shareRemaining': (None if not expired
                                   else max(expired - now(), 0)),
                'canClose': bool(isAdmin or author == userId)})
        rows.sort(key=lambda row: row['shareCreated'] or 0, reverse=True)
        s._snapshotStore('shares', rows, access)
        return rows

    def _loginById(s, userId):
        """Logs in: by id.

        Args:
            userId (int or None): the id of the user
        Returns:
            str: the login by id
        """
        if userId is None:
            return ''
        users = getattr(s.pa, 'users', None)
        if users is None:
            return ''
        try:
            user = users.userById(userId)
        except Exception:
            return ''
        if user is None:
            return ''
        try:
            return user.login()
        except Exception:
            return ''

    def subtreeAlbums(s, path):
        """The album and all its subalbums (Album.subtree).

        Args:
            path (str): the slug path of the album.
        Returns:
            list: Album objects of the subtree, empty when the album is
                not found.
        """
        path = s.normalizePath(path)
        folder = s.albums.get(path)
        if folder is None:
            return []
        return folder.subtree()

    def albumHasForeignMedia(s, path, userId):
        """Whether the album has media uploaded by another user.

        Args:
            path (str): the slug path of the album.
            userId (int or None): the id of the user who asks.
        Returns:
            bool: True when a blob of the subtree belongs to another
                user (20.1.1: such an album cannot be shared by a user).
        """
        return s.albumByPath(path).hasForeignMedia(userId)

    def albumByShareToken(s, token):
        """Returns the folder by share token.

        Args:
            token (str or None): the share token (32 hex digits), None when the
                                 album is not shared
        Returns:
            Album: the album the share token points at
        """
        # 21.1.4: the token is compared in constant time
        token = str(token or '')
        with s.lock:
            for folder in s.albums.values():
                stored = folder.shareToken()
                if (stored and len(stored) == len(token) and
                        hmac.compare_digest(stored, token)):
                    if not s.shareActive(folder):
                        raise FolderNotFound("share link is expired")
                    if folder.privacy() == 'superPrivate':
                        raise FolderNotFound(
                            "folder can't be shared")
                    return folder
        raise FolderNotFound("folder with share token is not found")

    # ----- public share view (12.2, 12.3) -----

    def shareCanSeePrivacy(s, root, privacy):
        """Shares the can see privacy.

        Args:
            root (Album): the root album of the walk
            privacy (str or None): the privacy level: "public", "private" or
                                   "superPrivate"; None keeps the current one
        Returns:
            bool: True or False: the answer of the check "share can see
                  privacy"
        """
        # superPrivate is never shown in a share link; private objects are
        # shown only when the shared root folder is private itself (12.3)
        privacy = privacy or 'public'
        if privacy == 'superPrivate':
            return False
        if privacy == 'private':
            return root.privacy() == 'private'
        return True

    def shareAlbumVisible(s, root, album):
        """Shares the album visible.

        Args:
            root (Album): the root album of the walk
            album (Album): the album (one directory of storage/albums)
        Returns:
            bool: True or False: the answer of the check "share album visible"
        """
        rootPath = root.path()
        path = album.path()
        if path != rootPath and not path.startswith(rootPath + '/'):
            return False
        if not root.shareSubfolders() and path != rootPath:
            # 20.3.3: subfolders are not visible in the share link
            return False
        rel = path[len(rootPath):].lstrip('/')
        parts = rel.split('/') if rel else []
        current = rootPath
        for part in parts:
            current = "%s/%s" % (current, part) if current else part
            row = s.albums.get(current)
            if row is None:
                return False
            if not s.shareCanSeePrivacy(root, row.privacy()):
                return False
        return True

    def sharePhotoVisible(s, root, album, linkName):
        """Shares the photo visible.

        Args:
            root (Album): the root album of the walk
            album (Album): the album (one directory of storage/albums)
            linkName (str): the link name.
        Returns:
            bool: True or False: the answer of the check "share photo visible"
        """
        blobName = album.links.get(linkName)
        if not blobName:
            return False
        if not s.shareAlbumVisible(root, album):
            return False
        meta = s.blobs.meta(blobName.split('.')[0])
        if not s.shareCanSeePrivacy(root, meta.get('privacy')):
            return False
        # 20.4.4 / D32: foreign media is never shown in the share link
        author = root.shareCreatedBy()
        owner = meta.get('createdBy')
        if author and owner is not None and owner != author:
            return False
        return True

    def shareVisible(s, root, album):
        """Shares the visible.

        Args:
            root (Album): the root album of the walk
            album (Album): the album (one directory of storage/albums)
        Returns:
            bool: True or False: the answer of the check "share visible"
        """
        # the same rule as 6.8, applied to what is shown in the share
        if not s.shareAlbumVisible(root, album):
            return False
        if not album.links and not s.childAlbums(album.path()):
            return True
        for linkName in album.links:
            if s.sharePhotoVisible(root, album, linkName):
                return True
        for child in s.childAlbums(album.path()):
            if s.shareVisible(root, child):
                return True
        return False

    def shareCover(s, root, album):
        """The cover of an album for the public share page (20.x).

        The cover is the first visible photo of the album or, when the
        album has no visible photo, the cover of its first visible
        subalbum. The url is a public one (/api/share/<token>/...): the
        share page opens without a session cookie, so a personal url
        (/api/media/...) would be answered with 401 outside the local
        network.

        Args:
            root (Album): the album the share token belongs to.
            album (Album): the album to take the cover of.
        Returns:
            str or None: the public url of the cover, None when there
                is no visible media in the subtree.
        """
        token = root.shareToken()
        if not token:
            return None
        for kind in ('photo', 'video'):
            for linkName in sorted(album.links.keys()):
                blobName = album.links.get(linkName) or ''
                if s.blobs.kindOfBlob(blobName) != kind:
                    continue
                if not s.sharePhotoVisible(root, album, linkName):
                    continue
                hash = blobName.split('.')[0]
                if kind == 'video':
                    return '/api/share/%s/poster/%s' % (token, hash)
                return '/api/share/%s/photo/%s?size=thumb' % (token, hash)
        for child in s.childAlbums(album.path()):
            if s.shareVisible(root, child):
                cover = s.shareCover(root, child)
                if cover:
                    return cover
        return None

    def shareAlbumBrief(s, root, album):
        """Shares the album brief.

        Args:
            root (Album): the root album of the walk
            album (Album): the album (one directory of storage/albums)
        Returns:
            dict: the public row of the album for the share page
        """
        children = [child for child in s.childAlbums(album.path())
                    if s.shareVisible(root, child)]
        photoCount = 0
        for linkName in album.links:
            if s.sharePhotoVisible(root, album, linkName):
                photoCount += 1
        videoCount = 0
        for linkName, blobName in album.links.items():
            if s.blobs.kindOfBlob(blobName) != 'video':
                continue
            if s.sharePhotoVisible(root, album, linkName):
                videoCount += 1
        return {'path': album.path(),
                'parentPath': album.parentPath(),
                'dirName': album.dirName(),
                'name': album.title(),
                'displayPath': s.displayPath(album.path()),
                'description': album.description(),
                'tags': album.tags(),
                'photoCount': photoCount,
                'videoCount': videoCount,
                'childCount': len(children),
                'cover': s.shareCover(root, album)}

    def shareMediaRow(s, root, folder, kind, linkName):
        """One media row of the public page of a share link (11.25).

        The personal row of the album with the public addresses of the
        share link (/api/share/<token>/photo/<hash>...): the share page
        opens without a session cookie, so a personal /api/media/...
        address would be answered with 401 outside the local network.
        A stranger does not need to know who uploaded the file: the author
        stays in the private API only.

        Args:
            root (Album): the album the share token belongs to.
            folder (Album): the album of the link.
            kind (str): "photo" or "video".
            linkName (str): the name of the link in the album.
        Returns:
            dict: the public row of the tile (photoDict compact).
        """
        token = root.shareToken()
        rootPath = root.path()
        folderPath = folder.path()
        rel = (folderPath[len(rootPath):].lstrip('/') if rootPath
               else folderPath)
        photoPath = urllib.parse.quote(rel, safe='')
        row = s.photoDict(folder, linkName, compact=True)
        row.pop('createdByLogin', None)
        hash = row['hash']
        suffix = ('?path=%s' % photoPath) if photoPath else ''
        sep = '&' if suffix else '?'
        row['url'] = '/api/share/%s/photo/%s%s' % (token, hash, suffix)
        if kind == 'video':
            if row.get('poster'):
                row['poster'] = ('/api/share/%s/poster/%s%s' % (
                    token, hash, suffix))
            row['thumb'] = row.get('poster')
            row['preview'] = row.get('poster')
        else:
            row['thumb'] = ('/api/share/%s/photo/%s%s%ssize=thumb'
                            % (token, hash, suffix, sep))
            row['preview'] = ('/api/share/%s/photo/%s%s%ssize=preview'
                              % (token, hash, suffix, sep))
        return row

    def shareCrumbs(s, root, folder):
        """The path of a folder of a share link from its shared root (11.25).

        Args:
            root (Album): the album the share token belongs to.
            folder (Album): an album inside the shared tree.
        Returns:
            list: dictionaries {"name": display name, "path": the slug
                path relative to the shared root} from the root down.
        """
        rootPath = root.path()
        path = folder.path()
        rel = (path[len(rootPath):].lstrip('/') if rootPath else path)
        crumbs = [{'name': root.title(), 'path': ''}]
        if rel:
            parts = rel.split('/')
            for i in range(len(parts)):
                sub = '/'.join(parts[:i + 1])
                row = s.albums.get("%s/%s" % (rootPath, sub)
                                   if rootPath else sub)
                crumbs.append({'name': row.title() if row else parts[i],
                               'path': sub})
        return crumbs

    def shareMediaLinks(s, root, album):
        """The visible photos and videos of a shared folder and its
        subfolders in the display order (11.25).

        The same walk as Album.deepMediaLinks, limited by the rules of the
        share link: only what the link may show (shareAlbumVisible,
        sharePhotoVisible), the subfolders only when the link is made
        "with subfolders". Inside a folder the photos go first (by date),
        then the videos (by date).

        Args:
            root (Album): the album the share token belongs to.
            album (Album): the shared folder the walk starts from.
        Returns:
            list: tuples (Album, "photo" or "video", linkName).
        """
        rows = []
        withSubfolders = bool(root.shareSubfolders())

        def walk(folder, depth):
            if depth > 0 and not withSubfolders:
                return
            if not s.shareAlbumVisible(root, folder):
                return
            byKind = {'photo': [], 'video': []}
            for linkName in sorted(folder.links.keys()):
                if not s.sharePhotoVisible(root, folder, linkName):
                    continue
                kind = s.blobs.kindOfBlob(folder.links.get(linkName) or '')
                if kind in byKind:
                    byKind[kind].append(linkName)
            presenter = folder.presenter()
            for kind in ('photo', 'video'):
                for linkName in presenter.orderedLinks(byKind[kind]):
                    rows.append((folder, kind, linkName))
            for child in s.childAlbums(folder.path()):
                walk(child, depth + 1)

        walk(album, 0)
        return rows

    def shareDeepInfo(s, root, album):
        """How many photos and videos the subfolders of a share link keep
        and their cover (11.25).

        The light walk for the tile "Смотреть всё" of the share page: the
        subfolders are counted only when the link is made with subfolders.

        Args:
            root (Album): the album the share token belongs to.
            album (Album): the shared folder shown now.
        Returns:
            dict: {"photos": int, "videos": int, "cover": str or None}.
        """
        info = {'photos': 0, 'videos': 0, 'cover': None}
        if not root.shareSubfolders():
            return info
        for child in s.childAlbums(album.path()):
            if not s.shareVisible(root, child):
                continue
            for item, kind, linkName in s.shareMediaLinks(root, child):
                info[kind + 's'] += 1
            if info['cover'] is None:
                info['cover'] = s.shareCover(root, child)
        return info

    def shareDeepMedia(s, root, relPath='', offset=0, limit=0):
        """The groups of folders for the "view all" page of a share link
        (11.25).

        The same answer as Albums.deepMedia, limited by the rules of the
        share link and with the public addresses of the rows. The paths of
        the groups are relative to the shared root (the share page lives
        inside the shared folder).

        Args:
            root (Album): the album the share token belongs to.
            relPath (str): the slug path of the shared folder relative to
                the album of the token.
            offset (int): how many media rows to skip.
            limit (int): how many rows to return; 0 means all rows.
        Returns:
            dict: {"groups": [group rows], "total": N, "offset": offset,
                "path": relPath}.
        """
        rootPath = root.path()
        relPath = s.normalizePath(relPath)
        fullPath = ("%s/%s" % (rootPath, relPath)) if relPath else rootPath
        current = s.albumByPath(fullPath)
        if not s.shareAlbumVisible(root, current) or \
                not s.shareVisible(root, current):
            raise FolderNotFound("album is not found in share")
        links = s.shareMediaLinks(root, current)
        offset = max(int(offset or 0), 0)
        limit = int(limit or 0)
        page = links[offset:offset + limit] if limit else links[offset:]
        totals = {}
        counts = {'photos': 0, 'videos': 0}
        for item, kind, linkName in links:
            row = totals.setdefault(item.path(), {'photos': 0, 'videos': 0})
            row[kind + 's'] += 1
            counts[kind + 's'] += 1
        groups = []
        byPath = {}
        for item, kind, linkName in page:
            path = item.path()
            group = byPath.get(path)
            if group is None:
                folderRel = (path[len(rootPath):].lstrip('/')
                             if rootPath else path)
                group = {'path': folderRel,
                         'rel': folderRel,
                         'name': item.title(),
                         'dirName': item.dirName(),
                         'displayPath': s.displayPath(path),
                         'breadcrumbs': s.shareCrumbs(root, item),
                         'photosTotal': int((totals.get(path) or {})
                                            .get('photos') or 0),
                         'videosTotal': int((totals.get(path) or {})
                                            .get('videos') or 0),
                         'photos': [],
                         'videos': []}
                byPath[path] = group
                groups.append(group)
            row = s.shareMediaRow(root, item, kind, linkName)
            row['folderPath'] = path
            row['folderName'] = item.title()
            group[kind + 's'].append(row)
        return {'groups': groups, 'total': len(links), 'offset': offset,
                'path': relPath, 'photosTotal': counts['photos'],
                'videosTotal': counts['videos']}

    def shareDeepPhotos(s, root, relPath='', offset=0, limit=0):
        """The photos of a shared folder and its subfolders (11.25).

        The rows of the photo viewer of the "view all" page of a share
        link: the same rows as the photo tiles of the public page, the
        folders of the shared subtree one after another, the photos of
        each folder by their date. Every row remembers its folder.

        Args:
            root (Album): the album the share token belongs to.
            relPath (str): the slug path of the shared folder.
            offset (int): how many rows to skip.
            limit (int): how many rows to return; 0 means all rows.
        Returns:
            dict: {"photos": [rows], "total": N}.
        """
        rootPath = root.path()
        relPath = s.normalizePath(relPath)
        fullPath = ("%s/%s" % (rootPath, relPath)) if relPath else rootPath
        current = s.albumByPath(fullPath)
        if not s.shareAlbumVisible(root, current) or \
                not s.shareVisible(root, current):
            raise FolderNotFound("album is not found in share")
        links = [(item, linkName)
                 for item, kind, linkName in s.shareMediaLinks(root, current)
                 if kind == 'photo']
        offset = max(int(offset or 0), 0)
        limit = int(limit or 0)
        page = links[offset:offset + limit] if limit else links[offset:]
        rows = []
        for item, linkName in page:
            row = s.shareMediaRow(root, item, 'photo', linkName)
            row['folderPath'] = item.path()
            row['folderName'] = item.title()
            rows.append(row)
        return {'photos': rows, 'total': len(links)}

    def shareDeepVideos(s, root, relPath='', offset=0, limit=0):
        """The videos of a shared folder and its subfolders (11.25).

        The rows of the viewer of the "view all" page of a share link: the
        same rows as the video tiles of the public page, the folders of
        the shared subtree one after another, the videos of each folder by
        their date.

        Args:
            root (Album): the album the share token belongs to.
            relPath (str): the slug path of the shared folder.
            offset (int): how many rows to skip.
            limit (int): how many rows to return; 0 means all rows.
        Returns:
            dict: {"videos": [rows], "total": N}.
        """
        rootPath = root.path()
        relPath = s.normalizePath(relPath)
        fullPath = ("%s/%s" % (rootPath, relPath)) if relPath else rootPath
        current = s.albumByPath(fullPath)
        if not s.shareAlbumVisible(root, current) or \
                not s.shareVisible(root, current):
            raise FolderNotFound("album is not found in share")
        links = [(item, linkName)
                 for item, kind, linkName in s.shareMediaLinks(root, current)
                 if kind == 'video']
        offset = max(int(offset or 0), 0)
        limit = int(limit or 0)
        page = links[offset:offset + limit] if limit else links[offset:]
        rows = []
        for item, linkName in page:
            row = s.shareMediaRow(root, item, 'video', linkName)
            row['folderPath'] = item.path()
            row['folderName'] = item.title()
            rows.append(row)
        return {'videos': rows, 'total': len(links)}

    def publicAlbumDict(s, album, relPath='', offset=0, limit=0):
        """The public JSON of a shared album (one portion of its media).

        The public page is opened from phones too (21.2, todo5 2.4), so
        it gets the same portions of rows as /api/folder, the compact
        rows and the preview url of the viewer (the original photo is
        only the download link).

        Args:
            album (Album): the album (one directory of storage/albums)
            relPath (str): the slug path relative to the album directory
            offset (int): how many rows of each list to skip.
            limit (int): how many rows of each list to return; 0 means
                all rows.
        Returns:
            dict: the public album dict
        """
        root = album
        token = root.shareToken()
        relPath = s.normalizePath(relPath)
        rootPath = root.path()
        fullPath = "%s/%s" % (rootPath, relPath) if relPath else rootPath
        current = s.albumByPath(fullPath)
        if not s.shareAlbumVisible(root, current):
            raise FolderNotFound("album is not found in share")
        if not s.shareVisible(root, current):
            raise FolderNotFound("album is not found in share")

        photoLinks = []
        videoLinks = []
        for linkName in sorted(current.links.keys()):
            if not s.sharePhotoVisible(root, current, linkName):
                continue
            blobName = current.links.get(linkName) or ''
            if s.blobs.kindOfBlob(blobName) == 'video':
                videoLinks.append(linkName)
            else:
                photoLinks.append(linkName)
        # 11.18: the public page shows the same order as the album page:
        # by the shooting date of the file, the earliest first
        presenter = current.presenter()
        photoLinks = presenter.orderedLinks(photoLinks)
        videoLinks = presenter.orderedLinks(videoLinks)
        offset = max(int(offset or 0), 0)
        limit = int(limit or 0)
        photos = []
        videos = []
        for kind, linkNames, target in (
                ('photo', photoLinks, photos),
                ('video', videoLinks, videos)):
            for linkName in Album.Presenter.sliceRows(linkNames, offset,
                                                      limit):
                target.append(s.shareMediaRow(root, current, kind,
                                              linkName))

        breadcrumbs = [{'name': root.title(), 'path': ''}]
        if relPath:
            parts = relPath.split('/')
            for i in range(len(parts)):
                sub = '/'.join(parts[:i + 1])
                row = s.albums.get("%s/%s" % (rootPath, sub)
                                    if rootPath else sub)
                breadcrumbs.append({'name': row.title() if row else parts[i],
                                    'path': sub})

        parentRel = None
        if relPath:
            parentRel = relPath.rsplit('/', 1)[0] if '/' in relPath else ''
        folders = ([s.shareAlbumBrief(root, child)
                    for child in s.childAlbums(current.path())
                    if s.shareVisible(root, child)]
                   if root.shareSubfolders() else [])
        info = s.shareDeepInfo(root, current)
        return {'name': current.title(),
                'description': current.description(),
                'tags': current.tags(),
                'displayPath': s.displayPath(current.path()),
                'rootName': root.title(),
                'path': relPath,
                'parentPath': parentRel,
                'breadcrumbs': breadcrumbs,
                'photos': photos,
                'videos': videos,
                'photosTotal': len(photoLinks),
                'videosTotal': len(videoLinks),
                'mediaTotal': len(photoLinks) + len(videoLinks),
                'offset': offset,
                'limit': limit,
                'photoCount': len(photoLinks),
                'videoCount': len(videoLinks),
                'childCount': len(folders),
                'allPhotosCount': info['photos'],
                'allVideosCount': info['videos'],
                'allMediaCount': info['photos'] + info['videos'],
                'allCover': info['cover'],
                'shareSubfolders': root.shareSubfolders(),
                'folders': folders}

    # ----- restore links from tree.json -----

    def restoreLinks(s, progress=None):
        """Restores the links.

        Args:
            progress (StatusProgress): the progress of the running task: it
                                       reports the steps and stops the task on
                                       cancel
        Returns:
            dict: how many links were restored and the warnings
        """
        # Create missing symlinks from tree.json. Existing files and
        # links are never overwritten. Folder names are taken from
        # metadata.json during the following actualization.
        with s.lock:
            data = s.treeLoad()
            if not data:
                raise TreeError("tree.json is missing or corrupted")
            foldersData = data.get('folders', {})
            if not isinstance(foldersData, dict):
                raise TreeError("tree.json has an invalid format")
            warnings = []
            restored = 0
            if progress:
                progress.setTotal(len(foldersData))
            for path in sorted(foldersData.keys()):
                path = s.normalizePath(path)
                if not path:
                    continue
                if progress:
                    progress.setMessage("Восстановление /%s" % path)
                folderAbs = "%s/%s" % (s.dirPath(), path)
                album = s.albums.get(path)
                if album is None:
                    album = Album(s, path)
                try:
                    album.folder.ensure()
                except AlbumError as e:
                    Albums.warn(warnings, "can't create folder /%s: %s" % (
                        path, e), folderAbs)
                    continue
                rows = (foldersData[path]
                        if isinstance(foldersData[path], list) else [])
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    linkName = str(row.get('name', ''))
                    blobName = str(row.get('blob', ''))
                    blobRow = Albums.Blobs.BLOB_RE.match(blobName)
                    mediaExts = (Albums.Blobs.IMAGE_EXTS |
                                 Albums.Blobs.VIDEO_EXTS)
                    if (not linkName or '/' in linkName or '..' in linkName or
                            not blobRow or
                            blobRow.group(2) not in mediaExts):
                        Albums.warn(warnings,
                                    "пропущена неверная запись tree.json "
                                    "в /%s: %s -> %s" % (
                                        path, linkName, blobName),
                                    folderAbs)
                        continue
                    linkPath = "%s/%s" % (folderAbs, linkName)
                    if os.path.lexists(linkPath):
                        continue
                    # 17.18: the folder may already point at this blob
                    # under another name (the link on the disk, not the
                    # map in memory): a second symlink is not made
                    existing = Albums.linkNameIn(album.links or {},
                                                 blobName)
                    if (existing is not None and existing != linkName and
                            os.path.lexists("%s/%s" % (folderAbs,
                                                      existing))):
                        Albums.warn(warnings,
                                    "ссылка %s в папке /%s не восстановлена: "
                                    "папка уже ссылается на этот блоб как %s" % (
                                        linkName, path, existing), linkPath)
                        continue
                    # 27.x: the symlink file is the business of
                    # Album.Link
                    if Album.Link(s.albumAtAbs(folderAbs), linkName,
                                  blobName).create(warnings):
                        restored += 1
                if progress:
                    progress.step()
            if progress:
                progress.setMessage("Восстановлено ссылок: %d" % restored)
            s.actualize(progress)
            for warning in warnings:
                if warning not in s.warnings:
                    s.warnings.append(warning)
            return {'restored': restored, 'warnings': warnings}

    # ----- link index and tops (13.2) -----

    def saveLinkMap(s):
        """Saves the link map.
        Returns:
            None: None: the method changes the stored data or the files and
                  returns nothing
        """
        s._briefCache = {}
        return s.overview.saveLinkMap()

    def linkMap(s, rebuild=False):
        """Returns the link map.

        Args:
            rebuild (bool): True to build the map again from the albums
        Returns:
            dict: the map hash -> album paths (from linkmap.json)
        """
        return s.overview.linkMap(rebuild)

    def videosTop(s, limit=20, access=None):
        """Returns the videos top.

        Args:
            limit (int): how many rows to return at most
            access (AlbumsAccess): the visibility and permission rules of the
                                   user
        Returns:
            list: the largest videos of the storage
        """
        return s.overview.videosTop(limit, access)

    def heavyFolders(s, limit=10, access=None):
        """Returns the heavy folders.

        Args:
            limit (int): how many rows to return at most
            access (AlbumsAccess): the visibility and permission rules of the
                                   user
        Returns:
            list: the heavy folders
        """
        return s.overview.heavyFolders(limit, access)

    def _walkMedia(s, rootPath, curPath, kind, subfolders, access,
                   shareRoot, dirs):
        """Returns the walk media.

        Args:
            rootPath (str): the slug path of the shared album
            curPath (str): the slug path of the directory being walked
            kind (str): the kind of media: "photo", "video" or None for both
            subfolders (bool): True to include the subalbums of the album
            access (AlbumsAccess): the visibility and permission rules of the
                                   user
            shareRoot (Album): the album the public link points at
            dirs (list): the directories of the tree
        """
        folder = s.albums.get(curPath) if curPath else None
        if rootPath:
            rel = (curPath[len(rootPath) + 1:]
                   if len(curPath) > len(rootPath) else '')
        else:
            rel = curPath
        files = []
        if folder is not None:
            if shareRoot is not None:
                visible = s.shareAlbumVisible(shareRoot, folder)
            else:
                visible = access.visible(folder)
            if not visible:
                return
            for linkName in sorted(folder.links.keys()):
                blobName = folder.links[linkName]
                if s.blobs.kindOfBlob(blobName) != kind:
                    continue
                if shareRoot is not None:
                    if not s.sharePhotoVisible(shareRoot, folder,
                                               linkName):
                        continue
                elif not access.photoVisible(folder, linkName):
                    continue
                blobPath = s.blobs.blobPath(blobName, kind=kind)
                real = os.path.realpath(blobPath)
                blobDir = os.path.realpath(s.blobs.dirPath(kind))
                if not real.startswith(blobDir + os.sep):
                    # 21.2.2: only real blobs of the directory get in
                    continue
                try:
                    size = os.path.getsize(real)
                except OSError:
                    size = 0
                files.append({'name': linkName, 'path': real,
                              'size': size})
        dirs.append({'rel': rel, 'files': files})
        if not subfolders:
            return
        children = (s.childAlbums(curPath) if curPath
                    else s.rootAlbums())
        for child in children:
            s._walkMedia(rootPath, child.path(), kind, subfolders, access,
                         shareRoot, dirs)

    def mediaTree(s, kind, path, subfolders=True, access=None):
        """Returns the media tree.

        Args:
            kind (str): the kind of media: "photo", "video" or None for both
            path (str): the slug path of an album ("bunkery/granit"), "" for
                        the storage root
            subfolders (bool): True to include the subalbums of the album
            access (AlbumsAccess): the visibility and permission rules of the
                                   user
        Returns:
            dict: the tree of the directories and files to pack into the
                  archive
        """
        # 14.1/14.3: files of one kind to be packed into an archive
        access = s.accessFor(access)
        path = s.normalizePath(path)
        with s.lock:
            if path:
                folder = s.albumByPath(path)
                if not access.visible(folder):
                    raise FolderNotFound("folder '%s' is not found" % path)
                rootPath = folder.path()
                rootName = folder.dirName()
            else:
                rootPath = ''
                rootName = 'photo_album'
            dirs = []
            s._walkMedia(rootPath, rootPath, kind, subfolders, access,
                         None, dirs)
        return {'rootName': rootName, 'path': rootPath, 'dirs': dirs}

    def shareMediaTree(s, token, kind, relPath='', subfolders=True):
        """Shares the media tree.

        Args:
            token (str or None): the share token (32 hex digits), None when the
                                 album is not shared
            kind (str): the kind of media: "photo", "video" or None for both
            relPath (str): the slug path relative to the album directory
            subfolders (bool): True to include the subalbums of the album
        Returns:
            dict: the share media tree
        """
        # 20.5.2: archive sources of a public share link
        root = s.albumByShareToken(token)
        relPath = s.normalizePath(relPath)
        with s.lock:
            rootPath = root.path()
            fullPath = ("%s/%s" % (rootPath, relPath) if relPath
                        else rootPath)
            rootName = root.dirName()
            if relPath:
                folder = s.albums.get(fullPath)
                if (folder is None or
                        not s.shareAlbumVisible(root, folder)):
                    raise FolderNotFound("folder is not found in share")
                rootName = folder.dirName()
            if not root.shareSubfolders():
                subfolders = False
            dirs = []
            s._walkMedia(fullPath, fullPath, kind, subfolders, None, root,
                         dirs)
        return {'rootName': rootName, 'path': fullPath, 'dirs': dirs,
                'shareToken': token}

    # ----- deletion of a whole media file (13.2.4) -----

    def deleteMediaHash(s, hash, kind=None):
        """Deletes the media hash.

        Args:
            hash (str): the sha256 hash of the blob content (64 hex digits)
            kind (str): the kind of media: "photo", "video" or None for both
        Returns:
            Album.Blob.Hash: the delete media hash
        """
        # Full deletion: links first, then metadata and the blob (22.4.3)
        hash = str(hash)
        if not Albums.Blobs.HASH_RE.match(hash):
            raise PhotoNotFound("file %s is not found" % hash)
        with s.lock:
            if not s.blobs.exists(hash, kind=kind):
                raise PhotoNotFound("file %s is not found" % hash)
            removedLinks = 0
            for folder in s.albums.values():
                for linkName, blobName in list(folder.links.items()):
                    if blobName.split('.')[0] != hash:
                        continue
                    s._removeLinkFile(folder, linkName)
                    removedLinks += 1
            s.blobs.removeBlob(hash, kind=kind)
            s.blobs.recalcMetadataFile('photo')
            s.blobs.recalcMetadataFile('video')
            s.saveTree()
            s.saveLinkMap()
            return {'hash': hash, 'links': removedLinks,
                    'folders': s.linkMap().get(hash, [])}

    def deleteVideoBlobs(s, hashes, progress=None):
        """Deletes video blobs with every link that points at them (29.12).

        One pass over the albums for the whole list: the links are
        removed first, then the blobs with their metadata and derived
        caches, then the maps are saved once (deleteMediaHash does the
        same for one blob and rewrites the maps each time, which is
        slow for a list of hundreds of videos in a file with thousands
        of links).

        Args:
            hashes (list): the sha256 hashes of the video blobs to
                delete.
            progress (StatusProgress or None): the progress of the
                running task: it reports the steps and stops the task on
                cancel.
        Returns:
            dict: {'videos': how many blobs were removed, 'links': how
                many links were removed, 'bytes': their size,
                'missing': how many hashes the storage did not have}.
        """
        wanted = []
        for hash in (hashes or []):
            hash = str(hash)
            if hash and hash not in wanted:
                wanted.append(hash)
        result = {'videos': 0, 'links': 0, 'bytes': 0, 'missing': 0}
        if not wanted:
            return result
        if progress:
            progress.setTotal(len(wanted))
            progress.setMessage("Видео: %d" % len(wanted))
        with s.lock:
            todo = set()
            for hash in wanted:
                blobName = s.blobs.physicalVideo.get(hash)
                if not blobName or not s.blobs.exists(hash, kind='video'):
                    result['missing'] += 1
                    continue
                todo.add(hash)
                try:
                    result['bytes'] += os.path.getsize(
                        s.blobs.blobPath(blobName, kind='video'))
                except OSError:
                    pass
            for folder in s.albums.values():
                for linkName, blobName in list(folder.links.items()):
                    if blobName.split('.')[0] not in todo:
                        continue
                    s._removeLinkFile(folder, linkName)
                    result['links'] += 1
            for hash in sorted(todo):
                if progress:
                    progress.checkCancelled()
                s.blobs.removeBlob(hash, kind='video')
                result['videos'] += 1
                if progress:
                    progress.step()
            if result['videos']:
                s.blobs.recalcMetadataFile('photo')
                s.blobs.recalcMetadataFile('video')
                s.saveTree()
                s.saveLinkMap()
                s._snapshots.clear()
        return result

    def deleteAllVideos(s, progress=None):
        """Deletes every video of the storage with all its links (29.12).

        The button «Удалить все видео» of the client: the videos of the
        client are sent to the server by the synchronization and live
        there; the client keeps none of them (the photos stay). The
        deletion is the full one: the links of every album, the blob
        files, their metadata and the derived thumbnails and posters.

        Args:
            progress (StatusProgress or None): the progress of the
                running task: it reports the steps and stops the task on
                cancel.
        Returns:
            dict: {'videos': how many blobs were removed, 'links': how
                many links were removed, 'bytes': their size}.
        """
        with s.lock:
            s.blobs.scanPhysical('video')
            hashes = sorted(s.blobs.physicalVideo.keys())
        rows = s.deleteVideoBlobs(hashes, progress)
        rows['total'] = len(hashes)
        s.log.info("all videos removed from the storage: blobs %d, "
                   "links %d, %s" % (rows['videos'], rows['links'],
                                      humanSize(rows['bytes'])))
        return rows

    # ----- integrity check (22.3.3, 22.10.2) -----

    def checkIntegrity(s, progress=None):
        """Checks the integrity.

        Args:
            progress (StatusProgress): the progress of the running task: it
                                       reports the steps and stops the task on
                                       cancel
        Returns:
            dict: the report: checked, quarantined and problems (hash, reason,
                  quarantine path)
        """
        # Read every blob and verify its size and sha256; broken blobs
        # are moved to .cache/quarantine/ (22.3.1)
        with s.lock:
            s.blobs.scanPhysical('photo')
            s.blobs.scanPhysical('video')
            items = [('photo', hash, name)
                     for hash, name in s.blobs.physical.items()]
            items += [('video', hash, name)
                      for hash, name in s.blobs.physicalVideo.items()]
        if progress:
            progress.setTotal(len(items))
            progress.setMessage("Проверка архива: файлов %d" % len(items))
        problems = []
        quarantined = 0
        checked = 0
        for kind, hash, name in items:
            checked += 1
            if progress:
                progress.setMessage("Проверка %s" % name)
            path = s.blobs.blobPath(name, kind=kind)
            reason = ''
            try:
                size = os.path.getsize(path)
            except OSError as e:
                size = -1
                reason = 'file is not readable: %s' % e
            if not reason:
                meta = s.blobs.meta(hash, renameBroken=False, kind=kind)
                stored = meta.get('size') or 0
                if stored and stored != size:
                    reason = 'size %d does not match metadata (%d)' % (
                        size, stored)
            if not reason:
                ok, why = s.blobs.verifyBlob(hash, kind=kind)
                if not ok:
                    reason = why
            if reason:
                row = {'hash': hash, 'kind': kind, 'name': name,
                       'reason': reason, 'quarantine': None}
                dest = s.blobs.quarantineBlob(hash, kind=kind)
                row['quarantine'] = dest
                if dest:
                    quarantined += 1
                problems.append(row)
                if progress:
                    progress.addWarning("blob %s is corrupted: %s" % (
                        name, reason))
            if progress:
                progress.step()
        with s.lock:
            s.blobs.recalcMetadataFile('photo')
            s.blobs.recalcMetadataFile('video')
            s.saveLinkMap()
        if progress:
            progress.setMessage(
                "Проверка архива завершена: файлов %d, проблем %d" % (
                    checked, len(problems)))
        return {'checked': checked, 'problems': problems,
                'problemsCount': len(problems),
                'quarantined': quarantined}

    # ----- storage summary -----

    def blobSize(s, kind='photo'):
        """Returns the blob size.

        Args:
            kind (str): the kind of media: "photo", "video" or None for both
        Returns:
            int: the blob size
        """
        return s.overview.blobSize(kind)

    def saveStatsSnapshot(s, force=False):
        """Saves the stats snapshot.

        Args:
            force (bool): True to redo the work even when it looks done
        Returns:
            None: None: the method changes the stored data or the files and
                  returns nothing
        """
        return s.overview.saveStatsSnapshot(force)

    def recentFolders(s, limit=None, filesLimit=None, access=None):
        """The last folders that got new files (17.17).

        Args:
            limit (int or None): how many folders to return.
            filesLimit (int or None): how many newest files of a folder
                to return.
            access (AlbumsAccess or None): the visibility rules.
        Returns:
            list: the rows of the "Recently added" section.
        """
        return s.recent.folders(limit, filesLimit, access)

    def statusWarnings(s, free, limit, videoSize):
        """Returns the status warnings.

        Args:
            free (int): the free disk space in bytes
            limit (int): how many rows to return at most
            videoSize (int): the total size of the videos in bytes
        Returns:
            list: the status warnings
        """
        return s.overview.statusWarnings(free, limit, videoSize)

    def summary(s, access=None):
        """Returns the summary.

        Args:
            access (AlbumsAccess): the visibility and permission rules of the
                                   user
        Returns:
            dict: the summary
        """
        return s.overview.summary(access)

    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())


from Album import Album
Albums.Album = Album

from Albums_Blobs import AlbumsBlobs
Albums.Blobs = AlbumsBlobs

from Albums_Access import AlbumsAccess
Albums.Access = AlbumsAccess

from Albums_Summary import AlbumsSummary
Albums.Summary = AlbumsSummary

from Albums_Recent import AlbumsRecent
Albums.Recent = AlbumsRecent

from Albums_Archives import AlbumsArchives
Albums.Archives = AlbumsArchives

from Albums_Warning import AlbumsWarning
Albums.Warning = AlbumsWarning

from Albums_Video_Convert import AlbumsVideoConvert
Albums.VideoConvert = AlbumsVideoConvert
