from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from gitops import operate
from gitdata import _git, _status


class Operations(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root/'demo'
        self.repo.mkdir()
        for args in (['init','-q','-b','main'],['config','user.name','Tester'],
                     ['config','user.email','test@example.com'],['config','core.autocrlf','false'],
                     ['config','commit.gpgSign','false'],['config','core.hooksPath','NUL']):
            _git(self.repo,*args)
        self.file = self.repo/'功能 [1].txt'
        self.file.write_bytes(b'one\n')

    def preview(self, action, path=None):
        return operate(self.root, dict(action=action,repo='demo',path=path or self.file.name,message='test'), 'thread1')

    def execute(self,action):
        return operate(self.root,{'ticket':self.preview(action)['ticket']},'thread1')

    def test_stage_and_restore(self):
        self.execute('stage')
        self.execute('unstage')
        self.assertTrue(self.file.exists())
        self.execute('stage')
        self.execute('commit')
        self.assertEqual(_status(self.repo)[1],{})
        self.file.write_bytes(b'two\n')
        self.execute('stage')
        self.execute('unstage')
        self.assertEqual(_status(self.repo)[1][self.file.name],' M')
        self.execute('restore')
        self.assertEqual(self.file.read_bytes(),b'one\n')
        backup=next((self.repo/'.git/better-sidebar-backups').glob('*.bak'))
        self.assertEqual(backup.read_bytes(),b'two\n')

    def test_preview_and_replay(self):
        ticket={'ticket':self.preview('stage')['ticket']}
        self.assertEqual(_status(self.repo)[1][self.file.name],'??')
        self.assertRaises(ValueError,operate,self.root,ticket,'another')
        self.file.write_bytes(b'changed\n')
        self.assertRaises(ValueError,operate,self.root,ticket,'thread1')
        self.assertRaises(ValueError,operate,self.root,ticket,'thread1')
        self.assertRaises(ValueError,self.preview,'stage','../a')
        self.assertRaises(ValueError,self.preview,'restore')
        self.assertRaises(ValueError,self.preview,'push')
        self.assertRaises(ValueError,self.preview,'unknown')

    def test_commit_protects_new_staged_contents(self):
        self.execute('stage')
        ticket={'ticket':self.preview('commit')['ticket']}
        self.file.write_bytes(b'different\n')
        self.execute('stage')
        self.assertRaises(ValueError,operate,self.root,ticket,'thread1')

    def test_push_plan_without_network(self):
        self.execute('stage')
        self.execute('commit')
        _git(self.repo,'remote','add','origin','https://example.org/test.git')
        _git(self.repo,'update-ref','refs/remotes/origin/main','HEAD')
        _git(self.repo,'branch','--set-upstream-to=origin/main','main')
        self.file.write_bytes(b'changed\n')
        self.execute('stage')
        self.execute('commit')
        with patch('gitops._run') as run:
            self.execute('push')
            command=run.call_args.args[0][3]
            self.assertEqual(command[0],'push')
            self.assertTrue(command[-1].endswith(':refs/heads/main'))
            self.assertNotIn('--force',command)
