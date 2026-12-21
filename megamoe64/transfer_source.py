"""Fetch the exact baseline on green Windows and stream its verified tar to worker-0."""
import hashlib
import io
import json
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import tarfile

REV = "99f2e41e0439eecb7b4f7ccb4c7f0d06afbf9b8b"
ARCHIVE_SHA = "d60a478d3adb8ab8fca8eab09af86849b6ea67a5946715e0d37103afa4610759"
MANIFEST_SHA = "1e786b03ffd05f4a637b534f8610391eb22c53ce1a741b08eed7f8158b3dbb21"
EXPECTED_FILES = 425

REMOTE = r'''
import datetime, fcntl, hashlib, json, os
from pathlib import Path, PurePosixPath
import shutil, subprocess, sys, tarfile, tempfile
REV="99f2e41e0439eecb7b4f7ccb4c7f0d06afbf9b8b"
EXPECTED="d60a478d3adb8ab8fca8eab09af86849b6ea67a5946715e0d37103afa4610759"
SESSION="a8c4635d-266c-430c-ba6a-c8f2f5c70aaa"
JOB="ma-job-4a055577-8d4d-4c2e-a34c-d063605b2f9b"
assert os.environ.get("MA_JOB_NAME")==JOB, "Job identity mismatch"
root=Path("/mnt/sfsturbo/tilexr/workspaces/hapi-dhp")
start=os.environ.get("MA_JOB_START_TIME", "")
assert start.isdigit(), "Missing authoritative job start time"
stamp=datetime.datetime.fromtimestamp(int(start),datetime.timezone(datetime.timedelta(hours=8))).strftime("%Y%m%d_%H%M%S")
runroot=root/"runs"/(stamp+"_"+JOB)
audit=runroot/"preparation"
audit.mkdir(parents=True,exist_ok=True)
priorfile=root/"runs"/("full5-99f2e41-"+SESSION)/"preparation/prepare_result.json"
prior=json.loads(priorfile.read_text()) if priorfile.is_file() else {}
jobmeta={"job_id":JOB.removeprefix("ma-job-"),"job_name":JOB,"job_start_time":int(start),"revision":REV,"operator":"hapi-dhp","session":SESSION}
if not (runroot/"job_meta.json").exists(): (runroot/"job_meta.json").write_text(json.dumps(jobmeta,indent=2)+"\n")
lock=(audit/"source-transfer.lock").open("a")
fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
local=Path("/tmp/tilexr/hapi-dhp")/JOB/"full5-99f2e41"
local.mkdir(parents=True,exist_ok=True)
archive=local/"baseline-99f2e41.tar"
h=hashlib.sha256(); total=0
with archive.open("wb") as dst:
    for chunk in iter(lambda:sys.stdin.buffer.read(1024*1024),b""):
        total+=len(chunk)
        assert total<=32*1024**2, "Archive exceeds expected source size"
        h.update(chunk); dst.write(chunk)
assert h.hexdigest()==EXPECTED and total==12103680, "Archive differs from blue baseline"
repo=root/"repos/DeepGEMM-Ascend-99f2e41"
manifest=audit/"source_manifest.json"
def sha(p):
    h=hashlib.sha256()
    with Path(p).open("rb") as f:
        for b in iter(lambda:f.read(1024*1024),b""): h.update(b)
    return h.hexdigest()
if repo.exists():
    assert manifest.is_file(), "Existing source has no baseline manifest; no overwrite"
    saved=json.loads(manifest.read_text())
    assert saved["revision"]==REV and saved["archive_sha256"]==EXPECTED
    assert all(sha(repo/x["path"])==x["sha256"] for x in saved["files"]), "Existing baseline changed"
else:
    repo.parent.mkdir(parents=True,exist_ok=True)
    staging=Path(tempfile.mkdtemp(prefix=".full5-tar-",dir=repo.parent))
    files=[]
    with tarfile.open(archive,"r:") as tf:
        assert tf.pax_headers.get("comment")==REV, "Git archive commit annotation differs"
        for member in tf:
            name=PurePosixPath(member.name)
            assert not name.is_absolute() and ".." not in name.parts
            path=staging.joinpath(*name.parts)
            if member.isdir(): path.mkdir(parents=True,exist_ok=True)
            else:
                assert member.isfile(), "Unexpected non-regular archive member"
                path.parent.mkdir(parents=True,exist_ok=True)
                with tf.extractfile(member) as src, path.open("xb") as dst:
                    shutil.copyfileobj(src,dst)
                path.chmod(0o755 if member.mode&0o111 else 0o644)
                files.append({"path":str(name),"sha256":sha(path)})
    saved={"revision":REV,"archive_sha256":EXPECTED,"source":str(repo),"files":files}
    staging.rename(repo)
    manifest.write_text(json.dumps(saved,indent=2)+"\n")
sdk_src=Path("/mnt/sfsturbo/tilexr/workspaces/c00996840/installs/tilexr-sdk")
sdk_dst=root/"installs/tilexr-sdk-2018be38c187"
expected_lib="2018be38c1871662901266291e04d8645ddcc8596ee89982912b23a3d7a67e01"
assert sha(sdk_src/"lib64/libtile-comm.so")==expected_lib
if not sdk_dst.exists():
    sdk_dst.parent.mkdir(parents=True,exist_ok=True)
    stage=Path(tempfile.mkdtemp(prefix=".tilexr-sdk-",dir=sdk_dst.parent))
    shutil.copytree(sdk_src,stage,dirs_exist_ok=True,symlinks=False)
    stage.rename(sdk_dst)
assert sha(sdk_dst/"lib64/libtile-comm.so")==expected_lib
env=dict(os.environ,PYTHONPYCACHEPREFIX=str(local/"pycache"))
with (audit/"launcher_cpu.log").open("wb") as out:
    cpu=subprocess.run(["bash","tests/megamoe_pooled/run_full5_distributed.sh","cpu"],cwd=repo,
                       env=env,stdin=subprocess.DEVNULL,stdout=out,stderr=subprocess.STDOUT,timeout=60)
assert cpu.returncode==0, "CPU launcher validation failed"
cases=[]
for profile in [0,1]:
    for bs in [32,64,128,256,512,1024]:
        cases.append({"name":f"ep64-bs{bs}-profile{profile}","tokens":bs,"profile":profile,
                      "verify":1 if profile==0 else 0,"domain":len(cases)})
plan={"revision":REV,"source":str(repo),"source_manifest":str(manifest),"tilexr_prefix":str(sdk_dst),
      "operator":"hapi-dhp","session":SESSION,"nnodes":8,"local_ranks":8,"local_experts":6,
      "topk":6,"shared":1,"hidden":5120,"intermediate":2304,"warmup":5,"iterations":25,"measured":20,
      "clock_align":1,"cold_l2":1,"timeout":300,"master_addr":"10.129.106.45","master_port":29700,
      "idle_stability_seconds":10,"batch_cooldown_seconds":60,"cases":cases}
(audit/"run_plan.json").write_text(json.dumps(plan,indent=2)+"\n")
package_checks=[{"file":Path(p["path"]).name,"vendor_check_exit":p.get("vendor_check_exit")} for p in prior.get("packages",[])]
gcc=Path("/mnt/sfsturbo/tilexr/shared/gcc13/bin/g++")
compiler={"path":str(gcc),"exists":gcc.is_file()}
if gcc.is_file():
    p=subprocess.run([str(gcc),"--version"],capture_output=True,text=True,timeout=10)
    compiler.update(exit=p.returncode,version=p.stdout.splitlines()[0] if p.stdout else p.stderr[:150])
ldd=subprocess.run(["ldd",str(sdk_dst/"lib64/libtile-comm.so")],capture_output=True,text=True,timeout=10)
report={"status":"SOURCE_AND_CPU_PREPARED","revision":REV,"archive_sha256":EXPECTED,
        "source":str(repo),"source_files":len(saved["files"]),"source_manifest":str(manifest),
        "tilexr_prefix":str(sdk_dst),"tilexr_library_sha256":expected_lib,"cpu_launcher_exit":cpu.returncode,
        "package_checks":package_checks,"compiler":compiler,
        "tilexr_ldd_missing":[s.strip()[:180] for s in ldd.stdout.splitlines() if "not found" in s],
        "run_plan":str(audit/"run_plan.json"),"case_count":len(cases),"npu_launched":False,"cann_installed":False}
(audit/"source_transfer_result.json").write_text(json.dumps(report,indent=2)+"\n")
print(json.dumps(report,separators=(",",":")))
'''


