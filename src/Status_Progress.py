from common import now


class StatusProgress():
    # Task-side progress object: task updates its counters, last action
    # text and warnings through it.
    """The progress object handed to a running task (17.x).

    The task reports its total, current step, message and warnings
    through it; every update is also a cancellation point: when the
    user asked to stop the task, checkCancelled raises
    StatusCancelled and the task breaks out of its loop.

    A task is a list of phases (beginPhase/endPhase): every phase has
    its own name, counters, bytes and text, so the window of the task
    shows what is being done now and how far every step has gone
    (17.12). The old setTotal/setCurrent/step calls work on the phase
    that runs now, so the tasks that were written before the phases
    keep working.
    """
    def __init__(s, status, task):
        """Creates the object.

        Args:
            status (Status): the manager of the long running tasks
            task (dict): the task row of the status page data
        """
        s._name = 'progress'
        s.status = status
        s.task = task
        # how deep the phases are nested now (a phase that runs inside
        # another one, e.g. the actualization inside a synchronization)
        s._level = 0
        s._started = {0: now()}

    def name(s):
        return s._name

    # 17.9: every update is also a point where a task stopped by the
    # user can break out of its loop (StatusCancelled)
    def checkCancelled(s):
        """Checks the cancelled.
        """
        s.status.checkCancelled(s.task)

    # ----- the phases of the task (17.12) -----

    def phases(s):
        """The list of the phases of the task (the live one).

        Returns:
            list: the phase rows: name, level, state, current, total,
                bytes, bytesTotal, text, from, to.
        """
        with s.status.lock:
            rows = s.task.get('phases')
            if not isinstance(rows, list):
                rows = []
                s.task['phases'] = rows
            return rows

    def runningPhase(s):
        """The phase that is running now (the last one that is not over).

        Returns:
            dict or None: the phase row of the current work.
        """
        rows = s.phases()
        for row in reversed(rows):
            if row.get('state') == 'running':
                return row
        return None

    def plan(s, rows):
        """Declares the stages of the whole task and their shares (17.14).

        The overall per cent of a task must go from 0 to 100 once: the
        shares of the stages are announced before the work starts, so a
        stage that turns out to be big does not push the bar back. The
        plan is declared once: a nested task (the actualization inside a
        synchronization) and a repeated call are ignored.

        Args:
            rows (list): the stages as (name, weight) pairs or dicts
                {'name': str, 'weight': number}; the weight is the share
                of the stage in the bar (any number, they are relative).
        Returns:
            list or None: the live plan rows (name, weight, state), None
                when the plan was already declared.
        """
        if s._level > 0:
            return None
        with s.status.lock:
            plan = s.task.get('plan')
            if isinstance(plan, list) and plan:
                return None
            plan = []
            for row in rows or []:
                if isinstance(row, dict):
                    name = row.get('name')
                    weight = row.get('weight', 1)
                else:
                    name = row[0]
                    weight = row[1] if len(row) > 1 else 1
                try:
                    weight = float(weight)
                except (TypeError, ValueError):
                    weight = 1.0
                plan.append({'name': str(name),
                             'weight': max(weight, 0.0),
                             'state': 'waiting'})
            if not plan:
                return None
            s.task['plan'] = plan
            s.status._writeStateThrottle()
        s.status.stateChanged()
        return plan


    def rebalance(s, weights):
        """Redistributes the shares of the stages that have not started.

        The synchronization does not know how many bytes it has to move
        before it compares the files: once it does, the two transfer
        stages take the share they both had, split by the real sizes.
        The sum of the waiting shares stays the same, so the overall
        bar never steps back (17.14).

        Args:
            weights (dict): the name of a stage -> its new weight.
        Returns:
            bool: True when the plan has changed.
        """
        with s.status.lock:
            plan = s.task.get('plan')
            if not isinstance(plan, list) or not plan:
                return False
            named = []
            for row in plan:
                if row.get('state') != 'waiting':
                    continue
                if row.get('name') in weights:
                    named.append(row)
            total = 0.0
            for row in named:
                try:
                    total += max(float(weights[row['name']]), 0.0)
                except (TypeError, ValueError):
                    pass
            if not named or total <= 0:
                return False
            shared = sum(float(row.get('weight') or 0) for row in named)
            if shared <= 0:
                shared = float(len(named))
            for row in named:
                try:
                    value = max(float(weights[row['name']]), 0.0)
                except (TypeError, ValueError):
                    value = 0.0
                row['weight'] = shared * value / total
            s.status._writeStateThrottle()
        s.status.stateChanged()
        return True


    def planRows(s):
        """The plan of the task (17.14).

        Returns:
            list: the stages: name, weight, state (waiting/running/done).
        """
        plan = s.task.get('plan')
        return plan if isinstance(plan, list) else []


    def beginPhase(s, name, total=None, bytesTotal=None, text='',
                   fromPath='', toPath='', level=None):
        """Starts a new phase of the task (17.12).

        The phase that was running becomes done; the new one is shown in
        the window of the task with its own progress bar, counters, size
        and text. beginPhase/endPhase may be nested: the phases that are
        started inside another one get a deeper level (the window indents
        them).

        Args:
            name (str): the name of the phase for the user (Russian):
                "Сканирование альбомов", "Отправка на сервер".
            total (int or None): how many items (files, folders, steps)
                the phase has; None when it is not known.
            bytesTotal (int or None): the size of the work in bytes, None
                when it is not known.
            text (str): the first line of the phase ("Файлов: 58").
            fromPath (str): where the data comes from (the window shows
                "откуда -> куда"); "" for the local work.
            toPath (str): where the data goes.
            level (int or None): the nesting level of the phase; None
                means one deeper than the phase that runs now.
        Returns:
            dict: the new phase row.
        """
        s.checkCancelled()
        if level is None:
            level = s._level
        with s.status.lock:
            rows = s.phases()
            plan = s.task.get('plan') or []
            for row in rows:
                if row.get('state') == 'running':
                    row['state'] = 'done'
                    row['finished'] = now()
                    # 17.14: the stage of the plan is over too
                    index = row.get('planIndex')
                    if index is not None and 0 <= int(index) < len(plan):
                        plan[int(index)]['state'] = 'done'
            phase = {'name': str(name), 'level': int(level),
                     'state': 'running', 'started': now(), 'finished': None,
                     'current': 0, 'total': (int(total)
                                             if total is not None else None),
                     'bytes': 0,
                     'bytesTotal': (int(bytesTotal)
                                    if bytesTotal is not None else None),
                     'text': str(text or ''), 'file': '',
                     'percent': None,
                     'from': str(fromPath or ''), 'to': str(toPath or '')}
            # 17.14: a top level phase takes its stage of the plan
            phase['planIndex'] = None
            if int(level) == 0:
                for index, row in enumerate(s.task.get('plan') or []):
                    if row.get('state') != 'waiting':
                        continue
                    if row.get('name') == phase['name']:
                        phase['planIndex'] = index
                        row['state'] = 'running'
                        break
            rows.append(phase)
            s.task['message'] = str(name)
            s._level = int(level) + 1
            s._started[s._level] = now()
            s.status._writeStateThrottle()
        s.status.stateChanged()
        return phase

    def endPhase(s, state='done', text=None):
        """Finishes the phase that is running now (17.12).

        Args:
            state (str): "done" or "error".
            text (str): the final line of the phase; the previous one is
                kept when it is None.
        Returns:
            dict or None: the phase that was finished, None when no phase
                was running.
        """
        with s.status.lock:
            phase = s.runningPhase()
            if phase is not None:
                phase['state'] = str(state or 'done')
                phase['finished'] = now()
                if text is not None:
                    phase['text'] = str(text)
                # 17.14: the stage of the plan is over
                index = phase.get('planIndex')
                plan = s.task.get('plan') or []
                if index is not None and 0 <= int(index) < len(plan):
                    plan[int(index)]['state'] = 'done' 
            s._level = max(s._level - 1, 0)
            s._started[s._level] = now()
            s.status._writeStateThrottle()
        s.status.stateChanged()
        return phase

    def phaseTotal(s, total):
        """Sets the total of the phase that is running now.

        Args:
            total (int): the total number of the items of the phase.
        Returns:
            None: the method changes the progress of the task.
        """
        s.setTotal(total)

    def phaseBytes(s, add=0, total=None):
        """Adds the transferred bytes to the phase that is running now.

        Args:
            add (int): how many bytes were transferred.
            total (int or None): the full size of the phase in bytes.
        Returns:
            None: the method changes the progress of the task.
        """
        s.checkCancelled()
        with s.status.lock:
            phase = s.runningPhase()
            if phase is None:
                return
            if add:
                phase['bytes'] = int(phase.get('bytes') or 0) + int(add)
            if total is not None:
                phase['bytesTotal'] = int(total)
            s.status._writeStateThrottle()
        s.status.stateChanged()

    def phasePercent(s, value):
        """Sets the per cent that the tool of the phase reports (17.12).

        rsync knows its own per cent of the transfer; the window shows it
        instead of guessing by the counters.

        Args:
            value (int): the per cent 0..100 of the phase that runs now.
        Returns:
            None: the method changes the progress of the task.
        """
        s.checkCancelled()
        with s.status.lock:
            phase = s.runningPhase()
            if phase is None:
                return
            try:
                number = max(0, min(99, int(value)))
            except (TypeError, ValueError):
                return
            if phase.get('percent') == number:
                return
            phase['percent'] = number
            s.status._writeStateThrottle()
        s.status.stateChanged()

    def phaseFile(s, name):
        """Remembers the file the phase is working on now (17.12).

        Args:
            name (str): the name of the file (the relative path in the
                storage for the synchronization).
        Returns:
            None: the method changes the progress of the task.
        """
        s.checkCancelled()
        with s.status.lock:
            phase = s.runningPhase()
            if phase is None:
                return
            text = str(name or '')
            if phase.get('file') == text:
                return
            phase['file'] = text
            s.status._writeStateThrottle()
        s.status.stateChanged()

    def phaseText(s, text):
        """Sets the line of the phase that is running now.

        Args:
            text (str): what the phase is doing now.
        Returns:
            None: the method changes the progress of the task.
        """
        s.setMessage(text)

    def setTotal(s, total):
        """Sets the total.

        Args:
            total (int): the total number of the steps
        """
        s.status.checkCancelled(s.task)
        s.status._taskUpdate(s.task, total=total)

    def setMessage(s, message):
        """Sets the message.

        Args:
            message (str): the text of the message for the user
        """
        s.status.checkCancelled(s.task)
        s.status._taskUpdate(s.task, message=str(message))

    def step(s, n=1):
        """Returns the step.

        Args:
            n (int): how many
        """
        s.status.checkCancelled(s.task)
        s.status._taskUpdate(s.task, add=n)

    def setCurrent(s, value):
        """Sets the current.

        Args:
            value (int): the number of the items done so far
        """
        s.status.checkCancelled(s.task)
        s.status._taskUpdate(s.task, current=int(value))

    def reset(s, total=None):
        """Resets the object.

        Args:
            total (int): the total number of the steps
        """
        s.status.checkCancelled(s.task)
        s.status._taskReset(s.task, total=total)

    def addWarning(s, warning):
        """Adds the warning.

        Args:
            warning (AlbumsWarning): the warning to report
        """
        s.status._taskUpdate(s.task, warning=str(warning))

    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())
