{{/*
libpq TLS env for a chart container that talks to Postgres. Renders nothing
while global.postgresqlSslMode is empty, because libpq rejects an empty sslmode.
The CA path matches srdp.postgresCaVolumeMount.
*/}}
{{- define "srdp.postgresTlsEnv" -}}
{{- if .Values.global.postgresqlSslMode }}
- name: PGSSLMODE
  value: {{ .Values.global.postgresqlSslMode | quote }}
- name: PGSSLROOTCERT
  value: /etc/srdp/postgres-ca/ca.crt
{{- end }}
{{- end -}}

{{/* Read-only mount of the Postgres CA, or nothing without postgresqlSslMode. */}}
{{- define "srdp.postgresCaVolumeMount" -}}
{{- if .Values.global.postgresqlSslMode }}
- name: postgres-ca
  mountPath: /etc/srdp/postgres-ca
  readOnly: true
{{- end }}
{{- end -}}

{{/* Pod volume with the Postgres CA, or nothing without postgresqlSslMode. */}}
{{- define "srdp.postgresCaVolume" -}}
{{- if .Values.global.postgresqlSslMode }}
- name: postgres-ca
  secret:
    secretName: {{ .Values.global.postgresqlCaSecret }}
{{- end }}
{{- end -}}

{{/*
Blocks pod start until <user> can log in to <db>. Logging in with the
consumer's own password also waits out a password change the setup hook
hasn't applied yet. Literal copies live in values*.yaml, keep them in step.
The image is Compose's postgres image, tests/deploy checks every copy.
*/}}
{{- define "srdp.waitForDbLogin" -}}
- name: wait-for-{{ .db }}-db
  image: postgres:18-alpine@sha256:77f585114c32fbca283dc835b0596f4e52b51b4c6662d7810b2f4084f60a1873
  command:
    - sh
    - -c
    - |
      for i in $(seq 1 60); do
        psql -tAc {{ .query | default "SELECT 1" | squote }} >/dev/null && exit 0
        echo "waiting for $PGUSER to log in to $PGDATABASE ($i/60)..."
        sleep 2
      done
      exit 1
  resources:
    {{- toYaml .root.Values.waitContainers.resources | nindent 4 }}
  securityContext:
    runAsNonRoot: true
    runAsUser: 70
    allowPrivilegeEscalation: false
    readOnlyRootFilesystem: true
    capabilities:
      drop: [ALL]
  env:
    - name: PGHOST
      value: {{ .root.Values.global.postgresqlHost | quote }}
  {{- with .root.Values.global.postgresqlPort }}
    - name: PGPORT
      value: {{ . | quote }}
  {{- end }}
    - name: PGUSER
      value: {{ .user | quote }}
    - name: PGDATABASE
      value: {{ .db | quote }}
    - name: PGPASSWORD
      valueFrom:
        secretKeyRef:
          name: {{ .secretName }}
          key: {{ .secretKey }}
  {{- if .root.Values.global.postgresqlSslMode }}
    {{- include "srdp.postgresTlsEnv" .root | nindent 4 }}
  volumeMounts:
    {{- include "srdp.postgresCaVolumeMount" .root | nindent 4 }}
  {{- end }}
{{- end -}}

{{/*
The `ducklake` database holds DuckLake's catalog; the Parquet files live in
the data path or the bucket, see srdp.waitForDucklakeBucket. The apps connect as
the read-only role, see DUCKLAKE_PG_* in srdp.ducklakeEnv. They start only when
that role can log in and the srdp-setup Job has created the catalog tables,
because a read-only role cannot create them.
*/}}
{{- define "srdp.waitForDucklakeDb" -}}
{{ include "srdp.waitForDbLogin" (dict "root" . "db" "ducklake" "user" "ducklake_reader" "secretName" "srdp-ducklake-pg-reader" "secretKey" "password" "query" "SELECT 1 FROM ducklake_metadata LIMIT 1") }}
{{- end -}}

