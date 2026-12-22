## Over deze demo

Deze demo is in voorbereiding.
Hij laat zien hoe een open dataplatform op basis van SRDP (Dagster, DuckLake en FastAPI) HR-gegevens van een hogeschool kan ontsluiten.
De demo gebruikt alleen synthetische gegevens.
De demo is van Cefero Holding B.V.; meer op [www.cefero.nl](https://www.cefero.nl).

> **Kopie van [srdp-hub/srdp](https://github.com/srdp-hub/srdp) @ `5512ad0`, geen fork.**
> Demo met een fictieve HR-keten. Niet onderhouden, niet voor productie.
> Alle wijzigingen ten opzichte van SRDP: [`DEMO-CHANGES.md`](DEMO-CHANGES.md) en `git diff srdp-base-5512ad0`.

# The Single-Repo Data Platform (SRDP)

SRDP is a self-hostable data platform assembled from established open-source components (Zitadel, Traefik, Dagster, dbt, DuckDB/DuckLake, Polars, marimo, and more) and deployed from a single Git repository. It is aimed at teams that want a coherent, governable data stack without operating a large set of separately managed services.[^1]

The same logical architecture runs from a laptop (Docker Compose) to a single VM to a Kubernetes cluster, so development and production stay aligned.

[^1]: The single-repository approach takes inspiration from the [Instant OpenHIE](https://openhie.github.io/instant/) project, which packages an open-source health information exchange into a single deployment recipe.

---

## Documentation

Full documentation, including the component list, architecture, and both deployment targets (Docker Compose and Kubernetes + OpenTofu), is available at **[docs.srdphub.com](https://docs.srdphub.com)**.

**Preview locally:**
```bash
uvx zensical serve
```
Opens the site at `localhost:8000` with live reload.

**Deployment:**
Documentation is built with [Zensical](https://zensical.org/) and deployed automatically to GitHub Pages on every push to `main` via the [Build and deploy Documentation](.github/workflows/docs.yml) GitHub Actions workflow.

---

## License

SRDP is licensed under the [Mozilla Public License 2.0](LICENSE).
