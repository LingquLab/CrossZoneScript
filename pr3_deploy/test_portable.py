"""本地临时Git仓库验证离线分发、SHA核对及脏候选保护；无网络/设备访问。"""
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import portable


class OfflineDeployment(unittest.TestCase):
    def test_bundle_roundtrip_and_dirty_candidate_is_preserved(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            log = root / 'test.log'
            commands = portable.Commands(log, 90)

            def repository(path):
                path.mkdir()
                commands.run(['git', 'init', '--template=', str(path)])
                commands.git(path, 'config', 'user.name', 'Codex')
                commands.git(path, 'config', 'user.email', 'codex@openai.com')

            def commit(path):
                commands.git(path, 'add', '.')
                commands.git(path, 'commit', '-m', '本地部署验证夹具')
                return commands.text(path, 'rev-parse', 'HEAD')

            pins, bundles = {}, {}
            for name in portable.PINS:
                child = root / name
                repository(child)
                (child / 'fixture.txt').write_text(name, encoding='utf-8')
                pins[name] = commit(child)
                bundles[name] = root / (name + '.bundle')
                commands.git(child, 'bundle', 'create', str(bundles[name]), 'HEAD')
            origin = root / 'origin'
            repository(origin)
            (origin / 'docs/pr3').mkdir(parents=True)
            (origin / 'docs/pr3/README.md').write_text(portable.SDK_REVISION, encoding='utf-8')
            (origin / '.gitmodules').write_text(''.join(
                '[submodule "third-party/' + name + '"]\n\tpath = third-party/' + name +
                '\n\turl = ' + portable.SUB_URLS[name] + '\n' for name in pins), encoding='utf-8')
            commands.git(origin, 'add', '.')
            for name, sha in pins.items():
                commands.git(origin, 'update-index', '--add', '--cacheinfo', '160000,' + sha + ',third-party/' + name)
            commands.git(origin, 'commit', '-m', '本地部署验证夹具')
            revision = commands.text(origin, 'rev-parse', 'HEAD')
            bundles['main'] = root / 'main.bundle'
            commands.git(origin, 'bundle', 'create', str(bundles['main']), 'HEAD')
            base = root / 'target'
            base.mkdir()
            with patch.object(portable, 'REVISION', revision), patch.object(portable, 'PINS', pins):
                candidate, reused = portable.choose_candidate(base, commands, 'first')
                self.assertFalse(reused)
                proof = portable.populate(candidate, commands, bundles)
                self.assertEqual(proof['head'], revision)
                self.assertEqual(proof['submodules'], pins)
                same, reused = portable.choose_candidate(base, commands, 'second')
                self.assertEqual(same, candidate)
                self.assertTrue(reused)
                (candidate / 'external-work.txt').write_text('preserve', encoding='utf-8')
                other, reused = portable.choose_candidate(base, commands, 'third')
                self.assertNotEqual(other, candidate)
                self.assertFalse(reused)
                self.assertEqual((candidate / 'external-work.txt').read_text(), 'preserve')


if __name__ == '__main__':
    unittest.main()
