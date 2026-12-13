# Az OpenTofu csak azt kezeli, aminek a GitOps előtt léteznie kell: névterek, kvóták,
# titkok és maga az Argo CD. Minden mást az Argo CD tart szinkronban a Gittel.

locals {
  app_namespaces = { for env in var.environments : env => "meroor-${env}" }
}

resource "kubernetes_namespace_v1" "app" {
  for_each = local.app_namespaces

  metadata {
    name = each.value
    labels = {
      "app.kubernetes.io/managed-by"       = "opentofu"
      "pod-security.kubernetes.io/enforce" = "restricted"
    }
  }
}

resource "kubernetes_namespace_v1" "monitoring" {
  metadata {
    name = "monitoring"
    labels = {
      "app.kubernetes.io/managed-by"       = "opentofu"
      "pod-security.kubernetes.io/enforce" = "restricted"
    }
  }
}

resource "kubernetes_namespace_v1" "argocd" {
  metadata {
    name = "argocd"
    labels = {
      "app.kubernetes.io/managed-by"       = "opentofu"
      "pod-security.kubernetes.io/enforce" = "baseline"
    }
  }
}

# Egy elszabadult környezet ne vehesse el a másik erőforrásait.
resource "kubernetes_resource_quota_v1" "app" {
  for_each = kubernetes_namespace_v1.app

  metadata {
    name      = "environment"
    namespace = each.value.metadata[0].name
  }
  spec {
    hard = {
      "requests.cpu"           = "1"
      "requests.memory"        = "1Gi"
      "limits.cpu"             = "8"
      "limits.memory"          = "3Gi"
      "persistentvolumeclaims" = "4"
    }
  }
}

# Az ephemeral érték és a write-only (data_wo) mező miatt a jelszó nem kerül sem a tervbe,
# sem a state-be, sem Gitbe: egyetlen tárolási helye a Kubernetes Secret.
ephemeral "random_password" "database" {
  for_each = var.environments
  length   = 32
  special  = false
}

resource "kubernetes_secret_v1" "database" {
  for_each = kubernetes_namespace_v1.app

  metadata {
    name      = "database"
    namespace = each.value.metadata[0].name
  }
  data_wo = {
    password = ephemeral.random_password.database[each.key].result
  }
  data_wo_revision = var.secret_revision
}

ephemeral "random_password" "grafana" {
  length  = 32
  special = false
}

resource "kubernetes_secret_v1" "grafana" {
  metadata {
    name      = "grafana-admin"
    namespace = kubernetes_namespace_v1.monitoring.metadata[0].name
  }
  data_wo = {
    password = ephemeral.random_password.grafana.result
  }
  data_wo_revision = var.secret_revision
}

resource "helm_release" "argocd" {
  name       = "argocd"
  namespace  = kubernetes_namespace_v1.argocd.metadata[0].name
  repository = "https://argoproj.github.io/argo-helm"
  chart      = "argo-cd"
  version    = "10.20.9"
  timeout    = 600

  values = [yamlencode({
    dex            = { enabled = false }
    notifications  = { enabled = false }
    applicationSet = { replicas = 0 }
    configs = {
      cm = {
        "timeout.reconciliation"        = "30s"
        "timeout.reconciliation.jitter" = "0s"
      }
      # A felület csak a 127.0.0.1-re kötött hostporton érhető el, ezért nincs TLS.
      params = { "server.insecure" = true }
    }
    server = {
      service = { type = "NodePort", nodePortHttp = 30083 }
    }
  })]
}

# Az egyetlen kézzel indított Application; a többit már ez hozza létre a Gitből.
resource "helm_release" "root" {
  name       = "root"
  namespace  = kubernetes_namespace_v1.argocd.metadata[0].name
  repository = "https://argoproj.github.io/argo-helm"
  chart      = "argocd-apps"
  version    = "2.0.10"

  values = [yamlencode({
    applications = {
      root = {
        namespace = "argocd"
        project   = "default"
        source = {
          repoURL        = var.gitops_repo_url
          targetRevision = var.gitops_revision
          path           = "deploy/argocd"
          helm = {
            valuesObject = {
              repoURL      = var.gitops_repo_url
              revision     = var.gitops_revision
              environments = sort(tolist(var.environments))
            }
          }
        }
        destination = {
          server    = "https://kubernetes.default.svc"
          namespace = "argocd"
        }
        syncPolicy = {
          automated = { prune = true, selfHeal = true }
        }
      }
    }
  })]

  depends_on = [
    helm_release.argocd,
    kubernetes_secret_v1.database,
    kubernetes_secret_v1.grafana,
    kubernetes_resource_quota_v1.app,
  ]
}
