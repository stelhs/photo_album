import os
import json
import datetime
import threading
from common import *


class Audit():
    # Audit trail of user actions (13.7): JSON Lines file audit.log in
    # the storage root. One machine - one own journal, it is excluded
    # from Unison. Write errors never break the main operation.
    """The audit journal of the storage (audit.log, 20.x).

    Appends one JSON line per changing operation: who, when, what was
    done and the details; read with filters and pages for the
    administrator. Passwords and tokens are never written; a failure
    to write the journal never breaks the operation itself.
    """
    def __init__(s, pa):
        """Creates the object.

        Args:
            pa (Application): the application object: config, log, users,
                             albums, status and the UI
        """
        s._name = 'audit'
        s.pa = pa
        s.syslog = pa.log
        s.lock = threading.RLock()

    def name(s):
        return s._name

    def filePath(s):
        """Returns the file path.
        Returns:
            str: the file path
        """
        return "%s/audit.log" % s.pa.albums.storageDir()

    def timeIso(s):
        """Returns the time iso.
        Returns:
            str: the time iso
        """
        return datetime.datetime.now().astimezone().isoformat(
            timespec='seconds')

    def log(s, user, action, target='', details=None, superPrivate=False,
            login=None):
        """Returns the log.

        Args:
            user (UsersUser): the user of the request
            action (str): the kind of the audit event
            target (str): the object the action was applied to
            details (dict): the extra fields of the record (the JSON of the
                            audit entry)
            superPrivate (bool): True for the objects only an administrator may
                                 see
            login (str): the login of the user
        """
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
        """Parses the time.

        Args:
            value (str, int or None): the unix time of the record: an int, a
                                      text or None
        Returns:
            int: the parse time
        """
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
        """Returns the row time.

        Args:
            row (dict): one row of the data
        Returns:
            int: the row time
        """
        return s._parseTime(row.get('time'))

    def readAll(s):
        """Reads the all.
        Returns:
            list: the read all
        """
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
        """Returns the entries.

        Args:
            limit (int): how many rows to return at most
            offset (int): how many rows to skip from the start
            userId (int or None): the id of the user
            action (str): the kind of the audit event
            fromT (int or None): the unix time to start from, None for no limit
            toT (int or None): the unix time to end with, None for no limit
            access (AlbumsAccess): the visibility and permission rules of the
                                   user
        Returns:
            dict: the entries
        """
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



    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())
