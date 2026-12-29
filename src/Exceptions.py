class AppError(Exception):
    """The base class of all application errors of the photo album.

    An error of the domain layer: the message is for the log and the
    developers (English); the API layer turns the class (or the code of
    CodedError) into the HTTP status and the errCode of the answer.
    The name of an error is the name of its class: it is what the log,
    the console and the tests use to tell errors apart.
    """

    def __init__(s, *args):
        """Stores the message and the class name of the error.

        Args:
            args (dict): the parameters of the HTTP request (the query string
                         and the groups of the route) or the arguments of the
                         call
        Returns:
            AppError: the new error object.
        """
        super().__init__(*args)
        s._name = type(s).__name__

    def name(s):
        """The class name of the error.

        Returns:
            str: the identifier of the error.
        """
        return s._name

    def __repr__(s):
        return "%s:%s" % (s.name(), str(s))


class AlbumError(AppError):
    """An error of the album folders: bad name, bad move, failed delete."""
class AlbumNotFound(AlbumError):
    """The album folder was not found by its path."""
class AlbumAlreadyExisted(AlbumError):
    """An album with that name (slug) already exists in the parent folder."""


class FolderNotFound(AppError):
    """The album path does not exist in the storage."""


class PhotoError(AppError):
    """An error of a photo link or of a photo metadata change."""
class PhotoNotFound(PhotoError):
    """The photo (blob link) was not found."""


class LinkNotFound(AppError):
    """An album link with that name is not present in the folder."""


class LinkError(AppError):
    """A link cannot be created, replaced or removed on the disk."""


class CodedError(AppError):
    """An application error with a machine readable code (see 6.5/15.4).

    The code goes to the JSON answer as errCode and decides the HTTP
    status (authErr 401, notFound 404, accessDenied 403, ...).
    """

    def __init__(s, message='', code=''):
        """Stores the message and the machine code of the error.

        Args:
            message (str): the English text for the log and the developer.
            code (str): the errCode of the API answer.
        Returns:
            CodedError: the new error object.
        """
        super().__init__(message)
        s._code = code

    def code(s):
        """The machine code of the error.

        Returns:
            str: the errCode of the API answer.
        """
        return s._code


class UploadError(CodedError):
    """A media upload was rejected: too large, wrong type, no quota/space."""
class ArchiveError(CodedError):
    """An archive cannot be made or handled: limits, busy, bad kind."""
class ArchiveNotFound(ArchiveError):
    """The archive with that id does not exist (or is expired)."""
class ArchiveTooLarge(ArchiveError):
    """The archive would be bigger than the allowed limit (14.x, 5.x)."""

    def __init__(s, message=''):
        """Stores the message with the machine code of the error.

        Args:
            message (str): the English text for the log.
        Returns:
            ArchiveTooLarge: the new error object.
        """
        super().__init__(message, code='tooLarge')


class StorageError(AppError):
    """The storage itself is broken: a missing directory, a bad file."""


class BlobError(AppError):
    """An error of a media blob: bad name, missing file, failed check."""
class BlobNotFound(BlobError):
    """The blob with that hash is not in the storage."""
class BlobHashError(BlobError):
    """The text is not a blob hash (not 64 lower case hex digits)."""
class BlobNameError(BlobError):
    """The text is not a blob file name ("<hash>.<ext>")."""


class MetaError(AppError):
    """An error of the metadata of a blob or of a folder."""
class MetaFieldError(MetaError):
    """A required field is absent in the metadata."""
class MetaConflictError(MetaError):
    """Two metadata files of one blob conflict and need a manual decision."""


class TagError(AppError):
    """A tag value is not acceptable."""


class PrivacyError(AppError):
    """A privacy level is not one of public/private/superPrivate."""


class SyncError(AppError):
    """The synchronisation failed: SSH, rsync, config, the server list."""


class StatusBusy(AppError):
    """A task is already running (or a new one cannot be started now)."""
class StatusCancelled(AppError):
    """The task was stopped by the user (the cancellation point raises it)."""


class AccessDenied(AppError):
    """The user has no right for this operation."""


class UserNotRegistredError(AppError):
    """There is no user with that login (or id)."""
class UserNotAuthorized(AppError):
    """The session is absent, expired or the user is disabled."""
class UserError(AppError):
    """A user cannot be created, changed or deleted (bad data, conflict)."""
class OptionsError(AppError):
    """The options of a user have a value that is not acceptable."""


class SessionError(AppError):
    """A browser session cannot be issued or used."""


class TreeError(AppError):
    """tree.json is broken or has an invalid format."""
class TreeNodeNotFound(TreeError):
    """The node is absent in tree.json."""


class WarningError(AppError):
    """A warning cannot be built (bad level or code)."""


class VideoConvertError(AppError):
    """A video cannot be converted or the conversion is not possible here."""
