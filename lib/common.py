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


# Binary units of the sizes from kilobytes up (12.2): the unit is picked
# by the thresholds below 1 MB -> KB, below 1 GB -> MB and so on
SIZE_UNITS = ('КБ', 'МБ', 'ГБ', 'ТБ', 'ПБ', 'ЭБ')


def publicSiteUrl(value):
    """The public address of the site from the configuration (19.10).

    web_public_url of configs/http_server.conf: "https://album.sr90.org"
    or just "album.sr90.org" (then https is assumed). The address is
    what the pages put into the links they copy and into the og-tags of
    a link preview.

    Args:
        value (str): the value of the setting ("" or None when unset).
    Returns:
        str: the address without a trailing slash, "" when unset.
    """
    text = str(value or '').strip()
    while text.endswith('/'):
        text = text[:-1]
    if text and '://' not in text:
        text = 'https://' + text
    return text


def humanSize(size):
    """Formats a size in the binary units with one decimal place (12.2).

    The unit is picked by the thresholds: below 1 MB the size is in
    kilobytes, below 1 GB in megabytes, below 1 TB in gigabytes and so
    on up to exabytes; the value is rounded to tenths, and a value that
    rounds up to 1024.0 moves to the next unit (so "1024.0 КБ" is never
    printed). This is the only size format of the project: the same rule
    is implemented by formatSize in www/js/common.js.

    Args:
        size (int): the size in bytes; None, a text and negative values
            are read as 0.
    Returns:
        str: the size with its unit, for example "12.5 КБ", "1.4 МБ".
    """
    try:
        size = int(size)
    except (TypeError, ValueError):
        size = 0
    if size < 0:
        size = 0
    value = size / 1024.0
    index = 0
    while True:
        rounded = round(value, 1)
        if rounded < 1024 or index == len(SIZE_UNITS) - 1:
            return "%.1f %s" % (rounded, SIZE_UNITS[index])
        value = rounded / 1024.0
        index += 1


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
