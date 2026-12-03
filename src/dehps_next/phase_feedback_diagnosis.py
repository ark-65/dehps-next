"""Frozen development ablations of the original failed case, never validation cases."""

import copy
import json
from pathlib import Path

from .domain import canonical, digest
from .phase_feedback_reader import identity, payload, perform, settlement
from .phase_shadow import Ledger
from . import phase_study as study


def diagnose(db, root, guard):
    old = Ledger(Path("/prior/replay"))
    rows = [json.loads(p.read_text()) for p in sorted(old.path.glob("origin-*.json"))]
    phases = study.stages(rows)
    first, second = phases[:2]
    source = old.read("call-" + first["issue"])
    facts = study.context(rows, phases, 0)
    previous = settlement(facts, source, rows[first["index"] + 1 : first["index"] + 6])
    following = study.context(rows, phases, 1)
    original = old.read("call-" + second["issue"] + "-request")
    saved = old.read("call-" + second["issue"])
    if saved["request_digest"] != digest(original):
        raise ValueError("Original diagnosis request does not match response")
    probe = "feedback/" + first["issue"] + "-to-" + second["issue"]
    arithmetic = old.read(probe + "-request")
    if old.read(probe)["probe_verified"]:
        raise ValueError("Expected the archived failed arithmetic check")
    model, md, options = identity(db)
    if original["model_digest"] != md or arithmetic["model_digest"] != md:
        raise ValueError("Diagnosis requires the original local model")
    clean = copy.deepcopy(original["payload"])
    user = json.loads(clean["messages"][1]["content"])
    del user["previous_settled_judgment"]["judgment"]["feedback_seen"]
    clean["messages"][1]["content"] = canonical(user)
    error_only = copy.deepcopy(arithmetic["payload"])
    user = json.loads(error_only["messages"][1]["content"])
    user["absolute_error"] = previous["error"]
    error_only["messages"][1]["content"] = canonical(user)
    card = payload(following, previous, model, options)
    variants = {
        "old-exact": original["payload"],
        "old-remove-nested-none": clean,
        "probe-original": arithmetic["payload"],
        "probe-add-error-only": error_only,
        "grounded-card": card,
    }
    ledger = Ledger(root.path / "diagnosis")
    ledger.put(
        "contract",
        dict(
            model_digest=md,
            inputs={k: digest(v) for k, v in variants.items()},
            original_response=digest(saved),
            settled=previous,
        ),
    )
    observations = {}
    for key, r in variants.items():
        v = perform(ledger, key, r, md, guard)
        observations[key] = v.get("answer", v["state"])
        print(key, observations[key], flush=True)
    ledger.put("result", observations)

    # This development-only control asks solely for the numerical classification.
    # Both sides of the tolerance come from archived phase evidence; the second
    # forecast is the recorded long baseline, not an accepted Qwen judgment.
    controls = [
        (previous["issue"], previous["estimate"], previous["actual"]),
        (
            second["issue"],
            following["estimates"]["long"],
            sum(r["max_red"] for r in rows[second["index"] + 1 : second["index"] + 6]) / 5,
        ),
    ]
    numeric = Ledger(root.path / "diagnosis" / "numeric-reading")
    variants = {}
    for issue, forecast, actual in controls:
        for explicit in (False, True):
            task = copy.deepcopy(arithmetic["payload"])
            task["format"]["properties"].pop("judgment_issue")
            task["format"]["required"] = ["outcome"]
            task["messages"][0]["content"] = (
                "One task: classify the absolute error. If it exceeds the tolerance, return "
                "outside_tolerance. Otherwise return within_tolerance. Unknown is allowed for missing data. /no_think"
            )
            text = f"Forecast: {forecast:.6f}\nObserved: {actual:.6f}\nTolerance: 0.400000"
            if explicit:
                text += f"\nAbsolute error: {abs(forecast - actual):.6f}"
            task["messages"][1]["content"] = text
            key = issue + ("-error" if explicit else "-raw")
            variants[key] = task
    numeric.put(
        "contract",
        dict(
            inputs={k: digest(v) for k, v in variants.items()},
            controls=controls,
            scope="OLD_CASE_AND_OBSERVED_LONG_BASELINE_DIAGNOSTIC",
        ),
    )
    results = {}
    for key, task in variants.items():
        answer = perform(numeric, key, task, md, guard)
        results[key] = answer.get("answer", answer["state"])
    numeric.put("result", results)
