"""Project-based standard authoring. Existing Word records stay intact."""
import csv
import difflib
import io
import json
import re
import secrets
import time
import xml.etree.ElementTree as ET
import standard_content
from datetime import datetime, timezone

STAGES = {'proposal': '项目建议', 'planning': '立项', 'drafting': '起草', 'consultation': '征求意见', 'review': '专家评审', 'approval': '评审通过', 'published': '发布', 'obsolete': '废止'}
TEMPLATE = [('foreword', '', '前言'), ('scope', '1', '范围'), ('references', '2', '规范性引用文件'), ('terms', '3', '术语和定义'), ('clause', '4', '总体要求'), ('clause', '5', '技术要求'), ('clause', '6', '试验方法')]
KINDS = {'foreword', 'introduction', 'scope', 'references', 'terms', 'abbreviations', 'clause', 'annex', 'bibliography', 'index'}


def init(db):
    db.executescript('''
    CREATE TABLE IF NOT EXISTS standard_projects(doc_id INTEGER PRIMARY KEY REFERENCES documents(id),stage TEXT NOT NULL DEFAULT 'proposal',committee TEXT NOT NULL DEFAULT '',ics TEXT NOT NULL DEFAULT '',ccs TEXT NOT NULL DEFAULT '',standard_type TEXT NOT NULL DEFAULT '团体标准',due_date TEXT NOT NULL DEFAULT '',revision INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS standard_team(doc_id INTEGER REFERENCES documents(id),user_id INTEGER REFERENCES users(id),role TEXT NOT NULL,PRIMARY KEY(doc_id,user_id));
    CREATE TABLE IF NOT EXISTS standard_clauses(id TEXT PRIMARY KEY,doc_id INTEGER REFERENCES documents(id),kind TEXT NOT NULL,number TEXT NOT NULL,title TEXT NOT NULL,body TEXT NOT NULL DEFAULT '',position INTEGER NOT NULL,revision INTEGER NOT NULL DEFAULT 0,author TEXT NOT NULL,updated TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS standard_snapshots(version_id INTEGER PRIMARY KEY REFERENCES versions(id),content TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS standard_rounds(id INTEGER PRIMARY KEY,doc_id INTEGER REFERENCES documents(id),version_id INTEGER REFERENCES versions(id),title TEXT NOT NULL,deadline TEXT NOT NULL,state TEXT NOT NULL DEFAULT 'open',created TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS standard_votes(round_id INTEGER REFERENCES standard_rounds(id),user_id INTEGER REFERENCES users(id),decision TEXT NOT NULL DEFAULT '',note TEXT NOT NULL DEFAULT '',submitted TEXT,PRIMARY KEY(round_id,user_id));
    CREATE TABLE IF NOT EXISTS standard_presence(doc_id INTEGER REFERENCES documents(id),user_id INTEGER REFERENCES users(id),seen REAL NOT NULL,PRIMARY KEY(doc_id,user_id));
    CREATE TABLE IF NOT EXISTS standard_locks(clause_id TEXT PRIMARY KEY REFERENCES standard_clauses(id),user_id INTEGER REFERENCES users(id),client_id TEXT NOT NULL,expires REAL NOT NULL);
    CREATE TABLE IF NOT EXISTS standard_edits(id INTEGER PRIMARY KEY,doc_id INTEGER REFERENCES documents(id),clause_id TEXT NOT NULL,before_text TEXT NOT NULL,after_text TEXT NOT NULL,author TEXT NOT NULL,created TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS standard_clauses_doc ON standard_clauses(doc_id,position);
    CREATE INDEX IF NOT EXISTS standard_edits_doc ON standard_edits(doc_id,id);
    CREATE INDEX IF NOT EXISTS standard_rounds_doc ON standard_rounds(doc_id,id);
    ''')
    columns = {r['name'] for r in db.execute('PRAGMA table_info(standard_projects)')}
    for name, definition in [('editor_type', "TEXT NOT NULL DEFAULT 'structured'"),('extended', 'INTEGER NOT NULL DEFAULT 1')]:
        if name not in columns:
            db.execute('ALTER TABLE standard_projects ADD COLUMN '+name+' '+definition)
    if 'html' not in {r['name'] for r in db.execute('PRAGMA table_info(standard_clauses)')}:
        db.execute("ALTER TABLE standard_clauses ADD COLUMN html TEXT NOT NULL DEFAULT ''")
    snapshot_cols = {r['name'] for r in db.execute('PRAGMA table_info(standard_snapshots)')}
    for name in ('number', 'title'):
        if name not in snapshot_cols:
            db.execute('ALTER TABLE standard_snapshots ADD COLUMN '+name+" TEXT NOT NULL DEFAULT ''")
            db.execute('UPDATE standard_snapshots SET '+name+'=(SELECT d.'+name+' FROM versions v JOIN documents d ON d.id=v.doc_id WHERE v.id=standard_snapshots.version_id)')
    cols = {r['name'] for r in db.execute('PRAGMA table_info(review_issues)')}
    for name, definition in [('clause_id', "TEXT NOT NULL DEFAULT ''"), ('clause_label', "TEXT NOT NULL DEFAULT ''"), ('disposition', "TEXT NOT NULL DEFAULT ''"), ('anchor_quote', "TEXT NOT NULL DEFAULT ''"), ('clause_revision', 'INTEGER'), ('clause_context', "TEXT NOT NULL DEFAULT ''")]:
        if name not in cols:
            db.execute('ALTER TABLE review_issues ADD COLUMN ' + name + ' ' + definition)


def project(db, doc_id):
    row = db.execute('SELECT * FROM standard_projects WHERE doc_id=?', (doc_id,)).fetchone()
    return dict(row) if row else None


def structured(db, doc_id):
    p=project(db,doc_id)
    return bool(p and p['editor_type']=='structured')


