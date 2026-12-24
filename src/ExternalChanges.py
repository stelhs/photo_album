import os

from Task import Task


class ExternalChanges():
    # 13.9: storage changes made from the outside (rsync from a client,
    # files copied into albums/). A client puts an actualize request
    # file into .cache after sending its files; the server checks it every
    # INTERVAL milliseconds and starts "Actualize".
    REQUEST_NAME = 'actualize.request'
    INTERVAL = 2000

    def __init__(s, pa):
        s.pa = pa
        s.log = pa.log
        s.task = None

    def taskName(s):
        return 'external_changes'

    def requestPath(s):
        return os.path.join(s.pa.albums.cacheDirPath(),
                            ExternalChanges.REQUEST_NAME)

    def start(s):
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
        if s.task is None:
            return
        try:
            s.task.remove()
        except Task.Err as e:
            s.log.err("can't stop %s: %s" % (s.taskName(), e))
        s.task = None

    def tickSafe(s):
        try:
            s.tick()
        except Exception as e:
            s.log.err("external changes check error: %s" % e)

    def tick(s):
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
