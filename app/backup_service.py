"""Platform-operated matched PostgreSQL/upload checkpoint service."""
import hashlib,json,os,subprocess,tarfile,uuid
from datetime import timedelta
from pathlib import Path
from .models import CloudBackup,PlatformAudit,now_utc
from sqlalchemy import text
from sqlalchemy.engine import make_url

def _sha(path):
 h=hashlib.sha256()
 with open(path,'rb') as f:
  for block in iter(lambda:f.read(1024*1024),b''):h.update(block)
 return h.hexdigest()
def run_backup(session):
 root=Path(os.environ['KAANIX_BACKUP_DIR']).resolve();uploads=Path(os.environ['KAANIX_UPLOAD_DIR']).resolve();root.mkdir(parents=True,exist_ok=True)
 lock=root/'.backup.lock'
 try:fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY)
 except FileExistsError:raise RuntimeError('A cloud backup is already running')
 backup=CloudBackup(backup_id='CB-'+uuid.uuid4().hex.upper(),status='RUNNING',started_at_utc=now_utc());session.add(backup);session.add(PlatformAudit(actor='system',action='BACKUP_STARTED',details={'backup_id':backup.backup_id},created_at_utc=now_utc()));session.commit()
 try:
  if not uploads.is_dir():raise RuntimeError('Configured upload directory is unavailable')
  stem=backup.backup_id;dump=root/(stem+'.dump');archive=root/(stem+'-uploads.tar.gz');meta=root/(stem+'.json')
  url=make_url(os.environ.get('KAANIX_CLOUD_DATABASE_URL',''))
  if not url.drivername.startswith('postgresql') or not url.database: raise RuntimeError('Managed backups require a PostgreSQL KAANIX_CLOUD_DATABASE_URL')
  env={**os.environ,'PGHOST':url.host or 'localhost','PGPORT':str(url.port or 5432),'PGUSER':url.username or '','PGDATABASE':url.database,'PGPASSWORD':url.password or ''}
  # Password is supplied through pg_dump's process environment, never an argv URL or audit record.
  subprocess.run(['pg_dump','--format=custom','--no-owner','--no-acl','--file',str(dump)],check=True,capture_output=True,text=True,env=env)
  with tarfile.open(archive,'w:gz') as t:t.add(uploads,arcname='uploads')
  revision=session.execute(text('SELECT version_num FROM alembic_version')).scalar_one_or_none() or ''
  backup.database_path=str(dump);backup.uploads_path=str(archive);backup.metadata_path=str(meta);backup.sha256=_sha(dump)+':' +_sha(archive);backup.size_bytes=dump.stat().st_size+archive.stat().st_size;backup.migration_revision=revision;backup.release_identifier=os.environ.get('KAANIX_RELEASE_IDENTIFIER','');backup.completed_at_utc=now_utc();backup.retention_expires_at_utc=backup.completed_at_utc+timedelta(days=max(1,int(os.environ.get('KAANIX_BACKUP_RETENTION_DAYS','30'))));backup.status='SUCCESS';meta.write_text(json.dumps({'backup_id':backup.backup_id,'sha256':backup.sha256,'migration':revision,'size_bytes':backup.size_bytes}),encoding='utf-8');session.add(PlatformAudit(actor='system',action='BACKUP_COMPLETED',details={'backup_id':backup.backup_id},created_at_utc=now_utc()));session.commit();return backup
 except Exception as e:
  backup.status='FAILED';backup.error_summary=str(e)[:500];backup.completed_at_utc=now_utc();session.add(PlatformAudit(actor='system',action='BACKUP_FAILED',details={'backup_id':backup.backup_id},created_at_utc=now_utc()));session.commit();raise
 finally:
  os.close(fd);lock.unlink(missing_ok=True)
def verify_backup(backup):
 paths=[Path(backup.database_path),Path(backup.uploads_path),Path(backup.metadata_path)]
 if any(not p.is_file() or p.stat().st_size<=0 for p in paths):return False
 try:
  with tarfile.open(paths[1],'r:gz') as archive: archive.getmembers()
  if backup.sha256!=_sha(paths[0])+':'+_sha(paths[1]): return False
  return subprocess.run(['pg_restore','--list',str(paths[0])],capture_output=True,text=True).returncode==0
 except (OSError,tarfile.TarError):return False

def cleanup_expired_backups(session, now=None):
 """Remove only expired files whose successful history record is retained."""
 now=now or now_utc(); rows=session.query(CloudBackup).filter(CloudBackup.status=='SUCCESS',CloudBackup.retention_expires_at_utc<now).all(); removed=0
 for row in rows:
  for raw in (row.database_path,row.uploads_path,row.metadata_path):
   path=Path(raw)
   if path.is_file(): path.unlink()
  row.status='EXPIRED'; row.error_summary='Retention cleanup completed'; session.add(PlatformAudit(actor='system',action='BACKUP_RETENTION_CLEANED',details={'backup_id':row.backup_id},created_at_utc=now));removed+=1
 session.commit();return removed
