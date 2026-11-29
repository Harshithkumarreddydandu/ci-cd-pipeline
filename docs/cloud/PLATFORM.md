# Cloud platform architecture and deployment

## Implemented topology

```mermaid
flowchart TB
  Dev[Developer / protected main] --> CI[GitHub Actions: tests, Sonar, Trivy, SBOM, provenance]
  CI --> StagingPR[Staging PR: exact image digests]
  StagingPR --> StageArgo[Staging ArgoCD]
  StageArgo --> Stage[Staging EKS + private PostgreSQL]
  Stage --> Verify[Live versions + checkout + replay + 100 requests]
  Verify --> ProdPR[Reviewed production promotion PR]
  ProdPR --> ProdArgo[Production ArgoCD]
  ProdArgo --> Rollouts[Production ALB canary + separate checkout gates]
  subgraph AWS[One AWS account/environment; separate production account recommended]
    subgraph VPC[Two-AZ VPC]
      ALB[Public ALB + TLS configuration]
      subgraph Private[Private application subnets]
        EKS[EKS managed node group / IMDSv2]
        HPA[Pod HPA + node Cluster Autoscaler]
        ESO[External Secrets / IRSA]
        Monitoring[Prometheus / Grafana / Alertmanager / encrypted EBS]
      end
      subgraph Data[Isolated database subnets: no internet route]
        RDS[(Private RDS PostgreSQL / Multi-AZ production)]
      end
      ALB --> EKS
      EKS --> RDS
      HPA --> EKS
    end
    ESO --> Secrets[AWS Secrets Manager / scoped KMS decrypt]
    RDS --> Backup[Automated RDS backups + AWS Backup vault]
    EKS --> Audit[Control-plane logs + VPC flow logs]
  end
  Rollouts --> ALB
  TF[Terraform / S3 versioned locked state] --> AWS
```

Terraform creates six subnets across two availability zones: two public ALB/NAT subnets, two private node subnets and two isolated RDS subnets. Production defaults to one NAT gateway per AZ. A deliberate staging setting can share one NAT at reduced availability. RDS accepts PostgreSQL connections only from the EKS cluster/node security group; it has no public endpoint. Application-level NetworkPolicies add ingress isolation when the VPC CNI enforces them.

EKS defaults to a private API endpoint, explicit IAM administrator access and no implicit cluster-creator admin. Nodes require IMDSv2 with hop limit 1 and encrypted root disks. CNI, load-balancer controller, EBS CSI, Cluster Autoscaler and the application-secret reader each use service-account-bound IAM roles. The node IAM role is not granted permission to read application secrets.

Production RDS uses Multi-AZ, encrypted storage, forced TLS, deletion protection, automatic backups and a final snapshot on deletion. AWS Backup adds a daily 35-day retention policy. These are configured controls; restore success in AWS still requires a real recovery drill. Local logical recovery is tested separately.

## 1. Select the target account and review cost drivers

Choose an AWS profile with authorized platform provisioning access. Confirm identity with `aws --profile YOUR_PROFILE sts get-caller-identity`. Prefer separate staging/production accounts. Existing profiles are not automatically selected by this project.

Billable resources include each EKS cluster, EC2 nodes, NAT gateways, RDS/Multi-AZ, EBS, load balancers, logs, secrets, KMS and retained backups. The default design prioritizes a useful production topology; do not create both environments until the plan and region-specific pricing have been reviewed. No AWS resources are created by `make cloud-validate`.

## 2. Validate offline

Install Terraform 1.14.3 and run:

```sh
make cloud-validate
```

The native tests use `mock_provider` for AWS and TLS. They validate production/staging behavior and reject unsafe inputs without creating cloud resources. Provider validation and mocks do not prove an AWS deployment, service quota or regional version availability. Provider lock files use the Terraform registry and are committed. Local validation and CI use `-lockfile=readonly` so dependency changes fail instead of silently rewriting the locks. To update providers deliberately, run `terraform -chdir=infra/terraform init -backend=false -upgrade` and `terraform -chdir=infra/bootstrap init -backend=false -upgrade`, review both lock-file diffs, and rerun `make cloud-validate`. Use Terraform for this workflow; OpenTofu uses different provider registry addresses.

## 3. Bootstrap state storage

`infra/bootstrap` creates a globally unique private S3 bucket with versioning, server-side encryption, TLS-only access and a destruction guard. Its first state is local: protect that bootstrap state and move it to an approved backend after creation.

