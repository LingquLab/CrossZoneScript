import hashlib, json, os, tarfile

DST = r"D:\project\moegaMoePod\测试结果\优化记录"
BUNDLE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bundle_0607.tar.xz")

os.makedirs(DST, exist_ok=True)
with tarfile.open(BUNDLE, "r:xz") as tf:
    members = [m for m in tf.getmembers() if m.isfile()]
    tf.extractall(DST, filter="data")

total_bytes = 0
for m in members:
    p = os.path.join(DST, m.name)
    assert os.path.isfile(p), f"missing {p}"
    total_bytes += os.path.getsize(p)

dirs = sorted(d for d in os.listdir(DST) if os.path.isdir(os.path.join(DST, d)))
print(json.dumps({
    "status": "DELIVERED",
    "files_verified": len(members),
    "total_bytes": total_bytes,
    "bundle_sha256": hashlib.sha256(open(BUNDLE, "rb").read()).hexdigest(),
    "dirs": dirs,
}, ensure_ascii=False))