def enroll(core, db, doc_id, data=None):
    data=data or {}; doc=db.execute('SELECT * FROM documents WHERE id=?',(doc_id,)).fetchone()
    if project(db,doc_id): return
    editor_type=data.get('editor_type','word')
    if editor_type not in ('word','structured'): raise core.Error('正文类型无效')
    stage={'draft':'drafting','public':'consultation','published':'published','obsolete':'obsolete'}.get(doc['state'],'drafting')
    extended=bool(data.get('extended',False))
    if data.get('new') and extended: stage='proposal'
    db.execute('INSERT INTO standard_projects(doc_id,stage,committee,ics,ccs,standard_type,due_date,editor_type,extended) VALUES(?,?,?,?,?,?,?,?,?)',(doc_id,stage,*[str(data.get(k,''))[:200] for k in ('committee','ics','ccs','standard_type','due_date')],editor_type,int(extended)))
    db.execute("INSERT OR IGNORE INTO standard_team VALUES(?,?,'leader')",(doc_id,doc['owner_id']))
    if editor_type=='structured':
        for i,(kind,number,title) in enumerate(TEMPLATE):
            db.execute('INSERT INTO standard_clauses(id,doc_id,kind,number,title,position,author,updated) VALUES(?,?,?,?,?,?,?,?)',(secrets.token_hex(12),doc_id,kind,number,title,i,str(doc['owner_id']),core.now()))
    for row in db.execute('SELECT id FROM versions WHERE doc_id=?',(doc_id,)).fetchall():
        db.execute('INSERT OR IGNORE INTO standard_snapshots(version_id,content,number,title) VALUES(?,?,?,?)',(row['id'],json.dumps(clauses(db,doc_id),ensure_ascii=False),doc['number'],doc['title']))


def migrate(core,db):
    for doc in db.execute('SELECT id FROM documents WHERE id NOT IN (SELECT doc_id FROM standard_projects)').fetchall():
        enroll(core,db,doc['id'])
    if not db.execute("SELECT 1 FROM workspace_migrations WHERE key='unified-files-v1'").fetchone():
        for m in db.execute('SELECT m.doc_id,u.id,m.permission FROM document_members m JOIN users u ON u.phone=m.phone WHERE m.revoked=0 AND u.phone_verified=1').fetchall():
            db.execute('INSERT OR IGNORE INTO standard_team VALUES(?,?,?)',(m['doc_id'],m['id'],'leader' if m['permission']=='manage' else 'drafter'))
        db.execute('UPDATE document_cycles SET deadline=NULL')
        db.execute("INSERT INTO workspace_migrations VALUES('unified-files-v1')")


def releases(core, db, user, doc_id=None):
    rows = [dict(r) for r in db.execute("SELECT d.id,v.id AS version_id,v.label,s.number,s.title,COALESCE((SELECT MAX(t.created) FROM transitions t WHERE t.doc_id=d.id AND t.version_id=v.id AND t.action='研制阶段：发布'),v.created) AS published_at FROM documents d JOIN standard_projects p ON p.doc_id=d.id JOIN versions v ON v.id=d.release_version JOIN standard_snapshots s ON s.version_id=v.id WHERE d.id NOT IN (SELECT doc_id FROM deleted_documents) ORDER BY v.id DESC")]
    rows=[r for r in rows if core.workspace.permissions(core,db,user,db.execute('SELECT * FROM documents WHERE id=?',(r['id'],)).fetchone(),released=True)['read']]
    for row in rows:
        d=db.execute('SELECT * FROM documents WHERE id=?',(row['id'],)).fetchone()
        row.update(editor_type=project(db,row['id'])['editor_type'],obsolete=d['state']=='obsolete',replacement_id=d['replacement_id'],obsolete_reason=d['obsolete_reason'],can_download=core.workspace.permissions(core,db,user,d,released=True)['download'])
    if doc_id is None:
        return rows
    row = next((r for r in rows if r['id']==int(doc_id)),None)
    if not row:
        raise core.Error('已发布成果不存在',404)
    saved = db.execute('SELECT content FROM standard_snapshots WHERE version_id=?',(row['version_id'],)).fetchone()
    body=db.execute('SELECT body FROM versions WHERE id=?',(row['version_id'],)).fetchone()['body']
    office=core.onlyoffice.settings(db)
    return {**row,'body':body,'pdf_available':all(office.get(k) for k in ('public_url','platform_url','secret')),'clauses':json.loads(saved['content']),'attachments':[{'id':a['id'],'name':a['name'],'purpose':a['purpose']} for a in db.execute('SELECT * FROM attachments WHERE version_id=?',(row['version_id'],))]}


def export_document(core, db, user, doc_id, fmt, version_id):
    try:
        doc=core.document(db,user,doc_id)
        core.workspace.check_access(core,db,user,doc,download=True)
        return doc
    except core.Error as error:
        # A new private draft must not withdraw its previous published artifact.
        if error.status != 403 or fmt not in ('docx','xml','pdf') or not version_id:
            raise
        release = releases(core,db,user,doc_id)
        if release['version_id'] != int(version_id):
            raise error
        doc=db.execute('SELECT * FROM documents WHERE id=?',(doc_id,)).fetchone()
        core.workspace.check_access(core,db,user,doc,download=True,released=True)
        return doc


def access(core, db, user, doc, write=False):
    return core.workspace.check_access(core,db,user,doc,write=write)


def clauses(db, doc_id):
    return [dict(r) for r in db.execute('SELECT * FROM standard_clauses WHERE doc_id=? ORDER BY position,id', (doc_id,))]


def body_text(items):
    return '\n\n'.join((c['number'] + ' ' + c['title']).strip() + '\n' + c['body'] for c in items)


