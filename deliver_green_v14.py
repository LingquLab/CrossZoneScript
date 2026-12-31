import hashlib, os, sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent / "data"
WIN_DIR = Path(r"D:\work\盘古训练关键问题")
WIN_DIR.mkdir(parents=True, exist_ok=True)

FILES = [
    ("report_v14.md", "A5_AllToAll_全方案实测数据汇总.md", "a925eb00d3fec59937be4a7a023ac5d8ea1cc53c8c515ab6f203a06b95af5778", 3244),
    ("detail_v14.csv", "A5_AllToAll_全方案实测数据明细.csv", "63aeda2dc82089c00ca58b851f4f01aa8ee7635138affc4eb97229cbdfdc0358", 1773),
    ("step_card_port_v14.csv", "A5_AllToAll_64P_128P_逐Step逐卡端口带宽明细.csv", "64c3771573a6d8a52b29297c3f5ac6c9fb2f1e2f1ea0a4fd13960f5ae46a4a26", 1129),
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
