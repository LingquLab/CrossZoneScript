"""先构建固定计时修订，通过后仅在 64 卡空闲时复测独立单批诊断。"""
from pod_paced_build import main as build
from pod_paced_prebuilt_run import main as run


def main():
    code = build()
    if code != 0:
        return code
    return run()


if __name__ == '__main__':
    raise SystemExit(main())