def checks(items):
    findings = []
    for kind, _, title in TEMPLATE[:4]:
        count = sum(c['kind'] == kind for c in items)
        if not count:
            findings.append({'level': 'error', 'clause_id': '', 'message': '缺少' + title})
        elif count > 1:
            findings.append({'level': 'error', 'clause_id': '', 'message': title+'不能重复设置'})
    numbers = set()
    for c in items:
        if not c['body'].strip():
            findings.append({'level': 'error', 'clause_id': c['id'], 'message': c['title'] + '尚未填写正文'})
        if c['number'] and c['number'] in numbers:
            findings.append({'level': 'error', 'clause_id': c['id'], 'message': '条款编号重复：' + c['number']})
        numbers.add(c['number'])
        if c['kind'] != 'annex' and c['number'] and not re.fullmatch(r'\d+(\.\d+)*', c['number']):
            findings.append({'level': 'error', 'clause_id': c['id'], 'message': '条款编号应为数字层级，如 4.1'})
        if c['kind'] in ('scope', 'references', 'terms') and c['number'] != {'scope':'1','references':'2','terms':'3'}[c['kind']]:
            findings.append({'level':'error','clause_id':c['id'],'message':c['title']+'的基础章节编号不正确'})
        if re.fullmatch(r'\d+(\.\d+)+', c['number']) and not any(x['number']==c['number'].rsplit('.',1)[0] for x in items):
            findings.append({'level':'error','clause_id':c['id'],'message':'缺少父级条款：'+c['number'].rsplit('.',1)[0]})
        if re.search(r'尽量|适当|有关部门|原则上', c['body']):
            findings.append({'level': 'warning', 'clause_id': c['id'], 'message': c['title'] + '含有需要人工确认的模糊表述'})
        for target in re.findall(r'见\s*(\d+(?:\.\d+)*)', c['body']):
            if not any(x['number'] == target for x in items):
                findings.append({'level': 'warning', 'clause_id': c['id'], 'message': '未找到交叉引用条款：' + target})
    return findings


def snapshot(core, db, user, doc, label, note):
    items = clauses(db, doc['id'])
    source = db.execute('SELECT * FROM versions WHERE id=?', (doc['current_version'],)).fetchone()
    vid = core.add_version(db, user, doc, {'label': label, 'note': note, 'body': body_text(items) if structured(db,doc['id']) else source['body']}, source)
    return vid


def rounds(db, doc_id):
    result = [dict(r) for r in db.execute('SELECT r.*,v.label FROM standard_rounds r JOIN versions v ON v.id=r.version_id WHERE r.doc_id=? ORDER BY r.id DESC', (doc_id,))]
    for r in result:
        r['votes'] = [dict(v) for v in db.execute('SELECT v.*,u.username FROM standard_votes v JOIN users u ON u.id=v.user_id WHERE round_id=? ORDER BY u.id', (r['id'],))]
    return result


def status(core, db, user, doc, summary=False):
    p = project(db, doc['id'])
    if not p:
        return None
    manager = core.accounts.manages(db, dict(user), doc)
    perms=core.workspace.permissions(core,db,user,doc)
    team = [dict(r) for r in db.execute('SELECT t.*,u.username FROM standard_team t JOIN users u ON u.id=t.user_id WHERE t.doc_id=? ORDER BY u.id', (doc['id'],))]
    result = {**p, 'team': team, 'can_manage': manager,
            'permissions':perms, 'can_comment':perms['review'],
            'locks': [dict(r) for r in db.execute('SELECT l.clause_id,u.username FROM standard_locks l JOIN standard_clauses c ON c.id=l.clause_id JOIN users u ON u.id=l.user_id WHERE c.doc_id=? AND l.expires>?', (doc['id'], time.time()))],
            'can_edit':perms['edit'],
            'people': [r['username'] for r in db.execute('SELECT u.username FROM standard_presence p JOIN users u ON u.id=p.user_id WHERE p.doc_id=? AND p.seen>?', (doc['id'], time.time() - 30))]}
    if summary:
        return {**result,'unchanged':True}
    items = clauses(db, doc['id'])
    office = core.onlyoffice.settings(db)
    return {**result,'clauses':items,'checks':checks(items) if structured(db,doc['id']) else [],'rounds':rounds(db,doc['id']),
            'pdf_available':all(office.get(k) for k in ('public_url','platform_url','secret')),
            'edits':[dict(r) for r in db.execute('SELECT id,clause_id,author,created FROM standard_edits WHERE doc_id=? ORDER BY id DESC LIMIT 50',(doc['id'],))]}


def notify(core, db, doc_id, message):
    for r in db.execute('SELECT user_id FROM standard_team WHERE doc_id=?', (doc_id,)):
        db.execute('INSERT INTO todos(user_id,doc_id,message,created) VALUES(?,?,?,?)', (r['user_id'], doc_id, message, core.now()))


def create(core, db, user, data):
    core.require_role(user,'admin','editor')
    return core.route(db,user,'POST','/api/documents',{}, {**data,'editor_type':data.get('editor_type','structured'),'extended':data.get('extended',True),'label':data.get('label','V0.1'),'note':'建立标准文件'})


