#!/usr/bin/env python3
"""Normalize generated metadata before each layer while retaining RPM mtimes."""
import os
import re
from pathlib import Path
import subprocess


RPMDB = "/usr/lib/sysimage/rpm/rpmdb.sqlite"


def normalize(root, packaged, epoch, mounts=(), *, rpmdb_epoch_offset=None):
    mounts = set(mounts)
    paths = [root]
    for base in ("usr", "etc", "var", "boot", "tmp", "run"):
        directory = root / base
        if not directory.is_dir() or directory in mounts or directory.is_mount():
            continue
        paths.append(directory)
        for current, directories, files in os.walk(directory, followlinks=False):
            directories[:] = [name for name in directories if Path(current) / name not in mounts and not (Path(current) / name).is_mount()]
            paths.extend(Path(current) / name for name in directories + files)
    for path in paths:
        if (path in mounts or path.is_mount()) and path != root:
            continue
        name = "/" + str(path.relative_to(root))
        info = path.lstat()
        if name == RPMDB:
            # Keep distinct, reproducible mtimes across package transactions.
            # A size-preserving SQLite update otherwise disappears in the
            # native layer diff when both versions are stamped with the epoch.
            if rpmdb_epoch_offset is None:
                continue
            stamp = epoch - rpmdb_epoch_offset
        elif info.st_mtime_ns != packaged.get(name, -1) * 1_000_000_000:
            stamp = epoch
        else:
            continue
        if info.st_mtime_ns != stamp * 1_000_000_000:
            os.utime(path, ns=(info.st_atime_ns, stamp * 1_000_000_000), follow_symlinks=False)


def check_rewrite_epoch(packaged, epoch):
    newer = [name for name, timestamp in packaged.items() if timestamp > epoch]
    if newer:
        raise RuntimeError(f"rewrite epoch {epoch} predates RPM payloads: {newer[:5]}")


def main():
    root = Path("/")
    result = subprocess.run(["rpm", "-qa", "--qf", "[%{FILENAMES}\t%{FILEMTIMES}\n]"],
                            check=True, text=True, capture_output=True)
    packaged = {}
    for line in result.stdout.splitlines():
        name, timestamp = line.rsplit("\t", 1)
        packaged[name] = int(timestamp)
    if not packaged:
        raise RuntimeError("RPM returned no payload mtimes")
    # ismount alone cannot detect bind mounts on the same filesystem.
    mounts = {Path(re.sub(r"\\([0-7]{3})", lambda match: chr(int(match[1], 8)), line.split()[4]))
              for line in Path("/proc/self/mountinfo").read_text().splitlines()}
    epoch = int(os.environ.get("SOURCE_DATE_EPOCH", "1704067200"))
    if os.environ.get("UTAH_REWRITE_TIMESTAMPS") == "1":
        check_rewrite_epoch(packaged, epoch)
    rpmdb_offset = os.environ.get("UTAH_RPMDB_EPOCH_OFFSET")
    normalize(root, packaged, epoch, mounts,
              rpmdb_epoch_offset=int(rpmdb_offset) if rpmdb_offset is not None else None)


if __name__ == "__main__":
    main()