{{/*
Init container that blocks pod start until the DuckLake bucket answers to this
pod's own S3 key, the S3 counterpart of wait-for-ducklake-db. The bucket may
only appear once the srdp-setup hook Job's Garage step has run. Checking with
the pod's own key needs no extra rights, and a wrong key shows up as a pod
stuck in Init instead of a failing query. With local storage it exits at once.
Usage: {{ include "srdp.waitForDucklakeBucket" (dict "root" . "secret" "srdp-ducklake-s3-reader") }}
The Dagster code location has the same container in values.yaml, with the
writer Secret; keep the two in step.
*/}}
{{- define "srdp.waitForDucklakeBucket" -}}
- name: wait-for-ducklake-bucket
  image: curlimages/curl:8.22.0@sha256:58adaa4e8dca9c988bae2aba4ab3434a0bb2da16bbe3f92dec39ec7785166777
  resources:
    {{- toYaml .root.Values.waitContainers.resources | nindent 4 }}
  securityContext:
    runAsNonRoot: true
    runAsUser: 100
    allowPrivilegeEscalation: false
    readOnlyRootFilesystem: true
    capabilities:
      drop: [ALL]
  envFrom:
    {{- include "srdp.ducklakeEnvFrom" .root | nindent 4 }}
  env:
    {{- include "srdp.ducklakeS3Key" .secret | nindent 4 }}
  command:
    - sh
    - -c
    - |
      if [ "$DUCKLAKE_STORAGE_BACKEND" != "s3" ]; then exit 0; fi
      scheme=https
      if [ "$DUCKLAKE_S3_USE_SSL" = "false" ]; then scheme=http; fi
      # The list request DuckDB makes on s3://<bucket>/<prefix>/, in its URL style,
      # so a key scoped to the prefix passes too. The chart allows only
      # [A-Za-z0-9._/-] in the prefix, so / is the one character to encode.
      prefix=$(printf '%s' "$DUCKLAKE_S3_PREFIX" | sed -e 's#^/*##' -e 's#/*$##')
      if [ -n "$prefix" ]; then prefix="$(printf '%s' "$prefix" | sed 's#/#%2F#g')%2F"; fi
      query="list-type=2&max-keys=1&prefix=$prefix"
      if [ "$DUCKLAKE_S3_URL_STYLE" = "vhost" ]; then
        url="$scheme://$DUCKLAKE_S3_BUCKET.$DUCKLAKE_S3_ENDPOINT/?$query"
      else
        url="$scheme://$DUCKLAKE_S3_ENDPOINT/$DUCKLAKE_S3_BUCKET?$query"
      fi
      for i in $(seq 1 60); do
        # The key goes in through stdin, so it never shows in the process list.
        code=$(printf 'user = "%s:%s"\n' "$DUCKLAKE_S3_KEY_ID" "$DUCKLAKE_S3_SECRET" |
          curl -s -o /dev/null -w '%{http_code}' --connect-timeout 3 --max-time 10 \
              -K - --aws-sigv4 "aws:amz:$DUCKLAKE_S3_REGION:s3" "$url")
        if [ "$code" = "200" ]; then exit 0; fi
        echo "waiting for bucket $DUCKLAKE_S3_BUCKET at $DUCKLAKE_S3_ENDPOINT, HTTP $code ($i/60)..."
        sleep 2
      done
      echo "bucket $DUCKLAKE_S3_BUCKET still unreachable with this pod's key after 60 attempts, giving up." >&2
      exit 1
{{- end -}}

{{/*
Lake connection env for the apps that read the catalog, the Kubernetes
equivalent of the block on each app in docker-compose.yml. lake.format picks
DUCKLAKE_* or ICEBERG_*. The TLS env stays on both, because the API also reads
the ODS in Postgres.
With DuckLake the S3 key comes from the app's own Secret, see srdp.ducklakeKeySecret.
Usage: {{ include "srdp.ducklakeEnv" (dict "root" . "app" "api") }}
A workload that is not an app names its Secret: (dict "root" . "secret" "srdp-ducklake-s3-reader").
*/}}
{{- define "srdp.ducklakeEnv" -}}
{{- if eq .root.Values.lake.format "iceberg" }}
{{- include "srdp.icebergReaderEnv" .root }}
{{- else -}}
- name: DUCKLAKE_PG_HOST
  value: {{ .root.Values.global.postgresqlHost | quote }}
{{- with .root.Values.global.postgresqlPort }}
- name: DUCKLAKE_PG_PORT
  value: {{ . | quote }}
{{- end }}
- name: DUCKLAKE_PG_USER
  value: ducklake_reader
- name: DUCKLAKE_PG_PASSWORD
  valueFrom:
    secretKeyRef:
      name: srdp-ducklake-pg-reader
      key: password
- name: DUCKLAKE_PG_DB
  value: ducklake
- name: DUCKLAKE_READ_ONLY
  value: "true"
