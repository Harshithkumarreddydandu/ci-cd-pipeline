terraform {
  required_version = ">= 1.11, < 2.0"
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 6.74" }
    tls = { source = "hashicorp/tls", version = "~> 4.1" }
  }
  backend "s3" {}
}
provider "aws" {
  region = var.region
  default_tags {
    tags = { Project = "orbit", Environment = var.environment, ManagedBy = "terraform", Owner = var.owner }
  }
}
data "aws_caller_identity" "current" {}
data "aws_partition" "current" {}
data "aws_availability_zones" "available" { state = "available" }
locals {
  name      = "orbit-${var.environment}"
  namespace = var.environment == "production" ? "orbit" : "orbit-staging"
  azs       = slice(data.aws_availability_zones.available.names, 0, 2)
  tags      = { Project = "orbit", Environment = var.environment }
}
