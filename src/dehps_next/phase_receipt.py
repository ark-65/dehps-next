"""Represent absence and presence of feedback as exclusive, independently selectable values."""

from pathlib import Path

from . import phase_calibration as calibration
from . import phase_feedback_reader as reader
from .domain import digest


def profile(model):
    value = calibration.profile(model)
    return {**value, "code": {**value["code"], Path(__file__).name: digest(Path(__file__).read_text())}}


def request(facts, previous, model):
    prompt = calibration.request(facts, previous, model)
    # Both arms admit either branch; no schema field contains the expected source ID.
    prior = {
        "oneOf": [
            {"type": "null"},
            {
                "type": "object",
                "properties": {
                    "issue": {"type": "string", "pattern": "^[0-9]{7}$"},
                    "status": {"type": "string", "enum": ["within", "outside"]},
                },
                "required": ["issue", "status"],
                "additionalProperties": False,
            },
        ]
    }
    fields = {
        "a_previous": prior,
        "b_option": prompt["format"]["properties"]["option"],
        "c_basis": {
            "type": "string",
            "enum": [
                "current_phase",
                "earlier_case",
                "prior_underestimate",
                "prior_overestimate",
                "prior_exact",
                "insufficient_evidence",
            ],
        },
        "d_interpretation": {"type": "string"},
    }
    prompt["format"] = {
        "type": "object",
        "properties": fields,
        "required": list(fields),
        "additionalProperties": False,
    }
    prompt["messages"][0]["content"] = (
        "First report the verified previous receipt in a_previous. When the card says no record, "
        "use JSON null. When a record exists, copy its issue and within/outside status into the object. "
        "The current issue can never be the previous receipt. Then choose a current option independently. "
        "A previous bias may or may not transfer to the current phase. Keeping the original estimate, "
        "adjusting it, or abstaining are all allowed. Select a factual basis and briefly explain why it "
        "transfers or does not transfer. No invented scores. JSON only. /no_think"
    )
    return prompt


def judgment(ledger, key, facts, previous, guard, model, deadline=None):
    raw = reader.perform(ledger, key, request(facts, previous, model), model[1], guard, deadline)
    result = dict(issue=facts["issue"], state=raw["state"], estimate=None, provider_receipt=digest(raw))
    answer = raw.get("answer")
    if not isinstance(answer, dict):
        return result
    expected = {"issue": previous["issue"], "status": previous["status"]} if previous else None
    bases = {"current_phase", "insufficient_evidence"}
    if facts["analogue"] or facts["counterexample"]:
        bases.add("earlier_case")
    if previous:
        error = previous["signed_residual"]
        bases.add(
            "prior_underestimate"
            if error > 1e-10
            else "prior_overestimate"
            if error < -1e-10
            else "prior_exact"
        )
    options = calibration.menu(facts)
    ack = "a_previous" in answer and answer["a_previous"] == expected
    valid = (
        ack
        and answer.get("c_basis") in bases
        and answer.get("b_option") in [*options, "abstain"]
        and isinstance(answer.get("d_interpretation"), str)
        and bool(answer["d_interpretation"].strip())
    )
    result.update(
        state="VALID" if valid else "INVALID",
        acknowledged=ack,
        read=answer.get("a_previous"),
        basis=answer.get("c_basis"),
        reason=answer.get("d_interpretation"),
    )
    if valid and answer["b_option"] != "abstain":
        method, value = options[answer["b_option"]]
        result.update(estimate=value, answer=dict(choice=method))
    return result
