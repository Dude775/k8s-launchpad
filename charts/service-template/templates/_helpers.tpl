{{/*
charts/service-template/templates/_helpers.tpl
Naming + label helpers for the generic service chart.
Unlike the platform charts there is no chart-name suffix: every object is
named exactly after the registered service (.Values.name), falling back to
the release name, so `kubectl get deploy <service-name>` just works.
*/}}

{{/*
Object name: .Values.name, else the release name. Truncated at 63 chars
(DNS label limit). Must be a valid DNS-1123 label - launchpad's ServiceForm
already restricts names to ^[a-z0-9-]{2,40}$.
*/}}
{{- define "service-template.fullname" -}}
{{- default .Release.Name .Values.name | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Create chart name and version as used by the chart label.
*/}}
{{- define "service-template.chart" -}}
{{- printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Common labels - applied to all resources.
*/}}
{{- define "service-template.labels" -}}
helm.sh/chart: {{ include "service-template.chart" . }}
{{ include "service-template.selectorLabels" . }}
app.kubernetes.io/version: {{ .Values.image.tag | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
app.kubernetes.io/part-of: k8s-launchpad
{{- end }}

{{/*
Selector labels - used by the Deployment selector AND the Service selector.
Immutable once a Deployment exists, so keep them minimal and stable.
*/}}
{{- define "service-template.selectorLabels" -}}
app.kubernetes.io/name: {{ include "service-template.fullname" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}
