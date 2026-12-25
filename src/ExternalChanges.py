import json
import os

from Task import Task
from common import now


class ExternalChanges():
    # 13.9: storage changes made from the outside (rsync from a client,
    # files copied into albums/). A client puts an actualize request
    # file into .cache after sending its files; the server checks it every
    # INTERVAL milliseconds and starts "Actualize".
    """The watcher of the changes made outside the program (13.9).

    A periodic task: every couple of seconds it looks for the
    .cache/actualize.request file (put there by a client after a
    synchronisation) and starts the actualization when no other task
    is running, so files copied into albums/ appear by themselves.
    The same check reads the lock file of a running client
    synchronization (.cache/sync.lock): while it is fresh the site is
    closed, and it opens by itself when the file is gone or its moment
    has passed (17.10).
    """
    REQUEST_NAME = 'actualize.request'
    # 17.10: the heartbeat of a client synchronization
    LOCK_NAME = 'sync.lock'
    INTERVAL = 2000

    def __init__(s, pa):
        """Creates the object.

        Args:
            pa (Application): the application object: config, log, users,
                             albums, status and the UI
        """
        s._name = 'externalChanges'
        s.pa = pa
        s.log = pa.log
        s.task = None

    def name(s):
        return s._name

    def taskName(s):
        """Returns the task name.
        Returns:
            str: the task name
        """
        return 'external_changes'

    def requestPath(s):
        """Returns the request path.
        Returns:
            str: the request path
        """
        return os.path.join(s.pa.albums.cacheDirPath(),
                            ExternalChanges.REQUEST_NAME)

    def lockPath(s):
        """The path of the lock file of a client synchronization.

        Returns:
            str: "<storage>/.cache/sync.lock".
        """
        return os.path.join(s.pa.albums.cacheDirPath(),
                            ExternalChanges.LOCK_NAME)

    def readLock(s):
        """Reads the lock file of a client synchronization (17.10).

        Returns:
            dict or None: the content of the file (until, started,
                title, host), None when there is no file or it is
                broken.
        """
        path = s.lockPath()
        if not os.path.isfile(path):
            return None
        try:
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def checkSyncLock(s):
        """Applies the lock file of a client synchronization (17.10).

        The lock file is a heartbeat: while its "until" moment is in
        the future the site stays closed, when the file is gone or the
        moment has passed the site opens at once.

        Returns:
            bool: True when the site is closed by the lock.
        """
        status = getattr(s.pa, 'status', None)
        if status is None:
            return False
        lock = s.readLock()
        if lock is None:
            status.clearSyncLock()
            return False
        try:
            until = int(lock.get('until') or 0)
        except (TypeError, ValueError):
            until = 0
        if until <= now():
            status.clearSyncLock()
            return False
        status.setSyncLock(until, started=lock.get('started'),
                           title=lock.get('title'), host=lock.get('host'))
        return True

    def start(s):
        """Starts the object.
        """
        if s.task is not None:
            return
        old = Task.taskByName('periodic_task_%s' % s.taskName())
        if old is not None:
            try:
                old.remove()
            except Task.Err:
                pass
        s.task = Task.setPeriodic(s.taskName(), ExternalChanges.INTERVAL,
                                  s.tickSafe)

    def stop(s):
        """Stops the object.
        """
        if s.task is None:
            return
        try:
            s.task.remove()
        except Task.Err as e:
            s.log.err("can't stop %s: %s" % (s.taskName(), e))
        s.task = None

    def tickSafe(s):
        """Returns the tick safe.
        """
        try:
            s.tick()
        except Exception as e:
            s.log.err("external changes check error: %s" % e)

    def tick(s):
        """Returns the tick.
        Returns:
            bool: True or False: the answer of the check "tick"
        """
        # One check step: the lock of a client synchronization is
        # applied first (17.10), then, when a request file exists and
        # no other task is running, the request is removed and
        # "Actualize" is started. Returns True when the actualize task
        # was started.
        s.checkSyncLock()
        path = s.requestPath()
        if not os.path.isfile(path):
            return False
        status = getattr(s.pa, 'status', None)
        if status is None or status.isRunning() or \
                status.syncLock() is not None:
            return False
        try:
            os.remove(path)
        except OSError as e:
            s.log.err("can't remove %s: %s" % (path, e))
            return False
        s.log.info("external changes: storage changed from outside, "
                   "starting actualize")
        try:
            status.startActualize()
        except Exception as e:
            s.log.err("can't start actualize: %s" % e)
            return False
        return True



    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())
