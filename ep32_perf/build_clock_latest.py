"""Fresh full-history build of pinned latest RoCE for clock-aligned comparison."""
import pathlib
HERE=pathlib.Path(__file__).resolve().parent

def main():
 s=(HERE/'build_roce_pair.py').read_text().replace("'--depth=16',",'').replace('roce730-pair6473-v1','roce730-clock6473-v1').replace('roce730-source-once','roce730-clock-source-once').replace('roce730-build-results.json','roce730-clock-build-results.json')
 # Prior seed archives may omit empty Git refs directories. Create only private seed metadata directories.
 s=s.replace("for name in ['shmem','catlass','deep_jit','fmt']:","for name in ['shmem','catlass','deep_jit','fmt']:")
 ns={'__name__':'latest_clock_build','__file__':str(HERE/'build_roce_pair.py')};exec(compile(s,'latest-clock-build.py','exec'),ns);ns['main']()

if __name__=='__main__':main()