def route(core, db, user, doc, action, method, data):
    p = project(db, doc['id'])
    if not p:
        raise core.Error('此文档尚未纳入结构化研制流程', 404)
    if method == 'GET':
        if action == 'studio':
            return status(core, db, user, doc)
        raise core.Error('接口不存在', 404)
    if not structured(db,doc['id']) and action in ('studio-clause','studio-add','studio-remove','studio-move','studio-lock','studio-import','studio-import-preview'):
        raise core.Error('此文件采用 Word 正文，请在 Word 编辑器中操作',409)
    if action == 'studio-presence':
        db.execute('INSERT INTO standard_presence VALUES(?,?,?) ON CONFLICT(doc_id,user_id) DO UPDATE SET seen=excluded.seen', (doc['id'], user['id'], time.time()))
        return status(core, db, user, doc, summary=data.get('revision')==p['revision'])
    if action == 'studio-edit':
        edit = db.execute('SELECT * FROM standard_edits WHERE id=? AND doc_id=?', (data.get('id'), doc['id'])).fetchone()
        if not edit:
            raise core.Error('修订记录不存在', 404)
        return {'diff': '\n'.join(difflib.unified_diff(edit['before_text'].splitlines(), edit['after_text'].splitlines(), fromfile='修改前', tofile='修改后', lineterm='')) or '正文文字相同，本次保存可能包含格式调整'}
    if action == 'studio-version':
        saved = db.execute('SELECT s.*,v.label,v.body FROM standard_snapshots s JOIN versions v ON v.id=s.version_id WHERE v.doc_id=? AND v.id=?', (doc['id'],data.get('version_id'))).fetchone()
        if not saved:
            raise core.Error('结构化版本不存在',404)
        return {'label':saved['label'],'number':saved['number'],'title':saved['title'],'body':saved['body'],'clauses':json.loads(saved['content'])}
    if action == 'studio-move':
        access(core, db, dict(user), doc, True)
        require_unlocked(core, db, doc['id'])
        items = clauses(db, doc['id'])
        index = next((i for i,c in enumerate(items) if c['id']==data.get('id')), -1)
        direction = data.get('direction')
        if data.get('revision') != p['revision'] or direction not in (-1, 1) or index < 0 or not 0 <= index+direction < len(items):
            raise core.Error('大纲已变化或无法移动，请刷新后重试', 409)
        items[index], items[index+direction] = items[index+direction], items[index]
        for position, c in enumerate(items):
            db.execute('UPDATE standard_clauses SET position=? WHERE id=?', (position, c['id']))
        db.execute('UPDATE standard_projects SET revision=revision+1 WHERE doc_id=?', (doc['id'],))
        core.audit(db, user, '调整大纲顺序', doc['id'], data['id'])
        return {'ok': True}
    if action == 'studio-lock':
        cid = data.get('id'); client = core.required(data, 'client_id', 80)
        if not db.execute('SELECT 1 FROM standard_clauses WHERE id=? AND doc_id=?', (cid, doc['id'])).fetchone():
            raise core.Error('条款不存在', 404)
        lock = db.execute('SELECT l.*,u.username FROM standard_locks l JOIN users u ON u.id=l.user_id WHERE clause_id=?', (cid,)).fetchone()
        if data.get('release'):
            db.execute('DELETE FROM standard_locks WHERE clause_id=? AND user_id=? AND client_id=?', (cid, user['id'], client))
            return {'ok': True}
        access(core, db, dict(user), doc, True)
        if lock and lock['expires'] > time.time() and (lock['user_id'] != user['id'] or lock['client_id'] != client):
            raise core.Error(lock['username'] + '正在编辑此条款，请稍后重试', 409)
        db.execute('INSERT INTO standard_locks VALUES(?,?,?,?) ON CONFLICT(clause_id) DO UPDATE SET user_id=excluded.user_id,client_id=excluded.client_id,expires=excluded.expires', (cid, user['id'], client, time.time()+60))
        return {'ok': True}
    if action == 'studio-vote':
        r = db.execute("SELECT * FROM standard_rounds WHERE id=? AND doc_id=? AND state='open'", (data.get('round_id'), doc['id'])).fetchone()
        if not r or p['stage'] != 'review':
            raise core.Error('此轮审查已结束或不存在', 409)
        if r['deadline'] < core.now():
            raise core.Error('审查已截止，请联系负责人重新发起审查', 409)
        vote = db.execute('SELECT * FROM standard_votes WHERE round_id=? AND user_id=?', (r['id'], user['id'])).fetchone()
        if not vote:
            raise core.Error('您不在本轮专家名单中', 403)
        if vote['submitted']:
            raise core.Error('审查结论已提交并留存，不能覆盖', 409)
        decision = data.get('decision')
        if decision not in ('approve', 'changes', 'reject'):
            raise core.Error('审查结论无效')
        db.execute('UPDATE standard_votes SET decision=?,note=?,submitted=? WHERE round_id=? AND user_id=?', (decision, core.required(data, 'note', 3000), core.now(), r['id'], user['id']))
        core.audit(db, user, '提交专家审查结论', doc['id'], str(r['id']) + ':' + decision)
        db.execute('INSERT INTO todos(user_id,doc_id,message,created) VALUES(?,?,?,?)',(doc['owner_id'],doc['id'],user['username']+' 已提交技术审查结论 · '+doc['title'],core.now()))
        return {'ok': True}
    if action in ('studio-clause', 'studio-add', 'studio-remove'):
        access(core, db, dict(user), doc, True)
        if action == 'studio-add':
            if len(clauses(db, doc['id'])) >= 500:
                raise core.Error('单个项目最多支持500个条款')
            kind = data.get('kind', 'clause')
            if kind not in KINDS:
                raise core.Error('条款类型无效')
            cid = secrets.token_hex(12)
            position = db.execute('SELECT COALESCE(MAX(position),0)+1 FROM standard_clauses WHERE doc_id=?', (doc['id'],)).fetchone()[0]
            db.execute('INSERT INTO standard_clauses(id,doc_id,kind,number,title,position,author,updated) VALUES(?,?,?,?,?,?,?,?)', (cid, doc['id'], kind, str(data.get('number', ''))[:40], core.required(data, 'title', 200), position, user['username'], core.now()))
        else:
            c = db.execute('SELECT * FROM standard_clauses WHERE id=? AND doc_id=?', (data.get('id'), doc['id'])).fetchone()
            if not c or c['revision'] != data.get('revision'):
                raise core.Error('此条款已被其他人修改，请保留本地内容并重新加载', 409)
            cid = c['id']
            lock = db.execute('SELECT * FROM standard_locks WHERE clause_id=?', (cid,)).fetchone()
            if not lock or lock['expires'] <= time.time() or lock['user_id'] != user['id'] or lock['client_id'] != data.get('client_id'):
                raise core.Error('编辑锁已到期或由其他窗口持有，请保留本地内容并重新获取编辑权限', 409)
            if action == 'studio-remove':
                if c['kind'] in ('foreword', 'scope', 'references', 'terms'):
                    raise core.Error('基础结构条款不能删除')
                # Keep a recoverable version before removing a section.
                snapshot(core, db, user, doc, '删除前-' + secrets.token_hex(4), '删除条款前自动留存：' + c['title'])
                db.execute('DELETE FROM standard_locks WHERE clause_id=?', (cid,))
                db.execute('DELETE FROM standard_clauses WHERE id=?', (cid,))
            else:
                text = data.get('body', '')
                if not isinstance(text, str) or len(text) > 100000:
                    raise core.Error('条款正文不能超过10万字')
                html = data.get('html', '')
                if not isinstance(html, str) or len(html) > 500000:
                    raise core.Error('富文本内容过大')
                try:
                    html, text = standard_content.clean(html or standard_content.from_text(text))
                except ValueError as error:
                    raise core.Error(str(error))
                total = db.execute('SELECT COALESCE(SUM(LENGTH(body)),0) AS body,COALESCE(SUM(LENGTH(html)),0) AS html FROM standard_clauses WHERE doc_id=? AND id<>?', (doc['id'],cid)).fetchone()
                if total['body']+len(text)>2_000_000 or total['html']+len(html)>4_000_000:
                    raise core.Error('项目正文及插图过大，请压缩图片或拆分文档')
                title = core.required(data, 'title', 200); number = str(data.get('number', ''))[:40]
                db.execute('INSERT INTO standard_edits(doc_id,clause_id,before_text,after_text,author,created) VALUES(?,?,?,?,?,?)', (doc['id'], cid, (c['number']+' '+c['title']).strip()+'\n'+c['body'], (number+' '+title).strip()+'\n'+text, user['username'], core.now()))
                db.execute('UPDATE standard_clauses SET number=?,title=?,body=?,html=?,revision=revision+1,author=?,updated=? WHERE id=?', (number, title, text, html, user['username'], core.now(), cid))
        db.execute('UPDATE standard_projects SET revision=revision+1 WHERE doc_id=?', (doc['id'],))
        db.execute('UPDATE documents SET updated=? WHERE id=?', (core.now(), doc['id']))
        core.audit(db, user, '修改结构化条款', doc['id'], cid)
        return status(core, db, user, doc)
    core.accounts.require_manager(core, db, user, doc)
    if action in ('studio-import-preview', 'studio-import'):
        if p['stage'] != 'drafting':
            raise core.Error('仅起草阶段允许导入正文', 409)
        name, content = core.decode_file(data)
        imported, note = parse_import(core, name, content)
        if action == 'studio-import-preview':
            return {'clauses': imported, 'note': note}
        require_unlocked(core, db, doc['id'])
        if data.get('revision') != p['revision']:
            raise core.Error('正文已变化，请重新预览后导入', 409)
        snapshot(core, db, user, doc, '导入前-'+secrets.token_hex(4), '导入新稿前自动留存')
        db.execute('DELETE FROM standard_locks WHERE clause_id IN (SELECT id FROM standard_clauses WHERE doc_id=?)', (doc['id'],))
        db.execute('DELETE FROM standard_clauses WHERE doc_id=?', (doc['id'],))
        for position,c in enumerate(imported):
            db.execute('INSERT INTO standard_clauses(id,doc_id,kind,number,title,body,html,position,author,updated) VALUES(?,?,?,?,?,?,?,?,?,?)', (secrets.token_hex(12),doc['id'],c['kind'],c['number'],c['title'],c['body'],c['html'],position,user['username'],core.now()))
        db.execute('UPDATE standard_projects SET revision=revision+1 WHERE doc_id=?',(doc['id'],))
        updated = core.document(db,user,doc['id'])
        vid = snapshot(core,db,user,updated,core.required(data,'label',80),'导入稿件：'+name)
        db.execute('DELETE FROM attachments WHERE version_id=? AND name=?',(vid,name))
        db.execute('INSERT INTO attachments(version_id,name,data,sha256) VALUES(?,?,?,?)',(vid,name,core.object_store.put(content),core.hashlib.sha256(content).hexdigest()))
        core.audit(db,user,'导入结构化稿件',doc['id'],name)
    elif action == 'studio-team':
        try:
            uid = int(data.get('user_id'))
        except (ValueError, TypeError):
            raise core.Error('请选择有效成员')
        role = data.get('role')
        if role not in ('leader', 'drafter', 'expert', 'observer', 'remove') or uid == doc['owner_id']:
            raise core.Error('成员角色无效，项目负责人不可移除')
        if not db.execute('SELECT 1 FROM users WHERE id=?', (uid,)).fetchone():
            raise core.Error('用户不存在', 404)
        if p['stage'] in ('review', 'approval', 'published','obsolete'):
            raise core.Error('审查及发布阶段不能变更项目成员', 409)
        if role == 'remove':
            db.execute('DELETE FROM standard_team WHERE doc_id=? AND user_id=?', (doc['id'], uid))
        else:
            db.execute('INSERT INTO standard_team VALUES(?,?,?) ON CONFLICT(doc_id,user_id) DO UPDATE SET role=excluded.role', (doc['id'], uid, role))
            db.execute('INSERT INTO todos(user_id,doc_id,message,created) VALUES(?,?,?,?)', (uid, doc['id'], '加入研制项目：' + doc['title'], core.now()))
        core.audit(db, user, '调整项目成员', doc['id'], str(uid) + ':' + role)
        db.execute('UPDATE standard_projects SET revision=revision+1 WHERE doc_id=?',(doc['id'],))
    elif action == 'studio-metadata':
        if p['stage'] not in ('proposal', 'planning', 'drafting'):
            raise core.Error('仅项目建议、立项和起草阶段可修改项目信息', 409)
        db.execute('UPDATE standard_projects SET committee=?,ics=?,ccs=?,standard_type=?,due_date=? WHERE doc_id=?', (*[str(data.get(k, ''))[:200] for k in ('committee', 'ics', 'ccs', 'standard_type', 'due_date')], doc['id']))
        directory=data.get('directory_id',doc['directory_id']); visibility=data.get('visibility',doc['visibility'])
        if visibility not in ('members','workspace') or not db.execute('SELECT 1 FROM directories WHERE id=?',(directory,)).fetchone():
            raise core.Error('目录或访问范围无效')
        db.execute('UPDATE documents SET number=?,title=?,directory_id=?,visibility=?,tags=?,extra=?,updated=? WHERE id=?', (core.required(data,'number',100),core.required(data,'title',300),directory,visibility,str(data.get('tags',doc['tags']))[:1000],core.workspace.validate_metadata(core,db,data),core.now(),doc['id']))
        db.execute('UPDATE standard_projects SET revision=revision+1 WHERE doc_id=?',(doc['id'],))
        owner=int(data.get('owner_id',doc['owner_id']))
        if owner!=doc['owner_id']:
            if user['role']!='admin' and user['id']!=doc['owner_id']: raise core.Error('仅责任人或管理员可转交文件',403)
            if not db.execute('SELECT 1 FROM users WHERE id=?',(owner,)).fetchone(): raise core.Error('新责任人不存在')
            db.execute("INSERT INTO standard_team VALUES(?,?,'leader') ON CONFLICT(doc_id,user_id) DO UPDATE SET role='leader'",(doc['id'],owner))
            db.execute('UPDATE documents SET owner_id=? WHERE id=?',(owner,doc['id']))
            core.audit(db,user,'转交文件责任人',doc['id'],str(owner))
        core.audit(db, user, '修改研制项目信息', doc['id'])
    elif action == 'studio-snapshot':
        if p['stage'] != 'drafting' or data.get('revision') != p['revision']:
            raise core.Error('阶段或正文已变化，请刷新后保存版本', 409)
        require_unlocked(core,db,doc['id'])
        snapshot(core, db, user, doc, core.required(data, 'label', 80), core.required(data, 'note', 2000))
        core.audit(db, user, '保存结构化版本', doc['id'], data['label'])
    elif action == 'studio-restore':
        if not structured(db,doc['id']):
            if p['stage']!='drafting' or data.get('revision')!=p['revision']:
                raise core.Error('请在起草阶段刷新版本后恢复',409)
            require_unlocked(core,db,doc['id'])
            source=db.execute('SELECT * FROM versions WHERE id=? AND doc_id=?',(data.get('version_id'),doc['id'])).fetchone()
            if not source: raise core.Error('历史版本不存在',404)
            snapshot(core,db,user,doc,'恢复前-'+secrets.token_hex(4),'恢复前留存')
            core.add_version(db,user,core.document(db,user,doc['id']),{'label':'恢复-'+secrets.token_hex(4),'note':'恢复自版本：'+source['label']},source)
            core.audit(db,user,'恢复历史版本',doc['id'],str(source['id']))
            return {'ok':True}
        if p['stage'] != 'drafting' or data.get('revision') != p['revision']:
            raise core.Error('阶段或正文已变化，请刷新后恢复', 409)
        saved = db.execute('SELECT s.content FROM standard_snapshots s JOIN versions v ON v.id=s.version_id WHERE s.version_id=? AND v.doc_id=?', (data.get('version_id'), doc['id'])).fetchone()
        if not saved:
            raise core.Error('结构化版本不存在', 404)
        require_unlocked(core, db, doc['id'])
        snapshot(core, db, user, doc, '恢复前-' + secrets.token_hex(4), '恢复历史版本前自动留存')
        db.execute('DELETE FROM standard_locks WHERE clause_id IN (SELECT id FROM standard_clauses WHERE doc_id=?)', (doc['id'],))
        db.execute('DELETE FROM standard_clauses WHERE doc_id=?', (doc['id'],))
        for c in json.loads(saved['content']):
            db.execute('INSERT INTO standard_clauses(id,doc_id,kind,number,title,body,position,revision,author,updated,html) VALUES(?,?,?,?,?,?,?,?,?,?,?)', (secrets.token_hex(12), doc['id'], c['kind'], c['number'], c['title'], c['body'], c['position'], 0, user['username'], core.now(), c.get('html', '')))
        db.execute('UPDATE standard_projects SET revision=revision+1 WHERE doc_id=?', (doc['id'],))
        source = db.execute('SELECT * FROM versions WHERE id=?', (data['version_id'],)).fetchone()
        core.add_version(db,user,core.document(db,user,doc['id']),{'label':'恢复-'+secrets.token_hex(4),'note':'恢复自版本：'+source['label']},source)
        core.audit(db, user, '恢复结构化版本', doc['id'], str(data['version_id']))
    elif action == 'studio-obsolete':
        if p['stage']!='published': raise core.Error('仅现行发布文件可以办理废止',409)
        reason=core.required(data,'note',3000); replacement=data.get('replacement_id') or None
        if replacement:
            other=core.document(db,user,int(replacement))
            if other['id']==doc['id'] or other['state']!='published': raise core.Error('替代文件必须是另一份现行发布标准')
            seen={doc['id']}; node=other
            while node:
                if node['id'] in seen: raise core.Error('替代关系不能形成循环')
                seen.add(node['id']); node=db.execute('SELECT * FROM documents WHERE id=?',(node['replacement_id'],)).fetchone() if node['replacement_id'] else None
        db.execute("UPDATE documents SET state='obsolete',obsolete_reason=?,replacement_id=?,updated=? WHERE id=?",(reason,replacement,core.now(),doc['id']))
        db.execute("UPDATE standard_projects SET stage='obsolete',revision=revision+1 WHERE doc_id=?",(doc['id'],))
        db.execute('INSERT INTO transitions(doc_id,version_id,actor,action,note,created) VALUES(?,?,?,?,?,?)',(doc['id'],doc['release_version'],user['username'],'废止',reason,core.now()))
        core.audit(db,user,'废止标准',doc['id'],reason)
        notify(core,db,doc['id'],doc['title']+' 已废止')
    elif action == 'studio-stage':
        target = data.get('target'); note = core.required(data, 'note', 3000)
        if not isinstance(target, str) or target not in STAGES:
            raise core.Error('研制阶段无效')
        if data.get('expected_stage') != p['stage'] or data.get('revision') != p['revision']:
            raise core.Error('项目状态或正文已变化，请刷新后重试', 409)
        pairs = {('proposal', 'planning'), ('planning', 'drafting'), ('drafting', 'consultation'), ('consultation', 'review'), ('review', 'approval'), ('approval', 'published'), ('consultation', 'drafting'), ('review', 'drafting'), ('approval', 'drafting'), ('published', 'drafting')}
        if not p['extended']: pairs.add(('drafting','review'))
        if (p['stage'], target) not in pairs:
            raise core.Error('不允许跳过研制阶段', 409)
        require_unlocked(core, db, doc['id'])
        if target in ('consultation', 'review', 'approval', 'published'):
            if structured(db,doc['id']) and any(c['level'] == 'error' for c in checks(clauses(db, doc['id']))):
                raise core.Error('请先处理编写检查中的错误项', 409)
            if not structured(db,doc['id']) and not db.execute('SELECT body FROM versions WHERE id=?',(doc['current_version'],)).fetchone()['body'].strip():
                raise core.Error('请先完成 Word 正文并保存')
        if target in ('review', 'approval', 'published') and db.execute("SELECT 1 FROM review_issues WHERE doc_id=? AND state='open'", (doc['id'],)).fetchone():
            raise core.Error('请先处理并关闭全部评审事项', 409)
        if target == 'review':
            experts = [r['user_id'] for r in db.execute("SELECT user_id FROM standard_team WHERE doc_id=? AND role='expert'", (doc['id'],))]
            if not experts:
                raise core.Error('请先添加至少一位评审专家', 409)
            try:
                due = datetime.fromisoformat(data.get('deadline', '')).astimezone(timezone.utc)
                if datetime.fromisoformat(data['deadline']).tzinfo is None or due.timestamp() <= time.time():
                    raise ValueError()
            except (ValueError, TypeError):
                raise core.Error('请设置包含时区的未来审查截止时间')
            if p['stage']=='drafting':
                snapshot(core,db,user,doc,'送审稿-'+secrets.token_hex(3),note)
                doc=core.document(db,user,doc['id'])
            rid = db.execute('INSERT INTO standard_rounds(doc_id,version_id,title,deadline,created) VALUES(?,?,?,?,?)', (doc['id'], doc['current_version'], '技术审查', due.isoformat(timespec='seconds'), core.now())).lastrowid
            for uid in experts:
                db.execute('INSERT INTO standard_votes(round_id,user_id) VALUES(?,?)', (rid, uid))
                db.execute("INSERT INTO todos(user_id,doc_id,message,created,kind,tab,related_id) VALUES(?,?,?,?,'review','reviews',?)",(uid,doc['id'],'请提交专家结论：'+doc['title'],core.now(),rid))
        if target in ('approval', 'published'):
            current = rounds(db, doc['id'])
            if not current or current[0]['version_id'] != doc['current_version'] or not current[0]['votes'] or any(v['decision'] != 'approve' for v in current[0]['votes']):
                raise core.Error('本轮专家须全部提交同意结论；需要修改请返回起草并重新审查', 409)
            db.execute("UPDATE standard_rounds SET state='closed' WHERE id=?", (current[0]['id'],))
        if target == 'consultation':
            snapshot(core, db, user, doc, '征求意见稿-' + secrets.token_hex(3), note)
        if target == 'drafting':
            db.execute("UPDATE standard_rounds SET state='closed' WHERE doc_id=?", (doc['id'],))
            if p['stage']=='published': snapshot(core,db,user,doc,'修订稿-'+secrets.token_hex(3),note)
        db.execute('UPDATE standard_projects SET stage=?,revision=revision+1 WHERE doc_id=?', (target, doc['id']))
        db.execute("UPDATE documents SET state=?,release_version=CASE WHEN ?='published' THEN current_version ELSE release_version END,updated=? WHERE id=?", ('published' if target == 'published' else 'draft', target, core.now(), doc['id']))
        version = db.execute('SELECT current_version FROM documents WHERE id=?', (doc['id'],)).fetchone()['current_version']
        db.execute('INSERT INTO transitions(doc_id,version_id,actor,action,note,created) VALUES(?,?,?,?,?,?)', (doc['id'],version,user['username'],'研制阶段：'+STAGES[target],note,core.now()))
        core.audit(db,user,'研制阶段：'+STAGES[target],doc['id'],note)
        notify(core, db, doc['id'], doc['title'] + ' · ' + STAGES[target])
    else:
        raise core.Error('接口不存在', 404)
    return {'ok': True}


