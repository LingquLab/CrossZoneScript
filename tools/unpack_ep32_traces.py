import json
import pathlib
import sys
import tarfile

DEST = pathlib.Path(r"D:\ChenBohao\10-MegaMoe\01-Result")
ARCHIVE = pathlib.Path(__file__).resolve().parent.parent / "data" / "ep32_gsw1d_traces.tar.gz"


def main() -> int:
    if not ARCHIVE.is_file():
        sys.stderr.write(f"Archive missing: {ARCHIVE}\n")
        return 2
    DEST.mkdir(parents=True, exist_ok=True)
    saved = []
    with tarfile.open(ARCHIVE, "r:gz") as tf:
        members = tf.getmembers()
        for m in members:
            p = pathlib.PurePosixPath(m.name)
            if p.is_absolute() or ".." in p.parts or not m.isfile():
                sys.stderr.write(f"Unsafe or non-file tar member: {m.name}\n")
                return 3
        for m in members:
            out_path = DEST.joinpath(*pathlib.PurePosixPath(m.name).parts)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            with tf.extractfile(m) as src:
                data = src.read()
            out_path.write_bytes(data)
            saved.append({"path": str(out_path), "bytes": out_path.stat().st_size})
    if not saved:
        sys.stderr.write("No files extracted\n")
        return 4
    dirs = sorted({str(pathlib.Path(x["path"]).parent) for x in saved})
    print(json.dumps({
        "ok": True,
        "dest": str(DEST),
        "dir_count": len(dirs),
        "dirs": dirs,
        "file_count": len(saved),
        "total_bytes": sum(x["bytes"] for x in saved),
        "files": saved,
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
