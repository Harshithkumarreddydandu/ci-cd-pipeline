"""Create missing local credentials, preserving values the user has already chosen."""
from pathlib import Path
import secrets

path=Path('.env')
text=path.read_text() if path.exists() else ''
keys={line.split('=',1)[0] for line in text.splitlines() if '=' in line and not line.startswith('#')}
added=[]
for key in ('GRAFANA_PASSWORD','POSTGRES_PASSWORD'):
    if key not in keys:
        text=text.rstrip()+'\n'+key+'='+secrets.token_urlsafe(32)+'\n'
        added.append(key)
path.write_text(text.lstrip('\n'))
path.chmod(0o600)
print('Local environment ready. Added: '+(', '.join(added) or 'none; existing credentials preserved'))
