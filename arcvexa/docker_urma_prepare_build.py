"""准备并构建支持显式URMA库映射的固定候选；复用绿区后端及基础镜像，不运行NPU。"""
from docker_mirror_candidate_refresh import MIRROR_CANDIDATE
from docker_mirror_prepare_build import main

URMA_CANDIDATE = "8b395cbbbc3ac57cb6d6cd8ab869338238e3efaa"


if __name__ == "__main__":
    raise SystemExit(main(candidate=URMA_CANDIDATE, previous_candidate=MIRROR_CANDIDATE))
