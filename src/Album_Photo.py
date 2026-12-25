from Album_Blob import AlbumBlob
from Album_Meta import AlbumMeta


class AlbumPhoto(AlbumBlob):
    """A photo: a media blob of blob_photo/ with image properties.

    Album.Photo (27.x) extends Album.Blob with what only a photo has:
    the sizes of the image, the thumbnail and the exif block (5.11). Its
    metadata is Album.Meta (Album.Photo.Meta), its tags are
    Album.Photo.Tags and its privacy is Album.Photo.Privacy.
    """

    def name(s):
        return s._name

    def kind(s):
        """The kind of media of the blob.

        Returns:
            str: always 'photo'.
        """
        return 'photo'

    def meta(s):
        """The metadata of the photo.

        Returns:
            AlbumMeta: photo metadata.
        """
        return AlbumMeta(s.blobs.meta(s.hash(), kind='photo'))

    def width(s):
        """The width of the image in pixels.

        Returns:
            int or None: None when the size is not known yet.
        """
        return s.meta().get('width')

    def height(s):
        """The height of the image in pixels.

        Returns:
            int or None: None when the size is not known yet.
        """
        return s.meta().get('height')

    def fillSize(s):
        """Reads the image size when the metadata has none (4.4).

        Returns:
            dict: the metadata with width and height restored.
        """
        return s.blobs.fillPhotoSize(s.hash(), s.meta(), kind='photo')

    def ensureThumb(s):
        """Makes the thumbnail of the photo when it is missing.

        Returns:
            bool: True when the thumbnail exists after the call.
        """
        return s.blobs.ensureThumb(s.hash())

    def thumbPath(s):
        """The path of the thumbnail of the photo.

        Returns:
            str: file path inside .cache/thumbs/.
        """
        return s.blobs.thumbPath(s.hash())

    def exif(s):
        """The exif block of the photo.

        Returns:
            dict: the parsed exif (empty when the file has none).
        """
        return s.meta().get('exif') or {}

    def readExif(s):
        """Reads the exif block of the blob file again (8.7).

        Returns:
            dict: the block of the media kind of the blob.
        """
        return s.blobs.metaBlocks('photo', str(s.blobName()))

    def imageSize(s):
        """Reads the image size from the file headers.

        Returns:
            tuple: (int width, int height); (None, None) when unknown.
        """
        return s.blobs.imageSizeFromFile(s.path())



    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())
