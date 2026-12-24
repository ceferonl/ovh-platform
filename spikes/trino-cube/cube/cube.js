// SPDX-License-Identifier: MPL-2.0
// Spike #226: Cube configuration; Cube reads the Iceberg tables through Trino.
'use strict';

// Trino unrolls WITH RECURSIVE to max_recursion_depth steps (default 10). The ancestors cube of the
// workforce model appears twice in the query of Cube, so depth 10 plans 171 stages and Trino refuses
// more than 150. A deeper hierarchy fails with "Recursion depth limit exceeded", never silently.
// The seed hierarchy is two levels deep below its root.
const MAX_RECURSION_DEPTH = 3;

module.exports = {
  driverFactory: () => ({
    type: 'trino',
    headers: { 'X-Trino-Session': `max_recursion_depth=${MAX_RECURSION_DEPTH}` },
  }),
};
