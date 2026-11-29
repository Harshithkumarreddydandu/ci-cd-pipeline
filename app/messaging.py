"""Amazon SQS transport; an explicit local endpoint selects test-only credentials."""
import json
import os
import boto3
from botocore.config import Config


class SQSQueue:
    def __init__(self,endpoint=None,queue_url=None,dlq_url=None,queue_name='orbit-orders',dlq_name='orbit-orders-dlq',region='ap-south-1'):
        options={'region_name':region,'config':Config(connect_timeout=2,read_timeout=5,retries={'max_attempts':1,'mode':'standard'})}
        if endpoint:
            options.update(endpoint_url=endpoint,aws_access_key_id='local-test',aws_secret_access_key='local-test')
        self.client=boto3.client('sqs',**options)
        self.queue_url,self.dlq_url=queue_url,dlq_url
        self.queue_name,self.dlq_name=queue_name,dlq_name

    @classmethod
    def from_env(cls):
        return cls(endpoint=os.getenv('SQS_ENDPOINT_URL'),queue_url=os.getenv('SQS_QUEUE_URL'),dlq_url=os.getenv('SQS_DLQ_URL'),
                   queue_name=os.getenv('SQS_QUEUE_NAME','orbit-orders'),dlq_name=os.getenv('SQS_DLQ_NAME','orbit-orders-dlq'),region=os.getenv('AWS_REGION','ap-south-1'))

    def resolve(self):
        if not self.queue_url:self.queue_url=self.client.get_queue_url(QueueName=self.queue_name)['QueueUrl']
        if not self.dlq_url:self.dlq_url=self.client.get_queue_url(QueueName=self.dlq_name)['QueueUrl']

    def send(self,event):
        self.resolve()
        self.client.send_message(QueueUrl=self.queue_url,MessageBody=json.dumps(event))

    def receive(self):
        self.resolve()
        return self.client.receive_message(QueueUrl=self.queue_url,MaxNumberOfMessages=10,WaitTimeSeconds=1).get('Messages',[])

    def delete(self,message):
        self.client.delete_message(QueueUrl=self.queue_url,ReceiptHandle=message['ReceiptHandle'])

    def stats(self):
        self.resolve()
        def count(url):
            return int(self.client.get_queue_attributes(QueueUrl=url,AttributeNames=['ApproximateNumberOfMessages'])['Attributes']['ApproximateNumberOfMessages'])
        return {'ready':count(self.queue_url),'dead_letters':count(self.dlq_url)}
