"""Directory management, shared access policy and account workspace settings."""
import json
from datetime import datetime, timedelta, timezone

BEIJING = timezone(timedelta(hours=8))


def date_boundary(value, end=False):
    instant = datetime.fromisoformat(value)
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=BEIJING)
    if end and len(value) == 10:
        instant += timedelta(days=1)
    return instant.astimezone(timezone.utc).isoformat(timespec='seconds')

TAXONOMY = ('基础通用标准', '机器人标准', '国产操作系统标准', '适配与互操作标准', '测试与评价标准', '编制评审与发布材料', '参考与配套资料')


def init(core, db):
    db.executescript('''
    CREATE TABLE IF NOT EXISTS workspace_migrations(key TEXT PRIMARY KEY);
    CREATE TABLE IF NOT EXISTS favorites(user_id INTEGER REFERENCES users(id),doc_id INTEGER REFERENCES documents(id),created TEXT NOT NULL,PRIMARY KEY(user_id,doc_id));
    CREATE TABLE IF NOT EXISTS user_onboarding(user_id INTEGER PRIMARY KEY REFERENCES users(id),state TEXT NOT NULL CHECK(state IN ('done','skipped')),updated TEXT NOT NULL);
    ''')
    # Existing directory trees must never be flattened during startup.
    if db.execute("SELECT 1 FROM workspace_migrations WHERE key='tree-directories-v3'").fetchone():
        return
    for name in TAXONOMY:
        if not db.execute('SELECT 1 FROM directories WHERE name=? AND parent_id IS NULL',(name,)).fetchone():
            root = db.execute("SELECT id FROM directories WHERE name='标准文件' AND parent_id IS NULL").fetchone() if name==TAXONOMY[0] else None
            if root:
                db.execute('UPDATE directories SET name=? WHERE id=?',(name,root['id']))
            else:
                db.execute('INSERT INTO directories(name) VALUES(?)',(name,))
    db.execute("INSERT INTO workspace_migrations VALUES('tree-directories-v3')")
    return


def favorite(core, db, user, doc, data):
    if type(data.get('favorite')) is not bool:
        raise core.Error('收藏参数须为布尔值')
    if data['favorite']:
        db.execute('INSERT OR IGNORE INTO favorites VALUES(?,?,?)', (user['id'], doc['id'], core.now()))
    else:
        db.execute('DELETE FROM favorites WHERE user_id=? AND doc_id=?', (user['id'], doc['id']))
    return {'favorite': data['favorite']}


def directory_scope(db, directory_id):
    return {r['id'] for r in db.execute('WITH RECURSIVE subtree(id) AS (SELECT id FROM directories WHERE id=? UNION SELECT d.id FROM directories d JOIN subtree p ON d.parent_id=p.id) SELECT id FROM subtree', (int(directory_id),))}


def onboarding_state(db, uid):
    row = db.execute('SELECT state FROM user_onboarding WHERE user_id=?', (uid,)).fetchone()
    return row['state'] if row else None


def finish_onboarding(core, db, user, data):
    if data.get('state') not in ('done', 'skipped'):
        raise core.Error('教程状态无效')
    db.execute("INSERT INTO user_onboarding VALUES(?,?,?) ON CONFLICT(user_id) DO UPDATE SET state=CASE WHEN user_onboarding.state='done' THEN 'done' ELSE excluded.state END,updated=excluded.updated", (user['id'], data['state'], core.now()))
    return {'state': onboarding_state(db, user['id'])}


def init_management(db):
    for table, fields in {
        'documents': [('visibility', "TEXT NOT NULL DEFAULT 'workspace'"), ('obsolete_reason', "TEXT NOT NULL DEFAULT ''")],
        'grants': [('download', 'INTEGER NOT NULL DEFAULT 1')],
        'attachments': [('purpose', "TEXT NOT NULL DEFAULT '参考资料'"), ('issue_id', 'INTEGER REFERENCES review_issues(id)')],
        'todos': [('tab', "TEXT NOT NULL DEFAULT 'overview'"), ('kind', "TEXT NOT NULL DEFAULT 'message'"), ('related_id', 'INTEGER')],
    }.items():
        columns = {r['name'] for r in db.execute('PRAGMA table_info('+table+')')}
        for name, definition in fields:
            if name not in columns:
                db.execute('ALTER TABLE '+table+' ADD COLUMN '+name+' '+definition)
    db.executescript('''
    CREATE TABLE IF NOT EXISTS platform_settings(key TEXT PRIMARY KEY,value TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS metadata_fields(id INTEGER PRIMARY KEY,name TEXT UNIQUE NOT NULL,label TEXT NOT NULL,kind TEXT NOT NULL DEFAULT 'text',required INTEGER NOT NULL DEFAULT 0);
    ''')


