"""只读检查libummu探针的provider加载及同进程设备初始化失败，不启动容器。"""
from docker_device_init_inspect import main


if __name__ == "__main__":
    main(variant="urma-ummu-probe")
