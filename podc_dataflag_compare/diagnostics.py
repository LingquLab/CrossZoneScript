"""Read saved preparation or comparison state without replaying work."""
import json
from constants import ROOT
from transport import jump

def main():
 source='import pathlib,json\nroot=pathlib.Path('+repr(ROOT)+');out={"read_only":True,"test_relaunched":False}\nfor name in ["offline-state.json","build-state.json","retry-state.json","fault-manifest.json"]:\n p=root/name\n if p.is_file():\n  s=json.loads(p.read_text())\n  for b in s.get("branches",[]):b.pop("prepared_cache",None)\n  for b in s.get("build",{}).get("branches",[]):b.pop("prepared_cache",None)\n  for c in s.get("cases",[]):c.pop("round_max_us",None)\n  if "attempts" in s:s["attempts"]=s["attempts"][-3:]\n  out[name]=s\nprint(json.dumps(out))'
 print(json.dumps(jump(source,45)))

if __name__=='__main__':main()
