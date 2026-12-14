"""四机修复完成后，以新 batch 运行 EP32 通路检查。"""
import concurrent.futures as cf
import json
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess as sp
import sys
import tarfile


def main(recovery='clock'):
    assert recovery in ('clock','cleanup','runtime')
    stage=Path('D:/1-code/261209_mega/sentinel32-compare')
    tag={'clock':'clock32-repair','cleanup':'cleanup32-repair','runtime':'runtime32-prepare'}[recovery]
    bundle=stage/(tag+'.tar')
    files={'clock':('node_build.py','node_repair.py','cleanup_image.py'),
           'cleanup':('node_finish_cleanup.py','cleanup_image.py'),
           'runtime':('node_prepare_runtime.py','cleanup_image.py','runtime_anchor.py')}[recovery]
    with tarfile.open(bundle,'w') as tar:
        for name in files:
            tar.add(Path(__file__).with_name(name),arcname=name)
    extract="import pathlib,sys,tarfile,shutil; root=pathlib.Path('/home/cyj/combine32-compare/recipe')\nwith tarfile.open(fileobj=sys.stdin.buffer,mode='r|') as tar:\n for member in tar:\n  assert member.isfile() and member.name in "+repr(files)+"\n  with tar.extractfile(member) as source,(root/member.name).open('wb') as dest: shutil.copyfileobj(source,dest)\n"
    opts=['-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','UpdateHostKeys=no','-o','ForwardAgent=no','-o','ConnectTimeout=8']
    ssh=shutil.which('ssh.exe') or shutil.which('ssh')
    base=[ssh,'-i','C:/Users/c00838614/.ssh/codex_tilexr_ep_demo_ed25519','-p','8120',*opts,'root@7.221.134.132']
    with bundle.open('rb') as stream:
        transfer=sp.run([*base,'cat > /home/cyj/combine32-compare/recipe/'+tag+'.tar'],stdin=stream,capture_output=True,timeout=60)
    assert transfer.returncode==0,'REPAIR_RELAY_TRANSFER_FAILED'
    entry={'clock':'node_repair.py','cleanup':'node_finish_cleanup.py','runtime':'node_prepare_runtime.py'}[recovery]
    command='python3 -c '+shlex.quote(extract)+' && python3 /home/cyj/combine32-compare/recipe/'+entry
    remote='import concurrent.futures as cf,json,pathlib,subprocess as sp\nopts='+repr(opts)+'\ncommand='+repr(command)+'\ntag='+repr(tag)+'\n'
    remote+='''def one(n):
 root=pathlib.Path('/home/cyj/combine32-compare')
 log=root/('node'+str(n)+'-'+tag+'.log')
 with (root/'recipe'/(tag+'.tar')).open('rb') as stream,log.open('wb') as output:
  result=sp.run(['ssh',*opts,'root@7.248.102.'+str(n),command],stdin=stream,stdout=output,stderr=sp.STDOUT,timeout=1380)
 lines=log.read_text(errors='replace').splitlines()
 selected=[line for line in lines if line.startswith(('{','CLOCK32_','CLEANUP_'))]
 return dict(node=n,exit_code=result.returncode,evidence=selected[-8:])
with cf.ThreadPoolExecutor(max_workers=4) as pool: rows=list(pool.map(one,[65,66,67,68]))
print(json.dumps(rows))
raise SystemExit(0 if all(row['exit_code']==0 for row in rows) else 1)
'''
    result=sp.run([*base,'python3 -c "import sys;exec(sys.stdin.read())"'],input=remote,capture_output=True,text=True,timeout=1420)
    (stage/(tag+'.log')).write_text(result.stdout+'\n'+result.stderr,encoding='utf-8')
    rows=json.JSONDecoder().raw_decode(result.stdout.lstrip())[0]
    for row in rows:
        print(json.dumps(row,separators=(',',':')),flush=True)
    if result.returncode:
        for row in rows:
            if row['exit_code']:
                print('NODE_REPAIR_FAILURE',row['node'],'; '.join(row.get('evidence',[])[-2:])[:600],file=sys.stderr)
        return result.returncode
    if recovery=='runtime':
        import matrix
        return matrix.main()
    batch='smoke02' if recovery=='clock' else 'smoke03'
    args=stage/(batch+'-args.json')
    args.write_text(json.dumps(dict(phase='smoke',batch=batch)),encoding='utf-8')
    sys.argv=[str(Path(__file__).with_name('suite.py')),'--args-file',str(args)]
    runpy.run_path(sys.argv[0],run_name='__main__')
    return 0


if __name__=='__main__':
    try:
        sys.exit(main())
    except Exception as error:
        print('GREEN_REPAIR_ERROR',type(error).__name__,str(error)[:180])
        sys.exit(1)
