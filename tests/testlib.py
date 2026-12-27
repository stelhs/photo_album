# -*- coding: utf-8 -*-
# Shared helpers for the standalone test scripts:
# - pick free TCP ports (PA_TEST_PORT / PA_HTTP_TEST_PORT override);
# - prepare an isolated working directory with symlinks to the project;
# - start Application in-process and talk to it over HTTP;
# - simple check() counter and waiters for background tasks.
#
# The test scripts run as separate processes and never touch the real
# storage/ directory.
import http.client
import json
import os
import re
import shutil
import socket
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HERE = os.path.dirname(os.path.abspath(__file__))


def port_free(port):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(('127.0.0.1', int(port)))
        return True
    except OSError:
        return False
    finally:
        s.close()


def pick_ports(count=1, default=None, env_name=None):
    # Base port for a test. An explicit environment variable wins;
    # otherwise the preferred default is used while it is free; if it
    # is busy (a stale test server), the next free block is taken.
    if env_name and os.environ.get(env_name):
        base = int(os.environ[env_name])
        return [base + i for i in range(count)]
    if default:
        for base in range(int(default), int(default) + 300):
            if all(port_free(base + i) for i in range(count)):
                return [base + i for i in range(count)]
    for _ in range(300):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.bind(('127.0.0.1', 0))
        base = s.getsockname()[1]
        s.close()
        if all(port_free(base + i) for i in range(count)):
            return [base + i for i in range(count)]
    raise RuntimeError('no free TCP ports found')


def pick_port(default=None, env_name=None):
    return pick_ports(1, default=default, env_name=env_name)[0]


# 7.2: the configuration files of the project
CONF_FILES = ('photoalbum.conf', 'http_server.conf', 'users.conf',
              'sync.conf')


def prepare_work(work, port=None, confHook=None):
    # Working directory for a test server: symlinks to the project code
    # plus a private config and storage. Returns the port actually used.
    if port is None:
        port = pick_port()
    os.makedirs(work, exist_ok=True)
    for name in ('lib', 'src', 'www', 'certs'):
        src = os.path.join(ROOT, name)
        if not os.path.exists(src):
            continue
        dst = os.path.join(work, name)
        if os.path.islink(dst) or os.path.isfile(dst):
            os.remove(dst)
        elif os.path.isdir(dst):
            shutil.rmtree(dst)
        os.symlink(src, dst)
    dst = os.path.join(work, 'photoalbum.py')
    if os.path.islink(dst) or os.path.isfile(dst):
        os.remove(dst)
    os.symlink(os.path.join(ROOT, 'photoalbum.py'), dst)
    # 7.2: the samples of the configuration live in def_configs/ (the
    # real configs/ of the owner is a separate repository); every file
    # is copied into the work dir and patched there
    parts = {}
    for name in CONF_FILES:
        src = os.path.join(ROOT, 'def_configs', name)
        if not os.path.isfile(src):
            continue
        with open(src, encoding='utf-8') as f:
            text = f.read()
        if name == 'http_server.conf':
            text = re.sub(r'"web_host"\s*:\s*"[^"]*"',
                          '"web_host": "127.0.0.1"', text, count=1)
            text = re.sub(r'"web_port"\s*:\s*\d+',
                          '"web_port": %d' % int(port), text, count=1)
        if name == 'photoalbum.conf':
            # 27.x: the storage of a test is always its own directory
            # inside the work dir. The real config of a server points to
            # an absolute storage (for example /storage/photo_album):
            # copying it as it is would make a test change the real
            # photo archive.
            text = re.sub(r'"storageDir"\s*:\s*"[^"]*"',
                          '"storageDir": "storage"', text, count=1)
            # 27.x: the reserve of free disk space is a setting of a
            # production server (1 GB by default); a test must not
            # depend on the free space of the machine it runs on (a
            # tmpfs /tmp may be smaller). The tests that need a full
            # disk fake shutil.disk_usage themselves.
            text = re.sub(r'"minFreeDiskSpace"\s*:\s*\d+',
                          '"minFreeDiskSpace": 0', text, count=1)
        if confHook is not None:
            text = confHook(text)
        checkWorkPaths(text, work)
        parts[name] = text
    confDir = os.path.join(work, 'configs')
    os.makedirs(confDir, exist_ok=True)
    for name, text in parts.items():
        with open(os.path.join(confDir, name), 'w', encoding='utf-8') as f:
            f.write(text)
    with open(os.path.join(work, '.configs_dir'), 'w',
              encoding='utf-8') as f:
        f.write(confDir + os.sep)
    shutil.rmtree(os.path.join(work, 'storage'), ignore_errors=True)
    return port


def checkWorkPaths(conf, work):
    # Guard: every path of the storage in the test config must live inside
    # the work directory of the test. Raises RuntimeError when a key points
    # outside (a test would touch the real storage of the machine).
    workAbs = os.path.abspath(work)
    for key in ('storageDir', 'storagePath'):
        found = re.search(r'"%s"\s*:\s*"([^"]*)"' % key, conf)
        if not found or not found.group(1):
            continue
        path = os.path.abspath(os.path.join(workAbs, found.group(1)))
        if path != workAbs and not path.startswith(workAbs + os.sep):
            raise RuntimeError(
                'test config points "%s" outside the work dir: %s '
                '(work dir: %s)' % (key, path, workAbs))


