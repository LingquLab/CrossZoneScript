import hashlib, os, sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent / "data"
WIN_DIR = Path(r"D:\work\盘古训练关键问题")
WIN_DIR.mkdir(parents=True, exist_ok=True)

FILES = [
    ("report_v11.md", "A5_AllToAll_全方案实测数据汇总.md", "497987836dee899dbea6eb2522b4ff8381cd604566491eee68cb3f2d3efc65a4", 2511),
    ("detail_v11.csv", "A5_AllToAll_全方案实测数据明细.csv", "9ccce3dfb8fd65796194d6e3661cbf6b66db219e3b2d6aedc02b9c50f2ca6da7", 1572),
]

for src_name, dst_name, exp_sha, count in FILES:
    data = (ROOT / src_name).read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    assert sha == exp_sha, f"SHA mismatch {dst_name}: {sha} != {exp_sha}"
    dst = WIN_DIR / dst_name
    tmp = WIN_DIR / (dst_name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, dst)
    assert hashlib.sha256(dst.read_bytes()).hexdigest() == exp_sha
    print(f"DELIVERED {dst} bytes={len(data)} count={count} sha256={sha} MATCH=True")
