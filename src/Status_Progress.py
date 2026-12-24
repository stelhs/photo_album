
class StatusProgress():
    # Task-side progress object: task updates its counters, last action
    # text and warnings through it.
    def __init__(s, status, task):
        s.status = status
        s.task = task

    # 17.9: every update is also a point where a task stopped by the
    # user can break out of its loop (StatusCancelled)
    def checkCancelled(s):
        s.status.checkCancelled(s.task)

    def setTotal(s, total):
        s.status.checkCancelled(s.task)
        s.status._taskUpdate(s.task, total=total)

    def setMessage(s, message):
        s.status.checkCancelled(s.task)
        s.status._taskUpdate(s.task, message=str(message))

    def step(s, n=1):
        s.status.checkCancelled(s.task)
        s.status._taskUpdate(s.task, add=n)

    def setCurrent(s, value):
        s.status.checkCancelled(s.task)
        s.status._taskUpdate(s.task, current=int(value))

    def reset(s, total=None):
        s.status.checkCancelled(s.task)
        s.status._taskReset(s.task, total=total)

    def addWarning(s, warning):
        s.status._taskUpdate(s.task, warning=str(warning))
