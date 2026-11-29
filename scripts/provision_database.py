"""Provision a separate app DB role via RDS-managed master secret, outside TF state.

Run only from an approved VPC-connected administrator workstation/runner.
"""
import argparse
import json
from pathlib import Path
import secrets
import subprocess
from urllib.parse import quote

import psycopg
from psycopg import sql

parser=argparse.ArgumentParser()
parser.add_argument('--outputs',type=Path,required=True)
parser.add_argument('--ca-bundle',type=Path,required=True,help='Trusted RDS root CA bundle for verify-full')
args=parser.parse_args()
v={k:x['value'] for k,x in json.loads(args.outputs.read_text()).items()}
if not args.ca_bundle.is_file():raise ValueError('RDS CA bundle is required')

def aws(*command):
    result=subprocess.run(['aws','--region',v['region'],*command,'--output','json'],capture_output=True,text=True,check=True)
    return json.loads(result.stdout)
master=json.loads(aws('secretsmanager','get-secret-value','--secret-id',v['database_master_secret_arn'])['SecretString'])
try:
    existing=json.loads(aws('secretsmanager','get-secret-value','--secret-id',v['application_secret_arn'])['SecretString'])
    password=existing['password']
except subprocess.CalledProcessError as error:
    # An empty newly-created Secret is the only recoverable read failure.
    # stderr is suppressed for the subsequent controlled lookup below; other failures must stop.
    description=aws('secretsmanager','describe-secret','--secret-id',v['application_secret_arn'])
    if description.get('VersionIdsToStages'):raise RuntimeError('Cannot read existing application credential; refusing rotation') from error
    password=secrets.token_urlsafe(40)
with psycopg.connect(host=v['database_host'],dbname=v['database_name'],user=master['username'],password=master['password'],
                     sslmode='verify-full',sslrootcert=str(args.ca_bundle),connect_timeout=10) as connection:
    connection.execute('SELECT pg_advisory_xact_lock(746282)')
    if not connection.execute('SELECT 1 FROM pg_roles WHERE rolname = %s',('orbit_app',)).fetchone():
        connection.execute(sql.SQL('CREATE ROLE orbit_app LOGIN PASSWORD {}').format(sql.Literal(password)))
    else:
        connection.execute(sql.SQL('ALTER ROLE orbit_app PASSWORD {}').format(sql.Literal(password)))
    connection.execute('GRANT CONNECT ON DATABASE orbit TO orbit_app')
    connection.execute('GRANT USAGE, CREATE ON SCHEMA public TO orbit_app')
# App containers use libpq's system CA trust. RDS CA must be mounted in the cloud workload.
url='postgresql://orbit_app:'+quote(password,safe='')+'@'+v['database_host']+'/'+v['database_name']+'?sslmode=verify-full&sslrootcert=/etc/rds-ca/global-bundle.pem'
payload=json.dumps({'SecretId':v['application_secret_arn'],'SecretString':json.dumps({'url':url,'password':password})})
# Secrets are sent to AWS through stdin, never command arguments or temporary files.
subprocess.run(['aws','--region',v['region'],'secretsmanager','put-secret-value','--cli-input-json','file:///dev/stdin'],input=payload,text=True,stdout=subprocess.DEVNULL,check=True)
print('Application DB role and Secrets Manager value provisioned; no credential was written to Terraform state.')
