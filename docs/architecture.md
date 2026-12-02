# Architecture and component boundaries

The repository is an offline-first curated collection with a small installer. Bash exposes one entry point and Python 3.11's standard library handles JSON, TOML, hashing and filesystem checks. There is no package service, background process or automatic updater.

| Layer | Responsibility | Authoritative location |
| --- | --- | --- |
| External Skills | Reusable instructions, references and optional scripts | `skills/external/` |
| Upstream agents | Original third-party role definitions | `agents/upstream/` |
| Codex adapters | Standalone TOML accepted by current Codex | `agents/codex/` |
| Catalog | Approved IDs, versions, origins, licenses and review decisions | `catalog/` |
| Source evidence | Repository metadata and original license notices | `sources/` |
| Profiles | Explicit selections of approved catalog IDs | `profiles/` |
| MCP recipes | Optional connections and runtime prerequisites | `integrations/mcp/` |
| Lifecycle | List, validate, install, update, verify and uninstall | `scripts/library.sh` |
| Discovery provider | Read-only metadata search and exact revision resolution | `scripts/library.sh` |
| Regression checks | Isolated installer and integrity scenarios | `tests/` |

## Distinct extension mechanisms

A **Skill** is a directory containing `SKILL.md` with a `name` and `description`, optionally accompanied by references and scripts. Codex can select it from the task description, or the operator can invoke it with `$skill-name`. Third-party script files remain inert during installation.

A **custom agent** defines a reusable role for delegated work. Current Codex standalone TOML files require `name`, `description` and `developer_instructions`. Original upstream formats can contain unsupported fields, so adapters preserve the useful instructions while mapping them to the documented schema. They do not impose upstream model names or relax parent permissions.

**AGENTS.md** supplies repository conventions and verification instructions. It is not an installed agent definition or a Skill.

An **MCP server** is an external process or network service exposing tools and data. Merely copying a Skill or agent never supplies those tools. Connections require separate installation, authorization and configuration; recipes remain outside the profile installer.

