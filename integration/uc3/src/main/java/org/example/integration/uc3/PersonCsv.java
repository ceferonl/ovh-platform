// SPDX-License-Identifier: MPL-2.0
package org.example.integration.uc3;

import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.stream.Collectors;
import java.util.stream.Stream;

/** Renders employees as RFC 4180 CSV in UTF-8 without BOM. */
public final class PersonCsv {

  private static final String HEADER =
      "person_id,employee_number,given_name,surname_prefix,surname,display_name,fte";
  private static final String EOL = "\r\n";

  private PersonCsv() {}

  /**
   * Renders the employees with a header line.
   *
   * @param persons the employees
   * @return the CSV bytes
   */
  public static byte[] render(List<Person> persons) {
    var rows = persons.stream().map(PersonCsv::row);
    return Stream.concat(Stream.of(HEADER), rows)
        .collect(Collectors.joining(EOL, "", EOL))
        .getBytes(StandardCharsets.UTF_8);
  }

  private static String row(Person person) {
    return Stream.of(
            person.personId(),
            person.employeeNumber(),
            person.givenName(),
            person.surnamePrefix(),
            person.surname(),
            person.displayName(),
            person.fte() == null ? null : person.fte().toPlainString())
        .map(PersonCsv::field)
        .collect(Collectors.joining(","));
  }

  private static String field(String value) {
    if (value == null) {
      return "";
    }
    var needsQuotes = value.contains(",") || value.contains("\"") || value.contains("\r") || value.contains("\n");
    return needsQuotes ? "\"" + value.replace("\"", "\"\"") + "\"" : value;
  }
}
