#!/usr/bin/env python3
"""复用成功运行保存的输入，在CPU上准备DeepJIT缓存；不导入torch或初始化NPU。

先校验历史缓存键与当前DeepJIT算法一致，再为目标快照重新计算依赖、编译和
原子发布缓存。runtime-cann只给编译器命令加禁止编译的包装，不安装CANN。
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile

MASK = (1 << 64) - 1


class Hash:
    def __init__(self):
        self.a, self.b = 0xc6a4a7935bd1e995, 0xff51afd7ed558ccd

    def update(self, text):
        data = text.encode()
        for byte in len(data).to_bytes(8, 'little') + data:
            self.a = ((self.a ^ byte) * 0x100000001b3) & MASK
            self.b = ((self.b ^ byte) * 0x9e3779b97f4a7c15) & MASK
        return self

    def digest(self):
        def mix(value):
            value = ((value ^ (value >> 30)) * 0xbf58476d1ce4e5b9) & MASK
            value = ((value ^ (value >> 27)) * 0x94d049bb133111eb) & MASK
            return value ^ (value >> 31)
        return f'{mix(self.a):016x}{mix(self.b):016x}'


def source_hash(code, config, memo=None, *, legacy_newline_normalization=False):
    memo = {} if memo is None else memo
    result = Hash().update(code)
    for line in code.splitlines():
        match = re.match(r'^[ \t\f\v]*#[ \t\f\v]*include[ \t\f\v]*<([^>]+)>', line)
        if not match or not any(match[1].startswith(p) for p in config['include_prefixes']):
            continue
        name = match[1]
        if name not in memo:
            path = next(Path(p)/name for p in config['include_dirs'] if (Path(p)/name).is_file())
            header = path.read_text() if legacy_newline_normalization else path.read_bytes().decode()
            memo[name] = source_hash(header, config, memo, legacy_newline_normalization=legacy_newline_normalization)
        result.update(memo[name])
    return result.digest()


def flags(options):
    compile_flags = ['-O'+options['optimize_level'], '--npu-arch=dav-'+str(options['arch'])]
    if options['debug_info']:
        compile_flags += ['-g','-gdwarf-5','-gembed-source','-gline-tables-only']
    compile_flags += (options['bisheng_flags'] or []) + options['extra_bisheng_flags']
    return compile_flags, (options['linker_flags'] or []) + options['extra_linker_flags']


def cache_key(source, meta, *, legacy_newline_normalization=False):
    info, config = meta['compiler_info'], meta['config']
    compiler = Hash().update(info['version']).update(info['linker_version']).digest()
    compile_flags, link_flags = flags(meta['compiler_options'])
    return (Hash().update(config['extra_signature']).update(compiler)
            .update(' '.join(compile_flags)).update(' '.join(link_flags)).update('')
            .update(source_hash(source, config, legacy_newline_normalization=legacy_newline_normalization)).digest())


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def compiler_info(cann):
    compiler, linker = cann/'bin/bisheng', cann/'bin/ld.lld'
    return dict(path=str(compiler),linker_path=str(linker),
                version=subprocess.check_output([str(compiler),'--version'],text=True,stderr=subprocess.STDOUT),
                linker_version=subprocess.check_output([str(linker),'--version'],text=True,stderr=subprocess.STDOUT))


def make_guard(cann, cache):
    view = cache/'runtime-cann'
    view.mkdir(exist_ok=True)
    (view/'bin').mkdir(exist_ok=True)
    for source in cann.iterdir():
        target = view/source.name
        if source.name != 'bin' and not target.exists() and not target.is_symlink():
            target.symlink_to(source, target_is_directory=source.is_dir())
    for source in (cann/'bin').iterdir():
        target = view/'bin'/source.name
        if source.name in ('bisheng','ld.lld'):
            target.write_text('#!/bin/sh\n'
                'if [ "$#" -eq 1 ] && [ "$1" = "--version" ]; then\n'
                f'  exec {shlex.quote(str(source))} --version\nfi\n'
                'echo "NPU test: compilation disabled; prepare the missing kernel before reserving devices." >&2\n'
                'exit 78\n')
            target.chmod(0o755)
        elif not target.exists() and not target.is_symlink():
            target.symlink_to(source, target_is_directory=source.is_dir())
    return view


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot', type=Path, required=True)
    parser.add_argument('--profile-cache', type=Path, required=True)
    parser.add_argument('--cache', type=Path, required=True)
    parser.add_argument('--cann', type=Path, required=True)
    parser.add_argument('--verify-profiles-only', action='store_true')
    parser.add_argument('--require-ready', action='store_true')
    args = parser.parse_args()
    args.snapshot = args.snapshot.absolute()
    args.cache.mkdir(parents=True,exist_ok=True)
    ready = args.cache/'prepared.json'
    if args.require_ready:
        manifest = json.loads(ready.read_text())
        assert manifest['snapshot'] == str(args.snapshot), 'snapshot changed'
        assert manifest['extension_sha256'] == sha(next((args.snapshot/'deep_gemm').glob('_C*.so'))), 'extension changed'
        assert manifest['compiler_info'] == compiler_info(args.cann), 'compiler changed'
        for record in manifest['entries']:
            root = args.cache/'cache'/record['entry']
            meta = json.loads((root/'meta.json').read_text())
            assert (root/'.committed').is_file() and sha(root/'kernel.o') == record['sha256']
            assert cache_key((root/'kernel.asc').read_text(),meta) == record['entry'].split('.',1)[1], 'kernel inputs changed'
        print('READY: cached kernels and target inputs verified',flush=True)
        return
    profiles = sorted((args.profile_cache/'cache').glob('*/meta.json'))
    assert len(profiles) == 6, 'this BS512/EP16 run requires its complete six-entry successful profile'
    for path in profiles:
        meta = json.loads(path.read_text())
        assert cache_key((path.parent/'kernel.asc').read_text(),meta) == path.parent.name.split('.',1)[1], path
    print(f'Validated {len(profiles)} historical keys against DeepJIT cache identities',flush=True)
    if args.verify_profiles_only:
        return
    if ready.exists():
        ready.unlink()
    info = compiler_info(args.cann)
    view = make_guard(args.cann,args.cache)
    records=[]
    for path in profiles:
        source = (path.parent/'kernel.asc').read_text()
        meta = json.loads(path.read_text())
        meta['config']['python_library_root'] = str(args.snapshot/'deep_gemm')
        meta['config']['include_dirs'] = [str(args.snapshot/'deep_gemm/include')]
        current_version = re.search(r"__version__\s*=\s*['\"]([^'\"]+)", (args.snapshot/'deep_gemm/__init__.py').read_text())[1]
        meta['config']['extra_signature'] = current_version
        meta['compiler_info'] = info
        key = cache_key(source,meta)
        tag = path.parent.name.split('.',1)[0]
        entry = tag+'.'+key
        final = args.cache/'cache'/entry
        if not (final/'.committed').is_file():
            final.parent.mkdir(exist_ok=True)
            if entry == path.parent.name and info == json.loads(path.read_text())['compiler_info']:
                work = Path(tempfile.mkdtemp(prefix='reuse-',dir=args.cache))
                shutil.copytree(path.parent,work,dirs_exist_ok=True)
                (work/'meta.json').write_text(json.dumps(meta,indent=2))
                work.rename(final)
            else:
                work = Path(tempfile.mkdtemp(prefix='offline-',dir=args.cache))
                (work/'kernel.asc').write_text(source)
                compile_flags, link_flags = flags(meta['compiler_options'])
                compile_command = [info['path'],*compile_flags,'-I'+str(args.snapshot/'deep_gemm/include'),
                    '-I'+str(args.cann/'aarch64-linux/asc/include/adv_api'),str(work/'kernel.asc'),'-o',str(work/'kernel.rel.o')]
                link_command = [info['linker_path'],*link_flags,str(work/'kernel.rel.o'),'-o',str(work/'kernel.o')]
                print('OFFLINE COMPILE '+entry,flush=True)
                with (work/'build.log').open('w') as log:
                    for command in (compile_command,link_command):
                        log.write(shlex.join(command)+'\n');log.flush()
                        result = subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,timeout=180)
                        if result.returncode:
                            print(f'FAILED {entry}: {work}/build.log',flush=True)
                            raise SystemExit(result.returncode)
                meta['command'] = shlex.join(compile_command)+' && '+shlex.join(link_command)
                (work/'meta.json').write_text(json.dumps(meta,indent=2))
                (work/'kernel.rel.o').unlink()
                (work/'.committed').touch()
                work.rename(final)
        records.append(dict(entry=entry,sha256=sha(final/'kernel.o')))
    ready.write_text(json.dumps(dict(snapshot=str(args.snapshot),extension_sha256=sha(next((args.snapshot/'deep_gemm').glob('_C*.so'))),
        compiler_info=info,entries=records,runtime_cann=str(view),npu_initialized=False),indent=2))
    print('READY: offline preparation complete; runtime compilation is disabled',flush=True)


if __name__ == '__main__':
    main()
