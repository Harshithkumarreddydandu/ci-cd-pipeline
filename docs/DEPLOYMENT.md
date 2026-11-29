# Optional eksctl deployment runbook

For the complete Terraform cloud platform, use [the cloud runbook](cloud/PLATFORM.md). This document retains the original manual eksctl bootstrap path.

## 1. Configure the repository

Push this directory to your own GitHub repository on `main`. Configure the Sonar settings in README, allow Actions-created PRs and run CI. Make the generated GHCR packages public for this demo, or create a read-only registry pull secret in namespace `orbit` and add `imagePullSecrets` to **all four** workload pod templates. No registry password belongs in Git.

Replace `REPLACE_OWNER` and `REPLACE_REPO` in `deploy/argocd/{project,application}.yaml`. After initial CI, merge the deployment image PR so the production overlay no longer references bootstrap placeholders. The image updater lowercases repository names for GHCR.

## 2. Create EKS explicitly

Install AWS CLI and eksctl, configure AWS credentials and review `infra/eks-cluster.yaml`. This creates billable EKS, EC2, networking/NAT and logging resources:

```sh
aws sts get-caller-identity
eksctl create cluster -f infra/eks-cluster.yaml
kubectl config get-contexts
export KUBE_CONTEXT='<the exact new EKS context>'
```

The file uses two private-node availability zones in `ap-south-1`, OIDC and managed node groups. EKS version is selected by your installed eksctl default; select and pin a supported version after reviewing regional availability. Restrict the API public endpoint CIDRs for your network before production use. Size nodes for the monitoring stack; two t3.medium nodes are a starting point and may need expansion.

## 3. Install AWS Load Balancer Controller

Follow the [official AWS Helm installation procedure](https://docs.aws.amazon.com/eks/latest/userguide/lbc-helm.html). Create the controller IAM policy and service account role using OIDC/IRSA or Pod Identity, then install the controller chart with your cluster name, region and VPC. Ensure public subnets carry `kubernetes.io/role/elb=1` and private subnets carry `kubernetes.io/role/internal-elb=1`. Do not grant controller IAM permissions to all application pods.

The production ingress requires `ingressClassName: alb`, IP targets and an ALB-capable controller. Add ACM certificate ARN, HTTPS listener annotations and DNS for real workloads.

## 4. Bootstrap platform components

Choose reviewed compatible releases from the upstream projects and record them in your environment/operations log. Version variables are mandatory so this script never silently installs a moving `latest` release.

```sh
export ARGOCD_VERSION='vX.Y.Z'
export ROLLOUTS_VERSION='vX.Y.Z'
export MONITORING_CHART_VERSION='X.Y.Z'
export GRAFANA_PASSWORD='<a strong unique password>'
bash scripts/bootstrap.sh
```

The script requires `KUBE_CONTEXT`, uses that context for every cluster operation, installs ArgoCD, Argo Rollouts and kube-prometheus-stack, creates a Grafana admin Secret and provisions the dashboard. It does not create EKS or install the AWS controller. It assumes a trusted workstation and cluster-admin bootstrap identity. Review upstream manifests before using them in a sensitive environment.

## 5. Configure the production database

Provision a PostgreSQL database reachable privately from EKS (for example RDS). Create the application database/user, configure TLS, limit security-group access to the application nodes/pods and enable backups. The local StatefulSet is deliberately absent from the production overlay.

```sh
python3 scripts/create_db_secret.py --context "$KUBE_CONTEXT"
```

Enter the connection URL at the hidden prompt; it is not saved to disk. Include the database/user and TLS settings, for example a PostgreSQL URL with `sslmode=require`. For verified server identity, supply `sslmode=verify-full` plus the appropriate RDS CA bundle mounted into the orders container and referenced by `sslrootcert`. The initial demo migration runs when orders starts, so that role needs schema creation privileges. Separate migrations from runtime privileges before a real production rollout.

The Secret must be named `orbit-database` in namespace `orbit`, with key `url`. The helper explicitly selects the cluster context and creates the restricted application namespace first. ArgoCD does not manage the credential value. Configure a private registry pull secret on all four workload pod templates if packages are private.

Enable Kubernetes NetworkPolicy enforcement in your EKS CNI before relying on the production ingress policies. Review gateway ingress/security groups and restrict database networking; the included policies leave egress open.

## 6. Register the GitOps application

For private Git repositories, configure an ArgoCD read-only repository credential first. ArgoCD's GHCR credentials are independent from its Git credentials.

```sh
kubectl --context "$KUBE_CONTEXT" apply -f deploy/argocd/project.yaml
kubectl --context "$KUBE_CONTEXT" apply -f deploy/argocd/application.yaml
kubectl --context "$KUBE_CONTEXT" -n argocd port-forward svc/argocd-server 8443:443
```

Open https://localhost:8443 and retrieve the initial password using ArgoCD's documented initial-admin workflow. Rotate it promptly and configure SSO for shared access. The first deployment establishes the stable revision; subsequent image changes exercise canary steps.

The PodMonitor scrapes individual pods, attaching the Rollouts pod hash as a `revision` label. Each analysis uses only the new gateway revision. Missing traffic cannot pass the success-rate gate. Keep traffic running throughout subsequent rollouts:

```sh
kubectl --context "$KUBE_CONTEXT" -n orbit get ingress gateway
python3 scripts/load.py http://<ALB-DNS> --seconds 900 --checkout
```

## Cleanup

Delete the ArgoCD Application first, allow its finalizer to remove application resources, and verify ALB/target groups have been removed by the AWS controller **before** deleting the cluster. Uninstall platform charts if retaining the cluster. Delete the EKS cluster with `eksctl delete cluster -f infra/eks-cluster.yaml`; verify no orphan ALB, EBS volumes, NAT gateways or log groups remain. Deletion permanently removes deployed resources.
