"""Frozen mainline replay and effective pre-draw mainline observations."""

import hashlib
import json
from itertools import groupby

from .ark import ark
from .compound_output import CONTRACT, LEGACY, make
from .domain import digest, timestamp
from .scores import decode

ORIGINS = 300


def load_artifact(root, ref):
    path = (root / ref["path"]).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError("Artifact path outside owned application")
    data = path.read_bytes()
    if len(data) != ref["bytes"] or hashlib.sha256(data).hexdigest() != ref["sha256"]:
        raise ValueError("Frozen parent artifact mismatch")
    return data


def parent(db, version=None):
    row = db.rows(
        """SELECT v.id, v.snapshot FROM retained_parent_versions v
        WHERE v.program_id='autonomous-v2' AND v.id=coalesce(%s,(SELECT version_id FROM retained_parent_heads
        WHERE program_id='autonomous-v2'))""",
        (version,),
    )[0]
    s = row["snapshot"]
    if s["evaluation"]["business"].get("output_contract") != CONTRACT:
        raise ValueError("This replay requires the seven-red retained parent")
    return dict(
        version=row["id"],
        recipe=s["spec"],
        seed=s["protocol"]["seed"],
        numeric=s["config"]["numeric_digest"],
        threads=s["config"]["numeric_threads"],
        dataset=s["dataset_artifact"],
        scores=s["evaluation"]["scores"],
        through=s["through_issue"],
    )


def ark_facts(draws, count):
    steps = ark(draws, x=324, y=76, y2=324, z=count, as_of=draws[-1]["available_at"])["steps"]
    facts = {}
    for row, step in zip(draws[-count:], steps, strict=True):
        ranks = {}
        for color in ("red", "blue"):
            board = step["y2_frequency"][color]
            ordered = [board[k - 1]["number"] for k in step[color + "_rank_order"]]
            balls = row[color] if color == "red" else [row[color]]
            ranks[color] = sorted(ordered.index(b) + 1 for b in balls)
        facts[row["issue"]] = dict(
            red_positions=ranks["red"],
            red_top10=step["red_hits"],
            blue_position=ranks["blue"][0],
            blue_top1=int(step["blue_hit"]),
            red_offsets=[max(0, v - 10) for v in ranks["red"]],
            blue_offset=max(0, ranks["blue"][0] - 3),
        )
    return facts


def replay(db, pinned, ledger, guard):
    import torch
    from .model import vectors
    from .research_compute import fit_prior

    from .release import numeric_identity

    if numeric_identity() != pinned["numeric"]:
        raise ValueError("Historical parent numerical implementation mismatch")
    root = db.settings.runtime
    rows = json.loads(load_artifact(root, pinned["dataset"]))["rows"]
    if rows[-1]["issue"] != pinned["through"] or len(rows) < ORIGINS + 500:
        raise ValueError("Incomplete parent history")
    archived = {r["origin"]: r for r in decode(load_artifact(root, pinned["scores"]))["rows"]}
    clues = ark_facts(rows, ORIGINS)
    matrix = vectors(rows)
    torch.set_num_threads(pinned["threads"])
    series = []
    for origin in range(len(rows) - ORIGINS, len(rows)):
        actual, prior = rows[origin], rows[origin - 1]
        issue = actual["issue"]
        key = "origin-" + issue
        saved = ledger.read(key)
        if saved:
            series.append(saved)
            continue
        guard()
        if max(timestamp(r["available_at"]) for r in rows[:origin]) >= timestamp(actual["draw_at"]):
            raise ValueError("Target was available inside training prefix")
        if origin in archived:
            score = archived[origin]
            if (score["issue"], score["training_through"], score["parameter_updated"]) != (
                issue,
                prior["issue"],
                True,
            ):
                raise ValueError("Cached score provenance mismatch")
            red, blue = score["red_probabilities"], score["blue_probabilities"]
            fit = dict(source="cached", score_digest=digest(score))
        else:
            red, blue, trained = fit_prior(matrix[:origin], pinned["recipe"], pinned["seed"] + origin, guard)
            if trained["gradient_steps"] <= 0 or trained["initial_weight_digest"] == trained["weight_digest"]:
                raise ValueError("No actual parameter update")
            fit = dict(
                source="fresh",
                steps=trained["gradient_steps"],
                before=trained["initial_weight_digest"],
                after=trained["weight_digest"],
            )
        output = make(red, blue)
        record = dict(
            issue=issue,
            max_red=max(len(set(t).intersection(actual["red"])) for t in output["tickets"]),
            blue_hit=int(actual["blue"] in output["blues"]),
            ark=clues[issue],
            through=prior["issue"],
            output_digest=output["digest"],
            fit=fit,
        )
        ledger.put(key, record)
        series.append(record)
    return series


def forward(db):
    """Require an actual pre-draw seal and official result. Every uncovered issue breaks continuity."""
    draws = db.rows("""SELECT issue,red,blue,draw_at,available_at FROM effective_draws ORDER BY draw_at""")
    seals = db.rows("""SELECT d.issue, s.created_at AS sealed, s.payload, s.version_id AS reference
        FROM parent_fallback_seals s JOIN effective_draws d USING(issue)
        JOIN targets t ON t.issue=d.issue JOIN official_publications p ON p.issue=d.issue AND p.source_id=d.source_id
        WHERE s.created_at<t.draw_at AND p.first_verified_at>=t.draw_at
        UNION ALL SELECT d.issue, pr.sealed_at, pr.payload, pr.payload_digest
        FROM effective_forecast_selections s JOIN predictions pr USING(issue,cycle_id)
        JOIN effective_draws d USING(issue) JOIN targets t ON t.issue=d.issue JOIN official_publications p ON p.issue=d.issue AND p.source_id=d.source_id
        WHERE pr.sealed_at<t.draw_at AND s.created_at<t.draw_at AND p.first_verified_at>=t.draw_at
          AND starts_with(s.state,'SEALED')""")
    if len({s["issue"] for s in seals}) != len(seals):
        raise ValueError("Ambiguous mainline reference for a sealed issue")
    by_issue = {s["issue"]: s for s in seals}
    first = db.rows("SELECT min(issue) AS issue FROM targets WHERE draw_at<=now()")[0]["issue"]
    if not first or not draws or draws[-1]["issue"] < first:
        return [], [], None
    start = next(i for i, r in enumerate(draws) if r["issue"] >= first)
    clues = ark_facts(draws, len(draws) - start)
    observations, missing = [], []
    for row in draws[start:]:
        issue = row["issue"]
        if issue not in by_issue:
            missing.append(issue)
            observations.append((None, None))
            continue
        s = by_issue[issue]
        data = s["payload"]
        compound = data.get("compound_output")
        if compound:
            from .compound_output import validate

            validate(compound)
        groups = compound["tickets"] if compound else (data.get("tickets") or data["red_top100"])
        blues = compound["blues"] if compound else [data["blue"] if "blue" in data else data["blue_top1"]]
        contract = CONTRACT if compound else LEGACY
        observations.append(
            (
                contract,
                dict(
                    issue=issue,
                    ark=clues[issue],
                    reference=s["reference"],
                    max_red=max(len(set(t).intersection(row["red"])) for t in groups),
                    blue_hit=int(row["blue"] in blues),
                    sealed=s["sealed"].isoformat(),
                ),
            )
        )
    series = [
        (contract, [r for _, r in group])
        for contract, group in groupby(observations, key=lambda r: r[0])
        if contract
    ]
    return series, missing, draws[-1]["issue"]
