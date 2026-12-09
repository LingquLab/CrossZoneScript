"""Read the last saved diagnostic-reader error on green without SSH or replay."""
import argparse,json,re
from pathlib import Path

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file');p.parse_args()
 file=Path('urma-ep16-failure-evidence.green.log')
 assert file.is_file(),'saved evidence-reader log not found'
 lines=file.read_text(errors='replace').splitlines()
 selected=[line for line in lines if re.search(r'Traceback|File |Error|Exception|assert|returncode|json.loads|row=',line)]
 bounded=[re.sub(r'[\x00-\x1f\x7f]',' ',line.strip())[:240] for line in selected[-10:]]
 print(json.dumps({'saved_reader_error':True,'bytes':file.stat().st_size,'error_lines':bounded},separators=(',',':')))
if __name__=='__main__':main()
