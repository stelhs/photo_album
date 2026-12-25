import os

from Album_Blob import AlbumBlob
from Album_Meta import AlbumMeta


class AlbumVideo(AlbumBlob):
    """A video: a media blob of blob_video/ with video properties.

    Album.Video (27.x) extends Album.Blob with what only a video has:
    the duration, the poster frame and the container metadata (codec,
    sizes, audio) read by the video parser (5.11). Its metadata is
    Album.Meta (Album.Video.Meta), its tags are Album.Video.Tags and
    its privacy is Album.Video.Privacy.
    """

    def name(s):
        return s._name

    def kind(s):
        """The kind of media of the blob.

        Returns:
            str: always 'video'.
        """
        return 'video'

    def meta(s):
        """The metadata of the video.

        Returns:
            AlbumMeta: video metadata.
        """
        return AlbumMeta(s.blobs.meta(s.hash(), kind='video'))

    def duration(s):
        """The duration of the video.

        Returns:
            float or None: seconds, None when it is not known.
        """
        return s.meta().get('duration')

    def posterPath(s):
        """The path of the poster frame of the video.

        Returns:
            str: file path inside .cache/posters/.
        """
        return s.blobs.posterPath(s.hash())

    def hasPoster(s):
        """Whether the poster frame file is on the disk (8.4).

        Returns:
            bool: True when the poster is there.
        """
        return os.path.isfile(s.posterPath())

    def posterUrl(s):
        """The API url of the poster frame.

        Returns:
            str or None: None when there is no poster file to show.
        """
        if not s.hasPoster():
            return None
        return '/api/poster/%s' % s.hash()

    def ensurePoster(s, duration=None):
        """Makes the poster frame with ffmpeg when it is missing.

        Args:
            duration (float or None): the known duration, if any.
        Returns:
            str or None: the poster path, None when ffmpeg failed.
        """
        return s.blobs.ensurePoster(s.hash(), str(s.blobName()),
                                    duration=duration)

    def readMetadata(s):
        """Reads the container metadata of the video file again (8.7).

        Returns:
            dict: the video block (codec, sizes, audio, tags).
        """
        return s.blobs.metaBlocks('video', str(s.blobName()))



    def __repr__(s):
        return "%s:%s" % (type(s).__name__, s.name())
