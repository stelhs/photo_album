class UsersUserScope(list):
    """The albums a user is allowed to work in (6.4, UsersUser.Scope).

    The scope of the permissions of one user: an empty list means
    "every album"; otherwise the listed albums and all their subalbums
    are available. It is a part of UsersUser (src/Users_User_Scope.py),
    the options of the user keep it under "folders".
    """

    def __init__(s, items=None):
        """Normalizes the list of album paths.

        Args:
            items (list or None): album paths from the user options.
        Returns:
            UsersUserScope: the new value object.
        """
        s._name = 'scope'
        super().__init__([str(item).strip() for item in (items or [])
                          if str(item).strip()])

    def name(s):
        """The identifier of the album scope.

        Returns:
            str: the name of the object.
        """
        return 'scope'

    def isAll(s):
        """Whether every album of the storage is in scope.

        Returns:
            bool: True for an empty scope.
        """
        return not len(s)

    def allows(s, path):
        """Checks whether an album path is inside the scope.

        Args:
            path (str): the album path ("a/b").
        Returns:
            bool: True when the album or one of its parents is listed.
        """
        if s.isAll():
            return True
        path = str(path or '')
        for item in s:
            if path == item or path.startswith(item + '/'):
                return True
        return False



    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())
