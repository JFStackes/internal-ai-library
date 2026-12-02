# Capability provider backlog

Planning baseline **2026-12-01**. [Architecture and contract](../architecture.md#capability-provider) · [Reuse decisions](../research.md#harness-discovery--2026-12-01) · [Current checkpoint](../status/current.md).

## P1 · Local discovery and exact retrieval · DONE

Extend the existing CLI with the provider v1 JSON operations. Read metadata from the owning catalog records without entering the installer or reading candidate content. Use the existing approved `docker-compose-patterns` Skill for the real first-use path. Resolve by ID and exact advertised version, verify the approved files and return the actual `SKILL.md` reference. Keep this CLI path usable without Project Architect, MCP, network access or a model. Keep existing installation paths and behavior.

### P1 acceptance

1. A shell-capable Codex session can explicitly call the library for a Compose review, get a bounded metadata shortlist and open only the selected Skill at the resolved revision. Repeat the two calls independently from the shell and verify matching JSON and reference. Record the client and host surface. If a real Codex consumer is unavailable, record that smoke test as **NOT RUN**.
2. With payload files unreadable to the search test fixture, search still returns the relevant metadata. Resolving a missing or altered payload fails. Unsupported contract versions, invalid inputs, incompatible or unavailable candidates, path escape and symlink cases have deterministic outcomes. Verify the shortlist's ordering, limits and byte budget. Test that search and resolve leave installation state untouched.
3. Add a second approved record in a disposable library fixture using the same schema. Search discovers it without consumer or ranking-code changes. A quarantined record is excluded. No-match and unavailable-provider cases allow direct work.
4. Existing `validate` and unit suite pass. Exercise the repo-required isolated installer lifecycle with the existing CLI. Keep native Skill discovery evidence separate and rerun `verify --codex` on a disposable target when a compatible client is available. If Project Architect can call the CLI on the chosen surface, record an actual smoke test. An ordinary Codex call proves the CLI path only.

## P2 · Project detection and profiles · DONE

Report deterministic technology hints and their evidence from marker files and allowlisted manifests. Combine hints with a project-local profile or override and approved catalog records. Keep existing named profiles working. Accept when fixture projects with mixed, ambiguous and unknown stacks produce reproducible suggestions, the operator can override them, and detection changes no project files.

## P3 · Intake, capability kinds and rollback · PENDING · after P1

Extend catalog coverage as useful reviewed records exist. Introduce quarantine and per-version review records, dependency and duplicate checks, compatibility validation and controlled promotion. Reuse existing integrity and installation ownership checks. Accept when a candidate remains invisible until approved, invalid dependency and duplicate cases fail validation, approved releases can be applied and rolled back by exact retained version, and interruption, overlapping writes or local edits cause a safe recovery or refusal. Keep authentication, hook trust and service execution in the host.

## P4 · Cost and quality evaluation · PENDING · after P1

Define clean native Codex runs and paired single-capability runs on representative tasks. Record versions, fixtures, model and settings, acceptance criteria, attempt counts, context and token fields where exposed, tool calls, wall time, paid or estimated charges, and review and delegation overhead. Include all attempts per accepted result. Report no cost-per-acceptance figure when there are zero accepted outcomes. Accept when the evidence can be reproduced and supports an explicit keep, narrow or reject decision. Evaluate RTK, scanning aids or other candidates only for a demonstrated bottleneck or quality gap.

## P5 · Additional host access · PENDING · conditional after P1

When a named host cannot use the CLI and the provider would add value, validate its supported access path. Prefer a small adapter over the same discovery contract. An optional stdio MCP adapter is a candidate for a compatible local host. Accept after a real consumer completes discover and resolve, version skew and unavailable-provider behavior are exercised, and fallback to direct execution works. Any change to Project Architect belongs to its own release process.
