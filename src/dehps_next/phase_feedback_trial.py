"""Matched real-feedback / withheld-feedback local calls on previously unqueried phases."""

import json
from pathlib import Path
from statistics import mean

from . import phase_feedback_reader as reader
from . import phase_study as study
from .calendar import next_target
from .domain import digest, now
from .phase_feedback_origins import LIMIT, SIZE
from .phase_shadow import Ledger
from .phase_sources import forward, load_artifact


def source_identity():
    return {
        p.name: digest(p.read_text()) for p in (Path(__file__), Path(reader.__file__), Path(study.__file__))
    }


def outcome(rows, stage, facts, reply):
    i = stage["index"]
    if reply.get("estimate") is None or i + study.SHORT >= len(rows):
        return None
    return reader.settlement(facts, reply, rows[i + 1 : i + 1 + study.SHORT])


def previous_result(settled, issue):
    return next((s for s in reversed(settled) if s["targets"][-1] <= issue), None)


def freeze(db, root):
    origin = root.read("origin-contract")
    if not origin:
        raise ValueError("Prepare the pinned origin contract first")
    snapshot = json.loads(load_artifact(db.settings.runtime, origin["parent"]["dataset"]))
    end = len(snapshot["rows"]) - origin["offset"]
    expected = [r["issue"] for r in snapshot["rows"][end - origin["size"] : end]]
    model, model_digest, options = reader.identity(db)
    root.put(
        "preregistration",
        dict(
            origin_contract=digest(origin),
            issues_digest=digest(expected),
            code=source_identity(),
            model=model,
            model_digest=model_digest,
            options=options,
            comparisons=LIMIT,
            predeclared_gate=origin["mechanism_gate"],
        ),
    )


def compare(db, root, guard):
    ledger = Ledger(root.path / "comparison")
    origins = sorted((root.path / "origins").glob("*.json"))
    if len(origins) != SIZE:
        raise ValueError("Incomplete fresh origin series")
    rows = [json.loads(p.read_text()) for p in origins]
    if [p.stem for p in origins] != [r["issue"] for r in rows]:
        raise ValueError("Issue identity mismatch")
    registration = root.read("preregistration")
    if not registration or registration["issues_digest"] != digest([r["issue"] for r in rows]):
        raise ValueError("Origin series differs from preregistration")
    found = study.stages(rows)
    selected = [(i, s) for i, s in enumerate(found) if s["index"] + study.SHORT < len(rows)][:LIMIT]
    model = reader.identity(db)
    if (
        registration["code"] != source_identity()
        or (registration["model"], registration["model_digest"], registration["options"]) != model
    ):
        raise ValueError("Reader differs from preregistration")
    ledger.put(
        "contract",
        dict(
            origin_contract=digest(root.read("origin-contract")),
            series_digest=digest(rows),
            issues=[s["issue"] for _, s in selected],
            code=source_identity(),
            model=model[0],
            model_digest=model[1],
            options=model[2],
            pair_order="alternating blind-first then informed-first",
        ),
    )
    pairs = []
    settled = []
    for ordinal, (i, stage) in enumerate(selected):
        issue = stage["issue"]
        facts = study.context(rows, found, i)
        previous = previous_result(settled, issue)
        arms = ("blind", "informed") if ordinal % 2 == 0 else ("informed", "blind")
        calls = {}
        for arm in arms:
            calls[arm] = reader.judge(
                db, ledger, issue + "-" + arm, facts, previous if arm == "informed" else None, guard, model
            )
        informed, blind = calls["informed"], calls["blind"]
        actual = mean(r[stage["metric"]] for r in rows[stage["index"] + 1 : stage["index"] + 6])
        case = dict(
            issue=issue,
            metric=stage["metric"],
            direction=facts["trigger"][stage["metric"]]["direction"],
            previous=previous["issue"] if previous else None,
            scoreable=False,
            adjusted=False,
            aligned=False,
            observed_next_five=actual,
            targets=[r["issue"] for r in rows[stage["index"] + 1 : stage["index"] + 6]],
            calls=calls,
        )
        if previous:
            case.update(
                prior_metric=previous["metric"],
                prior_status=previous["status"],
                prior_residual=previous["signed_residual"],
            )
        if all(x["estimate"] is not None for x in calls.values()):
            delta = informed["estimate"] - blind["estimate"]
            case.update(
                scoreable=True,
                delta=delta,
                adjusted=bool(previous and abs(delta) > 1e-10),
                aligned=bool(
                    previous
                    and previous["metric"] == stage["metric"]
                    and delta * previous["signed_residual"] > 1e-10
                ),
                informed_error=abs(informed["estimate"] - actual),
                blind_error=abs(blind["estimate"] - actual),
            )
        result = outcome(rows, stage, facts, informed)
        if result:
            ledger.put(issue + "-settled", result)
            settled.append(result)
        ledger.put(issue + "-pair", case)
        pairs.append(case)
        print(
            issue,
            "prior",
            case["previous"],
            "choices",
            [(a, r.get("answer", {}).get("choice"), r["state"]) for a, r in calls.items()],
            flush=True,
        )
    valid = sum(c["state"] == "VALID" for p in pairs for c in p["calls"].values())
    aligned = sum(p["aligned"] for p in pairs)
    scored = [p for p in pairs if p["scoreable"] and p["previous"]]
    comparison = dict(
        issues=[p["issue"] for p in pairs],
        pairs=len(pairs),
        valid_calls=valid,
        actual_feedback_pairs=sum(bool(p["previous"]) for p in pairs),
        changed=sum(p["adjusted"] for p in pairs),
        residual_aligned_changes=aligned,
        paired_with_feedback=len(scored),
        informed_mae=mean(p["informed_error"] for p in scored) if scored else None,
        blind_mae=mean(p["blind_error"] for p in scored) if scored else None,
        passed=len(pairs) == LIMIT and valid == 2 * LIMIT and aligned > 0,
        scope="HISTORICAL_DEVELOPMENT_MECHANISM_ONLY",
    )
    ledger.put("result", comparison)
    print(comparison, flush=True)


