"""核对已保存的参数解析失败，再运行一次只读Docker预检查。"""
from docker_green import main

if __name__ == '__main__':
    raise SystemExit(main('preflight', verify_previous=True))
