"""Read prior failure, then launch only a new-comm route scan with explicit W2."""
import subprocess,sys
from pathlib import Path
subprocess.run([sys.executable,str(Path(__file__).parent/'read_first_error.py'),*sys.argv[1:]],check=True)
subprocess.run([sys.executable,str(Path(__file__).parent/'measure.py'),*sys.argv[1:]],check=True)
