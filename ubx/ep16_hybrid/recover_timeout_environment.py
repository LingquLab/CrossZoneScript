"""Read only the prior metadata query's saved green logs; make no SSH requests."""
import argparse
import hashlib
import json
from pathlib import Path
import re

SESSION='85a94db2-3a94-40ae-9a34-715a35632a19'
TASK='ep16-rdma-timeout-driver-parameters'


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    parser.parse_args()
    cwd=Path.cwd().resolve()
    roots=[path for path in (cwd,*cwd.parents) if path.name==SESSION and (path/'runs').is_dir()]
    assert len(roots)==1,'cannot identify the bound session directory'
    root=roots[0];rows=[]
    for suffix in ('184','84','188'):
        name='ep16-timeout-environment-'+suffix+'.green.log'
        candidates=[root/'runs'/TASK/'1/execution'/name,root/name]
        candidates=[path for path in candidates if path.is_file()]
        row={'host':'root@90.90.93.'+suffix,'saved_log_found':bool(candidates)}
        if not candidates:rows.append(row);continue
        path=max(candidates,key=lambda item:item.stat().st_mtime)
        assert path.stat().st_size<256*1024
        text=path.read_text(encoding='utf-8',errors='replace')
        row['log_sha256']=hashlib.sha256(path.read_bytes()).hexdigest()
        try:data=json.loads(text)
        except ValueError:
            row['metadata_available']=False
            row['ssh_errors']=[re.sub(r'[\x00-\x1f\x7f]',' ',line)[:240]
                               for line in text.splitlines() if re.search('ssh:|timed out|Connection',line,re.I)][-2:]
        else:
            row.update(metadata_available=True,hostname=data['hostname'],driver_version=data['driver_version'],
                       nics=data['nics'],provider_configs=data['provider_configs'])
            modules=data['modules'];row['module_names']=[module['module'] for module in modules]
            row['modules']=[]
            for module in modules:
                if not (module['parameters'] or module['parameter_descriptions']):continue
                row['modules'].append({'module':module['module'],'version':module['version'],
                    'parameter_count':len(module['parameters']),'parameters':dict(list(module['parameters'].items())[:16]),
                    'unreadable':module['unreadable'],'descriptions':module['parameter_descriptions'][:4]})
        rows.append(row)
    result={'saved_only':True,'ssh_requests_made':0,'hosts':rows}
    output=json.dumps(result,separators=(',',':'));assert len(output.encode())<24000
    print(output)


if __name__=='__main__':main()
