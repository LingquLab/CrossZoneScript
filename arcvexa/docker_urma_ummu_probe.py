"""保留同一镜像和URMA设备映射，只补libummu验证provider及0/1卡初始化。"""
from docker_urma_device_probe import main


if __name__ == "__main__":
    raise SystemExit(main(variant="urma-ummu-probe"))
