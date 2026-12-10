"""Read bounded saved green staging errors; do not retry source transfer or build."""
import argparse,json,re
from pathlib import Path


def main():
    p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True)
    args=json.loads(p.parse_args().args_file.read_text(encoding='utf-8'))
    revision=args['revision'];assert re.fullmatch('[a-f0-9]{40}',revision)
    names=[f'urma-ep16-build-and-run-{revision[:12]}-build.green.log',
           f'urma-ep16-stage-{revision[:12]}.log',
           f'urma-ep16-build-and-run-{revision[:12]}-test.green.log']
    result=[]
    for name in names:
        path=Path(name);row=dict(name=name,exists=path.is_file())
        if path.is_file():
            lines=path.read_text(errors='replace').splitlines()
            selected=[line for line in lines if re.search(
                r'error|failed|fatal|timeout|timed out|AssertionError|RuntimeError|Permission denied|Connection|ssh:|ssl|fetch',line,re.I)]
            def clean(line):
                line=re.sub(r'https?://\S+','<url>',line)
                line=re.sub(r'[\x00-\x1f\x7f]',' ',line)
                return line[-260:]
            row.update(bytes=path.stat().st_size,errors=[clean(line) for line in selected[-6:]],
                       tail=[clean(line) for line in lines[-12:]])
        result.append(row)
    text=json.dumps(result,separators=(',',':'));assert len(text.encode())<3500
    print(text)


if __name__=='__main__':main()
