"""Isolated profile wheel, pinned source, compact asserted build result."""
import contextlib
import io
import json
from pathlib import Path
import build_combine_host81 as build

capture=io.StringIO()
try:
    with contextlib.redirect_stdout(capture):build.main()
    Path('profile-build.saved-output.txt').write_text(capture.getvalue())
    result=json.loads(capture.getvalue().strip().splitlines()[-1])
    assert result['status']=='BUILD_AND_CPU_IMPORT_PASS', 'Inspect saved build receipt before retry'
    result['revision']=build.EXPECTED_SHA
    print(json.dumps(result,ensure_ascii=True,separators=(',',':')))
except Exception:
    Path('profile-build.saved-output.txt').write_text(capture.getvalue())
    raise
