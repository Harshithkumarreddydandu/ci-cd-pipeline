locals {
  controller_accounts = {
    load_balancer = "aws-load-balancer-controller"
    autoscaler    = "cluster-autoscaler"
    ebs           = "ebs-csi-controller-sa"
  }
}
resource "aws_iam_role" "controller" {
  for_each           = local.controller_accounts
  name               = "${local.name}-${replace(each.key, "_", "-")}"
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{ Effect = "Allow", Principal = { Federated = aws_iam_openid_connect_provider.cluster.arn }, Action = "sts:AssumeRoleWithWebIdentity", Condition = { StringEquals = { "${local.oidc_host}:sub" = "system:serviceaccount:kube-system:${each.value}", "${local.oidc_host}:aud" = "sts.amazonaws.com" } } }] })
}
resource "aws_iam_role_policy" "load_balancer" {
  role   = aws_iam_role.controller["load_balancer"].id
  policy = file("${path.module}/policies/load-balancer-controller.json")
}
resource "aws_iam_role_policy" "autoscaler" {
  role = aws_iam_role.controller["autoscaler"].id
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    { Effect = "Allow", Action = ["autoscaling:DescribeAutoScalingGroups", "autoscaling:DescribeAutoScalingInstances", "autoscaling:DescribeLaunchConfigurations", "autoscaling:DescribeScalingActivities", "autoscaling:DescribeTags", "ec2:DescribeInstanceTypes", "ec2:DescribeLaunchTemplateVersions", "ec2:DescribeImages", "ec2:GetInstanceTypesFromInstanceRequirements", "eks:DescribeNodegroup"], Resource = "*" },
    { Effect = "Allow", Action = ["autoscaling:SetDesiredCapacity", "autoscaling:TerminateInstanceInAutoScalingGroup"], Resource = "*", Condition = { StringEquals = { "autoscaling:ResourceTag/k8s.io/cluster-autoscaler/enabled" = "true", "autoscaling:ResourceTag/k8s.io/cluster-autoscaler/${local.name}" = "owned" } } }
  ] })
}
resource "aws_autoscaling_group_tag" "discovery_enabled" {
  autoscaling_group_name = aws_eks_node_group.this.resources[0].autoscaling_groups[0].name
  tag {
    key                 = "k8s.io/cluster-autoscaler/enabled"
    value               = "true"
    propagate_at_launch = false
  }
}
resource "aws_autoscaling_group_tag" "discovery_cluster" {
  autoscaling_group_name = aws_eks_node_group.this.resources[0].autoscaling_groups[0].name
  tag {
    key                 = "k8s.io/cluster-autoscaler/${local.name}"
    value               = "owned"
    propagate_at_launch = false
  }
}
resource "aws_iam_role_policy_attachment" "ebs" {
  role       = aws_iam_role.controller["ebs"].name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonEBSCSIDriverPolicy"
}
resource "aws_eks_addon" "ebs" {
  cluster_name             = aws_eks_cluster.this.name
  addon_name               = "aws-ebs-csi-driver"
  service_account_role_arn = aws_iam_role.controller["ebs"].arn
  depends_on               = [aws_iam_role_policy_attachment.ebs, aws_eks_node_group.this]
}
output "controller_roles" { value = { for key, role in aws_iam_role.controller : key => role.arn } }
