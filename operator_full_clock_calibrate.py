"""Calibrate 16 local NPU clocks with the retained independent diagnostics runtime."""
import argparse
import json
from pathlib import Path
import shlex
import runpy

remote = runpy.run_path(str(Path(__file__).with_name("operator_full_run.py")))["remote"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True)
    args = json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    root = '/root/ubx-ep16-urma-'+args['revision'][:12]
    script = Path(__file__).with_name('operator_full_clock_calibrate_remote.py').read_bytes()
    command = ['python3', '-', root, args['trial'], args['clock_install'],json.dumps(args.get('nics',[]))]
    # Source CANN before importing the calibration helper or launching its processes.
    payload = ('set -eo pipefail\nsource '+shlex.quote(args['cann_env'])+'\n'+
               shlex.join(command)+" <<'CLOCK_CALIBRATION'\n").encode()+script+b'\nCLOCK_CALIBRATION\n'
    result = remote(args['host'], ['bash', '-s'], payload, timeout=260)
    Path('operator-full-clock-calibration.green.log').write_bytes(result.stdout+result.stderr)
    assert result.returncode == 0, 'clock calibration failed; log retained; full operator not launched'
    print(result.stdout.decode().strip(), flush=True)


if __name__ == '__main__':
    main()
