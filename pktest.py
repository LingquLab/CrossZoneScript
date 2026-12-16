from pathlib import Path
import json,time,sys,subprocess,tempfile
here=Path(__file__).resolve().parent
root=Path.cwd()/'pktf2-templates'
def prepare(dst):
    for name in ['k2device','k2h02','k2final','k2socket','whfast','whjetty','whresume','whcombined','whfan','whorder','whmatrix']:
        s=(here/(name+'.py')).read_text(encoding='utf8')
        s=s.replace('whcl5','pktf2').replace('[7,2,8,1]','[6,1,5,4]')
        if name=='whmatrix':
            a=s.index('    results=')
            b=s.index("    j=job('archive-perf'",a)
            s=s[:a]+'''    (r.parent/'reference.txt').write_text(tag+'Final')
    from whcombined import measure
    for label in ('tilexr/install-off',tag+'Final'):
        measure(label)
'''+s[b:]
            s=s[:s.index("if __name__==")]+"if __name__=='__main__':main()\n"
        if name=='whfast':
            s=s.replace("w.cache.name+'-'+folder+", "w.cache.name+'-'+folder.replace('/','_')+")
        if name=='whorder':
            s=s[:s.index('    receipt=')]+s[s.index('    s=Path(__file__)'):]
            s=s.replace("env['build']='/home/ma-user/work/tilexr-opt/pktf2/host-cache-55c9329a'", """if b'volume_ok' in env['call'](0,'if test -w /home/ma-user/work; then echo volume_ok; fi'):
        env['build']='/home/ma-user/work/tilexr-opt/pktf2/host-cache-55c9329a'""")
        compile(s,name,'exec')
        (dst/(name+'.py')).write_text(s,encoding='utf8')
def main():
    receipt=Path.cwd()/'runs/pktf2-stage/3/execution/execution.json'
    for _ in range(240):
        if receipt.exists() and json.loads(receipt.read_text(encoding='utf-8-sig')).get('status')=='EXITED':break
        time.sleep(5)
    else:raise SystemExit('staging pending')
    if not (root/'stage.log').exists():raise SystemExit('staging incomplete')
    with tempfile.TemporaryDirectory() as tmp:
        dst=Path(tmp)
        prepare(dst)
        subprocess.run([sys.executable,'-u','-X','utf8',str(dst/'whmatrix.py')],check=True,timeout=3400)
        ref=(root/'reference.txt').read_text()
        for f in dst.glob('wh*.py'):
            f.write_text(f.read_text(encoding='utf8').replace('host-2f9260aaFinal',ref),encoding='utf8')
        subprocess.run([sys.executable,'-u','-X','utf8',str(dst/'whfan.py')],check=True,timeout=1600)
if __name__=='__main__':main()
