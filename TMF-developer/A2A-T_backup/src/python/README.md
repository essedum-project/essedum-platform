# a2a-telecom

Reference Python implementation of **A2A-T**, the Agent-to-Agent Protocol for
Telecoms — an experimental extension of the
[A2A protocol](https://a2a-protocol.org/) aligned with TM Forum specifications
**IG1251E**, **IG1453**, and **IG1453A**.

The package ships two top-level modules:

| Module        | Purpose                                                                 |
|---------------|-------------------------------------------------------------------------|
| `a2a_telecom` | Task-T, Event-T, Negotiation-T profile handlers, Agent Card builder, IG1453A structured prompt renderer |
| `a2a_fabric`  | Fabric server, agent registry, resource/tool catalog, broker integration, Fabric-aware A2A client |

## Installation

This package is **not published to PyPI**. It is distributed via the
**`agent-fabric/A2A-T` GitHub Releases**. The repository is **private**, so
every install method below requires a GitHub token with `repo` scope (a Personal
Access Token, a fine-grained token with read access to the repo, or `GITHUB_TOKEN`
inside CI).

> **Why no `pip install --extra-index-url …`?** GitHub's
> `releases/download/<tag>/<asset>` URLs return `404` for private repos even
> when the request carries a valid token; only the
> `api.github.com/repos/.../releases/assets/<id>` endpoint serves binaries, and
> only when the request includes `Accept: application/octet-stream` — a header
> pip does not send. A PEP 503 simple index therefore cannot deliver wheels for
> a private repo. Use one of the two flows below.

### Option 1 — `gh release download` then `pip install` (recommended for humans)

```bash
gh auth login                                                     # one-time
gh release download v0.1.2 \
   --repo agent-fabric/A2A-T \
   --pattern '*.whl' \
   --dir ./vendor
pip install ./vendor/a2a_telecom-0.1.2-py3-none-any.whl
```

This downloads through the GitHub API (which the `gh` CLI authenticates
correctly) and then hands a local wheel to pip.

### Option 2 — `pip install git+https://…` with a token (works in CI)

Builds from source, single command. Use a token with read access to the repo;
in GitHub Actions the built-in `${{ secrets.GITHUB_TOKEN }}` (with
`permissions: contents: read`) is sufficient.

```bash
pip install \
  "git+https://${GITHUB_TOKEN}@github.com/agent-fabric/A2A-T.git@v0.1.2#subdirectory=src/python"
```

`requirements.txt` (token interpolated by the install environment):

```
a2a-telecom @ git+https://${GITHUB_TOKEN}@github.com/agent-fabric/A2A-T.git@v0.1.2#subdirectory=src/python
```

In a GitHub Actions workflow consuming this package:

```yaml
steps:
  - uses: actions/checkout@v4
  - uses: actions/setup-python@v5
    with:
      python-version: '3.12'
  - run: |
      pip install "git+https://x-access-token:${GH_PAT}@github.com/agent-fabric/A2A-T.git@v0.1.2#subdirectory=src/python"
    env:
      # A PAT with read access to the private repo. The default GITHUB_TOKEN
      # only works if the consuming workflow lives in the same repo.
      GH_PAT: ${{ secrets.A2AT_READ_TOKEN }}
```

### Optional extras

```bash
pip install "a2a-telecom[kafka]"   # Kafka broker support
pip install "a2a-telecom[mqtt]"    # MQTT broker support
pip install "a2a-telecom[dev]"     # Test + build tooling
```

Append the `[extra]` suffix to the wheel path (Option 1) or to the `git+https`
URL (Option 2): e.g. `pip install "./vendor/a2a_telecom-0.1.2-py3-none-any.whl[kafka]"`.

## Quick start

```python
from a2a_telecom.agent_card import TelecomAgentProfile, build_agent_card
from a2a_telecom.task_t import NetworkDomain, NetworkLayer
from a2a_telecom.extension import TASK_T_NL_URI

profile = TelecomAgentProfile(
    management_domains=[NetworkDomain.RAN],
    network_layer=NetworkLayer.NETWORK,
)
card = build_agent_card(
    {"name": "My Agent", "description": "RAN fault agent", "version": "1.0"},
    profile,
    extensions={TASK_T_NL_URI},
)
```

See the [project README](https://github.com/agent-fabric/A2A-T#readme)
and [docs/](https://github.com/agent-fabric/A2A-T/tree/main/docs) for
the full developer guide, scenarios, and the normative specification.

## License

RAND (Reasonable and Non-Discriminatory).
