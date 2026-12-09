"""Build one fixed EP16 candidate, then run the same candidate only after build success.

The existing stage and runner retain detailed green logs and enforce revision,
occupancy, output, and trace checks; this entry sequences their execution.
"""
import argparse,json,subprocess,sys
from pathlib import Path


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--args-file',type=Path,required=True)
    args_file=parser.parse_args().args_file.resolve()
    args=json.loads(args_file.read_text(encoding='utf-8'))
    results={}
    for phase,entry,timeout in (('build','stage.py',1800),('test','run.py',900)):
        result=subprocess.run([sys.executable,str(Path(__file__).with_name(entry)),
            '--args-file',str(args_file)],capture_output=True,timeout=timeout)
        log=Path(f'urma-ep16-build-and-run-{args["revision"][:12]}-{phase}.green.log')
        log.write_bytes(result.stdout+result.stderr)
        if result.returncode:
            raise RuntimeError(f'{phase} failed; evidence retained in {log}')
        row=json.loads(result.stdout)
        assert row['revision']==args['revision']
        assert row['built'] if phase=='build' else row['passed']
        results[phase]=row
    print(json.dumps(results,separators=(',',':')))


if __name__=='__main__':
    main()
