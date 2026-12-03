"""只读检查固定候选容器MC2验证失败、rank记录和明确选择的0/1卡占用。"""
from docker_build_inspect import main
from docker_mirror_candidate_refresh import MIRROR_CANDIDATE


if __name__ == "__main__":
    raise SystemExit(main(candidate=MIRROR_CANDIDATE, task_id="green-arcvexa-docker-mirror-mc2-smoke", default_phase="smoke"))