def forward_tick(db, root, guard):
    """Use a separate generation of receipts. Never backfill a missed pre-draw decision."""
    trial = Ledger(root.path / "comparison")
    contract = trial.read("contract")
    if (
        not contract
        or contract["code"] != source_identity()
        or not (trial.read("result") or {}).get("passed")
    ):
        raise ValueError("Frozen phase feedback interface has not passed")
    model = reader.identity(db)
    if (model[0], model[1], model[2]) != (contract["model"], contract["model_digest"], contract["options"]):
        raise ValueError("Forward reader differs from frozen model")
    series, gaps, latest = forward(db)
    summary = []
    for output_contract, rows in series:
        ledger = Ledger(root.path / "forward" / (output_contract + "-" + rows[0]["issue"]))
        found = study.stages(rows)
        settled = []
        valid = 0
        for i, stage in enumerate(found):
            issue = stage["issue"]
            result = ledger.read(issue + "-judgment")
            facts = study.context(rows, found, i)
            if result is None and issue == latest:
                current = db.rows("SELECT issue,draw_at FROM effective_draws ORDER BY draw_at DESC LIMIT 1")[
                    0
                ]
                if current["issue"] == issue:
                    deadline = next_target(current)["draw_time"]
                    if now() < deadline:
                        result = reader.judge(
                            db, ledger, issue, facts, previous_result(settled, issue), guard, model, deadline
                        )
                        if result["state"] != "LATE":
                            ledger.put(issue + "-judgment", result)
            if result:
                valid += int(result["state"] == "VALID")
                closed = outcome(rows, stage, facts, result)
                if closed:
                    ledger.put(issue + "-settled", closed)
                    settled.append(closed)
        summary.append(
            dict(
                contract=output_contract,
                first=rows[0]["issue"],
                last=rows[-1]["issue"],
                observations=len(rows),
                confirmations=len(found),
                valid=valid,
                settled=len(settled),
            )
        )
    result = dict(latest=latest, series=summary, gaps=gaps, scope="PRE_DRAW_SEALS")
    root.put("forward-" + digest(result), result)
    print(result, flush=True)
