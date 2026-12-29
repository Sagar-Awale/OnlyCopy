"""Focused unit tests for each copy source plugin and core scanner behavior."""

from __future__ import annotations

import contextlib
import io
import os
import plistlib
import subprocess
import tempfile
import unittest
import urllib.error
from pathlib import Path
from typing import Dict

from onlycopy import CheckResult, Proof, ScannedFile, scan
from onlycopy.cli import format_report, main
from onlycopy.sources import (
    BackupSource,
    CloudSource,
    DownloadSource,
    GitSource,
    Source,
)


def _git(cwd: Path, *args: str) -> str:
    env = dict(os.environ)
    env["GIT_AUTHOR_NAME"] = "Test User"
    env["GIT_AUTHOR_EMAIL"] = "test@example.com"
    env["GIT_COMMITTER_NAME"] = "Test User"
    env["GIT_COMMITTER_EMAIL"] = "test@example.com"
    res = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return res.stdout.strip()


def _snapshot_tree(root: Path) -> Dict[str, tuple]:
    """Capture every file path, size, mtime_ns, and bytes under root (including .git)."""
    snap: Dict[str, tuple] = {}
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            p = Path(dirpath) / name
            st = p.stat()
            snap[str(p.relative_to(root))] = (st.st_size, st.st_mtime_ns, p.read_bytes())
    return snap


class _FakeHTTPResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


