"""Acceptance checks for the unified file, permission, release and recovery workflows."""
import base64
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import zipfile
from contextlib import closing
import server
import backups
import onlyoffice


class UnifiedTest(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(server,'DB',self.root/'test.db'))
        self.enterContext(patch.dict(os.environ,{'STANDARD_ADMIN_PASSWORD':'unified-test-password','STANDARD_BACKUP_DIR':str(self.root/'backups')}))
        server.init();self.db=self.enterContext(server.connection())
        self.admin=dict(self.db.execute('SELECT * FROM users').fetchone())
        for i,role in enumerate(('editor','reviewer','reader')):
            self.call('users',{'username':role,'password':'unified-test-password','phone':'1380000010'+str(i),'role':role})
        self.users={r['username']:dict(r) for r in self.db.execute('SELECT * FROM users')}
        self.word=self.create('word','WORD')
        self.structured=self.create('structured','STRUCT')

    def call(self,path,data=None,user=None,query=None):
        self.db.execute('SAVEPOINT request')
        try:return server.route(self.db,user or self.admin,'GET' if data is None else 'POST','/api/'+path,query or {},data or {})
        except Exception:
            self.db.execute('ROLLBACK TO request');raise
        finally:self.db.execute('RELEASE request')

    def create(self,kind,number):
        return self.call('studio-projects',dict(number=number,title='机器人测试 '+number,directory_id=1,editor_type=kind,extended=False,body='原始正文 包含可靠性',standard_type='团体标准'))['id']

    def doc(self,did,user=None):return self.call('documents/'+str(did),user=user)
    def action(self,did,name,data,user=None):return self.call(f'documents/{did}/{name}',data,user)
    def phase(self,did,target):
        p=self.doc(did)['project']
        return self.action(did,'studio-stage',dict(target=target,expected_stage=p['stage'],revision=p['revision'],note='验收办理',deadline=(datetime.now(timezone.utc)+timedelta(days=1)).isoformat()))

    def publish(self,did):
        self.action(did,'studio-team',dict(user_id=self.users['reviewer']['id'],role='expert'))
        self.phase(did,'review')
        r=self.call(f'documents/{did}/studio')['rounds'][0]
        self.action(did,'studio-vote',dict(round_id=r['id'],decision='approve',note='确认满足要求'),self.users['reviewer'])
        self.phase(did,'approval');self.phase(did,'published')

    def test_file_types_share_search_and_current_structured_text(self):
        p=self.call(f'documents/{self.structured}/studio');c=p['clauses'][0]
        self.action(self.structured,'studio-lock',dict(id=c['id'],client_id='test'))
        self.action(self.structured,'studio-clause',dict(id=c['id'],client_id='test',revision=c['revision'],number=c['number'],title=c['title'],body='实时条款唯一检索词',html=''))
        result=self.call('documents',query={'q':'实时条款唯一检索词','offset':'0','limit':'20'})
        self.assertEqual([d['id'] for d in result['items']],[self.structured])
        result=self.call('documents',query={'offset':'0','limit':'1'})
        self.assertEqual(result['total'],2);self.assertEqual(len(result['items']),1)
        self.assertEqual(self.doc(self.word)['project']['editor_type'],'word')
        self.assertEqual(self.call('documents',user=self.users['reader']),[])

    def test_multilevel_acl_caps_and_download_independence(self):
        child=self.call('directories',dict(name='子目录',parent_id=1))['id']
        doc=self.doc(self.word)
        self.action(self.word,'studio-metadata',dict(number=doc['number'],title=doc['title'],directory_id=child))
        editor=self.users['editor']
        self.action(self.word,'studio-team',dict(user_id=editor['id'],role='drafter'))
        self.call('grants',dict(scope='directory',target_id=1,user_id=editor['id'],access='read',download=False))
        self.call('grants',dict(scope='document',target_id=self.word,user_id=editor['id'],access='edit',download=True))
        p=self.doc(self.word,editor)['permissions']
        self.assertTrue(p['read']);self.assertFalse(p['edit']);self.assertFalse(p['review']);self.assertFalse(p['download'])
        self.call('grants',dict(scope='directory',target_id=1,user_id=editor['id'],access='edit',download=True))
        self.assertTrue(self.doc(self.word,editor)['permissions']['edit'])
        self.call('grants',dict(scope='directory',target_id=child,user_id=editor['id'],access='deny'))
        with self.assertRaises(server.Error):self.doc(self.word,editor)
        with self.assertRaises(server.Error):self.call('directories',dict(id=1,name='循环',parent_id=child))
        with self.assertRaises(server.Error):self.call('directories',dict(id=child,action='delete'))
        self.call('directories',dict(id=child,name='重命名',parent_id=None))
        self.assertEqual(self.doc(self.word)['directory_id'],child)

    def test_metadata_validation_and_owner_transfer(self):
        self.call('metadata-fields',dict(name='issued_at',label='登记日期',kind='date',required=True))
        original=self.doc(self.word)
        with self.assertRaises(server.Error):self.action(self.word,'studio-metadata',dict(number='BAD',title='失败不写入',extra={'issued_at':'2026-13-90'}))
        self.assertEqual(self.doc(self.word)['number'],original['number'])
        self.action(self.word,'studio-metadata',dict(number='GOOD',title='维护后的标准',tags='机器人,适配',extra={'issued_at':'2026-12-08'},owner_id=self.users['editor']['id']))
        self.assertEqual(self.doc(self.word)['owner_id'],self.users['editor']['id'])
        self.assertEqual(len(self.call('documents',query={'tag':'适配','owner_id':str(self.users['editor']['id'])})),1)

    def test_word_attachment_replacement_restore_and_diff(self):
        original=self.doc(self.word)['current_version']
        issue=self.action(self.word,'issues',dict(title='试验方法',body='提供样例依据'))['id']
        self.action(self.word,'attachment',dict(expected_version=original,name='test.txt',data=base64.b64encode(b'first').decode(),label='V1',note='上传依据',purpose='样例数据',issue_id=issue))
        saved=self.doc(self.word);a=next(a for a in saved['attachments'] if a['version_id']==saved['current_version']);old=saved['current_version']
        self.action(self.word,'attachment',dict(expected_version=old,replace_id=a['id'],name='renamed.txt',data=base64.b64encode(b'second').decode(),label='V2',note='更新依据',purpose='测试方法说明',issue_id=issue))
        doc=self.doc(self.word);new=doc['current_version']
        self.assertEqual([a['name'] for a in doc['attachments'] if a['version_id']==new],['renamed.txt'])
        self.assertEqual(self.db.execute('SELECT data FROM attachments WHERE id=?',(a['id'],)).fetchone()[0],b'first')
        with self.assertRaises(server.Error):self.action(self.word,'attachment',dict(expected_version=old,name='stale.txt',data='YQ==',label='bad',note='stale'))
        self.action(self.word,'studio-restore',dict(version_id=old,revision=doc['project']['revision']))
        restored=self.doc(self.word);attachments=[a for a in restored['attachments'] if a['version_id']==restored['current_version']]
        self.assertEqual(attachments[0]['name'],'test.txt');self.assertEqual(attachments[0]['issue_id'],issue)
        self.assertNotEqual(restored['current_version'],old)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM versions WHERE doc_id=?',(self.word,)).fetchone()[0],5)

    def test_release_survives_private_revision_and_obsolete_relationship(self):
        self.publish(self.word);reader=self.users['reader']
        released=self.doc(self.word)['release_version']
        self.phase(self.word,'drafting')
        self.action(self.word,'save',dict(expected_version=self.doc(self.word)['current_version'],label='V-secret',note='内部新稿',body='未公开保密内容'))
        rows=self.call('documents',user=reader)
        self.assertTrue(rows[0]['release_only']);self.assertEqual(rows[0]['current_version'],released)
        self.assertEqual(self.call('documents',user=reader,query={'q':'未公开保密'}),[])
        release=self.call('studio-releases',user=reader,query={'doc_id':str(self.word)})
        self.assertNotIn('未公开',release['body'])
        with self.assertRaises(server.Error):self.doc(self.word,reader)
        doc=server.studio.export_document(server,self.db,reader,self.word,'docx',str(released))
        payload,_=server.studio.export(server,self.db,reader,doc,'docx',str(released))
        self.assertIn('原始正文',server.extract('old.docx',payload))
        self.phase(self.word,'review');r=self.call(f'documents/{self.word}/studio')['rounds'][0]
        self.action(self.word,'studio-vote',dict(round_id=r['id'],decision='approve',note='二次确认'),self.users['reviewer']);self.phase(self.word,'approval');self.phase(self.word,'published')
        replacement=self.create('word','REPLACEMENT');self.publish(replacement)
        self.action(self.word,'studio-obsolete',dict(note='新版替代',replacement_id=replacement))
        release=self.call('studio-releases',user=reader,query={'doc_id':str(self.word)})
        self.assertTrue(release['obsolete']);self.assertEqual(release['replacement_id'],replacement)
        self.assertFalse(self.doc(self.word)['can_edit'])

    def test_complete_backup_restores_files_config_and_permissions(self):
        self.call('grants',dict(scope='document',target_id=self.word,user_id=self.users['reader']['id'],access='read',download=False))
        data=onlyoffice.make_docx('备份中的 Word 原件')
        self.action(self.word,'office-upload',dict(name='source.docx',data=base64.b64encode(data).decode(),expected_version=self.doc(self.word)['current_version'],label='BACKUP',note='恢复演练'))
        self.db.execute("INSERT INTO platform_settings VALUES('backup-policy',?)",(json.dumps({'enabled':True,'hours':24}),));self.db.commit()
        record=backups.create(server)
        self.assertEqual(record['verification']['status'],'passed')
        target=self.root/'recovered.db';backups.restore(server,backups.resolve(server,record['name']),target)
        with closing(sqlite3.connect(target)) as restored:
            self.assertEqual(restored.execute('SELECT COUNT(*) FROM documents').fetchone()[0],2)
            self.assertEqual(restored.execute('SELECT data FROM office_files ORDER BY version_id DESC LIMIT 1').fetchone()[0],data)
            self.assertEqual(restored.execute('SELECT download FROM grants').fetchone()[0],0)
            self.assertTrue(json.loads(restored.execute("SELECT value FROM platform_settings WHERE key='backup-policy'").fetchone()[0])['enabled'])
            self.assertEqual(restored.execute('SELECT COUNT(*) FROM sessions').fetchone()[0],0)
        with self.assertRaises(RuntimeError):backups.restore(server,backups.resolve(server,record['name']),target)
        backups.tick(server)
        self.assertEqual(len(list((self.root/'backups').glob('*.zip'))),1)

    def test_audit_pagination_filters_and_roles(self):
        for i in range(215):server.audit(self.db,self.admin,'验收日志',self.word,str(i))
        result=self.call('audit',query={'q':'WORD','limit':'50','offset':'200'})
        self.assertGreaterEqual(result['total'],215);self.assertTrue(result['items'])
        with self.assertRaises(server.Error):self.call('audit',user=self.users['reader'])
        with self.assertRaises(server.Error):self.call('user-role',dict(user_id=self.admin['id'],role='reader'))
        self.call('user-role',dict(user_id=self.users['editor']['id'],role='admin'))
        self.call('user-role',dict(user_id=self.admin['id'],role='reader'))

    def test_restore_recovers_durable_word_autosave_and_clears_stale_session(self):
        vid=self.doc(self.word)['current_version'];source=onlyoffice.make_docx('source');saved=onlyoffice.make_docx('故障发生前最后一次回写')
        self.db.execute("INSERT INTO office_sessions(key,doc_id,version_id,user_id,state,source,saved,created,updated) VALUES('recovery',?,?,?,'editing',?,?,?,?)",(self.word,vid,self.admin['id'],source,saved,server.now(),server.now()))
        self.db.commit();record=backups.create(server);target=self.root/'recover-autosave.db'
        backups.restore(server,backups.resolve(server,record['name']),target)
        with closing(sqlite3.connect(target)) as recovered:
            row=recovered.execute('SELECT v.body,f.data FROM documents d JOIN versions v ON v.id=d.current_version JOIN office_files f ON f.version_id=v.id WHERE d.id=?',(self.word,)).fetchone()
            self.assertEqual(row[0],'故障发生前最后一次回写');self.assertEqual(row[1],saved)
            self.assertEqual(recovered.execute("SELECT state FROM office_sessions WHERE key='recovery'").fetchone()[0],'committed')
        self.assertEqual(self.doc(self.word)['current_version'],vid)

    def test_beijing_date_filters_and_subtree_depth(self):
        for stamp in ('2026-12-07T15:59:59+00:00','2026-12-07T16:00:00+00:00','2026-12-08T15:59:59+00:00','2026-12-08T16:00:00+00:00'):
            self.db.execute('INSERT INTO audit(actor,action,doc_id,detail,created) VALUES(?,?,?,?,?)',('admin','跨日验收',self.word,stamp,stamp))
        result=self.call('audit',query={'q':'跨日验收','from':'2026-12-08','to':'2026-12-08'})
        self.assertEqual(result['total'],2)
        self.db.execute('UPDATE documents SET updated=? WHERE id=?',('2026-12-07T16:30:00+00:00',self.word))
        self.assertIn(self.word,[d['id'] for d in self.call('documents',query={'from':'2026-12-08','to':'2026-12-08'})])
        parent=None
        for i in range(9):parent=self.call('directories',dict(name='深度'+str(i),parent_id=parent))['id']
        subtree=self.call('directories',dict(name='待移动子树'))['id']
        child=self.call('directories',dict(name='子树叶子',parent_id=subtree))['id']
        with self.assertRaises(server.Error):self.call('directories',dict(id=subtree,name='待移动子树',parent_id=parent))
        with self.assertRaises(server.Error):self.call('directories',dict(id=str(subtree),name='待移动子树',parent_id=str(child)))

    def test_http_preview_download_permissions_and_full_audit_export(self):
        import csv
        import http.cookiejar
        from http.server import ThreadingHTTPServer
        import threading
        import urllib.request
        import urllib.error
        self.action(self.word,'attachment',dict(expected_version=self.doc(self.word)['current_version'],name='proof.txt',data=base64.b64encode('可预览的证明材料'.encode()).decode(),label='HTTP',note='下载权限验收'))
        self.call('grants',dict(scope='document',target_id=self.word,user_id=self.users['reader']['id'],access='read',download=False))
        for i in range(215):server.audit(self.db,self.admin,'HTTP审计',self.word,str(i))
        self.db.commit();httpd=ThreadingHTTPServer(('127.0.0.1',0),server.Handler);httpd.attempts={}
        threading.Thread(target=httpd.serve_forever,daemon=True).start()
        self.addCleanup(httpd.server_close);self.addCleanup(httpd.shutdown)
        client=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        base='http://127.0.0.1:'+str(httpd.server_port)
        def request(path,data=None):
            req=urllib.request.Request(base+path,data=json.dumps(data).encode() if data is not None else None,headers={'Content-Type':'application/json','X-Requested-With':'StandardsPlatform'})
            try:
                with client.open(req) as response:return response.status,response.read(),dict(response.headers)
            except urllib.error.HTTPError as response:return response.code,response.read(),dict(response.headers)
        policy=json.loads(request('/api/policies')[1])
        def login(name):self.assertEqual(request('/api/login',{**policy,'accepted':True,'username':name,'password':'unified-test-password'})[0],200)
        login('reader');doc=self.doc(self.word);a=doc['attachments'][-1]
        query=f'?doc_id={self.word}&version_id={doc["current_version"]}&attachment_id={a["id"]}'
        self.assertEqual(request('/api/download'+query)[0],403)
        status,payload,headers=request('/api/attachment-preview'+query)
        self.assertEqual(status,200);self.assertIn('可预览',payload.decode());self.assertTrue(headers['Content-Type'].startswith('text/plain'))
        self.assertEqual(request('/api/studio-export?doc_id='+str(self.word)+'&format=docx')[0],403)
        self.assertEqual(request('/api/audit-export')[0],403)
        login('admin')
        status,payload,_=request('/api/audit-export?q=HTTP')
        self.assertEqual(status,200)
        self.assertEqual(len(list(csv.reader(io.StringIO(payload.decode('utf-8-sig'))))),216)
        status,payload,_=request('/api/backups',{'action':'create'})
        self.assertEqual(status,200);name=json.loads(payload)['name']
        status,payload,_=request('/api/backup-download?name='+name)
        self.assertEqual(status,200);self.assertTrue(zipfile.is_zipfile(io.BytesIO(payload)))
