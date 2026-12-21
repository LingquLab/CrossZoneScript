#!/usr/bin/env python3
"""Unpack optimization records 04-05 and updated INDEX.md to green results directory."""
import hashlib
import json
import tarfile
from pathlib import Path

EXPECTED = [{"rel": "04_20261221_gmm-opt23-v2_ep8_bs1024_L12_F0_32G16W16D16S16C/NOTES.md", "size": 1625, "sha256": "b8a04173b215e9492f28dcebe17912a77e18fc3eb008139bf219945f22554ee8"}, {"rel": "04_20261221_gmm-opt23-v2_ep8_bs1024_L12_F0_32G16W16D16S16C/chrome_trace_rank0_ep8_bs1024_L12_F0_opt23v2_16W16D16S16C.json", "size": 527153, "sha256": "2722d9834e16b9e7fc7e067420f2d0fadf4d97cb45d0b5a9e96037301e57e078"}, {"rel": "04_20261221_gmm-opt23-v2_ep8_bs1024_L12_F0_32G16W16D16S16C/chrome_trace_slowest_rank4_ep8_bs1024_L12_F0_opt23v2_16W16D16S16C.json", "size": 526910, "sha256": "65bad13aa684492bb7ce7f13d6a6c8928d6468d6fe5b8d27e5628d48b5e559a4"}, {"rel": "04_20261221_gmm-opt23-v2_ep8_bs1024_L12_F0_32G16W16D16S16C/profile_cluster_summary.json", "size": 7638, "sha256": "d4c704292c3b4b6dcfc417a68ed6fca43fee56eda143d643716062c714a80476"}, {"rel": "05_20261221_gmm-opt23-v2_ep8_bs1024_L6_F0_32G16W16D16S16C/NOTES.md", "size": 1087, "sha256": "30e76ec7fab40e0194245f1c21d5d416a12e88859c3813d8e8368deb34650ee6"}, {"rel": "05_20261221_gmm-opt23-v2_ep8_bs1024_L6_F0_32G16W16D16S16C/chrome_trace_rank0_ep8_bs1024_L6_F0_opt23v2_16W16D16S16C.json", "size": 477479, "sha256": "6340e7be7cfffdc24026315e3e0fa3c7678a0271869dfd33e7397b244158efad"}, {"rel": "05_20261221_gmm-opt23-v2_ep8_bs1024_L6_F0_32G16W16D16S16C/chrome_trace_slowest_rank5_ep8_bs1024_L6_F0_opt23v2_16W16D16S16C.json", "size": 468817, "sha256": "ed47179add0b0ede8b7cecfd24ea70870da8cc53067373eae916e34988edbbd5"}, {"rel": "05_20261221_gmm-opt23-v2_ep8_bs1024_L6_F0_32G16W16D16S16C/profile_cluster_summary.json", "size": 7630, "sha256": "c18f97811cee5b99224ce91f77989dbae494766fedddf7b50af11154db75e96b"}, {"rel": "INDEX.md", "size": 3225, "sha256": "682c5fe94e532f46d8de268b604543f20812b6be3a5a73c361546d35ca751e0f"}]
DST = Path(r"D:\project\moegaMoePod\测试结果\优化记录")
BUNDLE = Path(__file__).resolve().parent / "bundle_0405.tar.xz"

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
        tf.extractall(DST, filter="data")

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
    }
    print(json.dumps(out, ensure_ascii=True, separators=(",", ":")))

if __name__ == "__main__":
    main()
