"""Read only the retained SSH-stage diagnostics; never connect or launch workloads."""
import argparse
import json
from pathlib import Path
import re


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    assert args=={'revision':'d595cca85ba84b5d059a04284f4d56f12d5d2946'}
    names=['urma-ep16-stage-79-d595cca85ba8.log',
           'operator-full-d595cca85ba8-stage-recovery-probe.green.log']
    result={'read_only':True,'device_run':False,'connection_attempted':False,'logs':[]}
    for name in names:
        path=Path(name);item={'name':name,'found':path.is_file()}
        if path.is_file():
            text=path.read_text(encoding='utf-8',errors='replace')
            phrases=['Permission denied','Connection refused','Connection timed out','No route to host',
                     'REMOTE HOST IDENTIFICATION','Host key verification failed','Could not resolve',
                     'Connection closed','Connection reset','kex_exchange','ssh:','Network is unreachable']
            hits=[s for s in text.splitlines() if any(p.lower() in s.lower() for p in phrases)]
            item['diagnostics']=[re.sub(r'[\x00-\x1f\x7f]',' ',s)[:260] for s in hits[-4:]]
            item['bytes']=path.stat().st_size
            if not hits:
                try:
                    data=json.loads(text)
                    item['server_state']={k:data.get(k) for k in ('root_exists','build_status','trial_directories')}
                except json.JSONDecodeError:item['unclassified']=True
        result['logs'].append(item)
    value=json.dumps(result,separators=(',',':'));assert len(value.encode())<4000
    print(value)


if __name__=='__main__':main()
