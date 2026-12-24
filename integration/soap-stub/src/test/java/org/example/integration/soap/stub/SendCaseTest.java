// SPDX-License-Identifier: MPL-2.0
package org.example.integration.soap.stub;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;

class SendCaseTest {

    @ParameterizedTest
    @CsvSource({
        "valid, VALID",
        "xsd-invalid, XSD_INVALID",
        "tampered, TAMPERED",
        "untrusted, UNTRUSTED",
        "unsigned, UNSIGNED",
        "body-not-signed, BODY_NOT_SIGNED",
        "expired, EXPIRED",
        "resend, RESEND",
        "doctype, DOCTYPE"
    })
    void parsesCliName(String cliName, SendCase expected) {
        assertEquals(expected, SendCase.parse(cliName));
    }

    @Test
    void unknownCaseIsRejected() {
        IllegalArgumentException error =
                assertThrows(IllegalArgumentException.class, () -> SendCase.parse("foo"));
        assertTrue(error.getMessage().contains("foo"), error.getMessage());
    }
}
