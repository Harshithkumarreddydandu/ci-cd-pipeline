"""Render account-specific GitOps references from non-secret Terraform outputs."""
import argparse
import copy
import json
from pathlib import Path
import re
import yaml


def render(outputs,repository,target,ca_bundle,hostname,certificate_arn):
    values={key:value['value'] for key,value in outputs.items()}
    namespace=values['namespace']
    if namespace not in {'orbit','orbit-staging'}:raise ValueError('Unknown cloud namespace')
    if not re.fullmatch(r'https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:\.git)?',repository):raise ValueError('Use the GitHub repository HTTPS URL')
    if not re.fullmatch(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}',hostname):
        raise ValueError('Provide a DNS hostname covered by the ACM certificate')
    if not re.fullmatch(r'arn:aws:acm:'+re.escape(values['region'])+r':[0-9]{12}:certificate/[a-f0-9-]+',certificate_arn):
        raise ValueError('Provide an ACM certificate ARN in the cluster region')
    for key,service in [('secret_reader_role_arn','iam'),('application_secret_arn','secretsmanager'),('worker_role_arn','iam')]:
        if not values[key].startswith('arn:aws:'+service+':'):raise ValueError('Invalid Terraform ARN output')
    if '-----BEGIN CERTIFICATE-----' not in ca_bundle:
        raise ValueError('Provide the public RDS CA PEM bundle')
    environment='production' if namespace=='orbit' else 'staging'
    target.mkdir(parents=True,exist_ok=True)
    resources=list(yaml.safe_load_all(Path('deploy/cloud/external-secrets.yaml').read_text()))
    resources[0]['metadata']['annotations']['eks.amazonaws.com/role-arn']=values['secret_reader_role_arn']
    resources[1]['spec']['provider']['aws']['region']=values['region']
    resources[2]['spec']['data'][0]['remoteRef']['key']=values['application_secret_arn']
    (target/'external-secrets.yaml').write_text(yaml.safe_dump_all(resources,sort_keys=False))
    # target is required to be deploy/environments/{environment}; paths remain repo relative.
    (target/'global-bundle.pem').write_text(ca_bundle)
    config={'apiVersion':'kustomize.config.k8s.io/v1beta1','kind':'Kustomization','namespace':namespace,
            'resources':['../../overlays/'+environment,'external-secrets.yaml'],
            'configMapGenerator':[{'name':'rds-ca','files':['global-bundle.pem']}],
            'patches':[{'target':{'kind':'Deployment','name':'orders'},'patch':yaml.safe_dump({
                'apiVersion':'apps/v1','kind':'Deployment','metadata':{'name':'orders'},
                'spec':{'template':{'spec':{'volumes':[{'name':'rds-ca','configMap':{'name':'rds-ca'}}],
                    'containers':[{'name':'orders','volumeMounts':[{'name':'rds-ca','mountPath':'/etc/rds-ca','readOnly':True}]}]}}}})}]}
    config['patches'].append({'target':{'kind':'Deployment','name':'worker'},'patch':yaml.safe_dump({
        'apiVersion':'apps/v1','kind':'Deployment','metadata':{'name':'worker'},
        'spec':{'template':{'spec':{'volumes':[{'name':'rds-ca','configMap':{'name':'rds-ca'}}],
            'containers':[{'name':'worker','volumeMounts':[{'name':'rds-ca','mountPath':'/etc/rds-ca','readOnly':True}],
                           'env':[{'name':'SQS_QUEUE_URL','value':values['queue_url']},{'name':'SQS_DLQ_URL','value':values['dead_letter_queue_url']},{'name':'AWS_REGION','value':values['region']}]}]}}}})})
    config['patches'].append({'target':{'kind':'ServiceAccount','name':'orbit-worker'},'patch':yaml.safe_dump({
        'apiVersion':'v1','kind':'ServiceAccount','metadata':{'name':'orbit-worker','annotations':{'eks.amazonaws.com/role-arn':values['worker_role_arn']}}})})
    annotations={'alb.ingress.kubernetes.io/listen-ports':'[{"HTTP":80},{"HTTPS":443}]',
                 'alb.ingress.kubernetes.io/ssl-redirect':'443','alb.ingress.kubernetes.io/certificate-arn':certificate_arn,
                 'alb.ingress.kubernetes.io/scheme':'internet-facing' if environment=='production' else 'internal'}
    if environment=='staging':
        annotations.update({'alb.ingress.kubernetes.io/target-type':'ip','alb.ingress.kubernetes.io/healthcheck-path':'/readyz'})
        ingress={'apiVersion':'networking.k8s.io/v1','kind':'Ingress','metadata':{'name':'gateway','annotations':annotations},
                 'spec':{'ingressClassName':'alb','rules':[{'host':hostname,'http':{'paths':[{'path':'/','pathType':'Prefix','backend':{'service':{'name':'gateway','port':{'number':8080}}}}]}}]}}
        (target/'ingress.yaml').write_text(yaml.safe_dump(ingress,sort_keys=False));config['resources'].append('ingress.yaml')
    else:
        config['patches'].append({'target':{'kind':'Ingress','name':'gateway'},'patch':yaml.safe_dump({'apiVersion':'networking.k8s.io/v1','kind':'Ingress','metadata':{'name':'gateway','annotations':annotations}})})
        config['patches'].append({'target':{'kind':'Ingress','name':'gateway'},'patch':yaml.safe_dump([{'op':'add','path':'/spec/rules/0/host','value':hostname}])})
    (target/'kustomization.yaml').write_text(yaml.safe_dump(config,sort_keys=False))
    template='application.yaml' if environment=='production' else 'staging.yaml'
    application=yaml.safe_load(Path('deploy/argocd',template).read_text())
    application['spec']['source'].update({'repoURL':repository,'path':'deploy/environments/'+environment})
    (target/'application.yaml').write_text(yaml.safe_dump(application,sort_keys=False))
    project=yaml.safe_load(Path('deploy/argocd/project.yaml').read_text())
    project['spec']['sourceRepos']=[repository]
    (target/'project.yaml').write_text(yaml.safe_dump(project,sort_keys=False))
    return environment


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--outputs',type=Path,required=True)
    parser.add_argument('--repository',required=True)
    parser.add_argument('--rds-ca-bundle',type=Path,required=True)
    parser.add_argument('--hostname',required=True)
    parser.add_argument('--certificate-arn',required=True)
    args=parser.parse_args()
    outputs=json.loads(args.outputs.read_text())
    environment='production' if outputs['namespace']['value']=='orbit' else 'staging'
    directory=Path('deploy/environments')/environment
    render(outputs,args.repository,directory,args.rds_ca_bundle.read_text(),args.hostname,args.certificate_arn)
    print('Generated '+str(directory)+'. Review and commit these non-secret GitOps references.')
