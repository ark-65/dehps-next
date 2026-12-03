"""Shadow calibration with matched, equally available one-event adjustments."""

import json
from pathlib import Path
from statistics import mean

from . import phase_feedback_reader as reader
from . import phase_study as study
from .calendar import next_target
from .domain import digest, now
from .phase_shadow import Ledger
from .phase_sources import forward


def menu(facts):
    estimates = dict(facts["estimates"])
    recent = estimates["recent"]
    maximum = 6 if facts["metric"] == "max_red" else 1
    estimates.update(recent_lower=max(0, recent - 0.2), recent_higher=min(maximum, recent + 0.2))
    distinct = {}
    for strategy, value in estimates.items():
        distinct.setdefault(round(value, 10), (strategy, value))
    # Stable issue-dependent order, identical in both arms. Do not encode a preferred action.
    return {
        chr(65 + n): pair
        for n, pair in enumerate(sorted(distinct.values(), key=lambda x: digest([facts["issue"], x[0]])))
    }


def request(facts, previous, model):
    name, _, options = model
    choices = menu(facts)
    metric = facts["metric"]
    signal = facts["trigger"][metric]
    lines = [
        f"Current issue {facts['issue']}. Predict next five-issue mean of {metric}.",
        f"Current phase {signal['direction']}; prior deciles {signal['low']:.3f}, {signal['high']:.3f}.",
        "Five verified observations, oldest first (mainline metric, ARK red coverage, ARK blue rank): "
        + ", ".join(
            f"({r[metric]}, {r['ark']['red_top10']}, {r['ark']['blue_position']})" for r in facts["recent"]
        ),
    ]
    for label in ("analogue", "counterexample"):
        if facts[label]:
            ex = facts[label]
            lines.append(
                f"Completed {label}: phase {ex['direction']}, short mean {ex['short']:.3f}, later mean {ex['outcome']:.3f}."
            )
    lines.append("Available estimates (one event in five changes the mean by 0.2):")
    lines.extend(f"{code}: {value:.5f} ({strategy})" for code, (strategy, value) in choices.items())
    lines.append("VERIFIED PREVIOUS DECISION")
    if previous:
        residual = previous["signed_residual"]
        bias = "too low" if residual > 1e-10 else "too high" if residual < -1e-10 else "exact"
        lines.extend(
            [
                f"Method {previous['choice']}; metric {previous['metric']}; previous phase {previous['direction']}.",
                f"Estimate {previous['estimate']:.5f}, realized {previous['actual']:.5f}; forecast was {bias} by {abs(residual):.5f}.",
                f"Allowed error {previous['allowed']:.5f}.",
                "Previously available estimates, then realized absolute errors: "
                + ", ".join(
                    f"{k}: {v:.5f}, {abs(v - previous['actual']):.5f}"
                    for k, v in previous["alternatives"].items()
                ),
                f"receipt_issue = {previous['issue']}",
                f"receipt_status = {previous['status']}",
            ]
        )
    else:
        lines.extend(
            ["No earlier decision or outcome supplied.", "receipt_issue = none", "receipt_status = no_record"]
        )
    fields = {
        "receipt_issue": {"type": "string", "pattern": "^(none|[0-9]{7})$"},
        "receipt_status": {"type": "string", "enum": ["outside", "within", "no_record"]},
        "option": {"type": "string", "enum": [*choices, "abstain"]},
        "evidence": {"type": "string"},
    }
    return dict(
        model=name,
        options=options,
        think=False,
        stream=False,
        format=dict(type="object", properties=fields, required=list(fields), additionalProperties=False),
        messages=[
            dict(
                role="system",
                content="You are reviewing forecast calibration. Compare the available estimates. When a previous outcome is supplied, consider whether its bias is relevant to today's phase and metric. It may support keeping the estimate, shifting it, or using a different reference. A changed decision is not required. Choose an option independently. Explain the evidence for your decision briefly. Copy receipt_issue and receipt_status from the final receipt lines. JSON only. /no_think",
            ),
            dict(role="user", content="\n".join(lines)),
        ],
    )


def judgment(ledger, key, facts, previous, guard, model, deadline=None):
    native = reader.perform(ledger, key, request(facts, previous, model), model[1], guard, deadline)
    result = dict(state=native["state"], provider_receipt=digest(native), issue=facts["issue"], estimate=None)
    answer = native.get("answer")
    if not isinstance(answer, dict):
        return result
    issue = previous["issue"] if previous else "none"
    status = previous["status"] if previous else "no_record"
    options = menu(facts)
    valid = (
        answer.get("receipt_issue") == issue
        and answer.get("receipt_status") == status
        and answer.get("option") in [*options, "abstain"]
        and isinstance(answer.get("evidence"), str)
        and bool(answer["evidence"].strip())
    )
    result.update(
        state="VALID" if valid else "INVALID",
        read_issue=answer.get("receipt_issue"),
        read_status=answer.get("receipt_status"),
        explanation=answer.get("evidence"),
    )
    if valid and answer["option"] != "abstain":
        method, value = options[answer["option"]]
        result.update(estimate=value, answer=dict(choice=method))
    return result


