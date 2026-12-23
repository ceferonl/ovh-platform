// SPDX-License-Identifier: MPL-2.0
// Spike #226: Cube configuration; Cube reads the Iceberg tables through Trino.
'use strict';

module.exports = {
  driverFactory: () => ({ type: 'trino' }),
};
