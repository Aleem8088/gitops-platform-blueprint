{{/* Common labels for everything this chart renders. */}}
{{- define "team.labels" -}}
app.kubernetes.io/managed-by: {{ .Release.Service }}
app.kubernetes.io/part-of: team-namespaces
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version }}
team: {{ .Values.name }}
{{- end -}}

{{/* Fail early on a team file that would render something unsafe. */}}
{{- define "team.validate" -}}
{{- if not .Values.name -}}
{{- fail "team name is required (set name: in teams/<name>.yaml)" -}}
{{- end -}}
{{- if not .Values.environments -}}
{{- fail (printf "team %s has no environments" .Values.name) -}}
{{- end -}}
{{- end -}}
