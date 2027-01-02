"""Backup nativo privado da base do WhatsApp, sem expor credenciais em argumentos."""
import fcntl,os,shutil,subprocess,tempfile
from datetime import datetime
from pathlib import Path
BASE=Path('/home/master/recovery-atualpecas-20261105/contacts-collection')
DEST=BASE/'backups'
SOURCE="import json,sys;from modules.ops_identity import _load_config;c=_load_config();json.dump({k:c[k] for k in ('db_host','db_port','db_name','db_user','db_password')},sys.stdout)"
SINK='''import sys,json,os,tempfile,shutil
from pathlib import Path
from app.commercial_backup import make_database_backup
c=json.load(sys.stdin);pwdir=Path(tempfile.mkdtemp(prefix='ops-backup-auth-'));os.chmod(pwdir,0o700);pw=pwdir/'p';pw.write_text(str(c['db_password']));os.chmod(pw,0o600)
try:
 work,archive=make_database_backup({'host':str(c['db_host']),'port':str(c['db_port']),'dbname':str(c['db_name']),'user':str(c['db_user'])},pw)
 try:
  with archive.open('rb') as f:shutil.copyfileobj(f,sys.stdout.buffer,1024*1024)
 finally:shutil.rmtree(work)
finally:shutil.rmtree(pwdir)
'''
def main():
    DEST.mkdir(mode=0o700,parents=True,exist_ok=True)
    if DEST.is_symlink():raise RuntimeError('Diretório de backup inválido')
    if shutil.disk_usage(DEST).free<5*1024**3:raise RuntimeError('Espaço insuficiente para backup seguro')
    with (BASE/'backup.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:return
        fd,tmp=tempfile.mkstemp(prefix='.backup-',suffix='.part',dir=DEST)
        try:
            os.fchmod(fd,0o600)
            with os.fdopen(fd,'wb') as out:
                p1=subprocess.Popen(['docker','exec','atual-pecas-basic-bot-api-1','python','-c',SOURCE],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
                p2=subprocess.Popen(['docker','exec','-i','atual-pecas-basic-panel-primary-1','python','-c',SINK],stdin=p1.stdout,stdout=out,stderr=subprocess.DEVNULL)
                p1.stdout.close()
                try:p2.wait(timeout=360);p1.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    p2.kill();p1.kill();p2.wait();p1.wait();raise RuntimeError('Tempo de backup excedido') from None
                if p1.returncode or p2.returncode:raise RuntimeError('Falha ao gerar backup do WhatsApp')
                out.flush();os.fsync(out.fileno())
            if Path(tmp).stat().st_size<100:raise RuntimeError('Backup operacional vazio')
            stamp=datetime.now().strftime('%Y%m%d-%H%M%S')
            target=DEST/('whatsapp-contatos-'+stamp+'.dump')
            if target.exists():raise RuntimeError('Backup já existe para este horário')
            os.link(tmp,target);os.unlink(tmp)
        finally:
            if os.path.exists(tmp):os.unlink(tmp)
if __name__=='__main__':main()
