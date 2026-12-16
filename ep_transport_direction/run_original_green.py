import os
from pathlib import Path
import runpy
os.environ['EP_DIRECTION_PAIR']='original'
runpy.run_path(str(Path(__file__).parent/'run_pair.py'),run_name='__main__')
