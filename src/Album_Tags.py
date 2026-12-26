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
    def key(tag):
        """The comparison key of a tag (15.5).

        Tags are case-insensitive and "ё" is the same letter as "е", so
        "Лето", "лето" and "ЛЕТО " are one and the same tag: the key is
        what they are compared by.

        Args:
            tag (str): the tag as the user wrote it.
        Returns:
            str: the tag in lower case with "ё" as "е" and single spaces.
        """
        text = str(tag or '').strip().lower().replace('ё', 'е')
        return ' '.join(text.split())

    @staticmethod
    def normalize(items):
        """Brings any tag value to the storage form.

        The comparison is case-insensitive (AlbumTags.key): a tag that
        is already there in another spelling is not added twice, the
        first spelling is kept.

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
        seen = set()
        for item in items:
            tag = ' '.join(str(item).strip().split())
            key = AlbumTags.key(tag)
            if not key or key in seen:
                continue
            seen.add(key)
            result.append(tag)
        return result

    def contains(s, tag):
        """Checks whether the tag is in the list (case-insensitive).

        Args:
            tag (str): the tag to look for.
        Returns:
            bool: True when it is present.
        """
        key = AlbumTags.key(tag)
        if not key:
            return False
        for item in s:
            if AlbumTags.key(item) == key:
                return True
        return False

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
        tag = ' '.join(str(tag).strip().split())
        if tag and not s.contains(tag):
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
