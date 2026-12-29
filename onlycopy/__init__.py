"""OnlyCopy: read-only scanner for files with no proven second copy."""

from .models import AtRiskFile, CheckResult, Proof, SafeFile, ScannedFile, ScanReport
from .scanner import scan

__all__ = [
    "AtRiskFile",
    "CheckResult",
    "Proof",
    "SafeFile",
    "ScanReport",
    "ScannedFile",
    "scan",
]