def finish(rows, stage, facts, result):
    i = stage["index"]
    if result["estimate"] is None or i + 5 >= len(rows):
        return None
    facts = dict(facts, estimates=dict(menu(facts).values()))
    return dict(
        reader.settlement(facts, result, rows[i + 1 : i + 6]),
        direction=stage["signals"][stage["metric"]]["direction"],
    )


def profile(model):
    return dict(
        model=model[0],
        model_digest=model[1],
        options=model[2],
        code={
            p.name: digest(p.read_text())
            for p in (Path(__file__), Path(reader.__file__), Path(study.__file__))
        },
    )


def validate(db, root, guard):
    old = Ledger(root.path / "comparison")
    original = old.read("contract")
    if not old.read("result"):
        raise ValueError("Prior six-phase comparison incomplete")
    ledger = Ledger(root.path / "calibration")
    model = reader.identity(db)
    rows = [json.loads(p.read_text()) for p in sorted((root.path / "origins").glob("*.json"))]
    if digest(rows) != original["series_digest"] or model[1] != original["model_digest"]:
        raise ValueError("Frozen model or replay changed")
    found = study.stages(rows)
    cutoff = original["issues"][-1]
    selected = [(i, s) for i, s in enumerate(found) if s["issue"] > cutoff and s["index"] + 5 < len(rows)]
    ledger.put(
        "contract",
        dict(
            **profile(model),
            previous_trial=digest(old.read("result")),
            series=original["series_digest"],
            rule="all unseen completed phases after the six initial confirmations",
            issues=[s["issue"] for _, s in selected],
            seed="latest matured real informed judgment",
            gate="at least three feedback pairs, all calls valid, at least one same-metric nonzero shift in direction of previous residual; report performance separately",
        ),
    )
    history = []
    phase_by_issue = {s["issue"]: s for s in found}
    for issue in original["issues"]:
        s = old.read(issue + "-settled")
        if s:
            history.append(dict(s, direction=phase_by_issue[issue]["signals"][s["metric"]]["direction"]))
    cases = []
    for position, (idx, stage) in enumerate(selected):
        issue = stage["issue"]
        facts = study.context(rows, found, idx)
        previous = next((s for s in reversed(history) if s["targets"][-1] <= issue), None)
        calls = {}
        for arm in ("blind", "informed") if position % 2 == 0 else ("informed", "blind"):
            calls[arm] = judgment(
                ledger, issue + "-" + arm, facts, previous if arm == "informed" else None, guard, model
            )
        actual = mean(r[stage["metric"]] for r in rows[stage["index"] + 1 : stage["index"] + 6])
        b, f = (calls[k]["estimate"] for k in ("blind", "informed"))
        delta = None if b is None or f is None else f - b
        case = dict(
            issue=issue,
            metric=stage["metric"],
            direction=facts["trigger"][stage["metric"]]["direction"],
            previous=previous,
            calls=calls,
            actual=actual,
            delta=delta,
            changed=bool(previous and delta is not None and abs(delta) > 1e-10),
            aligned=bool(
                previous
                and previous["metric"] == stage["metric"]
                and delta is not None
                and delta * previous["signed_residual"] > 1e-10
            ),
            blind_error=abs(actual - b) if b is not None else None,
            informed_error=abs(actual - f) if f is not None else None,
        )
        ledger.put(issue + "-pair", case)
        s = finish(rows, stage, facts, calls["informed"])
        if s:
            ledger.put(issue + "-settled", s)
            history.append(s)
        cases.append(case)
        print(issue, [(k, v.get("answer"), v["state"]) for k, v in calls.items()], flush=True)
    valid = sum(c["state"] == "VALID" for case in cases for c in case["calls"].values())
    aligned = sum(c["aligned"] for c in cases)
    scored = [c for c in cases if c["previous"] and c["delta"] is not None]
    result = dict(
        scope="FRESH_DEVELOPMENT_PHASES",
        pairs=len(cases),
        valid_calls=valid,
        actual_feedback_pairs=sum(bool(c["previous"]) for c in cases),
        scored=len(scored),
        changed=sum(c["changed"] for c in cases),
        aligned=aligned,
        blind_mae=mean(c["blind_error"] for c in scored) if scored else None,
        informed_mae=mean(c["informed_error"] for c in scored) if scored else None,
        passed=len(scored) >= 3 and valid == 2 * len(cases) and aligned > 0,
    )
    ledger.put("result", result)
    print(result, flush=True)
