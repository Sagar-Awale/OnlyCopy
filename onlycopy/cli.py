"""Command-line interface and short report formatter for OnlyCopy."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from .models import ScanReport
from .scanner import scan
from .sources import BackupSource, CloudSource, DownloadSource, GitSource, Source


def format_size(num_bytes: int) -> str:
    """Format byte counts into a compact human-readable string."""
    units = ["B", "KB", "MB", "GB", "TB"]
    value = float(num_bytes)
    for unit in units:
        if value < 1024.0 or unit == units[-1]:
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.1f} {unit}"
        value /= 1024.0
    return f"{num_bytes} B"


def format_report(report: ScanReport) -> str:
    """Format a short report listing only files with no proven second copy."""
    count = len(report.at_risk)
    if count == 0:
        return "0 files at risk. Every scanned file has a proven second copy."

    noun = "file" if count == 1 else "files"
    lines = [f"{count} {noun} at risk (no proven second copy):"]

    formatted_sizes = [format_size(item.file.size) for item in report.at_risk]
    width = max(len(s) for s in formatted_sizes)

    for size_str, item in zip(formatted_sizes, report.at_risk):
        rel = item.file.rel_path.as_posix()
        lines.append(f"  {size_str.rjust(width)}  {rel}  --  {item.reason}")

    return "\n".join(lines)


def _parse_cloud_mount(raw: str) -> Tuple[Path, Path]:
    local_str, sep, remote_str = raw.partition("=")
    if not sep or not local_str or not remote_str:
        raise argparse.ArgumentTypeError(
            f"Invalid --cloud value '{raw}'. Expected LOCAL_DIR=REMOTE_DIR."
        )
    return Path(local_str), Path(remote_str)


def _load_download_links(path: Path) -> Dict[str, str]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"Error reading --download-links file '{path}': {exc}")

    if not isinstance(data, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in data.items()
    ):
        raise SystemExit(
            f"Error: --download-links file '{path}' must be a JSON object mapping paths to URLs."
        )
    return data


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="onlycopy",
        description=(
            "Read-only scan that lists only files with no proven second copy."
        ),
    )
    parser.add_argument(
        "path",
        type=Path,
        help="Directory to scan (read-only).",
    )
    parser.add_argument(
        "--backup",
        action="append",
        default=[],
        type=Path,
        metavar="DIR",
        help="Backup drive or folder to check by file content (repeatable).",
    )
    parser.add_argument(
        "--cloud",
        action="append",
        default=[],
        type=_parse_cloud_mount,
        metavar="LOCAL=REMOTE",
        help="Synced cloud folder pair LOCAL_DIR=REMOTE_DIR (repeatable).",
    )
    parser.add_argument(
        "--download-links",
        type=Path,
        default=None,
        metavar="JSON",
        help="Optional JSON file mapping file paths to saved download URLs.",
    )
    parser.add_argument(
        "--no-git",
        action="store_true",
        help="Disable checking Git repositories against their remotes.",
    )
    parser.add_argument(
        "--no-downloads",
        action="store_true",
        help="Disable checking saved download URLs.",
    )
    return parser


def build_sources(args: argparse.Namespace) -> List[Source]:
    sources: List[Source] = []
    if args.backup:
        sources.append(BackupSource(args.backup))
    if args.cloud:
        sources.append(CloudSource(args.cloud))
    if not args.no_git:
        sources.append(GitSource())
    if not args.no_downloads:
        links = _load_download_links(args.download_links) if args.download_links else None
        sources.append(DownloadSource(links=links))
    return sources


def same_disk_note(args: argparse.Namespace) -> Optional[str]:
    """Return a warning if a copy would be lost together with the scanned disk."""
    copies = [*args.backup, *(remote for _local, remote in args.cloud)]
    disk = args.path.stat().st_dev
    shared = [str(c) for c in copies if c.is_dir() and c.stat().st_dev == disk]
    if not shared:
        return None
    return (
        f"Note: on the same disk as the scanned folder: {', '.join(shared)}. "
        "If that disk breaks or is stolen, those copies are lost too."
    )


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    sources = build_sources(args)
    try:
        report = scan(args.path, sources)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    print(format_report(report))
    note = same_disk_note(args)
    if note:
        print(note, file=sys.stderr)
    return 0
