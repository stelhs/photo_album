class AppError(Exception):
    pass


class AlbumError(AppError):
    pass
class AlbumNotFound(AlbumError):
    pass
class AlbumAlreadyExisted(AlbumError):
    pass


class PhotoError(AppError):
    pass
class PhotoNotFound(PhotoError):
    pass


class UploadError(AppError):
    pass


class StorageError(AppError):
    pass


class UserNotRegistredError(AppError):
    pass

class UserNotAuthorized(AppError):
    pass
