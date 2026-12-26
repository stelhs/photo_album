import re

from Exceptions import *
from Album_Blob_Hash import AlbumBlobHash


class AlbumBlobName(str):
    """The file name of a blob: "<sha256>.<ext>".

    Album.Blob.Name (27.x) is a value object of the blob: the storage
    names every physical media file by the hash of its content and the
    extension of its type; the name keeps those two parts apart and
    validates the shape (5.x, 6.2). It is a part of the blob:
    Album_Blob_Name.py -> AlbumBlobName -> Album.Blob.Name.
    """

    BLOB_RE = re.compile(r'^([0-9a-f]{64})\.([a-z0-9]{1,5})$')

    def __new__(cls, value):
        """Creates the name from its text form.

        Args:
            value (str): the file name of a blob.
        Returns:
            AlbumBlobName: the new value object.
        """

        item = str.__new__(cls, str(value))
        item._name = str(value)
        return item

    def name(s):
        """The file name of the blob with its extension.

        Returns:
            str: the name of the object.
        """
        return str(s)

    @staticmethod
    def parse(value):
        """Reads a blob name out of a text, without raising.

        Args:
            value (str): a candidate file name.
        Returns:
            AlbumBlobName or None: None when the text is not a blob name.
        """
        text = str(value or '')
        if not AlbumBlobName.BLOB_RE.match(text):
            return None
        return AlbumBlobName(text)

    @staticmethod
    def fromString(value):
        """Reads a blob file name out of a text, raising on a bad one.

        Args:
            value (str): the file name of a blob.
        Returns:
            AlbumBlobName: the parsed name.
        Raises:
            BlobNameError: the text is not "<hash>.<ext>".
        """
        parsed = AlbumBlobName.parse(value)
        if parsed is None:
            raise BlobNameError("not a blob name: %r" % (value,))
        return parsed

    @staticmethod
    def fromHash(hash, ext):
        """Builds a blob name from a hash and an extension.

        Args:
            hash (AlbumBlobHash or str): the blob hash.
            ext (str): the file extension without the dot.
        Returns:
            AlbumBlobName: "<hash>.<ext>".
        """
        return AlbumBlobName("%s.%s" % (str(hash), str(ext).lstrip('.')))

    def hash(s):
        """The hash part of the name.

        Returns:
            AlbumBlobHash: sha256 of the blob content.
        """
        return AlbumBlobHash(str(s).split('.', 1)[0])

    def ext(s):
        """The extension part of the name.

        Returns:
            str: the extension in lower case ('' when there is none).
        """
        return str(s).rsplit('.', 1)[-1].lower() if '.' in s else ''

    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())
