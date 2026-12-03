"""Apply only a qualified phase calibration reader to genuine pre-draw data."""

from . import phase_calibration as calibration
from . import phase_study as study
from .domain import digest
from .phase_feedback_reader import identity
from .phase_shadow import Ledger


def tick(db, root, guard):
    ledger = Ledger(root.path / "calibration")
    contract = ledger.read("contract")
    model = identity(db)
    if (
        not (ledger.read("result") or {}).get("passed")
        or not contract
        or any(contract.get(k) != v for k, v in calibration.profile(model).items())
    ):
        raise ValueError("No matching qualified calibration interface")
    series, missing, latest = calibration.forward(db)
    report = []
    for output_contract, rows in series:
        scope = Ledger(root.path / "calibrated-forward" / (output_contract + "-" + rows[0]["issue"]))
        found = study.stages(rows)
        settled, judgments = [], 0
        for i, stage in enumerate(found):
            issue = stage["issue"]
            facts = study.context(rows, found, i)
            result = scope.read(issue + "-judgment")
            if result is None and issue == latest:
                current = db.rows("SELECT issue,draw_at FROM effective_draws ORDER BY draw_at DESC LIMIT 1")[
                    0
                ]
                if current["issue"] == issue:
                    deadline = calibration.next_target(current)["draw_time"]
                    if calibration.now() < deadline:
                        previous = next((s for s in reversed(settled) if s["targets"][-1] <= issue), None)
                        result = calibration.judgment(scope, issue, facts, previous, guard, model, deadline)
                        if result["state"] != "LATE":
                            scope.put(issue + "-judgment", result)
            if result:
                judgments += int(result["state"] == "VALID")
                closed = calibration.finish(rows, stage, facts, result)
                if closed:
                    scope.put(issue + "-settled", closed)
                    settled.append(closed)
        report.append(
            dict(
                contract=output_contract,
                first=rows[0]["issue"],
                last=rows[-1]["issue"],
                issues=len(rows),
                stages=len(found),
                valid=judgments,
                settled=len(settled),
            )
        )
    snapshot = dict(scope="PRE_DRAW_SEALS", missing=missing, latest=latest, series=report)
    root.put("calibrated-forward-" + digest(snapshot), snapshot)
    print(snapshot, flush=True)
