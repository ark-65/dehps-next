"""Present one authoritative settlement card, independent from the current phase evidence."""

import json
import time
from datetime import timedelta
from statistics import mean

from .domain import canonical, digest, now
from .errors import DomainError
from .research_agent import inference_threads, request_json


def tolerance(metric):
    return 0.4 if metric == "max_red" else 0.2


def settlement(facts, result, horizon):
    actual = mean(r[facts["metric"]] for r in horizon)
    estimate = result["estimate"]
    error = abs(estimate - actual)
    allowed = tolerance(facts["metric"])
    return dict(
        issue=facts["issue"],
        metric=facts["metric"],
        choice=result["answer"]["choice"],
        estimate=estimate,
        actual=actual,
        error=error,
        allowed=allowed,
        status="outside" if error > allowed + 1e-10 else "within",
        signed_residual=actual - estimate,
        receipt=digest(result),
        alternatives=facts["estimates"],
        targets=[r["issue"] for r in horizon],
    )


def payload(facts, previous, model, options):
    estimates = facts["estimates"]
    lines = []
    if previous:
        lines.extend(
            [
                "SETTLED PREVIOUS JUDGMENT (verified arithmetic)",
                f"prior_issue = {previous['issue']}",
                f"prior_status = {previous['status']}",
                f"Metric {previous['metric']}; method {previous['choice']}; forecast {previous['estimate']:.5f}; observed {previous['actual']:.5f}.",
                f"Absolute error {previous['error']:.5f}; tolerance {previous['allowed']:.5f}.",
                "Settled issues: " + ", ".join(previous["targets"]),
                "Earlier options and their absolute errors: "
                + ", ".join(
                    f"{key} {abs(value - previous['actual']):.5f}"
                    for key, value in previous["alternatives"].items()
                ),
            ]
        )
    else:
        lines += ["NO SETTLED RECORD PROVIDED", "prior_issue = none", "prior_status = no_record"]
    lines += [
        "CURRENT PHASE",
        f"Confirmation {facts['issue']}; metric {facts['metric']}.",
        "Forecast target: the mean of this metric over the next five draws.",
        "Recent observations (issue, mainline red maximum, mainline blue hit, ARK red cover, ARK blue rank):",
    ]
    lines.extend(
        f"{r['issue']} {r['max_red']} {r['blue_hit']} {r['ark']['red_top10']} {r['ark']['blue_position']}"
        for r in facts["recent"]
    )
    for label in ("analogue", "counterexample"):
        if facts[label]:
            lines.append(label + " " + canonical(facts[label]))
    lines.append("Current forecast options: " + ", ".join(f"{key} = {v:.5f}" for key, v in estimates.items()))
    fields = dict(
        prior_issue={"type": "string", "pattern": "^(none|[0-9]{7})$"},
        prior_status={"type": "string", "enum": ["within", "outside", "no_record"]},
        choice={"type": "string", "enum": sorted(estimates) + ["abstain"]},
        reason={"type": "string"},
    )
    return dict(
        model=model,
        think=False,
        stream=False,
        format=dict(type="object", properties=fields, required=list(fields), additionalProperties=False),
        options=options,
        messages=[
            dict(
                role="system",
                content="Read the previous settlement first. Copy prior_issue and prior_status from the card. Then choose one current forecast option, or abstain. Weigh the past error, whether the metric transfers, and current phase evidence. You may retain or change a method. Give one short reason. JSON only. /no_think",
            ),
            dict(role="user", content="\n".join(lines)),
        ],
    )


def identity(db):
    profile = db.rows("""SELECT p.config FROM qwen_selection_state s
        JOIN qwen_selection_profiles p ON p.id=s.profile_id""")[0]["config"]
    inventory = request_json("/api/tags", timeout=8)["models"]
    if not any(m["name"] == profile["model"] and m["digest"] == profile["model_digest"] for m in inventory):
        raise ValueError("Active local Qwen model digest changed")
    return (
        profile["model"],
        profile["model_digest"],
        dict(temperature=0, seed=1729, num_ctx=4096, num_predict=200, num_thread=inference_threads(db)),
    )


def perform(ledger, key, request, model_digest, guard, deadline=None):
    frozen = ledger.read(key + "-request")
    terminal = ledger.read(key)
    if frozen and (frozen["payload"] != request or frozen["model_digest"] != model_digest):
        raise ValueError("Frozen request identity changed")
    if terminal:
        if not frozen or terminal["request_digest"] != digest(frozen):
            raise ValueError("Missing or mismatched provider request")
        return terminal
    if frozen:
        return {"state": "INCOMPLETE_ATTEMPT", "request_digest": digest(frozen)}
    while True:
        if deadline and now() + timedelta(minutes=4) >= deadline:
            return {"state": "LATE"}
        try:
            guard(provider=True)
            break
        except RuntimeError as exc:
            if str(exc) != "Production planner is using inference":
                raise
            time.sleep(10)
    frozen = dict(payload=request, model_digest=model_digest, at=now().isoformat())
    ledger.put(key + "-request", frozen)
    result = dict(request_digest=digest(frozen))
    try:
        raw = request_json("/api/chat", request, timeout=210)
        result["provider"] = raw
        if raw.get("model") != request["model"] or raw.get("done_reason") != "stop" or not raw.get("done"):
            raise ValueError("Incomplete response")
        if deadline and now() >= deadline:
            raise ValueError("Late response")
        result.update(state="RETURNED", answer=json.loads(raw["message"]["content"]))
    except (DomainError, ValueError, KeyError, TypeError) as exc:
        result.update(state="INVALID", error=getattr(exc, "code", type(exc).__name__))
    result["finished"] = now().isoformat()
    ledger.put(key, result)
    return result


def judge(db, ledger, key, facts, previous, guard, identity_tuple, deadline=None):
    model, model_digest, options = identity_tuple
    raw = perform(ledger, key, payload(facts, previous, model, options), model_digest, guard, deadline)
    answer = raw.get("answer")
    result = dict(issue=facts["issue"], state=raw["state"], provider_receipt=digest(raw), estimate=None)
    if not isinstance(answer, dict):
        return result
    expected_issue = previous["issue"] if previous else "none"
    expected_status = previous["status"] if previous else "no_record"
    exact = answer.get("prior_issue") == expected_issue and answer.get("prior_status") == expected_status
    valid = (
        exact
        and answer.get("choice") in [*facts["estimates"], "abstain"]
        and isinstance(answer.get("reason"), str)
        and answer["reason"].strip()
    )
    result.update(
        answer=answer,
        correct_issue=answer.get("prior_issue") == expected_issue,
        correct_status=answer.get("prior_status") == expected_status,
        state="VALID" if valid else "INVALID",
    )
    if valid:
        result["estimate"] = facts["estimates"].get(answer["choice"])
    return result
