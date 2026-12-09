"""Exception hierarchy shared by core, CLI and integrations."""


class RasterStudioError(Exception):
    """Base class for all expected, user-reportable errors."""


class ImageLoadError(RasterStudioError):
    """An image file could not be read or decoded."""


class UnsupportedFormatError(ImageLoadError):
    """The file extension or decoded format is not supported."""


class LayerNotFoundError(RasterStudioError):
    """A layer id does not exist in the document."""


class LayerLockedError(RasterStudioError):
    """An edit was attempted on a locked layer."""


class InvalidOperationError(RasterStudioError):
    """An operation's arguments are invalid for the current document state."""


class ProjectFormatError(RasterStudioError):
    """A .raster project file is malformed or of an unsupported version."""
