"""Isolate operator-head Vector compilation without starting devices or altering candidate sources."""
import argparse,json,os,re,shlex,shutil,subprocess
from pathlib import Path
REMOTE=r"""
set -eo pipefail
source /usr/local/Ascend/cann-9.3.0/set_env.sh
python3 - __ROOT__ <<'PY'
import json,pathlib,re,shlex,subprocess,sys
root=pathlib.Path(sys.argv[1]);log=(root/'build.log').read_text(errors='replace').splitlines()
interesting=[line[-450:] for line in log if re.search('Unsupported call|Running pass|on function|operator_head.*error|In function|In file included',line)]
make=root/'dispatch-build/CMakeFiles/ubx_operator_head_kernel.dir/build.make'
line=next(x.strip() for x in make.read_text().splitlines() if 'bisheng' in x and 'operator_head.cpp' in x)
command=shlex.split(line);src=command.index('-c')+1;dest=command.index('-o')+1
folder=root/'head-compile-diagnostics';folder.mkdir(exist_ok=True)
prefix='''#include "kernel_operator.h"
#include "ubx/operator_head_wqe.h"
using namespace ubxhead_device;
extern "C" __global__ __aicore__ void probe(GM_ADDR address){
 TPipe pipe;TBuf<QuePosition::VECCALC> b;pipe.InitBuffer(b,kWorkspace);auto w=b.Get<uint8_t>();
 const auto* g=reinterpret_cast<const __gm__ ubxhead::Args*>(address);ubxhead::Args a;
 a.rank=g->rank;a.bs=g->bs;a.groups=g->groups;a.epoch=g->epoch;a.arena=g->arena;
 ubx::Ep16Segment segment{0U,a.bs<128U?a.bs:128U};Read(g->expertIds,w,kWorkspace);
'''
variants={'select':'Select(w,a.bs,a.rank);','controls_urma':'Controls<false>(w,a,segment);','controls_rdma':'Controls<true>(w,a,segment);',
 'tasks_urma':'Tasks<false>(w,a,segment,g->rank%8);','tasks_rdma':'Tasks<true>(w,a,segment,g->rank%8);'}
for name,rdma in [('encode_urma','false'),('encode_rdma','true')]:
 variants[name]='''const auto v=TileXR::RdmaDeviceDetail::LoadView(reinterpret_cast<const __gm__ TileXRRDMADeviceView*>(g->views));
 UrmaTemplate u{};auto* m=reinterpret_cast<const __gm__ uint32_t*>(g->expertIds);
 for(uint32_t i=0;i<9;++i)u.words[i]=m[i];u.key=m[9];
 Encode<'''+rdma+'''>(w,a,g->rank,segment,0,g->bs%64+1,g->epoch,16384,true,g->arena,false,v,u);'''
results={}
for name,body in variants.items():
 source=folder/(name+'.cpp');source.write_text(prefix+body+'\nWrite(g->arena,w,kWorkspace);\n}\n')
 cmd=list(command);cmd[src]=str(source);cmd[dest]=str(folder/(name+'.o'))
 r=subprocess.run(cmd,capture_output=True,text=True,timeout=80);(folder/(name+'.log')).write_text(r.stdout+r.stderr)
 lines=(r.stdout+r.stderr).splitlines()
 selected=[x[-450:] for x in lines if re.search('error:|Unsupported call|Running pass|on function',x)]
 results[name]={'exit':r.returncode,'errors':selected[:5]}
print(json.dumps({'revision_root':str(root),'build_context':interesting[-10:],'variants':results,'evidence':str(folder)}))
PY
"""
def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',required=True);args=json.loads(Path(p.parse_args().args_file).read_text())
 revision=args['revision'];assert re.fullmatch('[0-9a-f]{40}',revision)
 root='/root/ubx-ep16-urma-'+revision[:12]
 win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe';ssh=str(win) if win.exists() else shutil.which('ssh')
 r=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes','root@90.90.93.184','bash -s'],input=REMOTE.replace('__ROOT__',shlex.quote(root)).encode(),capture_output=True,timeout=680)
 Path('operator-head-compile-diagnose.green.log').write_bytes(r.stdout+r.stderr)
 assert r.returncode==0,'compile isolation failed; green log saved'
 out=json.loads(r.stdout);text=json.dumps(out);assert len(text.encode())<12000;print(text)
if __name__=='__main__':main()