These boundaries follow the official [Skills documentation](https://developers.openai.com/codex/skills), [custom agent schema](https://developers.openai.com/codex/agent-configuration/subagents), [AGENTS.md guidance](https://developers.openai.com/codex/agent-configuration/agents-md), and [MCP configuration](https://developers.openai.com/codex/mcp), checked on 2026-11-16.

## Version and installation flow

A reviewed upstream commit supplies unchanged source files and license notices. The catalog selects a concrete subset, integrity records detect drift, and profiles reference its component IDs. The installer copies only approved local material into official discovery directories and records ownership in its installation manifest.

`check-updates` only compares remote branch heads. A maintainer must review and commit changed upstream content before `update` can apply it. Installation does not fetch changing branch content.

An existing destination without a matching ownership record is a conflict. Managed content with local changes must be resolved before update or removal. This protects installations created by other tools and preserves operator modifications. Do not edit the state manifest to bypass these checks.

## Scope and compatibility

Project Skills live beneath `.agents/skills/` and project agents beneath `.codex/agents/`. Global Skills use `~/.agents/skills/`; global agent files and the manifest use `CODEX_HOME`, defaulting to `~/.codex`. No global changes are necessary to maintain or test this repository.

The source collection is suitable for future adapters because originals and catalog provenance are separate from Codex installation paths. Compatibility with other clients is not claimed until an adapter and discovery checks exist.

Instruction-level safety supplements client permissions. It cannot block shell execution or remote changes on its own. Configure sandbox and tool permissions in the parent Codex session, review MCP tool exposure, and authorize destructive work explicitly.

## Capability provider

Decision dated **2026-12-01**. The offline Bash/Python 3.11+ CLI exposes read-only JSON discovery backed by the existing Git-versioned component catalog and SHA-256 lock. Search reads those metadata files directly. The installer retains its separate content validation path, public commands, component IDs, profile formats, Codex destinations and installation manifest. See the [reuse decision](research.md#harness-discovery--2026-12-01) and [acceptance plan](planning/backlog.md).

The CLI runs against an operator-selected, trusted local checkout. A user or agent searches by task, reads a bounded metadata shortlist and resolves one exact approved version when it adds value. A maintainer reviews a proposed resource before its version is eligible for resolution. The library owns metadata, approved artifacts, availability and retrieval. The caller owns task relevance, the decision to use an artifact, and host authorization. Codex remains the execution harness for planning, sandboxing, approvals, tool calls and optional delegation.

### Provider contract v1

Project Architect 2.5.0's `project-architect/references/reuse-first-discovery.md` defines the semantic contract and leaves transport open. A host with permitted shell access to the checkout can call the local CLI explicitly. An optional MCP adapter over the same operations may be justified later by a specific host access gap and a live smoke test.

| Operation | Input | Result |
| --- | --- | --- |
| `discover` | Task or capability descriptor, optional kind and host/version filters, optional result limit | Contract version and deterministically ordered metadata candidates |
| `resolve` | Provider-qualified ID and exact advertised capability version | Contract version and a validated reference to the selected artifact within the authorized checkout |

Copy the chosen candidate's `reference.version` into `selected_version` before running the second command.

```bash
./scripts/library.sh discover --contract 1 --task "Review a Docker Compose configuration" --kind skill
./scripts/library.sh resolve --contract 1 --id internal-ai-library:docker-compose-patterns --version "$selected_version"
```

- All requests require `--contract 1`. The CLI emits one JSON object on stdout, with `contract_version` and either `candidates`, `artifact` or `error`. Command help uses plain text. Invalid requests and unsupported contract versions exit 2 with `invalid_request` or `unsupported_contract`. Other failures exit 1 with `not_found`, `version_mismatch`, `provider_unavailable`, `artifact_unavailable` or `integrity_error`. An empty shortlist is successful. A stale selection needs a fresh search or direct execution.
- Candidates expose a provider-qualified ID, kind, version, purpose, outcomes, host compatibility, prerequisites, permissions, side effects, publisher, origin commit and path, license, approval, advertised availability, costs and a `reference` with the ID and version for resolution. Unknown optional values are JSON `null`. `--host codex` matches the current native formats. `--host-version` matches an explicitly verified version in catalog metadata and excludes unknown versions.
- The version is `git:<upstream-commit>+sha256:<lock-digest>`. The digest covers the sorted approved path-to-hash map for the selected artifact, so changing a bundled file or a local adapter changes the revision even at the same upstream commit. The provider contract version is independent of this revision and the catalog schema.
- Current approved records cover `skill` and `agent`. Filters also accept `plugin`, `mcp-tool`, `hook`, `script`, `workflow` and `resource` for future catalog coverage. Disabled MCP recipes remain under `catalog/integrations.json`. Adding an approved Skill or agent record with an integrity lock makes it eligible for matching without consumer changes.
- Keep requests local and use safe task descriptors up to 1,024 characters. Search matches words in IDs, names, categories, purposes and outcomes. Stronger matches rank first, with a stable ID tie-break. Results below half the strongest score are omitted. The default limit is five, `--limit` accepts 1–10, and stdout is capped at 8 KiB for discovery results. Search returns metadata only. Advertised availability comes from the approved catalog and lock.
- Resolve checks the exact requested revision, disallows path escape and symlinks, and verifies the selected Skill's full file set or the selected agent adapter against the lock. It returns an absolute, checkout-contained `artifact.path` to the Skill's `SKILL.md` or the agent TOML. Both operations are local and read-only. The checkout and catalog are trusted inputs, while descriptions and instructions remain untrusted text. Run resolution against a stable checkout and review the artifact before using it. Host controls govern permissions and execution.

### Codex and Project Architect boundaries

Use native Skill discovery and standalone custom-agent TOML where supported by the actual Codex client. Preserve `skills/list` as a native discovery probe for already installed Skills. Consider native plugin packaging, MCP or trusted hooks only for a demonstrated distribution, access or lifecycle need. Each needs its own host compatibility and authorization check. The provider contract has no special Codex configuration and no dependency on Project Architect. Project Architect may query it through a verified host path and decides whether to inspect the chosen version or proceed directly. New records appear from metadata. Managed Work or remote hosts need their own verified access path.

Sources for the native surfaces are the [Skills guide](https://learn.chatgpt.com/docs/build-skills), [custom agents guide](https://learn.chatgpt.com/docs/agent-configuration/subagents), [App Server specification](https://learn.chatgpt.com/docs/app-server), [plugins guide](https://learn.chatgpt.com/docs/plugins), [MCP guide](https://learn.chatgpt.com/docs/extend/mcp?surface=cli) and [hooks guide](https://learn.chatgpt.com/docs/hooks).

### Project detection and profiles

`./scripts/library.sh project --target /path/to/project` emits JSON with detected `technologies` and relative evidence filenames, `issues`, inferred `suggested_profiles`, effective `profiles` and deduplicated `components` ready for explicit selection.

- Root-level `Dockerfile` and standard Compose filenames suggest `devops`. A Node manifest with a name, dependencies or scripts and a Python manifest with populated project, build-system or Poetry metadata suggest `development`. `wp-config.php`, `wp-settings.php` or an `@wordpress/` dependency suggest `wordpress`. Mixed evidence contributes all matching profiles.
- Marker files are checked for presence. Only `package.json` and `pyproject.toml` are parsed for technology evidence, up to 64 KiB each. Manifest values stay out of responses. Ambiguous manifests, unreadable manifests and unsafe marker types produce an issue. An unknown stack has no technology or profile suggestions.
- An optional regular file, `.internal-ai-library.json` at the project root, accepts the keys in the example below. Its limit is 16 KiB. Omit `profiles` to keep inferred profiles, or supply an explicit list, including `[]`. `include` and `exclude` accept approved catalog IDs. Exclusion takes precedence. Invalid overrides return a JSON error.

```json
{
  "profiles": ["devops"],
  "include": ["sysadmin-monitor"],
  "exclude": ["agent-devops-engineer"]
}
```

The command reads approved catalog metadata and integrity records for suggestions. Applying a selection remains an explicit operator action using the existing installation commands. The provider v1 `discover` and `resolve` interfaces remain independent of project detection.

### Planned controlled lifecycle

Reuse [source review](contributing.md) and integrity records. Quarantine pinned candidates in an isolated ignored area outside Codex discovery directories, with source, license, dependencies, permissions, side effects and review findings. Keep unapproved artifacts out of search and resolution. Review and approve by version and digest. Detect ID and native-name collisions, exact content duplicates and missing or cyclic dependencies before promotion. Review semantic overlap manually when exact checks are insufficient. Build on existing update planning and owned-file rollback. Deliberate rollback needs a retained reviewed revision, digest checks and the same protections for locally modified files. Serialize mutations to one target before promising concurrent safety. A version revoked by review is ineligible for rollback.

### Planned evaluation

Use comparable tasks and identical model, reasoning effort, fixture, permissions, budget and acceptance criteria for native Codex alone versus one candidate. Test already available direct tools first. Use deterministic acceptance checks or blinded review where practical. Include setup, metadata and content loaded, model usage, tools, retries, human review and any subagents. Count failed attempts in the numerator and record acceptance rate and elapsed time alongside quality and cost per accepted task. For paid runs use observed charges or price observed billable usage with the rate/date recorded. Treat subscription use, missing usage and unpriced review time as separate measures or explicit estimates. Capture official `codex exec --json` usage and tool events only when available. Use bytes, tool counts and wall time as labelled proxies and keep task data out of public docs. A candidate needs a reproducible net benefit in cost or quality within agreed constraints and no regression in critical safety or acceptance checks. See [non-interactive mode](https://learn.chatgpt.com/docs/non-interactive-mode).
