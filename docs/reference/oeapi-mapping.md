# Mapping van het HR-model naar OEAPI v6

Dit bestand legt vast hoe de HR-goudtabellen op OEAPI v6 passen.
De schema's staan vastgepind in `oeapi-v6/` (tag `v6.0-rc.3`, zie `oeapi-v6/README.md`).
Beslissing B5 van de spec noemt de vorm (spec:23).
Pakket 11 beschrijft de mapping (spec:106), en die staat nu in `hr_model/mapping.py`.
Schemabestanden staan hieronder als pad onder `oeapi-v6/source/`.
Een spec-regel staat als `spec:<regel>` en verwijst naar `docs/specs/2026-12-19-pad-a-srdp-hhs-hr-design.md`.
De namen zijn v6-namen.
De v5-namen `mail`, `activeEnrollment` en `Organization` komen niet voor.

## Person

Bron voor de verplichte velden is `schemas/PersonId.yaml` en `schemas/PersonProperties.yaml` (spec:23).
De goudkolomnamen staan in `hr-model.md`.
Het schema eist `personId`, `primaryCode` en `activeEnrolment`, plus minstens één van `surname`, `givenName` of `preferredName`.

| OEAPI-veld | Verplicht | Bron in goud | Regel |
|:---|:---|:---|:---|
| `personId` | ja (`schemas/PersonId.yaml`, uuid) | afgeleid van `hr_employee.employee_id` | Vaste uuid per medewerker, afgeleid van het personeelsnummer (spec:23). Dezelfde medewerker krijgt altijd dezelfde uuid. |
| `primaryCode` | ja (`schemas/PersonProperties.yaml`) | `hr_employee.employee_id` | Een object `{codeType, code}` (`schemas/IdentifierEntry.yaml`). `codeType` is `identifier`, `code` is het personeelsnummer (spec:23). |
| `activeEnrolment` | ja (`schemas/PersonProperties.yaml`) | geen | Altijd `false` voor medewerkers (spec:23). |
| `surname` | één van de drie | `hr_employee.surname` | Overnemen. Het schema eist dat minstens één van de drie velden aanwezig is en geeft geen `minLength`. De zilverregel `surname_missing` keurt een lege of alleen-spaties-achternaam af. |
| `givenName` | één van de drie | `hr_employee.given_name` | Overnemen als de bron hem heeft. |
| `preferredName` | één van de drie | geen | De demo levert dit veld niet, want de bron heeft geen roepnaam. Weglaten. |
| `surnamePrefix` | nee (`schemas/PersonProperties.yaml`) | `hr_employee.surname_prefix` | Overnemen als de bron hem heeft. |
| `displayName` | nee (`schemas/PersonProperties.yaml`) | `hr_employee.display_name` | Overnemen. |
| `email` | nee (spec:23) | geen | De demo levert dit veld niet, want de demo laadt geen e-mailadres (`hr-model.md`). Weglaten. |
| `affiliations` | nee | geen | Altijd `["employee"]` (`enumerations/personAffiliation.yaml`). |

Alle andere velden van `Person` ontbreken in de demo.
`modified_at` van `hr_employee` is een goudkolom (spec:87) en is geen OEAPI-veld, want `Person` heeft geen wijzigingsveld.

## Organisation

Bron voor dit onderdeel is `schemas/Organisation.yaml`.
De goudkolomnamen staan in `hr-model.md`.
Het schema eist `organisationId`, `organisationType`, `name` en `primaryCode`.
Zilver noemt de organisatie-eenheid met OEAPI-namen en zet de kostenplaats in `otherCodes` (spec:86).

| OEAPI-veld | Verplicht | Bron in goud | Regel |
|:---|:---|:---|:---|
| `organisationId` | ja (uuid) | `hr_organisation.org_unit_id` | Vaste uuid per eenheid, afgeleid van de code. |
| `primaryCode` | ja | `hr_organisation.org_unit_id` | `{codeType: organisation_id, code: <code>}`. De waarde `organisation_id` staat in `enumerations/codeType.yaml`. |
| `organisationType` | ja | geen | Eén waarde uit `enumerations/organisationType.yaml`, volgens het hiërarchieniveau: `root`, `faculty` of `department` (zie `hr-model.md`). |
| `name` | ja, minstens één item | `hr_organisation.name` | Een lijst van `{language, value}` (`schemas/LanguageTypedString.yaml`), bijvoorbeeld `nl-NL`. |
| `parentId` | nee | `hr_organisation.parent_org_unit_id` | Uuid van de bovenliggende eenheid, `null` bij de top. |
| `otherCodes` | nee | `hr_organisation.cost_centre_code` | Lijst van `{codeType, code}` met de kostenplaats (spec:86). |

