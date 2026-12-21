# OEAPI v6-schema's, vastgepind

Deze map is een ongewijzigde kopie van `source/` uit `open-education-api/specification`.
Tag `v6.0-rc.3`, commit `3c152f7860a13deeafc9e78d7d11612fca243ade`, opgehaald op 2026-12-21.
De spec pint deze tag in §2 en §4 (`docs/specs/2026-12-19-pad-a-srdp-hhs-hr-design.md`).
Tag `v6.0` is ouder en heeft `application/json` als media type en de typo `givenname`.

## Ophalen

`git clone --depth 1 --branch v6.0-rc.3 https://github.com/open-education-api/specification.git` en kopieer `source/` en `LICENSE.md` hierheen.
Wijzig niets in `source/`.
Een nieuwe tag vraagt een nieuwe kopie en een update van deze README.

## Wat de demo eruit gebruikt

| Bestand | Waarvoor |
|:---|:---|
| `source/schemas/PersonId.yaml` | `personId` is verplicht, een uuid |
| `source/schemas/PersonProperties.yaml` | verplicht zijn `primaryCode`, `activeEnrolment` en één van `surname`, `givenName` of `preferredName` |
| `source/schemas/Pagination.yaml` | `pageSize`, `pageNumber`, `hasPreviousPage` en `hasNextPage` zijn verplicht, `totalPages` is optioneel |
| `source/parameters/pageNumber.yaml` | paginanummer, vanaf 1 |
| `source/parameters/pageSize.yaml` | toegestane paginagroottes 10, 20, 50, 100 en 250, standaard 10 |
| `source/parameters/filterQuery.yaml` | generiek filter `filter_query`, optioneel voor implementeerders |
| `source/paths/PersonCollection.yaml` | `GET /persons` met filter `affiliations`, media type `application/vnd.oeapi+json` |
| `source/enumerations/personAffiliation.yaml` | de waarden `student`, `employee` en `guest`. De demo gebruikt `employee`. |

De offline contracttest van issue #39 valideert de responses van de OEAPI-router tegen deze schema's.

## Licentie

Zie `LICENSE.md` in deze map.
