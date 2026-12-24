"""只读主机模拟样本。"""
from pathlib import Path
import sys
import tempfile
from summarize import summarize

root = Path(sys.argv[1])
data = summarize(root, 1, 2)
assert len(data["runs"]) == 10 and len(data["ratio8to32"]) == 3
for name, case in data["runs"].items():
    assert case["off"]["core_first_us"][0] == 0.001
    assert case["on"]["total"][0] == (1 if name.startswith("A3/") else 5)
    assert case["off"]["per_data"][0] > 0
    assert case["off"]["mpps"][0] == (32 if name.split("/")[0] in ("B0", "A1", "A2", "A3") else 51200) / case["off"]["e2e"][0]

with tempfile.TemporaryDirectory() as tmp:
    dst = Path(tmp)
    for f in root.glob("m*-*.bin"):
        (dst / f.name).write_bytes(f.read_bytes())
    bad = dst / "m3-w32-b512-s1-n1-d1-r2.bin"
    bad.write_bytes((root / "m0-w32-b512-s1-n1-d1-r2.bin").read_bytes())
    for ns, reps in [(1, 2), (float("nan"), 2), (1, 1)]:
        try:
            summarize(dst, ns, reps)
            raise AssertionError("invalid input accepted")
        except ValueError:
            pass
print("paired report passed")
