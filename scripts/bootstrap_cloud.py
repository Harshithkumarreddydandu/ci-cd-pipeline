"""Install AWS platform controllers with pinned charts and workload IAM roles."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile
import yaml

parser=argparse.ArgumentParser()
parser.add_argument('--outputs',type=Path,required=True)
parser.add_argument('--context',required=True)
for name in ['load-balancer','metrics-server','autoscaler','external-secrets']:
    parser.add_argument('--'+name+'-chart-version',required=True)
parser.add_argument('--autoscaler-image-tag',required=True,help='Match the EKS Kubernetes minor, for example v1.36.x')
args=parser.parse_args()
v={k:x['value'] for k,x in json.loads(args.outputs.read_text()).items()}
if not args.autoscaler_image_tag.startswith('v'+v['kubernetes_version']+'.'):
    raise ValueError('Autoscaler image minor must match the EKS Kubernetes minor')
config=json.loads(subprocess.check_output(['kubectl','--context',args.context,'config','view','--minify','-o','json'],text=True))
if config['clusters'][0]['cluster']['server']!=v['cluster_endpoint']:
    raise ValueError('Selected kube context does not match the Terraform cluster endpoint')
repos={'eks':'https://aws.github.io/eks-charts','metrics-server':'https://kubernetes-sigs.github.io/metrics-server/',
       'autoscaler':'https://kubernetes.github.io/autoscaler','external-secrets':'https://charts.external-secrets.io'}
for name,url in repos.items():subprocess.run(['helm','repo','add',name,url],check=True)
subprocess.run(['helm','repo','update'],check=True)
chart=yaml.safe_load(subprocess.check_output(['helm','show','chart','eks/aws-load-balancer-controller','--version',args.load_balancer_chart_version],text=True))
if str(chart.get('appVersion','')).removeprefix('v')!='3.6.3':
    raise ValueError('Vendored controller IAM policy targets appVersion 3.6.3; review/update both policy and chart together')
subprocess.run(['kubectl','--context',args.context,'apply','-f','deploy/cloud/storage-class.yaml'],check=True)
charts=[
 ('aws-load-balancer-controller','eks/aws-load-balancer-controller','kube-system',args.load_balancer_chart_version,
  {'clusterName':v['cluster_name'],'region':v['region'],'vpcId':v['vpc_id'],'serviceAccount':{'create':True,'name':'aws-load-balancer-controller','annotations':{'eks.amazonaws.com/role-arn':v['controller_roles']['load_balancer']}}}),
 ('metrics-server','metrics-server/metrics-server','kube-system',args.metrics_server_chart_version,{}),
 ('cluster-autoscaler','autoscaler/cluster-autoscaler','kube-system',args.autoscaler_chart_version,
  {'autoDiscovery':{'clusterName':v['cluster_name']},'awsRegion':v['region'],'image':{'tag':args.autoscaler_image_tag},'rbac':{'serviceAccount':{'create':True,'name':'cluster-autoscaler','annotations':{'eks.amazonaws.com/role-arn':v['controller_roles']['autoscaler']}}},'extraArgs':{'balance-similar-node-groups':True,'skip-nodes-with-system-pods':False}}),
 ('external-secrets','external-secrets/external-secrets','external-secrets',args.external_secrets_chart_version,{'installCRDs':True})
]
with tempfile.TemporaryDirectory() as directory:
    for release,chart,namespace,version,values in charts:
        file=Path(directory)/(release+'.yaml');file.write_text(yaml.safe_dump(values))
        subprocess.run(['helm','upgrade','--install',release,chart,'--kube-context',args.context,'--namespace',namespace,'--create-namespace','--version',version,'-f',str(file),'--wait','--timeout','10m'],check=True)
print('Cloud controllers installed. Bootstrap Argo/monitoring with CLOUD_MODE=true, then sync the generated environment Application.')
