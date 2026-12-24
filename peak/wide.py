"""在作业专属测试目录运行受限时长的前台命令。"""
import argparse,json,shlex,hashlib
import os,subprocess,tempfile,pathlib,shutil
P=pathlib.Path
d=P.home()/'.ssh'
key=next(p for p in d.iterdir() if p.name.lower() in ('public_huabei3_fp8','public_huabei3_fp8.pem','public_huabei3_fp8.key','id_rsa_public_huabei3_fp8'))

ap=argparse.ArgumentParser()
ap.add_argument('--args-file',required=True)
a=json.loads(P(ap.parse_args().args_file).read_text(encoding='utf-8'))
files={'gen.py': '"""双 Die 直发。普通 Loop 体只含传输，最后一组才置完成位。"""\nfrom pathlib import Path as P\nimport hashlib\nbase=P(\'solo/xck_bench.cpp\').read_text(encoding=\'utf8\')\nassert hashlib.sha256(base.encode()).hexdigest()==\'ab9693fdf60ebf86cfcc0a69aba6f27eeb6b345bac847f8a1a89a0fd3631a06a\'\ni=base.index(\'    void RunDualDieMppsSuite()\');j=base.index(\'    void RunHbmDirectXnKneeSweepSuite()\',i)\npre,s,post=base[:i],base[i:j],base[j:]\ndef sub(a,b):\n global s\n assert s.count(a)==1,(a,s.count(a))\n s=s.replace(a,b)\nsub(\'bool solo=false\',\'bool stream=false, solo=false\')\nsub(\'const uint32_t batchTotalXns = W * p;\', \'\'\'const uint32_t slots = stream ? std::min(p,8U) : p;\n            const uint32_t batchTotalXns = W * slots;\'\'\')\nsub(\'const uint16_t workGsaStart = static_cast<uint16_t>\', \'const uint16_t workGsaStart = stream ? constDstSlotBaseGsa : static_cast<uint16_t>\')\nsub(\'for(uint32_t a=0;a<K;++a)\',\'if (!stream) for(uint32_t a=0;a<K;++a)\')\nsub(\'mbld.X(static_cast<uint16_t>(kFeedSrcXnBase+pi),off);\',\'if (!stream) mbld.X(static_cast<uint16_t>(kFeedSrcXnBase+pi),off);\')\nsub(\'for (uint32_t slot = 0U; slot < batchTotalXns; ++slot)\',\'if (!stream) for (uint32_t slot = 0U; slot < batchTotalXns; ++slot)\')\nsub(\'const uint32_t batchSlot = w * p + s;\', \'const uint32_t batchSlot = w * slots + (s % slots);\')\nsub(\'                    mbld.SetCke(static_cast<uint16_t>(kIssueAckCkeBase\', \'\'\'                    if(stream) Check(mbld.words.size()-bodyBegin==B*p,"only TX allowed in loop");\n                    if (!stream) mbld.SetCke(static_cast<uint16_t>(kIssueAckCkeBase\'\'\')\nsub(\'                const uint32_t ackGroups =\', \'                if (stream) return;\\n                const uint32_t ackGroups =\')\nsub(\'            if (opt_.rank == 0U) {\\n                for (uint8_t d = 0U; d < 2U; ++d) {\\n                    CheckRet(aclrtMemcpy(devSrcTbl\', \'            if (!stream && opt_.rank == 0U) {\\n                for (uint8_t d = 0U; d < 2U; ++d) {\\n                    CheckRet(aclrtMemcpy(devSrcTbl\')\nsub(\'const uint64_t footprint=reuse?2*cycleBytes:totalBytes;\', \'const uint64_t footprint=stream ? uint64_t(2)*B*W*std::min(p,8U)*blockBytes : (reuse ? 2*cycleBytes:totalBytes);\')\nsub(\'solo=tag=="solo";\', \'stream=tag=="stream"; solo=stream||tag=="solo";\')\nsub(\'W<=24&&p>0&&2*W*p<=1536\', \'W<=64&&p>0&&p<=20&&K==4\')\nsub(\'&&W==24&&p<=20&&w0&&w1\',\'&&(stream ? (W==24||W==32||W==48||W==64) : W==24)&&p<=20&&w0&&w1\')\nsub(\'mbld.words.size() < 8192U\', \'mbld.words.size()+kInstStart < 8192U\')\nwith open(\'wide/xck_bench.cpp\',\'x\',encoding=\'utf8\',newline=\'\\n\') as f:f.write(pre+s+post)\n'}
remote="""set -eo pipefail
[[ "$MA_JOB_NAME" == *b9db057a-c06e-4853-860e-08173a9db68c* && "$(hostname)" == hyperinstance-ktx68-00003 ]] || exit 8
echo __PEAKCHECK__
cd /home/c00996840/ai/TileXR/b9db057a/peak-2f48
"""
if a.get('stage'):
 remote+='mkdir wide; cd wide\n'
 for f,s in files.items():
  assert f.replace('.','').replace('_','').isalnum()
  assert '\nEOF_PEAK\n' not in s
  if not s.endswith('\n'):s+='\n'
  remote+='cat > '+f+" <<'EOF_PEAK'\n"+s+'EOF_PEAK\necho "'+hashlib.sha256(s.encode()).hexdigest()+'  '+f+'" | sha256sum -c -\n'
 remote+='cd ..\n'
remote+=a['cmd']+'\necho CHECK_DONE\n'
with tempfile.TemporaryDirectory() as t:
 k=P(t)/'known'
 if (d/'known_hosts').exists():shutil.copyfile(d/'known_hosts',k)
 p=subprocess.run([str(P(os.environ['SystemRoot'])/'System32/OpenSSH/ssh.exe'),'-T','-i',str(key),'-oIdentitiesOnly=yes','-oBatchMode=yes','-oConnectTimeout=10','-oStrictHostKeyChecking=accept-new','-oUserKnownHostsFile='+k.as_posix(),'-p','31586','root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com','bash -s'],input=remote.encode(),capture_output=True,timeout=a['limit'])
 out=p.stdout.decode(errors='replace').replace(chr(13),'').split('__PEAKCHECK__')[-1]
 print(''.join(c for c in out if c.isprintable() or c in '\n\t')[-60500:])
 print('rc',p.returncode)
 assert p.returncode==0 and 'CHECK_DONE' in out
