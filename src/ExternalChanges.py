import hmac
import json
import os
import secrets

from common import now


class ExternalChanges():
    # 13.9: storage changes made from the outside (rsync from a client,
    # files copied into albums/). There is NO timer: the checks run at
    # the HTTP requests of the site and by the explicit POST request of
    # the sync client, so a manual copy is never touched in the middle
    # of the work.
    """The gate of the storage changes made outside the program (13.9).

    The files that come from outside (a client synchronization, a
    manual copy into albums/) are picked up only when somebody asks
    for it - there is no periodic task that scans or actualizes the
    storage behind the user's back:

      * ``check()`` runs at every HTTP request of the site (the request
        guard): it applies the lock file of a running client
        synchronization (.cache/sync.lock, 17.10) and starts
        "Actualize" when a client left the actualize request
        (.cache/actualize.request, 13.9);
      * ``request()`` is the explicit request of the sync client over
        HTTP (POST /api/actualize/request with the key of the storage,
        13.9.2): it does the same at once, so the server pulls the
        changes in right after the synchronization.

    While the lock is fresh the site is closed, and it opens by itself
    when the file is gone or its moment has passed (17.10): the
    watchdog needs no timer either.
    """
    REQUEST_NAME = 'actualize.request'
    # 17.10: the heartbeat of a client synchronization
    LOCK_NAME = 'sync.lock'
    # 13.9.2: the key and the address the client asks for actualization
    KEY_NAME = 'actualize.json'
    HEADER = 'X-Actualize-Key'

    def __init__(s, pa):
        """Creates the object.

        Args:
            pa (Application): the application object: config, log, users,
                             albums, status and the UI
        """
        s._name = 'externalChanges'
        s.pa = pa
        s.log = pa.log
        s.server = {}

    def name(s):
        return s._name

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

    def keyPath(s):
        """The path of the file with the key of the storage (13.9.2).

        The file keeps what a sync client needs to ask this server for
        the actualization over HTTP: the key and the address of the
        site (the client reads it over its SSH channel).

        Returns:
            str: "<storage>/.cache/actualize.json".
        """
        return os.path.join(s.pa.albums.cacheDirPath(),
                            ExternalChanges.KEY_NAME)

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

    def lockDeadline(s, lock, mtime):
        """When the lock of a client synchronization ends (17.10).

        The clock of the client cannot be trusted (a laptop may be a
        minute behind: its "until" would close the site for a minute
        less than the heartbeat promises and the site would open
        between two heartbeats). So the deadline is counted from the
        moment the lock file came: the file modification time on this
        server plus the ttl the client asked for. An old client that
        sends only "until" gets the ttl from until minus started (that
        difference does not depend on the clock of the client).

        Args:
            lock (dict): the content of the lock file: until, ttl,
                started, title, host.
            mtime (float): the modification time of the lock file on
                this server.
        Returns:
            int: unix time when the lock ends without a new heartbeat.
        """
        status = getattr(s.pa, 'status', None)
        limit = getattr(status, 'SYNC_LOCK_MAX', 600) if status else 600
        try:
            ttl = int(lock.get('ttl') or 0)
        except (TypeError, ValueError):
            ttl = 0
        if ttl <= 0:
            # an old client knows no ttl: until minus started is the
            # same number of seconds on any clock (a broken file with
            # a nonsense "started" falls back to a minute)
            try:
                until = int(lock.get('until') or 0)
                started = int(lock.get('started') or 0)
            except (TypeError, ValueError):
                until = started = 0
            if started > 1000000000 and until > started:
                ttl = until - started
        if ttl <= 0:
            ttl = 60
        ttl = max(5, min(int(ttl), int(limit)))
        return int(mtime) + ttl

    def checkSyncLock(s):
        """Applies the lock file of a client synchronization (17.10).

        The lock file is a heartbeat: while it is fresh (the file came
        not longer than its ttl ago) the site stays closed, when the
        file is gone or the heartbeat is old the site opens at once.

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
            mtime = os.path.getmtime(s.lockPath())
        except OSError:
            status.clearSyncLock()
            return False
        until = s.lockDeadline(lock, mtime)
        if until <= now():
            status.clearSyncLock()
            return False
        status.setSyncLock(until, started=lock.get('started'),
                           title=lock.get('title'), host=lock.get('host'))
        return True

    def check(s):
        """Applies the outside changes at an HTTP request (13.9, 17.10).

        Called by the maintenance guard of the site before the handler
        runs: reading a missing file costs one stat, and the site gets
        the lock of a client synchronization at once.

        Returns:
            bool: True when the actualize task was started.
        """
        s.checkSyncLock()
        return s.processRequest()

    def processRequest(s):
        """Starts "Actualize" when a client left the request (13.9).

        The request file is removed and the actualization begins when
        the storage is idle: no task is running and no client holds the
        site lock.

        Returns:
            bool: True when the actualize task was started.
        """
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
        return s.request()

    def request(s):
        """Starts "Actualize" for the storage changes from outside.

        Returns:
            bool: True when the task was started, False when the
                storage is busy or the task cannot be started.
        """
        status = getattr(s.pa, 'status', None)
        if status is None:
            return False
        s.log.info("external changes: storage changed from outside, "
                   "starting actualize")
        try:
            status.startActualize()
        except Exception as e:
            s.log.err("can't start actualize: %s" % e)
            return False
        return True

    # ----- the key and the address for the sync client (13.9.2) -----

    def key(s):
        """The key a sync client shows to ask for actualization.

        The key is made once for the storage and kept in
        .cache/actualize.json: only a machine that may read the storage
        (the client goes there over SSH) knows it.

        Returns:
            str: the secret key of the storage.
        """
        data = s.readKeyFile()
        key = str(data.get('key') or '')
        if key:
            s.server = data
            return key
        key = secrets.token_hex(16)
        s.server = dict(s.server)
        s.server['key'] = key
        s.writeKeyFile()
        return key

    def readKeyFile(s):
        """Reads .cache/actualize.json without creating it.

        Returns:
            dict: the stored key and address, empty when there is none.
        """
        try:
            with open(s.keyPath(), 'r', encoding='utf-8') as f:
                data = json.load(f)
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def writeKeyFile(s):
        """Writes .cache/actualize.json.

        The file is readable by its owner only: the key opens the
        actualization of the storage.

        Returns:
            None: the method writes the file and returns nothing.
        """
        try:
            os.makedirs(s.pa.albums.cacheDirPath(), exist_ok=True)
            with open(s.keyPath(), 'w', encoding='utf-8') as f:
                json.dump(s.server, f)
            os.chmod(s.keyPath(), 0o600)
        except OSError as e:
            s.log.err("can't write %s: %s" % (s.keyPath(), e))

    def setServer(s, port, scheme='http', url=''):
        """Remembers the address of the site and stores the key file.

        The address is what the synchronization client of the storage
        posts its actualization request to (13.9.2). When the site has
        a public address of its own (web_public_url of
        configs/http_server.conf, for example https://album.sr90.org,
        behind a reverse proxy) the full url goes to the key file too:
        the client uses it instead of "scheme://host:port".

        Args:
            port (int): the port the HTTP server listens on.
            scheme (str): "http" or "https".
            url (str): the public address of the site without a
                trailing slash, "" when the site has no name of its own.
        Returns:
            None: the method stores the address and returns nothing.
        """
        s.key()
        s.server['port'] = int(port)
        s.server['scheme'] = str(scheme or 'http')
        if url:
            s.server['url'] = str(url).rstrip('/')
        else:
            s.server.pop('url', None)
        s.writeKeyFile()

    def checkKey(s, value):
        """Checks the key a request brought (13.9.2).

        Args:
            value (str): the value of the X-Actualize-Key header.
        Returns:
            bool: True when the key is the key of this storage.
        """
        expected = s.key()
        given = str(value or '')
        if not expected or not given:
            return False
        return hmac.compare_digest(expected, given)

    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())
