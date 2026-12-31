#!/usr/bin/env python3
"""Container entrypoint that normalizes /app/data ownership and drops to non-root appuser."""

from __future__ import annotations

import os
from pathlib import Path
import stat
import sys
from typing import Optional

DEFAULT_USER = "appuser"


def _fix_entry(path: str, uid: int, gid: int, *, is_dir: bool) -> None:
    if os.path.islink(path):
        return
    try:
        st = os.lstat(path)
    except OSError:
        return
    if stat.S_ISLNK(st.st_mode):
        return
    if st.st_uid != uid or st.st_gid != gid:
        try:
            os.chown(path, uid, gid, follow_symlinks=False)
        except OSError:
            pass
    required_bits = 0o700 if is_dir else 0o600
    current_mode = stat.S_IMODE(st.st_mode)
    if (current_mode & required_bits) != required_bits:
        try:
            os.chmod(path, current_mode | required_bits)
        except OSError:
            pass


def ensure_data_dir_writable(data_dir: Path, uid: int, gid: int) -> None:
    """Ensure DATA_DIR and its non-symlink contents are owned and writable by uid:gid."""
    data_dir.mkdir(parents=True, exist_ok=True)
    for sub in ("backups", "resumes"):
        sub_path = data_dir / sub
        if not os.path.islink(sub_path):
            sub_path.mkdir(parents=True, exist_ok=True)

    root_str = str(data_dir)
    _fix_entry(root_str, uid, gid, is_dir=True)
    for dirpath, dirnames, filenames in os.walk(root_str, followlinks=False):
        dirnames[:] = [d for d in dirnames if not os.path.islink(os.path.join(dirpath, d))]
        for dname in dirnames:
            _fix_entry(os.path.join(dirpath, dname), uid, gid, is_dir=True)
        for fname in filenames:
            _fix_entry(os.path.join(dirpath, fname), uid, gid, is_dir=False)


def drop_privileges_and_exec(
    argv: list[str],
    *,
    user_name: str = DEFAULT_USER,
    data_dir: Optional[Path] = None,
) -> None:
    """Normalize DATA_DIR when running as root, drop to user_name, and exec argv."""
    if not argv:
        sys.stderr.write("entrypoint: missing command to execute\n")
        raise SystemExit(1)

    if hasattr(os, "geteuid") and os.geteuid() == 0:
        import pwd

        pw = pwd.getpwnam(user_name)
        uid, gid = pw.pw_uid, pw.pw_gid
        target_dir = data_dir if data_dir is not None else Path(os.environ.get("DATA_DIR", "/app/data"))
        ensure_data_dir_writable(target_dir, uid, gid)

        os.setgroups([gid])
        os.setgid(gid)
        os.setuid(uid)
        os.environ["HOME"] = pw.pw_dir
        os.environ["USER"] = user_name

    os.execvp(argv[0], argv)


def main() -> None:
    drop_privileges_and_exec(sys.argv[1:])


if __name__ == "__main__":
    main()
