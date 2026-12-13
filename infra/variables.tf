variable "kubeconfig" {
  description = "A célklaszter kubeconfig fájlja"
  type        = string
}

variable "environments" {
  description = "Elkülönített környezetek; mindegyik saját névteret, kvótát és jelszót kap"
  type        = set(string)
  default     = ["staging", "production"]
}

variable "gitops_repo_url" {
  description = "A kívánt állapotot tároló Git-repository, ahogy a klaszterből elérhető"
  type        = string
}

variable "gitops_revision" {
  description = "A követett Git-ág"
  type        = string
  default     = "main"
}

variable "secret_revision" {
  description = "Növelésekor új jelszavak készülnek. Adatbázisnál előbb lásd: docs/uzemeltetes.md"
  type        = number
  default     = 1
}
