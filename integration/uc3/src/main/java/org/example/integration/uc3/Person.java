// SPDX-License-Identifier: MPL-2.0
package org.example.integration.uc3;

import com.fasterxml.jackson.databind.JsonNode;
import java.math.BigDecimal;

/** An employee as the CSV delivery needs it. */
public record Person(
    String personId,
    String employeeNumber,
    String givenName,
    String surnamePrefix,
    String surname,
    String displayName,
    BigDecimal fte) {

  /**
   * Reads an employee from an OEAPI person node.
   *
   * @param node the JSON node of one item in a persons page
   * @return the employee
   */
  static Person fromJson(JsonNode node) {
    var fte = node.path("ext").path("x-ceda-hr").path("fte");
    return new Person(
        text(node.path("personId")),
        text(node.path("primaryCode").path("code")),
        text(node.path("givenName")),
        text(node.path("surnamePrefix")),
        text(node.path("surname")),
        text(node.path("displayName")),
        fte.isNumber() ? fte.decimalValue() : null);
  }

  private static String text(JsonNode node) {
    return node.isValueNode() && !node.isNull() ? node.asText() : null;
  }
}
