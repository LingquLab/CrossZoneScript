# Copyright (c) 2026 TileXR Project.
"""Fetch the pinned candidate and invoke its isolated green build."""
import base64
import hashlib
import subprocess
import tempfile
from pathlib import Path

SESSION='04b8bc2f-2c41-4b7e-b8a4-16ea70621bfb'
REVISIONS = {'46979feb': '46979feb87abe2e412684bb86dc20ab5bb052ba5',
             'd4cab652': 'd4cab6525722271a53044f29a598b2a251525a98',
             '286ea416': '286ea4169367801ca3b77baa878cb066374a2a60'}


def source_request(candidate, revision, logs):
    with tempfile.TemporaryDirectory(prefix='combine-ht-source-') as temporary:
        def git(*argv):
            command = ['git', '-C', temporary, *argv]
            proc = subprocess.run(command, capture_output=True, timeout=180)
            if proc.returncode:
                (logs/'source-git.stderr').write_bytes(proc.stderr)
                raise RuntimeError('source_git_failed_see_green_log')
            return proc.stdout
        git('init', '-q')
        git('fetch', '--depth', '1', 'https://github.com/LingquLab/TileXR.git', revision)
        assert git('rev-parse', 'FETCH_HEAD').decode().strip() == revision
        tree = git('rev-parse', 'FETCH_HEAD^{tree}').decode().strip()
        archive = git('archive', '--format=tar.gz', revision)
    directory = Path(__file__).parent
    return {
        'candidate': candidate,
        'revision': revision,
        'tree': tree,
        'source_sha256': hashlib.sha256(archive).hexdigest(),
        'source': base64.b64encode(archive).decode(),
        'build_script': (directory/'build.sh').read_text(encoding='utf-8'),
    }
