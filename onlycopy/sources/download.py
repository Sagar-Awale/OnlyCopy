"""Download-link source verifying files against their saved web address."""

from __future__ import annotations

import ctypes
import hashlib
import os
import plistlib
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable, Dict, Mapping, Optional

from ..models import CheckResult, Proof, ScannedFile
from .base import Source

_CHUNK_SIZE = 65536
_MACOS_WHERE_FROMS = "com.apple.metadata:kMDItemWhereFroms"
_XDG_ORIGIN_URL = "user.xdg.origin.url"

# Query parameters that mark an address as valid only for a limited time
# (Amazon S3, CloudFront, Google Cloud, Azure and similar signed links).
_EXPIRY_PARAMS = {"x-amz-expires", "x-goog-expires", "expires", "expiry", "exp"}
_AZURE_EXPIRY_PARAMS = {"se", "sig"}


def _url_expires(url: str) -> bool:
    """Return True if `url` is a signed link that stops working after a while."""
    query = urllib.parse.parse_qsl(
        urllib.parse.urlparse(url).query, keep_blank_values=True
    )
    names = {name.lower() for name, _ in query}
    return bool(names & _EXPIRY_PARAMS) or _AZURE_EXPIRY_PARAMS <= names


def _read_xattr(path: Path, attr_name: str) -> Optional[bytes]:
    """Read an extended attribute in a strictly read-only, stdlib-only way."""
    if hasattr(os, "getxattr"):
        try:
            return os.getxattr(path, attr_name)
        except OSError:
            return None

    if sys.platform == "darwin":
        libc = ctypes.CDLL("libSystem.B.dylib", use_errno=True)
        libc.getxattr.argtypes = [
            ctypes.c_char_p,
            ctypes.c_char_p,
            ctypes.c_void_p,
            ctypes.c_size_t,
            ctypes.c_uint32,
            ctypes.c_int,
        ]
        libc.getxattr.restype = ctypes.c_ssize_t

        c_path = os.fsencode(str(path))
        c_name = attr_name.encode("utf-8")
        size = libc.getxattr(c_path, c_name, None, 0, 0, 0)
        if size <= 0:
            return None
        buf = ctypes.create_string_buffer(size)
        read_size = libc.getxattr(c_path, c_name, buf, size, 0, 0)
        if read_size < 0:
            return None
        return buf.raw[:read_size]

    return None


def read_saved_url(path: Path) -> Optional[str]:
    """Extract a saved download URL from standard file extended attributes."""
    raw_where_froms = _read_xattr(path, _MACOS_WHERE_FROMS)
    if raw_where_froms:
        try:
            parsed = plistlib.loads(raw_where_froms)
            if isinstance(parsed, list):
                for item in parsed:
                    if isinstance(item, str) and item.strip():
                        return item.strip()
        except Exception:
            pass

    raw_xdg = _read_xattr(path, _XDG_ORIGIN_URL)
    if raw_xdg:
        try:
            url = raw_xdg.decode("utf-8").strip()
            if url:
                return url
        except UnicodeDecodeError:
            pass

    return None


class DownloadSource(Source):
    """Checks whether a file can still be downloaded identically from its saved URL."""

    name = "download"

    def __init__(
        self,
        links: Optional[Mapping[str, str]] = None,
        timeout: float = 15.0,
        opener: Optional[Callable] = None,
    ) -> None:
        self._raw_links: Dict[str, str] = dict(links) if links else {}
        self._resolved_links: Dict[Path, str] = {}
        self.timeout = timeout
        self._opener = opener or urllib.request.urlopen

    def prepare(self, scan_root: Path) -> None:
        self._resolved_links.clear()
        for key, url in self._raw_links.items():
            key_path = Path(key)
            resolved = (
                key_path.resolve()
                if key_path.is_absolute()
                else (scan_root / key_path).resolve()
            )
            self._resolved_links[resolved] = url.strip()

    def check(self, file: ScannedFile) -> CheckResult:
        url = self._resolved_links.get(file.path) or read_saved_url(file.path)
        if not url:
            return CheckResult.not_applicable()

        parsed = urllib.parse.urlparse(url)
        if parsed.scheme not in ("http", "https"):
            return CheckResult.at_risk(
                f"download: saved address is not a web link ({parsed.scheme or 'none'})"
            )
        if _url_expires(url):
            return CheckResult.at_risk("download: saved link expires")

        try:
            with self._opener(url, timeout=self.timeout) as response:
                digest = hashlib.sha256()
                while True:
                    chunk = response.read(_CHUNK_SIZE)
                    if not chunk:
                        break
                    digest.update(chunk)
        except urllib.error.HTTPError as exc:
            return CheckResult.at_risk(f"download: URL returned HTTP {exc.code}")
        except (urllib.error.URLError, OSError, ValueError) as exc:
            return CheckResult.at_risk(f"download: URL unreachable ({exc})")

        if digest.hexdigest() != file.sha256():
            return CheckResult.at_risk(
                "download: remote content differs from local file"
            )

        return CheckResult.safe(Proof(source=self.name, location=url))
