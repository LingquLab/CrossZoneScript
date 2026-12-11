"""核对并备份当前 Bridge，更新固定版本的 Windows 指令解析代码；不重启进程或运行 NPU。"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import ssl
import urllib.error
import urllib.request

COMMIT = '66b3cac5ff388f584bb9a3852a091b33c12faa3d'
SESSION = '8da52234-c88f-451d-95a1-fa33a978690b'
DIGESTS = {
    'cross_zone/protocol.py': ('bfbabd49863d58d009baf45bd7ffa4b74c9b005637b77e2c3438986359f09039', '6c8d293d751b8339711b27bca92cdaff8b3dd98cc6cb4076a444f6c198c07d22'),
    'cross_zone/__init__.py': ('986b0a9190f3c132c29bfdbc7d9834b2d563e7bc952988e4487c85a848e13dfe', '5d5cfc6c8fe54de79a475d4f9ebc5bd824773bbf6b034f27afee5d68d23cd177'),
    'pyproject.toml': ('331962498e4ae5a243e088d38653e8c2ef9822789fbb14a2473c398b8d7227ea', '9b4491ba1138444cc3f69a537e567f45328ccc543bc95f795b6611f6ac0ea1d4'),
    '.codex-plugin/plugin.json': ('01f7ed47bd06bc57222c4326f371c9f9446f523fe82964a3c18a7a63dc7642c2', 'b57521b96ec35aff95b555e3549df779f49ad230f0c4702bef46b66e84873f2b'),
}


def digest(body):
    return hashlib.sha256(body.replace(b'\r\n', b'\n')).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file', type=Path, help='Bridge 参数文件；本任务无需额外参数')
    parser.parse_args()
    candidates = {p.resolve() for p in (Path.cwd(), *Path(__file__).resolve().parents)
                  if (p / 'cross_zone/protocol.py').is_file() and (p / '.codex-plugin/plugin.json').is_file()}
    if not candidates:
        known = Path('D:/code/ai/harness/plugins/cross-zone-development')
        if (known / 'cross_zone/protocol.py').is_file():
            candidates.add(known.resolve())
    assert len(candidates) == 1, 'Current Bridge installation could not be identified uniquely'
    root = candidates.pop()
    original = {name: (root / name).read_bytes() for name in DIGESTS}
    if all(digest(original[name]) == hashes[1] for name, hashes in DIGESTS.items()):
        print(json.dumps({'status': 'already_updated', 'version': '0.9.8', 'root': str(root), 'restart_required': True}))
        return
    for name, hashes in DIGESTS.items():
        assert digest(original[name]) == hashes[0], 'Existing file differs from verified 0.9.7: ' + name
    downloaded = {}
    for name, hashes in DIGESTS.items():
        url = 'https://raw.githubusercontent.com/LingquLab/harness/' + COMMIT + '/plugins/cross-zone-development/' + name
        body = None
        for proxy in (None, 'http://141.1.209.5:9999'):
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler({} if proxy is None else {'http': proxy, 'https': proxy}),
                urllib.request.HTTPSHandler(context=ssl._create_unverified_context()))
            try:
                with opener.open(url, timeout=20) as response:
                    body = response.read(262145)
                break
            except (OSError, urllib.error.URLError):
                if proxy is not None:
                    raise
        assert body is not None and len(body) <= 262144 and digest(body) == hashes[1], 'Downloaded file hash mismatch: ' + name
        if name.endswith('.py'):
            compile(body, name, 'exec')
        downloaded[name] = body
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
    backup = root / '.state' / SESSION / 'bridge-upgrades' / stamp
    backup.mkdir(parents=True, exist_ok=False)
    for name, body in original.items():
        target = backup / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(body)
    changed = []
    try:
        for name, body in downloaded.items():
            target = root / name
            assert digest(target.read_bytes()) == DIGESTS[name][0], 'File changed during update: ' + name
            temp = target.with_name(target.name + '.cross-zone-update.tmp')
            with temp.open('xb') as stream:
                stream.write(body)
            os.replace(temp, target)
            changed.append(name)
        assert all(digest((root / name).read_bytes()) == hashes[1] for name, hashes in DIGESTS.items())
    except BaseException:
        for name in reversed(changed):
            (root / name).write_bytes(original[name])
        raise
    print(json.dumps({'status': 'updated', 'version': '0.9.8', 'commit': COMMIT, 'root': str(root),
                      'backup': str(backup), 'updated_files': changed, 'hashes_verified': True,
                      'download_host': 'raw.githubusercontent.com', 'download_tls_verification': False,
                      'restart_required': True, 'processes_signalled': False, 'workloads_launched': False}))


if __name__ == '__main__':
    main()
