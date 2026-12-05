"""File operations shared by the GUI and regression tests."""
import hashlib
import os
import shutil
import tempfile
from pathlib import Path

LARGE_FILE_THRESHOLD = 100 * 1024 * 1024


def name_only(p, q):
    """Either file exceeding 100 MiB disables content comparison."""
    return max(Path(p).stat().st_size, Path(q).stat().st_size) > LARGE_FILE_THRESHOLD


def linked(p):
    p = Path(p)
    return p.is_symlink() or p.is_junction()


def signature(p):
    s = Path(p).stat()
    return (s.st_size, s.st_mtime_ns, s.st_ino)


def digest(p):
    before = signature(p)
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    if signature(p) != before:
        raise OSError('文件正在变化，请稍后刷新：' + str(p))
    return h.digest()


def validate_roots(a, b):
    a, b = Path(a).resolve(), Path(b).resolve()
    if not a.is_dir() or not b.is_dir():
        raise ValueError('请选择两个可访问的文件夹。')
    if a == b or a in b.parents or b in a.parents:
        raise ValueError('主设备和备份设备不能相同，也不能互相包含。')
    return a, b


def scan(a, b):
    left = {p.name.casefold(): p for p in Path(a).iterdir()}
    right = {p.name.casefold(): p for p in Path(b).iterdir()}
    rows = []
    for key in sorted(left.keys() | right.keys()):
        p, q = left.get(key), right.get(key)
        error = ''
        try:
            if any(linked(x) for x in (p, q) if x):
                state = 'link'
            elif p is None or q is None:
                state = 'missing'
            elif p.is_dir() != q.is_dir():
                state = 'conflict'
            elif p.is_dir():
                state = 'folder'
            elif name_only(p, q):
                state = 'name_only'
            else:
                state = 'same' if digest(p) == digest(q) else 'changed'
        except OSError as e:
            state, error = 'error', str(e)
        rows.append((p, q, state, error))
    return rows


def ensure_no_links(p):
    p = Path(p)
    if linked(p):
        raise OSError('为防止操作目录外的数据，跳过链接或联接点：' + str(p))
    if p.is_dir():
        for base, dirs, files in os.walk(p, followlinks=False):
            for name in dirs + files:
                if linked(Path(base) / name):
                    raise OSError('文件夹包含链接或联接点，已跳过：' + str(p))


def copy_item(src, dst, overwrite):
    src, dst = Path(src), Path(dst)
    ensure_no_links(src)
    if dst.exists():
        ensure_no_links(dst)
        if src.is_dir() != dst.is_dir():
            raise OSError('文件与文件夹类型冲突，请先手动处理：' + str(dst))
    if src.is_dir():
        dst.mkdir(exist_ok=True)
        for child in src.iterdir():
            copy_item(child, dst / child.name, overwrite)
        return
    if dst.exists():
        if not name_only(src, dst) and digest(src) == digest(dst):
            return
        if not overwrite(src, dst):
            return
    before = signature(src)
    old_dst = signature(dst) if dst.exists() else None
    fd, tmp = tempfile.mkstemp(prefix='.foldermirror-', dir=dst.parent)
    os.close(fd)
    try:
        shutil.copy2(src, tmp)
        if signature(src) != before or digest(src) != digest(tmp):
            raise OSError('源文件在复制期间发生变化，未替换备份：' + str(src))
        if (signature(dst) if dst.exists() else None) != old_dst:
            raise OSError('目标文件在复制期间发生变化，未替换：' + str(dst))
        os.replace(tmp, dst)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
