"""Finish all CPU-only preparation, then deploy and run the requested aligned 50/50 case."""
import contextlib
from transport import WORK
import prepare
import run


def main():
    WORK.mkdir(parents=True,exist_ok=True)
    with (WORK/'offline-preparation-summary.jsonl').open('w',encoding='utf-8') as log:
        with contextlib.redirect_stdout(log):
            code=prepare.main()
    if code:return code
    return run.main()


if __name__=='__main__':raise SystemExit(main())
