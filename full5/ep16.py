"""Orchestrate an isolated native full-five benchmark using the session's SSH client."""
from pathlib import Path
import concurrent.futures as cf
import hashlib, io, ipaddress, json, os, re, shlex, subprocess as sp, sys, tarfile, tempfile, time

SHA = "a2e1d556e858e4ce188bc13d935018607c4e703b"
MANIFEST = "51649091dc7f97c53a05b20672caab58dfe8f7beee61caf777d8029db842044c"
URL = "https://github.com/LingquLab/DeepGEMM-Ascend.git"
CASES = {"w256":(256,1,0), "p256":(256,1,171), "s256":(256,0,0),
         "w128":(128,1,0), "p128":(128,1,512), "s128":(128,0,0)}

def archive():
    with tempfile.TemporaryDirectory(prefix="dg-full5-",dir=".") as dest:
        def git(*args):
            return sp.check_output(["git","-C",dest,"-c","core.autocrlf=false","-c","core.eol=lf",*args],
                stderr=sp.PIPE,timeout=115,env=dict(os.environ,GIT_TERMINAL_PROMPT="0"))
        git("init","--bare","--quiet")
        git("fetch","--depth=1","--no-tags",URL,SHA)
        assert git("rev-parse","FETCH_HEAD").decode().strip()==SHA
        raw=git("archive","--format=tar",SHA,"deep_gemm/include","tests/megamoe_pooled")
    with tarfile.open(fileobj=io.BytesIO(raw)) as tar:
        files=[]
        for m in tar:
            assert not m.name.startswith("/") and ".." not in m.name.split("/") and (m.isfile() or m.isdir())
            if m.isfile():
                files.append((m.name, hashlib.sha256(tar.extractfile(m).read()).hexdigest()))
        sig=hashlib.sha256("".join(k+" "+v+"\n" for k,v in sorted(files)).encode()).hexdigest()
        assert len(files)==159 and sig==MANIFEST, "source manifest differs"
    return raw

def launch_args(m,unified,pace,i,addr,port,label,count):
    return (f"python3 tests/megamoe_pooled/run_full5_distributed.py --build-dir .build/m{m} --log-dir results/{label} "
        f"--nnodes 2 --node-rank {i} --local-ranks 8 --master-addr {addr} --master-port {port} "
        "--tokens 1024 --hidden 5120 --intermediate 2304 --local-experts 6 --shared 1 --topk 6 --route balanced "
        "--split32 1 --qp-ports mixed --intra-node urma --combine-intra mesh --send-order flat --combine-ready-ring 1 "
        f"--wsg-unified {unified} --w-pace-cyc {pace} --w-pace-flags {int(pace>0)} "
        f"--profile 0 --verify 1 --iterations {count+1} --warmup 1 --cold-l2 1 --clock-align 1 "
        "--clock-align-mode each --clock-align-lead-us 200000 --timeout 200").split()

