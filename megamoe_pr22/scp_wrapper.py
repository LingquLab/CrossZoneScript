#!/usr/bin/env python3
"""从 worker 容器安全收集原 runner 请求的结果目录。"""
from pathlib import Path, PurePosixPath
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile

args = sys.argv[1:]
options, operands = [], []
i = 0
while i < len(args):
    if args[i] == '-r':
        i += 1
    elif args[i] in ('-o', '-i', '-P', '-F'):
        option = '-p' if args[i] == '-P' else args[i]
        options += [option, args[i + 1]]
        i += 2
    elif args[i].startswith('-'):
        sys.exit('unsupported_worker_scp_option')
    else:
        operands.append(args[i])
        i += 1
if len(operands) != 2 or ':' not in operands[0]:
    sys.exit('unsupported_worker_scp_operands')
host, source = operands[0].split(':', 1)
root = '/home/c00996840/ai/DeepGEMM-Ascend-public/.megamoe-runs/'
if not source.startswith(root) or '..' in PurePosixPath(source).parts:
    sys.exit('worker_scp_source_outside_run_directory')
destination = Path(operands[1])
if destination.exists():
    sys.exit('worker_scp_destination_already_exists')
ssh = str(Path(__file__).with_name('ssh'))
command = shlex.join(['bash', '-lc', shlex.join(['tar', '-czf', '-', '-C', source, '.'])])
with tempfile.TemporaryFile(dir=destination.parent) as incoming:
    subprocess.run([ssh, *options, host, command], stdout=incoming, check=True, timeout=300)
    incoming.seek(0)
    destination.mkdir()
    with tarfile.open(fileobj=incoming, mode='r:gz') as archive:
        for member in archive:
            relative = PurePosixPath(member.name)
            if relative.is_absolute() or '..' in relative.parts or not (member.isdir() or member.isfile()):
                sys.exit('unsafe_worker_archive_member')
            target = destination.joinpath(*relative.parts)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.extractfile(member) as source_file, target.open('xb') as output:
                    shutil.copyfileobj(source_file, output)
