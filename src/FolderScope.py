class FolderScope(list):
    """The folders a user is allowed to work in (6.4).

    An empty list means "every folder"; otherwise the listed folders
    and all their subfolders are available.
    """

    def __init__(s, items=None):
        """Normalizes the list of folders.

        Args:
            items (list or None): folder paths from the user options.
        Returns:
            FolderScope: the new value object.
        """
        s._name = 'scope'
        super().__init__([str(item).strip() for item in (items or [])
                          if str(item).strip()])

    def name(s):
        """The identifier of the folder scope.

        Returns:
            str: the name of the object.
        """
        return 'scope'

    def isAll(s):
        """Whether every folder of the storage is in scope.

        Returns:
            bool: True for an empty scope.
        """
        return not len(s)

    def allows(s, path):
        """Checks whether an album path is inside the scope.

        Args:
            path (str): the album path ("a/b").
        Returns:
            bool: True when the folder or one of its parents is listed.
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