def metrics(lines,m,u,pace,n):
    config,=[x for x in lines if x.startswith("FULL5_CONFIG ")]
    for s in ["world=16 (nnodes=2 x 8) T=1024 Tmax=1024 E=96 (L=6) P=6 F=1 H=5120 I=2304 ",
              "cores=(32G+16W+32D+16S+0C)","combine_intra=mesh fp32=0 rms=0 route=balanced",
              f"tile={m}x{65536//m} unified={u} ready_ring=1 "]:
        assert s in config, "unexpected runtime config"
    flags=int(re.search(r"pace_flags=(0x[0-9a-f]+)",config)[1],16)
    assert flags==(u<<15)|int(pace>0)
    ports=[x for x in lines if "TILEXR-PORTS" in x]
    assert any("mode=mixed world=16 N_D=32 C_send=16 six_port_qps=24 two_port_qps=8 d_split=16:8 c_split=12:4" in x for x in ports)
    logs="\n".join(lines)
    errors=re.findall(r"FULL5_VERIFY epoch=(\d+) status=PASS total_checked_elems=83886080 global_max_rel=([\d.]+) global_max_abs=([\d.]+)",logs)
    assert [e[0] for e in errors]==["1","2"]
    vals=re.findall(r"FULL5_ITER iter=(\d+) epoch=(\d+) min_us=([\d.]+) mean_us=([\d.]+) max_us=([\d.]+)",logs)
    assert len(vals)==n
    for i,(it,epoch,lo,avg,hi) in enumerate(vals):
        assert int(it)==i and int(epoch)==4+i and 0<float(lo)<=float(avg)<=float(hi)
    v=[float(x[-1]) for x in vals]
    b,=[x for x in lines if x.startswith("FULL5_BENCH_SUMMARY ")]
    assert f"cold_l2=1 measured={n} " in b
    mean,p50,p95,allmean=[float(z) for z in re.findall(r"_us=([\d.]+)",b)]
    assert abs(mean-sum(v)/n)<.011 and sorted(v)[n//2]==p50 and sorted(v)[n*95//100]==p95
    skews=[int(z) for z in re.findall(r"release_skew_ticks=(\d+)",logs)]
    return dict(m=m,u=u,pace=pace,flags=flags,ports="24+8",count=n,abs_err=[float(z[2]) for z in errors],
                mean=mean,p50=p50,p95=p95,maximum=max(v),allmean=allmean,clocks=len(skews),
                skew_max=max(skews) if skews else None,values=v)

GATE=r"""
import os,re,subprocess as sp,concurrent.futures as cf,json
os.environ["LC_ALL"]="C"
def card(i):
    try:
        a=sp.check_output(["npu-smi","info","-t","proc-mem","-i",str(i)],timeout=5,stderr=sp.DEVNULL).decode(errors="replace")
        if re.search(r"Process id\s*:",a,re.I): return "B"
        if not re.search(r"NPU ID\s*:\s*"+str(i)+r"\b",a,re.I): return "?"
        h=sp.check_output(["npu-smi","info","-t","health","-i",str(i)],timeout=5,stderr=sp.DEVNULL).decode(errors="replace")
        return "I" if re.search(r"Health Status\s*:\s*OK\b",h,re.I) else "?"
    except Exception: return "?"
with cf.ThreadPoolExecutor(8) as pool:
    print(json.dumps({"cards":"".join(pool.map(card,range(8)))}))
"""

REMOTE=r"""
from pathlib import Path as P
import os,subprocess as sp,json,re,sys,time,hashlib,concurrent.futures as cf,resource,socket
os.umask(0o077)
resource.setrlimit(resource.RLIMIT_CORE,(0,0))
os.chdir(work)
def sha(f):
    return hashlib.sha256(P(f).read_bytes()).hexdigest()
def check_src():
    items=sorted((str(x),sha(x)) for folder in ["deep_gemm/include","tests/megamoe_pooled"] for x in P(folder).rglob("*") if x.is_file())
    assert hashlib.sha256("".join(k+" "+v+"\n" for k,v in items).encode()).hexdigest()==manifest, "manifest mismatch"
def deps():
    assert sha(tile+"/lib64/libtile-comm.so").startswith("b7b1ba0fb841b975")
    assert sha(cann+"/lib64/libascendcl.so").startswith("cc188917a5af942f")
    assert sha(cann+"/lib64/libra.so").startswith("a1fe0af1a97c44a1")
def good_root(p):
    try:
        doc=json.loads(P(p).read_text())
        return P(doc["topo_file_path"]).is_file() and len(re.findall(r'"device_id"\s*:',json.dumps(doc)))>=8
    except Exception: return False
def setup():
    check_src(); deps()
    base=P(work)
    for subdir in ["logs","tmp","results"]:
        (base/subdir).mkdir(exist_ok=True)
    fresh=base/"rootinfo.json"
    if not good_root(fresh):
        with open("topology.log","wb") as log:
            sp.run(["timeout","30","mindcluster-tools","rootinfo","--output",str(fresh)],stdout=log,stderr=sp.STDOUT,timeout=38)
    topology=next((str(p) for p in [fresh,P("/etc/hccl_rootinfo-all.json"),P("/etc/hccl_rootinfo.json")] if good_root(p)),None)
    assert topology,"no valid topology"
    (base/"topology.path").write_text(topology)
    return "generated" if topology==str(fresh) else "existing"
def environment():
    tp="/etc/hccl_rootinfo-01.json"
    assert good_root(tp)
    def visit(o,key):
        if type(o)==dict:
            if key in o: yield o
            for v in o.values(): yield from visit(v,key)
        if type(o)==list:
            for v in o: yield from visit(v,key)
    def ids(path,strict):
        doc=json.loads(P(path).read_text())
        devices=list(visit(doc,"device_id"))
        assert len(devices)==8
        table=set()
        for d in devices:
            sizes=[]
            for a in visit(d,"addr"):
                if not re.fullmatch("[a-fA-F0-9]{32}",str(a["addr"])):
                    assert not strict
                    continue
                ports=tuple(a["ports"])
                assert all(isinstance(p,str) and p for p in ports)
                sizes.append(len(ports))
                table.add((int(d["device_id"]),int(d["local_id"]),a["addr"].lower(),ports))
            assert sorted(sizes)==[1]*7+[2,6]
        assert len(table)==72
        return table
    assert ids(tp,True)==ids(P("topology.path").read_text(),False)
    libs=[tile+"/lib64",cann+"/tools/hcc/aarch64-target-linux-gnu/lib64",cann+"/lib64",cann+"/lib64/plugin/opskernel",cann+"/lib64/plugin/nnengine","/usr/local/Ascend/driver/lib64/driver","/usr/local/Ascend/driver/lib64/common","/usr/local/Ascend/driver/lib64"]
    return dict(HOME=work,TMPDIR=work+"/tmp",LC_ALL="C",PYTHONDONTWRITEBYTECODE="1",PATH=cann+"/bin:/usr/local/bin:/usr/bin:/bin",
        ASCEND_HOME_PATH=cann,ASCEND_OPP_PATH=cann+"/opp",ASCEND_PROCESS_LOG_PATH=work+"/logs",TILEXR_PREFIX=tile,
        TILEXR_UDMA_ROOTINFO_PATH=tp,LD_LIBRARY_PATH=":".join(libs))
def concise(text):
    selected=[]
    for x in text.splitlines():
        if re.search(r'(?i)error:|fatal |failed|exception|timeout|not found|mismatch|tilexr status|abort=|undefined reference|missing |invalid |not supported|\[ERROR\]|returned [1-9]',x):
            if re.search(r'(?i)passw|secret|credential|bearer|access.key|authorization',x): continue
            x=re.sub(r'[^ -~]', ' ', x).replace(work,"<run>").replace(tile,"<sdk>").replace(cann,"<cann>")
            if x[:200] not in selected: selected.append(x[:200])
            if len(selected)>=3: break
    return selected
def build(m):
    env=environment()
    env.update(POOLED_BLOCK_M=str(m),POOLED_BLOCK_N=str(65536//m))
    out=P(".build/m"+str(m))
    logfile=P("build"+str(m)+".log")
    with logfile.open("xb") as log:
        r=sp.run(["timeout","-k","12","380","bash","tests/megamoe_pooled/run_full5_distributed.sh","build",str(out)],env=env,stdout=log,stderr=sp.STDOUT,timeout=402)
    if r.returncode:
        text=logfile.read_text(errors="replace")
        return dict(rc=r.returncode,stage=[x[:90] for x in text.splitlines() if x.startswith("===")][-1:],error=concise(text))
    host=out/"full5_distributed_host"
    npu=out/"full5_distributed.o"
    deps_text=sp.check_output(["ldd",str(host)],env=env,stderr=sp.STDOUT,timeout=10).decode(errors="replace")
    return dict(rc=0 if "not found" not in deps_text and tile+"/lib64" in deps_text and cann+"/lib64" in deps_text else 3,
        missing=concise(deps_text),kernel=sha(npu)[:16],host=sha(host)[:16])
def prepare():
    topo=setup()
    with cf.ThreadPoolExecutor(2) as pool: builds=list(pool.map(build,[256,128]))
    if all(x["rc"]==0 for x in builds): P("builds.json").write_text(json.dumps(builds))
    return dict(topology=topo,builds=builds)
def verify_run():
    check_src();deps()
    expected=json.loads(P("builds.json").read_text())
    check="import ctypes; r=ctypes.CDLL('libra.so'); assert all(hasattr(r,a) or hasattr(r,b) for a,b in [('RaCtxQpBind','ra_ctx_qp_bind'),('RaCtxQpUnbind','ra_ctx_qp_unbind'),('RaCtxQpImport','ra_ctx_qp_import')])"
    sp.run([sys.executable,"-c",check],capture_output=True,env=environment(),timeout=7,check=True)
    for m,b in zip([256,128],expected):
        for name,kind in [("full5_distributed.o","kernel"),("full5_distributed_host","host")]:
            assert sha(f".build/m{m}/"+name)[:16]==b[kind]
def run_case():
    verify_run()
    logs=P("results")/label
    logs.mkdir()
    cmd=argv
    with (logs/"launcher.json").open("xb") as out,(logs/"stderr.log").open("xb") as err:
        r=sp.run(cmd,stdout=out,stderr=err,env=environment(),timeout=235)
    buf=(logs/"launcher.json").read_text(errors="replace")
    try: meta=json.loads(buf)
    except Exception: meta={}
    passed=[]; errors=[]; selected=[]
    for file in sorted(logs.glob("full5-*/rank_*.log")):
        data=file.read_text(errors="replace")
        for rank in re.findall(r"(?m)^POOLED_FULL5_PASS rank=(\d+) world=16 iterations="+str(count+1)+r"$",data):
            passed.append(int(rank))
        if file.name=="rank_0.log":
            selected=[s for s in data.splitlines() if s.startswith(("FULL5_CONFIG ","FULL5_VERIFY ","FULL5_ITER ","FULL5_CLOCK ","FULL5_BENCH_SUMMARY ")) or "TILEXR-PORTS" in s]
        if r.returncode and len(errors)<3:
            errors.extend(concise(data))
    ok=(r.returncode==0 and meta.get("status")=="PASS" and meta.get("world_size")==16 and meta.get("node_rank")==i
        and sorted(passed)==list(range(i*8,i*8+8)) and meta.get("iterations")==count+1)
    if not ok:
        errors+=concise((logs/"stderr.log").read_text(errors="replace"))
        return dict(ok=False,rc=r.returncode,ranks=passed,reason=str(meta.get("reason",""))[:100].replace(work,"<run>"),
            error=errors[:3],verify=sum(s.startswith("FULL5_VERIFY ") for s in selected),iters=sum(s.startswith("FULL5_ITER ") for s in selected))
    return dict(ok=True,ranks=sorted(passed),lines=selected)
try:
    if action=="prepare": result=prepare()
    elif action=="case": result=run_case()
    elif action=="ready":
        verify_run()
        if i==0:
            for port in ports:
                with socket.socket() as sock: sock.bind((master,port))
        result=dict(ready=True)
    print(json.dumps(result))
except Exception as e:
    print(json.dumps(dict(exception=type(e).__name__,detail=concise(str(e)),line=sys.exc_info()[2].tb_lineno)))
"""

def run(args):
    hosts=[str(ipaddress.IPv4Address(x)) for x in args["hosts"]]
    assert len(set(hosts))==len(hosts)==2
    tag=args["tag"]
    assert re.fullmatch(r"[a-z0-9]{6,20}",tag)
    base="/tmp/ep16-a2e1d55-"+tag
    master=hosts[0]
    for k in ["cann","tile"]:
        assert re.fullmatch(r"/[a-zA-Z0-9_./+-]+",args[k]) and ".." not in args[k].split("/")
    def ssh(i,cmd,raw,timeout):
        r=sp.run(["ssh","-T","-o","BatchMode=yes","-o","StrictHostKeyChecking=yes","-o","ConnectTimeout=9",
            "-o","ServerAliveInterval=15","-o","ServerAliveCountMax=3","root@"+hosts[i],cmd],
            input=raw,capture_output=True,timeout=timeout)
        if r.returncode!=0: raise RuntimeError(f"node{i} transport rc={r.returncode}")
        return r.stdout.decode(errors="replace")
    def work(i): return base+"-"+str(i)
    def unpack(i):
        path=work(i)
        ssh(i,"umask 077; mkdir "+path+" && cd "+path+" && tar --no-same-owner -xf -",raw,60)
        return True
    def remote(i,action,timeout,**kw):
        a=dict(work=work(i),i=i,tile=args["tile"],cann=args["cann"],manifest=MANIFEST,master=master,action=action,**kw)
        script=("globals().update("+repr(a)+")\n"+REMOTE) if action!="gate" else GATE
        answer=ssh(i,"python3 -",script.encode(),timeout)
        return json.loads(answer.strip().splitlines()[-1])
    def pair(op):
        with cf.ThreadPoolExecutor(2) as pool: return list(pool.map(op,range(2)))
    def gate(limit=0):
        end=time.monotonic()+limit
        while True:
            st=[v["cards"] for v in pair(lambda i:remote(i,"gate",25))]
            if st==["IIIIIIII"]*2 or "?" in "".join(st) or time.monotonic()>=end: return st
            time.sleep(5)
    def note(label,value):
        row=json.dumps(dict(step=label,utc=time.strftime("%Y-%m-%dT%H:%M:%SZ",time.gmtime()),result=value),separators=(",",":"))
        print(row,flush=True)
        with open(evidence,"a",encoding="utf-8") as f: f.write(row+"\n")
    if args["phase"] in ("prepare","both"):
        raw=archive()
        assert all(pair(unpack))
        result=pair(lambda i:remote(i,"prepare",465))
        note("build",result)
        if not all(len(x.get("builds",[]))==2 and all(b["rc"]==0 for b in x["builds"]) for x in result):
            raise RuntimeError("build: "+json.dumps(result)[:1570])
        note("post_build_cards",gate())
        if args["phase"]=="prepare": return
    assert args["phase"] in ("run","both")
    cases=args["cases"]
    count=args.get("count",33)
    assert 1<=len(cases)<=8 and all(c in CASES for c in cases) and count in [33,65,99,101]
    ports=list(range(args["port"],args["port"]+len(cases)))
    assert min(ports)>10000 and max(ports)<60000
    ok=pair(lambda i:remote(i,"ready",32,ports=ports))
    if not all(r.get("ready") for r in ok): raise RuntimeError("readiness "+str(ok))
    for key,port in zip(cases,ports):
        label=key+"_"+str(port)
        m,u,p=CASES[key]
        status=gate(110)
        if status!=["IIIIIIII"]*2: raise RuntimeError("NOT_STARTED "+label+" cards="+str(status))
        def do(i):
            argv=launch_args(m,u,p,i,master,port,label,count)
            return remote(i,"case",262,argv=argv,label=label,count=count)
        nodes=pair(do)
        if not all(n.get("ok") for n in nodes):
            info=[{k:v for k,v in n.items() if k!="lines"} for n in nodes]
            note("failed_"+label,info)
            raise RuntimeError("case "+label+" "+str(info)[:1580])
        assert nodes[0]["ranks"]+nodes[1]["ranks"]==list(range(16))
        result=metrics(nodes[0]["lines"],m,u,p,count)
        note(label,result)
        time.sleep(1)
    note("final_cards",gate(15))

if __name__=="__main__":
    assert sys.argv[1]=="--args-file"
    inp=Path(sys.argv[2])
    evidence=inp.with_name("full5-report.jsonl")
    try:
        print("sha",SHA,flush=True)
        run(json.loads(inp.read_text(encoding="utf-8-sig")))
    except Exception as exc:
        import traceback
        print("stage",[(f.name,f.lineno) for f in traceback.extract_tb(exc.__traceback__) if f.filename==__file__],type(exc).__name__,str(exc)[:1800] if type(exc) in [RuntimeError,AssertionError] else "",file=sys.stderr)
        sys.exit(1)
