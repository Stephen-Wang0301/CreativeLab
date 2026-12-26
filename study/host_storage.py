"""Fail closed for the dedicated server volume. Workstation stores keep their own paths."""
from pathlib import Path
import os


MOUNT = Path('/mnt/data')
DATABASES = ('', 'quick-demo', 'online/sim/quick-demo', 'online/live/stage-one-live',
             'online/formal', 'online/rehearsal')


def data_root(base):
    data = base / 'data'
    marker = base / 'private/online/data-volume'
    if not marker.exists() and not marker.is_symlink():
        if data.is_symlink() or (base / 'backups').is_symlink():
            raise RuntimeError('Unregistered experiment storage link')
        return data

    home = MOUNT / 'CreativeLab'
    proof = home / '.volume-id'
    if (not MOUNT.is_mount() or MOUNT.resolve() != MOUNT or home.resolve() != home
            or home.stat().st_dev != MOUNT.stat().st_dev
            or home.stat().st_uid != os.geteuid() or home.stat().st_mode & 0o077
            or marker.is_symlink() or proof.is_symlink() or marker.stat().st_size != 64
            or marker.read_bytes() != proof.read_bytes()):
        raise RuntimeError('Experiment volume is missing or incorrect')
    for name in ('data', 'backups'):
        link = base / name
        folder = home / name
        if (not link.is_symlink() or link.resolve(strict=True) != folder
                or folder.stat().st_dev != MOUNT.stat().st_dev or not folder.is_dir()
                or folder.stat().st_mode & 0o077 or folder.stat().st_uid != os.geteuid()):
            raise RuntimeError('Unexpected experiment storage directory')
    for sub in DATABASES:
        db = home / 'data' / sub / '_system/study.sqlite3'
        if not db.is_file() or db.resolve() != db or db.stat().st_size < 100:
            raise RuntimeError('Existing experiment database missing. Refusing empty initialization.')
    return home / 'data'
