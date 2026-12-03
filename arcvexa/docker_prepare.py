"""准备固定提交的隔离源码和真实Git对象，并安装宿主机Docker依赖。"""
from docker_green import main

if __name__ == "__main__":
    raise SystemExit(main("prepare"))
