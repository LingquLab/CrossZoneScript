"""在绿区两台宿主机并发构建固定提交的NPU镜像。"""
from docker_green import main

if __name__ == "__main__":
    raise SystemExit(main("build"))
