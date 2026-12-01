# Changelog

All notable changes to A2A-T are documented in this file.

Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
Versions correspond to Git tags and GitHub Releases.

---

## [v0.4.0] — 2026-05-19

### Added

- **Trusted Layer A2A examples**: new Postman collection
  (`examples/trusted_layer/A2A-T Trusted Layer.postman_collection.json`) covering
  Trusted Flow and Secure Passport end-to-end scenarios; companion guide
  `examples/trusted_layer/trusted-flow-verify-example.md` with annotated request/response
  walkthroughs.
- **`TelecomEventSubject` extended**: added `SERVICE_DELIVERY` and `COMPLAINT_HANDLING`
  enum values to `src/python/a2a_telecom/event_t.py` to cover the full eTOM event domain.
- **JWS signing uses camelCase canonical payload** in `tests/fabric_echo.py` and
  `tests/fabric_e2e.py`: new `_snake_to_camel` / `_camelify_card` helpers convert the
  AgentCard dict to lowerCamelCase before signing, matching the server's canonical payload
  reconstruction during verification (`canonical_card_payload` in `ca/signing.py`).

### Fixed

- **JSON-RPC method names** updated to A2A v1.0.0 spec throughout code, tests, and
  documentation: `"message/send"` → `"a2a.SendMessage"` (and analogously for all other
  operations). Affected: `README.md`, `docs/rest-api/examples.md`, `tests/fabric_e2e.py`,
  `E2E_TEST.md`. Tracked in [#4](https://github.com/agent-fabric/A2A-T/issues/4).
- **Missing REQUIRED AgentCard fields** added to all documentation examples and
  `examples/*.json` files: `capabilities`, `defaultInputModes`, `defaultOutputModes` on
  `AgentCard`; `url` on `AgentProvider`; `tags` and `description` on `AgentSkill`.
  Tracked in [#5](https://github.com/agent-fabric/A2A-T/issues/5).
- **ProtoJSON camelCase** enforced in all JSON wire-format documentation examples:
  `supported_interfaces` → `supportedInterfaces`, `protocol_binding` → `protocolBinding`,
  `protocol_version` → `protocolVersion`. Affected: `README.md`,
  `docs/fabric/registration.md`, `docs/rest-api/examples.md`.
  Tracked in [#6](https://github.com/agent-fabric/A2A-T/issues/6).
- **Postman collection `targetType`** corrected from the invalid free-text value
  `"Incident"` to the spec-compliant enum `"TELECOM_TASK_TYPE_FAULT_MANAGEMENT"`.
  Tracked in [#7](https://github.com/agent-fabric/A2A-T/issues/7).
- **`fabric_e2e.py` additional A2A v1.0.0 gaps** aligned with the echo test fixes:
  correct message role, task-state casing, and context-ID threading.

### Changed

- **Prompt templates slimmed**: removed redundant preamble blocks from
  `basic_template.yaml`, `complaint_handling.yaml`, `energy_optimization.yaml`,
  `fault_diagnosis.yaml`, `fault_repair.yaml`, `performance_optimization.yaml`.
- **`docs/community/` removed**: `a2a-extension-proposal.md` and `engagement-plan.md`
  deleted; community engagement is tracked externally.

### Documentation

- README: added **A2A Protocol — Mandatory Fields** reference table sourced directly from
  `(google.api.field_behavior) = REQUIRED` annotations in `specification/a2a.proto`.
- `src/python/README.md`: install examples updated to `v0.4.0`.
- `E2E_TEST.md`: updated to reflect A2A v1.0.0 method names and camelCase signing.

---

## [v0.3.0] — 2026-05-19

### Fixed

- `agent_card` field names in tests and documentation now use lowerCamelCase
  (`supportedInterfaces`, `protocolBinding`, `protocolVersion`) to conform with the
  A2A v1.0.0 ProtoJSON serialization convention. A prior change had incorrectly
  converted these to snake_case.
- Tests now submit non-empty `skills` arrays with proper `id`, `name`, and `description`
  objects, matching the Fabric API requirement that at least one skill be declared.
- Python package version aligned correctly to `v0.2.1` after patch release.

### CI

- GitHub Actions workflows updated to Node 24-compatible action versions.
- `python-release.yml` gains a `workflow_dispatch` trigger with a `version` input
  for on-demand automated version bumps without manual branch edits.

### Documentation

- README and `docs/rest-api/examples.md`: registration examples updated to snake_case
  field names and non-empty skills.
- `src/python/README.md`: all install examples (release download, `git+https` URLs,
  wheel filenames) updated from `v0.2.1` to `v0.3.0`.
- Added [Echo Test](ECHO_TEST.md) link to the documentation index alongside E2E Test.
- Added **A2A Protocol — Mandatory Fields** reference section to README, sourced from
  `(google.api.field_behavior) = REQUIRED` annotations in `specification/a2a.proto`,
  covering `AgentCard`, `AgentInterface`, `AgentSkill`, `Message`, `Task`, and `TaskStatus`.

---

## [v0.2.1] — 2026-05-18

### Added

- **`tests/fabric_echo.py`** — standalone echo test: registers a temporary Wireless agent,
  discovers the live CRM Agent via `/agents:search`, sends a Task-T fault-management message
  through the Fabric relay, and deregisters. Includes three interactive inspection pauses.
- **`ECHO_TEST.md`** — runbook for `fabric_echo.py` with prerequisites, step-by-step
  walkthrough, and common failure reference.
- Two additional provider client certificates added to the test CA (`almadar`, `vodafone`).

### Fixed

- `fabric_echo.py`: corrected wire format, sender identity (`X-Agent-Id`), and Task-T
  extension attachment in the echo path.
- `fabric_e2e.py`: fixed bidirectional routing so both Wireless→Transport and
  Transport→Wireless flows traverse the Fabric relay correctly.
- `fabric_e2e.py`: A2A spec compliance fixes throughout the message exchange (JSON-RPC
  envelope, `TASK_STATE_SUBMITTED` ack, correct `taskId` threading).
- Resolved stub TLS / routing issues; settled on HTTP stub URLs with Fabric handling relay.

### Changed

- `fabric_e2e.py` extracted into a fully standalone script under `tests/`; pytest
  dependency removed. Previous `src/python/tests/test_fabric_e2e.py` removed.
- Both `fabric_echo.py` and `fabric_e2e.py` query the Fabric registry before each run
  to find the first free port in `50001–59999` plus random jitter, preventing port
  collisions when multiple users run tests concurrently.
- Both scripts now catch `KeyboardInterrupt` and deregister all successfully registered
  agents before exiting (exit code 130), preventing stale registry entries.
- `fabric_e2e.py` added Transport→Wireless async reply via Fabric relay; reply gated
  behind `threading.Event` for interactive inspection before release.

---

## [v0.2.0] — 2026-05-11

### Added

- **Fabric-T Trusted Layer Profile v1.2.1** (IG14xx): full profile document
  (`docs/trusted-layer/`) with data model diagrams (PlantUML, SVG, PNG) and
  Trusted Flow + Secure Passport end-to-end example.
- **BPMN to A2A-T Mapping Profile v2.2.0** (IG14xx): updated profile document with
  BPMN data model diagrams (detailed + overview views, PlantUML + SVG + PNG).
- New proto extensions: `a2a_agp.proto`, `a2a_trusted_flow.proto`,
  `a2a_secure_passport.proto` — Trusted Layer wire types for AGP, Trusted Flow, and
  Secure Passport; `go_package` options added; `googleapis` Buf dependency added.
- Reference copy of `specification/a2a.proto` (Linux Foundation A2A core) for local
  development and code generation.
- Fault-resolution-process BPMN examples finalized with process traces (happy path +
  rejected), SVG renderings, and Postman collection.
- Agent playbooks aligned for all roles: Fiber, RAN, IP Transport, FMS,
  Main Orchestrator, Incident Management.

### Changed

- **Per-provider mTLS**: each test provider (Test-Provider-1/2/3) uses its own
  `ssl.SSLContext`; replaces the previous single shared client certificate.
- **JWS AgentCardSignature**: agent cards signed with RS256 + x5c chain before
  registration, matching server-side canonical payload verification.
- **`kid` routing key**: `human_readable_id` renamed to `kid` throughout; routing and
  discovery use the `<org-slug>--<name-slug>-<8hex>` pattern.
- E2E test: three in-process `HTTPServer` daemon threads (ports 50001–50003) replace
  the previous no-op stubs; each responds with a valid JSON-RPC task response.
- E2E test skipped automatically in CI when provider certificates are absent.

### Documentation

- README: Fabric-T in profiles table; AGP / Trusted Layer / Secure Passport protos in
  repo structure diagram; Quick Start updated with per-provider mTLS and `kid` pattern.
- `docs/fabric/`: security model section (mTLS + JWS flowchart), `kid` routing key
  explanation, registration examples updated with actual signing code.
- `docs/rest-api/`: corrected path prefix, `/a2a/{kid}/*` routing endpoints, mTLS +
  JWS auth scheme, `curl` examples with `--cert`/`--key`.
- Diagrams across Fabric docs converted to Mermaid.

---

## [v0.1.2] — 2026-05-01

### Added

- CI/CD pipeline to build and publish Python packages (`a2a_telecom` wheel + sdist)
  as GitHub Release assets on every version tag.

### Changed

- Repository migrated from `lorenzocipriani/a2a-t` to `agent-fabric/A2A-T`; links and
  references updated throughout.

---

## [v0.1.0] — 2026-04-07

Initial experimental release.

### Added

- **Task-T**: telecom task structuring with eTOM-aligned task types (Fault Management,
  Complaint Handling, Energy Efficiency, Performance Optimization), target object
  identification, network domain/layer context (RAN, Transport, Core, IP), priority and
  constraint handling, NL and 3GPP Intent interaction modes.
- **Event-T**: event subscription and notification with subscription lifecycle
  management, severity tracking, and notification conditions.
- **Negotiation-T**: multi-round negotiation state machine (Target, Feasibility,
  Information) for task clarification and feasibility assessment.
- **Fabric-T**: agent registry, discovery (filter by domain/layer/kind/scenario),
  lifecycle management, operational state tracking; resource and tool catalog; pluggable
  broker (InMemory, Kafka, MQTT); HTTP/REST Fabric server and client library.
- **Structured Prompt Framework** (IG1453A): YAML-based prompt templates with variable
  resolution, instruction blocks, and NL / Structured / Hybrid interaction modes.
- Extension URIs for Task-T, Event-T, Negotiation-T, and Fabric-T Registry profiles.
- Python reference implementation (`src/python/`) with `a2a_telecom` and `a2a_fabric`
  packages.
- Protocol Buffer definitions (`specification/`) for all A2A-T profiles.
- Scenario documentation: Cross-Domain Fault Management, Fault-Triggered Energy Saving,
  Customer Complaint Resolution, Private Line Service Delivery.

[v0.4.0]: https://github.com/agent-fabric/A2A-T/releases/tag/v0.4.0
[v0.3.0]: https://github.com/agent-fabric/A2A-T/releases/tag/v0.3.0
[v0.2.1]: https://github.com/agent-fabric/A2A-T/releases/tag/v0.2.1
[v0.2.0]: https://github.com/agent-fabric/A2A-T/releases/tag/v0.2.0
[v0.1.2]: https://github.com/agent-fabric/A2A-T/releases/tag/v0.1.2
[v0.1.0]: https://github.com/agent-fabric/A2A-T/releases/tag/v0.1.0
