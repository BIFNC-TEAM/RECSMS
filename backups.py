"""Consistent database bundles with immutable file objects and recovery verification."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
import zipfile
from contextlib import closing

LOCK=threading.Lock()
OBJECT_COLUMNS={'attachments':['data'],'office_files':['data'],'office_sessions':['source','saved'],'user_profiles':['avatar']}


def folder(core):
    path=Path(os.environ.get('STANDARD_BACKUP_DIR',str(core.DB.parent/'backups')))
    path.mkdir(parents=True,exist_ok=True)
    return path


def resolve(core,name):
    if not isinstance(name,str) or not re.fullmatch(r'backup-[0-9-]+\.zip',name): raise core.Error('备份名称无效')
    path=folder(core)/name
    if not path.is_file(): raise core.Error('备份不存在',404)
    return path


def settings(db):
    row=db.execute("SELECT value FROM platform_settings WHERE key='backup-policy'").fetchone()
    return json.loads(row['value']) if row else {'enabled':False,'hours':24}


def pg_environment():
    from psycopg.conninfo import conninfo_to_dict
    config=conninfo_to_dict(os.environ['DATABASE_URL']);env=os.environ.copy()
    for key,var in {'host':'PGHOST','port':'PGPORT','dbname':'PGDATABASE','user':'PGUSER','password':'PGPASSWORD','sslmode':'PGSSLMODE','options':'PGOPTIONS'}.items():
        if key in config: env[var]=config[key]
    return env


def create(core):
    if not LOCK.acquire(blocking=False): raise core.Error('已有备份或恢复验证正在运行',409)
    root=folder(core); name='backup-'+str(time.time_ns())+'.zip'; target=root/name
    state={'name':name,'created':core.now(),'status':'running'}
    try:
        with tempfile.TemporaryDirectory(prefix='standard-backup-') as temp:
            work=Path(temp); files={}; counts={}
            if core.database.production():
                binary=shutil.which('pg_dump')
                if not binary: raise core.Error('生产备份需要安装 PostgreSQL 客户端 pg_dump')
                payload=work/'database.dump'
                with core.connection() as db:
                    db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
                    snapshot=db.execute('SELECT pg_export_snapshot()').fetchone()[0]
                    result=subprocess.run([binary,'--format=custom','--no-owner','--no-acl','--snapshot',snapshot,'--file',str(payload)],env=pg_environment(),capture_output=True,timeout=600)
                    if result.returncode: raise core.Error('pg_dump 失败，请检查数据库连接与客户端版本')
                    refs=collect_objects(db)
                    for table in ('documents','versions','attachments','audit','standard_projects'):
                        counts[table]=db.execute('SELECT COUNT(*) FROM '+table).fetchone()[0]
                backend='postgresql'
            else:
                payload=work/'database.db'
                with closing(sqlite3.connect(core.DB)) as source,closing(sqlite3.connect(payload)) as copy:
                    source.backup(copy); copy.execute('PRAGMA secure_delete=ON'); copy.execute('DELETE FROM sessions')
                    core.phone_auth.clear_ephemeral(copy); copy.commit()
                    if copy.execute('PRAGMA integrity_check').fetchone()[0]!='ok': raise core.Error('数据库完整性校验失败')
                    refs=collect_objects(copy)
                    for table in ('documents','versions','attachments','audit','standard_projects'):
                        counts[table]=copy.execute('SELECT COUNT(*) FROM '+table).fetchone()[0]
                backend='sqlite'
            files[payload.name]=payload.read_bytes()
            for digest,reference in refs.items(): files['objects/'+digest]=core.object_store.get(reference)
            config={k:os.environ.get(k,'') for k in ('COS_REGION','COS_BUCKET','COS_PREFIX','REDIS_PREFIX','STANDARD_COOKIE_SECURE')}
            files['deployment.json']=json.dumps(config,ensure_ascii=False).encode()
            manifest={'schema':'standard-platform-backup-1','created':state['created'],'backend':backend,'counts':counts,'files':{k:hashlib.sha256(v).hexdigest() for k,v in files.items()},'configuration':'Application settings, roles and grants are in the database. Deployment secrets must be restored from the operator secret store.'}
            temporary=target.with_suffix('.part')
            with zipfile.ZipFile(temporary,'w',zipfile.ZIP_DEFLATED) as bundle:
                for key,value in files.items(): bundle.writestr(key,value)
                bundle.writestr('manifest.json',json.dumps(manifest,ensure_ascii=False))
            temporary.replace(target)
        state.update(status='complete',size=target.stat().st_size,counts=counts)
        state['verification']=verify(core,name)
        return state
    except Exception as error:
        state.update(status='failed',error=str(error)); raise
    finally:
        (root/(name+'.json')).write_text(json.dumps(state,ensure_ascii=False),encoding='utf-8')
        LOCK.release()


def collect_objects(db):
    import object_store
    refs={}
    for table,columns in OBJECT_COLUMNS.items():
        for column in columns:
            for row in db.execute('SELECT '+column+' FROM '+table+' WHERE '+column+' IS NOT NULL'):
                value=row[0]; match=object_store.reference(value)
                if match: refs[match[2].decode()]=value
    return refs


def verify(core,name):
    path=resolve(core,name)
    with zipfile.ZipFile(path) as bundle:
        manifest=json.loads(bundle.read('manifest.json'))
        if manifest.get('schema')!='standard-platform-backup-1': raise core.Error('备份格式无效')
        if set(manifest.get('counts',{}))!={'documents','versions','attachments','audit','standard_projects'}: raise core.Error('备份记录清单无效')
        if set(bundle.namelist())!=set(manifest['files'])|{'manifest.json'}: raise core.Error('备份清单不一致')
        for filename,digest in manifest['files'].items():
            if hashlib.sha256(bundle.read(filename)).hexdigest()!=digest: raise core.Error('备份文件校验失败：'+filename)
        if manifest['backend']=='sqlite':
            with tempfile.TemporaryDirectory(prefix='standard-recovery-drill-') as tmp:
                restored=Path(tmp)/'recovered.db'; restored.write_bytes(bundle.read('database.db'))
                with closing(sqlite3.connect(restored)) as db:
                    if db.execute('PRAGMA integrity_check').fetchone()[0]!='ok' or db.execute('PRAGMA foreign_key_check').fetchone(): raise core.Error('恢复数据库完整性检查失败')
                    for table,count in manifest['counts'].items():
                        if db.execute('SELECT COUNT(*) FROM '+table).fetchone()[0]!=count: raise core.Error('恢复数据数量不一致')
                    for digest in collect_objects(db):
                        if 'objects/'+digest not in manifest['files']: raise core.Error('备份缺少关联原文件')
            return {'at':core.now(),'status':'passed','detail':'已在临时数据库恢复，核对外键、记录数量及全部文件摘要'}
        binary=shutil.which('pg_restore')
        if not binary: raise core.Error('校验生产备份需要 pg_restore')
        with tempfile.TemporaryDirectory() as tmp:
            dump=Path(tmp)/'database.dump';dump.write_bytes(bundle.read('database.dump'))
            result=subprocess.run([binary,'--list',str(dump)],capture_output=True,timeout=60)
            if result.returncode: raise core.Error('PostgreSQL 备份目录校验失败')
        return {'at':core.now(),'status':'archive-checked','detail':'归档与对象摘要已核验，生产恢复演练须使用独立 PostgreSQL 实例'}


def restore(core,path,target):
    """Offline SQLite recovery. Materialize object bytes so recovered files are self-contained."""
    with zipfile.ZipFile(path) as bundle:
        manifest=json.loads(bundle.read('manifest.json'))
        if manifest.get('schema')!='standard-platform-backup-1' or manifest['backend']!='sqlite': raise RuntimeError('此恢复命令接受 SQLite 完整备份包')
        for name,digest in manifest['files'].items():
            if hashlib.sha256(bundle.read(name)).hexdigest()!=digest: raise RuntimeError('备份摘要不匹配')
        target=Path(target)
        if target.exists(): raise RuntimeError('恢复目标必须是新文件，拒绝覆盖现有数据库')
        target.parent.mkdir(parents=True,exist_ok=True)
        staging=target.with_suffix('.recovering')
        if staging.exists(): raise RuntimeError('恢复暂存文件已存在，请确认上次恢复状态后重试')
        try:
            staging.write_bytes(bundle.read('database.db'))
            with closing(sqlite3.connect(staging)) as db:
                db.row_factory=sqlite3.Row
                for table,columns in OBJECT_COLUMNS.items():
                    for column in columns:
                        for row in db.execute('SELECT rowid,'+column+' FROM '+table+' WHERE '+column+' IS NOT NULL').fetchall():
                            ref=core.object_store.reference(row[1])
                            if ref: db.execute('UPDATE '+table+' SET '+column+'=? WHERE rowid=?',(bundle.read('objects/'+ref[2].decode()),row[0]))
                db.execute('DELETE FROM sessions');db.execute('DELETE FROM standard_locks');db.execute('DELETE FROM standard_presence')
                # A restored server cannot resume the old editor's browser connections.
                # Preserve its last durable Word save as a version before releasing locks.
                for session in db.execute("SELECT * FROM office_sessions WHERE state IN ('editing','ready','error')").fetchall():
                    doc=core.document(db,{'role':'admin'},session['doc_id'])
                    saved=session['saved']
                    if saved and saved!=session['source'] and doc['current_version']==session['version_id'] and doc['state'] in ('draft','public'):
                        source=db.execute('SELECT * FROM versions WHERE id=?',(session['version_id'],)).fetchone()
                        actor=db.execute('SELECT * FROM users WHERE id=?',(session['user_id'],)).fetchone()
                        vid=core.add_version(db,actor,doc,{'label':'恢复暂存-'+str(time.time_ns()),'note':'从备份恢复最后一次 Word 回写','body':core.onlyoffice.docx_text(core,saved)},source)
                        db.execute('INSERT INTO office_files VALUES(?,?,?) ON CONFLICT(version_id) DO UPDATE SET data=excluded.data,sha256=excluded.sha256',(vid,saved,hashlib.sha256(saved).hexdigest()))
                        core.audit(db,actor,'恢复 Word 暂存',doc['id'],str(vid))
                    db.execute("UPDATE office_sessions SET state='committed',active_users='[]' WHERE key=?",(session['key'],))
                core.phone_auth.clear_ephemeral(db);db.commit()
                if db.execute('PRAGMA integrity_check').fetchone()[0]!='ok' or db.execute('PRAGMA foreign_key_check').fetchone(): raise RuntimeError('恢复校验失败')
            staging.replace(target)
        finally:
            if staging.exists(): staging.unlink()


def route(core,db,user,method,data):
    core.require_role(user,'admin')
    if method=='POST':
        action=data.get('action')
        if action=='policy':
            hours=int(data.get('hours',24))
            if not 1<=hours<=720: raise core.Error('备份间隔须为1至720小时')
            db.execute("INSERT INTO platform_settings VALUES('backup-policy',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(json.dumps({'enabled':data.get('enabled') is True,'hours':hours}),))
        elif action=='create':
            db.commit(); result=create(core);core.audit(db,user,'创建完整备份',detail=result['name']);return result
        elif action=='verify':
            result=verify(core,data.get('name')); path=resolve(core,data['name']);record=path.with_name(path.name+'.json')
            value=json.loads(record.read_text(encoding='utf-8'));value['verification']=result;record.write_text(json.dumps(value,ensure_ascii=False),encoding='utf-8')
            core.audit(db,user,'备份恢复验证',detail=data['name']); return result
        else: raise core.Error('备份操作无效')
        core.audit(db,user,'修改备份策略',detail=json.dumps(data))
    records=[]
    for path in sorted(folder(core).glob('backup-*.zip.json'),reverse=True):
        records.append(json.loads(path.read_text(encoding='utf-8')))
    return {'policy':settings(db),'items':records,'backend':'PostgreSQL' if core.database.production() else 'SQLite','pg_tools':bool(shutil.which('pg_dump') and shutil.which('pg_restore'))}


def tick(core):
    with core.connection() as db: policy=settings(db)
    if not policy['enabled']: return
    records=list(folder(core).glob('backup-*.zip.json'))
    last=max((p.stat().st_mtime for p in records),default=0)
    if time.time()-last<policy['hours']*3600: return
    with core.database.job_lock('backup') as acquired:
        if not acquired: return
        try:
            result=create(core)
            with core.connection() as db: core.audit(db,{'username':'backup-scheduler'},'定时完整备份',detail=result['name'])
        except Exception as error:
            with core.connection() as db:
                for user in db.execute("SELECT id FROM users WHERE role='admin'").fetchall():
                    db.execute('INSERT INTO todos(user_id,message,created,tab) VALUES(?,?,?,?)',(user['id'],'备份失败：'+str(error),core.now(),'admin'))
