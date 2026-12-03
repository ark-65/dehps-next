"""Run the isolated phase analyst against Next PostgreSQL and its local Qwen provider."""

import argparse
import fcntl
import json
import os
import tempfile
import time
from datetime import timedelta
from pathlib import Path
from statistics import mean

from . import phase_sources as sources
from . import phase_study as study
from .calendar import CALENDAR, ZONE, next_target
from .config import Settings
from .db import Database
from .errors import DomainError
from .domain import canonical, digest, now
from .research_agent import inference_threads, request_json
from .resources import Resources
from .training_window import status

VERSION = "mainline-phase-v3"


class Ledger:
    """Publish exact immutable JSON by atomic link under the single study writer lock."""

    def __init__(self, path):
        self.path = path
        path.mkdir(mode=0o700, parents=True, exist_ok=True)

    def read(self, key):
        path = self.path / (key + ".json")
        return json.loads(path.read_text()) if path.exists() else None

    def put(self, key, obj):
        raw = (canonical(obj) + "\n").encode()
        if len(raw) > 8 * 1024 * 1024:
            raise ValueError("Phase receipt exceeded size budget")
        path = self.path / (key + ".json")
        if path.exists():
            if path.read_bytes() != raw:
                raise ValueError("Immutable phase receipt mismatch: " + key)
            return
        with tempfile.NamedTemporaryFile(dir=self.path) as tmp:
            tmp.write(raw)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.link(tmp.name, path)


class Guard:
    def __init__(self, db):
        self.db, self.resources, self.last = db, Resources(db), 0

    def __call__(self, *, provider=False):
        if not provider and time.monotonic() - self.last < 4:
            return
        with self.db.pool.connection() as c:
            window = status(c)
        reason = self.resources.pressure()
        if window["paused"] or reason:
            raise RuntimeError("Admission deferred: " + str(reason or window["reason"]))
        local = now().astimezone(ZONE)
        if (
            provider
            and local.weekday() in CALENDAR["weekdays"]
            and local.hour < 17
            and (local + timedelta(minutes=5)).hour >= 17
        ):
            raise RuntimeError("Admission deferred before draw preparation")
        if provider and self.db.rows(
            "SELECT 1 FROM research_model_calls m JOIN jobs j ON j.token=m.attempt_id WHERE m.state='RESERVED' AND j.state='RUNNING' LIMIT 1"
        ):
            raise RuntimeError("Production planner is using inference")
        self.last = time.monotonic()


def analyst(db, ledger, facts, feedback, guard, deadline=None):
    key = "call-" + facts["issue"]
    saved = ledger.read(key)
    if saved:
        if digest(ledger.read(key + "-request")) != saved["request_digest"]:
            raise ValueError("Receipt does not match its frozen provider request")
        return saved
    if ledger.read(key + "-request"):
        # An ambiguous provider attempt must never be silently resampled.
        return {"status": "INCOMPLETE_ATTEMPT", "issue": facts["issue"]}
    guard(provider=True)
    inventory = request_json("/api/tags", timeout=8)
    profile = db.rows("""SELECT p.config FROM qwen_selection_state s
        JOIN qwen_selection_profiles p ON p.id=s.profile_id""")[0]["config"]
    model = profile["model"]
    if not any(m["name"] == model and m["digest"] == profile["model_digest"] for m in inventory["models"]):
        raise ValueError("Active provider digest mismatch")
    evidence = {r["issue"]: {k: r[k] for k in ("max_red", "blue_hit", "ark")} for r in facts["recent"]}
    for label in ("analogue", "counterexample"):
        if facts[label]:
            evidence[facts[label]["issue"]] = facts[label]
    feedback_id = feedback["issue"] if feedback else "none"
    choices = list(facts["estimates"]) + ["abstain"]
    fields = {
        "choice": {"enum": choices},
        "citation": {"enum": list(evidence)},
        "feedback_seen": {"enum": list(dict.fromkeys([feedback_id, "none"]))},
        "reason": {"type": "string"},
    }
    schema = dict(type="object", properties=fields, required=list(fields), additionalProperties=False)
    content = dict(
        issue=facts["issue"],
        metric=facts["metric"],
        trigger=facts["trigger"],
        evidence=evidence,
        analogue=facts["analogue"],
        counterexample=facts["counterexample"],
        estimates=facts["estimates"],
        previous_settled_judgment=feedback,
        feedback_id=feedback_id,
    )
    prompt = (
        "Analyze this phase of mainline performance. Pick one estimate of the next five-issue mean "
        "or abstain. Compare analogous and contrary evidence, including ARK rank clues if informative. "
        "Give one short qualitative reason, avoid numerical claims in the reason. Cite a supplied issue. "
        "The falsification threshold for absolute mean error is 0.4 red or 0.2 blue. "
        "Acknowledge the previous settled judgment ID. JSON only. /no_think"
    )
    payload = dict(
        model=model,
        think=False,
        stream=False,
        format=schema,
        options=dict(
            temperature=0, seed=1729, num_ctx=4096, num_predict=240, num_thread=inference_threads(db)
        ),
        messages=[dict(role="system", content=prompt), dict(role="user", content=canonical(content))],
    )
    if deadline and now() + timedelta(minutes=4) >= deadline:
        return {"status": "LATE", "issue": facts["issue"]}
    request = dict(
        at=now().isoformat(),
        deadline=deadline.isoformat() if deadline else None,
        model_digest=profile["model_digest"],
        payload=payload,
    )
    ledger.put(key + "-request", request)
    result = dict(issue=facts["issue"], request_digest=digest(request), feedback_sent=feedback_id)
    try:
        reply = request_json("/api/chat", payload, timeout=210)
        result["provider"] = reply
        answer = json.loads(reply["message"]["content"])
        if (
            not reply.get("done")
            or reply.get("done_reason") != "stop"
            or reply.get("model") != model
            or set(answer) != set(fields)
            or answer["choice"] not in choices
            or answer["citation"] not in evidence
            or answer["feedback_seen"] != feedback_id
            or not isinstance(answer["reason"], str)
            or not answer["reason"].strip()
        ):
            raise ValueError("Invalid analyst evidence or incomplete response")
        if deadline and now() >= deadline:
            raise ValueError("Forward decision arrived after draw")
        choice = answer["choice"]
        result.update(
            status="ABSTAIN" if choice == "abstain" else "JUDGED",
            choice=choice,
            estimate=facts["estimates"].get(choice),
            answer=answer,
        )
    except (KeyError, TypeError, ValueError, RuntimeError, DomainError) as exc:
        result.update(status="INVALID", error=type(exc).__name__)
    result["finished"] = now().isoformat()
    ledger.put(key, result)
    print(f"{key} {result['status']}", flush=True)
    return result


