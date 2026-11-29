"""Read the validation owner's saved failure lines; do not repeat a phase."""
import json
import pathlib

from ep32_run_bounded_phase import claim_owner


ownership = claim_owner('dispatch')
result = {'owns': ownership['owns']}
if ownership['owns']:
    errors = []
    for index in range(2):
        path = pathlib.Path('ep32-case-bs32-' + str(index) + '-ssh.log')
        if not path.exists():
            errors.append('SSH evidence absent')
            continue
        lines = path.read_text(errors='replace').splitlines()
        selected = [line for line in lines if line.startswith(('AssertionError:', 'RuntimeError:', 'OSError:'))]
        errors.append((selected[-1] if selected else 'No exception line')[:135])
    result['remote_errors'] = errors
output = json.dumps(result, separators=(',', ':'), ensure_ascii=True)
assert len(output.encode()) <= 400
print(output)
