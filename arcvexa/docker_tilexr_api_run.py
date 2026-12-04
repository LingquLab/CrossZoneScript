"""安装导入已成功且算子未启动后，复用停止的TileXR容器，仅运行API测试。"""
from docker_backend_api_probe import main


if __name__ == '__main__':
    raise SystemExit(main(backend='tilexr', run_built=True))
