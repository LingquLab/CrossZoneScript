"""Matched-MTU controls for O1, O5 and CQ-tail before fusion selection."""
import pathlib
HERE=pathlib.Path(__file__).resolve().parent

def main():
 s=(HERE/'diagnose_dcd_mtu.py').read_text().replace('dcd-mtu-6473-once.json','fusion-controls-mtu-once.json').replace('dcd-mtu-preparation.json','fusion-controls-preparation.json').replace('dcd-mtu-restoration.json','fusion-controls-restoration.json').replace('dcd-mtu-aligned-run','fusion-controls-run').replace('/dcd-mtu-aligned-','/fusion-controls-')
 s=s.replace('for label,rev in specs.SPECS[:1]:','for label,rev in [specs.SPECS[i] for i in [2,6,7]]:')
 ns={'__name__':'controls','__file__':str(HERE/'diagnose_dcd_mtu.py')};exec(compile(s,'fusion-controls.py','exec'),ns);ns['main']()

if __name__=='__main__':main()
