"""Plug-in interface for places a second copy of a file could exist."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Optional

from ..models import CheckResult, ScannedFile


def lost_together(copy: Path, file: Path, scan_root: Optional[Path]) -> bool:
    """Return True if losing the scanned folder would lose `copy` as well.

    A copy inside the scanned folder only counts when it is on another disk.
    """
    if scan_root is None or not copy.is_relative_to(scan_root):
        return False
    return copy.stat().st_dev == file.stat().st_dev


class Source(ABC):
    """Base class for any source that can prove a second copy exists.

    To add a new copy source, subclass Source, set a short `name`, optionally
    override `prepare(scan_root)` for one-time setup, and implement
    `check(file) -> CheckResult`.
    """

    name: str = "source"

    def prepare(self, scan_root: Path) -> None:
        """Optional one-time setup before files are checked."""

    @abstractmethod
    def check(self, file: ScannedFile) -> CheckResult:
        """Check whether a verified second copy of `file` exists in this source."""
