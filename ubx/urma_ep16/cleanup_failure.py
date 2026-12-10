"""Read a bounded saved cleanup or SGE probe failure log without replaying work."""
import argparse,json,re
from pathlib import Path

def main():
    p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True)
    args=json.loads(p.parse_args().args_file.read_text(encoding='utf-8'))
    name=args.get('log','urma-ep16-cleanup-184.green.log')
    assert name in ('urma-ep16-cleanup-184.green.log','urma-ep16-sgl-probe.green.log')
    path=Path(name);row={'exists':path.is_file()}
    if path.is_file():
        lines=path.read_text(errors='replace').splitlines()
        row['bytes']=path.stat().st_size
        row['tail']=[re.sub(r'[\x00-\x1f\x7f]',' ',line)[-200:] for line in lines[-10:]]
    print(json.dumps(row,separators=(',',':')))

if __name__=='__main__':main()
