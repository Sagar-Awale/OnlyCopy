"""Backup drive or folder source, matched by content rather than filename."""

from __future__ import annotations

import os
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from ..hashing import sha256_file
from ..models import CheckResult, Proof, ScannedFile
from .base import Source, lost_together


class BackupSource(Source):
    """Checks whether a file's exact bytes exist in one or more backup folders."""

    name = "backup"

    def __init__(self, backup_roots: Sequence[Path]) -> None:
        self.backup_roots = [Path(p).resolve() for p in backup_roots]
        self._by_size: Dict[int, List[Path]] = defaultdict(list)
        self._hash_cache: Dict[Path, str] = {}
        self._missing_roots: List[Path] = []
        self._scan_root: Optional[Path] = None

    def prepare(self, scan_root: Path) -> None:
        self._by_size.clear()
        self._hash_cache.clear()
        self._missing_roots.clear()
        self._scan_root = scan_root

        for root in self.backup_roots:
            if not root.exists() or not root.is_dir():
                self._missing_roots.append(root)
                continue

            for dirpath, _dirnames, filenames in os.walk(root, followlinks=False):
                current_dir = Path(dirpath)
                for filename in filenames:
                    candidate = current_dir / filename
                    if candidate.is_symlink():
                        continue
                    try:
                        st = candidate.stat()
                    except OSError:
                        continue
                    if os.path.isfile(candidate):
                        self._by_size[st.st_size].append(candidate.resolve())

    def check(self, file: ScannedFile) -> CheckResult:
        candidates = self._by_size.get(file.size)
        copy_inside_scan = False
        if candidates:
            target_hash = file.sha256()
            for candidate in candidates:
                if candidate == file.path:
                    continue
                if self._get_hash(candidate) != target_hash:
                    continue
                if lost_together(candidate, file.path, self._scan_root):
                    copy_inside_scan = True
                    continue
                return CheckResult.safe(
                    Proof(source=self.name, location=str(candidate))
                )

        if copy_inside_scan:
            return CheckResult.at_risk(
                "backup: the only copy is inside the scanned folder"
            )

        if self._missing_roots and len(self._missing_roots) == len(self.backup_roots):
            missing = ", ".join(str(p) for p in self._missing_roots)
            return CheckResult.at_risk(f"backup: folder unavailable ({missing})")

        return CheckResult.not_applicable()

    def _get_hash(self, path: Path) -> str:
        cached = self._hash_cache.get(path)
        if cached is not None:
            return cached
        digest = sha256_file(path)
        self._hash_cache[path] = digest
        return digest
