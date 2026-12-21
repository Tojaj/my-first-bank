# AGENTS.md (web-spec)

Working rules for the web branch; general repository rules see `../AGENTS.md`.

## Reading order

1. `revision-status.md` — handover status (§1 guide, §2 decisions, §5 next step).
2. `product-specification-my-first-bank-web.md` — the sole normative source of domain rules.
3. `schema/` + `tools/validate.py` — working transcription of the schema and validation aid (not an application test).

The Android archive and the Android → web rule mapping stay in the archived `my-first-bank-specs` repository; load them only when comparing versions.

## Discipline

- In case of conflict between documents the specification decides; the revision status is a non-normative signpost and new domain rules must not be added to it.
  It is updated only at milestones (status, next step, undecided).
- Decisions from revision-status.md §2 must not be reopened without an explicit user decision. Working guardrail: revision-status.md §7.
- Rule change = specification + schema/fixtures + validator simultaneously; after the change run the validator (below).
- Repo layout for future code and the TDD procedure are set by `../docs/development-strategy.md`.

## Command

From the root of `web-spec/`:

```bash
pip install -r tools/requirements.txt
python3 tools/validate.py --schema schema/mfb-backup.schema.json --dir schema/fixtures
```

## Anchors for future implementation (details in the specification)

- Single worker process; serialized write via `DomainWriteGateway` (DAT-017), atomic ranges DAT-016.
- Server tick instead of an external scheduler (TIM-021); server system clock with the settlement guard (TIM-010).
- Signed one-time request tokens, `tokenKey` replaced on import (TIM-018); startup check vs. full domain validation (DAT-013 points 4 and 7).
- Secrets and `SECRET_KEY` only in the environment on the Pi — never in the repository or image; GHCR deployment with pinned tag/digest.
- SQLite in the container volume on NVMe; DB path via configuration, not hardcoded in code.
- Pi-level backup is outside the project (SPR-011 point 6); the application does not implement it.