De waarde van `codeType` voor de kostenplaats is een demokeuze.
`enumerations/codeType.yaml` kent geen kostenplaatswaarde, maar het is een uitbreidbare opsomming met het voorvoegsel `x-`.
De demo gebruikt daarom `x-cost_centre`.

## Profiel x-ceda-hr

OEAPI dekt persoon en organisatie en niet het dienstverband (spec:23).
Het profiel `x-ceda-hr` voegt het dienstverband toe aan `Person` (spec:106).
De spec noemt de plaats in het JSON-object niet.
`schemas/Ext.yaml` is het object voor niet-standaard attributen.
De API plaatst het profiel in `Person.ext["x-ceda-hr"]`.

| Veld | Regel |
|:---|:---|
| `fte` | Som van de `fte` van de actieve contracten. Zonder actieve contracten is de waarde `0` (spec:106). |
| `contracts[]` | Eén item per actief contract. Zonder actieve contracten is de lijst leeg (spec:106). |
| `contracts[].fte` | FTE van het contract. |
| `contracts[].costCentre` | Kostenplaats van het contract, met terugval op de afdeling (spec:87). |
| `contracts[].contractType` | Soort contract uit `hr_contract.contract_type`. |

Een contract is actief volgens de regel in `hr_model/rules.py` met de peildatum als parameter en de einddatum inclusief (spec:89).
Het profiel is geldig maar niet interoperabel (spec:23).
De demo noemt dat ook zo (spec:23).

## Lijsten en filters

Bron voor dit onderdeel is `parameters/pageNumber.yaml`, `parameters/pageSize.yaml`, `schemas/Pagination.yaml` en `paths/PersonCollection.yaml` (spec:112).

| Onderdeel | Waarde |
|:---|:---|
| `pageNumber` | Query-parameter, begint bij 1. |
| `pageSize` | Query-parameter met de waarden 10, 20, 50, 100 of 250 en standaard 10. |
| Lijstvelden | `pageSize`, `pageNumber`, `hasPreviousPage`, `hasNextPage` en `items`. De eerste vier zijn verplicht, `totalPages` is optioneel. |
| Filter | `affiliations=employee` op `GET /persons`. |

Een collectie zonder resultaat geeft een lege `items` en geen 404 (`schemas/ErrorNotFound.yaml`).
Een onbekende `personId` of `organisationId` geeft wel een 404.
In pad D geeft `GET /persons/{id}` ook een 404 na een DELETE van de medewerker in de bron, omdat de ODS alleen de actuele stand bevat.
Na een nieuwe INSERT met dezelfde sleutel geeft hetzelfde adres weer 200.

## changed_since

Een filter "gewijzigd sinds" bestaat niet in v6 (spec:112).
`changed_since` is daarom een eigen parameter en is niet interoperabel.

- De vergelijking is inclusief en werkt op `modified_at` van de persoon.
- `changed_since` meldt geen verwijderde personen.
  Een afnemer die verwijderingen moet verwerken, vergelijkt de volledige lijst.
- `hr_employee.modified_at` is het maximum over de persoonsversie en de contractversies, in UTC (spec:87).
- Het generieke `filter_query[<veld>][gt_date]` (`parameters/filterQuery.yaml`) vervangt `changed_since` niet.
  Het is optioneel voor implementeerders.
  Het is strikt groter-dan.
  `Person` heeft geen wijzigingsveld (spec:112).

## Media type en fouten

Elke succesvolle response (200) heeft het media type `application/vnd.oeapi+json` (`paths/PersonCollection.yaml`, spec:112).
Dat geldt voor `GET /persons`, `GET /persons/{id}`, `GET /organisations` en `GET /organisations/{id}`.

Een fout heeft de statuscode 400, 401, 403, 404, 500 of 503 en een OEAPI-foutbody met het media type `application/problem+json`.
Het schema van de body is `schemas/Problem.yaml` (RFC 7807) met de verplichte velden `type`, `title` en `status`.
De bestanden `schemas/ErrorUnauthorized.yaml`, `schemas/ErrorForbidden.yaml` en `schemas/ErrorNotFound.yaml` beschrijven de responses met het media type `application/problem+json`.

De standaard API-router van SRDP zet een request zonder geldig token om in een 302 en vervangt de body van een 403.
De OEAPI-paden lopen daarom via een eigen Traefik-router zonder `zitadel-errors` en zonder forwardAuth.
De router valideert het token zelf (B10, spec:124).
