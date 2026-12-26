---
applyTo: "**/*"
---

## Names and sensitive values

### Replacement table

Replace each sensitive value in the docs as this table shows.

| Kind | Write this in the docs |
|---|---|
| Name of a customer, tender, supplier contact or person | the role, such as "de instelling" or "de maintainer" |
| Name of an own machine, or a path in a home directory | the role, such as `demo-host`, or a variable, such as `$HOME` |
| IP address | a reserved example address, such as `192.0.2.10` |
| Own domain or internal URL | `example.com`, or a variable, such as `<domein>` |
| Email address | an address on `example.com` |
| Project, tenant or ticket number of a cloud account | a placeholder, such as `<project-id>` |
| Open weakness of a running environment | nothing; report it as `SECURITY.md` describes |

### Check

The pre-commit hook `docs-patterns` searches for IPv4 addresses, home paths, email addresses and cloud account numbers.
It reads `docs/`, `AGENTS.md`, `CLAUDE.md`, `README.md` and `DEMO-CHANGES.md`.
It skips `docs/specs` and `docs/research` until issue #598 removes them.
It does not find names or own domains.
It does not read text in images.

- Check names and own domains yourself.
- Check each image yourself.
- Run `uv run pre-commit run docs-patterns --all-files`.
- For each hit, first change the text as the replacement table shows.
- Add an exception to `.gitleaks-docs.toml` only when the value must stay.
- Write each exception for a value, with `^` and `$`.
- Give each exception a reason.
- Do not write an exception for a file.

### Real domains in runbooks

When a runbook needs a real domain, read the domain from the configuration.
Name the variable in the text of the runbook.

### Names in code and files

- Split a file or directory that would hold generic and HR content when a second domain arrives.
- Apply that split rule before every other rule in this list.
- Do not put the name of the institution in a name.
- Use `lakehouse` for the data platform without integration: Dagster, DuckLake, the API, the dashboard and OpenMetadata.
- Use `integration` for the integration layer: Kafka Connect with Debezium, Camel SOAP and Gravitee.
- Use `platform` for `lakehouse` and `integration` together: the full stack and the release.
- In this list, `lakehouse` and `platform` are names in code and files.
- The areas in `docs/architecture/` divide the platform in another way.
- Use `hr` only for code with HR logic.
- Examples of HR logic are the HR model, the HR assets, the mapping to OEAPI and the HR dashboard.
- Use a neutral code for the institution in synthetic data.
- In the chart, use `project` for the images that this repository builds from `projects/`.
- The chart already uses `platform: true` for platform images that SRDP publishes, such as `duckdb-ui`.
- Do not add another `platform` flag or registry.
- Do not use a path name, such as "pad D", in a file name.
- You can use a path name in running text.
