"""只读检查strace任务保存状态、工具安装或跟踪错误，不重新安装或启动容器。"""
from docker_device_init_inspect import main


if __name__ == "__main__":
    main(variant="urma-strace-probe")
