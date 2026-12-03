"""Independent chronological acceptance of the typed receipt on an earlier disjoint panel."""

import json
from pathlib import Path
from statistics import mean

from . import phase_calibration as calibration
from . import phase_feedback_reader as reader
from . import phase_receipt as interface
from . import phase_study as study
from .domain import digest
from .phase_shadow import Ledger
from .phase_sources import load_artifact


def freeze(db, root):
    origin = root.read("origin-contract")
    rows = json.loads(load_artifact(db.settings.runtime, origin["parent"]["dataset"]))["rows"]
    end = len(rows) - origin["offset"]
    issues = [r["issue"] for r in rows[end - origin["size"] : end]]
    previous = Ledger(Path("/previous/calibration")).read("result")
    if not previous:
        raise ValueError("Record the previous trial first")
    root.put(
        "preregistration",
        dict(
            **interface.profile(reader.identity(db)),
            series=digest(issues),
            first=issues[0],
            last=issues[-1],
            previous_trial=digest(previous),
            driver=digest(Path(__file__).read_text()),
            origin_contract=digest(origin),
            gate=origin["mechanism_gate"],
            selection=origin["selection"],
        ),
    )


def diagnose(db, root, guard):
    # The blind arm previously reported no_record together with the current issue.
    old = Ledger(Path("/previous/calibration"))
    comparison = Ledger(Path("/previous/comparison"))
    rows = [json.loads(p.read_text()) for p in sorted(Path("/previous/origins").glob("*.json"))]
    found = study.stages(rows)
    issue = old.read("contract")["issues"][0]
    idx = next(i for i, s in enumerate(found) if s["issue"] == issue)
    facts = study.context(rows, found, idx)
    past = old.read(issue + "-pair")["previous"]
    if not comparison.read(past["issue"] + "-settled"):
        raise ValueError("Missing original settlement")
    ledger = Ledger(root.path / "diagnostic")
    model = reader.identity(db)
    for arm, card in (("blind", None), ("informed", past)):
        r = interface.judgment(ledger, arm, facts, card, guard, model)
        ledger.put(arm + "-checked", r)
        print(arm, r["state"], r.get("read"), flush=True)


def compare(db, root, guard):
    registration = root.read("preregistration")
    model = reader.identity(db)
    if (
        not registration
        or registration["driver"] != digest(Path(__file__).read_text())
        or any(registration.get(k) != v for k, v in interface.profile(model).items())
    ):
        raise ValueError("Frozen interface mismatch")
    rows = [json.loads(p.read_text()) for p in sorted((root.path / "origins").glob("*.json"))]
    if digest([r["issue"] for r in rows]) != registration["series"]:
        raise ValueError("Incomplete frozen series")
    found = study.stages(rows)
    selected = [(i, s) for i, s in enumerate(found) if s["index"] + 5 < len(rows)]
    ledger = Ledger(root.path / "transfer")
    ledger.put(
        "contract",
        dict(
            **interface.profile(model),
            issues=[s["issue"] for _, s in selected],
            preregistration=digest(registration),
            series=digest(rows),
        ),
    )
    history = []
    cases = []
    for n, (idx, stage) in enumerate(selected):
        issue = stage["issue"]
        facts = study.context(rows, found, idx)
        past = next((s for s in reversed(history) if s["targets"][-1] <= issue), None)
        calls = {}
        for arm in ("blind", "informed") if n % 2 == 0 else ("informed", "blind"):
            chosen = past if arm == "informed" else None
            calls[arm] = interface.judgment(ledger, issue + "-" + arm, facts, chosen, guard, model)
        informed, blind = calls["informed"], calls["blind"]
        realized = mean(r[stage["metric"]] for r in rows[stage["index"] + 1 : stage["index"] + 6])
        f, b = informed["estimate"], blind["estimate"]
        delta = f - b if f is not None and b is not None else None
        case = dict(
            issue=issue,
            metric=stage["metric"],
            direction=facts["trigger"][stage["metric"]]["direction"],
            previous=past,
            calls=calls,
            observed=realized,
            delta=delta,
            blind_error=abs(b - realized) if b is not None else None,
            informed_error=abs(f - realized) if f is not None else None,
            changed=bool(past and delta is not None and abs(delta) > 1e-10),
            aligned=bool(
                past
                and past["metric"] == stage["metric"]
                and delta is not None
                and delta * past["signed_residual"] > 1e-10
            ),
        )
        ledger.put(issue + "-pair", case)
        closed = calibration.finish(rows, stage, facts, informed)
        if closed:
            ledger.put(issue + "-settled", closed)
            history.append(closed)
        cases.append(case)
        print(
            issue,
            "valid",
            blind["state"],
            informed["state"],
            "delta",
            delta,
            "aligned",
            case["aligned"],
            flush=True,
        )
    scored = [c for c in cases if c["previous"] and c["delta"] is not None]
    valid = sum(r["state"] == "VALID" for c in cases for r in c["calls"].values())
    aligned = sum(c["aligned"] for c in scored)
    result = dict(
        pairs=len(cases),
        feedback_pairs=sum(bool(c["previous"]) for c in cases),
        scored=len(scored),
        valid_calls=valid,
        changed=sum(c["changed"] for c in scored),
        aligned=aligned,
        blind_mae=mean(c["blind_error"] for c in scored) if scored else None,
        informed_mae=mean(c["informed_error"] for c in scored) if scored else None,
        scope="DISJOINT_HISTORICAL_MECHANISM_VALIDATION",
        passed=len(scored) >= 3 and aligned > 0 and valid == 2 * len(cases),
    )
    ledger.put("result", result)
    print(result, flush=True)