- name: DUCKLAKE_DATA_PATH
  value: {{ .root.Values.ducklakeData.mountPath | quote }}
{{- if .secret }}
{{ include "srdp.ducklakeS3Key" .secret }}
{{- else }}
{{ include "srdp.ducklakeS3Key" (include "srdp.ducklakeKeySecret" .) }}
{{- end }}
{{- end }}
{{- if .root.Values.global.postgresqlSslMode }}
{{- include "srdp.postgresTlsEnv" .root | nindent 0 }}
{{- end }}
{{- end -}}

{{/*
DUCKLAKE_S3_KEY_ID and DUCKLAKE_S3_SECRET from the given Secret. The apps
pass their entry of ducklakeStorage.s3.keySecrets, see srdp.ducklakeKeySecret.
A SQL console runs with the full authority of its S3 key, so no app gets a key
that writes. Optional, so local storage needs no such Secret.
*/}}
{{- define "srdp.ducklakeS3Key" -}}
- name: DUCKLAKE_S3_KEY_ID
  valueFrom:
    secretKeyRef:
      name: {{ . }}
      key: key-id
      optional: true
- name: DUCKLAKE_S3_SECRET
  valueFrom:
    secretKeyRef:
      name: {{ . }}
      key: secret
      optional: true
{{- end -}}

{{/*
Name of the S3 Secret of one app, from ducklakeStorage.s3.keySecrets. An empty
entry stops the render, because the optional refs would hide it as an empty key.
Only DuckLake reads it, so Iceberg renders with an empty entry.
Usage: {{ include "srdp.ducklakeKeySecret" (dict "root" . "app" "api") }}
*/}}
{{- define "srdp.ducklakeKeySecret" -}}
{{- required (printf "ducklakeStorage.s3.keySecrets.%s must name a Secret" .app) (get (.root.Values.ducklakeStorage.s3.keySecrets | default dict) .app) -}}
{{- end -}}

{{/*
A value as text: a number as its digits, and null as nothing. `default` would also turn 0 into nothing.
Usage: {{ include "srdp.text" .Values.ducklakeStorage.s3.prefix }}
*/}}
{{- define "srdp.text" -}}
{{- join "" (list .) -}}
{{- end -}}

{{/*
DUCKLAKE_STORAGE_BACKEND and the S3 settings, one source for every consumer.
With Lakekeeper also LAKE_FORMAT and the ICEBERG_* settings without a secret.
*/}}
{{- define "srdp.ducklakeEnvFrom" -}}
- configMapRef:
    name: srdp-ducklake-storage
{{- end -}}

{{/* "true" when the apps read the Parquet files from the ducklake-data volume. */}}
{{- define "srdp.usesDucklakeVolume" -}}
{{- and (eq .Values.lake.format "ducklake") (eq .Values.ducklakeStorage.backend "local") -}}
{{- end -}}

{{/*
Read-only mount of the shared DuckLake data volume (templates/ducklake-data-pvc.yaml),
same as the ducklake-data:/data/ducklake:ro mount of the Compose readers.
Only with local storage: with S3 the apps read the bucket, and a
ReadWriteOnce volume would pin them to the node that holds it. Each renders
its whole key, or nothing.
*/}}
{{- define "srdp.ducklakeVolumeMounts" -}}
volumeMounts:
  - name: tmp
    mountPath: /tmp
  - name: home
    mountPath: /home/nonroot
{{- if eq (include "srdp.usesDucklakeVolume" .) "true" }}
  - name: ducklake-data
    mountPath: {{ .Values.ducklakeData.mountPath | quote }}
    readOnly: true
{{- end }}
{{- if .Values.global.postgresqlSslMode }}
{{- include "srdp.postgresCaVolumeMount" . | nindent 2 }}
{{- end }}
{{- if eq .Values.lake.format "iceberg" }}
{{- include "srdp.icebergCaVolumeMount" . | nindent 2 }}
{{- end }}
{{- end -}}

{{- define "srdp.ducklakeVolumes" -}}
volumes:
  - name: tmp
    emptyDir: {}
  - name: home
    emptyDir: {}
{{- if eq (include "srdp.usesDucklakeVolume" .) "true" }}
  - name: ducklake-data
    persistentVolumeClaim:
      claimName: ducklake-data
{{- end }}
{{- if .Values.global.postgresqlSslMode }}
{{- include "srdp.postgresCaVolume" . | nindent 2 }}
{{- end }}
{{- if eq .Values.lake.format "iceberg" }}
{{- include "srdp.icebergCaVolume" . | nindent 2 }}
{{- end }}
{{- end -}}

