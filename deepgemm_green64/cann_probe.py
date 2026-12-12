"""安装树、必要导出和C++20检查；不提交NPU计算。"""
import ctypes,json,os,pathlib,re,shutil,subprocess,sys,sysconfig
import torch,torch_npu
home=pathlib.Path(os.environ['ASCEND_HOME_PATH']);sdk=pathlib.Path(CONFIG['sdk_source'])
loader=(sdk/'src/comm/udma/tilexr_hccp_loader.cpp').read_text()
entries=re.findall(r'LoadSymbol\((raHandle_|tsdHandle_),\s*([A-Za-z0-9_]+),\s*"([^"]+)"(?:,\s*"([^"]+)")?',loader)
assert len(entries)>=20,'SDK loader symbols not recognized'
libraries={}
for group,name in [('raHandle_','libra.so'),('tsdHandle_','libtsdclient.so')]:
    try:
        library=ctypes.CDLL(name,mode=ctypes.RTLD_GLOBAL)
        needed=[(primary,fallback) for g,field,primary,fallback in entries if g==group]
        missing=[p for p,f in needed if not any(hasattr(library,s) for s in [p,f] if s)]
        libraries[name]=dict(required=len(needed),missing=missing)
    except OSError as error:libraries[name]=dict(load_error=str(error))
candidates=[home/'tools/hcc/bin/aarch64-target-linux-gnu-g++',pathlib.Path(CONFIG['cann'])/'tools/hcc/bin/aarch64-target-linux-gnu-g++']
compiler=next((str(p) for p in candidates if p.is_file()),shutil.which('g++'))
include_dirs=[p for p in ['/usr/include','/usr/include/'+str(sysconfig.get_config_var('MULTIARCH') or '')] if pathlib.Path(p).is_dir()]
include_dirs=list(dict.fromkeys(include_dirs))
include_flags=[flag for path in include_dirs for flag in ['-isystem',path]]
r=subprocess.run([compiler,'-std=c++20',*include_flags,'-x','c++','-fsyntax-only','-'],input=b'#include <format>\nint main(){auto x=std::format("{}",1);}\n',stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=30)
syrk=(home/'include/aclnnop/aclnn_gemm_syrk.h').is_file()
opapi_syrk=False
try:
    op=ctypes.CDLL('libopapi.so');opapi_syrk=hasattr(op,'aclnnGemmSyrkGetWorkspaceSize') and hasattr(op,'aclnnGemmSyrk')
except OSError:pass
paths=sorted({line.split()[-1] for line in pathlib.Path('/proc/self/maps').read_text().splitlines() if any('/'+name in line for name in ['libra.so','libtsdclient.so','libascendcl.so','libascend_hal.so'])})
versions={}
for p in [home/'version.info',home/'ascend_toolkit_install.info',home/'aarch64-linux/cann-install.info']:
    if p.is_file():versions[str(p)]=[x for x in p.read_text(errors='replace').splitlines() if '=' in x and 'version' in x.split('=',1)[0].lower()][:6]
result=dict(cann=CONFIG['cann'],ascend_home=str(home),python=sys.version.split()[0],torch=torch.__version__,torch_npu=torch_npu.__version__,npu_count=torch.npu.device_count(),compiler=compiler,system_include_dirs=include_dirs,format_compile_rc=r.returncode,format_error=r.stderr.decode(errors='replace')[-700:],syrk_header=syrk,syrk_symbols=opapi_syrk,libraries=libraries,loaded_paths=paths,versions=versions,cxx11_abi=torch.compiled_with_cxx11_abi())
result['eligible']=result['npu_count']==8 and r.returncode==0 and all('load_error' not in x and not x.get('missing') for x in libraries.values()) and (not syrk or opapi_syrk)
print(json.dumps(result))
