"""Archive the three ready interleave profiles on the green workstation."""
import json
from pathlib import Path, PurePosixPath

import download_retests

REVISION = "c1332cc"
RUN = "sleepat-c1332cc-ade137040c/ep16-results-eb34fe3418"
CASES = ("EP16-chunk2048-pipeline", "EP16-chunk4096-pipeline", "EP16-chunk4096-reuse")

download_retests.RUNS = {REVISION: (RUN,)}
download_retests.INCLUDE_BY_RUN = {RUN: ("manifest.json", *(f"{case}/profile_typical" for case in CASES))}


def main():
    status = download_retests.main()
    if status:
        return status
    archive = Path("\\\\?\\" + str(download_retests.DESTINATION)) / REVISION / PurePosixPath(RUN).name
    manifest = json.loads((archive / "manifest.json").read_text(encoding="utf-8"))
    if not manifest["commit"].startswith(REVISION) or set(manifest["representative_cases"].values()) != set(CASES):
        raise ValueError("downloaded profiling manifest did not match the requested run")
    for case in CASES:
        profile = archive / case / "profile_typical"
        expected = ["decoded_events.csv", "phase_metrics.json", f"{case}.perfetto.json"]
        if any((profile / name).stat().st_size == 0 for name in expected):
            raise ValueError(f"empty detailed profile for {case}")
        ranks = {capture.parent.name for capture in profile.glob("rank-*/*.records")}
        if ranks != {f"rank-{rank}" for rank in range(16)}:
            raise ValueError(f"incomplete detailed capture for {case}")
    print(json.dumps({"verified_profile_cases": CASES, "ranks_per_case": 16}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
