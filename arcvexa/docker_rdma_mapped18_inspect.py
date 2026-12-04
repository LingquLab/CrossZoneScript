"""只读读取18端点映射修正后的MC2结果，不重复测试。"""
from docker_urma_launcher_inspect import main


if __name__ == '__main__':
    main(tooling='379942e479be956b79e2e309ab0db573f60315bf', variant='rdma-mapped18-probe')
