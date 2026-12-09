"""源码部署的纯Git/文件核验工具；不导入或执行候选代码。"""
import json
import os
from pathlib import Path
import subprocess
import time
import uuid

REVISION = '84048d5e30531cd99e63d2253329a8bba417ebd0'
URL = 'https://github.com/LingquLab/DeepGEMM-Ascend.git'
SDK_REVISION = '365cb557d05ffa9d94e5d04b41596d08a3df0385'
PINS = {'deep-jit': '18fe520b0473fc45d32d2f0e86923da707de19ab',
        'magic_enum': 'b233b96e49d371bad00300f59b5ba581100b8745'}
SUB_URLS = {'deep-jit': 'https://github.com/deepseek-ai/DeepJIT.git',
            'magic_enum': 'https://github.com/Neargye/magic_enum.git'}


class Commands:
    def __init__(self, log, seconds):
        self.log = Path(log)
        self.deadline = time.monotonic() + seconds
        self.env = dict(os.environ, GIT_TERMINAL_PROMPT='0', GCM_INTERACTIVE='never', GIT_LFS_SKIP_SMUDGE='1')

    def run(self, argv, seconds=30, check=True):
        remaining = self.deadline - time.monotonic()
        assert remaining > 0, 'stage_deadline_reached'
        result = subprocess.run([str(x) for x in argv], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                env=self.env, timeout=min(seconds, remaining))
        with self.log.open('ab') as saved:
            saved.write(result.stdout)
            saved.write(result.stderr)
        if check:
            assert result.returncode == 0, 'command_failed_read_task_log'
        return result

    def git(self, root, *args, seconds=30, check=True, download=False):
        # 命令局部关闭hook/LFS，不写系统或用户级Git配置。
        argv = ['git', '-c', 'core.hooksPath=' + str(self.log.parent / 'disabled-hooks'),
                '-c', 'core.autocrlf=false', '-c', 'filter.lfs.process=',
                '-c', 'filter.lfs.smudge=', '-c', 'filter.lfs.required=false']
        if download:
            argv += ['-c', 'http.sslVerify=false', '-c', 'http.proxySSLVerify=false']
        return self.run(argv + ['-C', str(root)] + list(args), seconds, check)

    def text(self, root, *args):
        return self.git(root, *args).stdout.decode('utf-8').strip()


def verify_source(source, commands):
    source = Path(source)
    assert source.is_dir() and source.resolve() == source.absolute(), 'unsafe_source_path'
    assert (source / '.git').exists(), 'missing_git_metadata'
    head = commands.text(source, 'rev-parse', 'HEAD')
    assert head == REVISION, 'source_head_mismatch'
    assert not commands.text(source, 'status', '--porcelain', '--untracked-files=all', '--ignore-submodules=none'), 'source_dirty'
    pins = {}
    for name, pin in PINS.items():
        expected = commands.text(source, 'rev-parse', REVISION + ':third-party/' + name)
        child = source / 'third-party' / name
        assert child.resolve() == child.absolute(), 'unsafe_submodule_path'
        actual = commands.text(child, 'rev-parse', 'HEAD')
        assert expected == pin == actual, 'submodule_sha_mismatch'
        assert not commands.text(child, 'status', '--porcelain', '--untracked-files=all'), 'submodule_dirty'
        pins[name] = actual
    assert SDK_REVISION in (source / 'docs/pr3/README.md').read_text(encoding='utf-8'), 'sdk_readme_pin_mismatch'
    return dict(head=head, clean=True, submodules=pins, submodules_consistent=True)


def choose_candidate(base, commands, run_id):
    base = Path(base)
    assert base.absolute() == base.resolve(), 'deployment_root_has_symlink'
    candidate = base / 'deployments' / ('pr3-' + REVISION[:12]) / 'source'
    if candidate.exists():
        try:
            verify_source(candidate, commands)
            return candidate, True
        except (AssertionError, OSError, subprocess.SubprocessError, UnicodeError):
            candidate = base / 'deployments' / ('pr3-' + REVISION[:12] + '-' + run_id) / 'source'
    elif candidate.parent.exists():
        candidate = base / 'deployments' / ('pr3-' + REVISION[:12] + '-' + run_id) / 'source'
    assert not candidate.exists(), 'unique_candidate_already_exists'
    assert candidate.parent.absolute() == candidate.parent.resolve(), 'candidate_parent_has_symlink'
    candidate.parent.mkdir(parents=True, exist_ok=False)
    candidate.mkdir()
    return candidate, False


def populate(source, commands, bundles=None):
    source = Path(source)
    assert not list(source.iterdir()), 'new_candidate_not_empty'
    commands.run(['git', 'init', '--template=', str(source)])
    commands.git(source, 'remote', 'add', 'origin', URL)
    commands.git(source, 'fetch', '--no-tags', str(bundles['main']) if bundles else 'origin',
                 'HEAD' if bundles else REVISION, seconds=240, download=not bundles)
    commands.git(source, 'checkout', '--detach', REVISION)
    for name, pin in PINS.items():
        assert commands.text(source, 'rev-parse', REVISION + ':third-party/' + name) == pin
    if bundles:
        args = ['-c', 'protocol.file.allow=always']
        for name in PINS:
            args += ['-c', 'submodule.third-party/' + name + '.url=' + str(bundles[name])]
        commands.git(source, *args, 'submodule', 'update', '--init', '--',
                     'third-party/deep-jit', 'third-party/magic_enum', seconds=100)
        for name, url in SUB_URLS.items():
            commands.git(source / 'third-party' / name, 'remote', 'set-url', 'origin', url)
    else:
        commands.git(source, 'submodule', 'update', '--init', '--',
                     'third-party/deep-jit', 'third-party/magic_enum', seconds=240, download=True)
    return verify_source(source, commands)
