"""只读读取复用已构建TileXR容器的API测试结果。"""
from docker_backend_api_inspect import main


if __name__=='__main__':
    main(backend='tilexr', run_built=True)
