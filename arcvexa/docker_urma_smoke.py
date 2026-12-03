"""显式映射URMA核心库，在明确空闲的0/1卡验证固定候选容器MC2及资源清理。"""
import docker_green
from docker_urma_prepare_build import URMA_CANDIDATE


if __name__ == "__main__":
    docker_green.CANDIDATE = URMA_CANDIDATE
    raise SystemExit(docker_green.main("smoke", urma_lib_dir="/usr/lib64"))
