"""Run each prepared BS once, stopping on the first failure."""
import run_group


if __name__ == '__main__':
    for bs in (32, 64, 128):
        code = run_group.main(bs)
        if code:
            raise SystemExit(code)
