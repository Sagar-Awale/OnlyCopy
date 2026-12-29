"""Synced cloud folder source."""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional, Sequence, Tuple

from ..hashing import sha256_file
from ..models import CheckResult, Proof, ScannedFile
from .base import Source, lost_together


class CloudSource(Source):
    """Verifies files in local cloud folders against their synced remote copy."""

    name = "cloud"

    def __init__(self, mounts: Sequence[Tuple[Path, Path]]) -> None:
        self.mounts: List[Tuple[Path, Path]] = [
            (Path(local).resolve(), Path(remote).resolve())
            for local, remote in mounts
        ]
        self._scan_root: Optional[Path] = None

    def prepare(self, scan_root: Path) -> None:
        self._scan_root = scan_root

    def check(self, file: ScannedFile) -> CheckResult:
        for local_dir, remote_dir in self.mounts:
            try:
                rel = file.path.relative_to(local_dir)
            except ValueError:
                continue

            if not remote_dir.exists() or not remote_dir.is_dir():
                return CheckResult.at_risk(
                    f"cloud: remote folder unavailable ({remote_dir})"
                )

            remote_file = (remote_dir / rel).resolve()
            if remote_file == file.path:
                return CheckResult.at_risk(
                    "cloud: remote folder points to the same local path"
                )

            if not remote_file.exists() or not remote_file.is_file():
                return CheckResult.at_risk("cloud: file not synced to cloud folder")

            try:
                if lost_together(remote_file, file.path, self._scan_root):
                    return CheckResult.at_risk(
                        "cloud: the only copy is inside the scanned folder"
                    )
                if remote_file.stat().st_size != file.size:
                    return CheckResult.at_risk(
                        "cloud: local file differs from cloud copy"
                    )
                if sha256_file(remote_file) != file.sha256():
                    return CheckResult.at_risk(
                        "cloud: local file differs from cloud copy"
                    )
            except OSError as exc:
                return CheckResult.at_risk(f"cloud: unable to read cloud copy ({exc})")

            return CheckResult.safe(
                Proof(source=self.name, location=str(remote_file))
            )

        return CheckResult.not_applicable()
