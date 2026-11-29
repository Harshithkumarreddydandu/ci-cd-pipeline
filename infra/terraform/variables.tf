variable "region" { default = "ap-south-1" }
variable "environment" {
  type = string
  validation {
    condition     = contains(["staging", "production"], var.environment)
    error_message = "Use staging or production with separate state keys/accounts."
  }
}
variable "owner" { type = string }
variable "kubernetes_version" {
  type = string
  validation {
    condition     = can(regex("^1\\.[0-9]{2}$", var.kubernetes_version))
    error_message = "Choose a supported EKS minor version, such as 1.36."
  }
}
variable "administrator_role_arn" {
  type = string
  validation {
    condition     = can(regex("^arn:aws:iam::[0-9]{12}:role/.+", var.administrator_role_arn))
    error_message = "Supply the IAM role for the human/platform administrator."
  }
}
variable "vpc_cidr" { default = "10.42.0.0/16" }
variable "node_instance_types" { default = ["t3.large"] }
variable "node_min" {
  type    = number
  default = 2
  validation {
    condition     = var.node_min >= 2 && floor(var.node_min) == var.node_min
    error_message = "At least two whole-number nodes are required."
  }
}
variable "node_max" {
  type    = number
  default = 6
  validation {
    condition     = var.node_max >= var.node_min && floor(var.node_max) == var.node_max
    error_message = "Node maximum must be a whole number at least equal to the minimum."
  }
}
variable "database_instance_class" { default = "db.t4g.small" }
variable "postgres_major_version" { default = "17" }
variable "public_endpoint_cidrs" {
  type    = list(string)
  default = []
  validation {
    condition     = alltrue([for cidr in var.public_endpoint_cidrs : can(cidrhost(cidr, 0)) && !contains(["0.0.0.0/0", "::/0"], cidr)])
    error_message = "Public API access must use explicit administrator CIDRs, never the entire internet."
  }
}
variable "nat_per_az" {
  type    = bool
  default = true
  validation {
    condition     = var.environment != "production" || var.nat_per_az
    error_message = "Production requires one NAT gateway per AZ; single NAT is a staging-only cost option."
  }
}
