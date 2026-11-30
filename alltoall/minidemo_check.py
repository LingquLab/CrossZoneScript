"""Validate fixed TileXR probe outputs by physical GM address."""

import json
from pathlib import Path
import re
import struct
import sys


def read_output(directory, name, address, size, rank=0):
    choices = {}
    pattern = re.compile(rf"david_{rank}_die([12])_{re.escape(name)}\.bin")
    for path in directory.glob(f"*{name}.bin"):
        match = pattern.fullmatch(path.name)
        if match is None:
            continue
        die = int(match[1])
        with path.open("rb") as source:
            for record in iter(lambda: source.read(520), b""):
                if len(record) != 520:
                    raise ValueError(f"Bad record length in {path}")
                start = struct.unpack_from("<Q", record)[0]
                owner = 1 + (((start >> 9) ^ (start >> 16) ^ (start >> 23)) & 1)
                if owner == die:
                    choices[start] = record[8:]
    start = address & ~511
    pages = b"".join(choices[page] for page in range(start, address + size, 512))
    return pages[address - start:address - start + size]


def observe(case, expected):
    kind = expected["kind"]
    rank = 1 if kind == "udma" else 0
    sizes = {"jetty": 2048, "sdma": 4, "queue": 16, "udma": 16, "sq": 20}
    raw = read_output(case / "bin", "probeResult", 0x100000200, sizes[kind], rank)
    if kind == "jetty":
        return [i for i in range(32) if raw[i * 64:(i + 1) * 64] != bytes([0xa5]) * 64]
    words = list(struct.unpack("<" + "I" * (len(raw) // 4), raw))
    if kind not in {"udma", "sq"}:
        return words
    golden = (case / "payload.golden").read_bytes()
    peer = 1 - rank
    workload = json.loads((case / "workload.yml").read_text())["workload_config"]
    base = workload[f"chip{peer}"]["output_param"]["peerPayload"]["addr"] - peer * 0x2000000000
    payload = read_output(case / "bin", "peerPayload", base + (4 if kind == "udma" else 64), len(golden), peer)
    mismatch = next((i for i, (actual, want) in enumerate(zip(payload, golden)) if actual != want), None)
    return {"status": words, "first_mismatch": mismatch,
            "actual": payload[mismatch] if mismatch is not None else None,
            "golden": golden[mismatch] if mismatch is not None else None}


def main():
    case = Path(__file__).resolve().parent
    expected = json.loads((case / "expected.json").read_text())
    exit_path = case / "replay/exit-code"
    running = exit_path.is_file()
    if expected.get("timeout"):
        observed = int(exit_path.read_text()) if running else None
        target = 124 if running else None
    elif running and int(exit_path.read_text()) != 0:
        observed = {"sst_exit": int(exit_path.read_text())}
        target = expected["observed"]
    else:
        observed = observe(case, expected)
        target = expected["observed"]
    match = observed == target
    print(json.dumps({"observed": observed, "expected": target, "matches": match}))
    return 0 if match else 1


if __name__ == "__main__":
    sys.exit(main())