def require_unlocked(core, db, doc_id):
    doc=db.execute('SELECT * FROM documents WHERE id=?',(doc_id,)).fetchone()
    if not structured(db,doc_id): core.onlyoffice.guard(core,db,doc,'phase')
    locks = db.execute('SELECT u.username FROM standard_locks l JOIN standard_clauses c ON c.id=l.clause_id JOIN users u ON u.id=l.user_id WHERE c.doc_id=? AND l.expires>?', (doc_id, time.time())).fetchall()
    if locks:
        raise core.Error('仍有条款正在编辑，请相关成员保存并退出编写页：' + '、'.join(sorted({r['username'] for r in locks})), 409)


def parse_import(core, name, content):
    if name.lower().endswith('.xml'):
        try:
            if len(content)>4_000_000:
                raise ValueError()
            xml = content.decode('utf-8-sig')
            if '<!DOCTYPE' in xml.upper() or '<!ENTITY' in xml.upper():
                raise ValueError()
            root = ET.fromstring(xml)
            if root.tag != 'standard' or root.get('schema') != 'standard-platform-1':
                raise ValueError()
            items = [{'kind':c.get('kind','clause'),'number':c.get('number',''),'title':c.findtext('title',''),'body':c.findtext('content',''),'html':c.findtext('html','')} for c in root.findall('section')]
        except (ValueError, UnicodeDecodeError, ET.ParseError):
            raise core.Error('请导入本平台导出的结构化 XML 文件')
        note = '导入结构化条款及富文本；原始文件同时保存为附件。'
    elif name.lower().endswith(('.docx','.txt')):
        text = core.extract(name,content)
        items=[]; current=None; prefix=[]
        named={'前言':'foreword','引言':'introduction','范围':'scope','规范性引用文件':'references','术语和定义':'terms','缩略语':'abbreviations','参考文献':'bibliography','索引':'index'}
        for line in text.splitlines():
            line=line.strip()
            numbered=re.fullmatch(r'(\d+(?:\.\d+)*)[\s、]+(.{1,100})',line)
            annex=re.fullmatch(r'附录\s*([A-Z])[\s　]*(.*)',line)
            if line in named or numbered or annex:
                number,title=(numbered[1],numbered[2]) if numbered else (annex[1],annex[2] or '附录'+annex[1]) if annex else ('',line)
                kind='annex' if annex else named.get(title,'clause')
                current={'kind':kind,'number':number,'title':title,'body':'','html':''};items.append(current)
            elif current:
                current['body']+=(('\n' if current['body'] else '')+line)
            else:
                prefix.append(line)
        if any(prefix):
            items.insert(0,{'kind':'introduction','number':'','title':'导入前置内容','body':'\n'.join(prefix),'html':''})
        if not items:
            raise core.Error('文件中没有可导入的正文')
        note = '按段落和编号识别大纲。DOCX 的图片、公式及复杂版式不会自动转换；请检查识别结果。完整原文件会作为附件保留。'
    else:
        raise core.Error('稿件导入支持本平台 XML、DOCX 或 UTF-8 TXT')
    if not 1 <= len(items) <= 500:
        raise core.Error('导入条款数量须为 1—500')
    for c in items:
        if c['kind'] not in KINDS or not c['title'].strip() or len(c['title'])>200 or len(c['number'])>40 or len(c['body'])>100000 or len(c['html'])>500000:
            raise core.Error('导入条款的类型、标题或长度不符合要求')
        try:
            c['html'],c['body']=standard_content.clean(c['html'] or standard_content.from_text(c['body']))
        except ValueError as error:
            raise core.Error(str(error))
    if sum(len(c['html']) for c in items)>4_000_000 or sum(len(c['body']) for c in items)>2_000_000:
        raise core.Error('项目正文及插图过大，请压缩图片或拆分文档')
    return items,note


