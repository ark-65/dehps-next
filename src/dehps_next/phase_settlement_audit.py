"""Read one matured judgment without mixing it with another phase decision."""

from pathlib import Path

from . import phase_feedback_reader as reader
from .domain import digest
from .phase_shadow import Ledger


def inspect(db, root, guard, *, historical=False):
    prior = Path("/prior")
    folders = [prior / "replay"] if historical else sorted((prior / "forward").glob("*"))
    stream = "historical" if historical else "forward"
    checked = []
    model = None
    for folder in folders:
        source = Ledger(folder)
        audit = Ledger(root.path / "settlement-reading" / stream / folder.name)
        for file in sorted(folder.glob("settled-*.json")):
            closed = source.read(file.stem)
            issue = closed["issue"]
            judgment = source.read("call-" + issue)
            if (
                not judgment
                or judgment["status"] != "JUDGED"
                or digest(judgment) != closed["receipt"]
                or judgment["estimate"] != closed["estimate"]
                or len(set(closed["targets"])) != 5
                or not all(target > issue for target in closed["targets"])
            ):
                raise ValueError("Settlement and accepted judgment do not match")
            result = audit.read(issue + "-result")
            if result is None:
                model = model or reader.identity(db)
                result = read_settlement(audit, closed, guard, model, judgment["choice"], closed["falsified"])
                audit.put(issue + "-result", result)
            if result["source"] != digest(closed):
                raise ValueError("Settlement provenance changed")
            checked.append(dict(issue=issue, source=result["source"], verified=result["verified"]))
    snapshot = dict(scope=stream, records=checked, verified=sum(r["verified"] for r in checked))
    root.put(stream + "-settlement-readings-" + digest(snapshot), snapshot)
    print(snapshot, flush=True)


def inspect_panel(db, root, guard):
    panel = Ledger(root.path / "transfer")
    if not panel.read("result"):
        raise ValueError("Complete both arms of the independent panel before auditing its settlements")
    audit = Ledger(root.path / "settlement-reading" / "independent-panel")
    model = reader.identity(db)
    checks = []
    for file in sorted(panel.path.glob("*-settled.json")):
        closed = panel.read(file.stem)
        issue = closed["issue"]
        chosen = panel.read(issue + "-pair")["calls"]["informed"]
        if chosen["state"] != "VALID" or digest(chosen) != closed["receipt"]:
            raise ValueError("Missing matching accepted judgment")
        answer = read_settlement(
            audit, closed, guard, model, chosen["answer"]["choice"], closed["status"] == "outside"
        )
        audit.put(issue + "-result", answer)
        checks.append(dict(issue=issue, status=closed["status"], checks=answer["checks"], verified=answer["verified"]))
    audit.put("result", dict(scope="HISTORICAL_SETTLEMENT_READING_ONLY", checks=checks))
    print(checks, flush=True)


def read_settlement(ledger, closed, guard, model, choice, expected_outside):
    issue = closed["issue"]
    allowed = reader.tolerance(closed["metric"])
    error = abs(closed["estimate"] - closed["actual"])
    outside = error > allowed + 1e-10
    if outside != expected_outside:
        raise ValueError("Stored tolerance verdict disagrees with its numbers")
    card = dict(
        issue=issue,
        metric=closed["metric"],
        choice=choice,
        estimate=closed["estimate"],
        observed=closed["actual"],
        absolute_error=error,
        tolerance=allowed,
        status="outside_tolerance" if outside else "within_tolerance",
        targets=closed["targets"],
        source=digest(closed),
    )
    ledger.put(issue + "-card", card)
    # Separate questions keep period recognition independent of the tolerance comparison.
    questions = {
        "issue": (
            "Identify the issue of this settled judgment. Use unknown if missing.",
            f"Settled judgment issue = {issue}\nMetric = {card['metric']}\nMethod = {card['choice']}",
            {"type": "string", "pattern": "^(unknown|[0-9]{7})$"},
            issue,
        ),
        "outcome": (
            "One task: classify the absolute error. If it exceeds the tolerance, return "
            "outside_tolerance. A difference of at most 1e-10 is a numerical tie. Otherwise return within_tolerance. Unknown is allowed for missing data.",
            f"Forecast: {card['estimate']!r}\nObserved: {card['observed']!r}\nTolerance: {allowed!r}\nAbsolute error: {error!r}",
            {"type": "string", "enum": ["within_tolerance", "outside_tolerance", "unknown"]},
            card["status"],
        ),
    }
    results = {}
    for key, (instruction, content, schema, expected) in questions.items():
        request = dict(
            model=model[0],
            options=model[2],
            stream=False,
            think=False,
            format=dict(type="object", properties={key: schema}, required=[key], additionalProperties=False),
            messages=[
                dict(role="system", content=instruction + " JSON only. /no_think"),
                dict(role="user", content=content),
            ],
        )
        raw = reader.perform(ledger, issue + "-" + key, request, model[1], guard)
        results[key] = dict(receipt=digest(raw), passed=raw.get("answer") == {key: expected})
    return dict(
        issue=issue,
        source=card["source"],
        card=digest(card),
        checks=results,
        verified=all(r["passed"] for r in results.values()),
    )
