"""Core data models for OnlyCopy."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from .hashing import sha256_file


@dataclass
class ScannedFile:
    """A regular file discovered during a read-only scan."""

    path: Path
    rel_path: Path
    size: int
    _sha256: Optional[str] = field(default=None, repr=False, compare=False)

    def sha256(self) -> str:
        """Compute and cache the file's SHA-256 content digest."""
        if self._sha256 is None:
            self._sha256 = sha256_file(self.path)
        return self._sha256


@dataclass(frozen=True)
class Proof:
    """Evidence of a verified second copy and where to restore it from."""

    source: str
    location: str
    details: Dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class CheckResult:
    """Outcome from a single source plugin checking one file."""

    proof: Optional[Proof] = None
    reason: Optional[str] = None

    @classmethod
    def safe(cls, proof: Proof) -> "CheckResult":
        return cls(proof=proof)

    @classmethod
    def at_risk(cls, reason: str) -> "CheckResult":
        return cls(reason=reason)

    @classmethod
    def not_applicable(cls) -> "CheckResult":
        return cls()


@dataclass(frozen=True)
class SafeFile:
    """A scanned file with a proven second copy."""

    file: ScannedFile
    proof: Proof


@dataclass(frozen=True)
class AtRiskFile:
    """A scanned file with no proven second copy."""

    file: ScannedFile
    reason: str


@dataclass(frozen=True)
class ScanReport:
    """Result of scanning a root directory against configured sources."""

    root: Path
    safe: List[SafeFile]
    at_risk: List[AtRiskFile]
