"""Read only the two saved analyzer failures; never rerun a command."""
import json
import pathlib
import re
from ssh_login import is_selected_green

if not is_selected_green():
    print('{"selected":false}')
    raise SystemExit(0)
errors = []
for index in range(2):
    path = pathlib.Path('ep32-phase-statistics-host'+str(index)+'.log')
    if not path.exists():
        errors.append({'host': index, 'exists': False})
        continue
    lines = path.read_text(errors='replace').splitlines()
    exceptions = [line for line in lines if line.startswith(
        ('AssertionError', 'KeyError:', 'FileNotFoundError:', 'ValueError:', 'TypeError:'))]
    sites = [line.strip() for line in lines if re.match(r'\s*File "<stdin>", line \d+', line)]
    errors.append({'host': index, 'error': exceptions[-1][:140] if exceptions else 'no exception',
                   'site': sites[-1][:70] if sites else ''})
output = json.dumps({'analyzer_errors': errors}, separators=(',', ':'))
assert len(output.encode()) <= 500
print(output)
