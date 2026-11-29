"""Wait for the explicitly configured local SQS-compatible integration broker."""
import os,time
import boto3
from botocore.config import Config
client=boto3.client('sqs',endpoint_url=os.environ['TEST_SQS_ENDPOINT'],region_name='ap-south-1',aws_access_key_id='test-only',aws_secret_access_key='test-only',config=Config(connect_timeout=1,read_timeout=2,retries={'max_attempts':0}))
for _ in range(60):
    try:client.list_queues();break
    except Exception:time.sleep(1)
else:raise RuntimeError('Test broker failed to start')
