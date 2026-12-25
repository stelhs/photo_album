class Session(dict):
    """One browser session of a user: the auth code and its expiry.

    A dict, because users.json keeps the sessions in that shape; the
    object knows how to check whether the session is still alive.
    """

    def __init__(s, code, expired=None):
        """Stores the code and the moment it expires.

        Args:
            code (str): the value of the authCode cookie.
            expired (float or None): unix time of the expiry.
        Returns:
            Session: the new value object.
        """
        s._name = 'session'
        super().__init__({'code': str(code), 'expired': expired})

    def name(s):
        """The identifier of the session.

        Returns:
            str: the name of the object.
        """
        return 'session:%s' % s.get('code')

    def code(s):
        """The auth code of the session.

        Returns:
            str: the value of the cookie.
        """
        return s.get('code')

    def expired(s):
        """The moment the session expires.

        Returns:
            float or None: unix time, None when it never expires.
        """
        return s.get('expired')

    def isExpired(s, moment):
        """Checks whether the session is over at a given moment.

        Args:
            moment (float): unix time to check against.
        Returns:
            bool: True when the expiry is absent or already passed.
        """
        expired = s.expired()
        if not expired:
            return True
        return moment > expired



    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())
