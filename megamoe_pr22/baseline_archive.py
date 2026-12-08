"""核对归档中的 timer0 数据能否作为正式对照。"""
import json
from pathlib import Path

from analyze_archive import ARCHIVE
from common import HOSTS,ROOT,folder,options,remote


def main():
    assert options()=={}
    saved=folder('archive-timer0')
    code=Path(__file__).with_name('baseline_archive_remote.py').read_text(encoding='utf-8')
    report=remote(HOSTS[0],'ARCHIVE='+repr(ARCHIVE)+'\nROOT='+repr(ROOT)+'\n'+code,saved,360)
    report['saved_report']=str(saved/'result.json')
    (saved/'result.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    assert len(json.dumps(report).encode())<64000
    print(json.dumps(report))


if __name__=='__main__':main()
