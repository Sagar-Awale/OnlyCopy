"""End-to-end made-up computer test: single CLI command + delete-and-restore proof."""

from __future__ import annotations

import http.server
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path
from typing import Dict

from onlycopy import Proof, scan
from onlycopy.sources import BackupSource, CloudSource, DownloadSource, GitSource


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


def _set_origin_url_xattr(path: Path, url: str) -> None:
    if hasattr(os, "setxattr"):
        os.setxattr(path, "user.xdg.origin.url", url.encode("utf-8"))
    else:
        subprocess.run(
            ["xattr", "-w", "user.xdg.origin.url", url, str(path)],
            check=True,
            capture_output=True,
        )


def _start_download_server(files: Dict[str, bytes]):
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            payload = files.get(self.path)
            if payload is None:
                self.send_response(404)
                self.end_headers()
                self.wfile.write(b"not found")
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def _restore_from_proof(proof: Proof, restore_tmp: Path) -> bytes:
    """Restore a file's bytes solely from the location named in its Proof."""
    if proof.source in ("backup", "cloud"):
        return Path(proof.location).read_bytes()

    if proof.source == "git":
        clone_dir = restore_tmp / "git_restore"
        if clone_dir.exists():
            shutil.rmtree(clone_dir)
        _git(restore_tmp, "clone", proof.details["remote_url"], str(clone_dir))
        _git(clone_dir, "checkout", proof.details["commit"])
        return (clone_dir / proof.details["rel_path"]).read_bytes()

    if proof.source == "download":
        with urllib.request.urlopen(proof.location, timeout=10) as response:
            return response.read()

    raise AssertionError(f"Unknown proof source: {proof.source}")


