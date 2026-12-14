"""Prepare three pinned revisions from checksum-verified public source archives."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
from pathlib import Path, PurePosixPath
import ssl
import tarfile
import urllib.request

from prepare import ROOT, stage_and_build, REVISIONS

ARCHIVES = [
    ('main','WUHUastronaut/DeepGEMM-Ascend-public','d488218ad678a81497a6422849d03894a1886b1c','ca434020a56fef475e7d489638df1ffa2e20a030e4aa2d2c8d1ca0b754f54c6a'),
    ('parent','WUHUastronaut/DeepGEMM-Ascend-public','f53d8bb78fed6342c6140e6429ed0a716cc37f33','923feaba542f2350a0bdcf0a98e5e3357947029fa1a82dab787731f3654a759e'),
    ('candidate','WUHUastronaut/DeepGEMM-Ascend-public','fa9e97627875957c17720740470b12a8804819b6','fc682e5ac40860f6799a07bf37bfb51a28fb393acee61f5b8ad34a039416007a'),
    ('deep-jit','deepseek-ai/DeepJIT','18fe520b0473fc45d32d2f0e86923da707de19ab','14de8ba4b2628b08ebd95a63f85b9d8c096d7b8745646f7d0de72d0690584804'),
    ('magic_enum','Neargye/magic_enum','b233b96e49d371bad00300f59b5ba581100b8745','b074fa5fb039f81d793f95cbdd564482f6c2062b88517efc578763ace2f00abb'),
]
CACHE = Path.cwd()/'hybrid-verified-archives'


def download(item):
    name, repo, sha, expected = item
    path = CACHE/(sha+'.tgz')
    if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest()!=expected:
        # Approved download-local TLS bypass; exact archive checksum was computed on blue with TLS verification.
        url='https://codeload.github.com/'+repo+'/tar.gz/'+sha
        request=urllib.request.Request(url,headers={'User-Agent':'MegaMoE-benchmark-prepare'})
        with urllib.request.urlopen(request,context=ssl._create_unverified_context(),timeout=35) as stream:
            data=stream.read(5000001)
        assert len(data)<5000000 and hashlib.sha256(data).hexdigest()==expected, 'ARCHIVE_CHECKSUM_MISMATCH'
        path.write_bytes(data)
    return name, path


def bundle(label, paths):
    output=CACHE/(label+'-bundle.tgz')
    with tarfile.open(output,'w:gz') as out:
        for key,prefix,include_only in [(label,'',False),('deep-jit','third-party/deep-jit/',True),('magic_enum','third-party/magic_enum/',True)]:
            with tarfile.open(paths[key],'r:gz') as source:
                for member in source:
                    parts=PurePosixPath(member.name).parts[1:]
                    if not parts: continue
                    assert '..' not in parts and not member.issym() and not member.islnk(), 'UNSAFE_ARCHIVE_MEMBER'
                    if include_only and parts[0]!='include': continue
                    member.name=prefix+'/'.join(parts)
                    out.addfile(member,source.extractfile(member) if member.isfile() else None)
    return output,hashlib.sha256(output.read_bytes()).hexdigest()


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    CACHE.mkdir(exist_ok=True)
    report={'phase':'CPU_PREPARATION_ARCHIVE','npu_workloads_started':False,'builds':[],
            'download_host':'codeload.github.com','download_tls_verify':False,'expected_sha256_from_blue':True}
    dest=Path.cwd()/'hybrid-archive-prepare-report.json'
    try:
        with ThreadPoolExecutor(max_workers=5) as pool: paths=dict(pool.map(download,ARCHIVES))
        report['archives_verified']=len(paths)
        def build(item):
            label,sha=item
            path,digest=bundle(label,paths)
            row=stage_and_build(args,path,digest,ROOT+'/'+label+'-'+sha[:7],sha)
            row['label']=label
            return row
        with ThreadPoolExecutor(max_workers=3) as pool:
            futures={pool.submit(build,item):item[0] for item in REVISIONS}
            for future in as_completed(futures):
                label=futures[future]
                try: report['builds'].append(future.result())
                except (SystemExit,Exception) as e:
                    text=str(e)
                    report.setdefault('errors',[]).append({'label':label,'error_type':type(e).__name__,
                         'diagnostic':text[:1300] if text.startswith('source verified at ') else 'INSPECT_SAVED_LOGS'})
                dest.write_text(json.dumps(report))
        report['ready']=len(report['builds'])==3 and not report.get('errors')
    except (SystemExit,Exception) as e:
        report.update(ready=False,error_type=type(e).__name__)
    dest.write_text(json.dumps(report))
    print(json.dumps(report,separators=(',',':')))
    if not report['ready']: raise SystemExit(1)


if __name__=='__main__':main()
