"""只读检查绿区两台Docker/NPU宿主机；不安装、不构建或启动容器。"""
from docker_green import main

if __name__ == "__main__":
    raise SystemExit(main("preflight"))
