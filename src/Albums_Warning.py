class AlbumsWarning(str):
    """One warning of the actualization.

    The text stays a string — it goes to the log, to status.json and to
    the tests — and the absolute path of the file or the folder it is
    about goes with it, so the status page can show the path with a
    copy button (17.10).
    """

    def __new__(cls, text, path=None):
        """Creates the warning from its text and the path.

        Args:
            text (str): what is wrong (Russian, for the interface).
            path (str or None): absolute path of the bad file or folder.
        Returns:
            AlbumsWarning: the new warning value.
        """
        item = str.__new__(cls, str(text))
        item._name = str(text)[:60]
        item.path = path or ''
        return item

    def name(s):
        return s._name



    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())
