import os
import threading
from Syslog import *
from HttpServer import *
from ConfPhotoAlbum import *
from Task import *
from Users import Users
from Albums import Albums
from Audit import Audit
from Status import Status
from ExternalChanges import ExternalChanges
from Ui import Ui
from Exceptions import *


class PhotoAlbum():
    def __init__(s, startUi=True):
        s.log = Syslog("PhotoAlbum")
        s.conf = ConfPhotoAlbum()
        storageDir = s.conf.photoalbum['storageDir']
        try:
            os.makedirs(storageDir, exist_ok=True)
        except OSError as e:
            s.log.err("can't create storage dir %s: %s" % (storageDir, e))
        s.users = Users(s)
        s.albums = Albums(s)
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
        s.status = Status(s)
        # 13.9: the server picks up changes made from the outside
        # (for example, after a client synchronisation)
        s.externalChanges = ExternalChanges(s)
        s.externalChanges.start()
        # 8.7: blobs without exif/video metadata are filled in
        # the background at start (the task is not started when there is
        # nothing to read)
        s.status.startMetaFillIfNeeded()
        s.ui = Ui(s) if startUi else None


    def __repr__(s):
        text = "PhotoAlbum\n"
        text += "  users: %d\n" % len(s.users.list)
        text += "  folders: %d\n" % len(s.albums.folders)
        text += "  blobs: %d\n" % len(s.albums.blobs.physical)
        return text


    def destroy(s):
        print("destroy\n")
        if getattr(s, 'externalChanges', None):
            s.externalChanges.stop()
        if s.ui:
            s.ui.httpServer.destroy()
