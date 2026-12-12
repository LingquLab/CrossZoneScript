"""绿区PC浅取固定源码，保留提交、源码树与浅边界元数据。"""
import configparser,hashlib,json,os,pathlib,subprocess,tarfile
ROOT=pathlib.Path('D:/cross_zone/DeepGEMM-Ascend-green64-staging-20261212')
def prepare(output):
    output=pathlib.Path(output);output.mkdir(parents=True,exist_ok=True);ROOT.mkdir(parents=True,exist_ok=True)
    archives=ROOT/'archives';archives.mkdir(exist_ok=True);counter=0
    scope=str(ROOT/'tilexr.git').replace('/','\\');pin='365cb557d05ffa9d94e5d04b41596d08a3df0385'
    ps="$scope='"+scope.replace("'","''")+"'; Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'git.exe' -and $_.CommandLine -and $_.CommandLine.Contains($scope) -and $_.CommandLine.Contains('"+pin+"') -and $_.CommandLine.Contains('fetch') } | Select-Object ProcessId,ParentProcessId,Name | ConvertTo-Json -Compress"
    r=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',ps],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=20,creationflags=subprocess.CREATE_NO_WINDOW)
    own=json.loads(r.stdout.decode('utf-8-sig')) if r.stdout.strip() else [];own=[own] if isinstance(own,dict) else own
    for item in own:
        pid=int(item['ProcessId'])
        verify="$p=Get-CimInstance Win32_Process -Filter 'ProcessId="+str(pid)+"'; if($p -and $p.Name -eq 'git.exe' -and $p.CommandLine.Contains('"+scope.replace("'","''")+"') -and $p.CommandLine.Contains('"+pin+"')) { exit 0 } else { exit 1 }"
        checked=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',verify],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=15,creationflags=subprocess.CREATE_NO_WINDOW)
        if checked.returncode==0:
            subprocess.run(['taskkill.exe','/PID',str(pid),'/T','/F'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=15,creationflags=subprocess.CREATE_NO_WINDOW,check=True)
    print(json.dumps(dict(stage='previous_owned_fetches_stopped',count=len(own))),flush=True)
    def git(args,label,network=False):
        nonlocal counter
        counter+=1
        modes=[None,'http://141.1.209.5:9999'] if network else [None]
        for index,proxy in enumerate(modes):
            command=['git','-c','http.sslVerify=false','-c','http.version=HTTP/1.1','-c','http.lowSpeedLimit=1024','-c','http.lowSpeedTime=30','-c','gc.auto=0','-c','maintenance.auto=false']
            if proxy is not None:command+=['-c','http.proxy='+proxy]
            env=os.environ.copy();env.update(GIT_TERMINAL_PROMPT='0',GCM_INTERACTIVE='Never')
            log=output/(str(counter)+'-'+label+'-'+str(index)+'.log')
            with log.open('wb') as stream:
                child=subprocess.Popen(command+args,stdin=subprocess.DEVNULL,stdout=stream,stderr=subprocess.STDOUT,env=env,creationflags=subprocess.CREATE_NO_WINDOW|subprocess.CREATE_NEW_PROCESS_GROUP)
                try:rc=child.wait(timeout=240 if network else 90)
                except subprocess.TimeoutExpired:
                    subprocess.run(['taskkill.exe','/PID',str(child.pid),'/T','/F'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=15,creationflags=subprocess.CREATE_NO_WINDOW)
                    child.wait(timeout=5);rc=124
            if rc==0:return log.read_text(encoding='utf-8',errors='replace')
        raise RuntimeError(label+' failed '+log.read_text(encoding='utf-8',errors='replace')[-1800:])
    def available(path,revision):
        return (path/'HEAD').is_file() and subprocess.run(['git','-C',str(path),'cat-file','-e',revision+'^{commit}'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW).returncode==0
    def repo(key,url,revision):
        path=ROOT/(key+'-tree.git');cached=ROOT/(key+'.git')
        if not (path/'HEAD').is_file():
            if path.exists():assert not any(path.iterdir()),'existing non-repository directory'
            git(['init','--bare',str(path)],'init-'+key);git(['-C',str(path),'remote','add','origin',url],'origin-'+key)
        assert git(['-C',str(path),'remote','get-url','origin'],'check-origin-'+key).strip()==url
        if not available(path,revision):
            if available(cached,revision):git(['-C',str(path),'fetch','--depth','1','--no-tags',str(cached),revision],'reuse-cache-'+key)
            else:git(['-C',str(path),'fetch','--depth','1','--no-tags','origin',revision],'fetch-tree-'+key,True)
        ref='refs/heads/green64-pinned';git(['-C',str(path),'update-ref',ref,revision],'pin-'+key)
        git(['-C',str(path),'fsck','--connectivity-only','--no-dangling'],'check-objects-'+key)
        tree=git(['-C',str(path),'rev-parse',revision+'^{tree}'],'tree-'+key).strip()
        archive=archives/(key+'-'+revision[:12]+'.gitmeta.tar.gz')
        if not archive.exists():
            temporary=archive.with_suffix(archive.suffix+'.part')
            with tarfile.open(temporary,'w:gz') as out:out.add(path,arcname='.git',filter=lambda x:None if x.name.endswith('.lock') else x)
            temporary.replace(archive)
        result=dict(key=key,url=url,commit=revision,tree=tree,ref=ref,format='git-metadata-tar-v1',bundle=str(archive),bytes=archive.stat().st_size,sha256=hashlib.sha256(archive.read_bytes()).hexdigest())
        return result,path
    records=[]
    main,main_repo=repo('deepgemm','https://github.com/LingquLab/DeepGEMM-Ascend.git','2ff3f36a450a721cce0439cbf674c31a67ec8a6d');records.append(main)
    sdk,sdk_repo=repo('tilexr','https://github.com/LingquLab/TileXR.git',pin);records.append(sdk)
    assert sdk['tree']=='162c877bb0e3495b82bf7542814d853a74db1f1e','SDK tree mismatch'
    def child(parent,revision,name,key,expected_url):
        data=configparser.ConfigParser(interpolation=None);data.read_string(git(['-C',str(parent),'show',revision+':.gitmodules'],'modules-'+key))
        section=next(x for x in data.sections() if data[x].get('path')==name);url=data[section]['url'].strip()
        assert url.lower().removesuffix('.git')==expected_url.lower().removesuffix('.git'),'unexpected dependency URL'
        row=git(['-C',str(parent),'ls-tree',revision,name],'gitlink-'+key).strip().split();assert row[:2]==['160000','commit']
        record,_=repo(key,url,row[2]);records.append(record)
    child(main_repo,main['commit'],'third-party/deep-jit','deepjit','https://github.com/deepseek-ai/DeepJIT.git')
    child(main_repo,main['commit'],'third-party/magic_enum','magic-enum','https://github.com/Neargye/magic_enum.git')
    child(sdk_repo,sdk['commit'],'3rdparty/spdlog','spdlog','https://github.com/gabime/spdlog.git')
    assert next(x['commit'] for x in records if x['key']=='deepjit')=='18fe520b0473fc45d32d2f0e86923da707de19ab'
    assert next(x['commit'] for x in records if x['key']=='magic-enum')=='b233b96e49d371bad00300f59b5ba581100b8745'
    (archives/'manifest.json').write_text(json.dumps(records,indent=2)+'\n',encoding='utf-8',newline='\n')
    return records
