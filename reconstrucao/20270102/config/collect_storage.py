#!/usr/bin/env python3
"""Collect coarse storage metrics for Atual Peças. Never record paths or credentials."""
import json
import os
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

STACK = 'atual-pecas-basic'
OUTPUT = Path('/home/master/recovery-atualpecas-20261105/sobre-metrics/metrics.json')
ALLOWED_BINDS = (Path('/home/master/recovery-atualpecas-20261105'), Path('/home/master/projetos/AtualPecas/stack'))
DATABASES = (('bd', 'painel_atual_pecas'), ('af7dd4d85ecb_atual-basic-postgres', 'atual_pecas'))


def cmd(*args, timeout=90):
    return subprocess.check_output(args, text=True, stderr=subprocess.PIPE, timeout=timeout).strip()


def main():
    ids = cmd('docker', 'ps', '-aq', '--filter', 'label=com.docker.compose.project=' + STACK).splitlines()
    if not ids:
        raise RuntimeError('Stack sem serviços identificados')
    containers = json.loads(cmd('docker', 'inspect', '--size', *ids))
    if any(c.get('Config', {}).get('Labels', {}).get('com.docker.compose.project') != STACK for c in containers):
        raise RuntimeError('Serviço fora do escopo')
    image_ids = sorted({c['Image'] for c in containers})
    images = json.loads(cmd('docker', 'image', 'inspect', *image_ids))
    image_bytes = sum(int(image['Size']) for image in images)
    writable_bytes = sum(int(c.get('SizeRw') or 0) for c in containers)
    paths = set()
    for c in containers:
        for mount in c['Mounts']:
            source = Path(mount['Source']).resolve()
            if mount['Type'] == 'volume' or (mount['Type'] == 'bind' and any(source == root or root in source.parents for root in ALLOWED_BINDS)):
                if source.is_file() or source.is_dir():
                    paths.add(source)
    unique = sorted((p for p in paths if not any(parent in paths for parent in p.parents)), key=str)
    if not unique:
        raise RuntimeError('Sem volumes ou arquivos da stack')
    du = cmd('du', '-s', '-B1', '-c', '--', *(str(p) for p in unique), timeout=180)
    data_bytes = int(du.splitlines()[-1].split()[0])
    db_bytes = 0
    for container, db in DATABASES:
        command = 'psql -U "$POSTGRES_USER" -d postgres -At -v ON_ERROR_STOP=1 -c "SELECT pg_database_size(\'' + db + '\')"'
        db_bytes += int(cmd('docker', 'exec', container, 'sh', '-c', command, timeout=30))
    result = {'database_bytes': db_bytes, 'total_estimated_bytes': data_bytes + image_bytes + writable_bytes,
              'generated_at': datetime.now(timezone.utc).isoformat()}
    OUTPUT.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.storage-', dir=str(OUTPUT.parent))
    try:
        with os.fdopen(fd, 'w', encoding='utf8') as out:
            json.dump(result, out)
        os.chmod(temporary, 0o644)
        os.replace(temporary, OUTPUT)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


if __name__ == '__main__':
    main()
