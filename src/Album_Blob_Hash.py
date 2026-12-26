import re

from Exceptions import *


class AlbumBlobHash(str):
    """The identity of a blob: the sha256 hash of its content.

    Album.Blob.Hash (27.x) is a value object of the blob: a ``str``
    subclass, so a hash goes wherever a hash string went before, but it
    knows the rules of a hash — the validation of the text and the name
    of the blob file that carries it. It is a part of the blob:
    Album_Blob_Hash.py -> AlbumBlobHash -> Album.Blob.Hash.
    """

    HASH_RE = re.compile(r'^[0-9a-f]{64}$')

    def __new__(cls, value):
        """Creates the hash from its text form.

        Args:
            value (str): 64 hex digits.
        Returns:
            AlbumBlobHash: the new value object.
        """

        item = str.__new__(cls, str(value))
        item._name = str(value)
        return item

    def name(s):
        """The hash text of the blob.

        Returns:
            str: the name of the object.
        """
        return str(s)

    @staticmethod
    def parse(value):
        """Reads a hash out of a text, without raising.

        Args:
            value (str): a candidate hash (a file name tail, a query
                parameter, a metadata field).
        Returns:
            AlbumBlobHash or None: None when the text is not a blob hash.
        """
        text = str(value or '').strip()
        if not AlbumBlobHash.HASH_RE.match(text):
            return None
        return AlbumBlobHash(text)

    @staticmethod
    def fromString(value):
        """Reads a hash out of a text, raising when it is not a hash.

        Args:
            value (str): the text with the hash.
        Returns:
            AlbumBlobHash: the parsed hash.
        Raises:
            BlobHashError: the text is not 64 lower case hex digits.
        """
        parsed = AlbumBlobHash.parse(value)
        if parsed is None:
            raise BlobHashError("not a blob hash: %r" % (value,))
        return parsed

    @staticmethod
    def isValid(value):
        """Checks whether a text looks like a blob hash.

        Args:
            value (str): the text to check.
        Returns:
            bool: True when it is 64 lower case hex digits.
        """
        return AlbumBlobHash.HASH_RE.match(str(value or '')) is not None

    def blobName(s, ext):
        """Builds the blob file name for an extension.

        Args:
            ext (str): file extension, with or without the leading dot.
        Returns:
            AlbumBlobName: the file name "<hash>.<ext>" of this blob.
        """
        # Local import: the name keeps the hash, so Album_Blob_Name
        # imports this module at the top and no cycle appears
        from Album_Blob_Name import AlbumBlobName
        return AlbumBlobName("%s.%s" % (str(s), str(ext).lstrip('.')))

    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())
