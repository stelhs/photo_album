import time
import threading


class AlbumsBlobsImagePool():
    # 21.7: the queue of the image generations (thumbnails and previews) with
    # a priority lane for the viewer of the photos. Pillow is CPU-heavy on a
    # small server, so only AlbumsBlobs.IMAGE_THREADS images are made at once;
    # the viewer marks its requests (GET /api/media/<hash>?priority=1) and
    # they go before every ordinary request: the photo on the screen must not
    # get the 16x16 placeholder because the tiles of a folder took the slots.
    """The pool of the image generations with a priority lane (21.2, 21.7).

    Keeps the limit of the thumbnails and previews made at once and the
    queue of the requests that wait for a free slot. A priority request
    (the viewer of the photos: ?priority=1) is served before every
    ordinary one that waits in the queue; ordinary requests are served
    in their order. The waiting is bounded by the timeout of the caller:
    a request that did not get a slot gets the placeholder instead.
    """
    def __init__(s, limit):
        """Creates the pool of the image generations.

        Args:
            limit (int): how many generations may run at the same time
                (at least one).
        Returns:
            AlbumsBlobsImagePool: the new pool of the generations.
        """
        s._name = 'images'
        s._limit = max(1, int(limit))
        s._busy = 0
        s._waiting = []
        s._cond = threading.Condition()

    def name(s):
        """The name of the object.

        Returns:
            str: always 'images'.
        """
        return s._name

    def limit(s):
        """The number of the image generations allowed at once.

        Returns:
            int: how many generations may run at the same time.
        """
        return s._limit

    def busy(s):
        """How many image generations are running now.

        Returns:
            int: the number of the taken slots of the pool.
        """
        with s._cond:
            return s._busy

    def waiting(s):
        """How many image requests wait for a slot now.

        Returns:
            int: the length of the queue, the priority ones included.
        """
        with s._cond:
            return len(s._waiting)

    def acquire(s, priority=False, timeout=None):
        """Waits for a free slot of the image generations.

        Args:
            priority (bool): True for the viewer of the photos: such a
                request is served before the ordinary ones that wait in
                the queue now.
            timeout (float or None): how long to wait for a free slot,
                in seconds; None means to wait as long as it takes.
        Returns:
            bool: True when the slot is taken (the caller has to call
                release()), False when the time is out.
        """
        deadline = None if timeout is None else time.time() + timeout
        ticket = {'priority': bool(priority)}
        with s._cond:
            s._waiting.append(ticket)
            try:
                while True:
                    if s._busy < s._limit and s.nextTicket() is ticket:
                        s._waiting.remove(ticket)
                        s._busy += 1
                        return True
                    if deadline is None:
                        s._cond.wait()
                        continue
                    left = deadline - time.time()
                    if left <= 0:
                        return False
                    s._cond.wait(left)
            finally:
                if ticket in s._waiting:
                    s._waiting.remove(ticket)
                    s._cond.notify_all()

    def release(s):
        """Gives the slot back (one generation is over).

        Returns:
            None: the slot is free again, the waiting requests are woken.
        """
        with s._cond:
            if s._busy > 0:
                s._busy -= 1
            s._cond.notify_all()

    def nextTicket(s):
        """The request that gets the next free slot.

        Returns:
            dict or None: the ticket of the first priority request, or
                of the first ordinary request when no priority one waits,
                or None when the queue is empty.
        """
        for ticket in s._waiting:
            if ticket['priority']:
                return ticket
        return s._waiting[0] if s._waiting else None

    def __repr__(s):
        return "%s:%d/%d" % (type(s).__name__, s.busy(), s._limit)
