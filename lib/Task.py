import threading
import time
from Syslog import *
from common import *
import traceback


class Task():
    """The thread of the project libraries (22.x).

    The only way to run background work: a named task with a state
    (running, paused, stopping, stopped), a stop request, a periodic
    timer, the list of the live tasks and the StopException that the
    task raises when it is stopped while sleeping. Threads are never
    created directly in the project.
    """
    listTasks = []
    listTasksLock = threading.Lock()
    lastId = 0
    class StopException(Exception):
        pass

    class Err(Exception):
        pass

    class RemoveErr(Err):
        pass

    class WaitTimeoutErr(Err):
        pass

    class AlreadyExistErr(Err):
        pass

    taskErrorCb = None

    def __init__(s, name, fn=None, exitCb=None, autoremove=False):
        """Creates the object.

        Args:
            name (str): the name (of the link, of the album or of the file it
                        is about)
            fn (callable): the function to run
            exitCb (callable): called when the task is finished
            autoremove (bool): True to remove the task when it is finished
        """
        s._name = name
        s.fn = fn
        s.fnArgs = None
        s.exitCb = exitCb
        s.autoremove = autoremove
        s.log = Syslog("task_%s" % name)

        s._state = "stopped"
        s._tid = None
        s._removing = False
        s._msgQueue = []
        s._msgQueueLock = threading.Lock()
        s._apiLock = threading.Lock()
        s._inSleep = None


        if Task.taskByName(name):
            raise Task.AlreadyExistErr("Task with name '%s' is existed" % name)

        s.log.mute('debug')
        s.log.debug("created")
        s._ev = threading.Event()
        s._alive = False

        with Task.listTasksLock:
            Task.lastId += 1
            s._id = Task.lastId
            Task.listTasks.append(s)


    def iAmAlive(s):
        """Returns the i am alive.
        """
        s._alive = True


    def checkForAlive(s):
        """Checks the for alive.
        """
        s._alive = False


    def isAlived(s):
        return s._alive


    def setFreezed(s):
        """Sets the freezed.
        """
        s.setState("freezed")


    def sendMessage(s, msg=""):
        """Sends the message.

        Args:
            msg (str): the message for the log
        """
        with s._msgQueueLock:
            s._msgQueue.append(msg)
        s._ev.set()


    def message(s):
        """Returns the message.
        Returns:
            str: the message
        """
        s._ev.clear()
        with s._msgQueueLock:
            if not len(s._msgQueue):
                return None

            msg = s._msgQueue[0]
            s._msgQueue.remove(msg)
            return msg


    def dropMessages(s):
        """Drops the messages.
        """
        with s._msgQueueLock:
            s._msgQueue = []


    def waitMessage(s, timeoutSec = 0):
        """Waits for the message.

        Args:
            timeoutSec (int): how many seconds to wait
        Returns:
            str: the wait message
        """
        sec = 0
        while 1:
            if timeoutSec and sec >= timeoutSec:
                break
            sec += 1
            s._ev.wait(1)
            if s.isRemoving():
                return s.message()
            msg = s.message()
            if msg is not None:
                return msg
        return s.message()


    def start(s):
        """Starts the object.
        """
        with s._apiLock:
            if s.state() != "stopped":
                return
            s.log.debug("start")
            # the state is set before the thread starts: a short task
            # could finish first and its 'stopped' would be overwritten
            s.setState("running")
            t = threading.Thread(target=s.thread, daemon=True, args=(s._name, ))
            t.start()


    def setFn(s, cb, args=None):
        """Sets the fn.

        Args:
            cb (callable): the function to call back
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
        """
        with s._apiLock:
            s.fn = cb
            s.fnArgs = args


    def thread(s, name):
        """Returns the thread.

        Args:
            name (str): the name (of the link, of the album or of the file it
                        is about)
        """
        s._tid = threading.get_native_id()
        try:
            if s.fnArgs:
                s.fn(s.fnArgs)
            else:
                s.fn()

        except Task.StopException:
            s.log.debug("caughted Task.StopException")
        except Exception as e:
            with s._apiLock:
                trace = traceback.format_exc()
                s.log.err("Task %s Exception: %s" % (s.name(), trace))
                print("Task %s Exception: %s" % (s.name(), trace))
                if Task.taskErrorCb:
                    Task.taskErrorCb(s, trace)

        if s.exitCb:
            s.log.debug("call exitCb")
            try:
                s.exitCb()
            except Task.StopException:
                pass

        with s._apiLock:
            s.setState("stopped")
            if s.isRemoving() or s.autoremove:
                with Task.listTasksLock:
                    if s in Task.listTasks:
                        Task.listTasks.remove(s)
                s.setState("removed")
                s.log.debug("removed by flag")


    def stop(s):
        """Stops the object.
        """
        with s._apiLock:
            if s.state() != "running":
                return
            s.log.debug("set state stopping")
            s.setState("stopping")


    def restart(s):
        """Returns the restart.
        """
        s.stop()
        while 1:
            s.sleep(100)
            if s.state() == "stopped":
                break
        s.start()


    def pause(s):
        """Returns the pause.
        """
        with s._apiLock:
            s.log.debug("paused")
            s.setState("paused")


    def resume(s):
        """Returns the resume.
        """
        with s._apiLock:
            if s.state() != "paused":
                return
            s.log.debug("resumed")
            s.setState("running")


    def remove(s):
        """Removes the object.
        """
        with s._apiLock:
            if s.state() == "stopped":
                with Task.listTasksLock:
                    if s in Task.listTasks:
                        Task.listTasks.remove(s)
                s.setState("removed")
                s.log.debug("removed immediately")
                return

            s.log.debug("removing..")
            s.log.debug("stopping")
            s._removing = True
            s.setState("stopping")

        for i in range(30):
            if s.state() == "removed":
                return
            s.sleep(100)
        raise Task.RemoveErr('task %s: can`t removed' % s.name())


    def isRemoving(s):
        return s._removing


    def name(s):
        return s._name


    def id(s):
        return s._id


    def tid(s):
        return s._tid


    def setState(s, state):
        """Sets the state.

        Args:
            state (dict): a plain dictionary with the stored state
        """
        s._state = state
        s.log.debug("set state %s" % state)


    def state(s):
        return s._state


    @staticmethod
    def setErrorCb(cb):
        """Sets the error cb.

        Args:
            cb (callable): the function to call back
        """
        Task.taskErrorCb = cb


    @staticmethod
    def doObserveTasks():
        """Returns the do observe tasks.
        """
        ot = Task.observeTask
        while 1:
            with Task.listTasksLock:
                for t in Task.listTasks:
                    if t.state() == "running":
                        t.checkForAlive()

            Task.sleep(10000)
            with Task.listTasksLock:
                for t in Task.listTasks:
                    if t.state() != "running":
                        continue
                    if not t.isAlived():
                        t.setFreezed()
                        if t.exitCb:
                            t.exitCb()
                        ot.log.info("task %d:%s is freezed" % (
                            t.id(), t.name()))
                        telegram = getattr(ot, 'telegram', None)
                        if telegram:
                            telegram.send(
                                "task %d:%s is freezed. Task stopped." % (
                                    t.id(), t.name()))


    @staticmethod
    def runObserveTasks():
        """Runs the observe tasks.
        """
        Task.observeTask = Task("observe", Task.doObserveTasks)
        Task.observeTask.start()


    @staticmethod
    def taskById(id):
        """Returns the task by id.

        Args:
            id (str): the identifier of the object
        Returns:
            int: the task by id
        """
        with Task.listTasksLock:
            for t in Task.listTasks:
                if t.id() == id:
                    return t
        return None


    @staticmethod
    def taskByTid(tid):
        """Returns the task by tid.

        Args:
            tid (int): the thread id of the task
        Returns:
            Task or None: the task by tid
        """
        with Task.listTasksLock:
            for t in Task.listTasks:
                if t.tid() == tid:
                    return t
        return None


    @staticmethod
    def taskByName(name):
        """Returns the task by name.

        Args:
            name (str): the name (of the link, of the album or of the file it
                        is about)
        Returns:
            str: the task by name
        """
        with Task.listTasksLock:
            for t in Task.listTasks:
                if t.name() == name:
                    return t
        return None


    @staticmethod
    def sleep(interval = 0, name=""):
        """Returns the sleep.

        Args:
            interval (int): how many seconds between the runs
            name (str): the name (of the link, of the album or of the file it
                        is about)
        """
        tid = Task.currTid()
        task = Task.taskByTid(tid)
        if not task:
