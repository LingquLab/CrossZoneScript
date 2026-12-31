import hashlib, os, sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent / "data"
WIN_DIR = Path(r"D:\work\盘古训练关键问题")
WIN_DIR.mkdir(parents=True, exist_ok=True)

FILES = [
    ("report_v15.md", "A5_AllToAll_全方案实测数据汇总.md", "88d959343ff56df887ffe7e2d09b9d6f687b092772c88c4871d98959011f0316", 3319),
    ("detail_v15.csv", "A5_AllToAll_全方案实测数据明细.csv", "3333f6164e4f13182a2a1d06a7fd7ec01c8e64a0b6e74b5ad050eb75d33b3aff", 1861),
    ("step_card_port_v15.csv", "A5_AllToAll_64P_128P_逐Step逐卡端口带宽明细.csv", "64c3771573a6d8a52b29297c3f5ac6c9fb2f1e2f1ea0a4fd13960f5ae46a4a26", 1129),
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
