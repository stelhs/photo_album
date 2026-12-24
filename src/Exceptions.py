class AppError(Exception):
    pass


class AlbumError(AppError):
    pass
class AlbumNotFound(AlbumError):
    pass
class AlbumAlreadyExisted(AlbumError):
    pass


class FolderNotFound(AppError):
    pass


class PhotoError(AppError):
    pass
class PhotoNotFound(PhotoError):
    pass


class CodedError(AppError):
    # Application error with a machine readable code (see 6.5/15.4)
    def __init__(s, message='', code=''):
        super().__init__(message)
        s._code = code

    def code(s):
        return s._code


class UploadError(CodedError):
    pass


class ArchiveError(CodedError):
    pass
class ArchiveNotFound(ArchiveError):
    pass
    pass


class StorageError(AppError):
    pass


class BlobError(AppError):
    pass
    pass


class SyncError(AppError):
    pass


class StatusBusy(AppError):
    pass


class StatusCancelled(AppError):
    # 17.9: the running task was stopped by the user
    pass


class AccessDenied(AppError):
    pass


class UserNotRegistredError(AppError):
    pass

class UserNotAuthorized(AppError):
    pass


class TreeError(AppError):
    pass

class TreeNodeNotFound(TreeError):
    pass
