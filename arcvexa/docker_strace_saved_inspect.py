"""仅在绿区Windows读取已保存的strace任务结果和检查器异常，不连接服务器。"""
import json
from pathlib import Path
import re

from docker_green import HOSTS, Parser
from docker_urma_prepare_build import URMA_CANDIDATE


def main():
    parser = Parser(description=__doc__)
    parser.add_argument("--args-file", type=Path, help="Bridge参数JSON，仅接受空对象")
    args = parser.parse_args()
    if args.args_file:
        assert json.loads(args.args_file.read_text(encoding="utf-8")) == {}
    base = Path.cwd()
    execution = base / "runs/green-arcvexa-docker-urma-strace-probe/1/execution"
    receipt = json.loads((execution / "execution.json").read_text(encoding="utf-8"))
    assert receipt["status"] == "EXITED" and receipt["exit_code"] == 1
    probe = json.loads((execution / "stdout.log").read_text(encoding="utf-8"))
    assert probe["candidate"] == URMA_CANDIDATE and probe["phase"] == "urma_strace_probe"
    keys = ("host", "ssh_exit_code", "status", "phase", "candidate", "failed_stage", "error_type", "exit_code",
            "npu_tests_run", "image_id", "devices_passed", "added_library", "owned_container_stopped",
            "pre_test_occupancy", "post_test_occupancy", "diagnostic_tooling_installed_in_container", "logs",
            "diagnostic_complete", "device_init_exit_code", "trace_file", "trace_bytes", "syscall_evidence")
    hosts = [{key: item[key] for key in keys if key in item} for item in probe["hosts"]]
    exceptions = []
    for host in HOSTS:
        path = base / ("green-docker-device-init-inspect-" + host + ".log")
        if path.is_file():
            with path.open("rb") as stream:
                stream.seek(max(0, path.stat().st_size - 8192))
                lines = stream.read().decode("utf-8", errors="replace").splitlines()
            selected = lines[-6:]
            sanitized = [re.sub(r"https?://[^\s'\"<>]+", "<url>", line)[:400] for line in selected]
            exceptions.append(dict(host=host, inspector_exception_excerpt=sanitized))
    print(json.dumps(dict(inspection_complete=True, read_only=True, remote_connection_started=False,
                          candidate=URMA_CANDIDATE, saved_probe_hosts=hosts, inspector_errors=exceptions), ensure_ascii=True))


if __name__ == "__main__":
    main()
