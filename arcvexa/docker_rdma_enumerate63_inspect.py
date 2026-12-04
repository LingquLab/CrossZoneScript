"""只读检查63的RDMA枚举MC2验证结果，不重复运行。"""
from docker_urma_launcher_inspect import main


if __name__ == '__main__':
    main(tooling='379942e479be956b79e2e309ab0db573f60315bf', variant='rdma-enumerate63-probe')
