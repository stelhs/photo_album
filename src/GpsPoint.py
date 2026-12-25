class GpsPoint(dict):
    """The coordinates of a photo or a video (EXIF GPS, ISO 6709).

    A dict with "lat", "lon" and, when known, "alt": it goes into the
    JSON of the media info as is, but it knows when the point makes
    sense (no zeros, inside the degrees ranges).
    """

    def __init__(s, lat=None, lon=None, alt=None):
        """Stores the coordinates that are known.

        Args:
            lat (float or None): latitude in degrees.
            lon (float or None): longitude in degrees.
            alt (float or None): altitude in meters.
        Returns:
            GpsPoint: the new value object.
        """
        s._name = 'gps'
        super().__init__()
        if lat is not None:
            s['lat'] = float(lat)
        if lon is not None:
            s['lon'] = float(lon)
        if alt is not None:
            s['alt'] = float(alt)

    def name(s):
        """The coordinates as one text ("55.7,37.6").

        Returns:
            str: the point text or 'gps' while the point is empty.
        """
        if 'lat' in s and 'lon' in s:
            return '%s,%s' % (s['lat'], s['lon'])
        return s._name

    @staticmethod
    def isValid(lat, lon):
        """Checks that a pair of coordinates is a real point.

        Args:
            lat (float or str): latitude in degrees.
            lon (float or str): longitude in degrees.
        Returns:
            bool: False for the zero point and for out of range values.
        """
        try:
            lat = float(lat)
            lon = float(lon)
        except (TypeError, ValueError):
            return False
        if abs(lat) > 90 or abs(lon) > 180:
            return False
        if lat == 0 and lon == 0:
            return False
        return True

    def lat(s):
        """The latitude of the point.

        Returns:
            float or None: degrees, None when unknown.
        """
        return s.get('lat')

    def lon(s):
        """The longitude of the point.

        Returns:
            float or None: degrees, None when unknown.
        """
        return s.get('lon')

    def alt(s):
        """The altitude of the point.

        Returns:
            float or None: meters, None when unknown.
        """
        return s.get('alt')

    def isNull(s):
        """Whether the point has no coordinates at all.

        Returns:
            bool: True for an empty point.
        """
        return not s



    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())
