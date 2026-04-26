# Security Policy

## Supported versions

This project is currently maintained on the latest main branch state in the public repository.

## Reporting a vulnerability

Please do not open a public GitHub issue for secrets exposure, token leakage, or remote execution vulnerabilities.

When reporting a vulnerability, include:

- what you found
- how to reproduce it
- which files, commands, or configuration are involved
- whether credentials or user data may be exposed

If the issue involves active credentials, rotate them first when possible, then share the report privately with the maintainer.

## Typical sensitive areas in this project

- `.env`
- `var/relay.log`
- `var/relay.sqlite3`
- Feishu app credentials
- locally generated Codex session artifacts
