#!/usr/bin/env python3
"""复用成功运行保存的输入，在CPU上准备DeepJIT缓存；不导入torch或初始化NPU。

先校验历史缓存键与当前DeepJIT算法一致，再为目标快照重新计算依赖、编译和
原子发布缓存。runtime-cann只给编译器命令加禁止编译的包装，不安装CANN。
"""
import hashlib
import json
from pathlib import Path
import re
import shlex
import subprocess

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
