"""Find owned green-PC gathered profiles and preserve only separate Rank0 traces."""
from datetime import datetime,timezone
import hashlib
import io
import json
from pathlib import Path
import re
import tarfile
import time
import zipfile

BASE=Path('D:/7_server_check/crose-zone')
WORK=BASE/'rank0-profile-cleanup-948612e9'
KEEP=BASE/'rank0-only-948612e9'
SESSION='948612e9'
PATTERN=re.compile(r'(?:^|/)rank(\d{1,4})_(?:profile\.zip|timer\.(?:csv|json)(?:\.gz)?)$',re.I)


def sha(path):
    h=hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):h.update(block)
    return h.hexdigest()


def owned(path):
    path=path.resolve()
    return path.is_relative_to(BASE.resolve()) and any(SESSION in p for p in path.relative_to(BASE.resolve()).parts[:1]) and not path.is_relative_to(WORK.resolve()) and not path.is_relative_to(KEEP.resolve())


def keep_rank0(payload,source,member,retained):
    digest=hashlib.sha256(payload).hexdigest()
    target=KEEP/(digest[:16]+'-rank0000_profile.zip')
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        assert set(archive.namelist())=={'rank0000_timer.csv','rank0000_timer.json'},'Unexpected Rank0 payload members'
        assert archive.testzip() is None
        assert sum(x.file_size for x in archive.infolist())<64*1024*1024
    if target.exists():assert sha(target)==digest
    else:target.write_bytes(payload)
    item=retained.setdefault(digest,dict(path=str(target),sha256=digest,bytes=len(payload),sources=[]))
    item['sources'].append(dict(path=str(source),member=member))


def main():
    WORK.mkdir(parents=True,exist_ok=True);KEEP.mkdir(parents=True,exist_ok=True)
    roots=sorted(p for p in BASE.iterdir() if p.is_dir() and SESSION in p.name and p not in [WORK,KEEP])
    candidates=[];retained={};unclassified=[];examined=0;start=time.monotonic()
    for root in roots:
        for path in sorted(root.rglob('*')):
            if not path.is_file() or path.is_symlink():continue
            assert owned(path)
            name=path.name.lower();reason=None
            if 'rank64-trace' in name:
                reason='cross-rank merged timeline'
            elif name.endswith('.zip') and ('profil' in name):
                examined+=1
                with zipfile.ZipFile(path) as archive:
                    members=archive.namelist();assert len(members)<20000
                    ranks={int(m[1]) for member in members if (m:=PATTERN.search(member.replace('\\','/')))}
                    if any(r!=0 for r in ranks):
                        reason='multi-rank profiling ZIP'
                        for member in members:
                            match=PATTERN.search(member.replace('\\','/'))
                            if match and int(match[1])==0 and member.lower().endswith('_profile.zip'):
                                info=archive.getinfo(member);assert info.file_size<32*1024*1024
                                keep_rank0(archive.read(member),path,member,retained)
            elif (name.endswith('.tar.gz') or name.endswith('.tar')) and ('profil' in name or name.endswith('-results.tar.gz')):
                examined+=1;found=False;limit=False
                with tarfile.open(path,'r|*') as archive:
                    for i,member in enumerate(archive):
                        if i>2000 or member.offset_data+member.size>128*1024*1024:
                            limit=True;break
                        match=PATTERN.search(member.name.replace('\\','/'))
                        if match and int(match[1])!=0:
                            reason='node or mixed-results archive containing multi-rank profiling';found=True;break
                if not found and limit:unclassified.append(dict(path=str(path),reason='bounded member scan reached limit'))
            if reason:
                stat=path.stat()
                candidates.append(dict(path=str(path),bytes=stat.st_size,mtime_ns=stat.st_mtime_ns,sha256=sha(path),reason=reason))
            assert time.monotonic()-start<300,'Bounded inventory expired; no files deleted'
    result=dict(stage='pc_gathered_profiling_inventory',pass_=True,files_deleted=0,test_relaunched=False,
        target_servers_contacted=False,roots=[str(p) for p in roots],candidates=candidates,
        candidate_files=len(candidates),candidate_bytes=sum(c['bytes'] for c in candidates),
        retained_rank0=list(retained.values()),retained_rank0_count=len(retained),unclassified=unclassified,
        examined_archives=examined,observed_at_utc=datetime.now(timezone.utc).isoformat())
    (WORK/'inventory.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result))


if __name__=='__main__':main()