def start_photoalbum(work, port=None, startUi=True, confHook=None):
    # Prepare the isolated work dir, import Application from it and
    # start the application. Returns (pa, port).
    port = prepare_work(work, port=port, confHook=confHook)
    os.chdir(work)
    for path in (os.path.join(work, 'lib'), os.path.join(work, 'src')):
        if path not in sys.path:
            sys.path.insert(0, path)
    from Application import Application
    pa = Application(startUi=startUi)
    if startUi:
        port = int(pa.conf.photoalbum['web_port'])
    return pa, port


def read_bytes(path):
    with open(path, 'rb') as f:
        return f.read()


def read_json(path):
    with open(path, encoding='utf-8') as f:
        return json.load(f)


def write_bytes(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as f:
        f.write(data)


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False)


def dir_names(path):
    try:
        return sorted(os.listdir(path))
    except OSError:
        return []


class Checker():
    def __init__(s):
        s.count = 0
        s.failed = []

    def check(s, name, cond, extra=''):
        s.count += 1
        if cond:
            print('ok   %s' % name)
        else:
            s.failed.append(name)
            print('FAIL %s %s' % (name, str(extra)[:500]))

    def section(s, name):
        print('')
        print('--- %s ---' % name)

    def finish(s, title='checks'):
        print('')
        print('%s: %d, failed: %d' % (title, s.count, len(s.failed)))
        for name in s.failed:
            print('  FAILED: %s' % name)
        sys.stdout.flush()
        os._exit(1 if s.failed else 0)


class Client():
    def __init__(s, port, timeout=60):
        s.port = int(port)
        s.timeout = timeout
        s.cookie = ''
        s._cookies = {}

    def cookieStore(s):
        """The map of the cookies of the client (18.1).

        Returns:
            dict: the name of a cookie -> its value.
        """
        return s._cookies


    def cookieTake(s, r):
        """Remembers every Set-Cookie pair of the answer (18.1).

        A login answer sets two cookies (authCode and paDevice), so the
        client keeps a map and sends all of them back.

        Args:
            r (http.client.HTTPResponse): the answer of the server.
        Returns:
            None: the method changes the stored cookies.
        """
        store = s.cookieStore()
        for key, val in r.getheaders():
            if key.lower() != 'set-cookie':
                continue
            pair = val.split(';')[0]
            if '=' not in pair:
                continue
            name = pair.split('=', 1)[0].strip()
            store[name] = pair.split('=', 1)[1].strip()
        s.cookie = '; '.join('%s=%s' % (k, v) for k, v in store.items())


    def req(s, method, path, body=None, headers=None, csrf=True):
        conn = http.client.HTTPConnection('127.0.0.1', s.port,
                                          timeout=s.timeout)
        h = dict(headers or {})
        if csrf:
            h.setdefault('X-Requested-With', 'XMLHttpRequest')
        if s.cookie:
            h['Cookie'] = s.cookie
        raw = None
        if body is not None:
            if isinstance(body, (dict, list)):
                raw = json.dumps(body).encode('utf-8')
                h.setdefault('Content-Type', 'application/json')
            elif isinstance(body, bytes):
                raw = body
            else:
                raw = str(body).encode('utf-8')
        conn.request(method, path, body=raw, headers=h)
        r = conn.getresponse()
        data = r.read()
        s.cookieTake(r)
        hdrs = {}
        for k, v in r.getheaders():
            hdrs[k.lower()] = v
        conn.close()
        return r.status, hdrs, data

    def json(s, method, path, body=None, **kw):
        st, hdrs, data = s.req(method, path, body, **kw)
        try:
            out = json.loads(data.decode('utf-8'))
        except Exception:
            out = {'_raw': data[:300]}
        return st, out

    def login(s, login='admin', password='admin'):
        return s.json('POST', '/api/login',
                      {'login': login, 'password': password}, csrf=False)


def wait_idle(client, timeout=30):
    end = time.time() + timeout
    out = None
    while time.time() < end:
        st, out = client.json('GET', '/api/task')
        if st == 200 and not out.get('maintenance'):
            return out
        time.sleep(0.05)
    return out


def wait_archive(client, archive_id, token=None, timeout=30):
    # Wait until an archive is ready/error/cancelled. token - public
    # share token; without it the authorized /api/archives list is used.
    end = time.time() + timeout
    row = None
    while time.time() < end:
        if token:
            st, out = client.json(
                'GET', '/api/share/%s/archive/%s' % (token, archive_id))
            row = out.get('archive') or {}
        else:
            st, out = client.json('GET', '/api/archives')
            rows = [r for r in (out.get('archives') or [])
                    if r.get('id') == archive_id]
            row = rows[0] if rows else {}
        if row.get('state') in ('ready', 'error', 'cancelled'):
            return row
        time.sleep(0.05)
    return row or {}
