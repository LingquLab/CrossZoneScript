#!/usr/bin/env python3
"""Unpack versioned Perfetto optimization records to green results directory and verify sha256."""
import hashlib
import json
import tarfile
from pathlib import Path

EXPECTED = [{"rel": "01_20261221_wg-trace-baseline_ep8_bs1024_L12_F0_32G16W16D16S16C/NOTES.md", "size": 1755, "sha256": "c4eb6e4ed73345430c38ce9cb35f4fa8d0ebb6ad50bca0fca351a4670330e59e"}, {"rel": "01_20261221_wg-trace-baseline_ep8_bs1024_L12_F0_32G16W16D16S16C/chrome_trace_rank0_ep8_bs1024_L12_F0_16W16D16S16C.json", "size": 527617, "sha256": "cda40a57cd01e3a9f19f96f46eed95ca45d45313743be91bc171526491dbd6b3"}, {"rel": "01_20261221_wg-trace-baseline_ep8_bs1024_L12_F0_32G16W16D16S16C/chrome_trace_slowest_rank5_ep8_bs1024_L12_F0_16W16D16S16C.json", "size": 522018, "sha256": "d544a437b9f02f208f40913092a34b4c10c6616779b98a1a1c238f0a12177d0c"}, {"rel": "01_20261221_wg-trace-baseline_ep8_bs1024_L12_F0_32G16W16D16S16C/profile_cluster_summary.json", "size": 7641, "sha256": "8d5a61f3d4ecfcbb6bb3da399679e4e3c299d496dc4735f3800e4b04a2a9b3a2"}, {"rel": "02_20261221_wg-trace-baseline_ep8_bs1024_L6_F0_32G16W16D16S16C/NOTES.md", "size": 1268, "sha256": "3f40ff27c041a3217c2b0eac573f145ad4c0bdd5214cac9e5b3d8c16c5d66d17"}, {"rel": "02_20261221_wg-trace-baseline_ep8_bs1024_L6_F0_32G16W16D16S16C/chrome_trace_rank0_ep8_bs1024_L6_F0_16W16D16S16C.json", "size": 467514, "sha256": "a4d049a761b681f31ef31dda82382331bca421cc25e4a86ede78a27a4acfeca1"}, {"rel": "02_20261221_wg-trace-baseline_ep8_bs1024_L6_F0_32G16W16D16S16C/chrome_trace_slowest_rank2_ep8_bs1024_L6_F0_16W16D16S16C.json", "size": 461904, "sha256": "5bb2dd2a04bec6b47b7077940eddd0a63df02a4dbe87cbed1153d2fdb2309673"}, {"rel": "02_20261221_wg-trace-baseline_ep8_bs1024_L6_F0_32G16W16D16S16C/profile_cluster_summary.json", "size": 7633, "sha256": "da034d7e0b5ed394e6beb410e76701725f7903c38c1208ae841698691b35ecf4"}, {"rel": "03_20261221_wg-trace-aiv24w_ep8_bs1024_L12_F0_32G24W8D8S24C/NOTES.md", "size": 988, "sha256": "c05070a98e9b21008f8c2c6c1b79689a1723cc55b1306985fbd5439538eeec8c"}, {"rel": "03_20261221_wg-trace-aiv24w_ep8_bs1024_L12_F0_32G24W8D8S24C/chrome_trace_rank0_ep8_bs1024_L12_F0_24W8D8S24C.json", "size": 572144, "sha256": "366036a6161eace3e8cf285d2a0424af5ddc312e60aea221480ca9b359a04572"}, {"rel": "03_20261221_wg-trace-aiv24w_ep8_bs1024_L12_F0_32G24W8D8S24C/chrome_trace_slowest_rank6_ep8_bs1024_L12_F0_24W8D8S24C.json", "size": 561955, "sha256": "54807cdebe8d411529d33280e3452bb82e1581be0b8154a4c686df3ca058a2f7"}, {"rel": "03_20261221_wg-trace-aiv24w_ep8_bs1024_L12_F0_32G24W8D8S24C/profile_cluster_summary.json", "size": 7643, "sha256": "8fc71779c2b2e54574ca103adda52ab5022f3d811e2d01ac432f5a9836bb0566"}, {"rel": "INDEX.md", "size": 2091, "sha256": "bf28756b369e621380647981d9caedd0c63c42b16c33b75414b5f8f0f47c554c"}]
DST = Path(r"D:\project\moegaMoePod\测试结果\优化记录")
BUNDLE = Path(__file__).resolve().parent / "bundle.tar.xz"

def main():
    assert BUNDLE.is_file(), "BUNDLE_NOT_FOUND"
    DST.mkdir(parents=True, exist_ok=True)
    dst_resolved = DST.resolve()
    with tarfile.open(BUNDLE, "r:xz") as tf:
        for member in tf.getmembers():
            assert not member.name.startswith(("/", "\\")) and ".." not in Path(member.name).parts, "BAD_MEMBER"
            assert not member.issym() and not member.islnk(), "SYMLINK_FORBIDDEN"
            target = (DST / member.name).resolve()
            assert target == dst_resolved or dst_resolved in target.parents, "PATH_ESCAPE"
        tf.extractall(DST)

    verified = 0
    total_bytes = 0
    for item in EXPECTED:
        p = DST / Path(item["rel"])
        assert p.is_file(), f"MISSING:{item['rel']}"
        data = p.read_bytes()
        assert len(data) == item["size"], f"SIZE_MISMATCH:{item['rel']}"
        assert hashlib.sha256(data).hexdigest() == item["sha256"], f"SHA_MISMATCH:{item['rel']}"
        verified += 1
        total_bytes += len(data)

    dirs = sorted(p.name for p in DST.iterdir() if p.is_dir())
    out = {
        "status": "DELIVERED",
        "files_verified": verified,
        "total_bytes": total_bytes,
        "dirs": dirs,
        "index_exists": (DST / "INDEX.md").is_file(),
    }
    print(json.dumps(out, ensure_ascii=True, separators=(",", ":")))

if __name__ == "__main__":
    main()
