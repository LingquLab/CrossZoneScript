"""Resume private build after removing a displaced source BOM."""
import pathlib,runpy,subprocess,json
HERE=pathlib.Path(__file__).resolve().parent

def main():
 original=runpy.run_path(str(HERE/'build_empty_clock81.py'))['REMOTE']
 prefix=original[:original.index('try:\n')]
 prefix=prefix.replace('r.mkdir(exist_ok=False)','assert r.is_dir()')
 source="p=src/'csrc/ops/low_latency.cpp';text=p.read_text();assert '\\ufeff' in text;text=text.replace('\\ufeff','');p.write_text(text)\n"
 tail=original[original.index(' raw=subprocess.check_output'):]
 tail=tail.replace("(r/'wheels').mkdir()","(r/'wheels').mkdir(exist_ok=True)")
 code=prefix+source+'try:\n'+tail
 compile(code,'resume-private-clock-build','exec')
 m=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
 p=subprocess.run(list(m['PRE'])+['-o','ConnectTimeout=10','-o','ServerAliveInterval=10','root@90.90.93.81','python3 -'],input=code,capture_output=True,text=True,timeout=2400);assert p.returncode==0,p.stderr[-250:];d=json.loads(p.stdout);pathlib.Path('host81-empty-clock-build-receipt.json').write_text(json.dumps(d));print(json.dumps(d))
if __name__=='__main__':main()
