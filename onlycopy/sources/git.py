"""Git repository source verifying that commits really exist on a remote."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import unquote, urlparse

from ..models import CheckResult, Proof, ScannedFile
from .base import Source, lost_together

_REMOTE_TIMEOUT = 60.0


@dataclass
class _RepoState:
    root: Path
    head_sha: Optional[str]
    tracked_blobs: Dict[str, str]
    remote_url: Optional[str]
    remote_error: Optional[str]


def _local_remote(url: str, repo_root: Path) -> Optional[Path]:
    """Return the folder a remote points to if it is a folder on this computer."""
    if url.startswith("file://"):
        folder = Path(unquote(urlparse(url).path))
    elif "://" in url or ":" in url.split("/", 1)[0]:
        return None
    else:
        folder = repo_root / url
    return folder.resolve() if folder.exists() else None


class GitSource(Source):
    """Checks files in Git repos for clean tracked state with HEAD on a remote."""

    name = "git"

    def __init__(self) -> None:
        self._repo_roots: List[Path] = []
        self._repo_cache: Dict[Path, _RepoState] = {}
        self._scan_root: Optional[Path] = None

    def prepare(self, scan_root: Path) -> None:
        self._repo_roots.clear()
        self._repo_cache.clear()
        self._scan_root = scan_root

        found = set()

        # Check if scan_root itself is inside a Git repository.
        top = self._run_git(scan_root, ["rev-parse", "--show-toplevel"])
        if top.returncode == 0 and top.stdout.strip():
            found.add(Path(top.stdout.strip()).resolve())

        # Discover nested repositories under scan_root.
        for dirpath, dirnames, _filenames in os.walk(scan_root, followlinks=False):
            if ".git" in dirnames or (Path(dirpath) / ".git").is_file():
                found.add(Path(dirpath).resolve())
            if ".git" in dirnames:
                dirnames.remove(".git")

        # Deepest paths first so nested repos match before outer repos.
        self._repo_roots = sorted(found, key=lambda p: len(p.parts), reverse=True)

    def check(self, file: ScannedFile) -> CheckResult:
        repo_root = self._find_repo(file.path)
        if repo_root is None:
            return CheckResult.not_applicable()

        state = self._get_repo_state(repo_root)
        if state.head_sha is None:
            return CheckResult.at_risk("git: repository has no commits")

        rel_posix = file.path.relative_to(repo_root).as_posix()
        expected_blob = state.tracked_blobs.get(rel_posix)
        if expected_blob is None:
            return CheckResult.at_risk("git: file is untracked")

        blob_res = self._run_git(repo_root, ["hash-object", "--", str(file.path)])
        if blob_res.returncode != 0:
            return CheckResult.at_risk("git: unable to hash working-tree file")
        actual_blob = blob_res.stdout.strip()

        if actual_blob != expected_blob:
            return CheckResult.at_risk("git: uncommitted local changes")

        if state.remote_url is None:
            return CheckResult.at_risk(
                state.remote_error or "git: HEAD commit not confirmed on remote"
            )

        location = f"{state.remote_url}@{state.head_sha}:{rel_posix}"
        return CheckResult.safe(
            Proof(
                source=self.name,
                location=location,
                details={
                    "remote_url": state.remote_url,
                    "commit": state.head_sha,
                    "rel_path": rel_posix,
                },
            )
        )

    def _find_repo(self, file_path: Path) -> Optional[Path]:
        for repo_root in self._repo_roots:
            try:
                file_path.relative_to(repo_root)
                return repo_root
            except ValueError:
                continue
        return None

    def _get_repo_state(self, repo_root: Path) -> _RepoState:
        cached = self._repo_cache.get(repo_root)
        if cached is not None:
            return cached

        head_res = self._run_git(repo_root, ["rev-parse", "--verify", "HEAD"])
        if head_res.returncode != 0:
            state = _RepoState(
                root=repo_root,
                head_sha=None,
                tracked_blobs={},
                remote_url=None,
                remote_error="git: repository has no commits",
            )
            self._repo_cache[repo_root] = state
            return state

        head_sha = head_res.stdout.strip()
        tracked_blobs = self._read_head_tree(repo_root)
        remote_url, remote_error = self._verify_head_on_remote(repo_root, head_sha)

        state = _RepoState(
            root=repo_root,
            head_sha=head_sha,
            tracked_blobs=tracked_blobs,
            remote_url=remote_url,
            remote_error=remote_error,
        )
        self._repo_cache[repo_root] = state
        return state

    def _read_head_tree(self, repo_root: Path) -> Dict[str, str]:
        res = self._run_git(repo_root, ["ls-tree", "-r", "-z", "HEAD"])
        if res.returncode != 0:
            return {}

        blobs: Dict[str, str] = {}
        for entry in res.stdout.split("\0"):
            if not entry:
                continue
            meta, _, rel_path = entry.partition("\t")
            parts = meta.split()
            if len(parts) == 3 and parts[1] == "blob":
                blobs[rel_path] = parts[2]
        return blobs

    def _verify_head_on_remote(
        self, repo_root: Path, head_sha: str
    ) -> Tuple[Optional[str], Optional[str]]:
        remotes_res = self._run_git(repo_root, ["remote"])
        if remotes_res.returncode != 0:
            return None, "git: unable to list remotes"

        remotes = [line.strip() for line in remotes_res.stdout.splitlines() if line.strip()]
        if not remotes:
            return None, "git: no remote configured"

        errors: List[str] = []
        for remote in remotes:
            url_res = self._run_git(repo_root, ["remote", "get-url", remote])
            if url_res.returncode != 0 or not url_res.stdout.strip():
                errors.append(f"git: remote '{remote}' has no URL")
                continue
            remote_url = url_res.stdout.strip()

            folder = _local_remote(remote_url, repo_root)
            if folder and lost_together(folder, repo_root, self._scan_root):
                errors.append(f"git: remote '{remote}' is inside the scanned folder")
                continue

            ls_res = self._run_git(
                repo_root,
                ["ls-remote", "--heads", "--tags", remote],
                timeout=_REMOTE_TIMEOUT,
            )
            if ls_res.returncode != 0:
                errors.append(f"git: remote '{remote}' is unreachable")
                continue

            remote_shas = set()
            for line in ls_res.stdout.splitlines():
                parts = line.split()
                if parts:
                    remote_shas.add(parts[0])

            if head_sha in remote_shas:
                return remote_url, None

            for remote_sha in remote_shas:
                anc = self._run_git(
                    repo_root, ["merge-base", "--is-ancestor", head_sha, remote_sha]
                )
                if anc.returncode == 0:
                    return remote_url, None

            errors.append(f"git: HEAD commit not on remote '{remote}'")

        return None, "; ".join(errors)

    @staticmethod
    def _run_git(
        cwd: Path, args: List[str], timeout: Optional[float] = None
    ) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        env["GIT_OPTIONAL_LOCKS"] = "0"
        env["GIT_TERMINAL_PROMPT"] = "0"  # Never stop the scan to ask for a password.
        try:
            return subprocess.run(
                ["git", *args],
                cwd=str(cwd),
                env=env,
                capture_output=True,
                text=True,
                check=False,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            return subprocess.CompletedProcess(args, 1, stdout="", stderr="timed out")
