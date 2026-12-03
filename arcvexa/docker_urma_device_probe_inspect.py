"""只读检查增加URMA字符设备的最小初始化诊断，不重复启动容器。"""
from docker_device_init_inspect import main


if __name__ == "__main__":
    main(variant="urma-device-probe")
