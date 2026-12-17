import argparse,json
from pathlib import Path
from control import Control
p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True)
args=json.loads(p.parse_args().args_file.read_text());assert args=={}
Control().deploy()
