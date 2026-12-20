import os
import re
import shutil
import uuid
import json
import datetime
import threading
import urllib.parse
from Exceptions import *
from common import *


class Albums():
    # Filesystem-first photo storage. storage/albums is the folder tree
    # (slug directory names + symlinks to blobs), storage/blob is a flat
    # directory of physical photos named by content hash. All in-memory
    # structures are derived from the filesystem by actualize().

    TRANSLIT = {
        'а': 'a', 'б': 'b', 'в': 'v', 'г': 'g', 'д': 'd', 'е': 'e',
        'ё': 'e', 'ж': 'zh', 'з': 'z', 'и': 'i', 'й': 'y', 'к': 'k',
        'л': 'l', 'м': 'm', 'н': 'n', 'о': 'o', 'п': 'p', 'р': 'r',
        'с': 's', 'т': 't', 'у': 'u', 'ф': 'f', 'х': 'h', 'ц': 'c',
        'ч': 'ch', 'ш': 'sh', 'щ': 'sch', 'ъ': '', 'ы': 'y', 'ь': '',
        'э': 'e', 'ю': 'yu', 'я': 'ya',
        'і': 'i', 'ї': 'yi', 'є': 'ye', 'ґ': 'g', 'ў': 'u',
    }

    def __init__(s, pa):
        s.pa = pa
        s.conf = pa.conf
        s.log = pa.log
        s.lock = threading.RLock()
        s.folders = {}  # slug path -> Folder
        s.warnings = []
        s.blobs = Albums.Blobs(s)
        s.tree = Albums.Tree(s)
        s.ensureDirs()
        s.actualize()

    # ----- paths -----

    def storageDir(s):
        return os.path.abspath(s.conf.photoalbum['storageDir'])

    def dirPath(s):
        # albums tree
        return "%s/albums" % s.storageDir()

    def blobDirPath(s):
        return "%s/blob" % s.storageDir()

    def cacheDirPath(s):
        return "%s/.cache" % s.storageDir()

    def thumbsDirPath(s):
        return "%s/thumbs" % s.cacheDirPath()

    def conflictsDirPath(s):
        return "%s/conflicts" % s.cacheDirPath()

    def treeFilePath(s):
        return "%s/tree.json" % s.storageDir()

    def ensureDirs(s):
        paths = [s.dirPath(), s.blobDirPath(), s.thumbsDirPath(),
                 s.conflictsDirPath()]
        for path in paths:
            os.makedirs(path, exist_ok=True)

    @staticmethod
    def writeJson(path, data):
        content = json.dumps(data, indent=4, ensure_ascii=False)
        tmpName = "%s.tmp.%d" % (path, os.getpid())
        filePutContent(tmpName, content)
        os.replace(tmpName, path)

    def _readJson(s, path, renameBroken=True):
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

    # ----- naming helpers -----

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
    def tokenize(text):
        text = str(text).lower()
        return set(re.findall(r'[0-9a-zA-Zа-яёА-ЯЁ_\-]+', text))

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
        name = re.sub(r'[^a-z0-9_\-]+', '-', name)
        name = re.sub(r'-+', '-', name).strip('-_')
        if not name:
            name = 'album'
        return name[:64]

    @staticmethod
    def defaultTitle():
        return datetime.datetime.now().strftime('%d.%m.%Y %H:%M')

    @staticmethod
    def cleanLinkName(name):
        name = str(name).replace('\\', '/')
        name = os.path.basename(name)
        name = ''.join(ch for ch in name
                       if ch != '/' and ord(ch) >= 32 and ord(ch) != 127)
        name = name.strip()
        return name or 'photo'

    @staticmethod
    def uniqueLinkName(name, existing):
        if name not in existing:
            return name
        base, ext = os.path.splitext(name)
        n = 2
        while True:
            candidate = "%s~%d%s" % (base, n, ext)
            if candidate not in existing:
                return candidate
            n += 1

    def uniqueDirName(s, parentAbs, title, excludeDirName=None):
        baseName = Albums.titleToDirName(title)
        dirName = baseName
        n = 2
        while (dirName != excludeDirName and
                os.path.exists("%s/%s" % (parentAbs, dirName))):
            dirName = "%s-%d" % (baseName, n)
            n += 1
        return dirName

    def uniqueTitle(s, title, parentPath=''):
        if not s.folderByName(parentPath, title):
            return title
        n = 2
        while s.folderByName(parentPath, "%s (%d)" % (title, n)):
            n += 1
        return "%s (%d)" % (title, n)

    def normalizePath(s, path):
        path = str(path or '').strip()
        parts = [p for p in path.split('/') if p and p != '.']
        if any(p == '..' for p in parts):
            raise FolderNotFound("wrong folder path: %s" % path)
        return '/'.join(parts)

    def folderByPath(s, path):
        path = s.normalizePath(path)
        with s.lock:
            folder = s.folders.get(path)
        if not folder:
            raise FolderNotFound("folder '%s' is not found" % path)
        return folder

    def folderByName(s, parentPath, name):
        parentPath = s.normalizePath(parentPath)
        with s.lock:
            for folder in s.folders.values():
                if folder.parentPath() == parentPath and folder.name() == name:
                    return folder
        return None

    def rootFolders(s):
        with s.lock:
            rows = [f for f in s.folders.values() if not f.parentPath()]
        rows.sort(key=lambda f: f.name().lower())
        return rows

    def childFolders(s, path):
        path = s.normalizePath(path)
        with s.lock:
            rows = [f for f in s.folders.values() if f.parentPath() == path]
        rows.sort(key=lambda f: f.name().lower())
        return rows

    def displayPath(s, path):
        path = s.normalizePath(path)
        names = []
        if path:
            parts = path.split('/')
            for i in range(len(parts)):
                subPath = '/'.join(parts[:i + 1])
                folder = s.folders.get(subPath)
                names.append(folder.name() if folder else parts[i])
        return ' / '.join(names)

    def accessFor(s, access):
        # access=None means full access (internal code, console, tests)
        if access is None:
            return Albums.Access(s, None)
        return access

    def breadcrumbs(s, folder):
        # Path segments from the root to the folder: name and slug path.
        rows = []
        parts = folder.path().split('/') if folder.path() else []
        for i in range(len(parts)):
            subPath = '/'.join(parts[:i + 1])
            row = s.folders.get(subPath)
            rows.append({'name': row.name() if row else parts[i],
                         'path': subPath})
        return rows

    def folderCover(s, folder, access):
        # 8.5: first visible photo; if there is no visible photo in the
        # folder, the cover of the first visible subfolder (by name),
        # recursively to the first visible photo.
        for linkName in sorted(folder.links.keys()):
            if access.photoVisible(folder, linkName):
                return s.photoDict(folder, linkName)['thumb']
        for child in s.childFolders(folder.path()):
            if access.visible(child):
                cover = s.folderCover(child, access)
                if cover:
                    return cover
        return None

    def shareLifetime(s):
        try:
            value = int(s.conf.photoalbum.get('shareLifetime', 86400))
        except (TypeError, ValueError):
            value = 86400
        return value

    def shareActive(s, folder):
        # 18.1: legacy shareToken without shareExpired is expired;
        # shareExpired == 0 means "without time limit" (12.1)
        if not folder.shareToken():
            return False
        expired = folder.shareExpired()
        if expired is None:
            return False
        if expired == 0:
            return True
        return now() < expired

    def repathSubtree(s, oldPath, newPath):
        # Move folder objects of a subtree to new paths after directory move.
        with s.lock:
            moved = []
            for path in list(s.folders.keys()):
                if path == oldPath or path.startswith(oldPath + '/'):
                    moved.append(path)
            moved.sort(key=lambda p: len(p))
            for path in moved:
                folder = s.folders.pop(path)
                suffix = path[len(oldPath):]
                folder.setPath(newPath + suffix)
                s.folders[newPath + suffix] = folder


    # ----- actualization (scan and self-repair) -----

    def actualize(s, progress=None):
        # Scan albums/, import real image files into blob/, validate
        # links, create/normalize folder metadata, resolve photo metadata
        # conflicts, remove orphaned blobs, rebuild tree.json.
        warnings = []
        with s.lock:
            s.ensureDirs()
            if progress:
                progress.setMessage("Сканирование albums")
            s.blobs.scanPhysical()
            folders = {}
            s._scanDir(s.dirPath(), None, progress, warnings, folders)
            s.folders = folders
            s.blobs.resolveConflicts(warnCb=warnings.append)
            used = set()
            for folder in folders.values():
                for blobName in folder.links.values():
                    used.add(blobName.split('.')[0])
            s.blobs.cleanupOrphans(used, warnCb=warnings.append)
            s.blobs.recalcMetadataFile()
            s.tree.load()
            s.tree.rebuild(folders)
            s.warnings = warnings
            for warning in warnings:
                s.log.info("actualize: %s" % warning)
            s.log.info("actualize: %d folders, %d blobs, %d warnings" % (
                       len(folders), len(s.blobs.physical), len(warnings)))
            if progress:
                progress.setMessage("Актуализация завершена: папок %d, "
                                    "предупреждений %d" % (
                                        len(folders), len(warnings)))
        return warnings

    def _linkTargetBlobName(s, dirAbs, linkPath):
        # A link belongs to storage only if its target is a blob file
        # inside blob/ with a valid blob name (hash + allowed extension).
        try:
            target = os.readlink(linkPath)
        except OSError:
            return None
        if os.path.isabs(target):
            absTarget = os.path.normpath(target)
        else:
            absTarget = os.path.normpath(os.path.join(dirAbs, target))
        if os.path.dirname(absTarget) != os.path.normpath(s.blobDirPath()):
            return None
        blobName = os.path.basename(absTarget)
        row = Albums.Blobs.BLOB_RE.match(blobName)
        if not row or row.group(2) not in Albums.Blobs.IMAGE_EXTS:
            return None
        return blobName

    def _createSymlink(s, folderAbs, linkName, blobName, warnings=None):
        linkPath = "%s/%s" % (folderAbs, linkName)
        if os.path.lexists(linkPath):
            if warnings is not None:
                warnings.append("файл %s уже существует" % linkPath)
            return False
        target = os.path.relpath(s.blobs.blobPath(blobName), folderAbs)
        try:
            os.symlink(target, linkPath)
        except OSError as e:
            if warnings is not None:
                warnings.append("не удалось создать ссылку %s: %s" % (
                                linkPath, e))
            return False
        return True

    def _scanDir(s, currentAbs, parentNewRel, progress, warnings, folders):
        isRoot = parentNewRel is None
        if isRoot:
            parentNewRel = ''
        if progress:
            progress.setMessage("Сканирование /%s" % parentNewRel)
        try:
            entries = sorted(os.scandir(currentAbs), key=lambda e: e.name)
        except OSError as e:
            warnings.append("не удалось прочитать папку %s: %s" % (
                            currentAbs, e))
            return
        links = {}
        subdirs = []
        for entry in entries:
            name = entry.name
            if name == 'metadata.json':
                continue
            if name.startswith('metadata.json.conflict'):
                warnings.append("конфликт метаданных папки /%s: %s "
                                "(требуется ручное решение)" % (
                                    parentNewRel or '/', name))
                continue
            path = "%s/%s" % (currentAbs, name)
            if entry.is_symlink():
                blobName = s._linkTargetBlobName(currentAbs, path)
                if blobName is None:
                    warnings.append("ссылка %s в папке /%s: цель вне "
                                    "blob/ или недопустимое имя блоба" % (
                                        name, parentNewRel or '/'))
                    continue
                if not s.blobs.exists(blobName.split('.')[0]):
                    warnings.append("ссылка %s в папке /%s: блоб %s "
                                    "отсутствует, ожидает синхронизации" % (
                                        name, parentNewRel or '/', blobName))
                links[name] = blobName
                if progress:
                    progress.step()
            elif entry.is_dir(follow_symlinks=False):
                subdirs.append(name)
            elif entry.is_file(follow_symlinks=False):
                if s.blobs.isImageFile(path):
                    if progress:
                        progress.setMessage("Импорт %s" % name)
                    result = s.blobs.importFile(path, origName=name,
                                                warnCb=warnings.append)
                    if result:
                        hash, blobName = result
                        linkName = Albums.uniqueLinkName(name, links)
                        if s._createSymlink(currentAbs, linkName, blobName,
                                            warnings):
                            links[linkName] = blobName
                    else:
                        warnings.append("не удалось импортировать файл %s" % (
                                        path))
                if progress:
                    progress.step()
            if progress:
                progress.step()

        if isRoot:
            for sub in subdirs:
                s._scanDir("%s/%s" % (currentAbs, sub), '', progress,
                           warnings, folders)
            return

        metaPath = "%s/metadata.json" % currentAbs
        meta = s._readJson(metaPath)
        if not isinstance(meta, dict):
            meta = None
        dirName = os.path.basename(currentAbs)
        if meta is not None:
            if meta.get('name') is not None:
                name = str(meta.get('name'))
            else:
                name = dirName
            name = name.strip() or dirName
        else:
            name = dirName
        needMeta = False
        if meta is None and (links or subdirs):
            # manual folder with photos or subfolders got minimal metadata
            meta = {'name': dirName, 'description': '', 'tags': [],
                    'shareToken': None}
            needMeta = True
        if meta is not None:
            desired = Albums.titleToDirName(name)
            if desired != dirName:
                newName = s.uniqueDirName(os.path.dirname(currentAbs), name)
                newAbs = "%s/%s" % (os.path.dirname(currentAbs), newName)
                try:
                    os.replace(currentAbs, newAbs)
                    currentAbs = newAbs
                    dirName = newName
                except OSError as e:
                    warnings.append("не удалось переименовать папку %s "
                                    "в %s: %s" % (dirName, newName, e))
        newDirName = os.path.basename(currentAbs)
        newRel = ("%s/%s" % (parentNewRel, newDirName) if parentNewRel
                  else newDirName)
        if needMeta:
            try:
                s.writeJson("%s/metadata.json" % currentAbs,
                            {'name': meta.get('name', dirName),
                             'description': meta.get('description', ''),
                             'tags': Albums.normalizeTags(meta.get('tags', [])),
                             'shareToken': meta.get('shareToken'),
                             'shareExpired': meta.get('shareExpired'),
                             'createdBy': meta.get('createdBy'),
                             'privacy': meta.get('privacy', 'public')})
            except Exception as e:
                warnings.append("не удалось записать metadata.json в "
                                "/%s: %s" % (newRel, e))
        folder = Albums.Folder(s, newRel, meta)
        folder.links = links
        folders[newRel] = folder
        if progress:
            progress.step()
        for sub in subdirs:
            s._scanDir("%s/%s" % (currentAbs, sub), newRel, progress,
                       warnings, folders)

    # ----- folder operations -----

    def createFolder(s, parentPath, name, description='', tags=None,
                     createdBy=None):
        parentPath = s.normalizePath(parentPath)
        name = str(name or '').strip()
        if not name:
            raise AlbumError("название папки не может быть пустым")
        with s.lock:
            parentAbs = s.dirPath()
            if parentPath:
                parentAbs = s.folderByPath(parentPath).absPath()
            dirName = s.uniqueDirName(parentAbs, name)
            folderAbs = "%s/%s" % (parentAbs, dirName)
            try:
                os.makedirs(folderAbs, exist_ok=False)
            except OSError as e:
                raise AlbumError("не удалось создать папку %s: %s" % (
                                 folderAbs, e))
            path = "%s/%s" % (parentPath, dirName) if parentPath else dirName
            meta = {'name': name,
                    'description': str(description or '').strip(),
                    'tags': Albums.normalizeTags(tags),
                    'shareToken': None,
                    'shareExpired': None,
                    'createdBy': createdBy,
                    'privacy': 'public'}
            folder = Albums.Folder(s, path, meta)
            folder.links = {}
            folder.saveMeta()
            s.folders[path] = folder
            s.tree.rebuild()
            return folder

    def createDateFolder(s, parentPath='', createdBy=None):
        parentPath = s.normalizePath(parentPath)
        with s.lock:
            title = s.uniqueTitle(Albums.defaultTitle(), parentPath)
            return s.createFolder(parentPath, title, createdBy=createdBy)

    def updateFolder(s, path, name=None, description=None, tags=None,
                     parentPath=None, privacy=None):
        # Update folder metadata and/or move the folder (whole directory
        # with all subfolders and links) into another parent folder.
        with s.lock:
            folder = s.folderByPath(path)
            oldPath = folder.path()
            oldParent = folder.parentPath()
            oldAbs = folder.absPath()
            newName = folder.name() if name is None else str(name).strip()
            if not newName:
                raise AlbumError("название папки не может быть пустым")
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
                    raise AlbumError("нельзя переместить папку внутрь "
                                     "себя или своей подпапки")
                targetParentFolder = s.folderByPath(targetParent)
                targetParentAbs = targetParentFolder.absPath()
            else:
                targetParentAbs = s.dirPath()
            parentChanged = targetParent != oldParent
            if (not parentChanged and
                    Albums.titleToDirName(newName) == folder.dirName()):
                newAbs = oldAbs
            else:
                exclude = folder.dirName() if not parentChanged else None
                dirName = s.uniqueDirName(targetParentAbs, newName,
                                          excludeDirName=exclude)
                newAbs = "%s/%s" % (targetParentAbs, dirName)
                if newAbs != oldAbs:
                    try:
                        os.replace(oldAbs, newAbs)
                    except OSError as e:
                        raise AlbumError("не удалось переместить папку: %s" % e)
            folder.setName(newName)
            dirName = os.path.basename(newAbs)
            newPath = ("%s/%s" % (targetParent, dirName) if targetParent
                       else dirName)
            if newPath != oldPath:
                s.repathSubtree(oldPath, newPath)
            folder.saveMeta()
            s.tree.rebuild()
            return folder

    def deleteFolder(s, path):
        with s.lock:
            folder = s.folderByPath(path)
            prefix = folder.path()
            for rowPath in list(s.folders.keys()):
                if rowPath == prefix or rowPath.startswith(prefix + '/'):
                    s.folders.pop(rowPath, None)
            try:
                shutil.rmtree(folder.absPath())
            except OSError as e:
                s.log.err("can't remove folder %s: %s" % (folder.absPath(), e))
                raise AlbumError("не удалось удалить папку: %s" % e)
            s.tree.rebuild()

    def folderCanDelete(s, path):
        folder = s.folderByPath(path)
        return not folder.links and not s.childFolders(folder.path())

    # ----- photo operations -----

    def uploadPhoto(s, path, origName, body, mime='', createdBy=None):
        linkNameOrig = Albums.cleanLinkName(origName or 'photo')
        with s.lock:
            folder = s.folderByPath(path)
            hash, blobName, meta = s.blobs.importBytes(
                linkNameOrig, body, mime, createdBy=createdBy)
            for linkName, linkedBlob in folder.links.items():
                if linkedBlob == blobName:
                    # photo is already in folder; upload is idempotent
                    return s.photoDict(folder, linkName)
            linkName = Albums.uniqueLinkName(linkNameOrig, folder.links)
            if not s._createSymlink(folder.absPath(), linkName, blobName):
                raise PhotoError("не удалось создать ссылку %s" % linkName)
            folder.links[linkName] = blobName
            s.tree.rebuild()
            return s.photoDict(folder, linkName)

    def uploadDatePhoto(s, parentPath, origName, body, mime='',
                        createdBy=None):
        # D1: the date folder is created only after a successful import
        # of the first file, so a failed upload leaves no empty folder.
        parentPath = s.normalizePath(parentPath)
        linkNameOrig = Albums.cleanLinkName(origName or 'photo')
        with s.lock:
            if parentPath:
                s.folderByPath(parentPath)
            hash, blobName, meta = s.blobs.importBytes(
                linkNameOrig, body, mime, createdBy=createdBy)
            title = s.uniqueTitle(Albums.defaultTitle(), parentPath)
            folder = s.createFolder(parentPath, title,
                                    createdBy=createdBy)
            linkName = Albums.uniqueLinkName(linkNameOrig, folder.links)
            if not s._createSymlink(folder.absPath(), linkName, blobName):
                raise PhotoError("не удалось создать ссылку %s" % linkName)
            folder.links[linkName] = blobName
            s.tree.rebuild()
            return {'photo': s.photoDict(folder, linkName),
                    'folder': s.folderBrief(folder),
                    'path': folder.path()}

    def _removeLinkFile(s, folder, linkName):
        linkPath = "%s/%s" % (folder.absPath(), linkName)
        try:
            if os.path.lexists(linkPath):
                os.remove(linkPath)
        except OSError as e:
            raise PhotoError("не удалось удалить ссылку %s: %s" % (linkName, e))
        folder.links.pop(linkName, None)

    def deleteLink(s, path, linkName):
        # Remove a photo from folder: only the symlink is deleted, blob
        # and its metadata stay until actualization.
        with s.lock:
            folder = s.folderByPath(path)
            linkName = str(linkName)
            if linkName not in folder.links:
                raise PhotoNotFound("photo %s is not found in folder /%s" % (
                                    linkName, folder.path()))
            s._removeLinkFile(folder, linkName)
            s.tree.rebuild()

    def copyPhotos(s, srcPath, targetPath, linkNames):
        return s._transferPhotos(srcPath, targetPath, linkNames, move=False)

    def movePhotos(s, srcPath, targetPath, linkNames):
        return s._transferPhotos(srcPath, targetPath, linkNames, move=True)

    def _transferPhotos(s, srcPath, targetPath, linkNames, move):
        # Copy/move work with symlinks only: blob and its metadata are
        # never modified. New links keep source link names; collisions
        # in target get ~2, ~3 suffix. Copy into folder that already has
        # the blob is idempotent; move just removes source link.
        linkNames = [str(name) for name in (linkNames or [])]
        if not linkNames:
            raise PhotoError("не выбрано ни одной фотографии")
        with s.lock:
            src = s.folderByPath(srcPath)
            target = s.folderByPath(targetPath)
            for linkName in linkNames:
                if linkName not in src.links:
                    raise PhotoNotFound("photo %s is not found in folder "
                                        "/%s" % (linkName, src.path()))
            created = []
            skipped = []
            if src.path() != target.path():
                for linkName in linkNames:
                    blobName = src.links[linkName]
                    if target.hasBlob(blobName):
                        skipped.append(linkName)
                        if move:
                            s._removeLinkFile(src, linkName)
                        continue
                    newName = Albums.uniqueLinkName(linkName, target.links)
                    if not s._createSymlink(target.absPath(), newName,
                                            blobName):
                        raise PhotoError(
                            "не удалось создать ссылку %s" % newName)
                    target.links[newName] = blobName
                    created.append(newName)
                    if move:
                        s._removeLinkFile(src, linkName)
            s.tree.rebuild()
            sourceEmpty = not src.links and not s.childFolders(src.path())
            return {'links': created,
                    'copied': 0 if move else len(created),
                    'moved': len(created) if move else 0,
                    'skipped': skipped,
                    'sourcePath': src.path(),
                    'targetPath': target.path(),
                    'sourceEmpty': sourceEmpty}

    def updatePhotoMeta(s, hash, description=None, tags=None, origName=None,
                        privacy=None):
        hash = str(hash)
        if not Albums.Blobs.HASH_RE.match(hash):
            raise PhotoNotFound("photo %s is not found" % hash)
        with s.lock:
            if not s.blobs.exists(hash):
                raise PhotoNotFound("photo %s is not found" % hash)
            return s.blobs.updateMeta(hash, description=description,
                                      tags=tags, origName=origName,
                                      privacy=privacy)

    def setPhotosTags(s, hashes, tags):
        with s.lock:
            result = []
            for hash in (hashes or []):
                hash = str(hash)
                if (not Albums.Blobs.HASH_RE.match(hash) or
                        not s.blobs.exists(hash)):
                    continue
                result.append(s.blobs.updateMeta(hash, tags=tags))
            return result

    def photoFolders(s, hash, access=None):
        access = s.accessFor(access)
        hash = str(hash)
        rows = []
        with s.lock:
            for folder in s.folders.values():
                for linkName, blobName in folder.links.items():
                    if blobName.split('.')[0] == hash:
                        if (access.visible(folder) and
                                access.photoVisible(folder, linkName)):
                            rows.append({'path': folder.path(),
                                         'name': folder.name(),
                                         'displayPath':
                                             s.displayPath(folder.path()),
                                         'linkName': linkName})
                        break
            for row in rows:
                row['displayPath'] = s.displayPath(row['path'])
        rows.sort(key=lambda r: r['displayPath'].lower())
        return rows


    # ----- public dicts, search, share -----

    def photoDict(s, folder, linkName):
        blobName = folder.links.get(linkName)
        if not blobName:
            raise PhotoNotFound("photo %s is not found in folder /%s" % (
                                linkName, folder.path()))
        hash = blobName.split('.')[0]
        meta = s.blobs.meta(hash)
        ext = os.path.splitext(blobName)[1].lstrip('.')
        return {'hash': hash,
                'blob': blobName,
                'name': linkName,
                'origName': meta.get('origName') or linkName,
                'mime': meta.get('mime') or Albums.Blobs.mimeByExt(ext),
                'size': meta.get('size', 0),
                'width': meta.get('width'),
                'height': meta.get('height'),
                'added': meta.get('added'),
                'updated': meta.get('updated'),
                'description': meta.get('description', ''),
                'tags': meta.get('tags', []),
                'privacy': meta.get('privacy', 'public'),
                'createdBy': meta.get('createdBy'),
                'url': '/api/photo/%s' % hash,
                'thumb': '/api/photo/%s?size=thumb' % hash}

    def folderBrief(s, folder, access=None):
        access = s.accessFor(access)
        children = [child for child in s.childFolders(folder.path())
                    if access.visible(child)]
        photoCount = 0
        for linkName in folder.links:
            if access.photoVisible(folder, linkName):
                photoCount += 1
        return {'path': folder.path(),
                'parentPath': folder.parentPath(),
                'dirName': folder.dirName(),
                'name': folder.name(),
                'displayPath': s.displayPath(folder.path()),
                'description': folder.description(),
                'tags': folder.tags(),
                'privacy': folder.privacy(),
                'createdBy': folder.createdBy(),
                'photoCount': photoCount,
                'childCount': len(children),
                'cover': s.folderCover(folder, access)}

    def folderDict(s, folder, photos=True, access=None):
        access = s.accessFor(access)
        data = s.folderBrief(folder, access)
        data['shareToken'] = folder.shareToken()
        data['shareExpired'] = folder.shareExpired()
        data['shareActive'] = s.shareActive(folder)
        data['breadcrumbs'] = s.breadcrumbs(folder)
        data['folders'] = [s.folderBrief(child, access)
                           for child in s.childFolders(folder.path())
                           if access.visible(child)]
        if photos:
            data['photos'] = [s.photoDict(folder, linkName)
                              for linkName in sorted(folder.links.keys())
                              if access.photoVisible(folder, linkName)]
        hidden = access.hiddenCounts(folder)
        data['hiddenContent'] = bool(hidden['photos'] or hidden['folders'])
        data['hiddenPhotos'] = hidden['photos'] if access.isAdmin() else None
        data['hiddenFolders'] = (hidden['folders'] if access.isAdmin()
                                 else None)
        data['canModify'] = access.canModifyFolder(folder)
        data['canCreate'] = access.canCreate(folder.path())
        data['canUpload'] = data['canCreate']
        data['isAdmin'] = access.isAdmin()
        data['readOnly'] = access.readOnly()
        return data

    def rootDict(s, access=None):
        access = s.accessFor(access)
        children = [folder for folder in s.rootFolders()
                    if access.visible(folder)]
        canCreate = access.canCreate('')
        return {'path': '', 'parentPath': None, 'dirName': '',
                'name': 'Все папки', 'displayPath': '/',
                'description': '', 'tags': [],
                'privacy': 'public', 'createdBy': None,
                'shareToken': None, 'shareExpired': None,
                'shareActive': False,
                'breadcrumbs': [{'name': '/', 'path': ''}],
                'photoCount': 0, 'childCount': len(children),
                'cover': None,
                'folders': [s.folderBrief(child, access)
                            for child in children],
                'photos': [],
                'hiddenContent': False, 'hiddenPhotos': 0,
                'hiddenFolders': 0,
                'canModify': False, 'canCreate': canCreate,
                'canUpload': canCreate,
                'isAdmin': access.isAdmin(),
                'readOnly': access.readOnly()}

    def foldersList(s, access=None):
        access = s.accessFor(access)
        with s.lock:
            folders = list(s.folders.values())
        rows = [s.folderBrief(folder, access) for folder in folders
                if access.visible(folder)]
        rows.sort(key=lambda r: r['displayPath'].lower())
        return rows

    def search(s, query='', limit=200, offset=0, access=None):
        # 11.1: simple case-insensitive substring search over the whole
        # query, without splitting into words; hidden objects are excluded.
        access = s.accessFor(access)
        query = str(query or '').strip()
        needle = query.lower()

        def matches(words):
            if not needle:
                return True
            for word in words:
                if needle in str(word).lower():
                    return True
            return False

        with s.lock:
            folders = list(s.folders.values())

        folderRows = []
        for folder in folders:
            if not access.visible(folder):
                continue
            words = [folder.name(), folder.description()]
            words.extend(folder.tags())
            words.extend(s.displayPath(folder.path()).split('/'))
            if matches(words):
                folderRows.append(s.folderBrief(folder, access))
        folderRows.sort(key=lambda r: r['displayPath'].lower())
        foldersTotal = len(folderRows)

        photoRows = []
        with s.lock:
            for folder in folders:
                if not access.folderVisible(folder):
                    continue
                for linkName in sorted(folder.links.keys()):
                    if not access.photoVisible(folder, linkName):
                        continue
                    photo = s.photoDict(folder, linkName)
                    words = [linkName, photo.get('origName', ''),
                             photo.get('description', '')]
                    words.extend(photo.get('tags', []))
                    if not matches(words):
                        continue
                    photo['folderPath'] = folder.path()
                    photo['folderName'] = folder.name()
                    photo['folderDisplayPath'] = s.displayPath(folder.path())
                    photoRows.append(photo)
        photoRows.sort(key=lambda r: (r.get('folderDisplayPath', '').lower(),
                                      r['name']))
        photosTotal = len(photoRows)

        return {'folders': folderRows[offset:offset + limit],
                'photos': photoRows[offset:offset + limit],
                'foldersTotal': foldersTotal,
                'photosTotal': photosTotal,
                'total': foldersTotal + photosTotal,
                'query': query}

    def shareEnable(s, path):
        # 12.1: every enable gives a new token and a new lifetime
        with s.lock:
            folder = s.folderByPath(path)
            folder.setShareToken(uuid.uuid4().hex)
            lifetime = s.shareLifetime()
            folder.setShareExpired(0 if lifetime <= 0 else now() + lifetime)
            folder.saveMeta()
            return folder.shareToken()

    def shareDisable(s, path):
        with s.lock:
            folder = s.folderByPath(path)
            folder.setShareToken(None)
            folder.setShareExpired(None)
            folder.saveMeta()

    def folderByShareToken(s, token):
        token = str(token or '')
        with s.lock:
            for folder in s.folders.values():
                if folder.shareToken() and folder.shareToken() == token:
                    if not s.shareActive(folder):
                        raise FolderNotFound("share link is expired")
                    if folder.privacy() == 'superPrivate':
                        raise FolderNotFound(
                            "folder can't be shared")
                    return folder
        raise FolderNotFound("folder with share token is not found")

    # ----- public share view (12.2, 12.3) -----

    def shareCanSeePrivacy(s, root, privacy):
        # superPrivate is never shown in a share link; private objects are
        # shown only when the shared root folder is private itself (12.3)
        privacy = privacy or 'public'
        if privacy == 'superPrivate':
            return False
        if privacy == 'private':
            return root.privacy() == 'private'
        return True

    def shareFolderVisible(s, root, folder):
        rootPath = root.path()
        path = folder.path()
        if path != rootPath and not path.startswith(rootPath + '/'):
            return False
        rel = path[len(rootPath):].lstrip('/')
        parts = rel.split('/') if rel else []
        current = rootPath
        for part in parts:
            current = "%s/%s" % (current, part) if current else part
            row = s.folders.get(current)
            if row is None:
                return False
            if not s.shareCanSeePrivacy(root, row.privacy()):
                return False
        return True

    def sharePhotoVisible(s, root, folder, linkName):
        blobName = folder.links.get(linkName)
        if not blobName:
            return False
        if not s.shareFolderVisible(root, folder):
            return False
        meta = s.blobs.meta(blobName.split('.')[0])
        return s.shareCanSeePrivacy(root, meta.get('privacy'))

    def shareVisible(s, root, folder):
        # the same rule as 6.8, applied to what is shown in the share
        if not s.shareFolderVisible(root, folder):
            return False
        if not folder.links and not s.childFolders(folder.path()):
            return True
        for linkName in folder.links:
            if s.sharePhotoVisible(root, folder, linkName):
                return True
        for child in s.childFolders(folder.path()):
            if s.shareVisible(root, child):
                return True
        return False

    def shareCover(s, root, folder):
        for linkName in sorted(folder.links.keys()):
            if s.sharePhotoVisible(root, folder, linkName):
                return s.photoDict(folder, linkName)['thumb']
        for child in s.childFolders(folder.path()):
            if s.shareVisible(root, child):
                cover = s.shareCover(root, child)
                if cover:
                    return cover
        return None

    def shareFolderBrief(s, root, folder):
        children = [child for child in s.childFolders(folder.path())
                    if s.shareVisible(root, child)]
        photoCount = 0
        for linkName in folder.links:
            if s.sharePhotoVisible(root, folder, linkName):
                photoCount += 1
        return {'path': folder.path(),
                'parentPath': folder.parentPath(),
                'dirName': folder.dirName(),
                'name': folder.name(),
                'displayPath': s.displayPath(folder.path()),
                'description': folder.description(),
                'tags': folder.tags(),
                'photoCount': photoCount,
                'childCount': len(children),
                'cover': s.shareCover(root, folder)}

    def publicFolderDict(s, folder, relPath=''):
        root = folder
        token = root.shareToken()
        relPath = s.normalizePath(relPath)
        rootPath = root.path()
        fullPath = "%s/%s" % (rootPath, relPath) if relPath else rootPath
        current = s.folderByPath(fullPath)
        if not s.shareFolderVisible(root, current):
            raise FolderNotFound("folder is not found in share")
        if not s.shareVisible(root, current):
            raise FolderNotFound("folder is not found in share")

        photoPath = urllib.parse.quote(relPath, safe='')
        photos = []
        for linkName in sorted(current.links.keys()):
            if not s.sharePhotoVisible(root, current, linkName):
                continue
            row = s.photoDict(current, linkName)
            hash = row['hash']
            suffix = ('?path=%s' % photoPath) if photoPath else ''
            sep = '&' if suffix else '?'
            row['url'] = '/api/share/%s/photo/%s%s' % (token, hash, suffix)
            row['thumb'] = '/api/share/%s/photo/%s%s%ssize=thumb' % (
                token, hash, suffix, sep)
            photos.append(row)

        breadcrumbs = [{'name': root.name(), 'path': ''}]
        if relPath:
            parts = relPath.split('/')
            for i in range(len(parts)):
                sub = '/'.join(parts[:i + 1])
                row = s.folders.get("%s/%s" % (rootPath, sub)
                                    if rootPath else sub)
                breadcrumbs.append({'name': row.name() if row else parts[i],
                                    'path': sub})

        parentRel = None
        if relPath:
            parentRel = relPath.rsplit('/', 1)[0] if '/' in relPath else ''
        return {'name': current.name(),
                'description': current.description(),
                'tags': current.tags(),
                'displayPath': s.displayPath(current.path()),
                'rootName': root.name(),
                'path': relPath,
                'parentPath': parentRel,
                'breadcrumbs': breadcrumbs,
                'photos': photos,
                'photoCount': len(photos),
                'folders': [s.shareFolderBrief(root, child)
                            for child in s.childFolders(current.path())
                            if s.shareVisible(root, child)]}

    # ----- restore links from tree.json -----

    def restoreLinks(s, progress=None):
        # Create missing symlinks from tree.json. Existing files and
        # links are never overwritten. Folder names are taken from
        # metadata.json during the following actualization.
        with s.lock:
            data = s.tree.load()
            if not data:
                raise TreeError("tree.json не найден или повреждён")
            foldersData = data.get('folders', {})
            if not isinstance(foldersData, dict):
                raise TreeError("tree.json имеет неверный формат")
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
                try:
                    os.makedirs(folderAbs, exist_ok=True)
                except OSError as e:
                    warnings.append("не удалось создать папку /%s: %s" % (
                                    path, e))
                    continue
                rows = (foldersData[path]
                        if isinstance(foldersData[path], list) else [])
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    linkName = str(row.get('name', ''))
                    blobName = str(row.get('blob', ''))
                    blobRow = Albums.Blobs.BLOB_RE.match(blobName)
                    if (not linkName or '/' in linkName or '..' in linkName or
                            not blobRow or
                            blobRow.group(2) not in Albums.Blobs.IMAGE_EXTS):
                        warnings.append("пропущена неверная запись tree.json "
                                        "в /%s: %s -> %s" % (
                                            path, linkName, blobName))
                        continue
                    linkPath = "%s/%s" % (folderAbs, linkName)
                    if os.path.lexists(linkPath):
                        continue
                    target = os.path.relpath(s.blobs.blobPath(blobName),
                                             folderAbs)
                    try:
                        os.symlink(target, linkPath)
                        restored += 1
                    except OSError as e:
                        warnings.append("не удалось создать ссылку %s: %s" % (
                                        linkPath, e))
                if progress:
                    progress.step()
            if progress:
                progress.setMessage("Восстановлено ссылок: %d" % restored)
            s.actualize(progress)
            for warning in warnings:
                if warning not in s.warnings:
                    s.warnings.append(warning)
            return {'restored': restored, 'warnings': warnings}

    # ----- storage summary -----

    def blobSize(s):
        path = "%s/metadata.json" % s.blobDirPath()
        data = s._readJson(path, renameBroken=False)
        if isinstance(data, dict) and isinstance(data.get('size'), int):
            return data['size']
        total = 0
        for name in s.blobs.physical.values():
            try:
                total += os.path.getsize(s.blobs.blobPath(name))
            except OSError:
                pass
        return total

    def summary(s, access=None):
        # D8: folder and album counters count only objects visible to the
        # user; physical blob counters describe the whole storage
        access = s.accessFor(access)
        with s.lock:
            blobCount = len(s.blobs.physical)
            blobSize = s.blobSize()
            visibleFolders = [f for f in s.folders.values()
                              if access.visible(f)]
            folderCount = len(visibleFolders)
            albumCount = 0
            for folder in visibleFolders:
                if any(access.photoVisible(folder, linkName)
                       for linkName in folder.links):
                    albumCount += 1
            warnings = list(s.warnings)
        return {'blobCount': blobCount,
                'blobSize': blobSize,
                'freeSpace': s.blobs.freeSpace(),
                'folderCount': folderCount,
                'albumCount': albumCount,
                'warningsCount': len(warnings),
                'warnings': warnings[:100]}

    def __repr__(s):
        text = "Albums (%d folders):\n" % len(s.folders)
        for path in sorted(s.folders.keys()):
            text += "\t%s\n" % s.folders[path]
        return text


from Albums_Blobs import AlbumsBlobs
Albums.Blobs = AlbumsBlobs

from Albums_Folder import AlbumsFolder
Albums.Folder = AlbumsFolder

from Albums_Tree import AlbumsTree
Albums.Tree = AlbumsTree

from Albums_Access import AlbumsAccess
Albums.Access = AlbumsAccess
