"""在已持有测试锁时备份并临时移走实际 rootinfo；离开实验前恢复原文件及元数据。"""

import hashlib as _rootinfo_hashlib
import json as _rootinfo_json
import os as _rootinfo_os
from pathlib import Path as _RootInfoPath
import shutil as _rootinfo_shutil

_rootinfo_state = {"requested":True, "removed":False, "restored":False}


def _persist_rootinfo_state():
    if "stateFile" in _rootinfo_state:
        path = _RootInfoPath(_rootinfo_state["stateFile"])
        temporary = path.with_suffix(".tmp")
        temporary.write_text(_rootinfo_json.dumps(_rootinfo_state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temporary.replace(path)


def _rootinfo_digest(path):
    return _rootinfo_hashlib.sha256(path.read_bytes()).hexdigest()


def _remove_experiment_rootinfo(path, run):
    path = _RootInfoPath(path)
    assert path.is_absolute() and path.suffix == ".json" and "rootinfo" in path.name.lower()
    assert path.parent == _RootInfoPath("/etc") or path.is_relative_to(_RootInfoPath("/home/c00996840/ai/TileXR"))
    assert path.is_file(), "rootinfo does not exist before experiment"
    original = path.lstat()
    original_hash = _rootinfo_digest(path)
    assert original_hash == report["rootinfoSha256"], "rootinfo changed since the controller snapshot"
    directory = run / "rootinfo-backup"
    directory.mkdir(exist_ok=False)
    backup = directory / path.name
    _rootinfo_shutil.copy2(path, backup)
    assert _rootinfo_digest(backup) == original_hash, "rootinfo backup hash mismatch"
    staged = path.with_name(path.name + ".crosszone-48a28e04-" + RUN_ID + ".backup")
    assert not staged.exists() and not staged.is_symlink(), "rootinfo staging path already exists"
    _rootinfo_state.update(path=str(path), backupFile=str(backup), stagedOriginal=str(staged), stateFile=str(directory / "state.json"),
                          originalSha256=original_hash, originalMode=original.st_mode,
                          originalUid=original.st_uid, originalGid=original.st_gid,
                          originalMtimeNs=original.st_mtime_ns,
                          originalLinkTarget=_rootinfo_os.readlink(path) if path.is_symlink() else None)
    # 先登记恢复信息，再原子移动原目录项；保留 symlink、owner、mode 和时间。
    _persist_rootinfo_state()
    path.rename(staged)
    _rootinfo_state["removed"] = not path.exists() and not path.is_symlink()
    _persist_rootinfo_state()
    report["rootinfoExperiment"] = _rootinfo_state
    assert _rootinfo_state["removed"], "rootinfo original path remains visible"


def _restore_experiment_rootinfo():
    if "path" not in _rootinfo_state:
        return
    try:
        path, staged = _RootInfoPath(_rootinfo_state["path"]), _RootInfoPath(_rootinfo_state["stagedOriginal"])
        if staged.exists() or staged.is_symlink():
            assert not path.exists() and not path.is_symlink(), "original rootinfo name reappeared; preserve both files"
            assert _rootinfo_digest(staged) == _rootinfo_state["originalSha256"], "staged rootinfo content changed"
            staged.rename(path)
        current = path.lstat()
        assert _rootinfo_digest(path) == _rootinfo_state["originalSha256"]
        assert (current.st_mode, current.st_uid, current.st_gid, current.st_mtime_ns) == (
            _rootinfo_state["originalMode"], _rootinfo_state["originalUid"],
            _rootinfo_state["originalGid"], _rootinfo_state["originalMtimeNs"])
        assert (_rootinfo_os.readlink(path) if path.is_symlink() else None) == _rootinfo_state["originalLinkTarget"]
        _rootinfo_state["restored"] = True
    except Exception as error:
        _rootinfo_state.update(restored=False, restoreError=str(error)[:200])
        if isinstance(globals().get("report"), dict):
            report.update(errorClass="RootInfoRestoreError", detail=str(error)[:200])
    if isinstance(globals().get("report"), dict):
        report["rootinfoExperiment"] = _rootinfo_state
    _persist_rootinfo_state()
