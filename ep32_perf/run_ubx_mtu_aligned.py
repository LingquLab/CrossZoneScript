"""Retest runnable UBX variants with reversible host81 MTU alignment."""
import pathlib

def main():
    here=pathlib.Path(__file__).resolve().parent
    source=(here/'diagnose_dcd_mtu.py').read_text()
    source=source.replace('dcd-mtu-6473-once.json','ubxmatrix-mtu-6473-once.json')
    source=source.replace('dcd-mtu-preparation.json','ubxmatrix-mtu-preparation.json').replace('dcd-mtu-restoration.json','ubxmatrix-mtu-restoration.json')
    source=source.replace('dcd-mtu-aligned-run','ubx-mtu-aligned-run').replace('/dcd-mtu-aligned-','/ubx-mtu-aligned-')
    source=source.replace('for label,rev in specs.SPECS[:1]:','for label,rev in [specs.SPECS[i] for i in [1,2,3,6,7]]:')
    ns={'__name__':'mtu_aligned_versions','__file__':str(here/'diagnose_dcd_mtu.py')}
    exec(compile(source,'mtu-aligned-versions.py','exec'),ns)
    ns['main']()

if __name__=='__main__':main()
