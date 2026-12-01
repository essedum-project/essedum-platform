# Contributing to A2A-T

Thank you for your interest in contributing to A2A-T!

## How to Report Issues

- Use [GitHub Issues](https://github.com/agent-fabric/A2A-T/issues) to report bugs or request features
- Include reproduction steps, expected behavior, and actual behavior
- For proto schema issues, include the relevant message type and field

## How to Submit Changes

1. Fork the repository
2. Create a feature branch from `main`
3. Make your changes
4. Ensure `buf lint specification/` passes
5. Run tests: `cd src/python && pytest tests/`
6. Submit a pull request against `main`

## Code Standards

### Proto Files
- Follow `buf lint` rules (STANDARD + COMMENTS)
- All messages, enums, and fields must have comments
- Enum values use `SCREAMING_SNAKE_CASE` with enum name prefix
- Field names use `lower_snake_case`

### Python Code
- Python >= 3.10
- Type hints on all public functions
- Docstrings on all public modules, classes, and functions
- ProtoJSON conventions: `lowerCamelCase` fields, `SCREAMING_SNAKE_CASE` enums

### Templates (YAML)
- Follow the schema defined in `templates/basic_template.yaml`
- All variables must have descriptions
- Required variables must be marked `required: true`

## Commit Messages

- Use imperative mood ("Add feature" not "Added feature")
- First line: concise summary (< 72 chars)
- Body: explain what and why, not how

## Review Process

1. All PRs require at least one review
2. CI must pass (proto lint, breaking change detection, tests)
3. Maintainers may request changes before merging

## Cutting a Release

`src/python/pyproject.toml` is the **single source of truth** for the package
version. The `__init__.py` files in `a2a_telecom/` and `a2a_fabric/` derive
`__version__` from the installed package metadata at runtime — never edit them
manually.

### Using the local script (preferred for maintainers)

```bash
scripts/release.sh <version> "<tag message>"
git push && git push origin v<version>
```

The script validates the version format, ensures the working tree is clean and
on `main`, bumps `pyproject.toml` and `uv.lock`, commits
`chore: bump Python package to v<version>`, and creates the annotated tag.

Example:

```bash
scripts/release.sh 0.5.0 "v0.5.0 — short description"
git push && git push origin v0.5.0
```

### Using workflow_dispatch (GitHub UI)

Navigate to **Actions → Python Package Release → Run workflow**, enter the
version (no `v` prefix), and click **Run workflow**. The workflow bumps the
files, commits, tags, builds, and attaches distribution artifacts to the
GitHub Release automatically.

### What NOT to do

Do **not** push a `v*` tag before bumping `pyproject.toml`. The
`python-release.yml` CI gate will fail with a version mismatch error.

## License

By contributing, you agree that your contributions will be licensed under the RAND (Reasonable and Non-Discriminatory) License.