def directory_chain(db, directory_id):
    result, seen = [], set()
    while directory_id:
        if directory_id in seen:
            raise ValueError('目录形成循环')
        seen.add(directory_id)
        row = db.execute('SELECT * FROM directories WHERE id=?',(directory_id,)).fetchone()
        if not row:
            break
        result.append(row['id']); directory_id = row['parent_id']
    return result


def permissions(core, db, user, doc, released=False):
    user = dict(user); doc = dict(doc)
    manager = core.accounts.manages(db,user,doc)
    p = core.studio.project(db,doc['id'])
    team = db.execute('SELECT role FROM standard_team WHERE doc_id=? AND user_id=?',(doc['id'],user.get('id'))).fetchone()
    role = team['role'] if team else ''
    result = {'read':manager or bool(team) or doc.get('visibility')=='workspace',
              'edit':manager or role=='drafter', 'review':manager or role in ('expert','drafter'),
              'manage':manager, 'download':True, 'role': 'leader' if manager else role or 'observer'}
    scopes = [('directory',i) for i in reversed(directory_chain(db,doc['directory_id']))]+[('document',doc['id'])]
    scoped=False
    caps={'edit':True,'review':True}
    for scope,target in scopes:
        rows = db.execute('SELECT * FROM grants WHERE scope=? AND target_id=?',(scope,target)).fetchall()
        if rows and not manager:
            own = next((dict(r) for r in rows if r['user_id']==user['id']),None)
            if not own or own['access']=='deny':
                return {**result,'read':False,'edit':False,'review':False,'download':False}
            scoped=True
            result['read'] = True
            caps['edit'] = caps['edit'] and own['access']=='edit'
            caps['review'] = caps['review'] and own['access'] in ('edit','review')
            result['download'] = result['download'] and bool(own['download'])
    if scoped:
        result['edit']=caps['edit']
        result['review']=caps['review']
    # A public released artifact does not expose the following private working draft.
    if p and p['stage'] not in ('published','obsolete') and not manager and not team and not scoped and not released:
        result['read'] = False
    if not p:  # Read-only migration records retain their access restrictions.
        result['edit'] = False
    elif p['stage'] != 'drafting' or doc['state']=='obsolete':
        result['edit'] = False
    if p and p['stage'] not in ('drafting','consultation','review'):
        result['review'] = False
    if not result['read']:
        result.update(edit=False,review=False,download=False)
    return result


def check_access(core, db, user, doc, write=False, download=False, released=False):
    p = permissions(core,db,user,doc,released)
    if not p['read'] or write and not p['edit'] or download and not p['download']:
        raise core.Error('当前账号没有此目录或文件的'+('编辑' if write else '下载' if download else '访问')+'权限',403)
    return p


def directories(core, db, user, method, data):
    if method=='GET':
        rows=[dict(r) for r in db.execute('SELECT * FROM directories ORDER BY name,id')]
        children={}; result=[]
        for row in rows: children.setdefault(row['parent_id'],[]).append(row)
        def append(parent,depth):
            for row in sorted(children.get(parent,[]),key=lambda r:(TAXONOMY.index(r['name']) if parent is None and r['name'] in TAXONOMY else 99,r['name'])):
                result.append({**row,'depth':depth});append(row['id'],depth+1)
        append(None,0)
        return result
    core.require_role(user,'admin')
    action=data.get('action','save'); did=int(data['id']) if data.get('id') else None; parent=int(data['parent_id']) if data.get('parent_id') else None
    if did and not db.execute('SELECT 1 FROM directories WHERE id=?',(did,)).fetchone():
        raise core.Error('目录不存在',404)
    if action=='delete':
        if not did or db.execute('SELECT 1 FROM directories WHERE parent_id=?',(did,)).fetchone() or db.execute('SELECT 1 FROM documents WHERE directory_id=?',(did,)).fetchone():
            raise core.Error('请先移走目录内的文件和子目录',409)
        db.execute("DELETE FROM grants WHERE scope='directory' AND target_id=?",(did,))
        db.execute('DELETE FROM directories WHERE id=?',(did,))
    elif action=='save':
        name=core.required(data,'name',100)
        if parent and not db.execute('SELECT 1 FROM directories WHERE id=?',(parent,)).fetchone():
            raise core.Error('父目录不存在')
        if did and (parent==did or did in directory_chain(db,parent)):
            raise core.Error('不能移动到自身或子目录')
        height=db.execute('WITH RECURSIVE subtree(id,depth) AS (SELECT id,1 FROM directories WHERE id=? UNION ALL SELECT d.id,s.depth+1 FROM directories d JOIN subtree s ON d.parent_id=s.id) SELECT MAX(depth) FROM subtree',(did,)).fetchone()[0] if did else 1
        if len(directory_chain(db,parent))+(height or 1)>10:
            raise core.Error('目录最多支持10层')
        siblings=db.execute('SELECT id,name,parent_id FROM directories').fetchall()
        if any(r['id']!=did and r['name']==name and r['parent_id']==parent for r in siblings):
            raise core.Error('同级目录名称已存在',409)
        if did: db.execute('UPDATE directories SET name=?,parent_id=? WHERE id=?',(name,parent,did))
        else: did=db.execute('INSERT INTO directories(name,parent_id) VALUES(?,?)',(name,parent)).lastrowid
    else: raise core.Error('目录操作无效')
    core.audit(db,user,'维护目录',detail=json.dumps(data,ensure_ascii=False))
    return {'id':did}


