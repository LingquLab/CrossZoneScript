"""Finish the one missing R37 build and trace all ranks using the pinned candidate."""
import argparse
import hashlib
import json
import os
import secrets
import shlex
import shutil
import sys
import tarfile
from pathlib import Path

import native_submit_stages as stages
from native_saved_tail import read
from r33_failed_workers import sample_log
from reduce_window import followup


RUN = stages.RUN + "-shm-retry"
FILES = ("deep_gemm/include/deep_gemm/mega_moe.hpp", "deep_gemm/include/deep_gemm/mega_moe_timer.hpp",
         "deep_gemm/include/deep_gemm/mega_moe_timer_device.hpp", "deep_gemm/mega/timer.py")


def retry_config(old, root):
    assert (old["run"], old["candidate"], old["base"], old["candidate_archive_sha256"]) == (
        stages.RUN, stages.SHA, stages.tail.BASE, stages.ARCHIVE)
    case, = old["comparison"]
    assert (case["label"], case["kind"], case["route"], case["bs"], case["kernel_sha256"]) == (
        stages.LABEL, "timer", "native-mte", [128], stages.HEADER)
    plan = followup(old, "shm-retry", [case], 39473)
    plan.update(built_stage="failed:build-candidate", after_terminal=["failed:build-candidate"],
                worker_paths={"1": dict(output=root+"/output", tmpdir=root+"/tmp",
                              checkouts={stages.LABEL:root+"/src"}, caches={stages.LABEL:root+"/jit"})})
    assert plan["run"] == RUN and plan["check_during_timer"] and not plan.get("matched_bs64_windows")
    return plan


def archive_inputs(archive):
    assert hashlib.sha256(archive.read_bytes()).hexdigest() == stages.ARCHIVE
    with tarfile.open(archive) as tf:
        digests = {}
        for file in FILES:
            entries = [m for m in tf.getmembers() if m.isfile() and m.name.partition("/")[2] == file]
            member, = entries
            data = tf.extractfile(member).read().replace(b"\r\n", b"\n")
            digests[file] = hashlib.sha256(data).hexdigest()
    assert digests[FILES[0]] == stages.HEADER
    return digests


def prepare(bench, plan, archive, digests, scratch):
    case, = plan["comparison"]
    if bench.job.joinpath("state.json").exists():
        raise RuntimeError("Recovery run already has benchmark state")
    paths = plan["worker_paths"]["1"]
    create = shlex.join(["mkdir", "-m", "700", "--", scratch, paths["tmpdir"]])
    rc, _ = bench.run_node(1, bench.docker(create), 30)
    if rc:
        raise RuntimeError(f"Could not create private node 1 scratch directory (rc={rc})")
    # Put the verified input on the jump host and stream it through stdin into the container.
    with bench.client.open_sftp() as sftp:
        incoming = "/tmp/" + scratch.rsplit("/", 1)[1] + ".tar.gz"
        with sftp.open(incoming, "wx") as dest, archive.open("rb") as source:
            shutil.copyfileobj(source, dest)
    try:
        command = shlex.join(["bash", "-c", bench.BUILD, "build", paths["checkouts"][stages.LABEL],
                              "/tmp/dg-"+plan["source_run"], plan["python"], plan["cann"]])
        rc, output = bench.run_node(1, bench.docker("export TMPDIR="+shlex.quote(paths["tmpdir"])+"\n"+command, True),
                                    2400, incoming)
        (bench.job/"node1-build.log").write_text(output, encoding="utf-8")
        if rc:
            log = sample_log(bench.job/"node1-build.log")
            raise RuntimeError(f"Node 1 build rc={rc}, signals={log['signals']}, diagnostics={log['diagnostics']}")
    finally:
        with bench.client.open_sftp() as sftp:
            sftp.remove(incoming)
    verify = """import hashlib,json,sys
from pathlib import Path
import deep_gemm
assert Path(deep_gemm._C.__file__).resolve().parent == Path.cwd() / 'deep_gemm'
for name,digest in json.loads(sys.argv[1]).items():
    assert hashlib.sha256(Path(name).read_bytes().replace(bytes((13,10)),bytes((10,)))).hexdigest() == digest, name
"""
    def check(i):
        folder = paths["checkouts"][stages.LABEL] if i == 1 else case["checkout"]
        lines = ["set -e", "cd "+shlex.quote(folder)]
        if i == 1:
            lines.append("export TMPDIR="+shlex.quote(paths["tmpdir"]))
        lines.extend((bench.runtime_env, shlex.join([plan["python"], "-B", "-c", verify, json.dumps(digests)])))
        return bench.run_node(i, bench.docker("\n".join(lines)), 180)
    failed = {i:rc for i,(rc,output) in enumerate(bench.many(check)) if rc}
    if failed:
        raise RuntimeError(f"R37 import or pinned file verification failed on {failed}")


