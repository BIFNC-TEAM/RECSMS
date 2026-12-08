import os
from datetime import datetime,timedelta,timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import lifecycle
import onlyoffice
import server
import json
from urllib.parse import urlparse,parse_qs


class LifecycleTest(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(server, 'DB', Path(folder) / 'test.db'))
        self.enterContext(patch.dict(os.environ, {'STANDARD_ADMIN_PASSWORD': 'cycle-test-password'}))
        server.init()
        self.db = self.enterContext(server.connection())
        self.admin = dict(self.db.execute('SELECT * FROM users').fetchone())
        for name, role in [('alice','editor'),('bob','editor'),('reviewer','reviewer'),('reader','reader')]:
            self.call(self.admin, 'users', {'username':name,'role':role,'password':'test-password-2026','phone':{'alice':'13900000001','bob':'13900000002','reviewer':'13900000003','reader':'13900000004'}[name]})
        self.users = {r['username']:dict(r) for r in self.db.execute('SELECT * FROM users')}
        self.alice, self.bob = self.users['alice'], self.users['bob']
        self.id = self.call(self.alice, 'documents', {'number':'CYCLE-1','title':'统一 Word 评审测试','directory_id':1,'label':'V0.1','note':'首次编制','body':'基础正文'})['id']

    def call(self, user, path, data=None):
        return server.route(self.db,user,'GET' if data is None else 'POST','/api/'+path,{},data or {})

    def doc(self):
        return self.call(self.admin, f'documents/{self.id}')

    def action(self,user,action,**data):
        return self.call(user, f'documents/{self.id}/{action}',data)

    def phase(self,target):
        p=self.doc()['project']
        return self.action(self.admin,'studio-stage',target=target,note='测试阶段切换',revision=p['revision'],expected_stage=p['stage'],deadline=(datetime.now(timezone.utc)+timedelta(days=1)).isoformat())

    def team(self,name,role):
        self.action(self.admin,'studio-team',user_id=self.users[name]['id'],role=role)

    def approve(self):
        p=self.call(self.admin,f'documents/{self.id}/studio')
        self.action(self.users['reviewer'],'studio-vote',round_id=p['rounds'][0]['id'],decision='approve',note='满足要求')
        self.phase('approval')
        self.phase('published')

    def save(self,user,label):
        return self.action(user,'save',expected_version=self.doc()['current_version'],label=label,note='共同修订',body='更新正文 '+label)

    def denied(self,user,action,status,**data):
        with self.assertRaises(server.Error) as result:
            self.action(user,action,**data)
        self.assertEqual(result.exception.status,status)

    def test_shared_edit_review_release_and_next_round(self):
        self.team('bob','drafter');self.team('reviewer','expert')
        self.assertTrue(self.doc()['can_edit'])
        self.assertTrue(self.call(self.bob,f'documents/{self.id}')['can_edit'])
        self.save(self.bob,'V1')
        self.phase('review')
        self.assertFalse(self.doc()['can_edit'])
        self.denied(self.bob,'save',403,expected_version=self.doc()['current_version'],label='forbidden',note='no',body='no')
        self.approve();release=self.doc()['release_version']
        before=dict(self.db.execute('SELECT * FROM versions WHERE id=?',(release,)).fetchone())
        self.phase('drafting');self.save(self.bob,'V2')
        self.assertEqual(dict(self.db.execute('SELECT * FROM versions WHERE id=?',(release,)).fetchone()),before)
        self.assertEqual(self.doc()['release_version'],release)
        for action in ['fork','merge','archive-branch','delete-version','cycle-settings','transition','next-cycle']:
            self.denied(self.admin,action,410)

    def test_onlyoffice_shared_room_and_frozen_review_permissions(self):
        self.team('bob','drafter');self.team('reviewer','expert')
        config={'public_url':'http://127.0.0.1:8080','internal_url':'http://127.0.0.1:8080','platform_url':'http://127.0.0.1:8765','secret':'test-secret-at-least-thirty-two-characters'}
        with patch.object(onlyoffice,'ready',return_value=config),patch.object(onlyoffice,'download',return_value=b'true'):
            a=self.action(self.alice,'office-open');b=self.action(self.bob,'office-open')
            self.assertEqual(a['key'],b['key']);self.assertFalse(a['config']['document']['permissions']['edit'])
            self.assertTrue(a['config']['document']['permissions']['review'])
            self.assertTrue(a['config']['editorConfig']['customization']['review']['trackChanges'])
            with self.assertRaises(server.Error): self.phase('review')
            self.db.execute("UPDATE office_sessions SET state='committed'")
            self.phase('review')
            self.assertFalse(self.action(self.bob,'office-open')['writable'])
            self.assertFalse(self.action(self.admin,'office-open')['writable'])

    def test_legacy_migration_preserves_materials_and_removes_parallel_editing(self):
        other=self.call(self.alice,'documents',{'number':'OLD-COPY','title':'旧资料','directory_id':1,'label':'W1','note':'迁移前','body':'不可丢失的旧内容'})['id']
        self.db.execute('INSERT INTO work_copies(copy_doc_id,parent_doc_id,base_version_id) VALUES(?,?,?)',(other,self.id,self.doc()['current_version']))
        self.db.execute("UPDATE documents SET state='approved' WHERE id=?",(self.id,))
        self.db.execute('DELETE FROM lifecycle_migrations')
        self.db.commit()
        server.init()
        self.assertEqual(self.doc()['state'],'public')
        self.assertEqual(self.doc()['legacy_materials'][0]['id'],other)
        self.assertFalse(self.call(self.admin,f'documents/{other}')['can_edit'])
        visible=self.call(self.admin,'documents')
        self.assertEqual([d['id'] for d in visible],[self.id])
        self.assertEqual(self.call(self.admin,f'documents/{other}')['versions'][0]['body'],'不可丢失的旧内容')
        server.init()
        self.assertEqual(self.db.execute('SELECT count(*) FROM legacy_materials').fetchone()[0],1)

    def test_signed_office_save_and_frozen_publication(self):
        self.team('reviewer','expert')
        config={'public_url':'http://127.0.0.1:8080','internal_url':'http://127.0.0.1:8080','platform_url':'http://127.0.0.1:8765','secret':'test-secret-at-least-thirty-two-characters'}
        with patch.object(onlyoffice,'ready',return_value=config),patch.object(onlyoffice,'download',return_value=b'true'):
            opened=self.action(self.admin,'office-open')
        self.db.commit()
        payload={'key':opened['key'],'status':2,'url':'http://127.0.0.1:8080/result.docx'}
        token=onlyoffice.sign({'payload':payload,'operation':'callback'},config['secret'])
        content=onlyoffice.make_docx('送审前完整修订正文')
        with patch.object(onlyoffice,'ready',return_value=config),patch.object(onlyoffice,'download',return_value=content):
            onlyoffice.callback(server,self.db,payload,'Bearer '+token)
        self.phase('review');self.approve()
        release=self.doc()['release_version']
        self.assertEqual(self.db.execute('SELECT data FROM office_files WHERE version_id=?',(release,)).fetchone()[0],content)
        self.phase('drafting')
        self.assertEqual(self.db.execute('SELECT data FROM office_files WHERE version_id=?',(self.doc()['current_version'],)).fetchone()[0],content)

    def test_review_deadline_and_task_handling(self):
        self.team('reviewer','expert');self.phase('review')
        task=next(t for t in self.call(self.users['reviewer'],'todos') if t['kind']=='review')
        self.call(self.users['reviewer'],'todos',{'id':task['id']})
        self.assertFalse(next(t for t in self.call(self.users['reviewer'],'todos') if t['id']==task['id'])['handled'])
        self.db.execute("UPDATE standard_rounds SET deadline='2000-01-01T00:00:00+00:00'")
        self.denied(self.users['reviewer'],'studio-vote',409,round_id=task['related_id'],decision='approve',note='too late')
        self.phase('drafting')
        self.assertTrue(next(t for t in self.call(self.users['reviewer'],'todos') if t['id']==task['id'])['handled'])
        self.phase('review');self.approve()

    def test_forcesave_persists_while_editor_open_and_recovers_cached_source(self):
        config={'public_url':'http://127.0.0.1:8080','internal_url':'http://127.0.0.1:8080','platform_url':'http://127.0.0.1:8765','secret':'test-secret-at-least-thirty-two-characters'}
        with patch.object(onlyoffice,'ready',return_value=config),patch.object(onlyoffice,'download',return_value=b'true'):
            opened=self.action(self.admin,'office-open')
        original=self.doc()['current_version'];count=len(self.doc()['versions'])
        self.db.execute('INSERT INTO office_settings VALUES(1,?)',(json.dumps(config),))
        self.db.commit()
        content=onlyoffice.make_docx('实时回写内容——窗口尚未关闭')
        payload={'key':opened['key'],'status':6,'url':'http://127.0.0.1:8080/live.docx'}
        token=onlyoffice.sign({'payload':payload,'operation':'callback'},config['secret'])
        with patch.object(onlyoffice,'ready',return_value=config),patch.object(onlyoffice,'download',return_value=content):
            onlyoffice.callback(server,self.db,payload,'Bearer '+token)
        self.db.commit()
        doc=self.doc()
        self.assertEqual(doc['session']['state'],'editing')
        self.assertEqual(doc['current_version'],original)
        self.assertEqual(len(doc['versions']),count)
        self.assertIn('窗口尚未关闭',doc['working_body'])
        self.assertTrue(doc['last_saved_at']);self.assertEqual(doc['autosave_seconds'],5)
        with patch.object(onlyoffice,'ready',return_value=config),patch.object(onlyoffice,'download',return_value=b'true'):
            preview=self.action(self.admin,'office-open',version_id=original,view=True,working=True)
        preview_query={k:v[0] for k,v in parse_qs(urlparse(preview['config']['document']['url']).query).items()}
        with patch.object(onlyoffice,'ready',return_value=config):
            self.assertEqual(onlyoffice.file(server,self.db,preview_query),content)
        self.assertNotEqual(preview['key'],opened['key'])
        self.assertEqual(preview['config']['editorConfig']['customization']['review']['reviewDisplay'],'final')
        self.assertEqual(preview['config']['editorConfig']['customization']['reviewDisplay'],'final')
        self.assertFalse(preview['writable'])
        self.db.commit()

        query={k:v[0] for k,v in parse_qs(urlparse(opened['config']['document']['url']).query).items()}
        with patch.object(onlyoffice,'ready',return_value=config):
            self.assertEqual(onlyoffice.file(server,self.db,query),content)
        matches=server.route(self.db,self.admin,'GET','/api/documents',{'q':'窗口尚未关闭'},{})
        self.assertEqual([d['id'] for d in matches],[self.id])
        with patch.object(onlyoffice,'request_save',side_effect=OSError('fixture offline')):
            onlyoffice.autosave_once(server)
        self.assertTrue(self.doc()['session']['last_error'])
        self.assertEqual(self.db.execute('SELECT saved FROM office_sessions WHERE key=?',(opened['key'],)).fetchone()[0],content)
        with patch.object(onlyoffice,'request_save',return_value=4) as request:
            onlyoffice.autosave_once(server)
            request.assert_called_once()
        self.assertEqual(self.doc()['session']['last_error'],'')


if __name__=='__main__':
    unittest.main()