{{/*
The security context every SRDP workload gets, the Kubernetes equivalent of the
x-hardened block in docker-compose.yml. The user comes from global.securityContext.
The root filesystem is read-only, so a workload mounts an emptyDir where it writes.
*/}}
{{- define "srdp.podSecurityContext" -}}
securityContext:
  runAsNonRoot: true
  runAsUser: {{ .Values.global.securityContext.runAsUser }}
  runAsGroup: {{ .Values.global.securityContext.runAsGroup }}
  fsGroup: {{ .Values.global.securityContext.fsGroup }}
  seccompProfile:
    type: RuntimeDefault
{{- end -}}

{{- define "srdp.containerSecurityContext" -}}
securityContext:
  allowPrivilegeEscalation: false
  readOnlyRootFilesystem: true
  capabilities:
    drop: [ALL]
{{- end -}}

{{/*
Image reference for an image this repo builds. The registry is
global.projectRegistry for `project: true`, global.platformRegistry for `platform: true`
and global.srdpRegistry otherwise, so one value moves a group of images.
The tag is image.tag, then global.imageTag, then the chart version for
`project: true`, then the chart appVersion.
Usage: {{ include "srdp.image" (list . .Values.api.image) }}
*/}}
{{- define "srdp.image" -}}
{{- $root := index . 0 -}}
{{- $image := index . 1 -}}
{{- $project := default false $image.project -}}
{{- if and $project (default false $image.platform) -}}
{{- fail (printf "image %s is both platform and project" $image.repository) -}}
{{- end -}}
{{- $registry := ternary $root.Values.global.projectRegistry (ternary $root.Values.global.platformRegistry $root.Values.global.srdpRegistry (default false $image.platform)) $project -}}
{{- $chartVersion := regexReplaceAll "\\+.*$" $root.Chart.Version "" -}}
{{- $tag := $image.tag | default $root.Values.global.imageTag | default (ternary $chartVersion $root.Chart.AppVersion $project) -}}
{{- printf "%s/%s:%s" (trimSuffix "/" $registry) $image.repository $tag | quote -}}
{{- end -}}

{{/*
Pod-level imagePullSecrets from global.imagePullSecrets, empty when unset.
*/}}
{{- define "srdp.imagePullSecrets" -}}
{{- with .Values.global.imagePullSecrets }}
imagePullSecrets:
  {{- toYaml . | nindent 2 }}
{{- end }}
{{- end -}}

{{/*
Admin API of the bundled Garage, through the garage Service in garage.yaml.
Keep the port in step with that Service's admin port, a test checks.
*/}}
{{- define "srdp.garageAdminUrl" -}}
http://garage:3903
{{- end -}}

{{/*
What an app waits for before it starts: the DuckLake catalog and bucket, or
lakekeeper-init on Iceberg, where the catalog tables of DuckLake never exist.
The bucket wait uses the app's own S3 Secret, see srdp.ducklakeKeySecret.
Usage: {{ include "srdp.waitForLake" (dict "root" . "app" "api") }}
*/}}
{{- define "srdp.waitForLake" -}}
{{- if eq .root.Values.lake.format "iceberg" }}
{{- include "srdp.waitForLakekeeperInit" .root }}
{{- else }}
{{- include "srdp.waitForDucklakeDb" .root }}
{{ include "srdp.waitForDucklakeBucket" (dict "root" .root "secret" (include "srdp.ducklakeKeySecret" .)) }}
{{- end }}
{{- end -}}

