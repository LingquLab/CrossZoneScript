import hashlib, os, sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent / "data"
WIN_DIR = Path(r"D:\work\盘古训练关键问题")
WIN_DIR.mkdir(parents=True, exist_ok=True)

FILES = [
    ("report_v10.md", "A5_AllToAll_全方案实测数据汇总.md", "f1cf20cb01587a06e3ac9a4f9e2491e45f14ed4018ec0b5d15624ac43b9e3c9e", 2019),
    ("detail_v10.csv", "A5_AllToAll_全方案实测数据明细.csv", "f38de4028ebda834a26dcce86be97b1bc5d53aeac2d8c6deb2ee8055272b5fa9", 1494),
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
