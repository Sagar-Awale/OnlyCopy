# OnlyCopy

**Problem:** You don't know which files on your computer exist nowhere else until it dies, is stolen or gets wiped. In a [2024 Backblaze survey](https://www.backblaze.com/blog/2024-state-of-the-backup-security-incidents-and-data-loss-on-the-rise/), 84% of Americans with a computer said they had backed up all their data, but only 15% of Americans felt absolutely certain their most important files were safely backed up.

**Solution:** A read-only scan checks every file against your backups, cloud folders, code hosts and original download links. It then lists only the files you would lose for good.

## How to run it

Requires Python 3.9+ and `git` (no third-party dependencies).

Scan a folder (read-only) against your backup folders, synced cloud folders, Git remotes, and saved download links:

```bash
python3 -m onlycopy /path/to/folder \
  --backup /path/to/backup-drive \
  --cloud /path/to/folder/CloudDrive=/path/to/cloud-mirror
```

Copies inside the scanned folder do not count, because they would be lost with it.

Optional flags:

- `--backup DIR` — backup drive or folder to check by file content (repeatable)
- `--cloud LOCAL=REMOTE` — synced cloud folder pair (repeatable)
- `--download-links FILE.json` — optional JSON map of `{ "relative/path": "https://..." }` in addition to saved file extended attributes
- `--no-git` — skip checking Git repositories against their remotes
- `--no-downloads` — skip checking saved download URLs

Run the test suite (uses temporary folders only, never scans your home directory):

```bash
python3 -m unittest discover -s tests -v
```
