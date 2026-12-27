"""Run the actual Explorer entry points against disposable user data."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

PACKAGE = Path(__file__).resolve().parents[2]
INSTALL, CHECK, REMOVE = '一键安装.cmd', '检查安装.cmd', '一键卸载.cmd'


@unittest.skipUnless(os.name == 'nt', 'Windows only')
class WindowsSetup(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='Context Handoff ')
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.files = self.home / '中文 & 安装 (x64) !'
        self.data = self.home / 'Data'
        self.codex = self.home / 'Codex'
        self.codex.mkdir()
        self.hooks = self.codex / 'hooks.json'
        self.files.mkdir()
        for name in (INSTALL, CHECK, REMOVE):
            shutil.copy2(PACKAGE/name, self.files)
        shutil.copytree(PACKAGE/'context-handoff', self.files/'context-handoff',
                        ignore=shutil.ignore_patterns('__pycache__'))
        self.env = dict(os.environ, LOCALAPPDATA=str(self.home/'Local'),
                        USERPROFILE=str(self.home), CODEX_HOME=str(self.codex),
                        CONTEXT_HANDOFF_HOME=str(self.data))
        self.env.pop('CODEX_THREAD_ID', None)
        self.env['PATH'] = str(Path(sys.executable).parent) + os.pathsep + self.env['PATH']

    def launch(self, name, code=0):
        result = subprocess.run([os.environ['COMSPEC'], '/d', '/c', name],
                                cwd=self.files, env=self.env, input=b'\r\n',
                                capture_output=True, timeout=90)
        message = (result.stdout + result.stderr).decode('utf8', 'replace')
        self.assertEqual(code, result.returncode, message)
        return message

    def test_install_upgrade_check_remove(self):
        other = {'hooks':{'Stop':[{'hooks':[{'type':'command','command':'echo other'}]}]}}
        self.hooks.write_text(json.dumps(other), encoding='utf8')
        self.launch(INSTALL)
        original = self.hooks.read_bytes()
        self.assertEqual(len(json.loads(original)['hooks']), 5)
        (self.data/'handoffs'/'saved.md').write_bytes(b'keep')
        config = self.data/'config.json'
        settings = json.loads(config.read_bytes())
        settings['mode'] = 'manual'
        config.write_text(json.dumps(settings), encoding='utf8')
        self.launch(INSTALL)
        self.assertEqual(self.hooks.read_bytes(), original)
        self.assertEqual(json.loads(config.read_bytes())['mode'], 'manual')
        self.assertIn('待处理', self.launch(CHECK, 3))
        self.assertEqual(self.hooks.read_bytes(), original)
        self.launch(REMOVE)
        self.assertEqual(json.loads(self.hooks.read_bytes()), other)
        self.assertFalse((self.data/'handoff.cmd').exists())
        self.assertFalse((self.codex/'skills/context-handoff/SKILL.md').exists())
        self.assertEqual((self.data/'handoffs/saved.md').read_bytes(), b'keep')
        self.assertEqual(json.loads(config.read_bytes())['mode'], 'manual')
        self.assertIn('无需卸载', self.launch(REMOVE))

    def test_missing_file(self):
        (self.files/'context-handoff/scripts/jobs.py').unlink()
        self.assertIn('安装包不完整', self.launch(INSTALL, 1))
        self.assertFalse(self.hooks.exists())
        self.assertFalse((self.data/'runtime.json').exists())

    def test_unpacked_wrapper_only(self):
        (self.files/'context-handoff/setup.cmd').unlink()
        self.assertIn('全部解压', self.launch(INSTALL, 1))

    def test_no_python(self):
        self.env['PATH'] = str(Path(os.environ['SystemRoot'])/'System32')
        self.env['ProgramFiles'] = str(self.home/'Empty')
        self.assertIn('Python 3.10', self.launch(INSTALL, 2))
        self.assertFalse(self.hooks.exists())

    def test_modified_installation(self):
        self.launch(INSTALL)
        user_file = self.data/'bin/bridge.py'
        user_file.write_bytes(b'# edited')
        self.assertIn('未覆盖', self.launch(INSTALL, 1))
        self.assertIn('被修改', self.launch(CHECK, 1))
        self.assertIn('已保留', self.launch(REMOVE))
        self.assertEqual(user_file.read_bytes(), b'# edited')
        self.assertFalse(self.hooks.exists())

    def test_check_before_install(self):
        self.assertIn('未检测到安装记录', self.launch(CHECK, 1))
        self.assertFalse(self.data.exists())

    def test_invalid_existing_hooks(self):
        self.hooks.write_bytes(b'{"hooks": "invalid"}')
        self.assertIn('格式不兼容', self.launch(INSTALL, 1))
        self.assertEqual(self.hooks.read_bytes(), b'{"hooks": "invalid"}')
        self.assertFalse((self.data/'runtime.json').exists())


if __name__ == '__main__':
    unittest.main(verbosity=2)
