import whfast,whjetty as w,ast,time,json,statistics
from pathlib import Path
original=whfast.transform
def combine(*args):
    s=original(*args)
    start=s.index('def prepare(host):')
    end=s.index('    values',start)
    body=s[start:end]
    steps={n.targets[0].id:ast.get_source_segment(body,n.value) for n in ast.parse(body).body[0].body if isinstance(n,ast.Assign)}
    libs=ast.parse(steps['libs'],mode='eval').body
    assert libs.func.id=='on' and len(libs.args)==2
    setup="""import time
prep_start=time.monotonic()
def prepare(host):
    check=CHECK
    cmd=COMMAND
    query=QUERY
    merged="( "+check+" ) && ( "+cmd+" ) && ( "+query+" )"
    libs=on(host,merged)
    if libs.returncode or not any(line.startswith(sha+" ") for line in libs.stdout.splitlines()):
        raise RuntimeError("combined preparation failed")
""".replace('CHECK',steps['check']).replace('COMMAND',steps['cmd']).replace('QUERY',ast.unparse(libs.args[1]))
    s=s[:start]+setup+s[end:]
    at=s.index('args=[' ,start)
    return s[:at]+'print(json.dumps(dict(stage="prepared",elapsed=round(time.monotonic()-prep_start,3))),flush=True)\n'+s[at:]
whfast.transform=combine
def measure(folder):
    scores=whfast.run(w,folder,w.base,7)
    f=max(w.cache.glob('*.log'),key=lambda x:x.stat().st_mtime_ns)
    for line in f.read_text(errors='replace').splitlines():
        if line.startswith('{'):
            row=json.loads(line)
            if row.get('stage')=='prepared':print('setup_s',row['elapsed'])
    print(folder,'first',scores[0],'last4',statistics.median(scores[-4:]),flush=True)
    return scores
def main():
    code=Path(__file__).with_name('whorder.py').read_text()
    code=code[:code.index('    scores=')]
    code=code.replace('    env={}', '''    s=s.replace('incs=(-ILABEL ', 'incs=(-ILABEL -I/usr/local/Ascend/cann-9.2.2/aarch64-linux/pkg_inc/runtime/runtime ')
    env={}''')
    code=code.replace("        env['deploy'](label,src)", """        try:
            env['deploy'](label,src)
        except RuntimeError:
            import re
            for f in env['cache'].glob('failure*'):
                print(re.findall(r'(?:fatal )?error: [^\\n]{1,155}',f.read_text(errors='replace'))[:4],flush=True)
            raise""")
    code+='    return tag\n'
    ns={'__file__':__file__}
    exec(compile(code,'order','exec'),ns)
    print('batch',w.cache.name,flush=True)
    whfast.run(w,'host-2f9260aaFinal',w.base,7,True)
    tag=ns['main']()
    for folder in ['host-2f9260aaFinal',tag+'Interleave',tag+'FarFirst']:
        measure(folder)
if __name__=='__main__':main()
