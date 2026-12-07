"""Complete the requested 4608-byte cases, retaining each result before the next launch."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

REVISION = '7d20bf727829e73b83259c96dd952435121b5a45'
COUNTS = (8, 16, 32, 64, 128, 256, 512)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    supplied = json.loads(parser.parse_args().args_file.read_bytes())
    # attempt 从 10 开始，与已有三次 MEM 测试目录分开；恢复阶段只下载已有结果。
    attempt_base = int(supplied.get('attempt_base', 10))
    assert attempt_base >= 10
    destination = Path(r'D:\ChenBohao\09-Tackle\01-BUX-disp-comb\result-trace\urma-bandwidth')/'mesh16-7d20bf7'
    destination.mkdir(parents=True, exist_ok=True)
    receipt_path = destination/f'packet4608-suite-{attempt_base}-receipt.json'
    assert not receipt_path.exists(), 'prior suite receipt exists; inspect before repeating tests'
    rows = []
    if 'resume_from_attempt_base' in supplied:
        prior = destination/f"packet4608-suite-{int(supplied['resume_from_attempt_base'])}-receipt.json"
        saved = json.loads(prior.read_bytes())
        assert saved['revision'] == REVISION and saved['token_bytes'] == 4608
        rows = saved['results']
        # 已完成数据只校验本地 trace 哈希，不重复发包。
        for row in rows:
            trace = Path(row['local_trace_directory'])/f"{row['path']}-tokens{row['tokens']}.last.trace.json"
            assert row['trace_verified'] and hashlib.sha256(trace.read_bytes()).hexdigest() == row['trace_sha256']
        receipt_path.write_text(json.dumps(saved,indent=2)+'\n',encoding='utf-8')
    jobs = [dict(backend='mem',mode='within_4p',tokens=[8],attempt=1,recover=True),
            dict(backend='mem',mode='within_4p',tokens=[16,32],attempt=2,recover=True),
            dict(backend='mem',mode='within_4p',tokens=[64],attempt=3,recover=True)]
    for backend,mode,counts in (
        ('mem','within_4p',(128,256,512)),
        ('mem','same_zone_across_4p',COUNTS),
        ('urma','within_4p',COUNTS),
        ('urma','same_zone_across_4p',COUNTS),
    ):
        for index,tokens in enumerate(counts):
            jobs.append(dict(backend=backend,mode=mode,tokens=[tokens],attempt=attempt_base+index))
    for job in jobs:
        completed = {(r['backend'],r['path'],r['tokens']) for r in rows}
        if all((job['backend'],job['mode'],t) in completed for t in job['tokens']):
            continue
        first_attempt = job['attempt']
        for retry in range(3):
            current = dict(job,attempt=first_attempt+retry*100)
            label = f"{current['backend']}-{current['mode']}-{current['tokens'][0]}-{current['attempt']}"
            config = destination/f'{label}.args.json'
            config.write_text(json.dumps(dict(token_bytes=4608,**current)),encoding='utf-8')
            log = destination/f'{label}.green.log'
            command = [sys.executable,str(Path(__file__).with_name('mesh16.py')),'--args-file',str(config)]
            # 每档独立建立 SSH，完整保留每次启动的输出与退出状态。
            with log.open('wb') as stream:
                checked = subprocess.run(command,stdout=stream,stderr=subprocess.STDOUT,timeout=1550)
            if checked.returncode == 0:
                break
            reports = []
            for line in log.read_text(errors='replace').splitlines():
                if line.startswith('{'):
                    try: reports.append(json.loads(line))
                    except json.JSONDecodeError: pass
            if retry < 2 and any(r.get('clock_retryable') is True for r in reports):
                continue
            print(json.dumps(dict(passed=False,completed=len(rows),failed=current,exit_code=checked.returncode,
                                  local_receipt=str(receipt_path),local_log=str(log))))
            raise RuntimeError('packet4608 suite case failed; inspect saved case log')
        receipt = json.loads(log.read_bytes())
        assert receipt['revision'] == REVISION and receipt['token_bytes'] == 4608
        assert receipt['path'] == job['mode'] and receipt['backend'] == job['backend']
        assert [r['tokens'] for r in receipt['results']] == job['tokens']
        for result in receipt['results']:
            assert result['passed'] and result['trace_verified']
            rows.append(dict(path=receipt['path'],backend=receipt['backend'],tokens=result['tokens'],
                             mean_us=result['mean_us'],p95_us=result['p95_us'],total_GBps=result['total_GBps'],
                             start_skew_p95_us=result['start_skew_us']['p95_us'],trace_verified=True,
                             trace_sha256=result['trace_sha256'],local_trace_directory=receipt['local_trace_directory']))
        receipt_path.write_text(json.dumps(dict(revision=REVISION,token_bytes=4608,results=rows),indent=2)+'\n',encoding='utf-8')
    assert len(rows) == 28
    assert len({(r['backend'],r['path'],r['tokens']) for r in rows}) == 28
    # 返回紧凑性能表；完整校验信息和每档最后一轮 trace 均已保存在绿区。
    compact=[{k:r[k] for k in ('backend','path','tokens','mean_us','p95_us','total_GBps','start_skew_p95_us','trace_verified')} for r in rows]
    print(json.dumps(dict(passed=True,revision=REVISION,token_bytes=4608,results=compact,local_receipt=str(receipt_path))))


if __name__ == '__main__': main()
