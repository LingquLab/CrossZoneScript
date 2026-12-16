"""只读查找已有环境清单与16P SSH别名，并检查当前集群可用的双节点组合。"""
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess as sp

from preload_build import base


def inventories():
    roots=[Path('D:/1-code/261209_mega'),Path('C:/Users/c00838614/.codex')]
    candidates={Path('D:/1-code/env_list.json'),Path('C:/Users/c00838614/env_list.json')}
    rg=shutil.which('rg.exe') or shutil.which('rg')
    for root in roots:
        if not root.is_dir():continue
        if rg:
            result=sp.run([rg,'--files','--hidden','-g','*env_list*.json','-g','*clusters*.json',
                '-g','!**/.git/**','-g','!**/.state/**',str(root)],capture_output=True,text=True,timeout=40)
            assert result.returncode in (0,1), 'ENVIRONMENT_INVENTORY_SEARCH_FAILED'
            candidates.update(Path(line) for line in result.stdout.splitlines() if line.strip())
        else:
            for directory,subdirs,files in os.walk(root):
                relative=Path(directory).relative_to(root)
                subdirs[:]=[name for name in subdirs if name not in ('.git','.state','node_modules') and len(relative.parts)<5]
                candidates.update(Path(directory)/name for name in files if re.fullmatch('.*env_list.*\\.json',name))
    rows=[]
    for path in sorted(candidates):
        if not path.is_file() or path.stat().st_size>1024*1024:continue
        try:data=json.loads(path.read_text(encoding='utf-8-sig'))
        except (OSError,ValueError):continue
        if not isinstance(data,dict):continue
        environments=data.get('environments',data.get('targets'))
        if isinstance(environments,list):
            defaults=data.get('defaults',{})
            entries=[]
            for entry in environments[:48]:
                if not isinstance(entry,dict):continue
                item={key:entry[key] for key in ('name','host','ssh','user','port','devices') if key in entry}
                for key in ('user','port','devices'):
                    if key not in item and key in defaults:item[key]=defaults[key]
                entries.append(item)
            rows.append(dict(path=str(path),version=data.get('version'),environments=entries))
        elif isinstance(data.get('clusters'),dict):
            rows.append(dict(path=str(path),clusters=[dict(name=name,hosts=len(info.get('hosts',[])))
                for name,info in list(data['clusters'].items())[:24] if isinstance(info,dict)]))
    return rows


def aliases():
    path=Path('C:/Users/c00838614/.ssh/config')
    if not path.is_file():return []
    entries=[]
    current=None
    for line in path.read_text(encoding='utf-8',errors='replace').splitlines():
        fields=line.strip().split(None,1)
        if len(fields)!=2 or fields[0].startswith('#'):continue
        key,value=fields[0].lower(),fields[1].strip()
        if key=='host':
            current={'aliases':value.split()};entries.append(current)
        elif current is not None and key in ('hostname','user','port','proxyjump'):
            current[key]=value
    pattern=re.compile(r'(16p|ep16|pod|megamoe|ascend|npu|node|950|177\.31\.22)',re.I)
    return [row for row in entries if pattern.search(' '.join(row.get('aliases',[]))+' '+row.get('hostname',''))][:32]


def main():
    rows=inventories()
    print(json.dumps(dict(stage='EP16_INVENTORY',inventories=rows,ssh_aliases=aliases())),flush=True)
    remote='import json,sys\nsys.path.insert(0,"/home/cyj/combine32-compare/recipe")\nimport controller\n'
    remote+='rows,ready=controller.idle()\nprint(json.dumps(dict(stage="CURRENT_CLUSTER_OCCUPANCY",nodes=rows,all_idle=ready)))\n'
    result=sp.run([*base(),'python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())')],
        input=remote,capture_output=True,text=True,timeout=110)
    assert result.returncode==0, 'CURRENT_CLUSTER_STATUS_FAILED'
    statuses=[json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
    assert len(statuses)==1
    print(json.dumps(statuses[0],separators=(',',':')),flush=True)
    return 0


if __name__=='__main__':
    raise SystemExit(main())
