import argparse,json,re
from pathlib import Path

def main():
    p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True)
    args=json.loads(p.parse_args().args_file.read_text(encoding='utf-8'))
    path=Path('urma-ep16-cleanup-184.green.log');row={'exists':path.is_file()}
    if path.is_file():
        lines=path.read_text(errors='replace').splitlines()
        row['bytes']=path.stat().st_size
        row['tail']=[re.sub(r'[\x00-\x1f\x7f]',' ',line)[-500:] for line in lines[-12:]]
    print(json.dumps(row,separators=(',',':')))

if __name__=='__main__':main()
