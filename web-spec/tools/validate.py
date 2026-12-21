#!/usr/bin/env python3
"""Repeatable check of the draft portable MFB schema (development aid).

It is not a reference import gate nor proof of fixture validity: it verifies
strict reading per SPR-024, structure against the schema (JSON Schema draft 2020-12)
and selected domain bindings that the schema does not enforce or where a
more precise error is useful. Money calculations HALF_UP, ZIP/manifest and application behavior are out of
scope (see this header and web-spec/revision-status.md for scope).

It covers a subset of the application's full domain validation (spec DAT-013 point 7).

Domain bindings checked here:
  - uniqueness of operationSequence; the order of the field is not required
    for import, reconstruction uses the sorted order (SCH-005 point 19),
  - match of Item.operationId with the parent operation; prefix interest:
    only for interest operations and only for a completed cycle (TIM-017),
  - cycleId equals scheduledFor, nextCycle outside completed ones and later than them
    and than activatedAt (TIM-017),
  - matching outcome: reason applied/capped <=> exactly one MATCHING item bound to the deposit (OPR-017),
  - INTEREST items and cycle rows agree one to one (TIM-024 point 3),
  - matching: expiresDate/expiresAtUtcMs simultaneously null or simultaneously set,
  - interest = floor((base*units*N + carry)/D) per envelope in cycle order, carryAfter = remainder;
    capped rows only bound the interest from above (TIM-022 point 4, TIM-023),
  - global and individual rate units within the maximum of the bank ratePeriod (TIM-022 point 2),
  - no zero delta; transfer exactly two sides.

File expectations: 'valid-*' must pass without error, 'invalid-*'
must fail with at least one error. Exit code 0 = everything as expected,
2 = misuse (missing/empty directory).
Dependency: pip install -r tools/requirements.txt (jsonschema 4.26.0). Paths are relative to the `web-spec/` root.

Usage:
  python3 tools/validate.py --schema schema/mfb-backup.schema.json \
      --dir schema/fixtures
"""

import argparse
import json
import sys
from pathlib import Path

_READ_ERROR = object()


def strict_load(path):
    def no_dup(pairs):
        obj = {}
        for k, v in pairs:
            if k in obj:
                raise ValueError(f"duplicate key {k!r}")
            obj[k] = v
        return obj

    def no_float(s):
        raise ValueError(f"decimal/exponent number {s!r} is not allowed (SPR-024)")

    def no_const(s):
        raise ValueError(f"invalid constant {s}")

    text = Path(path).read_text(encoding="utf-8")
    if not text.strip():
        raise ValueError("empty file")
    return json.loads(
        text,
        object_pairs_hook=no_dup,
        parse_float=no_float,
        parse_int=int,
        parse_constant=no_const,
    )


