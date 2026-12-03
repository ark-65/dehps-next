"""Build a new, disjoint development series under the original frozen parent."""

from pathlib import Path

from . import phase_sources as sources
from .compound_output import make
from .domain import digest, timestamp
from .phase_shadow import Ledger

SIZE, OFFSET, LIMIT = 420, 300, 6


def prepare(db, root, guard, *, size=SIZE, offset=OFFSET, transfer=False):
    import json
    import torch
    from .model import vectors
    from .release import numeric_identity
    from .research_compute import fit_prior

    prior = Ledger(Path("/prior")).read("contract")
    pinned = sources.parent(db, prior["parent"]["version"])
    if pinned != prior["parent"] or numeric_identity() != pinned["numeric"]:
        raise ValueError("Parent or numerical implementation differs from the frozen v3 replay")
    rows = json.loads(sources.load_artifact(db.settings.runtime, pinned["dataset"]))["rows"]
    end = len(rows) - offset
    start = end - size
    root.put(
        "origin-contract",
        dict(
            parent=pinned,
            prior_contract=digest(prior),
            first=rows[start]["issue"],
            last=rows[end - 1]["issue"],
            size=size,
            offset=offset,
            old_first=rows[end]["issue"],
            selection=(
                "all chronological confirmations with a complete five-issue horizon"
                if transfer
                else "first six chronological confirmations with a complete five-issue horizon"
            ),
            comparison="paired blind and real feedback; same model seed options and choices; alternating order",
            mechanism_gate="all paired calls valid; at least three scored real feedback pairs and one same-metric residual-aligned change"
            if transfer
            else "all performed pairs factually valid, at least one comparable same-metric changed estimate in direction of prior residual; report paired errors independently",
        ),
    )
    ledger = Ledger(root.path / "origins")
    prefix = rows[:end]
    times = [timestamp(row["available_at"]) for row in prefix]
    latest = max(times[:start])
    matrix = vectors(prefix)
    clues = sources.ark_facts(prefix, size)
    torch.set_num_threads(pinned["threads"])
    for i in range(start, end):
        r = rows[i]
        if latest >= timestamp(r["draw_at"]):
            raise ValueError("Unavailable prior label at " + r["issue"])
        latest = max(latest, times[i])
        if ledger.read(r["issue"]):
            continue
        guard()
        red, blue, fit = fit_prior(matrix[:i], pinned["recipe"], pinned["seed"] + i, guard)
        if fit["gradient_steps"] <= 0 or fit["weight_digest"] == fit["initial_weight_digest"]:
            raise ValueError("Missing parameter update")
        out = make(red, blue)
        ledger.put(
            r["issue"],
            dict(
                issue=r["issue"],
                through=rows[i - 1]["issue"],
                max_red=max(len(set(g).intersection(r["red"])) for g in out["tickets"]),
                blue_hit=int(r["blue"] in out["blues"]),
                ark=clues[r["issue"]],
                output_digest=out["digest"],
                gradient_steps=fit["gradient_steps"],
                weight_digest=fit["weight_digest"],
            ),
        )
    print("NEW_ORIGINS_READY", size, flush=True)
