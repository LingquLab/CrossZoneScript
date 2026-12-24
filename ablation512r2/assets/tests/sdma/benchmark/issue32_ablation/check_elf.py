"""Check the final linked pure-Vec ablation ELF before registration (CANN 9.2)."""
import hashlib
import json
import re
import struct
import subprocess
import sys
from pathlib import Path


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def inspect(path):
    blob = path.read_bytes()
    require(blob[:6] == b"\x7fELF\x02\x01" and blob[16:18] == b"\x02\0",
            "expected linked little-endian ELF64 executable")
    sections = {}
    for line in subprocess.check_output(["readelf", "-SW", str(path)], text=True).splitlines():
        row = re.match(r"\s*\[\s*\d+\]\s+(\S+)\s+\S+\s+\w+\s+(\w+)\s+(\w+)", line)
        if row:
            name, offset, size = row.groups()
            require(name not in sections, "duplicate section " + name)
            sections[name] = (int(offset, 16), int(size, 16))

    def data(name):
        offset, size = sections[name]
        require(offset + size <= len(blob), "truncated " + name)
        return blob[offset:offset + size]

    symbols = subprocess.check_output(["readelf", "-sW", str(path)], text=True)
    args = [n for n, in struct.iter_unpack("<I", data("__CCE_KernelArgSize"))]
    require(args in ([32, 56], [32, 56, 16]), f"unexpected ABI {args}")
    sizes = {}
    for name in ("ablation_prepare", "ablation_main"):
        require(re.search(r"FUNC\s+GLOBAL\s+DEFAULT\s+\d+\s+" + name + r"$", symbols, re.M),
                "missing entry " + name)
        meta = data(".ascend.meta." + name)
        # CANN 9.2 pure Vec emits uint16 tag/length and a uint32 value.
        records = list(struct.iter_unpack("<HHI", meta))
        ub = [value for tag, length, value in records if tag == 7 and length == 4]
        section = sections.get(".ubuf." + name, (0, 0))[1]
        require(ub == [section], f"{name}: metadata {ub} vs section {section}")
        require(section <= 262144, f"{name}: {section} > 262144")
        sizes[name] = section
    require(sizes["ablation_main"] >= 65536, "missing M1 workspace")
    return dict(sha256=hashlib.sha256(blob).hexdigest(), args=args, ub_bytes=sizes,
                limit=262144, required_launch_dynamic_bytes=0)


if __name__ == "__main__":
    print(json.dumps(inspect(Path(sys.argv[1])), sort_keys=True))
