class PrivacyLevel(str):
    """The privacy of a folder, a photo or a blob (6.3).

    Three levels: "public" (everybody), "private" (who may see private
    objects), "superPrivate" (only the administrator who shows them).
    An unknown value is read as "public".
    """

    LEVELS = ('public', 'private', 'superPrivate')

    def __new__(cls, value):
        """Normalizes the level.

        Args:
            value (str or None): a level from a form or a metadata file.
        Returns:
            PrivacyLevel: the new value object.
        """

        item = str.__new__(cls, PrivacyLevel.normalize(value))
        item._name = PrivacyLevel.normalize(value)
        return item


    def name(s):
        """The privacy level: public, private or superPrivate.

        Returns:
            str: the name of the object.
        """
        return str(s)
    @staticmethod
    def normalize(value):
        """Brings a privacy value to one of the three levels.

        Args:
            value (str or None): the raw value.
        Returns:
            str: "public", "private" or "superPrivate".
        """
        text = str(value or 'public')
        return text if text in PrivacyLevel.LEVELS else 'public'

    @staticmethod
    def parse(value):
        """Creates a privacy level from a raw value.

        Args:
            value (str or None): the raw value.
        Returns:
            PrivacyLevel: the parsed level.
        """
        return PrivacyLevel(value)

    def isPublic(s):
        """Whether everybody may see the object.

        Returns:
            bool: True for "public".
        """
        return s == 'public'

    def isPrivate(s):
        """Whether the object is visible to the chosen users only.

        Returns:
            bool: True for "private".
        """
        return s == 'private'

    def isSuperPrivate(s):
        """Whether the object is visible to administrators only.

        Returns:
            bool: True for "superPrivate".
        """
        return s == 'superPrivate'



    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())
