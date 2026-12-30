import os
import threading
from Syslog import *
from HttpServer import *
from ConfPhotoAlbum import *
from Task import *
from Users import Users
from Sync import Sync
from Albums import Albums
from Audit import Audit
from Status import Status
from ExternalChanges import ExternalChanges
from Ui import Ui
from Exceptions import *


class Application():
    """The composition root of the program (27.x).

    The application object (the console name "pa"): it is NOT an album
    and holds no album data. It creates and wires the objects of the
    program in the right order: log, config, users, albums (with the
    blobs and the album tree), audit, status (tasks and the status
    file), the external changes watcher and the UI (the HTTP server).
    Owns start and destroy; the domain work is done by the objects it
    holds (Albums, Album, Album.Photo, Album.Video), the short console
    helpers below only name the common entry points (27.x).
    """

    def __init__(s, startUi=True, progress=None, deferActualize=False):
        """Creates the objects of the program and runs the start-up.

        Args:
            startUi (bool): start the HTTP server (the browser UI).
            progress (callable or None): called with the text of every
                start-up step (photoalbum.py prints it to stdout so the
                user sees what is being started before the console
                prompt).
            deferActualize (bool): 17.9, the owner's requirement: do
                not scan the storage before the HTTP server starts.
                The server answers at once and the actualization runs
                right after as the task of Status: the administrator
                logs in and sees its window with the phases (and can
                stop it). Without the UI the storage is scanned before
                the constructor returns (the console and the tests
                expect the albums to be ready at once).
        Returns:
            Application: the new application.
        """
        s._name = 'application'
        s._progress = progress
        # 17.9: the deferred actualization makes sense only with the UI:
        # without the server nobody could watch the task
        deferActualize = bool(deferActualize) and bool(startUi)
        s.step('starting the photo album')
        s.log = Syslog("Application")
        s.step('loading the configuration')
        s.conf = ConfPhotoAlbum()
        storageDir = s.conf.photoalbum['storageDir']
        try:
            os.makedirs(storageDir, exist_ok=True)
        except OSError as e:
            s.log.err("can't create storage dir %s: %s" % (storageDir, e))
        s.step('storage: %s' % storageDir)
        s.step('loading the users')
        s.users = Users(s)
        if deferActualize:
            s.step('the storage is scanned after the HTTP server starts')
        else:
            s.step('actualizing the albums: %s' % s.albumsDirHint(storageDir))
        s.albums = Albums(s, actualize=not deferActualize)
        s.audit = Audit(s)
        # 4.5.4: the blob directory migration is written to the log and
        # to the audit journal
        migration = getattr(s.albums, 'migration', None)
        if isinstance(migration, dict) and (migration.get('blobFiles') or
                                            migration.get('refs') or
                                            migration.get('renames')):
            s.audit.log(None, 'storageMigrate',
                        str(migration.get('to', '')),
                        details=migration)
            s.log.info("storage migrated: %s" % migration)
        if not deferActualize:
            s.step('albums: %d, photos: %d, videos: %d' % (
                len(s.albums.albums), len(s.albums.blobs.physical),
                len(s.albums.blobs.physicalVideo)))
        s.status = Status(s)
        # 13.9: the server picks up changes made from the outside
        # (for example, after a client synchronisation)
        # 13.9: the changes made from the outside (a client
        # synchronization) are picked up at the explicit request, not
        # by a timer (see ExternalChanges)
        s.externalChanges = ExternalChanges(s)
        s.externalChanges.key()
        # 12.11: the Open Graph pages for the link previews of the
        # messengers (Telegram, Viber, WhatsApp)
        from PreviewPage import PreviewPage
        s.preview = PreviewPage(s)
        if not deferActualize:
            # 8.7: blobs without exif/video metadata are filled in
            # the background at start (the task is not started when there is
            # nothing to read)
            metaTask = s.status.startMetaFillIfNeeded()
            if not metaTask:
                # 12.10: when nothing is left to fill, the conversion of the
                # videos that need it resumes by itself after a restart
                # (todo6 10.5)
                s.status.autoStartVideoConvert('start')
        if startUi:
            s.step('starting the HTTP server')
        s.ui = Ui(s) if startUi else None
        if s.ui:
            s.step('server: %s' % s.ui.httpServer.addr())
        if deferActualize:
            # 17.9: the storage is scanned in the background task of
            # Status: the site is already up (the administrator logs in
            # and watches the phases of the actualization; after it the
            # video conversion starts by itself, see Status._run)
            s.step('starting the actualization in the background')
            try:
                s.status.startActualize()
            except Exception as e:
                s.log.err("can't start the startup actualization: %s" % e)
        s.step('ready')

    def step(s, text):
        """Tells the console about the next start-up step.

        Args:
            text (str): what is being done now (Russian, for the user).
        """
        if s._progress is not None:
            s._progress(text)

    def albumsDirHint(s, storageDir):
        """The folder of the albums of a storage directory.

        Args:
            storageDir (str): the storage directory from the config.
        Returns:
            str: the path of the albums directory.
        """
        return os.path.join(str(storageDir), 'albums')

    # ----- console helpers (27.x: the repository from the python
    # console, see project_architecture.txt) -----

    def album(s, path):
        """An album by its slug path or by its display path.

        Args:
            path (str): "bunkery/granit" or "Бункеры / Гранит".
        Returns:
            Album: the album of the storage.
        Raises:
            FolderNotFound: the album is not in the storage.
        """
        return s.albums.byName(path)

    def createAlbum(s, name, parentPath='', description='', tags=None,
                    createdBy=None):
        """Creates an album (or a subalbum) in the storage.

        Args:
            name (str): the display name of the new album.
            parentPath (str): the album to create inside ('' is the root).
            description (str): what is inside the album.
            tags (list or None): the tags of the album.
            createdBy (int or None): the id of the user of the record.
        Returns:
            Album: the new album.
        """
        return s.albums.createAlbum(parentPath, name, description, tags,
                                     createdBy=createdBy)

    def upload(s, albumPath, filePath, name=None, createdBy=None):
        """Uploads a local file into an album (a photo or a video).

        Args:
            albumPath (str): the album ("bunkery/granit").
            filePath (str): the path of the local file.
            name (str or None): the link name; the file name by default.
            createdBy (int or None): the id of the user of the record.
        Returns:
            AlbumLink: the new link of the album.
        """
        return s.albums.byName(albumPath).addPhoto(filePath, name=name,
                                                   createdBy=createdBy)

    def user(s, name):
        """A user by name, login or id (for console scripts).

        Args:
            name (str or int): the name, login or id of the user.
        Returns:
            UsersUser: the user object.
        """
        return s.users.byName(name)

    def actualize(s, meta=True, background=False, timeout=None):
        """Runs the actualization of the storage.

        Args:
            meta (bool): read exif/video metadata of the blobs too.
            background (bool): run it as the background task of Status
                instead of waiting for it right here.
            timeout (int or None): how long to wait for the task.
        Returns:
            list: the warnings of the actualization (AlbumsWarning
                objects), empty when everything was in place, or the
                state of the task in the background mode.
        """
        if background:
            s.status.startActualize()
            return s.status.wait(timeout)
        return s.albums.actualize(meta=meta)

    def sync(s, timeout=None, background=False):
        """Runs the synchronisation with the paired server (Sync, 10.x).

        Args:
            timeout (int or None): how long to wait for the task.
            background (bool): run it as the background task of Status.
        Returns:
            dict: the sync
        """
        if background:
            s.status.startSync()
            return s.status.wait(timeout)
        return Sync(s).run()

    def integrity(s, background=False, timeout=None):
        """Checks every blob of the storage (sha256 and sizes, 22.3.3).

        Args:
            background (bool): run it as the background task of Status.
            timeout (int or None): how long to wait for the task.
        Returns:
            dict: the integrity
        """
        if background:
            s.status.startIntegrity()
            return s.status.wait(timeout)
        return s.albums.checkIntegrity()

    def stopTasks(s, timeout=15):
        """Stops the background task (metadata fill or another one).

        Args:
            timeout (int): how long to wait for the task to stop.
        Returns:
            dict: the stop tasks
        """
        s.status.stopBackground(timeout=timeout)
        return s.status.state()

    def search(s, query, limit=50, tag=None):
        """Finds albums and media of the whole storage by a text or a tag.

        Args:
            query (str): what to look for (a name, a tag, a description);
                a query that starts with "#" is a tag search (15.5.1).
            limit (int): how many rows of each kind to return.
            tag (str): show only the objects with that tag; None means
                no tag filter.
        Returns:
            dict: folders, photos, videos and their totals.
        """
        return s.albums.search(query, limit=limit, tag=tag)

    def tags(s):
        """The existing tags of the storage with how often they are used.

        Returns:
            list: rows {'name': the tag as it is stored, 'key': the
                comparison text, 'count': how many albums and media
                carry it}, sorted by the key (Albums.tagIndex, 15.5).
        """
        return s.albums.tagIndex()

    def warnings(s):
        """The warnings of the last actualization (bad files and links).

        Returns:
            list: AlbumsWarning objects with the paths they are about.
        """
        return list(s.albums.warnings)

    def statusInfo(s):
        """The current state of the tasks of the application.

        Returns:
            dict: the same answer as the /api/status route.
        """
        return s.status.state()

    def summary(s):
        """The summary of the storage (folders, media, disk, warnings).

        Returns:
            dict: the same answer as the status page.
        """
        return s.albums.summary()

    def name(s):
        return s._name


    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())


    def destroy(s):
        """Stops the background tasks and the HTTP server of the app.
        """
        if s.ui:
            s.ui.httpServer.destroy()
