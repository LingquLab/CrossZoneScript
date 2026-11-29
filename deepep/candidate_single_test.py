"""Run one SilentEmotion Dispatch per rank, with no warmup or profiling."""
import concurrent.futures
import json
import pathlib
import shlex

from common import ARTIFACTS, BASE, HOSTS, SHA, emit, scp, ssh

RUN_NAME = "ubx_bs32_ep32_silentemotion_single_05"


def invoke(host, arguments, label, timeout):
    command = "source /usr/local/Ascend/cann-9.2.T101/set_env.sh >/dev/null 2>&1; exec /root/miniconda3/envs/py311_zyq/bin/python " + shlex.quote(BASE + "/ops/candidate_remote_single.py") + " " + arguments
    return ssh(host, "timeout " + str(timeout) + "s bash -c " + shlex.quote(command), label, timeout + 25)


def main():
    # Share the baseline's command, checks, sampling and termination handling.
    template = pathlib.Path(__file__).with_name("baseline_remote_test.py").read_text(encoding="utf-8")
    assert '"--do-cpu-sync", "0"' in template and '"--skip-perf-test", ' not in template
    assert "ubx_bs32_ep32_baseline_perf_03" in template
    code = template.replace("ubx_bs32_ep32_baseline_perf_03", RUN_NAME).replace("baseline-perf", "candidate-single")
    code = code.replace('"--dispatch-only", "--warmup", "10", "--num-iters", "100", "--perf-tail", "50",', '"--dispatch-only", "--skip-perf-test", "--warmup", "0", "--num-iters", "1", "--perf-tail", "0", "--trace-ops",')
    code = code.replace('"--skip-perf-test" not in command', '"--skip-perf-test" in command')
    code = code.replace('"performance_tested": False, "dispatch_calls_per_rank": 1', '"performance_tested": False')
    begin = code.index('        for case in results:\n')
    end = code.index('        report.update(world_size=32, cases=', begin)
    code = code[:begin] + code[end:]
    compile(code, "candidate_remote_single.py", "exec")
    ARTIFACTS.mkdir(exist_ok=True, parents=True)
    source = ARTIFACTS / "candidate_remote_single.py"
    source.write_text(code, encoding="utf-8")
    for host in HOSTS:
        suffix = host.rsplit(".", 1)[1]
        # Verify that the original venv still carries the candidate built earlier.
        audit = "import json,pathlib,deep_ep; p=pathlib.Path(deep_ep.__file__).parent; i=json.loads((p/'_build_info.json').read_text()); assert str(p).startswith(" + repr(BASE + "/.venv/") + "); assert i['source_sha256']=='6f6e821c0e5624fe9955c1163da5b9523a69fac5ba547c3b3b42742767376558'; print(json.dumps({'installed_source_sha256':i['source_sha256'],'package':str(p)}))"
        audit_command = "source /usr/local/Ascend/cann-9.2.T101/set_env.sh >/dev/null 2>&1; cd " + shlex.quote(BASE) + "; " + shlex.quote(BASE + "/.venv/bin/python") + " -c " + shlex.quote(audit)
        result = json.loads(ssh(host, "timeout 40s bash -c " + shlex.quote(audit_command), "candidate-package-audit-" + suffix, 60).strip())
        emit({"host": host, "revision": SHA, **result})
        scp(host, source, BASE + "/ops/candidate_remote_single.py", "candidate-single-script-" + suffix)
        ready = json.loads(invoke(host, "preflight", "candidate-single-preflight-" + suffix, 70).strip())
        assert ready["ready"] and ready["revision"] == SHA
        emit({"host": host, **ready})

    def launch(item):
        node, host = item
        result = json.loads(invoke(host, "test --node " + str(node), "candidate-single-test-" + str(node), 1010).strip())
        assert result["exit_code"] == 0 and result["revision"] == SHA and not result["performance_tested"]
        emit({"host": host, **result})
        return result

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(launch, enumerate(HOSTS)))
    emit({"candidate_passed": True, "revision": SHA, "hosts_completed": len(results), "world_size": 32, "B": 32, "dtype": "fp8", "do_cpu_sync": False, "tested_operations": ["dispatch"], "performance_tested": False, "dispatch_calls_per_rank": 1})


if __name__ == "__main__":
    main()
