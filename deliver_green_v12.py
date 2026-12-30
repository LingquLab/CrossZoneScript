import hashlib, os, sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent / "data"
WIN_DIR = Path(r"D:\work\盘古训练关键问题")
WIN_DIR.mkdir(parents=True, exist_ok=True)

FILES = [
    ("report_v12.md", "A5_AllToAll_全方案实测数据汇总.md", "af4d4d980aa84a3fbe40c834dc729bdf8b19e26d24841b66defdf4c3a33c3c37", 2978),
    ("detail_v12.csv", "A5_AllToAll_全方案实测数据明细.csv", "b6b3ac2c2c92643fc98a62146bda8d042c2c918bdb35ef112934ee54a5e11ac7", 1601),
    ("step_card_port_v12.csv", "A5_AllToAll_64P_128P_逐Step逐卡端口带宽明细.csv", "49e9956310a97361a1d88c6dc22625533a21212c14f3f2abb4707ce618baf4c6", 649),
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
