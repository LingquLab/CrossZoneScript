"""Retry source preparation once after the saved Git transport failure, preserving the failed workspace."""
import argparse
import json
import os
from pathlib import Path
import sys

import quiet25_nda27p5_reboot8_79 as runner


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    arguments=parser.parse_args().args_file.resolve()
    config=json.loads(arguments.read_text())
    assert config['revision']==runner.REVISION and config['host']=='root@90.90.93.79'
    base=Path.cwd();prior=base/runner.TASK
    saved=base/'runs'/runner.TASK/'1'/'execution'/'stdout.log'
    row=json.loads(saved.read_text())
    assert row['revision']==runner.REVISION and row['phase']=='build'
    assert row['reboot_issued'] is False and row['test_launched'] is False
    log=(prior/'urma-ep16-stage-79-6f876d5f2202.log').read_text(errors='replace')
    assert 'curl 56 schannel' in log and "expected 'packfile'" in log
    assert not any((prior/name).exists() for name in
                   (runner.REQUEST+'.green.json','reboot.stdout.log','test.stdout.log'))
    fresh=base/(runner.TASK+'-git-retry2')
    assert not fresh.exists(),'retry already attempted; inspect saved effects'
    fresh.mkdir();os.chdir(fresh)
    sys.argv=[sys.argv[0],'--args-file',str(arguments)]
    return runner.main()


if __name__=='__main__':raise SystemExit(main())