def canonical_archive(repo, archive, env):
    """Read raw Git blobs, bypassing checkout conversions and Git tar preferences."""
    rows=subprocess.check_output(["git","-C",str(repo),"ls-tree","-rz","--full-tree",REV],env=env).split(b"\0")
    batch=subprocess.Popen(["git","-C",str(repo),"cat-file","--batch"],env=env,
                           stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    manifest=[]
    try:
        with tarfile.open(archive,"w",format=tarfile.PAX_FORMAT,pax_headers={"comment":REV}) as tf:
            for row in rows:
                if not row:
                    continue
                metadata,name=row.split(b"\t",1)
                mode,kind,oid=metadata.split()
                if mode==b"160000":
                    continue  # These three optional submodules are not inputs to the native full5 target.
                assert mode in [b"100644",b"100755"] and kind==b"blob"
                batch.stdin.write(oid+b"\n")
                batch.stdin.flush()
                header=batch.stdout.readline().split()
                assert header[0]==oid and header[1]==b"blob"
                size=int(header[2])
                data=batch.stdout.read(size)
                assert len(data)==size and batch.stdout.read(1)==b"\n"
                name=name.decode("utf-8")
                member=tarfile.TarInfo(name)
                member.mode=int(mode,8)&0o777
                member.size=size
                member.mtime=0
                member.uid=member.gid=0
                member.uname=member.gname=""
                tf.addfile(member,io.BytesIO(data))
                manifest.append([name,mode.decode("ascii"),hashlib.sha256(data).hexdigest()])
        batch.stdin.close()
        assert batch.wait(timeout=30)==0
    finally:
        if batch.poll() is None:
            batch.kill()
            batch.wait(timeout=5)
        batch.stdout.close()
        batch.stderr.close()
    digest=hashlib.sha256(json.dumps(manifest,ensure_ascii=False,separators=(",",":")).encode("utf-8")).hexdigest()
    assert len(manifest)==EXPECTED_FILES and digest==MANIFEST_SHA, "Git blob contents differ from blue baseline"
    assert hashlib.sha256(archive.read_bytes()).hexdigest()==ARCHIVE_SHA, "Canonical archive differs"


def main():
    logs=Path.cwd()/"megamoe64-source-transfer"
    logs.mkdir(exist_ok=True)
    env=dict(os.environ,GIT_TERMINAL_PROMPT="0",GCM_INTERACTIVE="Never")
    with tempfile.TemporaryDirectory(prefix="full5-source-") as tmp:
        repo=Path(tmp)/"repo"
        commands=[
            ["git","init","--quiet",str(repo)],
            ["git","-C",str(repo),"remote","add","origin","https://github.com/LingquLab/DeepGEMM-Ascend.git"],
            ["git","-C",str(repo),"fetch","--depth","1","origin",REV],
        ]
        for i,cmd in enumerate(commands):
            with (logs/f"git-{i}.log").open("wb") as out:
                p=subprocess.run(cmd,stdout=out,stderr=subprocess.STDOUT,env=env,timeout=160)
            if p.returncode:
                print(json.dumps({"stage":"windows_git","step":i,"exit":p.returncode,"log":str(logs/f"git-{i}.log")}))
                return 1
        archive=Path(tmp)/"baseline.tar"
        canonical_archive(repo,archive,env)
        ssh=Path(os.environ.get("SystemRoot","C:/Windows"))/"System32/OpenSSH/ssh.exe"
        argv=[str(ssh),"-o","BatchMode=yes","-o","IdentitiesOnly=yes","-o","ConnectTimeout=10",
              "-o","StrictHostKeyChecking=accept-new","-i","C:/Users/d00943142/.ssh/public_huabei3_fp8.pem",
              "-p","31139","root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com",
              "python3 -c "+shlex.quote(REMOTE)]
        with archive.open("rb") as src:
            p=subprocess.run(argv,stdin=src,capture_output=True,text=True,timeout=150)
        (logs/"transfer.stdout").write_text(p.stdout,encoding="utf-8")
        (logs/"transfer.stderr").write_text(p.stderr,encoding="utf-8")
        print(json.dumps({"transfer_ssh_exit":p.returncode,"error":p.stderr[:300]}))
        for line in p.stdout.splitlines():
            if line.startswith("{"):
                assert len(line.encode())<4000
                print(line)
        return p.returncode


if __name__=="__main__":
    raise SystemExit(main())
