import pathlib,tarfile,sys,json,hashlib,os,io
R=pathlib.Path('/home/c00950756/CANN-9.3.0-B070/cann-9.3.0');EXPECTED='6e222377b9a30790d456ae22ff519498e6ab80cb18fa978d5fb8ca41d54fbe8d';assert hashlib.sha256((R/'compiler/version.info').read_bytes()).hexdigest()==EXPECTED
entries=[];total=0
with tarfile.open(fileobj=sys.stdout.buffer,mode='w|gz',dereference=False) as t:
 for parent,dirs,files in os.walk(R,followlinks=False):
  dirs.sort();files.sort()
  for n in dirs+files:
   p=pathlib.Path(parent)/n;rel=str(p.relative_to(R));assert rel!='.frozen-cann-manifest.json'
   if p.is_symlink():
    target=os.readlink(p);resolved=p.resolve();internal=resolved==R or R in resolved.parents
    assert internal or str(resolved).startswith(('/usr/local/Ascend/driver/','/usr/lib/','/lib/','/usr/bin/','/bin/')),'Unqualified external toolkit link: '+rel
    info=t.gettarinfo(str(p),arcname=rel);normalized=os.path.relpath(resolved,p.parent) if internal else target;info.linkname=normalized;t.addfile(info);entries.append(dict(path=rel,type='symlink',source_target=target,target=normalized));continue
   if p.is_dir():t.add(p,arcname=rel,recursive=False);continue
   assert p.is_file(),'Unsupported toolkit node '+rel
   h=hashlib.sha256()
   with p.open('rb') as f:
    for chunk in iter(lambda:f.read(1048576),b''):h.update(chunk)
   size=p.stat().st_size;total+=size;assert total<25000000000 and len(entries)<250000,'Toolkit snapshot bounded limit exceeded'
   entries.append(dict(path=rel,type='file',bytes=size,sha256=h.hexdigest()));t.add(p,arcname=rel,recursive=False)
 manifest=dict(source_root=str(R),compiler_version_sha256=EXPECTED,regular_bytes=total,entries=entries,normalization='Internal absolute links normalized to equivalent relative links; file bytes unchanged; external driver/system links preserved')
 data=json.dumps(manifest,separators=(',',':')).encode();info=tarfile.TarInfo('.frozen-cann-manifest.json');info.size=len(data);t.addfile(info,io.BytesIO(data))
