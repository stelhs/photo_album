import os

from Task import Task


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
    """
    REQUEST_NAME = 'actualize.request'
    INTERVAL = 2000

    def __init__(s, pa):
        """Creates the object.

        Args:
            pa (PhotoAlbum): the application object: config, log, users,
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
        # One check step: when a request file exists and no other task is
        # running, the request is removed and "Actualize" is started.
        # Returns True when the actualize task was started.
        path = s.requestPath()
        if not os.path.isfile(path):
            return False
        status = getattr(s.pa, 'status', None)
        if status is None or status.isRunning():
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
