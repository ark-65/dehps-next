"""Verify delivery in the immediately following request and probe any missing acknowledgement."""

import argparse
import fcntl
import json
from pathlib import Path

from .config import Settings
from .db import Database
from .domain import canonical, digest, now
from .phase_shadow import Guard, Ledger
from .research_agent import request_json


def verify(db, ledger, source, following, guard):
    settled = ledger.read("settled-" + source)
    req = ledger.read("call-" + following + "-request")
    answer = ledger.read("call-" + following)
    content = json.loads(req["payload"]["messages"][1]["content"])
    if (
        content["previous_settled_judgment"] != settled
        or content["feedback_id"] != source
        or answer["request_digest"] != digest(req)
    ):
        raise ValueError("Feedback does not match the frozen request and settlement")
    audit = Ledger(ledger.path / "feedback")
    key = source + "-to-" + following
    if audit.read(key):
        return
    if answer.get("answer", {}).get("feedback_seen") == source:
        audit.put(
            key,
            dict(
                next_request=following,
                source=source,
                directly_acknowledged=True,
                request_digest=digest(req),
                next_response_digest=digest(answer),
            ),
        )
        return
    if audit.read(key + "-request"):
        return
    guard(provider=True)
    model = req["payload"]["model"]
    if not any(
        v["name"] == model and v["digest"] == req["model_digest"]
        for v in request_json("/api/tags", timeout=8)["models"]
    ):
        raise ValueError("Feedback probe model changed")
    # An independent reading of the delivered record. Do not show the expected verdict.
    # Include the later decision's ID as a plausible alternative to the original ID.
    facts = dict(
        current_review=following,
        prior_judgment=source,
        metric=settled["metric"],
        forecast_mean=settled["estimate"],
        five_observed_issues=settled["targets"],
        observed_mean=settled["actual"],
        tolerance=0.4 if settled["metric"] == "max_red" else 0.2,
    )
    fields = {
        "judgment_issue": {"type": "string", "enum": sorted([source, following]) + ["unknown"]},
        "outcome": {"type": "string", "enum": ["within_tolerance", "outside_tolerance", "unknown"]},
    }
    payload = dict(
        model=model,
        think=False,
        stream=False,
        format=dict(type="object", properties=fields, required=list(fields), additionalProperties=False),
        options={**req["payload"]["options"], "num_predict": 96},
        messages=[
            dict(
                role="system",
                content="Review a settled hypothesis. Identify the prior judgment issue and decide if absolute forecast error is within tolerance. Use unknown if evidence is missing. JSON only. /no_think",
            ),
            dict(role="user", content=canonical(facts)),
        ],
    )
    audit.put(
        key + "-request",
        dict(
            at=now().isoformat(),
            payload=payload,
            model_digest=req["model_digest"],
            next_request_digest=digest(req),
            settlement_digest=digest(settled),
            probe_code=digest(Path(__file__).read_text()),
        ),
    )
    raw = request_json("/api/chat", payload, timeout=210)
    try:
        reply = json.loads(raw["message"]["content"])
    except (KeyError, TypeError, ValueError):
        reply = {}
    expected = "outside_tolerance" if settled["falsified"] else "within_tolerance"
    passed = (
        raw.get("done_reason") == "stop"
        and raw.get("model") == model
        and reply == {"judgment_issue": source, "outcome": expected}
    )
    audit.put(
        key,
        dict(
            original_acknowledgement=False,
            next_request=following,
            source=source,
            next_request_digest=digest(req),
            probe_verified=passed,
            provider=raw,
            expected=expected,
            at=now().isoformat(),
        ),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scope", choices=("replay", "forward"))
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    db = Database(Settings.from_env())
    try:
        with (args.out / "writer.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            folders = (
                [args.out / "replay"] if args.scope == "replay" else sorted((args.out / "forward").glob("*"))
            )
            for folder in folders:
                ledger = Ledger(folder)
                seen = set()
                for p in sorted(folder.glob("call-*-request.json")):
                    issue = p.name.split("-")[1]
                    req = ledger.read("call-" + issue + "-request")
                    content = json.loads(req["payload"]["messages"][1]["content"])
                    source = content["feedback_id"]
                    if source != "none" and source not in seen and ledger.read("call-" + issue):
                        verify(db, ledger, source, issue, Guard(db))
                        seen.add(source)
    finally:
        db.close()


if __name__ == "__main__":
    main()
