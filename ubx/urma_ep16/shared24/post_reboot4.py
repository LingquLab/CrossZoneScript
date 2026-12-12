"""Run one isolated Shared24 batch after the explicitly confirmed fourth server79 reboot."""
import argparse
import ast
import json
from pathlib import Path
import subprocess
import sys

REVISION='a0d48abe47dfba53aef0ada4269cbfc5d060629e'
BOOT='aeb03f92-df16-4cd6-acde-a7d306799b2c'
TASK='ep16-urma3sge-bs512-server79-shared24-post-reboot4'


def prepare(entry,remote):
    replacements=(
        ("TASK='ep16-urma3sge-bs512-server79-shared24'",'TASK='+repr(TASK)),
        ('bs512-full-nda32p5-urma-shared24-1','bs512-full-nda32p5-urma-shared24-post-reboot4-1'),
        ("assert config.get('post_reboot') is False","assert config.get('post_reboot') is True and config['expected_boot_id']=="+repr(BOOT)),
        ("'test_passed','boot_id','phase'","'test_passed','boot_id','post_reboot','phase'"),
    )
    for old,new in replacements:
        assert entry.count(old)==1,'entry source changed: '+old
        entry=entry.replace(old,new)
    old='bs512-urma-nda32p5-shared24-1'
    assert entry.count(old)==3
    entry=entry.replace(old,'bs512-urma-nda32p5-shared24-post-reboot4-1')
    old="if diagnostic:label='bs512-full-nda32p5-urma-shared24-1'"
    assert remote.count(old)==1
    remote=remote.replace(old,"if diagnostic:label='bs512-full-nda32p5-urma-shared24-post-reboot4-1'")
    ast.parse(entry);ast.parse(remote)
    return entry,remote


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    config=json.loads(parser.parse_args().args_file.read_text())
    assert config['host']=='root@90.90.93.79' and config['revision']==REVISION
    assert config['post_reboot'] is True and config['expected_boot_id']==BOOT
    assert (config['bs'],config['rdma_percent'],config['attempt'])==(512,32.5,1)
    here=Path(__file__).resolve().parent
    entry,remote=prepare((here/'run79.py').read_text(),(here/'remote.py').read_text())
    work=Path.cwd()/'ep16-server79-shared24-post-reboot4-1'
    assert not work.exists(),'this batch has already been attempted; inspect saved effects rather than replay'
    work.mkdir()
    for name,text in (('run79.py',entry),('remote.py',remote),('stage.py',(here/'stage.py').read_text()),('build.sh',(here/'build.sh').read_text())):
        (work/name).write_text(text,encoding='utf-8')
    arguments=work/'args.json';arguments.write_text(json.dumps(config))
    result=subprocess.run([sys.executable,str(work/'run79.py'),'--args-file',str(arguments)],
        cwd=work,capture_output=True,timeout=1200)
    (work/'entry.stdout.log').write_bytes(result.stdout);(work/'entry.stderr.log').write_bytes(result.stderr)
    assert len(result.stdout)<9000,'result exceeds compact output budget'
    if result.stdout:
        row=json.loads(result.stdout);assert row['revision']==REVISION
        output=json.dumps(row,separators=(',',':'),ensure_ascii=True)
        assert len(output.encode())<9000
        print(output)
    else:
        print(json.dumps(dict(host=config['host'],revision=REVISION,test_passed=False,phase='entry',
            exit_code=result.returncode,saved_only=False,stop_after_failure=True,
            error=result.stderr.decode(errors='replace')[-700:]),separators=(',',':')))
    return result.returncode


if __name__=='__main__':raise SystemExit(main())
