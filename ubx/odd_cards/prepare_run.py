"""Build the pinned odd-card worker on .83 and measure physical devices 1,3,...,15."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

config=json.loads(Path(__file__).with_name('config.json').read_text())
revision=config['revision']
root='/root/ubx-odd-forward-'+revision[:12]
work=Path(tempfile.mkdtemp(prefix='alltoall-',dir='.')).resolve()
log=work/'prepare.log'
ssh=['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10','root@90.90.93.83']


def checked(argv,timeout=180):
    with log.open('ab') as out:
        subprocess.run(argv,stdout=out,stderr=out,check=True,timeout=timeout)


repo=work/'TileXR'
checked(['git','init',str(repo)])
checked(['git','-C',str(repo),'remote','add','origin','https://github.com/LingquLab/TileXR.git'])
checked(['git','-c','http.sslVerify=false','-c','http.curloptResolve=github.com:443:140.82.112.3','-C',str(repo),'fetch','--depth=1','origin',revision])
assert subprocess.check_output(['git','-C',str(repo),'rev-parse','FETCH_HEAD^{commit}'],text=True).strip()==revision
archive=work/'source.tar.gz'
checked(['git','-C',str(repo),'archive','--format=tar.gz','-o',str(archive),revision,
         'experiments/intra_server_forward','dispatch/dispatch-release/cmake/AscendToolchain.cmake',
         'dispatch/dispatch-release/tests/hardware/control.h','dispatch/dispatch-release/tests/hardware/control_plane.py'])
checked(ssh+['mkdir','-p',root],30)
for path in (archive,Path(__file__).with_name('remote_odd.py'),Path(__file__).parent.parent/'alltoall_sweep/remote_cleanup.py'):
    checked(['scp','-o','BatchMode=yes',str(path),'root@90.90.93.83:'+root+'/'],120)
script=Path(__file__).with_name('remote_build_run.sh').read_text().encode()
p=subprocess.run(ssh+['bash','-s','--',root,revision],input=script,capture_output=True,timeout=1800)
(work/'stdout.log').write_bytes(p.stdout);(work/'stderr.log').write_bytes(p.stderr)
# JSON escapes any CR received through Windows OpenSSH; no raw nested prints.
print(json.dumps({'host':'90.90.93.83','root':root,'revision':revision,'exit':p.returncode,
                  'stdout':p.stdout.decode(errors='replace')[-52000:],
                  'stderr':p.stderr.decode(errors='replace')[-2500:],'green_evidence':str(work)}))
sys.exit(p.returncode)
