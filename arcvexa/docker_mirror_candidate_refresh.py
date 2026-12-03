"""准备支持显式Miniconda镜像的固定候选，后端及基础镜像继续在绿区本地复用。"""
import docker_candidate_refresh as refresh

MIRROR_CANDIDATE = "7cf2a2cd6155b8e15876fe82d288e33f53dccd97"


if __name__ == "__main__":
    previous = refresh.NEW_CANDIDATE
    refresh.NEW_CANDIDATE = MIRROR_CANDIDATE
    raise SystemExit(refresh.main(previous_candidate=previous))
