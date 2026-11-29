"""Read only compact errors/results from a named saved diagnostic; no remote action."""
import argparse
import json
import pathlib

from ssh_login import is_selected_green

parser = argparse.ArgumentParser()
parser.add_argument('--args-file', required=True)
args = json.loads(pathlib.Path(parser.parse_args().args_file).read_text())
name = args['name']
assert name in ('fault-source', 'fault-site', 'fault', 'metadata-sequence')
if not is_selected_green():
    print('{"selected":false}')
    raise SystemExit(0)
path = pathlib.Path('ep32-saved-3ca6e03-' + name + '.log') if name != 'metadata-sequence' else pathlib.Path('ep32-de0cc4543fce-metadata-sequence.log')
lines = path.read_text(errors='replace').splitlines()
prefixes = ('AssertionError:', 'RuntimeError:', 'OSError:', 'FileNotFoundError:', 'TimeoutError:', 'StopIteration', 'ValueError:', 'KeyError:', 'TypeError:')
errors = [line[:150] for line in lines if line.startswith(prefixes)]
result = {'name': name, 'errors': errors[-2:]}
output = json.dumps(result, separators=(',', ':'))
assert len(output.encode()) <= 400
print(output)
