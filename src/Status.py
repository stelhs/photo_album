import os
import json
import time
import threading
from Task import Task
from Exceptions import *
from common import *


class Status():
    # Manager of long-running background tasks (actualization, sync,
    # restore links) and storage state for the status page. Only one
    # task is executed at a time; state is duplicated to
    # storage/.cache/status.json so external scripts (tools/sync.sh)
    # are visible in web interface too.
    """The manager of the long background tasks and of the status data (17.x).

    Starts and stops the tasks (actualize, sync, restore links,
    archive check, metadata fill), keeps one task at a time, writes
    .cache/status.json, closes the site for others while a
    maintenance task runs (503 maintenance), lets the initiator stop
    the task and gives the status page its data.
    """
    EXTERNAL_TIMEOUT = 300
    # 17.9: the tasks that hold the storage: while one of them is
    # running the site is closed for everybody but the one who started
    # it (the site would only wait for the albums lock otherwise)
    MAINTENANCE_TASKS = ('actualize', 'sync', 'restore', 'integrity')
    # 8.7: background tasks that do not close the site and do not block
    # the buttons: a task started by the user stops them first
    # 12.10: the video conversion is a background task too (todo6 2.6)
    BACKGROUND_TASKS = ('meta', 'videoconvert')
    # 12.10: the task of the video conversion (todo6 2.1)
    VIDEOCONVERT_TASK = 'videoconvert'
    VIDEOCONVERT_TITLE = 'Конвертация видео'
    # 17.10: a client synchronization closes the site too. The client
    # keeps its lock file .cache/sync.lock fresh (a heartbeat, not
    # more than a minute apart) and the server opens the site by itself
    # when the heartbeat is gone: the watchdog, not "lock" and "finish"
    SYNC_LOCK_TITLE = 'Синхронизация с клиентом'
    # the longest lock a client may ask for (a broken clock in the lock
    # file cannot close the site for a day)
    SYNC_LOCK_MAX = 600
    # 21.4: the task state is long-polled: GET /api/task?wait=<seconds>
    # holds the request until something changes (or the wait is over),
    # so the phone keeps one quiet request instead of polling every
    # 1.5 s, and still reacts at once
    TASK_WAIT_MAX = 25
    # how many requests may wait at the same time; over the limit the
    # state is answered at once (hundreds of open tabs must not hold
    # hundreds of threads)
    TASK_WAITERS = 16
    # 17.10: while a long-poll waits nobody else reads the lock file of
    # a client synchronization, so the waiter looks at it every few
    # seconds: the site opens (and closes) on its own, no F5 needed
    LOCK_RECHECK = 3.0

    def __init__(s, pa):
        """Creates the object.

        Args:
            pa (Application): the application object: config, log, users,
                             albums, status and the UI
        """
        s._name = 'status'
        s.pa = pa
        s.conf = pa.conf
        s.log = pa.log
        s.lock = threading.RLock()
        s.task = None
        s.lastSync = None
        s.job = None
        s.jobTask = None
        s.lastWrite = 0
        s.externalCheckAt = 0
        s.externalAliveCache = False
        # 17.10: the lock of a client synchronization (see setSyncLock)
        s._syncLock = None
        # 21.4: the long-poll of the task state (see waitTaskState)
        s._stateCond = threading.Condition()
        s._stateVer = 0
        s._waiters = 0
        # the archives service belongs to the albums collection
        # (Albums.Archives, 14.x); the status keeps the shortcut to it
        s.archives = pa.albums.archives()
        s.load()

    def name(s):
        return s._name

    def filePath(s):
        """Returns the file path.
        Returns:
            str: the file path
        """
        return "%s/.cache/status.json" % s.pa.albums.storageDir()

    def load(s):
        """Loads the object.
        """
        data = s._readStateFile()
        if not isinstance(data, dict):
            return
        if isinstance(data.get('lastSync'), dict):
            s.lastSync = data['lastSync']
        if (isinstance(data.get('task'), dict) and
                data['task'].get('state') == 'running'):
            s.task = data['task']
            if s.task.get('userId') is not None:
                # 17.9: a task started from the web interface belongs to
                # the server process; in a fresh process it cannot be
                # running any more (the server was restarted while it
                # was running) and must not close the site forever
                s.markInterrupted("the server was restarted while the "
                                  "task was running")

    def _readStateFile(s):
        """Reads the state file.
        Returns:
            str: the read state file
        """
        path = s.filePath()
        if not os.path.isfile(path):
            return None
        try:
            return json.loads(fileGetContent(path))
        except (FileError, json.JSONDecodeError, ValueError):
            return None

    def _writeState(s):
        """Writes the state.
        """
        path = s.filePath()
        with s.lock:
            data = {'task': s.task, 'lastSync': s.lastSync, 'updated': now()}
        try:
            content = json.dumps(data, indent=4, ensure_ascii=False)
            filePutAtomic(path, content)
            s.lastWrite = time.time()
        except Exception as e:
            s.log.err("can't write status file %s: %s" % (path, e))
        s.stateChanged()

    def stateChanged(s):
        """Wakes the long-poll requests of /api/task (21.4).

        Every change of the task state (a started task, a progress
        message, the end, the lock of a client synchronization) bumps a
        counter and wakes everybody who waits for the state, so the
        maintenance window appears within a moment instead of a poll.

        Returns:
            None: the method only wakes the waiting requests.
        """
        with s._stateCond:
            s._stateVer += 1
            s._stateCond.notify_all()

    def waitTaskState(s, user=None, wait=0):
        """The task state, held until it changes or the wait is over (21.4).

        This is the server half of the long-poll of GET /api/task: the
        request waits on the condition of the state for at most `wait`
        seconds and answers at once when something changed (a task
        started, its progress moved, it finished, the client
        synchronization lock was armed or released). The phone keeps one
        quiet request open instead of polling every 1.5 s.

        Args:
            user (UsersUser or None): the user of the request (see
                taskState: the initiator of the task gets the task
                window, everybody else the maintenance screen).
            wait (int): how many seconds the request may wait; 0 answers
                at once, the value is cut to TASK_WAIT_MAX; over
                TASK_WAITERS waiting requests the state is answered at
                once so open tabs cannot hold hundreds of threads.
        Returns:
            dict: the same state as taskState.
        """
        try:
            wait = int(wait or 0)
        except (TypeError, ValueError):
            wait = 0
        if wait <= 0:
            return s.taskState(user)
        if wait > Status.TASK_WAIT_MAX:
            wait = Status.TASK_WAIT_MAX
        with s._stateCond:
            if s._waiters >= Status.TASK_WAITERS:
                wait = 0
            else:
                s._waiters += 1
                version = s._stateVer
        if not wait:
            return s.taskState(user)
        try:
            deadline = time.time() + wait
            # 12.10 (29.12): the condition lock is NEVER held while
            # refreshSyncLock() runs. The state updates of a running
            # task (the video conversion writes its progress every
            # second) take Status.lock and then wake the waiters through
            # this very condition; taking Status.lock (clearSyncLock/
            # setSyncLock inside refreshSyncLock) while holding the
            # condition was a lock inversion that deadlocked the whole
            # site: the accept loop and every request stopped
            while True:
                with s._stateCond:
                    if s._stateVer != version:
                        break
                    left = deadline - time.time()
                    if left <= 0:
                        break
                    s._stateCond.wait(min(left, Status.LOCK_RECHECK))
                    changed = s._stateVer != version
                if changed or time.time() >= deadline:
                    break
                # 17.10: the lock file of a client synchronization is
                # read here too: armed - the site closes at once,
                # released - it opens at once
                s.refreshSyncLock()
        finally:
            with s._stateCond:
                s._waiters -= 1
        return s.taskState(user)

    def _writeStateThrottle(s):
        """Writes the state throttle.
        """
        if time.time() - s.lastWrite >= 0.5:
            s._writeState()

    def isRunning(s):
        """Answers whether the object is running.
        Returns:
            bool: True when the object is running
        """
        with s.lock:
            if s.task and s.task.get('state') == 'running':
                job = s.job
                if job is not None and job.state() in ('running',
                                                       'paused'):
                    return True
        fileData = s._readStateFile()
        if isinstance(fileData, dict):
            fileTask = fileData.get('task')
            if (isinstance(fileTask, dict) and
                    fileTask.get('state') == 'running'):
                # task started by external script; consider it alive
                # while status file is updated recently
                if (now() - int(fileData.get('updated') or 0) <
                        Status.EXTERNAL_TIMEOUT):
                    return True
        return False

    def taskTitle(s):
        """Returns the task title.
        Returns:
            str: the task title
        """
        with s.lock:
            task = s.task
        if isinstance(task, dict) and task.get('title'):
            return task.get('title')
        fileData = s._readStateFile()
        if (isinstance(fileData, dict) and
                isinstance(fileData.get('task'), dict)):
            return fileData['task'].get('title') or ''
        return ''

    def state(s, access=None):
        """Returns the state.

        Args:
            access (AlbumsAccess): the visibility and permission rules of the
                                   user
        Returns:
            dict: the state
        """
        with s.lock:
            task = dict(s.task) if isinstance(s.task, dict) else None
            lastSync = s.lastSync
        fileData = s._readStateFile()
        if isinstance(fileData, dict):
            fileTask = fileData.get('task')
            if ((not task or task.get('state') != 'running') and
                    isinstance(fileTask, dict)):
                if fileTask.get('state') == 'running' or task is None:
                    task = fileTask
            fileSync = fileData.get('lastSync')
            if isinstance(fileSync, dict):
                if (lastSync is None or
                        (fileSync.get('finished') or 0) >
                        (lastSync.get('finished') or 0)):
                    lastSync = fileSync
        # 8.7: the background metadata fill keeps the buttons enabled:
        # starting a task stops it (startTask). A finished or stale
        # task from the status file is not a background task
        running = s.isRunning()
        background = None
        if (running and isinstance(task, dict) and
                task.get('state') == 'running' and
                task.get('name') in Status.BACKGROUND_TASKS):
            background = task
        busy = running and background is None
        try:
            summary = s.pa.albums.summary(access=access)
        except Exception as e:
            s.log.err("status summary error: %s" % e)
            summary = {}
        disk = {'free': summary.get('freeSpace'),
                'freeText': summary.get('freeSpaceText'),
                'total': summary.get('diskTotal'),
                'reserve': summary.get('reserve')}
        archives = []
        try:
            archives = s.archives.list(access)
        except Exception as e:
            s.log.err("status archives error: %s" % e)
        videosTop = []
        try:
            videosTop = s.pa.albums.videosTop(20, access=access)
        except Exception as e:
            s.log.err("status videos top error: %s" % e)
        heavyFolders = []
        try:
            heavyFolders = s.pa.albums.heavyFolders(10, access=access)
        except Exception as e:
            s.log.err("status heavy folders error: %s" % e)
        shares = []
        try:
            shares = s.pa.albums.sharesList(access)
        except Exception as e:
            s.log.err("status shares error: %s" % e)
        if isinstance(task, dict):
            # 17.12: the status page shows the same phases and the per
            # cent of the whole task as the window of the task
            task = dict(task)
            task['phases'] = [dict(row) for row in
                              (task.get('phases') or [])]
            task['percent'] = s.taskPercentSmooth(task)
        result = {'task': task,
                  'lastSync': lastSync,
                  'summary': summary,
                  'busy': busy,
                  'background': background,
                  'syncLock': s.syncLock(),
                  'disk': disk,
                  'videosTop': videosTop,
                  'heavyFolders': heavyFolders,
                  'archives': archives,
                  'shares': shares,
                  'sync': s.syncInfo(),
                  # 12.10: the block «Конвертация видео» of the status page
                  'videoConvert': s.videoConvertState()}
        security = getattr(s.pa, 'security', None)
        if isinstance(security, dict):
            # 21.6.3: the administrator sees blocked logins and the
            # last security events
            if access is None or access.isAdmin():
                result['security'] = {
                    'events': list(security.get('events') or []),
                    'loginBlocked': security.get('loginBlocked', 0)}
        return result

    def refreshSyncLock(s):
        """Re-reads the lock file of a client synchronization (17.10).

        The lock file is read at every HTTP request (the maintenance
        guard) and while the long-poll of the task state waits, so the
        site closes and opens at once: the window of the maintenance
        screen does not have to wait for the next request of the page.

        Returns:
            bool: True when the site is closed by the lock.
        """
        changes = getattr(s.pa, 'externalChanges', None)
        if changes is None:
            return False
        try:
            return changes.checkSyncLock()
        except Exception as e:
            s.log.err("can't check the sync lock: %s" % e)
            return False

    def taskPercent(s, task):
        """The per cent of the whole task (17.12).

        Every phase of the task weighs by its size (bytes, then items,
        else one); a phase that is over counts as done and a phase that
        runs counts by its own per cent. A task that is still running is
        never shown as 100%: the last per cent comes only when the task
        is really over.

        Args:
            task (dict): the task row of the status page data.
        Returns:
            int: the per cent 0..100 of the whole task.
        """
        if not isinstance(task, dict):
            return 0
        phases = task.get('phases') or []
        # 17.14: when the task declared its plan of stages, the per cent
        # is counted by the shares of the stages (the bar goes from 0 to
        # 100 once); otherwise by the weights of the phases
        pct = s.planPercent(task)
        if pct is None:
            pct = s.phasesPercent(phases)
        if pct is None:
            # a task without phases (restore, integrity, ...): the old
            # counters of the whole task
            total = task.get('total')
            current = task.get('current') or 0
            try:
                total = int(total) if total is not None else 0
                current = int(current)
            except (TypeError, ValueError):
                return 0
            if total <= 0:
                return 0
            pct = min(current * 100.0 / total, 100.0)
        state = task.get('state') or 'running'
        if state == 'done':
            return 100
        if state in ('cancelled', 'error'):
            return int(pct)
        return min(int(pct), 99)

    def phasePart(s, phase):
        """The completed part of one phase, 0..0.99 (17.14).

        Args:
            phase (dict): the phase row of the task.
        Returns:
            float: how much of the phase is done (1.0 for a phase that
                is over).
        """
        state = phase.get('state') or 'waiting'
        if state == 'done':
            return 1.0
        if state not in ('running', 'error'):
            return 0.0
        try:
            percent = phase.get('percent')
        except AttributeError:
            percent = None
        part = 0.0
        total = phase.get('total')
        bytesTotal = phase.get('bytesTotal')
        if total:
            part = min(float(phase.get('current') or 0) / float(total), 1.0)
        elif bytesTotal:
            part = min(float(phase.get('bytes') or 0) / float(bytesTotal),
                       1.0)
        elif percent not in (None, ''):
            part = min(max(float(percent) / 100.0, 0.0), 1.0)
        return min(part, 0.99)


    def planPercent(s, task):
        """The per cent of a task by the plan of its stages (17.14).

        Args:
            task (dict): the task row of the status page data.
        Returns:
            float or None: 0..100 of the planned stages, None when the
                task has no plan.
        """
        plan = task.get('plan')
        if not isinstance(plan, list) or not plan:
            return None
        byIndex = {}
        for phase in task.get('phases') or []:
            index = phase.get('planIndex')
            if index is not None:
                byIndex[int(index)] = phase
        weightAll = 0.0
        doneAll = 0.0
        for index, row in enumerate(plan):
            try:
                weight = float(row.get('weight'))
            except (TypeError, ValueError):
                weight = 0.0
            if weight <= 0:
                continue
            weightAll += weight
            phase = byIndex.get(index)
            if phase is None:
                continue
            doneAll += weight * s.phasePart(phase)
        if weightAll <= 0:
            return None
        return doneAll * 100.0 / weightAll


    def taskPercentSmooth(s, task):
        """The per cent of a task that never steps back (17.14).

        The window of a task shows one common bar: it must move from 0
        to 100 once. The per cent of the plan is remembered and a lower
        value is never shown (a phase may get its size later, a stage
        may be rebalanced).

        Args:
            task (dict): the task row of the status page data.
        Returns:
            int: the per cent 0..100 of the whole task.
        """
        pct = s.taskPercent(task)
        if not isinstance(task, dict):
            return pct
        key = (task.get('name'), task.get('started'))
        with s.lock:
            if getattr(s, '_pctKey', None) != key:
                s._pctKey = key
                s._pctMax = 0
            s._pctMax = max(getattr(s, '_pctMax', 0), int(pct))
            pct = s._pctMax
        if (task.get('state') or 'running') != 'done':
            pct = min(pct, 99)
        return pct


    def phasesPercent(s, phases):
        """The per cent of the phases of a task (17.12).

        Args:
            phases (list): the phase rows of the task.
        Returns:
            float or None: 0..100 of all the phases, None when there are
                no phases at all.
        """
        if not phases:
            return None
        weightAll = 0.0
        doneAll = 0.0
        for phase in phases:
            total = phase.get('total')
            bytesTotal = phase.get('bytesTotal')
            weight = 1.0
            if bytesTotal:
                weight = float(bytesTotal)
            elif total:
                weight = float(total)
            state = phase.get('state') or 'waiting'
            if state == 'done':
                part = 1.0
            elif state in ('running', 'error'):
                if total:
                    part = min(float(phase.get('current') or 0) / total, 1.0)
                elif bytesTotal:
                    part = min(float(phase.get('bytes') or 0) / bytesTotal,
                               1.0)
                else:
                    part = 0.0
                # the phase that is not over yet never reaches 100%
                part = min(part, 0.99)
            else:
                part = 0.0
            weightAll += weight
            doneAll += weight * part
        if weightAll <= 0:
            return None
        return doneAll * 100.0 / weightAll

    def _taskReset(s, task, total=None):
        """Returns the task reset.

        Args:
            task (dict): the task row of the status page data
            total (int): the total number of the steps
        """
        # New task phase: the counters start from zero
        with s.lock:
            task['current'] = 0
            task['total'] = total
            # 17.12: the phase that runs now starts from zero too
            for phase in reversed(task.get('phases') or []):
                if phase.get('state') == 'running':
                    phase['current'] = 0
                    if total is not None:
                        phase['total'] = int(total)
                    break
            s._writeStateThrottle()
        s.stateChanged()

    def _taskUpdate(s, task, message=None, total=None, add=0, warning=None,
                    current=None):
        """Returns the task update.

        Args:
            task (dict): the task row of the status page data
            message (str): the text of the message for the user
            total (int): the total number of the steps
            add (bool): True to add the value
            warning (AlbumsWarning): the warning to report
            current (int): the current value of the counter
        """
        with s.lock:
            if message is not None:
                task['message'] = message
            if total is not None:
                task['total'] = int(total)
            if current is not None:
                task['current'] = int(current)
            elif add:
                task['current'] = int(task.get('current', 0)) + add
            if warning:
                task['warnings'].append(warning)
            # 17.12: the counters also go to the phase that runs now
            for phase in reversed(task.get('phases') or []):
                if phase.get('state') != 'running':
                    continue
                if total is not None:
                    phase['total'] = int(total)
                if message is not None:
                    phase['text'] = str(message)
                if current is not None:
                    phase['current'] = int(current)
                elif add:
                    phase['current'] = (int(phase.get('current', 0)) +
                                        int(add))
                break
            s._writeStateThrottle()
        # 21.4: the progress message wakes the long-poll of /api/task
        s.stateChanged()

    def auditLog(s, user, action, details=None):
        """Writes to the audit journal: log.

        Args:
            user (UsersUser): the user of the request
            action (str): the kind of the audit event
            details (dict): the extra fields of the record (the JSON of the
                            audit entry)
        """
        audit = getattr(s.pa, 'audit', None)
        if audit is None:
            return
        audit.log(user, action, details.get('name', '') if details else '',
                  details=details)

    def startTask(s, name, title, fn, user=None):
        """Starts the task.

        Args:
            name (str): the name (of the link, of the album or of the file it
                        is about)
            title (str): the display title of the album
            fn (callable): the function to run
            user (UsersUser): the user of the request
        Returns:
            dict: the start task
        """
        # 8.7: a background task (metadata fill) lets the user's task
        # go first: it is stopped and the task starts at once
        s.stopBackground()
        with s.lock:
            if s.isRunning():
                raise StatusBusy("task \"%s\" is already running"
                                  % s.taskTitle())
            task = {'name': name,
                    'title': title,
                    'state': 'running',
                    'started': now(),
                    'finished': None,
                    'message': 'Запуск...',
                    'current': 0,
                    'total': None,
                    'warnings': [],
                    'error': None,
                    'result': None,
                    'userId': (user.id() if user is not None else None),
                    'cancelling': False}
            s.task = task
            s.lastWrite = 0
            s._writeState()
            s.auditLog(user, 'taskStart', {'name': name, 'title': title})
            # every status task is a Task: visible in Task.listTasks,
            # it can be stopped and removed like any other task
            jobName = "status_%s" % name
            old = Task.taskByName(jobName)
            if old is not None:
                try:
                    old.remove()
                except Task.Err:
                    pass

            def do():
                s._run(task, fn, user)

            try:
                job = Task(jobName, do, autoremove=True)
            except Task.AlreadyExistErr:
                with s.lock:
                    s.task = None
                raise StatusBusy("task \"%s\" is already running"
                                  % title)
            s.job = job
            # the task dict started by this process (not loaded from
            # status.json): maintenanceTask() tells them apart
            s.jobTask = task
            job.start()
            return dict(task)

    def _run(s, task, fn, user=None):
        """Runs the object.

        Args:
            task (dict): the task row of the status page data
            fn (callable): the function to run
            user (UsersUser): the user of the request
        """
        progress = Status.Progress(s, task)
        taskName = task.get('name')
        try:
            result = fn(progress)
            with s.lock:
                task['state'] = 'done'
                task['finished'] = now()
                task['result'] = result
                if not task.get('message'):
                    task['message'] = 'Задача завершена'
                s._writeState()
            s.auditLog(user, 'taskDone', {'name': taskName,
                                          'state': 'done'})
            # 12.10: after an actualization or a synchronization the
            # conversion starts by itself when new videos wait for it
            # (todo6 2.8, 10.4)
            if taskName in ('actualize', 'sync'):
                s.autoStartVideoConvert(taskName)
        except (StatusCancelled, Task.StopException):
            # 17.9: the task was stopped by the user by hand
            s.log.info("task %s stopped by the user" % taskName)
            with s.lock:
                task['state'] = 'cancelled'
                task['finished'] = now()
                task['cancelling'] = False
                task['message'] = 'Остановлено пользователем'
                s._writeState()
            s.auditLog(user, 'taskDone', {'name': taskName,
                                          'state': 'cancelled'})
        except Exception as e:
            s.log.err("task %s error: %s" % (taskName, e))
            with s.lock:
                task['state'] = 'error'
                task['error'] = str(e)
                if not task.get('message'):
                    task['message'] = 'Ошибка выполнения'
                task['finished'] = now()
                s._writeState()
            s.auditLog(user, 'taskDone', {'name': taskName,
                                          'state': 'error',
                                          'error': str(e)})
        finally:
            # 17.22: a request of the sync client that came while the
            # task was running is applied once the storage is free
            if taskName in Status.MAINTENANCE_TASKS:
                s.retryPendingRequest()

    def retryPendingRequest(s):
        """Looks at .cache/actualize.request after a long task (17.22).

        The sync client leaves the request file when the site was busy
        (a long task was running): the file is applied at the next HTTP
        request, but nobody may come to the site for hours. A short
        task looks at the file again when the task is over.

        Returns:
            None: the method starts a short task.
        """
        external = getattr(s.pa, 'externalChanges', None)
        if external is None:
            return

        def later():
            time.sleep(2)
            try:
                external.processRequest()
            except Exception as e:
                s.log.err("can't apply the pending request: %s" % e)

        try:
            Task("external_request_check", later, autoremove=True).start()
        except Exception as e:
            s.log.info("can't check the pending request: %s" % e)

    def externalAlive(s):
        """Returns the external alive.
        Returns:
            bool: True or False: the answer of the check "external alive"
        """
        # 17.9: a task started outside the web interface
        # (tools/sync_cli.py, the console) lives in another process and
        # is alive only while status.json is updated recently
        # (Status.EXTERNAL_TIMEOUT). The check is cached for a second so
        # that every request does not read the file
        moment = time.time()
        if moment - s.externalCheckAt < 1.0:
            return s.externalAliveCache
        data = s._readStateFile()
        alive = False
        if isinstance(data, dict):
            task = data.get('task')
            if (isinstance(task, dict) and
                    task.get('state') == 'running' and
                    now() - int(data.get('updated') or 0) <
                    Status.EXTERNAL_TIMEOUT):
                alive = True
        s.externalCheckAt = moment
        s.externalAliveCache = alive
        return alive


    def markInterrupted(s, message):
        """Returns the mark interrupted.

        Args:
            message (str): the text of the message for the user
        """
        # 17.9: a task left "running" in status.json by a process that
        # is gone is marked as interrupted: otherwise it would close
        # the site forever
        with s.lock:
            task = s.task if isinstance(s.task, dict) else None
            if task is None or task.get('state') != 'running':
                return
            task = dict(task)
            task['state'] = 'error'
            task['error'] = message
            task['message'] = 'Прервано: задача не завершилась'
            task['finished'] = now()
            task['cancelling'] = False
            s.task = task
            s._writeState()
        s.log.info("stale task %s marked as interrupted" %
                   task.get('name'))


    def stopBackground(s, timeout=15):
        """Stops the background.

        Args:
            timeout (int or None): how many seconds to wait; None means without
                                   a limit
        Returns:
            bool: True or False: the answer of the check "stop background"
        """
        # 8.7: stop the background task before a task of the user; the
        # blobs it did not read are read by the new task itself
        # (actualize reads the pending blocks, 8.7)
        with s.lock:
            task = s.task if isinstance(s.task, dict) else None
            job = s.job
            if (task is None or task.get('state') != 'running' or
                    task.get('name') not in Status.BACKGROUND_TASKS):
                return False
            if job is None or task is not s.jobTask:
                # the background task of a process that is gone (the
                # status file kept it): it is not alive any more
                s.markInterrupted("the task was interrupted: its "
                                  "process is gone")
                return True
            task['cancelling'] = True
        try:
            job.stop()
        except Exception as e:
            s.log.err("can't stop the background task: %s" % e)
        end = time.time() + timeout
        while time.time() < end:
            if job.state() not in ('running', 'paused', 'stopping'):
                s.log.info("background task %s stopped for a new task" %
                           task.get('name'))
                return True
            time.sleep(0.02)
        s.log.err("background task %s did not stop in %d s" %
                  (task.get('name'), timeout))
        return True


    def setSyncLock(s, until, started=None, title='', host=''):
        """Arms or prolongs the lock of a client synchronization (17.10).

        The client sends its heartbeat (the sync.lock file) not more
        often than the configured interval and every time says until
        which moment the site stays closed; a lock that is not
        prolonged expires by itself, so a broken or killed client
        never closes the site forever.

        Args:
            until (int): unix time when the lock ends without a new
                heartbeat; it is cut down to SYNC_LOCK_MAX from now.
            started (int or None): unix time when the synchronization
                started, now when it is absent.
            title (str): what the user sees on the maintenance screen
                ("Синхронизация с клиентом" by default).
            host (str): the client machine the lock came from (for the
                log and the status page).
        Returns:
            dict or None: the armed lock (until, started, title, host)
                or None when the moment has already passed.
        """
        nowT = now()
        try:
            until = int(until)
        except (TypeError, ValueError):
            return None
        if until <= nowT:
            s.clearSyncLock()
            return None
        limit = nowT + Status.SYNC_LOCK_MAX
        if until > limit:
            until = limit
        try:
            started = int(started) if started is not None else nowT
        except (TypeError, ValueError):
            started = nowT
        lock = {'until': until, 'started': started,
                'title': str(title or Status.SYNC_LOCK_TITLE),
                'host': str(host or '')}
        with s.lock:
            first = s._syncLock is None
            same = (not first and
                    s._syncLock.get('until') == lock['until'] and
                    s._syncLock.get('started') == lock['started'] and
                    s._syncLock.get('title') == lock['title'] and
                    s._syncLock.get('host') == lock['host'])
            s._syncLock = lock
        # 13.9: the lock file is read at every HTTP request, so an
        # unchanged lock must not wake the long-poll waiters again
        if same:
            return dict(lock)
        if first:
            s.log.info("sync lock: the site is closed until %d (host %s)"
                       % (lock['until'], lock['host'] or 'unknown'))
        s.stateChanged()
        return dict(lock)


    def clearSyncLock(s):
        """Opens the site after a client synchronization (17.10).

        The client sends it together with the end of its work, or the
        lock expires by itself when the heartbeat is gone.

        Returns:
            bool: True when a lock was active and is released now.
        """
        # 12.10 (29.12): this is called for EVERY HTTP request (the
        # maintenance guard), so the common case - nothing is armed -
        # must not take Status.lock: a task holds it while it writes its
        # progress, and the request threads must not queue on it
        if s._syncLock is None:
            return False
        with s.lock:
            lock = s._syncLock
            s._syncLock = None
        if lock is None:
            return False
        s.log.info("sync lock: the site is open again")
        s.stateChanged()
        return True


    def syncLock(s):
        """The active lock of a client synchronization (17.10).

        The watchdog: a lock whose moment has passed is not active any
        more and is dropped here.

        Returns:
            dict or None: until, started, title, host and remaining
                (seconds) of the lock, None when the site is open.
        """
        with s.lock:
            lock = dict(s._syncLock) if isinstance(s._syncLock, dict) \
                else None
        if lock is None:
            return None
        left = int(lock.get('until') or 0) - now()
        if left <= 0:
            s.clearSyncLock()
            return None
        lock['remaining'] = left
        return lock


    def syncLockTask(s):
        """The pseudo task of the client synchronization lock (17.10).

        The maintenance window and the routes work with a task row; a
        client synchronization is not a task of this server, so the
        lock answers with a row of the same shape.

        Returns:
            dict: the task row of the active lock, None when the site
                is open.
        """
        lock = s.syncLock()
        if lock is None:
            return None
        return {'name': 'sync',
                'title': lock.get('title') or Status.SYNC_LOCK_TITLE,
                'state': 'running',
                'started': lock.get('started'),
                'current': 0,
                'total': None,
                'percent': 0,
                'phases': [],
                'message': ('Идёт синхронизация с клиентом — сайт закрыт '
                            'до её окончания'),
                'warnings': [],
                'userId': None,
                'cancelling': False,
                'client': True,
                'until': lock.get('until'),
                'remaining': lock.get('remaining')}


    def maintenanceTask(s):
        """The task that closes the site for everybody else (17.9, 17.10).

        Returns:
            dict or None: the running task that holds the storage, the
                pseudo task of the client synchronization lock, or None
                when the site is open.
        """
        # 17.9: the running task that closes the site for the others,
        # or None. The answer needs no locks and no disk reads
        with s.lock:
            task = s.task if isinstance(s.task, dict) else None
            job = s.job
            own = task is not None and task is s.jobTask
        if task is not None and task.get('state') == 'running' and \
                task.get('name') in Status.MAINTENANCE_TASKS:
            if own:
                if job is not None and job.state() in ('running',
                                                       'stopping'):
                    return dict(task)
            elif s.externalAlive():
                return dict(task)
            else:
                s.markInterrupted("the task was interrupted: its process "
                                  "is gone")
        # 17.10: a client synchronization closes the site by its lock
        # file; the watchdog opens the site by itself
        return s.syncLockTask()


    def taskState(s, user=None):
        """Returns the task state.

        Args:
            user (UsersUser): the user of the request
        Returns:
            dict: the task state
        """
        # 17.9: the light state polled by the maintenance window
        task = s.maintenanceTask()
        result = {'maintenance': task is not None, 'task': task,
                  'mine': False, 'canStop': False}
        if task is None:
            # 17.15: the task that has just ended is still given to the
            # one who started it: the window stays on the screen with
            # the report of the work and the "Close" button until it is
            # closed by hand
            last = s.finishedTask(user)
            if last is not None:
                result['last'] = last
            return result
        task['warnings'] = list(task.get('warnings') or [])
        # 17.12: the phases and the per cent of the whole task
        task['phases'] = [dict(row) for row in (task.get('phases') or [])]
        task['percent'] = s.taskPercentSmooth(task)
        if task.get('client'):
            # 17.10: the client synchronization belongs to no user of
            # this site and cannot be stopped from here; 17.22: nobody
            # here is told that it is a synchronization either
            result['task'] = {'state': task.get('state') or 'running'}
            return result
        initiator = task.get('userId')
        if user is not None:
            if initiator is None:
                # a task started outside the web interface (the
                # console or tools/sync.sh): the administrators see it
                result['mine'] = bool(user.isAdmin())
            else:
                try:
                    result['mine'] = int(initiator) == int(user.id())
                except (TypeError, ValueError):
                    result['mine'] = False
        result['canStop'] = bool(result['mine'] and s.job is not None and
                                 not task.get('cancelling'))
        if not result['mine']:
            # 17.22: a stranger is not told WHAT is going on: no name of
            # the task, no phases, no per cent - only that the site is
            # closed for a short while. The window of the task and its
            # stop button belong to the one who started it
            result['task'] = {'state': task.get('state') or 'running'}
        return result


    def finishedTask(s, user=None):
        """The task that has just finished, as its window shows it (17.15).

        Args:
            user (UsersUser or None): the user of the request: only the
                one who started the task gets its report.
        Returns:
            dict or None: the row of the finished maintenance task, None
                when there is nothing to show (no task, a task of
                another user, a task that does not hold the storage).
        """
        if user is None:
            return None
        with s.lock:
            task = s.task if isinstance(s.task, dict) else None
            if task is None:
                return None
            if task.get('state') not in ('done', 'cancelled', 'error'):
                return None
            if task.get('name') not in Status.MAINTENANCE_TASKS:
                return None
            row = dict(task)
        initiator = row.get('userId')
        if initiator is None:
            # started from the console or tools/sync.sh: the
            # administrators see its report
            if not user.isAdmin():
                return None
        else:
            try:
                if int(initiator) != int(user.id()):
                    return None
            except (TypeError, ValueError):
                return None
        row['warnings'] = list(row.get('warnings') or [])
        row['phases'] = [dict(item) for item in (row.get('phases') or [])]
        row['percent'] = s.taskPercent(row)
        return row


    def runningTaskName(s):
        """The name of the task that is running now (any kind).

        The background tasks (the metadata fill, the video conversion)
        do not close the site, so they are not the maintenance task of
        taskState(); their own buttons ask for the name instead.

        Returns:
            str: the name of the running task, "" when nothing runs.
        """
        with s.lock:
            task = s.task if isinstance(s.task, dict) else None
            if task is None or task.get('state') != 'running':
                return ''
            return str(task.get('name') or '')

    def cancelTask(s):
        """Returns the cancel task.
        Returns:
            bool: True or False: the answer of the check "cancel task"
        """
        # 17.9: stop the running task; the task loops check
        # checkCancelled() and break out of the work by themselves
        with s.lock:
            task = s.task if isinstance(s.task, dict) else None
            job = s.job
            if task is None or task.get('state') != 'running':
                raise StatusBusy("no task is running")
            if job is None:
                raise StatusBusy(
                    "the task was started outside the web interface")
            task['cancelling'] = True
            task['message'] = 'Остановка...'
            s._writeState()
        job.stop()
        return dict(task)


    def checkCancelled(s, task):
        """Checks the cancelled.

        Args:
            task (dict): the task row of the status page data
        """
        # called by the progress of the task: raises when the user
        # asked to stop it (17.9)
        if isinstance(task, dict) and task.get('cancelling'):
            raise StatusCancelled("the task was stopped by the user")


    def videoConvertState(s):
        """The block «Конвертация видео» of the status page (12.10).

        Returns:
            dict: the state of the conversion service (the journal of
                the last run, its totals and its log).
        """
        try:
            return s.pa.albums.videoConvert().state()
        except Exception as e:
            s.log.err("video convert state error: %s" % e)
            return {'available': False, 'enabled': False, 'running': False,
                    'state': 'idle', 'totals': {}, 'current': None,
                    'log': [], 'percent': 0}

    def startVideoConvert(s, user=None):
        """Starts the background task of the video conversion (12.10).

        Args:
            user (UsersUser or None): the user of the request (None for
                the automatic start).
        Returns:
            dict: the task row of the started task.
        Raises:
            VideoConvertError: the feature is off, the machine is a
                client, or ffmpeg is not installed.
            StatusBusy: another task is running.
        """
        convert = s.pa.albums.videoConvert()
        if not convert.isServerRole():
            raise VideoConvertError(
                "video conversion is disabled for the client role: it "
                "runs on the server only")
        if not convert.settings()['enabled']:
            raise VideoConvertError(
                "video conversion is disabled: set "
                "\"videoConvertEnabled\": true in "
                "configs/photoalbum.conf")
        if not convert.ffmpegPath():
            raise VideoConvertError(
                "video conversion needs ffmpeg: it is not found in PATH")
        with s.lock:
            task = s.task if isinstance(s.task, dict) else None
            if (task and task.get('state') == 'running' and
                    task.get('name') == Status.VIDEOCONVERT_TASK):
                return dict(task)
        return s.startTask(Status.VIDEOCONVERT_TASK,
                           Status.VIDEOCONVERT_TITLE,
                           s._taskVideoConvert, user=user)

    def _taskVideoConvert(s, progress):
        """The task body of the video conversion (12.10).

        Args:
            progress (StatusProgress): the progress of the running task: it
                                       reports the steps and stops the task on
                                       cancel
        Returns:
            dict: the totals of the run.
        """
        result = s.pa.albums.videoConvert().run(progress)
        progress.setMessage(
            "Конвертация видео завершена: файлов %d, было %s, стало %s, "
            "ошибок %d" % (
                result.get('converted', 0) + result.get('remuxed', 0),
                humanSize(result.get('bytesBefore', 0)),
                humanSize(result.get('bytesAfter', 0)),
                result.get('errors', 0)))
        return result

    def autoStartVideoConvert(s, reason='', hash=None):
        """Starts the conversion by itself when there is work (12.10).

        It is called after a load of a video, after a synchronization,
        after an actualization and at the start of the program (todo6
        2.8): the task starts only when the feature is enabled, ffmpeg
        is installed, no other task runs and the storage really has a
        video that needs converting.

        Args:
            reason (str): why the start is asked (for the log).
            hash (str or None): the blob that was just added (an upload):
                when it needs no conversion the task is not started.
        Returns:
            dict or None: the started task, None when nothing was
                started.
        """
        try:
            convert = s.pa.albums.videoConvert()
            if not convert.auto() or not convert.ffmpegPath():
                return None
            with s.lock:
                task = s.task if isinstance(s.task, dict) else None
                job = s.job
                own = task is not None and task is s.jobTask
                if (task is not None and task.get('state') == 'running' and
                        not own and job is None and
                        task.get('name') == Status.VIDEOCONVERT_TASK):
                    # 12.10: the row of a process that is gone (the server
                    # was killed while it converted): the task starts
                    # again instead of waiting for the stale status
                    s.markInterrupted("the task was interrupted: its "
                                      "process is gone")
                    task = None
                if task is not None and task.get('state') == 'running':
                    return None
            if hash is not None:
                if not convert.needs(hash):
                    return None
            elif not convert.pending():
                return None
            s.log.info("video conversion starts by itself (%s)" % reason)
            return s.startVideoConvert()
        except StatusBusy as e:
            s.log.info("video conversion is not started: %s" % e)
            return None
        except Exception as e:
            s.log.err("can't start the video conversion: %s" % e)
            return None

    def startActualize(s, user=None):
        """Starts the actualize.

        Args:
            user (UsersUser): the user of the request
        Returns:
            dict or None: the start actualize
        """
        return s.startTask('actualize', 'Актуализация',
                           s._taskActualize, user=user)

    def _taskActualize(s, progress):
        """Returns the task actualize.

        Args:
            progress (StatusProgress): the progress of the running task: it
                                       reports the steps and stops the task on
                                       cancel
        Returns:
            dict: the task actualize
        """
        # 17.14: the plan of the whole actualization (its own stages
        # plus the posters that are made here, 4.7)
        from Albums import Albums
        progress.plan(list(Albums.PLAN) + [('Постеры видео', 6)])
        warnings = s.pa.albums.actualize(progress)
        meta = getattr(s.pa.albums, 'metaStats', None) or {}
        for warning in warnings:
            progress.addWarning(warning)
        # 4.7: video posters are derived data in .cache/posters, so they
        # are made here: calling ffmpeg for every video is not fast
        posters = {'total': 0, 'created': 0, 'errors': 0, 'skipped': 0}
        videosTotal = len(s.pa.albums.blobs.physicalVideo)
        try:
            # 17.12: the posters are the last phase of the actualization
            # (17.14: the phase always runs so the plan of the task is
            # even, with the text that says there is nothing to do)
            progress.beginPhase("Постеры видео", total=videosTotal,
                                text="Видео: %d" % videosTotal)
            posters = s.pa.albums.ensurePosters(progress)
            progress.endPhase('done', text="Создано: %d, ошибок: %d" % (
                posters.get('created', 0), posters.get('errors', 0)))
        except Exception as e:
            s.log.err("posters error: %s" % e)
            progress.endPhase('error', text="Постеры видео: ошибка")
        progress.setMessage(
            "Актуализация завершена: папок %d, постеров создано %d, "
            "метаданные: прочитано %d, не удалось %d, предупреждений %d" % (
                len(s.pa.albums.albums), posters.get('created', 0),
                meta.get('read', 0), meta.get('errors', 0), len(warnings)))
        return {'folders': len(s.pa.albums.albums),
                'blobs': (len(s.pa.albums.blobs.physical) +
                          len(s.pa.albums.blobs.physicalVideo)),
                'photos': len(s.pa.albums.blobs.physical),
                'videos': len(s.pa.albums.blobs.physicalVideo),
                'posters': posters,
                'meta': {'total': meta.get('total', 0),
                         'read': meta.get('read', 0),
                         'errors': meta.get('errors', 0)},
                'warnings': len(warnings)}

    def startMetaFillIfNeeded(s):
        """Starts the meta fill if needed.
        Returns:
            dict or None: the start meta fill if needed
        """
        # 8.7: blobs without the exif/video block are filled
        # in the background at start; when there is nothing to read the
        # task is not started at all
        try:
            pending = s.pa.albums.blobs.countPendingMeta()
        except Exception as e:
            s.log.err("can't check metadata of the storage: %s" % e)
            return None
        if not pending:
            return None
        try:
            return s.startTask('meta', 'Дозаполнение метаданных',
                               s._taskMetaFill)
        except StatusBusy as e:
            s.log.info("metadata task is not started: %s" % e)
            return None
        except Exception as e:
            s.log.err("can't start the metadata task: %s" % e)
            return None


    def _taskMetaFill(s, progress):
        """Returns the task meta fill.

        Args:
            progress (StatusProgress): the progress of the running task: it
                                       reports the steps and stops the task on
                                       cancel
        Returns:
            dict: the task meta fill
        """
        warnings = []
        result = s.pa.albums.blobs.fillMeta(
            progress=progress, warnCb=warnings.append)
        for warning in warnings:
            progress.addWarning(warning)
        progress.setMessage("Метаданные: прочитано %d, не удалось %d" % (
            result.get('read', 0), result.get('errors', 0)))
        return result


    def startRestore(s, user=None):
        """Starts the restore.

        Args:
            user (UsersUser): the user of the request
        Returns:
            dict or None: the start restore
        """
        return s.startTask('restore', 'Восстановление ссылок',
                           s._taskRestore, user=user)

    def _taskRestore(s, progress):
        """Returns the task restore.

        Args:
            progress (StatusProgress): the progress of the running task: it
                                       reports the steps and stops the task on
                                       cancel
        Returns:
            dict: the task restore
        """
        result = s.pa.albums.restoreLinks(progress)
        for warning in result.get('warnings', []):
            progress.addWarning(warning)
        restored = result.get('restored', 0)
        progress.setMessage(
            "Восстановление завершено: создано ссылок %d" % restored)
        return result

    def startDeleteVideos(s, user=None):
        """Starts the task «Удалить все видео» (29.12).

        The operation of the synchronization client: its videos live on
        the server after a synchronization, so the client may remove all
        of them from its own storage (the button of the status page asks
        the owner twice before it calls this).

        Args:
            user (UsersUser): the user of the request (the author of
                the operation in the audit log).
        Returns:
            dict or None: the row of the started task, None when another
                task runs (StatusBusy is raised by startTask).
        """
        return s.startTask('deleteVideos', 'Удаление всех видео',
                           s._taskDeleteVideos, user=user)

    def _taskDeleteVideos(s, progress):
        """The work of the task «Удалить все видео» (29.12).

        Args:
            progress (StatusProgress): the progress of the running task:
                it reports the steps and stops the task on cancel.
        Returns:
            dict: what was removed: videos, links, bytes and total.
        """
        result = s.pa.albums.deleteAllVideos(progress)
        progress.setMessage(
            "Удалено видео: %d, ссылок: %d, освобождено %s" % (
                result.get('videos', 0), result.get('links', 0),
                humanSize(result.get('bytes', 0))))
        s.log.info("all videos removed: %d blobs, %d links, %s" % (
            result.get('videos', 0), result.get('links', 0),
            humanSize(result.get('bytes', 0))))
        return result

    def startIntegrity(s, user=None):
        """Starts the integrity.

        Args:
            user (UsersUser): the user of the request
        Returns:
            dict or None: the start integrity
        """
        # 22.10.2: "Check archive" task
        return s.startTask('integrity', 'Проверить архив',
                           s._taskIntegrity, user=user)

    def _taskIntegrity(s, progress):
        """Returns the task integrity.

        Args:
            progress (StatusProgress): the progress of the running task: it
                                       reports the steps and stops the task on
                                       cancel
        Returns:
            dict: the task integrity
        """
        result = s.pa.albums.checkIntegrity(progress)
        problems = result.get('problemsCount', 0)
        progress.setMessage(
            "Проверка завершена: проверено %d, проблем %d" % (
                result.get('checked', 0), problems))
        return result

    def syncInfo(s, server=None):
        """The synchronisation settings of one server (13.8, 13.10).

        Args:
            server (str): the name of the server of the "sync" section;
                the default server is taken when None.
        Returns:
            dict: role (server/client), configured, the list of the
                servers and the settings of the chosen one.
        """
        # 13.8: role (server/client) and sync settings
        from Sync import Sync
        try:
            return Sync(s.pa).info(server)
        except Exception as e:
            s.log.err("can't read sync config: %s" % e)
            return {'role': 'server', 'configured': False, 'servers': []}


    def startSync(s, user=None, server=None):
        """Starts the synchronisation with one server (13.8, 13.10).

        Args:
            user (UsersUser): the user of the request
            server (str): the name of the server of the "sync" section;
                the default server is taken when None
        Returns:
            dict or None: the task row of the started synchronisation
        """
        from Sync import Sync
        sync = Sync(s.pa)
        if not sync.isClient():
            raise SyncError(
                "sync is disabled for the server role: set "
                "\"role\": \"client\" in the \"sync\" section of "
                "configs/sync.conf")
        name = sync.resolveServer(server)
        if not name or sync.role(sync.serverConf(name)) != 'client':
            raise SyncError(
                "server \"%s\" is a server role entry: this machine "
                "cannot synchronise with it" % name)
        sync.checkConfig(sync.serverConf(name))
        with s.lock:
            s.syncServer = name
        return s.startTask('sync', 'Синхронизация', s._taskSync,
                           user=user)

    def _taskSync(s, progress):
        """Returns the task sync.

        Args:
            progress (StatusProgress): the progress of the running task: it
                                       reports the steps and stops the task on
                                       cancel
        Returns:
            dict: the task sync
        """
        from Sync import Sync
        started = now()
        sync = Sync(s.pa)
        with s.lock:
            server = getattr(s, 'syncServer', None)
        empty = {'copied': 0, 'deleted': 0, 'downloadedFiles': 0,
                 'downloadedBytes': 0, 'uploadedFiles': 0,
                 'uploadedBytes': 0, 'conflicts': [], 'server': server}
        try:
            result = sync.run(progress, server)
        except StatusCancelled:
            # 17.9: the user stopped the sync by hand
            with s.lock:
                item = {'started': started, 'finished': now(),
                        'state': 'cancelled', 'error': None,
                        'message': 'Остановлено пользователем'}
                item.update(empty)
                s.lastSync = item
                s._writeState()
            raise
        except Exception as e:
            with s.lock:
                item = {'started': started, 'finished': now(),
                        'state': 'error', 'error': str(e),
                        'message': None}
                item.update(empty)
                s.lastSync = item
                s._writeState()
            raise
        with s.lock:
            s.lastSync = {'started': started,
                          'finished': now(),
                          'state': 'done',
                          'error': None,
                          'server': result.get('server', server),
                          'copied': result.get('copied', 0),
                          'deleted': result.get('deleted', 0),
                          'downloadedFiles':
                              result.get('downloadedFiles', 0),
                          'downloadedBytes':
                              result.get('downloadedBytes', 0),
                          'uploadedFiles':
                              result.get('uploadedFiles', 0),
                          'uploadedBytes':
                              result.get('uploadedBytes', 0),
                          'conflicts': [],
                          'host': result.get('host', ''),
                          'storagePath': result.get('storagePath', ''),
                          'message': 'Синхронизация завершена'}
            s._writeState()
        return result

    def wait(s, timeout=None):
        """Waits for the object.

        Args:
            timeout (int or None): how many seconds to wait; None means without
                                   a limit
        Returns:
            dict: the wait
        """
        # Wait for the current task to finish (used by the console
        # tools and by tests): tasks live on lib/Task.py, so the state
        # is polled instead of joining a thread
        end = None if timeout is None else time.time() + timeout
        while s.isRunning():
            if end is not None and time.time() >= end:
                break
            time.sleep(0.05)
        return s.state()




    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())

from Status_Progress import StatusProgress
Status.Progress = StatusProgress