```sh
export AWS_PROFILE=YOUR_PROFILE
terraform -chdir=infra/bootstrap init
terraform -chdir=infra/bootstrap plan -var='state_bucket_name=YOUR_UNIQUE_BUCKET' -out=state-bootstrap.tfplan
# Review the saved plan before applying it:
terraform -chdir=infra/bootstrap apply state-bootstrap.tfplan
```

For the main module, copy `backend.hcl.example` to ignored `backend.hcl`, set the bucket/region and a distinct environment key. Native S3 lock files coordinate writers; no DynamoDB lock table is required. State and plan artifacts are sensitive operational material even though no application/master password is stored by this Terraform module.

## 4. Plan the platform

```sh
cp infra/terraform/terraform.tfvars.example infra/terraform/terraform.tfvars
# Set owner, administrator role, supported EKS version and environment.
terraform -chdir=infra/terraform init -backend-config=backend.hcl
terraform -chdir=infra/terraform plan -out=platform.tfplan
```

`terraform.tfvars` and backend configuration are ignored. Production must use `environment = "production"` and its own state key/account. Use a distinct VPC CIDR if the environments may later peer. The EKS version is explicit and must be supported in the selected region. Add-on versions currently resolve using EKS compatibility defaults; capture/review actual versions during deployment and upgrades.

Applying a plan is an explicit operational step, not a side effect of validation. After an approved apply:

```sh
terraform -chdir=infra/terraform output -json > terraform-output-staging.json
aws eks update-kubeconfig --region ap-south-1 --name orbit-staging --alias orbit-staging
```

The default private endpoint requires a VPC-connected administrator workstation/runner (VPN, approved peering or equivalent). A narrow administrator CIDR can explicitly enable a public endpoint. `0.0.0.0/0` and `::/0` are rejected. The module does not provision your corporate VPN or administrator role.

## 5. Install cloud controllers

Choose compatible reviewed chart releases and a Cluster Autoscaler image matching the EKS minor:

```sh
python3 scripts/bootstrap_cloud.py \
  --outputs terraform-output-staging.json --context orbit-staging \
  --load-balancer-chart-version REVIEWED_VERSION \
  --metrics-server-chart-version REVIEWED_VERSION \
  --autoscaler-chart-version REVIEWED_VERSION \
  --external-secrets-chart-version REVIEWED_VERSION \
  --autoscaler-image-tag v1.36.REVIEWED_PATCH
```

The helper rejects a context whose API endpoint differs from the Terraform output. It installs the ALB controller, metrics-server, Cluster Autoscaler and External Secrets Operator using explicit chart versions and the Terraform-created IAM roles. The ALB controller policy is vendored from v3.6.3; the helper verifies the chosen chart uses that appVersion. Update both together when upgrading. EBS CSI is an EKS add-on in Terraform. The StorageClass uses encrypted gp3 volumes with `WaitForFirstConsumer` and `Retain` reclaim policy.

Install ArgoCD/Rollouts/monitoring using `scripts/bootstrap.sh` with the documented version variables, `KUBE_CONTEXT=orbit-staging` and `CLOUD_MODE=true`. The cloud monitoring values enable persistent Grafana, Prometheus and Alertmanager storage. These are single-replica RWO volumes, not a highly available monitoring cluster.

## 6. Provision the application DB identity and external secret

The RDS master password is managed by RDS/Secrets Manager. Terraform stores the managed-secret ARN, not its plaintext value. The application secret is created empty by Terraform.

