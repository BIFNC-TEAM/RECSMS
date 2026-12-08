"""Create an isolated manual acceptance fixture; never reuse a live database."""
import base64
from datetime import datetime,timedelta,timezone
import json
import os
from pathlib import Path
import sqlite3
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import server
import onlyoffice

if __name__=='__main__':
    if not os.environ.get('STANDARD_DB') or server.DB.exists():
        raise SystemExit('Set STANDARD_DB to a new acceptance database path; existing files are refused.')
    os.environ.setdefault('STANDARD_ADMIN_PASSWORD','acceptance-test-2026')
    server.init()
    with server.connection() as db:
        admin=dict(db.execute('SELECT * FROM users').fetchone())
        def call(path,data=None,user=admin):
            return server.route(db,user,'GET' if data is None else 'POST','/api/'+path,{},data or {})
        for i,role in enumerate(('editor','reviewer','reader')):
            call('users',dict(username=role,role=role,password='acceptance-test-2026',phone='1380000090'+str(i)))
        users={r['username']:dict(r) for r in db.execute('SELECT * FROM users')}
        child=call('directories',dict(name='接口与互操作',parent_id=4))['id']
        for i,kind in enumerate(('word','structured','word')):
            did=call('studio-projects',dict(editor_type=kind,extended=False,number='ACCEPT-00'+str(i+1),title=['机器人接口 Word 编制验收','国产操作系统结构化编制验收','Word 专家评审验收'][i],directory_id=child,tags='验收,机器人',standard_type='团体标准'))['id']
            for name,role in [('editor','drafter'),('reviewer','expert')]:call(f'documents/{did}/studio-team',dict(user_id=users[name]['id'],role=role))
            if kind=='word':
                original=onlyoffice.make_docx('机器人与国产操作系统接口要求\n1 范围\n本文件规定接口要求。\n2 技术要求\n应支持故障检测和状态恢复。')
                call(f'documents/{did}/office-upload',dict(expected_version=call(f'documents/{did}')['current_version'],name='standard.docx',data=base64.b64encode(original).decode(),label='V1.0',note='导入验收原稿'))
            else:
                for c in call(f'documents/{did}/studio')['clauses']:
                    call(f'documents/{did}/studio-lock',dict(id=c['id'],client_id='seed'))
                    call(f'documents/{did}/studio-clause',dict(id=c['id'],client_id='seed',revision=c['revision'],number=c['number'],title=c['title'],body='本条规定'+c['title']+'，供界面与业务验收使用。',html=''))
                    call(f'documents/{did}/studio-lock',dict(id=c['id'],client_id='seed',release=True))
            current=call(f'documents/{did}')['current_version']
            call(f'documents/{did}/attachment',dict(expected_version=current,name='测试依据.txt',data=base64.b64encode('接口测试依据：检查启动、停止和故障恢复。'.encode()).decode(),label='V1.1',note='归集试验依据',purpose='测试方法说明'))
            if i==2:
                p=call(f'documents/{did}')['project']
                call(f'documents/{did}/studio-stage',dict(target='review',expected_stage=p['stage'],revision=p['revision'],note='发起验收评审',deadline=(datetime.now(timezone.utc)+timedelta(days=7)).isoformat()))
        # Reuse an existing integration configuration without printing its secret.
        source=Path('data/platform.db')
        if source.exists():
            connection=sqlite3.connect(source)
            try: row=connection.execute('SELECT value FROM office_settings WHERE id=1').fetchone()
            finally: connection.close()
            if row: db.execute('INSERT INTO office_settings VALUES(1,?)',(row[0],))
    print('Acceptance fixture ready: admin/editor/reviewer/reader, password acceptance-test-2026')
