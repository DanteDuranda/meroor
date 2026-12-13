{{- define "meroor.image" -}}
{{- $digest := required "nincs kiadott verzió: image.digest üres (lásd: release.yaml)" .Values.image.digest -}}
{{- if not (regexMatch "^sha256:[0-9a-f]{64}$" $digest) }}{{ fail "image.digest csak sha256 digest lehet, tag nem" }}{{ end -}}
{{ required "image.repository kötelező" .Values.image.repository }}@{{ $digest }}
{{- end }}

{{- define "meroor.labels" -}}
app.kubernetes.io/part-of: meroor
app.kubernetes.io/managed-by: argocd
{{- end }}

{{- define "meroor.podSecurity" -}}
automountServiceAccountToken: false
enableServiceLinks: false
securityContext:
  runAsNonRoot: true
  seccompProfile: {type: RuntimeDefault}
{{- end }}

{{/* Az image USER sorából a kubelet csak a uid-ot veszi át; gid nélkül a csoport root lenne. */}}
{{- define "meroor.appUser" -}}
runAsUser: 10001
runAsGroup: 10001
{{- end }}

{{- define "meroor.containerSecurity" -}}
securityContext:
  allowPrivilegeEscalation: false
  readOnlyRootFilesystem: true
  capabilities: {drop: [ALL]}
{{- end }}

{{- define "meroor.databaseEnv" -}}
- {name: PGHOST, value: db}
- {name: PGUSER, value: meroor}
- {name: PGDATABASE, value: meroor}
- name: PGPASSWORD
  valueFrom: {secretKeyRef: {name: {{ .Values.database.existingSecret }}, key: password}}
{{- end }}

{{- define "meroor.appEnv" -}}
{{ include "meroor.databaseEnv" . }}
- {name: APP_ENV, value: {{ required "environment kötelező" .Values.environment | quote }}}
- {name: APP_VERSION, value: {{ .Values.image.version | quote }}}
- {name: LEASE_SECONDS, value: {{ .Values.worker.leaseSeconds | quote }}}
- {name: MAX_ATTEMPTS, value: {{ .Values.worker.maxAttempts | quote }}}
{{- end }}
