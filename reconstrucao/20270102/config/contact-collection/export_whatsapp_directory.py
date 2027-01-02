"""Extrai somente metadados de contatos do bot; não exporta textos de mensagens."""
import fcntl
import json
import os
from pathlib import Path
import subprocess
import tempfile

BASE=Path('/home/master/recovery-atualpecas-20261105/contacts-collection')
DEST=BASE/'whatsapp-directory.json'
BOT='atual-pecas-basic-bot-api-1'
QUERY=r'''
import json,sys
from modules.ops_identity import _db_connect
c=_db_connect()
try:
 c.set_session(readonly=True,autocommit=True)
 with c.cursor() as q:
  q.execute("SET statement_timeout='45s'")
  q.execute("""SELECT c.id,c.phone_e164,c.registered_name,c.business_name,c.auto_name,
       c.first_seen_at,c.last_seen_at,array_agg(DISTINCT i.session ORDER BY i.session)
       FROM ops.clients c JOIN ops.client_identities i ON i.client_id=c.id
       WHERE i.session IN ('atual','atual-02','atual-03') GROUP BY c.id ORDER BY c.id""")
  contacts=[{'id':r[0],'phone':r[1],'name':r[2] or r[4], 'business_name':r[3],
             'first_seen':r[5].isoformat() if r[5] else None,'last_seen':r[6].isoformat() if r[6] else None,
             'sessions':r[7]} for r in q.fetchall()]
  q.execute("""SELECT a.client_id,(m.occurred_at AT TIME ZONE 'America/Sao_Paulo')::date,count(*)
       FROM ops.attendance_messages m JOIN ops.attendances a ON a.id=m.attendance_id
       WHERE m.direction='IN' AND a.client_id IS NOT NULL AND a.session IN ('atual','atual-02','atual-03')
       GROUP BY a.client_id,2 ORDER BY a.client_id,2""")
  activity=[{'id':r[0],'date':r[1].isoformat(),'count':r[2]} for r in q.fetchall()]
  q.execute('SELECT now()');generated=q.fetchone()[0].isoformat()
  json.dump({'version':1,'generated_at':generated,'contacts':contacts,'activity':activity},sys.stdout,ensure_ascii=False,separators=(',',':'))
finally:c.close()
'''

def main():
    BASE.mkdir(mode=0o700,parents=True,exist_ok=True)
    if BASE.is_symlink() or not BASE.is_dir():raise RuntimeError('Diretório de coleta inválido')
    with (BASE/'export.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:return
        result=subprocess.run(['docker','exec',BOT,'python','-c',QUERY],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=90)
        if result.returncode:raise RuntimeError('Falha na consulta interna de contatos')
        data=json.loads(result.stdout)
        if data.get('version')!=1 or not isinstance(data.get('contacts'),list) or not isinstance(data.get('activity'),list):raise RuntimeError('Dados de contatos inválidos')
        fd,tmp=tempfile.mkstemp(prefix='.whatsapp-',dir=BASE)
        try:
            os.fchmod(fd,0o600)
            with os.fdopen(fd,'wb') as stream:stream.write(result.stdout);stream.flush();os.fsync(stream.fileno())
            os.replace(tmp,DEST)
        finally:
            if os.path.exists(tmp):os.unlink(tmp)

if __name__=='__main__':main()
