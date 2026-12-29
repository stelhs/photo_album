class StrontiumTplError(Exception):
    """The error of the template engine StrontiumTpl (lib/StrontiumTpl.py).

    Raised when a template is broken: a block has no matching END, a
    template named by an INSERT block is not on the disk, a block that
    is being assigned has no body, or data is assigned to a block the
    template does not have. It is an Exception, so it is caught as
    Exception too; the project code reaches it as StrontiumTpl.Error
    (the same name the JavaScript engine has).
    """

    def __init__(s, message=''):
        """Stores the text of the error.

        Args:
            message (str): the text of the error (English): what is
                wrong with the template or with the call.
        """
        text = str(message)
        super().__init__(text)
        s._name = type(s).__name__
        s.text = text

    def name(s):
        """The class name of the error.

        Returns:
            str: "StrontiumTplError".
        """
        return s._name

    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.text)
