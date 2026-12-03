"""只读检查APT代理修正候选的首次构建失败，不重跑安装或构建。"""
from docker_build_inspect import main
from docker_candidate_refresh import NEW_CANDIDATE


if __name__ == "__main__":
    raise SystemExit(main(candidate=NEW_CANDIDATE, task_id="green-arcvexa-docker-apt-fixed-build"))
