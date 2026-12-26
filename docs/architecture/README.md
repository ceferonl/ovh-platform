# Architectuur

<!-- lighthouse:begin architecture -->
| Area | Summary |
|---|---|
| [access](access.md) | Regelt wie inlogt, welke rol iemand heeft en welke dienst welke sleutel krijgt. |
| [api](api.md) | Bevat alles wat een afnemer aanroept, namelijk de catalogus-API en de OEAPI-API. |
| [deploy](deploy.md) | Zet het platform neer op Compose en Kubernetes, en regelt back-up en herstel. |
| [hr](hr.md) | Beschrijft het HR-domein, van een nagebootste HR2Day-bron tot het dashboard. |
| [integration](integration.md) | Brengt wijzigingen uit bronnen binnen en levert events en berichten aan andere systemen. |
| [lakehouse](lakehouse.md) | Slaat de data op in lagen, bewaakt de kwaliteit en vult de ODS vanuit goud. |
<!-- lighthouse:end architecture -->

Dit platform is een demo-kopie van SRDP voor instellingen in het hoger onderwijs.
SRDP is een datastack met Dagster, DuckLake en FastAPI.
De demo gebruikt alleen synthetische data.
De beschrijving is verdeeld in gebieden, met één document per gebied.

## Platformgebieden

- [Lakehouse](lakehouse.md)
- [Integratie](integration.md)
- [API](api.md)
- [Toegang](access.md)
- [Deployment](deploy.md)

## Domeinen

- [HR](hr.md)

Geldt iets ook voor een tweede domein, dan staat het in een platformgebied.
Anders staat het in het document van het domein.

## Zonder gebied

Deze mappen horen bewust bij geen gebied.

- `tests/` en `e2e/` hebben geen gebied, omdat de code die ze testen het gebied al aanwijst.
- `spikes/` heeft geen gebied, omdat een spike geen deel van het platform is.
- `demo/` heeft geen gebied, omdat het alleen de presentatie van de demo bevat.
- `docs/demo/` heeft geen gebied, omdat het beschrijft hoe je de demo draait, test en opneemt.
- `projects/cbs-example/` heeft geen gebied, omdat het het voorbeeldproject van SRDP is.
- `architecture/` bevat het LikeC4-model en heeft een eigen CI-job.
- `.lighthouse/`, `.claude/` en `.agents/` worden grotendeels door Lighthouse beheerd.

## Verder lezen

- [LikeC4-model](../../architecture/README.md)
- [Architectuur van SRDP](../04-architecture.md)
- [Beveiliging](../security.md)
- [Operator-mesh](../11-operator-mesh.md)
- [Architectuurbesluiten](../adr/index.md)
- [Begrippen](../glossary.md)
