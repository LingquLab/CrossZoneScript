"""在作业专属测试目录运行受限时长的前台命令。"""
import argparse,json,shlex,hashlib
import os,subprocess,tempfile,pathlib,shutil
P=pathlib.Path
d=P.home()/'.ssh'
key=next(p for p in d.iterdir() if p.name.lower() in ('public_huabei3_fp8','public_huabei3_fp8.pem','public_huabei3_fp8.key','id_rsa_public_huabei3_fp8'))

ap=argparse.ArgumentParser()
ap.add_argument('--args-file',required=True)
a=json.loads(P(ap.parse_args().args_file).read_text(encoding='utf-8'))
files={'xcal.py': '"""校准按原 1.03 阈值整组重试，双方在继续前交换结果。"""\nfrom pathlib import Path as P\nfor src,name in [(\'links-source/tests/ccu/ccu_2p_pingpong_ms_bench.cpp\',\'links\'),(\'xck_bench.cpp\',\'xck_links\')]:\n s=P(src).read_text()\n old=\'        counterHz_ = CalibrateCounterHz();\'\n assert s.count(old)==1\n s=s.replace(old,r\'\'\'        for (int attempt=1; attempt<=5; ++attempt) {\n            int code=0;\n            try {\n                counterHz_ = CalibrateCounterHz();\n            } catch (const std::exception& e) {\n                std::cerr << "calibration attempt=" << attempt << " " << e.what() << std::endl;\n                code=std::string(e.what()).find("counter calibration spread exceeds stability threshold")!=std::string::npos ? 1 : 2;\n            }\n            int codes[2]={};\n            CheckRet(session_.AllGather(&code,sizeof(code),codes,kTimeoutMs),"agree calibration");\n            std::cerr<<"CAL "<<attempt<<" "<<codes[0]<<" "<<codes[1]<<std::endl;\n            if (!codes[0] && !codes[1]) break;\n            Check(codes[0]!=2 && codes[1]!=2 && attempt<5,"counter calibration failed");\n        }\'\'\')\n P(\'cal/\'+name+\'.cpp\').write_text(s)\n'}
remote="""set -eo pipefail
[[ "$MA_JOB_NAME" == *b9db057a-c06e-4853-860e-08173a9db68c* && "$(hostname)" == hyperinstance-ktx68-00003 ]] || exit 8
echo __PEAKCHECK__
cd /home/c00996840/ai/TileXR/b9db057a/peak-2f48
"""
if a.get('stage'):
 for f,s in files.items():
  assert f.replace('.','').replace('_','').isalnum()
  assert '\nEOF_PEAK\n' not in s
  if not s.endswith('\n'):s+='\n'
  remote+='cat > '+f+" <<'EOF_PEAK'\n"+s+'EOF_PEAK\necho "'+hashlib.sha256(s.encode()).hexdigest()+'  '+f+'" | sha256sum -c -\n'
remote+=a['cmd']+'\necho CHECK_DONE\n'
with tempfile.TemporaryDirectory() as t:
 k=P(t)/'known'
 if (d/'known_hosts').exists():shutil.copyfile(d/'known_hosts',k)
 p=subprocess.run([str(P(os.environ['SystemRoot'])/'System32/OpenSSH/ssh.exe'),'-T','-i',str(key),'-oIdentitiesOnly=yes','-oBatchMode=yes','-oConnectTimeout=10','-oStrictHostKeyChecking=accept-new','-oUserKnownHostsFile='+k.as_posix(),'-p','31586','root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com','bash -s'],input=remote.encode(),capture_output=True,timeout=a['limit'])
 out=p.stdout.decode(errors='replace').replace(chr(13),'').split('__PEAKCHECK__')[-1]
 print(''.join(c for c in out if c.isprintable() or c in '\n\t')[-60500:])
 print('rc',p.returncode)
 assert p.returncode==0 and 'CHECK_DONE' in out
