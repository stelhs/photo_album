from Exceptions import *
from common import *
from Albums_Warning import AlbumsWarning
from Album import Album
from Albums_Access import AlbumsAccess


class AlbumsSummary():
    # 21.5: how long a summary answer is kept (the status page polls
    # every 3 s); a counter may be a few seconds stale - it is a summary
    SUMMARY_TTL = 4.0
    # 27.x: the data of the "Status" page: the storage summary, the
    # heaviest videos and folders, the quota/disk warnings, the daily
    # statistics and the blob -> folders link map. It reads the albums
    # and the blobs collections and returns JSON dictionaries for the
    # page (a service: no own domain state)
    """The data service of the "Status" page (27.x).

    Computes what the status page and the API answer with: the storage
    summary, the heaviest videos and folders, the quota and disk space
    warnings, the daily statistics snapshot and the blob -> folders
    link map. Reads the albums and the blobs collections, keeps its
    snapshot cache, has no domain state of its own.
    """
    def __init__(s, albums):
        """Binds the service to the albums collection.

        Args:
            albums (Albums): the collection to summarize.
        Returns:
            AlbumsSummary: the service object.
        """
        s._name = 'summary'
        s.albums = albums
        s.blobs = albums.blobs
        s.conf = albums.conf
        s.log = albums.log
        s.lock = albums.lock

    def name(s):
        return s._name

    def saveLinkMap(s):
        """Writes the blob -> albums link map (.cache/linkmap.json).

        Returns:
            dict: the map that was written.
        """
        # 13.2.6: blob hash -> folders where the blob is used
        links = {}
        display = {}
        with s.albums.lock:
            for folder in s.albums.albums.values():
                disp = display.get(folder.path())
                if disp is None:
                    disp = s.albums.displayPath(folder.path())
                    display[folder.path()] = disp
                for linkName, blobName in folder.links.items():
                    hash = blobName.split('.')[0]
                    links.setdefault(hash, []).append(
                        {'path': folder.path(), 'name': folder.title(),
                         'displayPath': disp, 'linkName': linkName})
            try:
                s.albums.writeJson(s.albums.linkMapPath(),
                            {'links': links, 'updated': now()})
            except Exception as e:
                s.albums.log.err("can't write linkmap: %s" % e)
        return links

    def linkMap(s, rebuild=False):
        """The blob -> albums link map (from the cache or rebuilt).

        Args:
            rebuild (bool): ignore the cache file.
        Returns:
            dict: blob hash -> list of album paths.
        """
        if not rebuild:
            data = s.albums._readJson(s.albums.linkMapPath(), renameBroken=False)
            if (isinstance(data, dict) and
                    isinstance(data.get('links'), dict)):
                return data['links']
        return s.albums.saveLinkMap()

    def videosTop(s, limit=20, access=None):
        """The heaviest video files of the storage (13.2).

        Args:
            limit (int): how many rows to return.
            access (AlbumsAccess or None): the visibility rules.
        Returns:
            list: the rows sorted by size, heaviest first.
        """
        # 13.2: the heaviest video files of blob_video/. A long task
        # may hold Albums.lock: then the last snapshot is returned.
        limit = int(limit)
        if not s.albums._snapshotLock():
            cached = s.albums._snapshotCached('videosTop', None, limit)
            return cached if cached is not None else []
        try:
            snapshot = list(s.albums.blobs.physicalVideo.items())
        finally:
            s.albums.lock.release()
        rows = []
        for hash, blobName in snapshot:
            path = s.albums.blobs.blobPath(blobName, kind='video')
            try:
                size = os.path.getsize(path)
            except OSError:
                continue
            meta = s.albums.blobs.meta(hash, kind='video')
            rows.append(s.videoRow(hash, blobName, meta, size))
        rows.sort(key=lambda row: row['size'], reverse=True)
        rows = rows[:limit]
        if rows:
            linkmap = s.albums.linkMap()
            for row in rows:
                folders = linkmap.get(row['hash'], [])
                row['folderCount'] = len(folders)
                # 17.16: every folder carries its breadcrumbs: the path
                # in the status page is a chain of links, a click on any
                # level opens that album
                shown = []
                for item in folders[:3]:
                    entry = dict(item) if isinstance(item, dict) else {
                        'path': str(item), 'name': str(item)}
                    folder = s.albums.albums.get(entry.get('path') or '')
                    entry['breadcrumbs'] = (folder.breadcrumbs()
                                            if folder is not None else [])
                    shown.append(entry)
                row['folders'] = shown
                row['foldersMore'] = max(len(folders) - 3, 0)
        s.albums._snapshotStore('videosTop', rows, None, limit)
        return rows

    def videoRow(s, hash, blobName, meta, size):
        """One row of the heaviest video files list (13.2).

        The row carries everything the video viewer of that page needs
        (12.8): the direct address of the file (/photos/<hash>.<ext>),
        the codec, the container, the size of the frame and the date of
        the recording, so a video opened from «Статус» is shown and
        copied exactly like one opened from an album.

        Args:
            hash (str): the sha256 hash of the blob.
            blobName (str): the file name of the blob (<hash>.<ext>).
            meta (dict): the metadata of the blob.
            size (int): the size of the file in bytes.
        Returns:
            dict: the JSON row of the video.
        """
        ext = os.path.splitext(blobName)[1].lstrip('.')
        info = meta.get('video')
        if not isinstance(info, dict):
            info = {}
        return {'hash': hash, 'blob': blobName, 'kind': 'video',
                'name': meta.get('origName') or blobName,
                'origName': meta.get('origName') or blobName,
                'url': '/api/media/%s' % hash,
                # 11.13: the direct address of the file (its blob name)
                'blobUrl': '/photos/%s' % blobName,
                'size': size,
                'duration': meta.get('duration'),
                'added': meta.get('added'),
                'poster': s.albums.posterUrl(hash),
                'description': meta.get('description', ''),
                'tags': meta.get('tags', []),
                'width': meta.get('width'),
                'height': meta.get('height'),
                'codec': meta.get('codec'),
                # 12.8: the caption of the viewer names the container
                'container': s.blobs.videoContainer(meta, ext),
                'hasMeta': bool(info),
                'dateRecorded': info.get('dateRecorded'),
                'cameraMake': info.get('cameraMake'),
                'cameraModel': info.get('cameraModel'),
                'folders': [], 'folderCount': 0}

    def heavyFolders(s, limit=10, access=None):
        """The albums with the largest total video size (D4).

        Args:
            limit (int): how many rows to return.
            access (AlbumsAccess or None): the visibility rules.
        Returns:
            list: the rows sorted by size, heaviest first.
        """
        # D4: the heaviest folders by total video size
        access = s.albums.accessFor(access)
        limit = int(limit)
        if not s.albums._snapshotLock():
            cached = s.albums._snapshotCached('heavyFolders', access, limit)
            return cached if cached is not None else []
        try:
            folders = list(s.albums.albums.values())
        finally:
            s.albums.lock.release()
        rows = []
        for folder in folders:
            if not access.visible(folder):
                continue
            size = s.albums.albumVideoSize(folder, access)
            if not size:
                continue
            rows.append({'path': folder.path(), 'name': folder.title(),
                         'displayPath': s.albums.displayPath(folder.path()),
                         'size': size})
        rows.sort(key=lambda row: row['size'], reverse=True)
        rows = rows[:limit]
        s.albums._snapshotStore('heavyFolders', rows, access, limit)
        return rows

    # ----- archive sources (14.3) -----

    def blobSize(s, kind='photo'):
        """The total size of the blobs of one kind.

        Args:
            kind (str): 'photo' or 'video'.
        Returns:
            int: bytes of the physical blobs.
        """
        path = "%s/metadata.json" % s.albums.blobDirPath(kind)
        data = s.albums._readJson(path, renameBroken=False)
        if isinstance(data, dict) and isinstance(data.get('size'), int):
            return data['size']
        total = 0
        for name in s.albums.blobs.physicalFor(kind).values():
            try:
                total += os.path.getsize(s.albums.blobs.blobPath(name, kind=kind))
            except OSError:
                pass
        return total

    def saveStatsSnapshot(s, force=False):
        """Stores the daily storage sizes (.cache/stats.json, 12.x).

        Args:
            force (bool): rewrite the row of today.
        Returns:
            dict: the history as it was written.
        """
        # 12.x/D42: daily snapshot of the storage sizes (.cache/stats.json)
        path = s.albums.statsPath()
        today = datetime.date.today().isoformat()
        data = s.albums._readJson(path, renameBroken=False)
        if not isinstance(data, dict):
            data = {}
        history = data.get('history')
        if not isinstance(history, list):
            history = []
        if history and history[-1].get('date') == today:
            if not force:
                return data
        row = {'date': today,
               'photos': {'count': len(s.albums.blobs.physical),
                          'size': s.albums.blobSize('photo')},
               'videos': {'count': len(s.albums.blobs.physicalVideo),
                          'size': s.albums.blobSize('video')}}
        if history and history[-1].get('date') == today:
            history[-1] = row
        else:
            history.append(row)
        data = {'history': history[-90:], 'updated': now()}
        try:
            s.albums.writeJson(path, data)
        except Exception as e:
            s.albums.log.err("can't write stats snapshot: %s" % e)
        return data

    def statusWarnings(s, free, limit, videoSize):
        """The quota and disk space warnings of the status page (6.4.1).

        Args:
            free (int): free bytes on the file system.
            limit (int): the video quota in bytes (0 — none).
            videoSize (int): the size of the video blobs.
        Returns:
            list: warning rows {level, code, text}.
        """
        # 6.4.1: quota and free disk space threshold warnings
        rows = []
        if limit:
            percent = int(videoSize * 100 / limit)
            warnPercent = confInt(s.albums.conf.photoalbum, 'videoWarnPercent',
                                  80)
            if videoSize >= limit:
                rows.append({'level': 'error', 'code': 'videoQuotaFull',
                             'text': 'квота видео исчерпана, новые '
                                     'видео не загружаются'})
            elif warnPercent and percent >= warnPercent:
                rows.append({
                    'level': 'warning', 'code': 'videoQuota',
                    'text': 'видео занимает %d%% квоты (%s из %s)' % (
                        percent, humanSize(videoSize),
                        humanSize(limit))})
        reserve = s.albums.blobs.reserve()
        if reserve and free is not None:
            if free < reserve:
                rows.append({
                    'level': 'error', 'code': 'diskNoReserve',
                    'text': 'на диске нет резерва, загрузка остановлена: '
                            'свободно %s' % humanSize(free)})
            elif free < reserve * 2:
                rows.append({
                    'level': 'warning', 'code': 'diskLow',
                    'text': 'на диске заканчивается место: свободно %s' % (
                        humanSize(free))})
        return rows

    def summary(s, access=None):
        """The storage summary of the "Status" page (13.1).

        Args:
            access (AlbumsAccess or None): the visibility rules.
        Returns:
            dict: counters, sizes, quota, disk, warnings.
        """
        # D8: folder and album counters count only objects visible to the
        # user; physical blob counters describe the whole storage.
        # While a long task holds Albums.lock the last snapshot is
        # returned, so the status page keeps working.
        # 21.5: the summary walks every link of every visible album
        # (~6000 links, 0.4 s on the server) and the status page asks
        # for it every 3 s; the answer is kept for SUMMARY_TTL seconds
        # per access, so polling stays cheap and the counters are never
        # older than a few seconds
        access = s.albums.accessFor(access)
        stamp = s.storageStamp()
        cached = s.albums._snapshotCached('summary', access)
        if isinstance(cached, tuple) and len(cached) == 3 and \
                cached[1] == stamp and \
                time.time() - cached[0] < AlbumsSummary.SUMMARY_TTL:
            return cached[2]
        if not s.albums._snapshotLock():
            return cached[2] if isinstance(cached, tuple) and \
                len(cached) == 3 else {}
        try:
            photoCount = len(s.albums.blobs.physical)
            videoCount = len(s.albums.blobs.physicalVideo)
            photoSize = s.albums.blobSize('photo')
            videoSize = s.albums.blobSize('video')
            visibleFolders = [f for f in list(s.albums.albums.values())
                              if access.visible(f)]
            folderCount = len(visibleFolders)
            albumCount = 0
            for folder in visibleFolders:
                if any(access.photoVisible(folder, linkName)
                       for linkName in folder.links):
                    albumCount += 1
            folderWarnings = list(s.albums.warnings)
        finally:
            s.albums.lock.release()
        limit = s.albums.blobs.quotaLimit()
        percent = 0
        if limit:
            percent = min(int(videoSize * 100 / limit), 100)
        free = s.albums.blobs.freeSpace()
        warnings = s.albums.statusWarnings(free, limit, videoSize)
        for text in folderWarnings[:50]:
            # 17.10: the path of the bad file or folder is the absolute
            # one (from the storage root), the status page shows it in
            # a frame with a copy button
            warnings.append({'level': 'warning', 'code': 'actualize',
                             'text': str(text),
                             'path': getattr(text, 'path', '') or ''})
        total = s.albums.blobs.diskTotal()
        result = {'blobCount': photoCount + videoCount,
                'blobSize': photoSize + videoSize,
                'blobPhotoSize': photoSize,
                'blobVideoSize': videoSize,
                'photos': {'count': photoCount, 'size': photoSize},
                'videos': {'count': videoCount, 'size': videoSize,
                           'limit': limit, 'percent': percent},
                'freeSpace': free,
                'freeSpaceText': (humanSize(free) if free is not None
                                  else ''),
                'reserve': s.albums.blobs.reserve(),
                'diskTotal': total,
                'diskSize': total,
                'folderCount': folderCount,
                'foldersCount': folderCount,
                'albumCount': albumCount,
                'albumsCount': albumCount,
                  'warningsCount': len(warnings),
                  'warnings': warnings[:100]}
        s.albums._snapshotStore('summary',
                                (time.time(), s.storageStamp(), result),
                                access)
        return result

    def storageStamp(s):
        """A cheap stamp of the storage state (21.5).

        The summary is cached for a few seconds, but must not stay stale
        after the storage changed: the stamp changes with every metadata
        write (AlbumsBlobs.metaCacheClear bumps its generation), with the
        number of blobs and with the number of albums. Comparing it costs
        nothing (all of it is in memory).

        Returns:
            tuple: the counters of the storage state.
        """
        blobs = s.albums.blobs
        return (getattr(blobs, '_metaGen', 0), len(blobs.physical),
                len(blobs.physicalVideo), len(s.albums.albums),
                len(s.albums.warnings))



    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())
