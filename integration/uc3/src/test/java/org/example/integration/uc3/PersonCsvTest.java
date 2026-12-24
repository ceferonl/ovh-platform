// SPDX-License-Identifier: MPL-2.0
package org.example.integration.uc3;

import static java.nio.charset.StandardCharsets.UTF_8;
import static org.junit.jupiter.api.Assertions.assertArrayEquals;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.math.BigDecimal;
import java.util.List;
import org.junit.jupiter.api.Test;

class PersonCsvTest {

  private static final String HEADER =
      "person_id,employee_number,given_name,surname_prefix,surname,display_name,fte\r\n";

  @Test
  void quotesOnlyWhenNeeded() {
    var csv = new String(PersonCsv.render(List.of(new Person("p1", "100042", "Jan", "van der", "Vries, de",
        "Jan \"JJ\"\nvan der Vries", new BigDecimal("1.0")))), UTF_8);
    assertEquals(HEADER
        + "p1,100042,Jan,van der,\"Vries, de\",\"Jan \"\"JJ\"\"\nvan der Vries\",1.0\r\n", csv);
  }

  @Test
  void writesUtf8WithoutBom() {
    var bytes = PersonCsv.render(List.of(new Person("p1", "1", "Zoë", "", "Vries", "Zoë Vries", null)));
    assertEquals('p', bytes[0]);
    var text = new String(bytes, UTF_8);
    assertTrue(text.contains("Zoë"));
    var encoded = "Zoë".getBytes(UTF_8);
    assertEquals((byte) 0xC3, encoded[2]);
    assertEquals((byte) 0xAB, encoded[3]);
    assertTrue(indexOf(bytes, new byte[] {(byte) 0xC3, (byte) 0xAB}) > 0);
  }

  @Test
  void nullFieldIsEmpty() {
    var csv = new String(PersonCsv.render(List.of(new Person("p1", "1", "Jan", null, "Vries", "Jan Vries", null))), UTF_8);
    assertEquals(HEADER + "p1,1,Jan,,Vries,Jan Vries,\r\n", csv);
  }

  @Test
  void emptyListGivesHeaderOnly() {
    assertArrayEquals(HEADER.getBytes(UTF_8), PersonCsv.render(List.of()));
  }

  @Test
  void fteUsesPlainString() {
    var csv = new String(PersonCsv.render(List.of(new Person("p1", "1", "J", "", "V", "J V", new BigDecimal("1E+1")))), UTF_8);
    assertTrue(csv.endsWith(",10\r\n"), csv);
  }

  private static int indexOf(byte[] haystack, byte[] needle) {
    for (var i = 0; i <= haystack.length - needle.length; i++) {
      var match = true;
      for (var j = 0; j < needle.length && match; j++) {
        match = haystack[i + j] == needle[j];
      }
      if (match) {
        return i;
      }
    }
    return -1;
  }
}
