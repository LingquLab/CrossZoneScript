"""Delete only previously inventoried green-PC gathered profiling copies."""
from datetime import datetime,timezone
import json
from pathlib import Path
from inventory import WORK,KEEP,owned,sha


def main():
    plan=json.loads((WORK/'inventory.json').read_text(encoding='utf-8'))
    assert plan['pass_'] and plan['candidate_files']==len(plan['candidates'])
    assert plan['retained_rank0_count']>0,'Rank0 must be preserved before removing gathered copies'
    assert not (WORK/'deletion-receipt.json').exists(),'Cleanup already accepted; verify saved receipt'
    for item in plan['retained_rank0']:
        p=Path(item['path']);assert p.resolve().is_relative_to(KEEP.resolve()) and p.is_file() and sha(p)==item['sha256']
    for item in plan['candidates']:
        p=Path(item['path']);assert owned(p) and not p.is_symlink() and p.is_file()
        stat=p.stat();assert stat.st_size==item['bytes'] and stat.st_mtime_ns==item['mtime_ns'] and sha(p)==item['sha256'],'Inventoried file changed; stop before deleting'
    receipt=dict(stage='deleting_pc_gathered_profiling',pass_=False,deleted=[],files_deleted=0,bytes_deleted=0,
        retained_rank0=plan['retained_rank0'],target_servers_contacted=False,target_server_files_deleted=0,
        test_relaunched=False,unclassified=plan['unclassified'])
    path=WORK/'deletion-receipt.json'
    with path.open('x',encoding='utf-8') as f:json.dump(receipt,f,indent=2)
    for item in plan['candidates']:
        p=Path(item['path']);assert owned(p) and not p.is_symlink() and sha(p)==item['sha256']
        p.unlink()
        receipt['deleted'].append(item);receipt['files_deleted']+=1;receipt['bytes_deleted']+=item['bytes']
        path.write_text(json.dumps(receipt,indent=2),encoding='utf-8')
    assert all(not Path(c['path']).exists() for c in plan['candidates'])
    assert all(sha(Path(c['path']))==c['sha256'] for c in plan['retained_rank0'])
    receipt.update(stage='pc_gathered_profiling_deleted',pass_=True,observed_at_utc=datetime.now(timezone.utc).isoformat(),retained_rank0_count=len(plan['retained_rank0']))
    path.write_text(json.dumps(receipt,indent=2),encoding='utf-8')
    print(json.dumps(receipt))


if __name__=='__main__':main()