def grants(core, db, user, method, query, data):
    core.require_role(user,'admin')
    if method=='GET':
        return [dict(r) for r in db.execute('SELECT g.*,u.username FROM grants g LEFT JOIN users u ON u.id=g.user_id ORDER BY g.scope,g.target_id,g.id')]
    scope=data.get('scope'); target=data.get('target_id'); uid=data.get('user_id'); access=data.get('access')
    if scope not in ('directory','document') or access not in ('read','edit','review','deny','remove'):
        raise core.Error('授权参数无效')
    table='directories' if scope=='directory' else 'documents'
    if not db.execute('SELECT 1 FROM '+table+' WHERE id=?',(target,)).fetchone() or not db.execute('SELECT 1 FROM users WHERE id=?',(uid,)).fetchone():
        raise core.Error('授权目录、文件或账号不存在')
    if access=='remove': db.execute('DELETE FROM grants WHERE scope=? AND target_id=? AND user_id=?',(scope,target,uid))
    else:
        db.execute('INSERT INTO grants(scope,target_id,user_id,access,download) VALUES(?,?,?,?,?) ON CONFLICT(scope,target_id,user_id) DO UPDATE SET access=excluded.access,download=excluded.download',(scope,target,uid,access,int(data.get('download',True) is True)))
    core.audit(db,user,'权限变更',target if scope=='document' else None,json.dumps(data,ensure_ascii=False))
    return {'ok':True}


def validate_metadata(core, db, data):
    extra=data.get('extra',{})
    if not isinstance(extra,dict) or len(json.dumps(extra,ensure_ascii=False))>10000:
        raise core.Error('扩展字段格式错误或过大')
    for field in db.execute('SELECT * FROM metadata_fields'):
        value=extra.get(field['name'],'')
        if field['required'] and value in ('',None): raise core.Error('请填写'+field['label'])
        if value not in ('',None) and (not isinstance(value,(str,int,float)) or isinstance(value,bool)):
            raise core.Error(field['label']+'格式无效')
        if value not in ('',None) and field['kind']=='number':
            import math
            try:
                if not math.isfinite(float(value)): raise ValueError()
            except (TypeError,ValueError): raise core.Error(field['label']+'须为数字')
        if value not in ('',None) and field['kind']=='date':
            from datetime import date
            try: date.fromisoformat(str(value))
            except ValueError: raise core.Error(field['label']+'须为有效日期')
    return json.dumps(extra,ensure_ascii=False)


def fields(core,db,user,method,data):
    if method=='POST':
        core.require_role(user,'admin')
        import re
        name=core.required(data,'name',40)
        if not re.fullmatch('[a-z][a-z0-9_]*',name) or data.get('kind') not in ('text','number','date'):
            raise core.Error('字段标识须为小写字母、数字或下划线，类型须有效')
        if data.get('remove'):
            db.execute('DELETE FROM metadata_fields WHERE name=?',(name,))
        else:
            db.execute('INSERT INTO metadata_fields(name,label,kind,required) VALUES(?,?,?,?) ON CONFLICT(name) DO UPDATE SET label=excluded.label,kind=excluded.kind,required=excluded.required',(name,core.required(data,'label',80),data['kind'],int(data.get('required') is True)))
        core.audit(db,user,'维护扩展字段',detail=name)
    return [dict(r) for r in db.execute('SELECT * FROM metadata_fields ORDER BY id')]


