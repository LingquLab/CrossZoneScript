"""memory通过后，仅在18按GID确认的uverbs7/5映射验证MC2；不查询hccn_tool。"""
from docker_urma_launcher_probe import main


if __name__ == '__main__':
    raise SystemExit(main(tooling='379942e479be956b79e2e309ab0db573f60315bf', variant='rdma-mapped18-probe'))
