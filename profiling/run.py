"""Launch exact profiling scripts in the isolated diagnostic root, compact export."""
import argparse
import json
from pathlib import Path
import subprocess
from build_combine_host81 import find_ssh, HOST, REMOTE_ROOT


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text())
    assert set(args)<= {'mask'}
    mask=args.get('mask',14);assert mask in (14,15)
    pref=find_ssh(HOST)
    here=Path(__file__).resolve().parent
    for name in ('npu_profile_worker.py','profile_analysis.py','profile_common.py','remote_profile.py'):
        path=f'{REMOTE_ROOT}/profile-scripts/{name}'
        cmd=f'mkdir -p {REMOTE_ROOT}/profile-scripts && cat > {path}'
        result=subprocess.run([*pref,cmd],input=(here/name).read_text(),capture_output=True,text=True,timeout=60)
        assert result.returncode==0,'Profile script upload failed'
    result=subprocess.run([*pref,f'python3 {REMOTE_ROOT}/profile-scripts/remote_profile.py {mask}'],
                          capture_output=True,text=True,timeout=1550)
    Path(f'profile-mask{mask}.saved-stdout.txt').write_text(result.stdout)
    Path(f'profile-mask{mask}.saved-stderr.txt').write_text(result.stderr)
    assert result.returncode==0,'Profile run failed; inspect saved receipt before retry'
    report=json.loads(result.stdout)
    assert report['status']=='PASS'
    output=json.dumps(report,ensure_ascii=True,separators=(',',':'))
    assert len(output.encode())<3200
    print(output)

if __name__=='__main__':main()