def audit_listing(core,db,user,query):
    core.require_role(user,'admin'); clauses=[]; args=[]
    for key,column in [('actor','a.actor'),('doc_id','a.doc_id')]:
        if query.get(key): clauses.append(column+'=?'); args.append(query[key])
    for key,op in [('from','>='),('to','<')]:
        if query.get(key): clauses.append('a.created'+op+'?'); args.append(date_boundary(query[key],key=='to'))
    if query.get('q'):
        clauses.append('(d.number LIKE ? OR d.title LIKE ? OR a.action LIKE ?)'); args.extend(['%'+query['q']+'%']*3)
    where=' WHERE '+' AND '.join(clauses) if clauses else ''
    sql=' FROM audit a LEFT JOIN documents d ON d.id=a.doc_id'+where
    total=db.execute('SELECT COUNT(*)'+sql,args).fetchone()[0]
    limit=min(200,max(1,int(query.get('limit',50)))); offset=max(0,int(query.get('offset',0)))
    rows=[dict(r) for r in db.execute('SELECT a.*,d.number,d.title'+sql+' ORDER BY a.id DESC LIMIT ? OFFSET ?',(*args,limit,offset))]
    return {'items':rows,'total':total,'offset':offset,'limit':limit}


def files(core,db,user,query):
    result=[]; directory=directory_scope(db,query['directory_id']) if query.get('directory_id') else None
    favorite={r[0] for r in db.execute('SELECT doc_id FROM favorites WHERE user_id=?',(user['id'],))}
    for row in db.execute('SELECT d.*,u.username AS owner,v.label,v.body FROM documents d JOIN users u ON u.id=d.owner_id JOIN versions v ON v.id=d.current_version WHERE d.id NOT IN (SELECT doc_id FROM deleted_documents) AND d.id NOT IN (SELECT doc_id FROM legacy_materials) ORDER BY d.updated DESC,d.id DESC'):
        item=dict(row); p=core.studio.project(db,row['id']); body=row['body']; release_only=False
        try: core.document(db,user,row['id'])
        except core.Error:
            if not row['release_version'] or not permissions(core,db,user,row,released=True)['read']: continue
            release_only=True
        if query.get('view')=='published':
            if not row['release_version']: continue
            release_only=True
        if release_only:
            v=db.execute('SELECT v.*,s.number,s.title FROM versions v JOIN standard_snapshots s ON s.version_id=v.id WHERE v.id=?',(row['release_version'],)).fetchone()
            if not v: continue
            item.update(number=v['number'],title=v['title'],label=v['label'],updated=v['created'],current_version=v['id'],state='obsolete' if row['state']=='obsolete' else 'published')
            p={**p,'stage':item['state']}; body=v['body']
        elif core.studio.structured(db,row['id']): body=core.studio.body_text(core.studio.clauses(db,row['id']))
        else:
            saved=db.execute("SELECT body FROM office_sessions WHERE doc_id=? AND version_id=? AND saved IS NOT NULL AND state IN ('editing','ready','error') ORDER BY updated DESC LIMIT 1",(row['id'],row['current_version'])).fetchone()
            if saved and saved['body'] is not None: body=saved['body']
        item.pop('body',None); item.update(project=p,release_only=release_only,favorite=row['id'] in favorite)
        if query.get('favorite')=='1' and not item['favorite']: continue
        if query.get('q','').lower() not in (item['title']+item['number']+body).lower(): continue
        if directory is not None and row['directory_id'] not in directory: continue
        if query.get('tag','') not in row['tags']: continue
        if query.get('state') and query['state']!=item['state']: continue
        if query.get('stage') and query['stage']!=p['stage']: continue
        if query.get('editor_type') and query['editor_type']!=p['editor_type']: continue
        if query.get('owner_id') and query['owner_id']!=str(row['owner_id']): continue
        if query.get('from') and item['updated']<date_boundary(query['from']): continue
        if query.get('to') and item['updated']>=date_boundary(query['to'],True): continue
        result.append(item)
    if query.get('sort')=='title': result.sort(key=lambda r:r['title'])
    if 'offset' in query:
        offset=max(0,int(query['offset'])); limit=min(100,max(1,int(query.get('limit',20))))
        return {'items':result[offset:offset+limit],'total':len(result),'offset':offset,'limit':limit}
    return result
