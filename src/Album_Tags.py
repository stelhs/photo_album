class AlbumTags(list):
    """The tags of an album or of a media blob (Album.Tags, 27.x).

    A list of strings: trimmed, without empty values, unique and in the
    order they were given; it also knows how to normalize an incoming
    value (a string with commas, a list with duplicates). The tags of
    a photo or a video are Album.Photo.Tags / Album.Video.Tags (both
    inherit it from Album.Blob), the tags of an album are Album.Tags.
    """

    def __init__(s, items=None):
        """Normalizes and stores the tags.

        Args:
            items (list, str or None): raw tags of a form or a file.
        Returns:
            AlbumTags: the new value object.
        """
        s._name = 'tags'
        super().__init__(AlbumTags.normalize(items))

    def name(s):
        """The tags as one text ("лето, море").

        Returns:
            str: the name of the object.
        """
        return ', '.join(list(s)) or 'tags'

    @staticmethod
    def normalize(items):
        """Brings any tag value to the storage form.

        Args:
            items (list, str or None): a string ("a, b c") or a list.
        Returns:
            list: trimmed, unique, non-empty tags in the input order.
        """
        if items is None:
            return []
        if isinstance(items, str):
            items = items.replace(',', ' ').split()
        result = []
        for item in items:
            tag = str(item).strip()
            if tag and tag not in result:
                result.append(tag)
        return result

    def contains(s, tag):
        """Checks whether the tag is in the list.

        Args:
            tag (str): the tag to look for.
        Returns:
            bool: True when it is present.
        """
        return str(tag).strip() in s

    def toList(s):
        """Returns the tags as a plain list (for JSON and the API).

        Returns:
            list: a copy of the tags.
        """
        return list(s)

    def add(s, tag):
        """Adds a tag when it is not there yet.

        Args:
            tag (str): the tag to add.
        Returns:
            AlbumTags: the same object, for chaining.
        """
        tag = str(tag).strip()
        if tag and tag not in s:
            s.append(tag)
        return s

    def text(s):
        """The tags as one line of text.

        Returns:
            str: the tags separated by a single space.
        """
        return ' '.join(s)



    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())
