import pathlib,runpy,subprocess,json,hashlib,tarfile,shutil,uuid,datetime
REMOTE=pathlib.Path(__file__).with_name("mx_nopack_export_remote.py").read_text()
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def main():
 h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py');pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 p=subprocess.run(pre+['root@90.90.93.81','/usr/bin/python3 -'],input=REMOTE,capture_output=True,text=True,timeout=120);pathlib.Path('mx-nopack-export-pack.log').write_text(p.stdout+p.stderr);assert p.returncode==0,p.stderr[-1500:];pack=json.loads(p.stdout)
 archive=pathlib.Path('mx-nopack-export-'+uuid.uuid4().hex[:12]+'.tar.gz').resolve()
 with archive.open('wb') as f:p=subprocess.run(pre+['root@90.90.93.81','cat '+pack['archive']],stdout=f,stderr=subprocess.PIPE,timeout=180)
 assert p.returncode==0 and sha(archive)==pack['archive_sha256']
 parent=pathlib.Path('D:/work/UBX攻关/new/int-test');target=parent/'mxfp8-nopack-study'
 if target.exists():target=parent/('mxfp8-nopack-study-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:6])
 target.mkdir(parents=True);actual=pathlib.Path(chr(92)*2+'?'+chr(92)+str(target.resolve()))
 with tarfile.open(archive,'r:gz') as tar:
  for item in tar:
   rel=pathlib.PurePosixPath(item.name);assert item.isfile() and not rel.is_absolute() and '..' not in rel.parts;f=actual.joinpath(*rel.parts);f.parent.mkdir(parents=True,exist_ok=True)
   with tar.extractfile(item) as src,f.open('xb') as dst:shutil.copyfileobj(src,dst,1048576)
 mf=actual/'export-manifest.json';assert sha(mf)==pack['manifest_sha256'];manifest=json.loads(mf.read_text(encoding='utf-8'));total=mf.stat().st_size
 for x in manifest['files']:
  f=actual.joinpath(*pathlib.PurePosixPath(x['path']).parts);assert f.stat().st_size==x['bytes'] and sha(f)==x['sha256'];total+=x['bytes']
 found={p.relative_to(actual).as_posix() for p in actual.rglob('*') if p.is_file()};assert found=={x['path'] for x in manifest['files']}|{'export-manifest.json'}
 result={'status':'EXPORTED_VERIFIED','sha':pack['sha'],'destination':str(target),'reader':str(target/'先看对照.html'),'report':str(target/'report.md'),'cases_csv':str(target/'cases.csv'),'comparison_csv':str(target/'comparison.csv'),'on_off_csv':str(target/'on-off.csv'),'binary_library_hashes_csv':str(target/'binary-library-hashes.csv'),'manifest':str(target/'export-manifest.json'),'manifest_sha256':pack['manifest_sha256'],'file_count':len(found),'total_bytes':total,'source_target_sha256_verified':True,'no_npu_launch':True,'raw_logs_via_hapi':False};text=json.dumps(result,ensure_ascii=False);assert len(text.encode())<3500;pathlib.Path('mx-nopack-export-result.json').write_text(text,encoding='utf-8');print(text)
if __name__=='__main__':main()
