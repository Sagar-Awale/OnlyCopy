# Design Decisions

Decisions made while building the first working framework for OnlyCopy, choosing the option closest to `README.md`.

## 1. Python 3 standard library only (zero third-party dependencies)
- **Choice:** Pure Python 3.9+ using only the standard library (`pathlib`, `hashlib`, `urllib`, `plistlib`, `subprocess`, `argparse`, `unittest`) plus the system `git` binary.
- **Why:** Keeps the framework small, readable, portable, and runnable immediately with `python3 -m onlycopy` and `python3 -m unittest` without virtual environments or package installs.

## 2. Strictly read-only scanning
- **Choice:** Walk directories with `os.walk(..., followlinks=False)`, never write/move/delete anything, and run every `git` command with `GIT_OPTIONAL_LOCKS=0` using read-only plumbing commands (`rev-parse`, `ls-tree`, `remote`, `ls-remote`, `merge-base --is-ancestor`, `hash-object` without `-w`).
- **Why:** Even `git status` can silently acquire `.git/index.lock` and refresh `.git/index`. Avoiding index-mutating commands ensures the scanned tree is byte-for-byte untouched.

## 3. Skipping `.git` internals and symlinks
- **Choice:** Skip `.git` metadata directories and symlinks during file discovery.
- **Why:** `.git` directories hold repository metadata rather than user files, and symlinks are pointers rather than standalone file content (following them could also escape the scan root or loop).

## 4. Plug-in shape (`Source` ABC)
- **Choice:** Every copy source subclasses `onlycopy.sources.Source` and implements `check(file: ScannedFile) -> CheckResult` (with an optional `prepare(scan_root: Path)` hook).
- **Why:** A single `check()` method returning either `CheckResult.safe(Proof)`, `CheckResult.at_risk(reason)`, or `CheckResult.not_applicable()` keeps adding new providers (S3, Backblaze, Time Machine, cloud APIs) straightforward while preserving clear per-file risk reasons.

## 5. "Not sure" counts as at risk
- **Choice:** Any unreadable file or folder, unreachable remote, missing backup drive, HTTP error, mismatched content hash, or unexpected plugin exception counts as at risk and records the reason. A file is only marked safe when at least one source returns a verified `Proof`.
- **Why:** Matches the README problem statement — false confidence is the exact failure mode OnlyCopy exists to eliminate.

## 6. A copy must survive losing the scanned folder
- **Choice:** A backup, cloud copy or local Git remote that lies inside the scanned folder does not count, unless it is on another disk. A saved download link that expires does not count either. When a backup or cloud folder is outside the scanned folder but on the same disk, the scan accepts it and prints a one-line note.
- **Why:** These copies look fine today and are gone when the computer dies, is stolen or gets wiped.

## 7. How each built-in source proves a second copy
- **Backup (`BackupSource`):** Indexes backup folders by file size and lazily verifies SHA-256 content hashes (never filename). Explicitly refuses to match a file against itself if paths overlap.
- **Cloud (`CloudSource`):** Models a synced cloud folder as a `(local_dir, remote_dir)` pair and verifies that the remote copy exists and matches the local file's SHA-256. A future provider-specific plugin can implement the same `Source` interface against a cloud API.
- **Git (`GitSource`):** Auto-discovers `.git` repositories under the scan root. Verifies a file is tracked in `HEAD`, its working-tree blob matches `HEAD`, and `HEAD` is confirmed on a live remote via `git ls-remote` (or is an ancestor of a live remote commit) rather than trusting stale local tracking refs. Git never stops the scan to ask for a password, and a remote that does not answer within a minute counts as unreachable.
- **Download (`DownloadSource`):** Reads saved URLs from macOS `com.apple.metadata:kMDItemWhereFroms` (binary plist xattr), cross-platform `user.xdg.origin.url` xattr, or an optional `--download-links` JSON map. Accepts only `http://` and `https://` URLs and streams the response to verify its SHA-256 matches the local file.

## 8. CLI defaults and exit codes
- **Choice:** `GitSource` and `DownloadSource` are enabled by default (disable with `--no-git` / `--no-downloads`), while `--backup` and `--cloud` are opt-in paths. The report prints only at-risk files sorted largest first, with reasons. The CLI exits `0` on a completed scan and `2` on invalid arguments or scan root errors.
- **Why:** Matches the README's single-command read-only scan that checks all four copy kinds and lists only the files you would lose for good.
