"""执行归档针对性诊断，不启动设备工作负载。"""
import json
from pathlib import Path

from analyze_archive import ARCHIVE
from common import HOSTS, ROOT, folder, options, remote


def main():
    assert options() == {}
    saved=folder('archive-deep-dive')
    code=Path(__file__).with_name('archive_deep_dive_remote.py').read_text(encoding='utf-8')
    report=remote(HOSTS[0],'ARCHIVE='+repr(ARCHIVE)+'\nROOT='+repr(ROOT)+'\n'+code,saved,300)
    report['saved_report']=str(saved/'result.json')
    (saved/'result.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    assert len(json.dumps(report).encode())<64000
    print(json.dumps(report))


if __name__=='__main__': main()
