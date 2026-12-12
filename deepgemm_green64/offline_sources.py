"""绿区PC获取公开固定提交，生成可离线校验的Git bundles。"""
import configparser,hashlib,json,os,pathlib,subprocess
ROOT=pathlib.Path('D:/cross_zone/DeepGEMM-Ascend-green64-staging-20261212')
def prepare(output):
    output=pathlib.Path(output);output.mkdir(parents=True,exist_ok=True)
    ROOT.mkdir(parents=True,exist_ok=True);bundles=ROOT/'bundles';bundles.mkdir(exist_ok=True)
    counter=0
    def git(args,label,network=False):
        nonlocal counter
        counter+=1
        modes=[None,'http://141.1.209.5:9999'] if network else [None]
        for index,proxy in enumerate(modes):
            command=['git','-c','http.sslVerify=false','-c','credential.helper=']
            if proxy is not None:command+=['-c','http.proxy='+proxy]
            env=os.environ.copy();env.update(GIT_TERMINAL_PROMPT='0',GCM_INTERACTIVE='never')
            log=output/(str(counter)+'-'+label+'-'+str(index)+'.log')
            try:
                with log.open('wb') as stream:r=subprocess.run(command+args,stdin=subprocess.DEVNULL,stdout=stream,stderr=subprocess.STDOUT,env=env,timeout=300 if network else 90,creationflags=subprocess.CREATE_NO_WINDOW)
            except subprocess.TimeoutExpired:raise RuntimeError('Windows Git timed out; inspect stage before retry')
            if r.returncode==0:return log.read_text(encoding='utf-8',errors='replace')
        raise RuntimeError(label+' failed '+log.read_text(encoding='utf-8',errors='replace')[-1500:])
    def repo(key,url,revision):
        path=ROOT/(key+'.git')
        if not (path/'HEAD').is_file():
            if path.exists():assert not any(path.iterdir()),'existing non-repository staging directory'
            git(['init','--bare',str(path)],'init-'+key)
            git(['-C',str(path),'remote','add','origin',url],'origin-'+key)
        actual=git(['-C',str(path),'remote','get-url','origin'],'check-origin-'+key).strip();assert actual==url
        available=subprocess.run(['git','-C',str(path),'cat-file','-e',revision+'^{commit}'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW).returncode==0
        if not available:git(['-C',str(path),'fetch','--no-tags','origin',revision],'fetch-'+key,True)
        ref='refs/heads/green64-pinned'
        git(['-C',str(path),'update-ref',ref,revision],'pin-'+key)
        bundle=bundles/(key+'-'+revision[:12]+'.bundle')
        if not bundle.is_file():git(['-C',str(path),'bundle','create',str(bundle),ref],'bundle-'+key)
        git(['-C',str(path),'bundle','verify',str(bundle)],'verify-'+key)
        return dict(key=key,url=url,commit=revision,ref=ref,bundle=str(bundle),bytes=bundle.stat().st_size,sha256=hashlib.sha256(bundle.read_bytes()).hexdigest()),path
    records=[]
    main,main_repo=repo('deepgemm','https://github.com/LingquLab/DeepGEMM-Ascend.git','2ff3f36a450a721cce0439cbf674c31a67ec8a6d');records.append(main)
    sdk,sdk_repo=repo('tilexr','https://github.com/LingquLab/TileXR.git','365cb557d05ffa9d94e5d04b41596d08a3df0385');records.append(sdk)
    def child(parent,revision,name,key,expected_url):
        config=configparser.ConfigParser(interpolation=None);config.read_string(git(['-C',str(parent),'show',revision+':.gitmodules'],'gitmodules-'+key))
        section=next(x for x in config.sections() if config[x].get('path')==name)
        url=config[section]['url'].strip();assert url.lower().removesuffix('.git')==expected_url.lower().removesuffix('.git'),'unexpected dependency URL'
        row=git(['-C',str(parent),'ls-tree',revision,name],'gitlink-'+key).strip().split()
        assert row[:2]==['160000','commit'];pin=row[2]
        record,_=repo(key,url,pin);records.append(record)
    child(main_repo,main['commit'],'third-party/deep-jit','deepjit','https://github.com/deepseek-ai/DeepJIT.git')
    child(main_repo,main['commit'],'third-party/magic_enum','magic-enum','https://github.com/Neargye/magic_enum.git')
    child(sdk_repo,sdk['commit'],'3rdparty/spdlog','spdlog','https://github.com/gabime/spdlog.git')
    assert next(x['commit'] for x in records if x['key']=='deepjit')=='18fe520b0473fc45d32d2f0e86923da707de19ab'
    assert next(x['commit'] for x in records if x['key']=='magic-enum')=='b233b96e49d371bad00300f59b5ba581100b8745'
    (bundles/'manifest.json').write_text(json.dumps(records,indent=2)+'\n',encoding='utf-8',newline='\n')
    return records
