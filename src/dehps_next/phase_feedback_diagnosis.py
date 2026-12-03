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
