terraform {
  required_version = ">= 1.11"

  required_providers {
    kubernetes = {
      source  = "hashicorp/kubernetes"
      version = "3.6.0"
    }
    helm = {
      source  = "hashicorp/helm"
      version = "3.3.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "3.9.1"
    }
  }

  # Egygépes labor: a state a klaszterrel együtt él és hal. Csapatnál zárolható, távoli
  # backend kellene; a váltás csak ezt a blokkot érinti.
  backend "local" {
    path = "../.local/tofu/terraform.tfstate"
  }
}

provider "kubernetes" {
  config_path = var.kubeconfig
}

provider "helm" {
  kubernetes = {
    config_path = var.kubeconfig
  }
}
