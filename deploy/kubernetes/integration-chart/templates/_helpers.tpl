{{/*
Image reference of an image that the release workflow builds.
Usage: {{ include "integration.image" (list . "uc3") }}
*/}}
{{- define "integration.image" -}}
{{- $global := (index . 0).Values.global -}}
{{- printf "%s/%s:%s" (trimSuffix "/" $global.registry) (index . 1) $global.tag | quote -}}
{{- end -}}

{{/* Every image runs as user 65532, so fsGroup lets it read the Secret volumes. */}}
{{- define "integration.podSecurity" -}}
automountServiceAccountToken: false
securityContext:
  runAsNonRoot: true
  fsGroup: 65532
  seccompProfile:
    type: RuntimeDefault
{{- end -}}

{{- define "integration.containerSecurityContext" -}}
securityContext:
  runAsNonRoot: true
  readOnlyRootFilesystem: true
  allowPrivilegeEscalation: false
  capabilities:
    drop: [ALL]
{{- end -}}

{{/*
One variable from a Secret. The kafka-* Secrets are optional, because they exist only while Kafka is on.
Usage: {{ include "integration.secretEnv" (list "PGHOST" "integration-db" "PGHOST") }}
*/}}
{{- define "integration.secretEnv" -}}
- name: {{ index . 0 }}
  valueFrom:
    secretKeyRef:
      name: {{ index . 1 }}
      key: {{ index . 2 }}
      {{- if hasPrefix "kafka-" (index . 1) }}
      optional: true
      {{- end }}
{{- end -}}

{{/*
Volume with only the given keys of a Secret, each as a file with the name of its key.
Usage: {{ include "integration.secretVolume" (list "postgres-ca" "integration-db" "ca.crt") }}
*/}}
{{- define "integration.secretVolume" -}}
- name: {{ index . 0 }}
  secret:
    secretName: {{ index . 1 }}
    defaultMode: 0440
    items:
      {{- range slice . 2 }}
      - key: {{ . }}
        path: {{ . }}
      {{- end }}
{{- end -}}

{{/* Address and protocol of a Kafka client, from the Secret of its user. */}}
{{- define "integration.kafkaEnv" -}}
- name: KAFKA_SECURITY_PROTOCOL
  value: SSL
{{ include "integration.secretEnv" (list "KAFKA_BOOTSTRAP_SERVERS" . "bootstrap") }}
{{- end -}}

{{/* Kafka env of the images that read the certificates as files. */}}
{{- define "integration.kafkaFileEnv" -}}
{{ include "integration.kafkaEnv" . }}
- name: KAFKA_SSL_CA_LOCATION
  value: /etc/kafka/ca.crt
- name: KAFKA_SSL_CERTIFICATE_LOCATION
  value: /etc/kafka/client.crt
- name: KAFKA_SSL_KEY_LOCATION
  value: /etc/kafka/client.key
{{- end -}}

{{/* Kafka env of Camel, which reads the client key and certificate as text. */}}
{{- define "integration.kafkaCamelEnv" -}}
{{ include "integration.kafkaEnv" . }}
- name: KAFKA_SSL_TRUSTSTORE_LOCATION
  value: /etc/kafka/ca.crt
{{ include "integration.secretEnv" (list "KAFKA_SSL_KEYSTORE_KEY" . "client.key") }}
{{ include "integration.secretEnv" (list "KAFKA_SSL_KEYSTORE_CERTIFICATE_CHAIN" . "client.crt") }}
{{- end -}}

{{- define "integration.kafkaVolumeMount" -}}
- name: kafka
  mountPath: /etc/kafka
  readOnly: true
{{- end -}}

{{- define "integration.kafkaVolume" -}}
- name: kafka
  secret:
    secretName: {{ . }}
    defaultMode: 0440
    optional: true
{{- end -}}

{{/*
Pod spec fields of the two Camel workloads of UC3, which differ in their routes and extra env.
Usage: {{ include "integration.uc3Pod" (dict "root" . "name" "uc3" "routes" (list "common") "env" (dict)) }}
*/}}
{{- define "integration.uc3Pod" -}}
{{- $values := .root.Values -}}
{{- $routes := list -}}
{{- range .routes }}{{ $routes = append $routes (printf "classpath:routes/%s.camel.yaml" .) }}{{ end -}}
{{ include "integration.podSecurity" . }}
containers:
  - name: {{ .name }}
    image: {{ include "integration.image" (list .root "uc3") }}
    {{- include "integration.containerSecurityContext" . | nindent 4 }}
    resources:
      {{- toYaml $values.uc3.resources | nindent 6 }}
    env:
      - name: JDK_JAVA_OPTIONS
        value: {{ $values.uc3.javaOpts | quote }}
      - name: CAMEL_MAIN_ROUTESINCLUDEPATTERN
        value: {{ join "," $routes | quote }}
      {{- range $name, $value := .env }}
      - name: {{ $name }}
        value: {{ $value | quote }}
      {{- end }}
      {{- include "integration.kafkaCamelEnv" "kafka-uc3" | nindent 6 }}
      {{- include "integration.secretEnv" (list "PGHOST" "integration-db" "PGHOST") | nindent 6 }}
      {{- include "integration.secretEnv" (list "PGPORT" "integration-db" "PGPORT") | nindent 6 }}
      # Kubernetes expands $(PGHOST) and $(PGPORT) because they are defined above.
      - name: UC3_DB_URL
        value: jdbc:postgresql://$(PGHOST):$(PGPORT)/uc3?sslmode=verify-full&sslrootcert=/etc/pg/ca.crt
      {{- include "integration.secretEnv" (list "UC3_DB_PASSWORD" "integration-db" "UC3_PASSWORD") | nindent 6 }}
      {{- include "integration.secretEnv" (list "UC3_CLIENT_ID" "integration-uc3" "client-id") | nindent 6 }}
      {{- include "integration.secretEnv" (list "UC3_CLIENT_SECRET" "integration-uc3" "client-secret") | nindent 6 }}
      {{- include "integration.secretEnv" (list "SRDP_PROJECT_ID" "integration-uc3" "project-id") | nindent 6 }}
      {{- include "integration.secretEnv" (list "UC3_SFTP_CLIENT_PRIVATE_KEY" "integration-uc3" "client-private-key") | nindent 6 }}
      - name: UC3_OEAPI_BASE_URL
        value: {{ required "set uc3.oeapiBaseUrl" $values.uc3.oeapiBaseUrl | quote }}
      - name: UC3_TOKEN_URL
        value: {{ printf "https://auth.%s/oauth/v2/token" (required "set global.domain" $values.global.domain) | quote }}
      - name: UC3_CA_FILE
        value: {{ $values.uc3.caFile | default "/etc/uc3-ca/ca.pem" | quote }}
    volumeMounts:
      - name: tmp
        mountPath: /tmp
      {{- include "integration.kafkaVolumeMount" . | nindent 6 }}
      - name: postgres-ca
        mountPath: /etc/pg
        readOnly: true
      - name: known-hosts
        mountPath: /run/uc3-keys
        readOnly: true
      - name: uc3-ca
        mountPath: /etc/uc3-ca
        readOnly: true
volumes:
  - name: tmp
    emptyDir: {}
  {{- include "integration.kafkaVolume" "kafka-uc3" | nindent 2 }}
  {{- include "integration.secretVolume" (list "postgres-ca" "integration-db" "ca.crt") | nindent 2 }}
  {{- include "integration.secretVolume" (list "known-hosts" "integration-uc3" "known_hosts") | nindent 2 }}
  - name: uc3-ca
    configMap:
      name: uc3-ca
{{- end -}}
