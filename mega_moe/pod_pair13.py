#!/usr/bin/env python3
"""运行固定候选的两 rank 功能首测；逐样本核对稀疏 CQE 计数，并保留首次失败。"""
import json
import logging
from pathlib import Path
import re
import shlex
import time
from pod_common import connect, credentials
from pod_deploy_build import REMOTE, REVISION
from pod_hccl_qualify import mpi_run, launch


def remote_json(client, script):
    ch = launch(client, ["python3", "-c", script], 20)
    out, err = bytearray(), bytearray()
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        while ch.recv_ready(): out.extend(ch.recv(16384))
        while ch.recv_stderr_ready(): err.extend(ch.recv_stderr(16384))
        if ch.exit_status_ready() and not ch.recv_ready() and not ch.recv_stderr_ready(): break
        time.sleep(0.05)
    code = ch.recv_exit_status() if ch.exit_status_ready() else None
    assert code == 0 and not err
    return json.loads(out)


def saved_output(root, label):
    return "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in sorted(root.glob(label + "-*.log")))


def main(*, attach_probe=False):
    logging.disable(logging.CRITICAL)
    root = Path.cwd() / "urma-bench" / REVISION
    record_prefix = "pair13-attach-probe" if attach_probe else "pair13"
    directions = ["read"] if attach_probe else ["read", "write"]
    submissions = ["single"] if attach_probe else ["single", "batch", "coalesce"]
    clients, cases = [], []
    stage, label = "password_auth", ""
    try:
        clients.append(connect(0))
        clients.append(connect(1))
        hosts, _, _ = credentials()
        stage = "candidate_artifact_identity"
        script = ("import json,hashlib,pathlib; r=pathlib.Path(" + repr(REMOTE) + "); "
            "s=json.loads((r/'build-summary.json').read_text()); assert s['revision']==" + repr(REVISION) + "; "
            "b=next(b for b in s['builds'] if b['profile']=='OFF'); "
            "assert all(hashlib.sha256((r/'install-off'/p).read_bytes()).hexdigest()==h for p,h in b['artifact_sha256'].items()); "
            "print(json.dumps({'revision':s['revision'],'profile':'OFF','artifacts_match':True}))")
        for i,c in enumerate(clients): print(json.dumps({"host_index": i, "identity": remote_json(c, script)}))
        with (root / (record_prefix + "-attempt.json")).open("x", encoding="utf-8") as f:
            json.dump({"revision": REVISION, "hosts": hosts[:2], "devices": [0,0], "warmup": 3,
                       "repeat": 5, "aligned": False, "attach_existing_ra": attach_probe}, f)
        for direction in directions:
            for submit in submissions:
                plan = direction + "-13-k4-" + submit
                label = plan + "-attach-probe" if attach_probe else plan
                stage = label + ":device_occupancy"
                script = ("import subprocess,json; p=subprocess.run(['npu-smi','info','-t','proc-mem','-i','0'],capture_output=True,timeout=8); "
                          "t=p.stdout.decode(); assert p.returncode==0 and 'No process in device.' in t and 'Process id' not in t; print(json.dumps({'device':0,'state':'idle'}))")
                for c in clients: remote_json(c, script)
                port = (45320 if attach_probe else 45280) + len(cases) * 4
                script = ("import socket,json; sockets=[]; "
                          "[(lambda s,p:(s.bind((" + repr(hosts[0]) + ",p)),sockets.append(s)))(socket.socket(),p) for p in " + repr([port,port+1]) + "]; "
                          "print(json.dumps({'ports_available':True})); [s.close() for s in sockets]")
                remote_json(clients[0], script)
                stage = label + ":execute"
                install = REMOTE + "/install-off"
                attach = "export TILEXR_UDMA_ATTACH_EXISTING_RA=1; " if attach_probe else ""
                shell = ("export LD_LIBRARY_PATH=" + shlex.quote(install + "/lib") + ':"${LD_LIBRARY_PATH:-}"; '
                    + "export TILEXR_COMM_ID=" + shlex.quote(hosts[0] + ":" + str(port)) + "; "
                    + "export URMA_BENCH_DEVICE=0 URMA_BENCH_WARMUP=3 URMA_BENCH_REPEAT=5 URMA_BENCH_ALIGN_START=0; "
                    + attach + "exec " + shlex.join([install + "/bin/tilexr_urma_coalesce", REMOTE + "/plans/" + plan + ".json"]))
                mpi_run(clients, hosts, ["bash", "-c", shell], root, label, 180, emit=False)
                stage = label + ":validate_samples"
                text = saved_output(root, label)
                samples = [json.loads(s) for s in re.findall(r'URMA_BENCH_SAMPLE (\{[^\n]+\})', text)]
                totals = [json.loads(s) for s in re.findall(r'URMA_BENCH_TOTAL (\{[^\n]+\})', text)]
                configs = [json.loads(s) for s in re.findall(r'URMA_BENCH_CONFIG (\{[^\n]+\})', text)]
                assert len(samples) == 10 and len(totals) == 5 and len(configs) == 1
                assert {(s['rank'], s['iteration']) for s in samples} == {(r,i) for r in [0,1] for i in range(5)}
                expected = {'single':(13,13,1),'batch':(13,4,1),'coalesce':(4,4,1)}[submit]
                active = [s for s in samples if s['rows']]
                assert len(active) == 5
                assert all(s['rows']==13 and s['active_aiv']==1 and (s['wqes'],s['doorbells'],s['cqes'])==expected and s['bb']==s['wqes'] for s in active)
                assert all(not s['aligned'] for s in samples)
                assert all(t['cross_node_bytes']==13*(5280 if direction=='read' else 10240) for t in totals)
                assert configs[0]['profiles']==0 and configs[0]['aiv']==1 and configs[0]['ranks']==2
                case = {"case":label,"revision":REVISION,"status":"PASS","warmup":3,"verified_samples_per_rank":5,
                    "counts_WQE_doorbell_CQE":expected,"bb":expected[0],"active_aiv":1,
                    "rows_per_wqe":active[0]['rows_per_wqe'],"full_packet_fraction":active[0]['full_packet_fraction'],
                    "data_and_guard":"PASS via all-rank Verify/Agree before each published sample",
                    "timing_mode":"unaligned functional smoke; excluded from formal bandwidth"}
                cases.append(case)
                print(json.dumps(case))
                (root / (record_prefix + "-cases.json")).write_text(json.dumps(cases,indent=2))
        return 0
    except Exception as exc:
        text = saved_output(root, label) if label else ""
        excerpt = [line[:300] for line in text.splitlines() if re.search(r'error|failed|mismatch|exception|timeout',line,re.I)][:8]
        result = {"revision":REVISION,"first_failure_stage":stage,"error_type":type(exc).__name__,
                  "attach_existing_ra":attach_probe,"completed_cases":cases,"failure_excerpt":excerpt}
        (root / (record_prefix + "-failure.json")).write_text(json.dumps(result,ensure_ascii=False,indent=2))
        print(json.dumps(result,ensure_ascii=False))
        return 2
    finally:
        for c in clients: c.close()


if __name__ == "__main__":
    raise SystemExit(main())
