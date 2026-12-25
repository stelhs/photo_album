import re

from Exceptions import *


class BlobHash(str):
    """The identity of a blob: the sha256 hash of its content.

    A ``str`` subclass, so a hash goes wherever a hash string went
    before, but it knows the rules of a hash: validation of the text
    and the name of the blob file that carries it.
    """

    HASH_RE = re.compile(r'^[0-9a-f]{64}$')

    def __new__(cls, value):
        """Creates the hash from its text form.

        Args:
            value (str): 64 hex digits.
        Returns:
            BlobHash: the new value object.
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
            BlobHash or None: None when the text is not a blob hash.
        """
        text = str(value or '').strip()
        if not BlobHash.HASH_RE.match(text):
            return None
        return BlobHash(text)

    @staticmethod
    def fromString(value):
        """Reads a hash out of a text, raising when it is not a hash.

        Args:
            value (str): the text with the hash.
        Returns:
            BlobHash: the parsed hash.
        Raises:
            BlobHashError: the text is not 64 lower case hex digits.
        """
        parsed = BlobHash.parse(value)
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
        return BlobHash.HASH_RE.match(str(value or '')) is not None

    def blobName(s, ext):
        """Builds the blob file name for an extension.

        Args:
            ext (str): file extension, with or without the leading dot.
        Returns:
            BlobName: the file name "<hash>.<ext>" of this blob.
        """
        return BlobName("%s.%s" % (str(s), str(ext).lstrip('.')))




    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())

from BlobName import BlobName