def analyze(db, ledger, rows, guard, latest=None, forward=False):
    found = study.stages(rows)
    receipts, settled = {}, []
    for i, stage in enumerate(found):
        end, issue, metric = stage["index"], stage["issue"], stage["metric"]
        result = ledger.read("call-" + issue)
        if not result and (not forward or issue == latest):
            feedback = next((v for finish, v in reversed(settled) if finish <= end), None)
            deadline = None
            if forward:
                current = db.rows("SELECT issue, draw_at FROM effective_draws ORDER BY draw_at DESC LIMIT 1")[
                    0
                ]
                if current["issue"] != issue:
                    continue
                target = next_target(current)
                deadline = target["draw_time"]
                if now() >= deadline:
                    continue
            result = analyst(db, ledger, study.context(rows, found, i), feedback, guard, deadline)
        if not result:
            continue
        receipts[issue] = result
        future = rows[end + 1 : end + 1 + study.SHORT]
        if result.get("estimate") is not None and len(future) == study.SHORT:
            actual = mean(r[metric] for r in future)
            tolerance = 0.4 if metric == "max_red" else 0.2
            settlement = dict(
                issue=issue,
                metric=metric,
                judgment=result["answer"],
                estimate=result["estimate"],
                receipt=digest(result),
                targets=[r["issue"] for r in future],
                actual=actual,
                falsified=abs(actual - result["estimate"]) > tolerance + 1e-10,
            )
            ledger.put("settled-" + issue, settlement)
            settled.append((end + study.SHORT, settlement))
    return study.assemble(rows, found, receipts, forward=forward)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("freeze", "replay", "forward"))
    parser.add_argument("--parent-version", help="Pin a specific retained mainline parent for replay")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    root = Ledger(args.out)
    db = Database(Settings.from_env())
    try:
        with (args.out / "writer.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            pinned = root.read("contract")
            if args.mode == "freeze":
                if not pinned:
                    files = [Path(__file__), Path(study.__file__), Path(sources.__file__)]
                    root.put(
                        "contract",
                        dict(
                            version=VERSION,
                            parent=sources.parent(db, args.parent_version),
                            code={p.name: digest(p.read_text()) for p in files},
                            origins=sources.ORIGINS,
                            ark=[324, 76, 324],
                            horizon=5,
                            previous_windows=100,
                            quantile="nearest-rank",
                            consecutive=2,
                            red_tolerance=0.4,
                            blue_tolerance=0.2,
                        ),
                    )
                return
            if not pinned or any(
                digest(Path(__file__).with_name(k).read_text()) != v for k, v in pinned["code"].items()
            ):
                raise ValueError("Freeze the exact implementation and parent first")
            guard = Guard(db)
            guard()
            if args.mode == "replay":
                ledger = Ledger(root.path / "replay")
                rows = sources.replay(db, pinned["parent"], ledger, guard)
                result = analyze(db, ledger, rows, guard)
                ledger.put("result", dict(scope="DEVELOPMENT_FIXED_PARENT_REPLAY", **result))
            else:
                series, gaps, latest = sources.forward(db)
                results = []
                for contract, rows in series:
                    ledger = Ledger(root.path / "forward" / (contract + "-" + rows[0]["issue"]))
                    results.append(dict(contract=contract, **analyze(db, ledger, rows, guard, latest, True)))
                result = dict(scope="PRE_DRAW_SEALS", latest=latest, missing=gaps, series=results)
                root.put("forward-" + digest(result), result)
            print(canonical({k: v for k, v in result.items() if k not in ("stages", "series")}), flush=True)
    finally:
        db.close()


if __name__ == "__main__":
    main()
