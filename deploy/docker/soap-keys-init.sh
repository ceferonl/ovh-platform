#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
# Create the demo keys of the SOAP integration, once. The sender and the untrusted
# key go to the keys volume, the trust store with the sender certificate goes to
# the trust volume. Passwords come from the environment and never from the command line.
set -euo pipefail

keys=/out/keys
trust=/out/trust
keytool="$JAVA_HOME/bin/keytool"
dname="CN=soap-stub, O=Demo Hogeschool"

if [[ -f "$keys/sender.p12" && -f "$keys/untrusted.p12" && -f "$trust/truststore.p12" ]]; then
  echo "soap-keys-init: keys exist, nothing to do"
  exit 0
fi

# A partial earlier run leaves files behind, and keytool would append to them.
rm -f "$keys/sender.p12" "$keys/untrusted.p12" "$trust/truststore.p12" /tmp/sender.crt

generate() {
  "$keytool" -genkeypair -alias "$1" -keystore "$keys/$1.p12" -storetype PKCS12 \
    -storepass:env SOAP_SENDER_KEYSTORE_PASSWORD -keypass:env SOAP_SENDER_KEYSTORE_PASSWORD \
    -keyalg RSA -keysize 3072 -sigalg SHA256withRSA -validity 730 -dname "$dname"
}

generate sender
generate untrusted
"$keytool" -exportcert -alias sender -keystore "$keys/sender.p12" -storetype PKCS12 \
  -storepass:env SOAP_SENDER_KEYSTORE_PASSWORD -file /tmp/sender.crt
"$keytool" -importcert -noprompt -alias sender -file /tmp/sender.crt \
  -keystore "$trust/truststore.p12" -storetype PKCS12 -storepass:env SOAP_TRUSTSTORE_PASSWORD
rm -f /tmp/sender.crt

# chmod before chown, because CAP_FOWNER is dropped and only the owner may chmod.
chmod 0440 "$keys/sender.p12" "$keys/untrusted.p12" "$trust/truststore.p12"
chown 65532:65532 "$keys/sender.p12" "$keys/untrusted.p12" "$trust/truststore.p12"
echo "soap-keys-init: keys created"