def save_node1_trace(bench, directory):
    folder = bench.node_output(1) + "/timer-" + stages.LABEL
    cmd = shlex.join(["docker", "exec", bench.cfg["container"], "tar", "-C", folder, "-cf", "-", "."])
    ssh = shlex.join(["ssh", "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
                      "-o", "ConnectTimeout=8", bench.cfg["user"]+"@"+bench.hosts[1], cmd])
    dest = directory/"node1-timer.tar"
    partial = dest.with_suffix(".partial")
    with bench.connect() as client, client.get_transport().open_session(timeout=15) as channel:
        channel.settimeout(300)
        channel.exec_command(ssh)
        with partial.open("wb") as output, channel.makefile("rb") as source:
            shutil.copyfileobj(source, output, 1024*1024)
        if channel.recv_exit_status():
            raise RuntimeError("Failed to archive the node 1 timer directory")
    with tarfile.open(partial) as tf:
        files = {Path(m.name).name for m in tf.getmembers() if m.isfile() and m.size}
        assert all(f"rank{rank:04d}_timer.{kind}.gz" in files for rank in range(8,16) for kind in ("csv","json"))
    partial.replace(dest)
    return dest.stat().st_size


def main(directory):
    previous = directory.parents[2] / ("ep64-"+stages.RUN) / "1/execution"
    old = read(previous/(stages.RUN+".json"))
    archive_root = Path(os.environ["LOCALAPPDATA"]) / "MegaMoEBridge/runs"
    original = archive_root / stages.RUN
    state = read(original/"state.json")
    assert read(previous/"execution.json")["status"] == "EXITED"
    assert (state["stage"],state["candidate"],state["base"]) == ("failed:build-candidate",stages.SHA,stages.tail.BASE)
    assert [w["node"] for w in state["detail"]] == [1] and not state["timer"]
    scratch = "/dev/shm/dg-r37-" + secrets.token_hex(8)
    plan = retry_config(old, scratch)
    archive = original/"candidate.tar.gz"
    digests = archive_inputs(archive)
    manifest = directory/(RUN+".json")
    manifest.write_text(json.dumps(plan), encoding="utf-8")
    sys.argv = [sys.argv[0],"--args-file",str(manifest)]
    import resume
    resume.client = resume.connect()
    try:
        prepare(resume, plan, archive, digests, scratch)
    finally:
        resume.client.close()
        resume.client = None
    state = stages.tail.measure(directory, plan)
    if state["stage"] != "complete":
        failures = {}
        for key, workers in state.get("failures", {}).items():
            for w in workers:
                log = sample_log(resume.job/(key.removeprefix("failed:")+"-"+str(w["node"])+".log"))
                failures[w["node"]] = dict(rc=w["rc"],phase=log.get("phase"),signals=log.get("signals"),
                                           diagnostics=log.get("diagnostics",[])[:1])
        print(json.dumps(dict(run=RUN,stage=state["stage"],verified_builds=8,workers=failures)),file=sys.stderr)
        return 1
    reference = state["correctness"][stages.LABEL]
    assert reference == dict(reference="DeepEP + grouped GEMMs",ranks=64,bs=[128],routing="balanced")
    fleet = state["timer"][stages.LABEL]["128"]["fleet"]
    assert fleet["mte_rows"] == fleet["payload_rows"] == 64*128*6 and fleet["nonself_payload_bytes"] == 495452160
    result = dict(run=RUN, candidate=stages.SHA, parent=stages.tail.NATIVE, reference=reference, verified_builds=8,
                  first_send_to_kernel_end_us=fleet["first_send_to_kernel_end_us"])
    result["final_block"] = stages.analyze(directory, plan)
    (resume.job/"final-block-stages.json").write_text(json.dumps(result),encoding="utf-8")
    result["node1_archive_bytes"] = save_node1_trace(resume, resume.job)
    print(json.dumps(result,separators=(",",":")))
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    raise SystemExit(main(parser.parse_args().args_file.parent))
