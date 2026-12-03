"""只读检查URMA固定候选MC2失败记录及0/1卡占用，不启动容器或重跑用例。"""
from docker_build_inspect import main
from docker_urma_prepare_build import URMA_CANDIDATE


if __name__ == "__main__":
    raise SystemExit(main(candidate=URMA_CANDIDATE, task_id="green-arcvexa-docker-urma-mc2-smoke", default_phase="smoke"))
