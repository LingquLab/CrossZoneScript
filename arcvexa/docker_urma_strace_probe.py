"""在独立容器跟踪本次设备0初始化；PASS表示采集和清理通过，设备初始化结果单独列出。"""
from docker_urma_device_probe import main


if __name__ == "__main__":
    raise SystemExit(main(variant="urma-strace-probe"))
