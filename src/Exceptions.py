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


class UploadError(AppError):
    pass


class StorageError(AppError):
    pass


class BlobError(AppError):
    pass


class SyncError(AppError):
    pass


class StatusBusy(AppError):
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
