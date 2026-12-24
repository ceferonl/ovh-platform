// SPDX-License-Identifier: MPL-2.0
package org.example.integration.soap.stub;

import java.util.Arrays;
import java.util.stream.Collectors;

/** The sender test cases of spec section 10, each with its CLI name. */
public enum SendCase {
    VALID("valid"),
    XSD_INVALID("xsd-invalid"),
    TAMPERED("tampered"),
    UNTRUSTED("untrusted"),
    UNSIGNED("unsigned"),
    BODY_NOT_SIGNED("body-not-signed"),
    EXPIRED("expired"),
    RESEND("resend"),
    DOCTYPE("doctype");

    private final String cliName;

    SendCase(String cliName) {
        this.cliName = cliName;
    }

    /** Returns the name of this case on the command line. */
    public String cliName() {
        return cliName;
    }

    /**
     * Returns the case with the given CLI name.
     *
     * @throws IllegalArgumentException if no case has that name
     */
    public static SendCase parse(String cliName) {
        return Arrays.stream(values())
                .filter(sendCase -> sendCase.cliName.equals(cliName))
                .findFirst()
                .orElseThrow(() -> new IllegalArgumentException(
                        "unknown case '" + cliName + "', expected one of " + cliNames()));
    }

    private static String cliNames() {
        return Arrays.stream(values()).map(SendCase::cliName).collect(Collectors.joining(", "));
    }
}