class TestMadeUpComputer(unittest.TestCase):
    def _build_world(self, root: Path, base_url: str):
        """Create a made-up computer plus external backup, cloud, git, and web copies."""
        computer = root / "computer"
        backup_drive = root / "external_backup"
        cloud_remote = root / "cloud_remote"
        git_remotes = root / "git_remotes"
        for d in (computer, backup_drive, cloud_remote, git_remotes):
            d.mkdir(parents=True)

        # --- SAFE FILES (one for each of the 4 copy source kinds) ---

        # 1. Backup drive (renamed file, matched by content)
        photos = computer / "photos"
        photos.mkdir()
        photo_bytes = b"JPEG-PHOTO-BYTES-" * 100
        (photos / "trip_2025.jpg").write_bytes(photo_bytes)
        (backup_drive / "2025_archive").mkdir()
        (backup_drive / "2025_archive" / "IMG_9999.jpg").write_bytes(photo_bytes)

        # 2. Synced cloud folder
        local_cloud = computer / "CloudDrive"
        (local_cloud / "notes").mkdir(parents=True)
        (cloud_remote / "notes").mkdir(parents=True)
        note_bytes = b"# Ideas\nSynced to cloud.\n" * 40
        (local_cloud / "notes" / "ideas.md").write_bytes(note_bytes)
        (cloud_remote / "notes" / "ideas.md").write_bytes(note_bytes)

        # 3. Git repository whose commit really is on its remote
        app_remote = git_remotes / "app.git"
        app_remote.mkdir()
        _git(app_remote, "init", "--bare")

        app_repo = computer / "code" / "app"
        app_repo.mkdir(parents=True)
        _git(app_repo, "init")
        _git(app_repo, "remote", "add", "origin", str(app_remote))
        (app_repo / "main.py").write_text("print('hello world')\n" * 20, encoding="utf-8")
        (app_repo / "dirty.py").write_text("original\n", encoding="utf-8")
        _git(app_repo, "add", "main.py", "dirty.py")
        _git(app_repo, "commit", "-m", "initial commit")
        _git(app_repo, "push", "-u", "origin", "HEAD")

        # 4. File still downloadable from its saved web address
        downloads = computer / "downloads"
        downloads.mkdir()
        installer_bytes = b"ARCHIVE-INSTALLER-PAYLOAD-" * 120
        installer_path = downloads / "tool.tar.gz"
        installer_path.write_bytes(installer_bytes)
        _set_origin_url_xattr(installer_path, f"{base_url}/tool.tar.gz")

        # --- AT-RISK FILES (ordered by size descending) ---

        # #1 (50 KB): exists nowhere else
        videos = computer / "videos"
        videos.mkdir()
        (videos / "family_clip.mp4").write_bytes(b"V" * 50_000)

        # #2 (20 KB): same filename on backup drive, but different content
        (photos / "edited_local.jpg").write_bytes(b"E" * 20_000)
        (backup_drive / "edited_local.jpg").write_bytes(b"OLD-VERSION" * 500)

        # #3 (10 KB): inside cloud folder, but not yet synced to cloud_remote
        (local_cloud / "notes" / "unsynced_draft.md").write_bytes(b"D" * 10_000)

        # #4 (6 KB): committed locally in a git repo, but NOT pushed to its remote
        unpushed_remote = git_remotes / "unpushed.git"
        unpushed_remote.mkdir()
        _git(unpushed_remote, "init", "--bare")
        unpushed_repo = computer / "code" / "unpushed"
        unpushed_repo.mkdir(parents=True)
        _git(unpushed_repo, "init")
        _git(unpushed_repo, "remote", "add", "origin", str(unpushed_remote))
        (unpushed_repo / "feature.py").write_bytes(b"P" * 6_000)
        _git(unpushed_repo, "add", "feature.py")
        _git(unpushed_repo, "commit", "-m", "local only commit")

        # #5 (4 KB): modified locally in pushed repo (uncommitted changes)
        (app_repo / "dirty.py").write_bytes(b"M" * 4_000)

        # #6 (2 KB): saved download URL now returns 404
        dead_link = downloads / "dead_link.pdf"
        dead_link.write_bytes(b"X" * 2_000)
        _set_origin_url_xattr(dead_link, f"{base_url}/gone.pdf")

        expected_safe = {
            "photos/trip_2025.jpg": "backup",
            "CloudDrive/notes/ideas.md": "cloud",
            "code/app/main.py": "git",
            "downloads/tool.tar.gz": "download",
        }
        expected_at_risk_order = [
            "videos/family_clip.mp4",
            "photos/edited_local.jpg",
            "CloudDrive/notes/unsynced_draft.md",
            "code/unpushed/feature.py",
            "code/app/dirty.py",
            "downloads/dead_link.pdf",
        ]
        return (
            computer,
            backup_drive,
            local_cloud,
            cloud_remote,
            expected_safe,
            expected_at_risk_order,
        )

    def test_cli_lists_exact_at_risk_files_and_delete_restore_proves_every_safe_file(self):
        installer_bytes = b"ARCHIVE-INSTALLER-PAYLOAD-" * 120
        server = _start_download_server({"/tool.tar.gz": installer_bytes})
        port = server.server_address[1]
        base_url = f"http://127.0.0.1:{port}"

        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (
                    computer,
                    backup_drive,
                    local_cloud,
                    cloud_remote,
                    expected_safe,
                    expected_at_risk_order,
                ) = self._build_world(root, base_url)

                # Snapshot every file's bytes before scanning so we can verify
                # both read-only scanning and byte-exact restoration after deletion.
                original_bytes: Dict[str, bytes] = {}
                for dirpath, dirnames, filenames in os.walk(computer):
                    dirnames[:] = [d for d in dirnames if d != ".git"]
                    for name in filenames:
                        p = Path(dirpath) / name
                        original_bytes[p.relative_to(computer).as_posix()] = p.read_bytes()

                # 1. Run ONE command on the made-up computer.
                repo_dir = Path(__file__).resolve().parent.parent
                cli = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "onlycopy",
                        str(computer),
                        "--backup",
                        str(backup_drive),
                        "--cloud",
                        f"{local_cloud}={cloud_remote}",
                    ],
                    cwd=str(repo_dir),
                    capture_output=True,
                    text=True,
                    check=True,
                )

                output_lines = [line for line in cli.stdout.splitlines() if line.strip()]
                self.assertTrue(output_lines[0].startswith("6 files at risk"))
                listed_paths = [
                    line.split("  --  ")[0].strip().split()[-1]
                    for line in output_lines[1:]
                ]
                self.assertEqual(listed_paths, expected_at_risk_order)
                for safe_rel in expected_safe:
                    self.assertNotIn(safe_rel, cli.stdout)

                # 2. Run scan() programmatically to obtain the Proof for every safe file.
                sources = [
                    BackupSource([backup_drive]),
                    CloudSource([(local_cloud, cloud_remote)]),
                    GitSource(),
                    DownloadSource(),
                ]
                report = scan(computer, sources)

                self.assertEqual(
                    [a.file.rel_path.as_posix() for a in report.at_risk],
                    expected_at_risk_order,
                )
                self.assertEqual(
                    {s.file.rel_path.as_posix(): s.proof.source for s in report.safe},
                    expected_safe,
                )

                # 3. Delete the entire made-up computer (all originals gone!).
                shutil.rmtree(computer)
                self.assertFalse(computer.exists())

                # 4. Prove every file called safe can be restored from the place named.
                restore_tmp = root / "restore_workspace"
                restore_tmp.mkdir()
                for safe_file in report.safe:
                    rel = safe_file.file.rel_path.as_posix()
                    restored = _restore_from_proof(safe_file.proof, restore_tmp)
                    self.assertEqual(
                        restored,
                        original_bytes[rel],
                        f"Restored bytes mismatch for {rel} from {safe_file.proof}",
                    )
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
