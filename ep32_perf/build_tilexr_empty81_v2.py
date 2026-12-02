"""TileXR-native registration/launch adapter and explicit device argument loads."""
import pathlib,runpy
HERE=pathlib.Path(__file__).resolve().parent

def main():
 s=(HERE/'build_tilexr_empty81.py').read_text().replace('tilexr-empty81-v1','tilexr-empty81-v2').replace('tilexr_empty_shim.cpp','tilexr_empty_shim_v2.cpp')
 s=s.replace('--cce-aicore-only -std=c++17','--cce-aicore-only -mllvm -cce-aicore-dcpreload-args=false -std=c++17')
 s=s.replace("+'/include -L'", "+'/include -I'+cann+'/include/experiment -L'")
 s=s.replace('-lascendcl -o ','-lascendcl -lruntime -o ')
 ns={'__name__':'tilexr_native_build','__file__':str(HERE/'build_tilexr_empty81.py')};exec(compile(s,'tilexr-native-build.py','exec'),ns);ns['main']()
if __name__=='__main__':main()
