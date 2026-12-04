"""保留原镜像与provider挂载，仅增加UMMU TID设备映射验证初始化及MC2。"""
from docker_urma_launcher_probe import main


if __name__ == "__main__":
    raise SystemExit(main(tooling="2dd9a21a9fb441482ad7f4725d61bf9642d6c9b2", variant="urma-tid-probe"))
