from Users_User_Scope import UsersUserScope


class Options(dict):
    """The permissions of a user (9.x).

    The keys of the users.json "options" object stay the same; the
    object carries the rules over them: is the user an administrator,
    may the user see private objects, is the user read-only, which
    albums are available (a UsersUserScope) and whether super private
    objects are shown.
    """

    KEYS = ('is_admin', 'can_view_private', 'read_only', 'folders',
            'show_superprivate')

    def __init__(s, data=None):
        """Normalizes the options of a user.

        Args:
            data (dict or None): the "options" object of users.json.
        Returns:
            Options: the new value object.
        """
        s._name = 'options'
        data = data if isinstance(data, dict) else {}
        folders = data.get('folders', [])
        if isinstance(folders, str):
            folders = [folders]
        if not isinstance(folders, (list, tuple)):
            folders = []
        super().__init__({
            'is_admin': bool(data.get('is_admin', False)),
            'can_view_private': bool(data.get('can_view_private', False)),
            'read_only': bool(data.get('read_only', False)),
            'folders': UsersUserScope(folders),
            'show_superprivate': bool(data.get('show_superprivate', True))})

    def name(s):
        """The identifier of the user options.

        Returns:
            str: the name of the object.
        """
        return 'options'

    def isAdmin(s):
        """Whether the user is an administrator.

        Returns:
            bool: True for an administrator.
        """
        return bool(s['is_admin'])

    def canViewPrivate(s):
        """Whether the user may see private objects.

        Returns:
            bool: True when the option is on (administrators pass it
            through their own check, 6.3).
        """
        return bool(s['can_view_private'])

    def readOnly(s):
        """Whether the user may only look, without changing anything.

        Returns:
            bool: read_only does not apply to an administrator (6.5).
        """
        if s.isAdmin():
            return False
        return bool(s['read_only'])

    def showSuperprivate(s):
        """Whether super private objects are shown to the user.

        Returns:
            bool: the option has sense only for an administrator (4.3).
        """
        if not s.isAdmin():
            return False
        return bool(s['show_superprivate'])

    def folderScope(s):
        """The folders the user is allowed to work in.

        Returns:
            UsersUserScope: the available albums (empty means all).
        """
        return s['folders']


    def updated(s, data):
        """Applies the changed fields of a form.

        Args:
            data (dict): the options sent by the client; absent keys
                keep their current values.
        Returns:
            Options: a new object with the changed fields applied.
        """
        current = dict(s)
        if isinstance(data, dict):
            for key in Options.KEYS:
                if key not in data:
                    continue
                if key == 'folders':
                    current['folders'] = data['folders']
                else:
                    current[key] = bool(data[key])
        return Options(current)

    def toJson(s):
        """The options as a plain JSON dictionary (for the API).

        Returns:
            dict: the options with the folders as a plain list.
        """
        row = dict(s)
        row['folders'] = list(s['folders'])
        return row



    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())
