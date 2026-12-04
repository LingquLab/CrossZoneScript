"""memory通过后，仅在63提供host八个RDMA端点供HCCL枚举，NPU只使用0/1验证MC2。"""
from docker_urma_launcher_probe import main


if __name__ == '__main__':
    raise SystemExit(main(tooling='379942e479be956b79e2e309ab0db573f60315bf', variant='rdma-enumerate63-probe'))