Download the trusted public RDS CA bundle from [AWS's RDS certificate documentation](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/UsingWithRDS.SSL.html). From the approved VPC-connected runner, with Python dependencies installed:

```sh
python3 scripts/provision_database.py --outputs terraform-output-staging.json --ca-bundle /approved/path/global-bundle.pem
```

This reads the master secret in memory, creates a separate `orbit_app` database role, reuses its existing application password on reruns, and writes the application URL/password to Secrets Manager via stdin. Master credentials are not passed in process arguments, written to disk or sent into Terraform state. The current additive application migration needs schema creation privileges; move migration DDL to a separate role/job before adopting a stricter production privilege model.

Generate account-specific GitOps references and mount the public CA bundle:

```sh
python3 scripts/configure_cloud.py --outputs terraform-output-staging.json \
  --repository https://github.com/YOUR_OWNER/YOUR_REPOSITORY.git \
  --rds-ca-bundle /approved/path/global-bundle.pem \
  --hostname staging.YOUR_DOMAIN \
  --certificate-arn arn:aws:acm:ap-south-1:YOUR_ACCOUNT:certificate/YOUR_CERTIFICATE
```

Review/commit `deploy/environments/staging`. The generated bundle contains a scoped ServiceAccount, SecretStore, ExternalSecret, CA ConfigMap and orders volume mount; it contains no database password. Both orders and worker mount the CA bundle; the worker receives its SQS URLs and its own scoped IAM role. The URL uses `sslmode=verify-full` and the mounted CA. Register its `project.yaml` and `application.yaml` in ArgoCD only after that commit is pushed. Repeat using production outputs in the production cluster.

Secret values refresh through ESO, but existing pods do not automatically reload environment variables. After a controlled credential rotation, wait for ExternalSecret Ready and restart orders and worker through a documented deployment operation. Do not rotate the master password and assume the separate application password rotated with it.

## 7. Scale and observe

Production HPAs target 65% requested CPU, retain at least two replicas, scale up by at most two pods per minute and scale down conservatively after a five-minute stabilization window. Gateway targets the Rollout scale subresource. ArgoCD ignores HPA-owned replica counts while continuing to reconcile other fields.

Cluster Autoscaler discovers only the tagged managed-node ASG. Its write permissions require the cluster-specific discovery tags; Terraform ignores its desired-size changes. Scale remains bounded by `node_max`. Match database connection capacity to maximum orders replicas; this app opens one connection per DB operation and does not yet use PgBouncer.

The cloud renderer requires an ACM certificate ARN and hostname and configures HTTPS listeners/redirects; staging ALB is internal. Configure DNS for those ALB endpoints and a real notification receiver before external use. The raw production overlay remains a demonstration HTTP template until wrapped by the generated cloud environment bundle. An ALB, CPU HPA and a managed database are not substitutes for authentication or capacity testing.

CloudWatch RDS CPU/free-storage alarms publish to a customer-key-encrypted SNS operations topic with scoped CloudWatch publish/KMS policies. No recipients are automatically subscribed. Configure and test an approved subscription/incident integration separately; creating a topic does not prove notification delivery.

## Infrastructure workflow

`.github/workflows/infrastructure.yaml` validates and runs mocked tests for infrastructure PRs. Manual dispatch on main can produce a real saved plan using GitHub OIDC and an independently provisioned read-only planning role. An optional apply job downloads that exact saved plan and requires a separate environment/role.

Configure `terraform-plan-staging`, `terraform-plan-production`, `terraform-staging` and `terraform-production` GitHub environments. Set required reviewers and main-only deployment branches on apply environments **before enabling apply**; YAML alone does not create review protection. Set `AWS_REGION`, `EKS_VERSION`, `TF_STATE_BUCKET`, `PLATFORM_ADMIN_ROLE_ARN`, `AWS_PLAN_ROLE_ARN` and `AWS_APPLY_ROLE_ARN` in the relevant environments.

`infra/identity` includes an exact-repository/environment OIDC trust template and a read-only planning policy with state-lock writes only. It deliberately cannot read secret values or decrypt keys. Customize/review policies for your account and refresh requirements; no automatic account-wide administrator apply role is created. Apply-role privileges must be bounded by your organization's IAM/permissions-boundary policy. Plan artifacts have one-day retention and must be reviewed before environment approval.

## Cleanup and recovery

Remove application ingress and let the AWS controller clean ALBs before removing EKS. Preserve/release retained EBS PVs deliberately. Production RDS deletion protection must be intentionally changed before removal, and a final snapshot is required; rename the final snapshot identifier if a previous one exists. The S3 state bucket has a destruction guard. Retained snapshots, Backup recovery points, EBS volumes, logs and keys can continue to incur cost after compute resources are removed.

Use `make restore-drill` for a local logical backup/recovery exercise. It pauses the local orders writer, takes a private custom-format dump, restores into an isolated temporary PostgreSQL container, and compares every order field using matching hashes. The original application database is never used as the restore target. It is separate from an AWS RDS point-in-time restore drill, which remains required after cloud deployment.


The managed source queue, DLQ, worker role and dead-letter alarm are documented in [event-driven fulfillment](../EVENTS.md). Production uses real SQS; only local development/tests deploy the broker emulator.