def domain_checks(data):
    errors = []
    if not isinstance(data, dict):
        return ["root is not an object"]
    if "bankConfiguration" in data:
        ops = data.get("operations", [])
        # 2. operationSequence unique; field order is not required (import
        # also accepts non-canonical order, SCH-005 point 19)
        seqs = [o.get("operationSequence") for o in ops]
        if len(set(seqs)) != len(seqs):
            errors.append("duplicate operationSequence")
        if any(not isinstance(s, int) for s in seqs):
            errors.append("operationSequence is not an integer")
        ordered = sorted(
            [o for o in ops if isinstance(o, dict)],
            key=lambda o: o.get("operationSequence", 0),
        )
        # 3. + 7. + 8. items
        for o in ordered:
            oid = o.get("operationId")
            items = o.get("items", [])
            if (
                isinstance(oid, str)
                and oid.startswith("interest:")
                and any(i.get("type") != "INTEREST" for i in items)
            ):
                errors.append(
                    f"operation {oid}: prefix interest: only for interest items"
                )
            tr = [i for i in items if i.get("type") == "TRANSFER"]
            if tr and (
                len(items) != 2
                or len(tr) != 2
                or tr[0].get("balanceDeltaHalers", 0)
                != -tr[1].get("balanceDeltaHalers", 1)
            ):
                errors.append(
                    f"transfer {oid} does not have exactly two opposite sides"
                )
            for i in items:
                if i.get("operationId") != oid:
                    errors.append(
                        f"item {i.get('itemId')} carries a different operationId"
                    )
                if i.get("balanceDeltaHalers") == 0:
                    errors.append(f"zero delta for {i.get('itemId')} (OPR-007)")
        # 4. + 5. cycles
        sched = data.get("bankConfiguration", {}).get("schedule", {})
        done = set()
        for c in sched.get("completedCycles", []):
            cid = c.get("cycleId", "")
            if cid != str(c.get("scheduledFor")):
                errors.append(f"cycleId {cid} does not equal scheduledFor")
            if cid in done:
                errors.append(f"duplicate completed cycle {cid}")
            done.add(cid)
        nx = sched.get("nextCycle", {})
        if nx:
            nxid = nx.get("cycleId", "")
            if nxid != str(nx.get("scheduledFor")):
                errors.append(f"nextCycle {nxid} does not equal scheduledFor")
            sfs = [
                c.get("scheduledFor")
                for c in sched.get("completedCycles", [])
                if isinstance(c.get("scheduledFor"), int)
            ]
            if (
                isinstance(nx.get("scheduledFor"), int)
                and sfs
                and nx["scheduledFor"] <= max(sfs)
            ):
                errors.append("nextCycle is not later than the latest completed cycle")
            if (
                not sfs
                and isinstance(nx.get("scheduledFor"), int)
                and isinstance(
                    data.get("bankConfiguration", {}).get("activatedAt"), int
                )
                and nx["scheduledFor"] <= data["bankConfiguration"]["activatedAt"]
            ):
                errors.append("nextCycle must be strictly later than activatedAt")
            if nxid in done:
                errors.append(f"nextCycle {nxid} is already completed")
        for o in ordered:
            for i in o.get("items", []):
                if i.get("type") == "INTEREST":
                    cid = i.get("cycleId", "")
                    if o.get("operationId") != f"interest:{cid}":
                        errors.append(
                            f"INTEREST {i.get('itemId')} has a wrong operationId"
                        )
                    if cid not in done:
                        errors.append(f"INTEREST refers to an incomplete cycle {cid}")
        # 4c. interest calculation with sub-haler carry (TIM-022 point 4, TIM-024 point 6)
        DN = {"week": (10000, 1), "month": (130000, 3), "year": (520000, 1)}.get(
            data.get("bankConfiguration", {}).get("ratePeriod")
        )
        if DN:
            D, N = DN
            carry = {}
            cycles_sorted = sorted(
                [
                    c
                    for c in sched.get("completedCycles", [])
                    if isinstance(c.get("scheduledFor"), int)
                ],
                key=lambda c: c["scheduledFor"],
            )
            for c in cycles_sorted:
                for row in c.get("rows", []):
                    try:
                        total = row["baseHalers"] * row["rateUnits"] * N + carry.get(
                            row["envelopeId"], 0
                        )
                        want, rest = divmod(total, D)
                        got = row["interestHalers"]
                    except (KeyError, TypeError):
                        continue
                    if row.get("capped") is True:
                        if got > want:
                            errors.append(
                                f"cycle {c.get('cycleId')}: capped interest exceeds the calculated {want}"
                            )
                    elif got != want:
                        errors.append(
                            f"cycle {c.get('cycleId')}: interestHalers {got} != calculated {want}"
                        )
                    if row.get("carryAfter") != rest:
                        errors.append(
                            f"cycle {c.get('cycleId')}: carryAfter {row.get('carryAfter')} != calculated {rest}"
                        )
                    carry[row["envelopeId"]] = rest
        # 5b. matching: expiresDate/expiresAtUtcMs simultaneously
        for r in data.get("matchingRules", []):
            if not isinstance(r, dict):
                continue
            if (r.get("expiresDate") is None) != (r.get("expiresAtUtcMs") is None):
                errors.append(
                    f"matching {r.get('matchingId')}: expiresDate/expiresAtUtcMs must be null together or set together"
                )

        # 5d. matching outcome on deposit items (OPR-017)
        deposits = {}
        bonus_by_deposit = {}
        for o in ordered:
            for i in o.get("items", []):
                if i.get("type") == "CHILD_DEPOSIT":
                    deposits[i.get("itemId")] = (o, i)
                elif i.get("type") == "MATCHING":
                    bonus_by_deposit.setdefault(
                        i.get("sourceDepositItemId"), []
                    ).append((o, i))
        rule_ids = {
            r.get("matchingId")
            for r in data.get("matchingRules", [])
            if isinstance(r, dict)
        }
        for dep_id, (o, dep) in deposits.items():
            reason = dep.get("matchingReason")
            bonuses = bonus_by_deposit.get(dep_id, [])
            if dep.get("matchingId") is not None and dep["matchingId"] not in rule_ids:
                errors.append(f"deposit {dep_id}: matchingId refers to an unknown rule")
            if reason in ("applied", "capped"):
                if len(bonuses) != 1:
                    errors.append(
                        f"deposit {dep_id}: reason {reason} needs exactly one MATCHING item"
                    )
            elif bonuses:
                errors.append(
                    f"deposit {dep_id}: MATCHING item without reason applied/capped"
                )
        for src, items in bonus_by_deposit.items():
            for o, m in items:
                if src not in deposits:
                    errors.append(
                        f"MATCHING {m.get('itemId')} refers to an unknown deposit"
                    )
                    continue
                do, dep = deposits[src]
                if (
                    do.get("operationId") != o.get("operationId")
                    or dep.get("envelopeId") != m.get("envelopeId")
                    or dep.get("matchingId") != m.get("matchingId")
                ):
                    errors.append(
                        f"MATCHING {m.get('itemId')} does not match its deposit"
                    )
        # 5e. INTEREST items and cycle rows agree one to one (TIM-024 point 3)
        interest_items = {}
        for o in ordered:
            for i in o.get("items", []):
                if i.get("type") == "INTEREST":
                    interest_items[(i.get("cycleId"), i.get("envelopeId"))] = i
        seen_rows = set()
        for c in sched.get("completedCycles", []):
            for row in c.get("rows", []):
                key = (c.get("cycleId"), row.get("envelopeId"))
                seen_rows.add(key)
                item = interest_items.get(key)
                if row.get("interestHalers", 0) > 0:
                    if item is None or item.get("balanceDeltaHalers") != row.get(
                        "interestHalers"
                    ):
                        errors.append(
                            f"cycle {key[0]}: positive row without a matching INTEREST item"
                        )
                elif item is not None:
                    errors.append(
                        f"cycle {key[0]}: zero row but an INTEREST item exists"
                    )
        for key in interest_items:
            if key not in seen_rows:
                errors.append(f"INTEREST item without a cycle row {key}")
        bc = data.get("bankConfiguration", {})
        # 6a. rate maxima per ratePeriod (TIM-022 point 2)
        max_units = {"week": 10000, "month": 40000, "year": 520000}.get(
            bc.get("ratePeriod")
        )
        if max_units is not None:
            rates = [("globalRateUnits", bc.get("globalRateUnits"))]
            for env in data.get("envelopes", []):
                rs = env.get("rateSource", {})
                if rs.get("type") == "custom":
                    rates.append(
                        (f"envelope {env.get('id')} rateUnits", rs.get("rateUnits"))
                    )
            for name, v in rates:
                if isinstance(v, int) and v > max_units:
                    errors.append(
                        f"{name} {v} exceeds {max_units} for ratePeriod {bc.get('ratePeriod')}"
                    )
    return errors


