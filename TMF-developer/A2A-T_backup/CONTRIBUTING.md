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

## License

By contributing, you agree that your contributions will be licensed under the RAND (Reasonable and Non-Discriminatory) License.
