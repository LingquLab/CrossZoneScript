"""只在明确空闲的0/1卡验证固定NPU容器的MC2最小正确性。"""
from docker_green import main

if __name__ == "__main__":
    raise SystemExit(main("smoke"))