def leaf_errors(error):
    """Deepest nested errors; for a root oneOf returns the concrete
    violated rule instead of an unreadable dump of the whole document."""
    if error.context:
        out = []
        for sub in error.context:
            out += leaf_errors(sub)
        return out
    return [error]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--schema", required=True)
    ap.add_argument("--dir", required=True)
    args = ap.parse_args()

    from jsonschema import Draft202012Validator

    d = Path(args.dir)
    if not d.is_dir():
        print(f"ERROR: directory {args.dir} does not exist", file=sys.stderr)
        return 2

    schema = json.loads(Path(args.schema).read_text(encoding="utf-8"))
    validator = Draft202012Validator(schema)

    files = sorted(d.glob("*.json"))
    if not files:
        print(f"ERROR: there are no JSON fixtures in {args.dir}", file=sys.stderr)
        return 2

    ok = True
    for path in files:
        expect_valid = path.name.startswith("valid-")
        errs = []
        try:
            data = strict_load(path)
        except (ValueError, UnicodeDecodeError) as e:
            errs.append(f"strict reading: {e}")
            data = _READ_ERROR
        if data is not _READ_ERROR:
            it = validator.iter_errors(data)
            schema_errs = []
            for se in it:
                schema_errs += leaf_errors(se)
            # More specific (deeper) errors first, so that for oneOf variants
            # the violated rule of the chosen action is shown, not just the first branch.
            schema_errs.sort(key=lambda e: len(e.json_path), reverse=True)
            seen_msgs = set()
            for e in schema_errs[:20]:
                key = (e.json_path, e.message[:160])
                if key in seen_msgs:
                    continue
                seen_msgs.add(key)
                errs.append(f"schema: {e.json_path}: {e.message[:160]}")
                if len(seen_msgs) >= 5:
                    break
            errs += [f"domain: {e}" for e in domain_checks(data)]
        passed = (not errs) if expect_valid else bool(errs)
        ok &= passed
        print(("PASS " if passed else "FAIL ") + path.name)
        for e in errs[:10]:
            print(f"      {e}")
    print("RESULT: OK" if ok else "RESULT: ERROR")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
