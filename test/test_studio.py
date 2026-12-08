import base64
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from datetime import datetime, timedelta, timezone
import zipfile
import xml.etree.ElementTree as ET
import server
import standard_content


class StudioTest(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(server, 'DB', Path(folder) / 'studio.db'))
        self.enterContext(patch.dict(os.environ, {'STANDARD_ADMIN_PASSWORD':'studio-test-password'}))
        server.init()
        self.db = self.enterContext(server.connection())
        self.admin = dict(self.db.execute('SELECT * FROM users').fetchone())
        for i, (name, role) in enumerate([('drafter','editor'),('expert','reviewer'),('reader','reader')]):
            self.call(self.admin, 'users', {'username':name,'role':role,'phone':'1380000000'+str(i),'password':'studio-test-password'})
        self.users = {r['username']:dict(r) for r in self.db.execute('SELECT * FROM users')}
        self.id = self.call(self.admin, 'studio-projects', {'title':'机器人系统可靠性要求','number':'T/TEST 001','directory_id':1,'standard_type':'团体标准'})['id']
        self.phase('planning')

    def call(self, user, path, data=None):
        # HTTP requests roll back failed writes; exercise the same transaction boundary.
        if data is not None and path.endswith(('/attachment','/delete-attachment')):
            data={'expected_version':self.doc()['current_version'],**data}
        self.db.execute('SAVEPOINT request')
        try:
            result = server.route(self.db, user, 'GET' if data is None else 'POST', '/api/'+path, {}, data or {})
        except Exception:
            self.db.execute('ROLLBACK TO request')
            raise
        finally:
            self.db.execute('RELEASE request')
        return result

    def action(self, action, user=None, **data):
        return self.call(user or self.admin, f'documents/{self.id}/studio-'+action, data)

    def state(self, user=None):
        return self.call(user or self.admin, f'documents/{self.id}/studio')

    def doc(self):
        return self.call(self.admin, f'documents/{self.id}')

    def phase(self, target, **data):
        p = self.state()
        return self.action('stage', target=target, note='完成本阶段核查', revision=p['revision'], expected_stage=p['stage'], **data)

    def team(self, name, role):
        self.action('team', user_id=self.users[name]['id'], role=role)

    def fill(self):
        for c in self.state()['clauses']:
            self.action('lock', id=c['id'], client_id='window-a')
            self.action('clause', id=c['id'], client_id='window-a', revision=c['revision'], number=c['number'], title=c['title'], html='<p>系统应满足<b>可靠性</b>要求。</p><table><tr><th>项目</th><th>要求</th></tr><tr><td>可用率</td><td>99%</td></tr></table>')
            self.action('lock', id=c['id'], client_id='window-a', release=True)

    def test_complete_review_release_and_revision(self):
        self.team('drafter','drafter'); self.team('expert','expert')
        self.phase('drafting')
        with self.assertRaises(server.Error):
            self.phase('consultation')  # Blank clauses cannot enter consultation.
        self.fill(); self.phase('consultation')
        doc = self.doc(); clause = self.state()['clauses'][1]
        issue = self.call(self.users['expert'],f'documents/{self.id}/issues',{'clause_id':clause['id'],'title':'确认范围','body':'请确认适用边界'})['id']
        with self.assertRaises(server.Error):
            self.phase('review')
        self.call(self.admin,f'documents/{self.id}/issue-state',{'issue_id':issue,'state':'closed','disposition':'不采纳','body':'范围已经限定于实验环境，保留原文。'})
        deadline = (datetime.now(timezone.utc)+timedelta(days=1)).isoformat()
        self.phase('review', deadline=deadline)
        review = self.state()['rounds'][0]
        self.assertEqual(review['version_id'], doc['current_version'])
        with self.assertRaises(server.Error):
            self.phase('approval')
        with self.assertRaises(server.Error):
            self.team('reader','expert')
        self.action('vote', self.users['expert'], round_id=review['id'],decision='approve',note='技术内容满足要求，同意报批。')
        with self.assertRaises(server.Error):
            self.action('vote', self.users['expert'], round_id=review['id'],decision='reject',note='不可覆盖')
        self.phase('approval'); self.phase('published')
        release = self.doc()['release_version']
        saved = self.db.execute('SELECT content FROM standard_snapshots WHERE version_id=?',(release,)).fetchone()[0]
        self.assertEqual(self.state(self.users['reader'])['stage'],'published')
        with self.assertRaises(server.Error):
            self.action('lock',id=clause['id'],client_id='frozen')
        self.phase('drafting')
        public=server.route(self.db,self.users['reader'],'GET','/api/studio-releases',{'doc_id':str(self.id)},{})
        self.assertEqual(public['version_id'],release)
        with self.assertRaises(server.Error):
            self.state(self.users['reader'])
        self.assertEqual(server.studio.export_document(server,self.db,self.users['reader'],self.id,'docx',release)['id'],self.id)
        with self.assertRaises(server.Error):
            server.studio.export_document(server,self.db,self.users['reader'],self.id,'csv',release)
        self.action('metadata',number='T/TEST 002',title='修订后的名称',standard_type='团体标准')
        release_xml,_=server.studio.export(server,self.db,self.admin,self.doc(),'xml',release)
        self.assertEqual(ET.fromstring(release_xml).get('title'),'机器人系统可靠性要求')
        self.fill()
        self.assertEqual(self.db.execute('SELECT content FROM standard_snapshots WHERE version_id=?',(release,)).fetchone()[0],saved)
        self.assertEqual(self.doc()['release_version'],release)
        csv, _ = server.studio.export(server,self.db,self.admin,self.doc(),'csv')
        self.assertIn('不采纳',csv.decode('utf-8-sig'))

    def test_roles_locks_conflicts_and_legacy_bypass(self):
        self.team('drafter','drafter'); self.team('expert','observer'); self.phase('drafting')
        with self.assertRaises(server.Error) as error:
            self.state(self.users['reader'])
        self.assertEqual(error.exception.status,403)
        c = self.state()['clauses'][0]
        self.action('lock',self.users['drafter'],id=c['id'],client_id='one')
        for user, client in [(self.admin,'other'),(self.users['drafter'],'another-window'),(self.users['expert'],'observer')]:
            with self.assertRaises(server.Error):
                self.action('lock',user,id=c['id'],client_id=client)
        self.action('clause',self.users['drafter'],id=c['id'],client_id='one',revision=c['revision'],number='',title='前言',body='已修改正文')
        with self.assertRaises(server.Error):
            self.action('clause',self.users['drafter'],id=c['id'],client_id='one',revision=c['revision'],number='',title='前言',body='过期稿')
        with self.assertRaises(server.Error):
            self.call(self.users['expert'],f'documents/{self.id}/issues',{'title':'越权','body':'观察员不能写意见'})
        for action in ['save','collab','office-open','transition','metadata']:
            with self.assertRaises(server.Error):
                self.call(self.admin,f'documents/{self.id}/'+action,{'body':'越过结构化流程'})
        self.db.execute('UPDATE standard_locks SET expires=0')
        self.action('lock',id=c['id'],client_id='new-owner')
        self.assertTrue(self.state()['can_edit'])
        unchanged=self.action('presence',revision=self.state()['revision'])
        self.assertTrue(unchanged['unchanged']);self.assertNotIn('clauses',unchanged)

    def test_freeze_restore_attachment_and_export(self):
        self.phase('drafting'); self.fill()
        self.action('snapshot',label='V1',note='完整初稿',revision=self.state()['revision'])
        vid = self.doc()['current_version']
        self.call(self.admin,f'documents/{self.id}/attachment',{'label':'V2','note':'加入试验报告','name':'report.txt','data':base64.b64encode(b'report').decode()})
        attachment_version = self.doc()['current_version']
        snapshot = json.loads(self.db.execute('SELECT content FROM standard_snapshots WHERE version_id=?',(attachment_version,)).fetchone()[0])
        self.assertEqual(len(snapshot),7)
        self.assertIn('可靠性',self.doc()['versions'][0]['body'])
        c = self.state()['clauses'][0]
        self.action('lock',id=c['id'],client_id='window')
        for operation in [lambda:self.phase('consultation'),lambda:self.action('restore',version_id=vid,revision=self.state()['revision'])]:
            with self.assertRaises(server.Error):
                operation()
        self.action('lock',id=c['id'],client_id='window',release=True)
        self.action('restore',version_id=vid,revision=self.state()['revision'])
        restored=self.doc()
        self.assertTrue(restored['versions'][0]['label'].startswith('恢复-'))
        self.assertFalse([a for a in restored['attachments'] if a['version_id']==restored['current_version']])
        self.assertTrue([a for a in restored['attachments'] if a['version_id']==attachment_version])
        for fmt in ['xml','docx']:
            content, _ = server.studio.export(server,self.db,self.admin,self.doc(),fmt,attachment_version)
            if fmt=='xml':
                self.assertEqual(len(ET.fromstring(content).findall('section')),7)
            else:
                with zipfile.ZipFile(io.BytesIO(content)) as z:
                    root = ET.fromstring(z.read('word/document.xml'))
                    ns={'w':'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
                    self.assertEqual(len(root.findall('.//w:tbl',ns)),7)
                    self.assertGreater(len(root.findall('.//w:b',ns)),0)
        with patch.object(server.onlyoffice,'export_pdf',return_value=b'%PDF-test') as convert:
            payload,mime=server.studio.export(server,self.db,self.admin,self.doc(),'pdf',attachment_version)
            self.assertEqual(mime,'application/pdf');self.assertTrue(payload.startswith(b'%PDF'))
            self.assertEqual(convert.call_args.args[4],attachment_version)
            self.assertTrue(convert.call_args.args[5].startswith(b'PK'))

    def test_rich_text_sanitizer_and_csv_injection(self):
        clean, text = standard_content.clean('<p onclick="bad()">正常<b>粗体</b><img src=x onerror=bad()><script>alert(1)</script></p><table><tr><td>=1+2</td></tr></table>')
        self.assertNotIn('onclick',clean); self.assertNotIn('script',clean); self.assertNotIn('alert',text)
        self.assertIn('<b>粗体</b>',clean)
        self.assertEqual(standard_content.clean(clean)[0],clean)
        self.phase('drafting')
        self.call(self.admin,f'documents/{self.id}/issues',{'title':'=1+2','body':'@formula'})
        csv, _ = server.studio.export(server,self.db,self.admin,self.doc(),'csv')
        self.assertIn("'=1+2",csv.decode('utf-8-sig'))

    def test_import_preview_roundtrip_history_and_outline(self):
        self.phase('drafting'); self.fill()
        original=self.state()['clauses']
        xml,_=server.studio.export(server,self.db,self.admin,self.doc(),'xml')
        file={'name':'draft.xml','data':base64.b64encode(xml).decode()}
        result=self.action('import-preview',**file)
        self.assertEqual([c['html'] for c in result['clauses']],[c['html'] for c in original])
        self.action('import',**file,label='导入稿',revision=self.state()['revision'])
        self.assertEqual(len(self.doc()['attachments']),1)
        self.assertTrue(any(v['label'].startswith('导入前-') for v in self.doc()['versions']))
        current=self.state()
        self.action('move',id=current['clauses'][-1]['id'],direction=-1,revision=current['revision'])
        self.assertEqual(self.state()['clauses'][-2]['title'],'试验方法')
        bad={'name':'draft.xml','data':base64.b64encode(b'<!DOCTYPE s [<!ENTITY e "bad">]><standard schema="standard-platform-1">&e;</standard>').decode()}
        with self.assertRaises(server.Error):
            self.action('import-preview',**bad)
        docx=server.onlyoffice.make_docx('前言\n文件说明\n1 范围\n适用范围\n2 规范性引用文件\n无引用文件\n3 术语和定义\n无术语')
        parsed=self.action('import-preview',name='draft.docx',data=base64.b64encode(docx).decode())
        self.assertEqual([c['kind'] for c in parsed['clauses']],['foreword','scope','references','terms'])

    def test_opinion_keeps_original_clause_and_detects_stale_selection(self):
        self.phase('drafting');self.fill();self.team('expert','expert')
        c=self.state()['clauses'][1]
        issue=self.call(self.users['expert'],f'documents/{self.id}/issues',{'title':'原文批注','body':'请明确可靠性的测量方式','clause_id':c['id'],'clause_revision':c['revision'],'anchor_quote':'可靠性'})['id']
        self.action('lock',id=c['id'],client_id='later')
        self.action('clause',id=c['id'],client_id='later',revision=c['revision'],number=c['number'],title=c['title'],body='修改后的条款内容')
        saved=next(i for i in self.doc()['issues'] if i['id']==issue)
        self.assertIn('可靠性',saved['clause_context']);self.assertEqual(saved['anchor_quote'],'可靠性')
        with self.assertRaises(server.Error):
            self.call(self.users['expert'],f'documents/{self.id}/issues',{'title':'过期意见','body':'过期','clause_id':c['id'],'clause_revision':c['revision']})

    def test_figure_survives_sanitizing_and_word_export(self):
        png='iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aN3sAAAAASUVORK5CYII='
        safe,text=standard_content.clean('<p><img src="data:image/png;base64,'+png+'" alt="图1 架构" onerror="bad()"></p>')
        self.assertNotIn('onerror',safe);self.assertIn('图1 架构',text)
        content=standard_content.docx({'number':'T/TEST','title':'图示'},[{'number':'1','title':'架构','body':text,'html':safe}])
        with zipfile.ZipFile(io.BytesIO(content)) as z:
            self.assertIn('word/media/image1.png',z.namelist())
            self.assertIn(b'image1',z.read('word/_rels/document.xml.rels'))
        with self.assertRaises(ValueError):
            standard_content.clean('<img src="data:image/svg+xml;base64,PHN2Zz4=">')


if __name__ == '__main__':
    unittest.main()
