# Contributing

Thanks for your interest in improving Codex Relay.

## Before you start

- Open an issue first for non-trivial changes.
- Keep changes focused. Small pull requests are much easier to review.
- Do not commit secrets, runtime logs, local databases, or personal workspace files.

## Development setup

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -e .
```

Run the test suite from the repository root:

```bash
PYTHONPATH=src:.vendor python3 -m unittest discover -s tests -v
```

## Pull request guidelines

- Update tests when behavior changes.
- Update `README.md` when user-facing behavior changes.
- Keep public-facing docs in English first, then Simplified Chinese if both are included.
- Avoid adding environment-specific paths or credentials to committed files.

## Security

If your report involves credentials, tokens, or unsafe exposure paths, please do not open a public issue first. Follow the instructions in `SECURITY.md`.
