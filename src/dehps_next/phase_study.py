"""Chronological phase detection and scoring for the mainline shadow analyst."""

from collections import Counter
from math import ceil
from statistics import mean

METRICS = ("max_red", "blue_hit")
SHORT = 5
REFERENCE = 100


def levels(rows, end, metric):
    """Five current issues and 100 earlier rolling five-issue means, disjoint from current."""
    start = end - SHORT + 1
    history = rows[start - REFERENCE - SHORT + 1 : start]
    windows = sorted(mean(r[metric] for r in history[j : j + SHORT]) for j in range(REFERENCE))
    current = mean(r[metric] for r in rows[start : end + 1])
    low, high = (windows[ceil(p * REFERENCE) - 1] for p in (0.1, 0.9))
    direction = "high" if current > high else "low" if current < low else "inside"
    return dict(
        short=current,
        long=mean(r[metric] for r in history),
        low=low,
        high=high,
        direction=direction,
        history=[history[0]["issue"], history[-1]["issue"]],
    )


def stages(rows):
    previous = {}
    found = []
    for end in range(REFERENCE + 2 * SHORT - 2, len(rows)):
        signals = {}
        for metric in METRICS:
            value = levels(rows, end, metric)
            direction = value["direction"]
            last, count = previous.get(metric, ("inside", 0))
            count = count + 1 if last == direction else 1
            previous[metric] = direction, count
            if direction != "inside" and count == 2:
                signals[metric] = value
        if signals:
            found.append(
                dict(
                    index=end,
                    issue=rows[end]["issue"],
                    start=rows[end - 4]["issue"],
                    signals=signals,
                    metric=next(iter(signals)),
                )
            )
    return found


def brief(rows):
    return {key: round(mean(row[key] for row in rows), 4) for key in METRICS}


def context(rows, found, index):
    stage = found[index]
    end, metric = stage["index"], stage["metric"]
    last = rows[end - 4 : end + 1]
    candidates = []
    for i, old in enumerate(found[:index]):
        finish = old["index"] + SHORT
        # Both the full old phase and its outcome must already be known before this short window.
        if finish >= end - 4 or found[i + 1]["index"] >= end - 4 or metric not in old["signals"]:
            continue
        old_signal = old["signals"][metric]
        value = mean(r[metric] for r in rows[old["index"] + 1 : finish + 1])
        candidates.append(
            dict(
                issue=old["issue"],
                end=found[i + 1]["issue"],
                verified=rows[finish]["issue"],
                direction=old_signal["direction"],
                short=old_signal["short"],
                outcome=value,
            )
        )

    def distance(case):
        return abs(case["short"] - stage["signals"][metric]["short"])

    ordered = sorted(candidates, key=distance)
    same = next((s for s in ordered if s["direction"] == stage["signals"][metric]["direction"]), None)
    opposite = next((s for s in ordered if s["direction"] != stage["signals"][metric]["direction"]), None)
    signal = stage["signals"][metric]
    choices = {"long": signal["long"], "recent": signal["short"]}
    if same:
        choices["analogue"] = same["outcome"]
    if opposite:
        choices["counterexample"] = opposite["outcome"]
    return dict(
        issue=stage["issue"],
        metric=metric,
        trigger=stage["signals"],
        recent=last,
        analogue=same,
        counterexample=opposite,
        estimates=choices,
    )


def assemble(rows, found, receipts, *, forward=False):
    table, latest = [], {}
    for i, stage in enumerate(found):
        end, metric = stage["index"], stage["metric"]
        closed = i + 1 < len(found)
        boundary = found[i + 1]["index"] if closed else len(rows) - 1
        segment = rows[end - 4 : boundary + 1]
        targets = rows[end + 1 : end + 1 + SHORT]
        receipt = receipts.get(stage["issue"], {})
        estimate = receipt.get("estimate")
        entry = dict(
            **stage,
            end=rows[boundary]["issue"],
            closed=closed,
            overlap=[r["issue"] for r in rows[end - 4 : end + 1]],
            n=len(segment),
            observed=brief(segment),
            red5=sum(r["max_red"] >= 5 for r in segment),
            status=receipt.get("status", "NO_JUDGMENT"),
            choice=receipt.get("choice"),
            estimate=estimate,
            horizon=[r["issue"] for r in targets],
            actual=mean(r[metric] for r in targets) if len(targets) == SHORT else None,
        )
        table.append(entry)
        # Use only the latest applicable phase per target issue, including an abstention.
        for r in targets:
            if forward and r["issue"] in latest and not receipt.get("request_digest"):
                continue
            latest[r["issue"]] = (r[metric], stage, receipt)
    counts = {"long": Counter(), "recent": Counter()}
    for actual, stage, receipt in latest.values():
        for base in counts:
            counter = counts[base]
            if receipt.get("estimate") is None:
                counter[receipt.get("status", "NO_JUDGMENT")] += 1
            else:
                signal = stage["signals"][stage["metric"]]
                delta = abs(receipt["estimate"] - actual) - abs(
                    signal["short" if base == "recent" else "long"] - actual
                )
                counter["win" if delta < -1e-10 else "loss" if delta > 1e-10 else "tie"] += 1
    return dict(
        issues=len(rows),
        first=rows[0]["issue"],
        last=rows[-1]["issue"],
        warmup_issues=min(len(rows), REFERENCE + 2 * SHORT - 1),
        stages=table,
        unique_target_issues=len(latest),
        comparisons=counts,
        initial_segment=dict(
            start=rows[0]["issue"],
            end=found[0]["issue"] if found else rows[-1]["issue"],
            observed=brief(rows[: found[0]["index"] + 1] if found else rows),
            closed=bool(found),
        ),
    )
