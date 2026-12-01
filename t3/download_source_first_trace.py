"""Run the trace follow-up against a completed T3 run and verify its downloaded archive."""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tarfile

from run_source_first import SSH, download


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    parser.add_argument("--meter-child", action="store_true", help=argparse.SUPPRESS)
    options = parser.parse_args()
    args = json.loads(options.args_file.read_text())
    if not options.meter_child and (hapi := shutil.which("hapi")):
        try:
            can_attach = subprocess.run([hapi, "job", "list", args["session"]], capture_output=True,
                                        timeout=8).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            can_attach = False
        if can_attach:
            return subprocess.run([
                hapi, "job", "run", args["session"], "tilexr-t3-trace",
                "--label", "Combine HT T3 trace captures", "--progress", "unknown", "--",
                sys.executable, str(Path(__file__).resolve()), "--args-file",
                str(options.args_file.resolve()), "--meter-child",
            ]).returncode

    host, run, revision = (args[key] for key in ("host", "run", "revision"))
    if not re.fullmatch(r"public_fp8(?:_[12])?", host) or not re.fullmatch(r"tilexr-t3-[0-9a-f-]+", run):
        raise ValueError("invalid host or run")
    directory = Path(os.environ["LOCALAPPDATA"]) / "CrossZone" / "tilexr" / run
    matrix = json.loads((directory / "summary.json").read_text())
    if matrix["revision"] != revision or matrix["host_alias"] != host or matrix["cases"] != 240:
        raise ValueError("matrix receipt mismatch")
    source_sha = matrix["source_archive_sha256"]
    if not re.fullmatch(r"[0-9a-f]{64}", source_sha):
        raise ValueError("invalid source digest")
    root = f'"$HOME/.cache/{run}"'
    trace = f"{root}/trace-followup"
    ssh = SSH + [host]
    with (directory / "trace-transfer.log").open("ab") as errors:
        subprocess.run(
            ssh + [f"cd {root} && test -s summary.json && umask 077 && mkdir trace-followup"],
            stdout=errors, stderr=errors, check=True, timeout=30,
        )
        for name in ("trace_source_first_remote.sh", "trace_source_first_cases.py"):
            subprocess.run(ssh + [f"cat > {trace}/{name}"], input=Path(__file__).with_name(name).read_bytes(),
                           stdout=errors, stderr=errors, check=True, timeout=60)
        remote_args = shlex.join((source_sha, str(int(args["wait_seconds"]))))
        command = f"cd {root} && timeout --kill-after=30 7200 bash trace-followup/trace_source_first_remote.sh {remote_args}"
        subprocess.run(ssh + [command], stdout=errors, stderr=errors, check=True, timeout=7270)
        reply = subprocess.check_output(ssh + [f"cat {trace}/summary.json"], stderr=errors, timeout=60)
    summary = json.loads(reply)
    name = "typical-traces.tar.gz"
    archive = summary["archive"]
    download(ssh, trace, name, directory, archive["sha256"], archive["bytes"])
    with tarfile.open(directory / name) as capture:
        paths = set(capture.getnames())
        for case in summary["captures"]:
            prefix = f"source-first-{case['setting']}-{case['case']}/profile_typical"
            perfetto = capture.getmember(f"{prefix}/{case['case']}.perfetto.json")
            records = {f"{prefix}/capture.rank{rank}.round0.records" for rank in range(8)}
            if perfetto.size != case["perfetto_bytes"] or not records <= paths or f"{prefix}/report.md" not in paths:
                raise ValueError("downloaded capture is incomplete")
    summary.update(host_alias=host, revision=revision, green_directory=str(directory))
    (directory / "trace-summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