def export(core, db, user, doc, fmt, version_id=None):
    items = clauses(db, doc['id'])
    if version_id:
        saved = db.execute('SELECT s.* FROM standard_snapshots s JOIN versions v ON v.id=s.version_id WHERE s.version_id=? AND v.doc_id=?', (version_id, doc['id'])).fetchone()
        if not saved:
            raise core.Error('结构化版本不存在', 404)
        items = json.loads(saved['content'])
        doc = {**dict(doc), 'number':saved['number'], 'title':saved['title']}
    core.audit(db, user, '导出研制材料', doc['id'], fmt)
    if fmt in ('docx', 'pdf'):
        if structured(db,doc['id']): content = standard_content.docx(doc, items)
        else:
            vid=int(version_id or doc['current_version'])
            v=db.execute('SELECT * FROM versions WHERE id=? AND doc_id=?',(vid,doc['id'])).fetchone()
            if not v: raise core.Error('版本不存在',404)
            f=db.execute('SELECT data FROM office_files WHERE version_id=?',(vid,)).fetchone()
            content=core.object_store.get(f['data']) if f else core.onlyoffice.make_docx(v['body'])
        if fmt == 'pdf':
            return core.onlyoffice.export_pdf(core,db,user,doc,int(version_id or doc['current_version']),content), 'application/pdf'
        return content, 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
    if fmt == 'xml':
        if not structured(db,doc['id']): raise core.Error('Word 正文请导出 DOCX 或 PDF')
        root = ET.Element('standard', {'number': doc['number'], 'title': doc['title'], 'schema': 'standard-platform-1'})
        for c in items:
            section = ET.SubElement(root, 'section', {'id': c['id'], 'kind': c['kind'], 'number': c['number']})
            ET.SubElement(section, 'title').text = c['title']; ET.SubElement(section, 'content').text = c['body']
            ET.SubElement(section, 'html').text = c.get('html', '')
        return ET.tostring(root, encoding='utf-8', xml_declaration=True), 'application/xml'
    if fmt == 'csv':
        out = io.StringIO(newline=''); writer = csv.writer(out)
        writer.writerow(['序号', '关联版本', '条款', '条款修订号', '引用原文', '提出人', '意见标题', '意见内容', '状态', '处理结果', '处理说明'])
        for r in db.execute('SELECT i.*,v.label FROM review_issues i JOIN versions v ON v.id=i.version_id WHERE i.doc_id=? ORDER BY i.id', (doc['id'],)):
            values = [r['id'], r['label'], r['clause_label'], r['clause_revision'] if r['clause_revision'] is not None else '', r['anchor_quote'], r['author'], r['title'], r['body'], '待处理' if r['state']=='open' else '已处理', r['disposition'], r['resolution']]
            writer.writerow(["'" + str(x) if str(x).lstrip().startswith(('=', '+', '-', '@')) else x for x in values])
        return ('\ufeff' + out.getvalue()).encode('utf-8'), 'text/csv; charset=utf-8'
    raise core.Error('不支持的导出格式')
