"""Inspect installed official HCCL Test entry points and OPP metadata without executing tests."""
import json
import pathlib
import re

toolkit = pathlib.Path('/usr/local/Ascend/ascend-toolkit/latest')
root = toolkit / 'tools/hccl_test'
assert root.is_dir()
entries = [{'name': path.name, 'directory': path.is_dir()} for path in sorted(root.iterdir())]
files = []
snippets = []
for path in sorted(root.rglob('*')):
    relative = path.relative_to(root)
    if len(relative.parts) > 4 or not path.is_file():
        continue
    if path.name in ('Makefile', 'CMakeLists.txt', 'build.sh') or path.name.lower().startswith('readme') or 'all_reduce_test' in path.name:
        files.append({'path': relative.as_posix(), 'bytes': path.stat().st_size})
    if (path.name.lower().startswith('readme') or path.name in ('Makefile', 'build.sh')) and path.stat().st_size < 131072:
        for line_number, line in enumerate(path.read_text(errors='replace').splitlines(), 1):
            if len(snippets) < 8 and re.search(r'aiv_only|MPI_HOME|make\s|cmake\s|all_reduce_test.* -', line):
                snippets.append({'file': relative.as_posix(), 'line': line_number, 'text': line[:350]})
opp = toolkit / 'opp'
ccl_files = []
for path in opp.glob('built-in/op_impl/ai_core/tbe/op_tiling/*/lib/ccl_kernel.json'):
    ccl_files.append(str(path))
for path in opp.glob('built-in/op_impl/aicpu/*/config/ccl_kernel.json'):
    ccl_files.append(str(path))
print(json.dumps({'read_only': True, 'hccl_root': str(root.resolve()), 'entries': entries,
    'build_and_test_files': files[:80], 'selected_documentation': snippets,
    'opp_path': str(opp.resolve()), 'ccl_kernel_metadata': ccl_files,
    'device_work_launched': False}))
