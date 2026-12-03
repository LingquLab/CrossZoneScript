"""准备固定候选并使用已验证的Miniconda地址构建两台NPU镜像；任一前置失败即停止。"""
import contextlib
import io
import json
from pathlib import Path

import docker_candidate_refresh as refresh
import docker_green
from docker_mirror_candidate_refresh import MIRROR_CANDIDATE


def main(candidate=MIRROR_CANDIDATE, previous_candidate=None):
    parser = docker_green.Parser(description=__doc__)
    parser.add_argument("--args-file", type=Path, help="Bridge参数JSON，仅接受空对象；不运行NPU用例")
    args = parser.parse_args()
    if args.args_file:
        assert json.loads(args.args_file.read_text(encoding="utf-8")) == {}
    report = dict(status="failed", phase="prepare_build", candidate=candidate, npu_tests_run=False, steps=[])
    stage = "refresh_fixed_sources"
    try:
        previous = previous_candidate or refresh.NEW_CANDIDATE
        refresh.NEW_CANDIDATE = candidate
        with contextlib.redirect_stdout(io.StringIO()) as output:
            code = refresh.main(previous_candidate=previous)
        report["steps"].append(json.loads(output.getvalue()))
        if code == 0:
            stage = "build_with_verified_miniconda_url"
            docker_green.CANDIDATE = candidate
            with contextlib.redirect_stdout(io.StringIO()) as output:
                code = docker_green.main("build", base_image="arcvexa-base:ubuntu24.04-arm64-0441d7a15b4d",
                    miniconda_url="https://mirrors.tuna.tsinghua.edu.cn/anaconda/miniconda/Miniconda3-latest-Linux-aarch64.sh")
            report["steps"].append(json.loads(output.getvalue()))
            if code == 0:
                report["status"] = "passed"
        if report["status"] != "passed":
            report["failed_stage"] = stage
    except Exception as error:
        report.update(failed_stage=stage, error_type=type(error).__name__, partial_work_preserved=True)
    (Path.cwd() / "green-docker-mirror-prepare-build-results.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=True))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
