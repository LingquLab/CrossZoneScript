"""从已核验的本地基础镜像构建修正APT代理后的固定候选，不运行NPU。"""
import docker_green
from docker_candidate_refresh import NEW_CANDIDATE


if __name__ == "__main__":
    docker_green.CANDIDATE = NEW_CANDIDATE
    raise SystemExit(docker_green.main("build", base_image="arcvexa-base:ubuntu24.04-arm64-0441d7a15b4d"))
