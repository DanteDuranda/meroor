{{- define "mon.podSecurity" -}}
enableServiceLinks: false
securityContext:
  runAsNonRoot: true
  runAsUser: {{ . }}
  runAsGroup: {{ . }}
  fsGroup: {{ . }}
  seccompProfile: {type: RuntimeDefault}
{{- end }}
{{- define "mon.containerSecurity" -}}
securityContext:
  allowPrivilegeEscalation: false
  readOnlyRootFilesystem: true
  capabilities: {drop: [ALL]}
{{- end }}
{{/* A konfiguráció változása új Podot indít: a futó állapot nem térhet el a Gittől. */}}
{{- define "mon.checksum" -}}
{{- $root := index . 0 -}}
{{- $text := "" -}}
{{- range rest . }}{{ $text = print $text ($root.Files.Get (print "files/" .)) }}{{ end -}}
checksum/config: {{ sha256sum $text }}
{{- end }}
