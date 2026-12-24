// SPDX-License-Identifier: MPL-2.0
package org.example.integration.soap.stub;

import static org.junit.jupiter.api.Assertions.assertArrayEquals;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;

import java.net.URI;
import java.nio.file.Path;
import java.util.Map;
import org.junit.jupiter.api.Test;

class SenderSettingsTest {

    @Test
    void defaultsApplyWithOnlyPassword() {
        SenderSettings settings = SenderSettings.fromEnv(Map.of("SOAP_SENDER_KEYSTORE_PASSWORD", "test-only"));

        assertEquals(URI.create("http://camel:8080/soap/contractmutatie"), settings.endpoint());
        assertEquals(Path.of("/etc/soap/keys/sender.p12"), settings.senderKeystore());
        assertEquals(Path.of("/etc/soap/keys/untrusted.p12"), settings.untrustedKeystore());
        assertArrayEquals("test-only".toCharArray(), settings.keystorePassword());
    }

    @Test
    void envOverridesDefaults() {
        SenderSettings settings = SenderSettings.fromEnv(Map.of(
                "SOAP_ENDPOINT", "http://localhost:9000/soap",
                "SOAP_SENDER_KEYSTORE", "/keys/a.p12",
                "SOAP_UNTRUSTED_KEYSTORE", "/keys/b.p12",
                "SOAP_SENDER_KEYSTORE_PASSWORD", "test-only"));

        assertEquals(URI.create("http://localhost:9000/soap"), settings.endpoint());
        assertEquals(Path.of("/keys/a.p12"), settings.senderKeystore());
        assertEquals(Path.of("/keys/b.p12"), settings.untrustedKeystore());
    }

    @Test
    void missingPasswordIsRejected() {
        IllegalArgumentException error =
                assertThrows(IllegalArgumentException.class, () -> SenderSettings.fromEnv(Map.of()));
        assertEquals("SOAP_SENDER_KEYSTORE_PASSWORD is not set", error.getMessage());
    }
}
