import copy
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path
import tempfile
import unittest
import yaml
from scripts.promote import image_set,promote
from scripts.configure_cloud import render


class PromotionGateTests(unittest.TestCase):
    def setUp(self):
        self.directory=tempfile.TemporaryDirectory();self.addCleanup(self.directory.cleanup)
        self.staging=Path(self.directory.name)/'staging.yaml';self.production=Path(self.directory.name)/'production.yaml'
        self.config={'resources':['application.yaml'],'images':[{'name':'orbit-'+service,'newName':'ghcr.io/example/orbit-'+service,'digest':'sha256:'+char*64} for service,char in [('gateway','a'),('catalog','b'),('orders','c'),('worker','e')]]}
        self.staging.write_text(yaml.safe_dump(self.config));self.production.write_text(yaml.safe_dump({'resources':['production-only.yaml'],'images':[]}))
        self.now=datetime.now(timezone.utc)
        self.evidence={'environment':'staging','verified_at':self.now.isoformat(),'source_commit':'d'*40,'images':image_set(self.config),
                       'observed_versions':{s:'d'*40 for s in ['gateway','catalog','orders','worker']},'checks':{'checkout':True,'idempotency':True,'fulfillment':True,'queue_healthy':True,'dead_letters':0,'requests':100,'failures':0}}

    def test_promotes_same_images_without_rebuilding_or_changing_resources(self):
        promote(self.staging,self.production,self.evidence,self.now)
        result=yaml.safe_load(self.production.read_text())
        self.assertEqual(result['images'],self.config['images']);self.assertEqual(result['resources'],['production-only.yaml'])

    def rejected(self,evidence):
        before=self.production.read_text()
        with self.assertRaises(ValueError):promote(self.staging,self.production,evidence,self.now)
        self.assertEqual(self.production.read_text(),before)

    def test_stale_or_future_evidence_is_rejected(self):
        for delta in [-1801,60]:
            evidence=copy.deepcopy(self.evidence);evidence['verified_at']=(self.now+timedelta(seconds=delta)).isoformat();self.rejected(evidence)

    def test_changed_digest_cannot_reuse_verification(self):
        evidence=copy.deepcopy(self.evidence);evidence['images']['orders']['digest']='sha256:'+'e'*64;self.rejected(evidence)

    def test_wrong_live_version_cannot_promote(self):
        evidence=copy.deepcopy(self.evidence);evidence['observed_versions']['orders']='old';self.rejected(evidence)

    def test_failed_or_insufficient_requests_cannot_promote(self):
        for field,value in [('requests',99),('failures',1),('checkout',False),('idempotency',False),('fulfillment',False),('queue_healthy',False),('dead_letters',1),('checkout','yes'),('requests',100.5)]:
            evidence=copy.deepcopy(self.evidence);evidence['checks'][field]=value;self.rejected(evidence)

    def test_wrong_environment_cannot_promote(self):
        evidence=copy.deepcopy(self.evidence);evidence['environment']='local';self.rejected(evidence)

    def test_tags_incomplete_and_duplicate_images_are_rejected(self):
        for images in [self.config['images'][:2],self.config['images']+[self.config['images'][0]],
                       [{**image,'newTag':'latest'} for image in self.config['images']]]:
            with self.assertRaises(ValueError):image_set({'images':images})


class CloudRenderingTests(unittest.TestCase):
    def test_cloud_references_include_scoped_identity_ca_and_external_secret(self):
        outputs={k:{'value':v} for k,v in {'namespace':'orbit-staging','region':'ap-south-1',
                 'secret_reader_role_arn':'arn:aws:iam::123456789012:role/secret-reader',
                 'application_secret_arn':'arn:aws:secretsmanager:ap-south-1:123456789012:secret:db','worker_role_arn':'arn:aws:iam::123456789012:role/worker','queue_url':'https://sqs.ap-south-1.amazonaws.com/123456789012/orders','dead_letter_queue_url':'https://sqs.ap-south-1.amazonaws.com/123456789012/dead'}.items()}
        with tempfile.TemporaryDirectory() as directory:
            target=Path(directory)
            self.assertEqual(render(outputs,'https://github.com/example/orbit.git',target,'-----BEGIN CERTIFICATE-----\nTEST\n-----END CERTIFICATE-----\n','staging.example.com','arn:aws:acm:ap-south-1:123456789012:certificate/11111111-2222-3333-4444-555555555555'),'staging')
            config=yaml.safe_load((target/'kustomization.yaml').read_text())
            self.assertEqual(config['namespace'],'orbit-staging');self.assertEqual(config['configMapGenerator'][0]['files'],['global-bundle.pem'])
            secret=list(yaml.safe_load_all((target/'external-secrets.yaml').read_text()))[-1]
            self.assertEqual(secret['spec']['data'][0]['remoteRef']['property'],'url')
            self.assertNotIn('password',(target/'external-secrets.yaml').read_text())
            ingress=yaml.safe_load((target/'ingress.yaml').read_text())
            self.assertEqual(ingress['metadata']['annotations']['alb.ingress.kubernetes.io/ssl-redirect'],'443')
            self.assertEqual(ingress['metadata']['annotations']['alb.ingress.kubernetes.io/scheme'],'internal')

    def test_invalid_repository_is_rejected_before_writing(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):render({'namespace':{'value':'orbit'}},'https://untrusted.example/repo',Path(directory),'unused','staging.example.com','unused')