#            print("sleep in not task %d" % interval)
            time.sleep(interval / 1000)
            return

        t = interval
        while (1):
            task._inSleep = (name, t, interval)
            task.iAmAlive()
            if task.state() == "stopping":
                task.log.debug("caught state stopping in sleep()")
                task._inSleep = None
                raise Task.StopException

            while(task.state() == "paused"):
                time.sleep(1/10)
                if task.state() == "stopping":
                    task.log.debug("caught state stopping in sleep()")
                    task._inSleep = None
                    raise Task.StopException

            if t >= 100:
                time.sleep(1/10)
                t -= 100

            if t <= 0:
                break
        task._inSleep = None


    @staticmethod
    def wait(conditionFn, timeoutSec=0, pollInterval=100):
        """Waits for the object.

        Args:
            conditionFn (callable): called with no arguments; the task runs
                                    only while it returns True
            timeoutSec (int): how many seconds to wait
            pollInterval (int): how many seconds between the checks
        """
        startTime = now()
        while True:
            if conditionFn():
                return
            if timeoutSec and (now() - startTime) > timeoutSec:
                raise Task.WaitTimeoutErr('timeout exceded')
            Task.sleep(pollInterval)


    @staticmethod
    def asyncRunSingle(name, fn, exitCb = None):
        """Returns the async run single.

        Args:
            name (str): the name (of the link, of the album or of the file it
                        is about)
            fn (callable): the function to run
            exitCb (callable): called when the task is finished
        Returns:
            Task: the async run single
        """
        tname = "Async_%s" % name
        task = Task.taskByName(tname)
        if task:
            task.remove()

        def do():
            fn()
            task.remove()
        task = Task(tname, do, exitCb)
        task.start()
        return task


    @staticmethod
    def asyncRun(name, fn, exitCb = None):
        """Returns the async run.

        Args:
            name (str): the name (of the link, of the album or of the file it
                        is about)
            fn (callable): the function to run
            exitCb (callable): called when the task is finished
        Returns:
            Task: the async run
        """
        if not hasattr(Task.asyncRun, 'id'):
            Task.asyncRun.id = 1
        else:
            Task.asyncRun.id += 1

        def do():
            fn()
            task.remove()
        task = Task("Async_%s_%d" % (name, Task.asyncRun.id), do, exitCb)
        task.start()
        return task


    def __str__(s):
        str = "task %d:%s/%s:%s" % (s._id, s.name(), s.state(), s.tid())
        if s.isRemoving():
            str += ":removing"
        if s._inSleep:
            str += ":inSleep(%s%d/%d)" % s._inSleep
        return str


    def __repr__(s):
        return str(s)


    @staticmethod
    def setTimeout(name, intervalMs, cb):
        """Sets the timeout.

        Args:
            name (str): the name (of the link, of the album or of the file it
                        is about)
            intervalMs (int): how many milliseconds between the runs
            cb (callable): the function to call back
        Returns:
            Task: the timeout after the change
        """
        def timeout():
            nonlocal task
            Task.sleep(intervalMs)
            task.log.info("timeout expire")
            cb()
            task.remove()

        task = Task('timeout_task_%s' % name, timeout)
        task.start()
        return task


    @staticmethod
    def setPeriodic(name, intervalMs, cb):
        """Sets the periodic.

        Args:
            name (str): the name (of the link, of the album or of the file it
                        is about)
            intervalMs (int): how many milliseconds between the runs
            cb (callable): the function to call back
        Returns:
            Task: the periodic after the change
        """
        def do():
            nonlocal task
            while 1:
                Task.sleep(intervalMs)
                cb()

        task = Task('periodic_task_%s' % name, do)
        task.start()
        return task


    @staticmethod
    def currTid():
        """Returns the curr tid.
        Returns:
            int: the curr tid
        """
        return threading.get_native_id()


    @staticmethod
    def currTask():
        """Returns the curr task.
        Returns:
            Task or None: the curr task
        """
        return Task.taskByTid(Task.currTid())


    @staticmethod
    def printList(wildcard='*'):
        """Returns the print list.

        Args:
            wildcard (str): the pattern of the names to match
        """
        with Task.listTasksLock:
            for tsk in Task.listTasks:
                if wildcardMatch(wildcard, tsk.name()):
                    print("%s" % tsk)


t = Task('main')
t._state = "running"
t._tid = threading.get_native_id()
