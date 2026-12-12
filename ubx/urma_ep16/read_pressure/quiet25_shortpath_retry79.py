"""Continue the same candidate after the saved Windows Git directory-creation failure, using a short task root."""
import argparse
import json
from pathlib import Path

import quiet25_nda27p5_reboot8_79 as runner


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    config=json.loads(parser.parse_args().args_file.read_text())
    assert config['host']=='root@90.90.93.79' and config['revision']==runner.REVISION
    base=Path.cwd();prior=base/(runner.TASK+'-git-retry2')/runner.TASK
    row=json.loads((base/'runs'/runner.TASK/'2'/'execution'/'stdout.log').read_text())
    assert row['revision']==runner.REVISION and row['phase']=='build'
    assert row['reboot_issued'] is False and row['test_launched'] is False
    log=(prior/'urma-ep16-stage-79-6f876d5f2202.log').read_text(errors='replace')
    assert 'fatal: cannot mkdir' in log
    assert not any((prior/name).exists() for name in
                   (runner.REQUEST+'.green.json','reboot.stdout.log','test.stdout.log'))
    assert not (base/'q25r8').exists(),'short-path attempt exists; inspect saved effects, never replay'
    return runner.main()


if __name__=='__main__':raise SystemExit(main())
