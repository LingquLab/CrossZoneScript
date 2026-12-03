"""在明确空闲的0/1卡启动固定候选容器，验证版本、MC2双卡正确性与清理。"""
import docker_green
from docker_mirror_candidate_refresh import MIRROR_CANDIDATE


if __name__ == "__main__":
    docker_green.CANDIDATE = MIRROR_CANDIDATE
    raise SystemExit(docker_green.main("smoke"))
