
class StatusProgress():
    # Task-side progress object: task updates its counters, last action
    # text and warnings through it.
    """The progress object handed to a running task (17.x).

    The task reports its total, current step, message and warnings
    through it; every update is also a cancellation point: when the
    user asked to stop the task, checkCancelled raises
    StatusCancelled and the task breaks out of its loop.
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

    def name(s):
        return s._name

    # 17.9: every update is also a point where a task stopped by the
    # user can break out of its loop (StatusCancelled)
    def checkCancelled(s):
        """Checks the cancelled.
        """
        s.status.checkCancelled(s.task)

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
