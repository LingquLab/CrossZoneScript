"""只读检查新增UMMU TID映射后的保存结果，不启动容器或设备任务。"""
from docker_urma_launcher_inspect import main


if __name__ == '__main__':
    main(tooling='2dd9a21a9fb441482ad7f4725d61bf9642d6c9b2', variant='urma-tid-probe')
