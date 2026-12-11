"""Inspect only known CANN headers and libruntime exports."""
import json
from pathlib import Path
import subprocess

root=Path('/usr/local/Ascend/cann-9.3.0')
symbol='rtGetTaskIdAndStreamID'
roots=[root/'include',root/'pkg_inc',root/'x86_64-linux/include',root/'x86_64-linux/pkg_inc',
       root/'aarch64-linux/include',root/'aarch64-linux/pkg_inc']
seen=set();hits=[];scanned=0
for directory in roots:
    if not directory.is_dir():continue
    for header in directory.rglob('*.h'):
        resolved=header.resolve()
        if resolved in seen:continue
        seen.add(resolved);scanned+=1
        assert scanned<=10000,'header scan limit exceeded'
        if header.stat().st_size>1024*1024:continue
        lines=header.read_text(errors='replace').splitlines()
        for index,line in enumerate(lines):
            if symbol in line:
                hits.append({'path':str(header),'line':index+1,'declaration':lines[index:index+3]})
                assert len(hits)<=8,'ambiguous API matches; inspect saved output'
libraries=[];seen_libs=set()
for name in ('lib64/libruntime.so','x86_64-linux/lib64/libruntime.so','aarch64-linux/lib64/libruntime.so'):
    library=root/name
    if not library.exists() or library.resolve() in seen_libs:continue
    seen_libs.add(library.resolve())
    result=subprocess.run(['nm','-D','--defined-only',str(library)],capture_output=True,text=True,timeout=20)
    assert result.returncode==0,'runtime export inspection failed'
    libraries.append({'path':str(library),'matching_exports':[line.split()[-1] for line in result.stdout.splitlines() if symbol in line]})
print(json.dumps({'host':'root@90.90.93.184','symbol':symbol,'headers_scanned':scanned,'header_matches':hits,
                  'libraries':libraries,'npu_work_launched':False},separators=(',',':')))
