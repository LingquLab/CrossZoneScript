"""Read the saved node result from an exact task directory without launching workers."""
import json
import pathlib
import re
import sys

alias, launch_id = sys.argv[1:]
assert alias in ('ma-0', 'ma-1', 'ma-2') and re.fullmatch(r'pair-[0-9a-f]{16}', launch_id)
directory = pathlib.Path.home() / 'work/tilexr_moonep_validation/ma-0' / '24db130f6d8e22595d6a71eb0455e1943e793be0' / launch_id
result = directory / alias / 'result.json'
print(json.dumps({'read_only': True, 'result': json.loads(result.read_text()) if result.exists() else None}))
