import os, math, datetime, time, fnmatch, threading


class FileError(Exception):
    """A file operation failed: missing file, no rights, bad data."""

    def __init__(s, *args):
        """Stores the message of the error.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
        Returns:
            FileError: the new error object.
        """
        super().__init__(*args)
        s._name = type(s).__name__

    def name(s):
        """The class name of the error.

        Returns:
            str: the identifier of the error.
        """
        return s._name

    def __repr__(s):
        return "%s:%s" % (s.name(), str(s))


def filePutContent(filename, data):
    try:
        with open(filename, "w") as f:
            f.write(data)
            f.flush()
    except Exception as e:
        raise FileError("filePutContents(%s) error: %s" % (filename, e)) from e


def fileGetContent(filename):
    try:
        with open(filename, "r") as f:
            data = f.read()
            return data
    except Exception as e:
        raise FileError("fileGetContent(%s) error: %s" % (filename, e)) from e


def fileGetBinary(filename):
    try:
        with open(filename, "rb") as f:
            data = f.read()
            return data
    except Exception as e:
        raise FileError("fileGetBinary(%s) error: %s" % (filename, e)) from e


def filePutAtomic(filename, data, binary=False):
    # Atomic file replace: write into neighbour temporary file, fsync it
    # and rename over target, so a crash never leaves a broken file
    dirName = os.path.dirname(os.path.abspath(filename))
    tmpName = "%s.tmp_%d_%d" % (filename, os.getpid(),
                                threading.get_ident())
    mode = "wb" if binary else "w"
    try:
        os.makedirs(dirName, exist_ok=True)
        with open(tmpName, mode) as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmpName, filename)
        try:
            fd = os.open(dirName, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        except OSError:
            pass
    except Exception as e:
        try:
            if os.path.exists(tmpName):
                os.remove(tmpName)
        except OSError:
            pass
        raise FileError("filePutAtomic(%s) error: %s" % (filename, e)) from e


def humanSize(size):
    # Binary units formatting for the storage sizes (see 12.2 of todo3)
    try:
        size = int(size)
    except (TypeError, ValueError):
        size = 0
    if size < 0:
        size = 0
    gb = 1024 * 1024 * 1024
    tb = gb * 1024
    if size < gb:
        return "%d МБ" % (size // (1024 * 1024))
    if size < tb:
        value = size / gb
        if value >= 100:
            return "%d ГБ" % round(value)
        return "%.1f ГБ" % value
    return "%.2f ТБ" % (size / tb)


def confInt(section, key, default=0):
    # Configuration values may be strings (5.4 of todo3)
    try:
        value = section.get(key, default)
    except Exception:
        return default
    if value is None or value == '':
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def confStr(section, key, default=''):
    try:
        value = section.get(key, default)
    except Exception:
        return default
    if value is None:
        return default
    return str(value).strip()


def wildcardMatch(pattern, string):
    return bool(fnmatch.filter([string], pattern))


def timeDurationStr(duration):
    if duration == None:
        return None
    totalMins = math.floor(duration / 60)
    totalHours = math.floor(totalMins / 60)

    days = math.floor(totalHours / 24)
    hours = totalHours - days * 24
    mins = totalMins - totalHours * 60
    sec = duration - totalMins * 60

    str = "%02d сек." % sec
    if mins:
        str = "%02d:%02d мин." % (mins, sec)
    if hours:
        str = "%02d:%02d:%02d " % (hours, mins, sec)
    if days:
        str = "%dдн. %s" % (days, str)
    return str


def timeDateToStr(timestamp):
    if timestamp == None:
        return None
    d = datetime.datetime.fromtimestamp(timestamp)
    return "%02d.%02d.%04d %02d:%02d:%02d" % (d.day, d.month, d.year, d.hour, d.minute, d.second)


def now():
    return int(time.time())


def nowMs():
    return int(time.time() * 1000)
