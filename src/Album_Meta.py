from Exceptions import *
from Album_Tags import AlbumTags
from Album_Privacy import AlbumPrivacy


class AlbumMeta(dict):
    """The metadata of a media blob: the content of <hash>.json.

    Album.Meta (27.x) is the metadata value object of a photo or a
    video (Album.Photo.Meta / Album.Video.Meta through Album.Blob). The
    JSON format stays the same, so an AlbumMeta is a dict with the
    domain operations on top: tags and privacy as value objects, the
    moment of the last user edit, the conflict rule of 22.10 and the
    defaults of the kind of media.
    """

    def __init__(s, data=None):
        """Wraps a metadata dictionary.

        Args:
            data (dict or None): the JSON data of a blob metadata file.
        Returns:
            AlbumMeta: the new value object.
        """
        s._name = 'meta'
        super().__init__(data or {})

    def name(s):
        """The name of the blob metadata (its original file name).

        Returns:
            str: the name of the object.
        """
        return str(s.get('origName') or s.get('mime') or 'meta')

    def toJson(s):
        """The dictionary to store in <hash>.json or to send in JSON.

        Returns:
            dict: a plain copy of the data.
        """
        return dict(s)

    def require(s, key):
        """Returns a field that must be present (27.x: no silent None).

        Args:
            key (str): the name of the metadata field.
        Returns:
            any: the value of the field (any type, see the summary)
        Raises:
            MetaFieldError: the field is absent or empty.
        """
        value = s.get(key)
        if value is None or value == '':
            raise MetaFieldError("metadata field %s is absent" % key)
        return value

    def tags(s):
        """The tags of the blob.

        Returns:
            AlbumTags: the normalized tags.
        """
        return AlbumTags(s.get('tags', []))

    def privacy(s):
        """The privacy level of the blob.

        Returns:
            AlbumPrivacy: the parsed level.
        """
        return AlbumPrivacy(s.get('privacy'))

    def updatedAt(s):
        """The time of the last user edit of the metadata.

        Returns:
            int: unix time, 0 when it is absent or broken.
        """
        try:
            return int(s.get('updated') or 0)
        except (TypeError, ValueError):
            return 0

    def conflictWinner(s, other):
        """Decides which of two metadata files of one blob wins (22.10).

        Args:
            other (dict): the metadata of the second file.
        Returns:
            AlbumMeta: the metadata with the newer "updated"; on a tie
            the receiver (the main file) wins.
        """
        other = other if isinstance(other, dict) else {}
        if s.updatedAt() >= AlbumMeta(other).updatedAt():
            return s
        return AlbumMeta(other)

    def withDefaults(s, defaults):
        """Fills the keys that are absent from the defaults of the kind.

        Args:
            defaults (dict): the default metadata of the media kind.
        Returns:
            AlbumMeta: a new metadata with the defaults applied first.
        """
        result = dict(defaults)
        result.update(s)
        return AlbumMeta(result)



    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())
