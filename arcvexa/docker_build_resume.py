"""保留首次registry失败，以已校验导入的本地arm64基础镜像恢复固定候选构建。"""
from docker_green import main

if __name__ == "__main__":
    raise SystemExit(main("build_resume"))
