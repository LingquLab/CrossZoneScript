import hashlib, os, sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent / "data"
WIN_DIR = Path(r"D:\work\盘古训练关键问题")
WIN_DIR.mkdir(parents=True, exist_ok=True)

FILES = [
    ("report_v13.md", "A5_AllToAll_全方案实测数据汇总.md", "0057c5f9be50000fb46c658d696ecef54887997766dc5a0e14f7c46149e06810", 3141),
    ("detail_v13.csv", "A5_AllToAll_全方案实测数据明细.csv", "5160687dfae71c15e4377285e61208c49838dd93e844b5b8fd678e2a9a9e4bbd", 1700),
    ("step_card_port_v13.csv", "A5_AllToAll_64P_128P_逐Step逐卡端口带宽明细.csv", "64c3771573a6d8a52b29297c3f5ac6c9fb2f1e2f1ea0a4fd13960f5ae46a4a26", 1129),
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
