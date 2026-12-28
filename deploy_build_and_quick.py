import deploy_and_build
import run_64p_quick


def main() -> int:
    rc = deploy_and_build.main()
    if rc != 0:
        return rc
    return run_64p_quick.main()


if __name__ == "__main__":
    raise SystemExit(main())
