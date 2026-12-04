"""固定host启动器映射选定RDMA节点及hrn5 provider，验证枚举、打开及MC2。"""
from docker_urma_launcher_probe import main


if __name__ == '__main__':
    raise SystemExit(main(tooling='379942e479be956b79e2e309ab0db573f60315bf', variant='rdma-hrn5-probe'))
