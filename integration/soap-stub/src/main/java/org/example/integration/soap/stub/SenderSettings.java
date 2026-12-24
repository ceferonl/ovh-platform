// SPDX-License-Identifier: MPL-2.0
package org.example.integration.soap.stub;

import java.net.URI;
import java.nio.file.Path;
import java.util.Map;

/**
 * Settings of the sender.
 *
 * @param endpoint the SOAP endpoint of Camel
 * @param senderKeystore the PKCS12 keystore with the trusted signing key
 * @param untrustedKeystore the PKCS12 keystore with a key outside the truststore of Camel
 * @param keystorePassword the password of both keystores and their keys
 */
public record SenderSettings(URI endpoint, Path senderKeystore, Path untrustedKeystore, char[] keystorePassword) {

    static final String ENDPOINT_VARIABLE = "SOAP_ENDPOINT";
    static final String SENDER_KEYSTORE_VARIABLE = "SOAP_SENDER_KEYSTORE";
    static final String UNTRUSTED_KEYSTORE_VARIABLE = "SOAP_UNTRUSTED_KEYSTORE";
    static final String PASSWORD_VARIABLE = "SOAP_SENDER_KEYSTORE_PASSWORD";

    private static final String DEFAULT_ENDPOINT = "http://camel:8080/soap/contractmutatie";
    private static final String DEFAULT_SENDER_KEYSTORE = "/etc/soap/keys/sender.p12";
    private static final String DEFAULT_UNTRUSTED_KEYSTORE = "/etc/soap/keys/untrusted.p12";

    /**
     * Reads the settings from environment variables, with defaults for all but the password.
     *
     * @throws IllegalArgumentException if {@code SOAP_SENDER_KEYSTORE_PASSWORD} is missing or empty
     */
    public static SenderSettings fromEnv(Map<String, String> env) {
        String password = env.get(PASSWORD_VARIABLE);
        if (password == null || password.isEmpty()) {
            throw new IllegalArgumentException(PASSWORD_VARIABLE + " is not set");
        }
        return new SenderSettings(
                URI.create(env.getOrDefault(ENDPOINT_VARIABLE, DEFAULT_ENDPOINT)),
                Path.of(env.getOrDefault(SENDER_KEYSTORE_VARIABLE, DEFAULT_SENDER_KEYSTORE)),
                Path.of(env.getOrDefault(UNTRUSTED_KEYSTORE_VARIABLE, DEFAULT_UNTRUSTED_KEYSTORE)),
                password.toCharArray());
    }
}
