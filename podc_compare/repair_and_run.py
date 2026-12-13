"""Finish CPU-only cache correction and redeployment, then run the authorized matrix."""
import contextlib
from transport import WORK

def main():
 from repair_cache_identity import main as repair
 with (WORK/'cache-repair-deployment.log').open('w',encoding='utf-8') as log:
  with contextlib.redirect_stdout(log):code=repair()
 if code:return code
 from activate import main as activate
 return activate()

if __name__=='__main__':raise SystemExit(main())
