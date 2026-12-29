"""Read-only directory scanner that checks files against copy sources."""

from __future__ import annotations

import os
from pathlib import Path
from typing import List, Sequence

from .models import AtRiskFile, SafeFile, ScannedFile, ScanReport
from .sources.base import Source

_DEFAULT_AT_RISK_REASON = "no matching copy found in any configured source"


def scan(root: Path, sources: Sequence[Source]) -> ScanReport:
    """Scan every regular file under root without modifying anything.

    Every file is checked against each source in order. The first source that
    returns a Proof marks the file safe. If no source proves a second copy, the
    file is listed as at risk with the collected reason(s).
    """
    resolved_root = Path(root).resolve()
    if not resolved_root.exists() or not resolved_root.is_dir():
        raise ValueError(f"Scan root is not an existing directory: {root}")

    for source in sources:
        source.prepare(resolved_root)

    safe_files: List[SafeFile] = []
    at_risk_files: List[AtRiskFile] = []

    def folder_unreadable(exc: OSError) -> None:
        """List a folder that cannot be opened: "not sure" counts as at risk."""
        folder = Path(exc.filename)
        at_risk_files.append(
            AtRiskFile(
                file=ScannedFile(
                    path=folder, rel_path=folder.relative_to(resolved_root), size=0
                ),
                reason=f"folder could not be read, nothing in it was checked ({exc.strerror})",
            )
        )

    for dirpath, dirnames, filenames in os.walk(
        resolved_root, followlinks=False, onerror=folder_unreadable
    ):
        dirnames[:] = sorted(d for d in dirnames if d != ".git")
        current_dir = Path(dirpath)

        for filename in sorted(filenames):
            full_path = current_dir / filename
            if full_path.is_symlink():
                continue

            rel_path = full_path.relative_to(resolved_root)
            try:
                st = full_path.stat()
            except OSError as exc:
                placeholder = ScannedFile(path=full_path, rel_path=rel_path, size=0)
                at_risk_files.append(
                    AtRiskFile(file=placeholder, reason=f"unreadable: {exc}")
                )
                continue

            if not os.path.isfile(full_path):
                continue

            scanned = ScannedFile(
                path=full_path.resolve(),
                rel_path=rel_path,
                size=st.st_size,
            )

            proof = None
            reasons: List[str] = []
            for source in sources:
                try:
                    result = source.check(scanned)
                except Exception as exc:  # "Not sure" counts as at risk.
                    reasons.append(f"{source.name}: check failed ({exc})")
                    continue

                if result.proof is not None:
                    proof = result.proof
                    break
                if result.reason:
                    reasons.append(result.reason)

            if proof is not None:
                safe_files.append(SafeFile(file=scanned, proof=proof))
            else:
                reason = "; ".join(reasons) if reasons else _DEFAULT_AT_RISK_REASON
                at_risk_files.append(AtRiskFile(file=scanned, reason=reason))

    at_risk_files.sort(key=lambda item: (-item.file.size, str(item.file.rel_path)))
    return ScanReport(root=resolved_root, safe=safe_files, at_risk=at_risk_files)