class TestBackupSource(unittest.TestCase):
    def test_matches_by_content_not_name_and_rejects_same_name_different_content(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            scan_dir = base / "computer"
            backup_dir = base / "backup"
            scan_dir.mkdir()
            backup_dir.mkdir()

            (scan_dir / "vacation.jpg").write_bytes(b"identical-photo-bytes")
            (backup_dir / "nested").mkdir()
            (backup_dir / "nested" / "IMG_0001.jpg").write_bytes(b"identical-photo-bytes")

            (scan_dir / "report.txt").write_bytes(b"newer-local-version")
            (backup_dir / "report.txt").write_bytes(b"older-backup-version")

            report = scan(scan_dir, [BackupSource([backup_dir])])

            self.assertEqual([s.file.rel_path.as_posix() for s in report.safe], ["vacation.jpg"])
            self.assertEqual(report.safe[0].proof.source, "backup")
            self.assertTrue(report.safe[0].proof.location.endswith("IMG_0001.jpg"))

            self.assertEqual([a.file.rel_path.as_posix() for a in report.at_risk], ["report.txt"])

    def test_file_never_matches_itself_when_backup_overlaps_scan_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            scan_dir = Path(tmp) / "computer"
            scan_dir.mkdir()
            (scan_dir / "only.txt").write_bytes(b"unique-content")

            report = scan(scan_dir, [BackupSource([scan_dir])])
            self.assertEqual(len(report.safe), 0)
            self.assertEqual([a.file.rel_path.as_posix() for a in report.at_risk], ["only.txt"])

    def test_copy_inside_the_scanned_folder_does_not_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            scan_dir = Path(tmp) / "computer"
            backup_dir = scan_dir / "Backup"
            backup_dir.mkdir(parents=True)
            (scan_dir / "photo.jpg").write_bytes(b"photo-bytes")
            (backup_dir / "photo.jpg").write_bytes(b"photo-bytes")

            report = scan(scan_dir, [BackupSource([backup_dir])])
            self.assertEqual(report.safe, [])
            reasons = {a.file.rel_path.as_posix(): a.reason for a in report.at_risk}
            self.assertEqual(set(reasons), {"photo.jpg", "Backup/photo.jpg"})
            self.assertIn("inside the scanned folder", reasons["photo.jpg"])

    def test_missing_backup_folder_reports_unavailable_reason(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            scan_dir = base / "computer"
            scan_dir.mkdir()
            (scan_dir / "doc.txt").write_bytes(b"hello")

            report = scan(scan_dir, [BackupSource([base / "unmounted_drive"])])
            self.assertEqual(len(report.at_risk), 1)
            self.assertIn("backup: folder unavailable", report.at_risk[0].reason)


class TestCloudSource(unittest.TestCase):
    def test_synced_unsynced_and_stale_cloud_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            local_cloud = base / "computer" / "Cloud"
            remote_cloud = base / "cloud_remote"
            local_cloud.mkdir(parents=True)
            remote_cloud.mkdir(parents=True)

            (local_cloud / "synced.txt").write_bytes(b"same-bytes")
            (remote_cloud / "synced.txt").write_bytes(b"same-bytes")

            (local_cloud / "pending.txt").write_bytes(b"not-uploaded-yet")

            (local_cloud / "stale.txt").write_bytes(b"new-local-content")
            (remote_cloud / "stale.txt").write_bytes(b"old-cloud-content")

            report = scan(base / "computer", [CloudSource([(local_cloud, remote_cloud)])])

            self.assertEqual(
                [s.file.rel_path.as_posix() for s in report.safe],
                ["Cloud/synced.txt"],
            )
            at_risk = {a.file.rel_path.as_posix(): a.reason for a in report.at_risk}
            self.assertIn("not synced", at_risk["Cloud/pending.txt"])
            self.assertIn("differs", at_risk["Cloud/stale.txt"])


    def test_cloud_copy_inside_the_scanned_folder_does_not_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            scan_dir = Path(tmp) / "computer"
            local_cloud = scan_dir / "Cloud"
            mirror = scan_dir / "mirror"
            local_cloud.mkdir(parents=True)
            mirror.mkdir()
            (local_cloud / "note.txt").write_bytes(b"same-bytes")
            (mirror / "note.txt").write_bytes(b"same-bytes")

            report = scan(scan_dir, [CloudSource([(local_cloud, mirror)])])
            self.assertEqual(report.safe, [])
            reasons = {a.file.rel_path.as_posix(): a.reason for a in report.at_risk}
            self.assertIn("inside the scanned folder", reasons["Cloud/note.txt"])


class TestGitSource(unittest.TestCase):
    def test_pushed_unpushed_dirty_untracked_and_read_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            remote = base / "remote.git"
            repo = base / "computer" / "project"
            remote.mkdir()
            repo.mkdir(parents=True)

            _git(remote, "init", "--bare")
            _git(repo, "init")
            _git(repo, "remote", "add", "origin", str(remote))

            (repo / "pushed.py").write_text("print('ok')\n", encoding="utf-8")
            (repo / "dirty.py").write_text("v1\n", encoding="utf-8")
            _git(repo, "add", "pushed.py", "dirty.py")
            _git(repo, "commit", "-m", "initial")
            _git(repo, "push", "-u", "origin", "HEAD")

            # Modify dirty.py without committing and add an untracked file.
            (repo / "dirty.py").write_text("v2-uncommitted\n", encoding="utf-8")
            (repo / "scratch.txt").write_text("untracked\n", encoding="utf-8")

            before = _snapshot_tree(repo)
            report = scan(base / "computer", [GitSource()])
            after = _snapshot_tree(repo)

            # Strictly read-only: not even .git/ files changed.
            self.assertEqual(before, after)

            self.assertEqual(
                [s.file.rel_path.as_posix() for s in report.safe],
                ["project/pushed.py"],
            )
            at_risk = {a.file.rel_path.as_posix(): a.reason for a in report.at_risk}
            self.assertIn("uncommitted", at_risk["project/dirty.py"])
            self.assertIn("untracked", at_risk["project/scratch.txt"])

    def test_unpushed_commit_is_at_risk(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            remote = base / "remote.git"
            repo = base / "computer" / "project"
            remote.mkdir()
            repo.mkdir(parents=True)

            _git(remote, "init", "--bare")
            _git(repo, "init")
            _git(repo, "remote", "add", "origin", str(remote))

            (repo / "local_commit.py").write_text("not pushed\n", encoding="utf-8")
            _git(repo, "add", "local_commit.py")
            _git(repo, "commit", "-m", "local only")

            report = scan(base / "computer", [GitSource()])
            self.assertEqual(len(report.safe), 0)
            self.assertEqual(len(report.at_risk), 1)
            self.assertIn("not on remote", report.at_risk[0].reason)


    def test_remote_inside_the_scanned_folder_does_not_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            computer = Path(tmp) / "computer"
            remote = computer / "remotes" / "app.git"
            remote.mkdir(parents=True)
            _git(remote, "init", "--bare")

            for name, address in (
                ("plain", str(remote)),
                ("relative", "../remotes/app.git"),
                ("file-url", remote.resolve().as_uri()),
            ):
                repo = computer / name
                repo.mkdir()
                _git(repo, "init")
                _git(repo, "remote", "add", "origin", address)
                (repo / "main.py").write_text(f"print('{name}')\n", encoding="utf-8")
                _git(repo, "add", "main.py")
                _git(repo, "commit", "-m", "first")
                _git(repo, "push", "origin", f"HEAD:refs/heads/{name}")

            report = scan(computer, [GitSource()])
            self.assertEqual(report.safe, [])
            reasons = {a.file.rel_path.as_posix(): a.reason for a in report.at_risk}
            for name in ("plain", "relative", "file-url"):
                self.assertIn("inside the scanned folder", reasons[f"{name}/main.py"])


class TestDownloadSource(unittest.TestCase):
    def test_expiring_and_non_web_addresses_do_not_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            scan_dir = Path(tmp) / "computer"
            scan_dir.mkdir()
            links = {
                "signed.zip": "https://example.test/f.zip?X-Amz-Expires=300&X-Amz-Signature=a",
                "azure.zip": "https://example.test/f.zip?se=2026-12-29&sig=a",
                "inline.png": "data:image/png;base64," + "A" * 5000,
            }
            for name in links:
                (scan_dir / name).write_bytes(b"same-bytes")

            source = DownloadSource(
                links=links, opener=lambda url, timeout: _FakeHTTPResponse(b"same-bytes")
            )
            report = scan(scan_dir, [source])
            self.assertEqual(report.safe, [])
            reasons = {a.file.rel_path.as_posix(): a.reason for a in report.at_risk}
            self.assertIn("expires", reasons["signed.zip"])
            self.assertIn("expires", reasons["azure.zip"])
            self.assertLess(len(reasons["inline.png"]), 100)

    def test_valid_404_changed_and_xattr_urls(self):
        with tempfile.TemporaryDirectory() as tmp:
            scan_dir = Path(tmp) / "computer"
            scan_dir.mkdir()

            ok_file = scan_dir / "installer.bin"
            ok_file.write_bytes(b"exact-installer-bytes")

            gone_file = scan_dir / "missing.pdf"
            gone_file.write_bytes(b"pdf-bytes")

            changed_file = scan_dir / "changed.txt"
            changed_file.write_bytes(b"old-bytes")

            # Attach macOS kMDItemWhereFroms plist xattr to ok_file if supported.
            plist_bytes = plistlib.dumps(
                ["https://example.test/installer.bin", "https://example.test/downloads"],
                fmt=plistlib.FMT_BINARY,
            )
            xattr_ok = subprocess.run(
                [
                    "xattr",
                    "-wx",
                    "com.apple.metadata:kMDItemWhereFroms",
                    plist_bytes.hex(),
                    str(ok_file),
                ],
                capture_output=True,
                check=False,
            )

            links = {
                "missing.pdf": "https://example.test/missing.pdf",
                "changed.txt": "https://example.test/changed.txt",
            }
            if xattr_ok.returncode != 0:
                links["installer.bin"] = "https://example.test/installer.bin"

            def fake_opener(url: str, timeout: float = 15.0):
                if url == "https://example.test/installer.bin":
                    return _FakeHTTPResponse(b"exact-installer-bytes")
                if url == "https://example.test/missing.pdf":
                    raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
                if url == "https://example.test/changed.txt":
                    return _FakeHTTPResponse(b"different-remote-bytes")
                raise urllib.error.URLError("unexpected url")

            report = scan(scan_dir, [DownloadSource(links=links, opener=fake_opener)])

            self.assertEqual(
                [s.file.rel_path.as_posix() for s in report.safe],
                ["installer.bin"],
            )
            self.assertEqual(
                report.safe[0].proof.location,
                "https://example.test/installer.bin",
            )
            at_risk = {a.file.rel_path.as_posix(): a.reason for a in report.at_risk}
            self.assertIn("HTTP 404", at_risk["missing.pdf"])
            self.assertIn("differs", at_risk["changed.txt"])


class TestScannerAndPlugins(unittest.TestCase):
    def test_largest_first_ordering_not_sure_counts_as_risk_and_custom_plugin(self):
        class FlakySource(Source):
            name = "flaky"

            def check(self, file: ScannedFile) -> CheckResult:
                raise RuntimeError("backend timeout")

        class MagicFilenameSource(Source):
            name = "magic"

            def check(self, file: ScannedFile) -> CheckResult:
                if file.rel_path.name == "safe.txt":
                    return CheckResult.safe(Proof(source=self.name, location="magic://safe"))
                return CheckResult.not_applicable()

        with tempfile.TemporaryDirectory() as tmp:
            scan_dir = Path(tmp) / "computer"
            scan_dir.mkdir()
            (scan_dir / "small.bin").write_bytes(b"a" * 10)
            (scan_dir / "large.bin").write_bytes(b"b" * 2048)
            (scan_dir / "safe.txt").write_bytes(b"c" * 4096)

            report = scan(scan_dir, [FlakySource(), MagicFilenameSource()])

            self.assertEqual([s.file.rel_path.as_posix() for s in report.safe], ["safe.txt"])
            self.assertEqual(
                [a.file.rel_path.as_posix() for a in report.at_risk],
                ["large.bin", "small.bin"],
            )
            self.assertIn("flaky: check failed", report.at_risk[0].reason)

            text = format_report(report)
            self.assertNotIn("safe.txt", text)
            self.assertLess(text.index("large.bin"), text.index("small.bin"))

    @unittest.skipIf(
        hasattr(os, "geteuid") and os.geteuid() == 0, "root can read every folder"
    )
    def test_folder_that_cannot_be_read_is_listed(self):
        with tempfile.TemporaryDirectory() as tmp:
            scan_dir = Path(tmp) / "computer"
            locked = scan_dir / "private"
            locked.mkdir(parents=True)
            (locked / "diary.txt").write_bytes(b"only copy")
            locked.chmod(0)
            try:
                report = scan(scan_dir, [])
            finally:
                locked.chmod(0o700)

            self.assertEqual(
                [a.file.rel_path.as_posix() for a in report.at_risk], ["private"]
            )
            self.assertIn("could not be read", report.at_risk[0].reason)

    def test_backup_on_the_same_disk_is_pointed_out(self):
        with tempfile.TemporaryDirectory() as tmp:
            scan_dir = Path(tmp) / "computer"
            backup_dir = Path(tmp) / "backup"
            for folder in (scan_dir, backup_dir):
                folder.mkdir()
                (folder / "photo.jpg").write_bytes(b"photo-bytes")

            stdout, stderr = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                code = main([str(scan_dir), "--backup", str(backup_dir)])
            self.assertEqual(code, 0)
            self.assertIn("0 files at risk", stdout.getvalue())
            self.assertIn("same disk", stderr.getvalue())
            self.assertIn(str(backup_dir), stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
