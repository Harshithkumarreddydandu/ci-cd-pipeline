"""Create the external database Secret in an explicitly selected cluster."""
import argparse
import getpass
import json
import subprocess
from urllib.parse import urlsplit

parser=argparse.ArgumentParser()
parser.add_argument('--context',required=True)
args=parser.parse_args()
url=getpass.getpass('PostgreSQL connection URL (hidden; include TLS options): ')
parts=urlsplit(url)
if parts.scheme not in {'postgres','postgresql'} or not parts.hostname or not parts.username or not parts.path.strip('/'):
    parser.error('A complete PostgreSQL URL is required')
subprocess.run(['kubectl','--context',args.context,'apply','-f','deploy/base/namespace.yaml'],check=True)
secret={'apiVersion':'v1','kind':'Secret','metadata':{'name':'orbit-database','namespace':'orbit'},'stringData':{'url':url}}
subprocess.run(['kubectl','--context',args.context,'apply','-f','-'],input=json.dumps(secret),text=True,check=True)
print('Database Secret configured. Connection URL was not written to disk.')
