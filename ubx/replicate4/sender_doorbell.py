"""Build and run the BS32 sender comparison on one idle NPU via the green workspace."""
import hashlib
import json
from pathlib import Path
import subprocess
import tarfile
import tempfile

import build

HOST = "90.90.93.86"
PEER = "root@" + HOST
REVISIONS = {
    "base": "d84f910ac27699703bea7db27e276c30e70820bc",
    "copy": "0efc056f17edb84aaa9975cc354e9bcf53dcec90",
}
RELEASE = "dispatch/dispatch-release"
HARNESS = Path(__file__).with_suffix("")
RING = """template<class Trace>
class BenchSenderTaskIO : public SenderTaskIO<Trace> {
public:
    using SenderTaskIO<Trace>::SenderTaskIO;
    // The final timestamp is recorded after publishing the SQ, immediately before ringing.
    __aicore__ inline void Ring(uint64_t, uint64_t) {}
};

"""


def kernel(source):
    signature = "template<class Trace,class Receive=NoLocalReceive>\n__aicore__ inline uint32_t Send("
    before, sep, after = source.partition(signature)
    assert sep
    send, sep, after = after.partition("\n} // namespace")
    assert sep
    sender = "SenderTaskIO<Trace> io(context,workspace[kRdmaOffset],trace);"
    finish = "    FinishSubmission(context,workspace[cqOffset],trace);\n"
    assert send.count(sender) == send.count(finish) == 1
    send = send.replace(sender, "TaskIO<Trace> io(context,workspace[kRdmaOffset],trace);").replace(finish, "")
    header = ("template<class Trace,class Receive=NoLocalReceive,template<class> class TaskIO=SenderTaskIO>"
              "\n__aicore__ inline uint32_t Send(")
    return before + RING + header + send + sep + after + "\n\n" + (HARNESS / "kernel.inc").read_text(encoding="utf-8")


def main():
    with tempfile.TemporaryDirectory(prefix="ep32-doorbell-", dir=Path.cwd()) as folder:
        work = Path(folder).resolve()
        repo = work / "repo"
        build.pin(repo, build.TILEXR, tuple(REVISIONS.values()))
        bundle = work / "input.tar"
        with tarfile.open(bundle, "w") as archive:
            for variant, revision in REVISIONS.items():
                staged = build.archive(work, repo, variant, revision, RELEASE)
                archive.add(staged, arcname=staged.name)
                source = build.git(repo, "show", f"{revision}:{RELEASE}/kernel/dispatch.cpp")
                patched = work / f"{variant}.cpp"
                patched.write_text(kernel(source), encoding="utf-8", newline="\n")
                archive.add(patched, arcname=f"harness/{patched.name}")
            for name in ("CMakeLists.txt", "host.cpp", "run.sh", "summarize.py"):
                archive.add(HARNESS / name, arcname=f"harness/{name}")
        root = build.remote(HOST, build.SSH, PEER,
                            "mktemp -d /root/ubx-sender-doorbell.XXXXXXXX").decode().strip()
        assert root.startswith("/root/ubx-sender-doorbell.") and root.rsplit(".", 1)[-1].isalnum()
        build.remote(HOST, build.SSH.with_name("scp.exe"), str(bundle), f"{PEER}:{root}/input.tar", timeout=180)
        digest = hashlib.sha256(bundle.read_bytes()).hexdigest()
        command = (f"cd {root} && test \"$(sha256sum input.tar | cut -d' ' -f1)\" = {digest}"
                   f" && tar -xf input.tar && bash harness/run.sh {root}")
        run = subprocess.run([str(build.SSH), *build.SSH_OPTIONS, PEER, command],
                             capture_output=True, timeout=720)
        if run.returncode:
            status = build.remote(HOST, build.SSH, PEER,
                f"cd {root} && if test -s run-status.txt; then cat run-status.txt; else echo upload-or-extract; fi").decode().strip()
            (Path.cwd() / "sender-doorbell-failure.json").write_text(
                json.dumps(dict(host=HOST, root=root, phase=status, exit=run.returncode)), encoding="utf-8")
            raise SystemExit(1)
        answer = json.loads(run.stdout)
        print(json.dumps(dict(host=HOST, revisions=REVISIONS, endpoint="before_nic_doorbell",
                              artifact_dir=root, **answer), separators=(",", ":")))


if __name__ == "__main__":
    main()
