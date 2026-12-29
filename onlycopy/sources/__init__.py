"""Built-in copy source plugins."""

from .backup import BackupSource
from .base import Source
from .cloud import CloudSource
from .download import DownloadSource
from .git import GitSource

__all__ = [
    "BackupSource",
    "CloudSource",
    "DownloadSource",
    "GitSource",
    "Source",
]
