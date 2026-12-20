import os
import json
import datetime
import threading
from common import *


class Audit():
    # Audit trail of user actions (13.7): JSON Lines file audit.log in
    # the storage root. One machine - one own journal, it is excluded
    # from Unison. Write errors never break the main operation.
    def __init__(s, pa):
        s.pa = pa
        s.syslog = pa.log
        s.lock = threading.RLock()

    def filePath(s):
        return "%s/audit.log" % s.pa.albums.storageDir()

    def timeIso(s):
        return datetime.datetime.now().astimezone().isoformat(
            timespec='seconds')

    def log(s, user, action, target='', details=None, superPrivate=False,
            login=None):
        if user is not None:
            login = user.login()
        entry = {'time': s.timeIso(),
                 'userId': user.id() if user is not None else None,
                 'login': str(login or ''),
                 'action': str(action),
                 'target': str(target or ''),
                 'details': details if details is not None else {}}
        if superPrivate:
            entry['superPrivate'] = True
        line = json.dumps(entry, ensure_ascii=False)
        try:
            with s.lock:
                path = s.filePath()
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, 'a', encoding='utf-8') as f:
                    f.write(line + '\n')
        except Exception as e:
            s.syslog.err("can't write audit log: %s" % e)

    def _parseTime(s, value):
        if value is None or value == '':
            return None
        if isinstance(value, (int, float)):
            return float(value)
        text = str(value).strip()
        try:
            return float(text)
        except ValueError:
            pass
        try:
            if text.endswith('Z'):
                text = text[:-1] + '+00:00'
            return datetime.datetime.fromisoformat(text).timestamp()
        except ValueError:
            return None

    def _rowTime(s, row):
        return s._parseTime(row.get('time'))

    def readAll(s):
        path = s.filePath()
        if not os.path.isfile(path):
            return []
        rows = []
        try:
            content = fileGetContent(path)
        except FileError as e:
            s.syslog.err("can't read audit log: %s" % e)
            return []
        for line in content.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except (ValueError, TypeError):
                continue
            if isinstance(row, dict):
                rows.append(row)
        return rows

    def entries(s, limit=100, offset=0, userId=None, action=None,
                fromT=None, toT=None, access=None):
        # Newest records first. Records about superPrivate operations are
        # hidden from an administrator with the show_superprivate check
        # box turned off (the same rule as for the objects themselves).
        showSuper = access.showSuperprivate() if access is not None else True
        fromTs = s._parseTime(fromT)
        toTs = s._parseTime(toT)
        if userId is not None and str(userId) != '':
            try:
                userId = int(userId)
            except (TypeError, ValueError):
                userId = None
        else:
            userId = None
        action = str(action or '').strip()
        rows = []
        for row in s.readAll():
            if not showSuper and row.get('superPrivate'):
                continue
            if userId is not None and row.get('userId') != userId:
                continue
            if action and row.get('action') != action:
                continue
            rowTs = s._rowTime(row)
            if fromTs is not None and (rowTs is None or rowTs < fromTs):
                continue
            if toTs is not None and (rowTs is None or rowTs > toTs):
                continue
            rows.append(row)
        rows.reverse()
        total = len(rows)
        limit = max(1, min(int(limit), 1000))
        offset = max(0, int(offset))
        return {'entries': rows[offset:offset + limit],
                'total': total,
                'limit': limit,
                'offset': offset}