{{/*
Blocks pod start until the Job lakekeeper-init is done for this client. It logs
in with the pod's own account and asks for the warehouse, which Lakekeeper hides
(404) until the Job gave the account its privileges. The Dagster code locations
have the same container in values-iceberg.yaml, a test keeps the two in step.
curl sends every name under .localhost to loopback, so it cannot reach an
issuer on *.srdp.localhost.
*/}}
{{- define "srdp.waitForLakekeeperInit" -}}
- name: wait-for-lakekeeper-init
  image: curlimages/curl:8.22.0@sha256:58adaa4e8dca9c988bae2aba4ab3434a0bb2da16bbe3f92dec39ec7785166777
  resources:
    {{- toYaml .Values.waitContainers.resources | nindent 4 }}
  securityContext:
    runAsNonRoot: true
    runAsUser: 100
    allowPrivilegeEscalation: false
    readOnlyRootFilesystem: true
    capabilities:
      drop: [ALL]
  envFrom:
    {{- include "srdp.ducklakeEnvFrom" . | nindent 4 }}
  env:
    {{- include "srdp.icebergReaderEnv" . | nindent 4 }}
  command:
    - sh
    - -c
    - |
      if [ -n "$ICEBERG_CA_CERT_FILE" ]; then set -- --cacert "$ICEBERG_CA_CERT_FILE"; fi
      for i in $(seq 1 60); do
        # The secret and the token go in through stdin, so they never show in the process list.
        token=$(printf 'data-urlencode = "client_id=%s"\ndata-urlencode = "client_secret=%s"\n' "$ICEBERG_CLIENT_ID" "$ICEBERG_CLIENT_SECRET" |
          curl -s "$@" --connect-timeout 3 --max-time 10 -K - -d grant_type=client_credentials \
              --data-urlencode "scope=$ICEBERG_OAUTH2_SCOPE" "$ICEBERG_OAUTH2_TOKEN_URL" |
          sed -n 's/.*"access_token" *: *"\([^"]*\)".*/\1/p')
        if [ -z "$token" ]; then
          echo "waiting for a token of $ICEBERG_OAUTH2_TOKEN_URL ($i/60)..."
        else
          code=$(printf 'header = "Authorization: Bearer %s"\n' "$token" |
            curl -s -o /dev/null -w '%{http_code}' --connect-timeout 3 --max-time 10 -K - -G \
                --data-urlencode "warehouse=$ICEBERG_WAREHOUSE" "$ICEBERG_CATALOG_URL/v1/config")
          if [ "$code" = "200" ]; then exit 0; fi
          echo "waiting for warehouse $ICEBERG_WAREHOUSE at $ICEBERG_CATALOG_URL, HTTP $code ($i/60)..."
        fi
        sleep 2
      done
      echo "no access to warehouse $ICEBERG_WAREHOUSE after 60 attempts, see the Job lakekeeper-init." >&2
      exit 1
  {{- if .Values.lakekeeper.caConfigMap }}
  volumeMounts:
    {{- include "srdp.icebergCaVolumeMount" . | nindent 4 }}
  {{- end }}
{{- end -}}

{{/*
The Lakekeeper account and S3 key of the apps, which can only read. Only the
Dagster code locations get the writer Secrets (values-iceberg.yaml).
*/}}
{{- define "srdp.icebergReaderEnv" -}}
- name: ICEBERG_CLIENT_ID
  valueFrom:
    secretKeyRef:
      name: srdp-lakekeeper-reader
      key: client-id
- name: ICEBERG_CLIENT_SECRET
  valueFrom:
    secretKeyRef:
      name: srdp-lakekeeper-reader
      key: client-secret
- name: ICEBERG_S3_KEY_ID
  valueFrom:
    secretKeyRef:
      name: srdp-iceberg-s3-reader
      key: key-id
- name: ICEBERG_S3_SECRET
  valueFrom:
    secretKeyRef:
      name: srdp-iceberg-s3-reader
      key: secret
{{- end -}}

{{/* Address of Lakekeeper, the Service in lakekeeper.yaml. */}}
{{- define "srdp.lakekeeperUrl" -}}
http://lakekeeper:8181
{{- end -}}

{{/*
The authorization backend of Lakekeeper. srdp-setup compares it with
authorization in [setup.lakekeeper], which comes from the same value.
*/}}
{{- define "srdp.lakekeeperAuthzBackend" -}}
{{- ternary "openfga" "allowall" .Values.lakekeeper.authorization -}}
{{- end -}}

{{/* Read-only mount of the CA of the issuer, or nothing without lakekeeper.caConfigMap. */}}
{{- define "srdp.icebergCaVolumeMount" -}}
{{- if .Values.lakekeeper.caConfigMap }}
- name: iceberg-ca
  mountPath: /etc/srdp/iceberg-ca
  readOnly: true
{{- end }}
{{- end -}}

{{/* Pod volume with the CA of the issuer, or nothing without lakekeeper.caConfigMap. */}}
{{- define "srdp.icebergCaVolume" -}}
{{- with .Values.lakekeeper.caConfigMap }}
- name: iceberg-ca
  configMap:
    name: {{ . | quote }}
{{- end }}
{{- end -}}
