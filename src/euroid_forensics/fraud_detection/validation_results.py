"""Strict read-only import of aggregate research reports."""

import json
import math
from pathlib import Path

MAX_REPORT_BYTES = 256_000
SCOPE = "FantasyID research only"
METHODS = ("ELA", "Noise", "Copy-move", "Resampling", "Combined")
INVALID = "Invalid or unsupported aggregate research report."


def require(condition):
    if not condition:
        raise ValueError(INVALID)


def count(value):
    require(type(value) is int and 0 <= value <= 200)
    return value


def fraction(value):
    require(type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 1)
    return float(value)


def error_cell(value, total):
    require(isinstance(value, dict))
    n, errors = count(value.get("total")), count(value.get("errors"))
    require(n == total and n > 0 and errors <= n)
    rate = fraction(value.get("rate"))
    require(abs(rate - errors / n) < 1e-7)
    interval = value.get("wilson_95")
    require(isinstance(interval, list) and len(interval) == 2)
    lo, hi = map(fraction, interval)
    require(lo <= rate + 1e-7 and rate <= hi + 1e-7)
    return f"{errors}/{n} ({rate:.1%})\n95% CI {lo:.1%} - {hi:.1%}"


def metric_cells(metric, totals=None):
    require(isinstance(metric, dict))
    auc = fraction(metric.get("roc_auc"))
    accuracy = fraction(metric.get("balanced_accuracy"))
    if totals is None:
        return f"{auc:.3f}", f"{accuracy:.1%}", "Not recorded", "Not recorded"
    false = error_cell(metric.get("false_alert"), totals[0])
    missed = error_cell(metric.get("missed_alteration"), totals[1])
    expected = 1 - (metric["false_alert"]["rate"] + metric["missed_alteration"]["rate"]) / 2
    require(abs(accuracy - expected) < 1e-7)
    return f"{auc:.3f}", f"{accuracy:.1%}", false, missed


COVERAGE_ENGINES = ("DiffNet", "TruFor")
COVERAGE_STATUSES = ("valid", "missing", "invalid", "unscored")
COVERAGE_CLASSES = ("unaltered", "altered")


def _coverage_counts(part, total_key, *, allow_empty):
    require(isinstance(part, dict))
    n, paired = count(part.get(total_key)), count(part.get("paired"))
    require(paired <= n and (n > 0 or allow_empty))
    engines = part.get("engines")
    require(isinstance(engines, dict) and set(engines) == set(COVERAGE_ENGINES))
    for engine in COVERAGE_ENGINES:
        record = engines[engine]
        require(isinstance(record, dict) and set(record) == set(COVERAGE_STATUSES))
        require(sum(count(v) for v in record.values()) == n and paired <= record["valid"])
    require(paired >= max(0, sum(engines[e]["valid"] for e in COVERAGE_ENGINES) - n))
    return n, paired, engines


def _coverage_rows(display, n, engines):
    return [
        (display, e, str(n), *(str(engines[e][s]) for s in COVERAGE_STATUSES))
        for e in COVERAGE_ENGINES
    ]


def parse_joint_coverage(report):
    version = report.get("analysis_version")
    require(type(version) is int and version in (1, 2, 3))
    parts = report.get("partitions")
    names = ("train", "validation", "retained", "excluded")
    if version >= 2:
        names += ("unused_development", "unused_retained")
    require(isinstance(parts, dict) and set(parts) == set(names))
    coverage, rows = [], []
    ready = True
    cohort_n = cohort_paired = all_n = all_paired = 0
    for name in names:
        part = parts[name]
        total_key = "selected" if version == 3 else "attempted"
        n, paired, engines = _coverage_counts(
            part, total_key, allow_empty=name.startswith("unused_")
        )
        display = name.replace("_", " ").title()
        rows.extend(_coverage_rows(display if version == 3 else name.title(), n, engines))
        line = f"{display}: {paired}/{n} paired AI results."
        if version == 3:
            classes = part.get("classes")
            require(isinstance(classes, dict) and set(classes) == set(COVERAGE_CLASSES))
            class_counts = [
                _coverage_counts(classes[label], "selected", allow_empty=True)
                for label in COVERAGE_CLASSES
            ]
            require(
                sum(c[0] for c in class_counts) == n and sum(c[1] for c in class_counts) == paired
            )
            require(
                all(
                    sum(c[2][e][s] for c in class_counts) == engines[e][s]
                    for e in COVERAGE_ENGINES
                    for s in COVERAGE_STATUSES
                )
            )
            for label, (class_n, _, class_engines) in zip(
                COVERAGE_CLASSES, class_counts, strict=True
            ):
                rows.extend(_coverage_rows(f"{display} / {label}", class_n, class_engines))
            if n:
                line += (
                    " By class: "
                    + ", ".join(
                        f"{label} {class_paired}/{class_n}"
                        for label, (class_n, class_paired, _) in zip(
                            COVERAGE_CLASSES, class_counts, strict=True
                        )
                    )
                    + " paired."
                )
        coverage.append(line)
        all_n += n
        all_paired += paired
        if name in ("train", "validation", "retained"):
            cohort_n += n
            cohort_paired += paired
            ready = ready and paired == n
    require(all_n <= 200)
    coverage.insert(
        0,
        f"Research cohort: {cohort_paired}/{cohort_n} paired; {cohort_n - cohort_paired} unresolved.",
    )
    scope_label = "Full manifest" if version >= 2 else "Audited partitions (legacy report)"
    coverage.insert(1, f"{scope_label}: {all_paired}/{all_n} paired.")
    require(report.get("ai_cache_complete") is ready)
    return {
        "note": "FantasyID research only | AI cache coverage. "
        + (
            "AI cache complete; joint evaluation not yet performed."
            if ready
            else "Incomplete AI cache; joint evaluation blocked."
        )
        + (" Class breakdown not recorded in this report." if version < 3 else ""),
        "coverage": coverage,
        "rows": rows,
        "headers": [
            "Partition / class" if version == 3 else "Partition",
            "Engine",
            "Selected" if version == 3 else "Samples",
            "Valid",
            "Missing",
            "Invalid",
            "Unscored",
        ],
        "limitation": "Cache coverage only; not accuracy. Classical coverage not evaluated. Retained samples previously inspected; new independent test needed.",
    }


def parse_report(report):
    require(isinstance(report, dict) and report.get("scope") == SCOPE)
    if report.get("kind") == "joint_cache_coverage":
        return parse_joint_coverage(report)
    version = count(report.get("analysis_version"))
    require(version > 0)
    parts = report.get("partitions")
    require(isinstance(parts, list) and 1 <= len(parts) <= 2)
    three_way = "excluded_prior_test" in report
    rows = []
    coverage = []
    formats = set()
    for part in parts:
        require(isinstance(part, dict))
        fmt = part.get("format")
        require(fmt in ("JPEG", "PNG") and fmt not in formats)
        formats.add(fmt)
        if three_way:
            attempted, complete, classes = (
                part.get(k) for k in ("attempted", "complete", "class_counts")
            )
            require(
                all(isinstance(v, list) and len(v) == 3 for v in (attempted, complete, classes))
            )
            attempted, complete = list(map(count, attempted)), list(map(count, complete))
            require(all(c <= a for c, a in zip(complete, attempted, strict=True)))
            for c, labels in zip(complete, classes, strict=True):
                require(
                    isinstance(labels, dict)
                    and count(labels.get("unaltered")) + count(labels.get("altered")) == c
                )
            totals = (classes[-1]["unaltered"], classes[-1]["altered"])
        else:
            attempted = [count(part.get(k)) for k in ("development_total", "test_total")]
            complete = [count(part.get(k)) for k in ("development_complete", "test_complete")]
            require(all(c <= a for c, a in zip(complete, attempted, strict=True)))
            totals = (count(part.get("test_unaltered")), count(part.get("test_altered")))
            require(sum(totals) == complete[-1])
        coverage.append(
            f"{fmt}: "
            + " | ".join(
                f"{name} {c}/{a}"
                for name, c, a in zip(
                    ("Train", "Validation", "Test") if three_way else ("Development", "Test"),
                    complete,
                    attempted,
                    strict=True,
                )
            )
        )
        status = part.get("status")
        if status == "Insufficient independent complete cases":
            rows.append(
                (
                    fmt,
                    "Insufficient cohort",
                    str(complete[-1]),
                    "Unavailable",
                    "Unavailable",
                    "Unavailable",
                    "Unavailable",
                )
            )
            continue
        require(status == "Research only" and min(totals) > 0)
        if three_way:
            methods = [
                (label, part.get(key))
                for key, label in (
                    ("baseline", "Fixed baseline"),
                    ("validation_selected", "Validation selected"),
                )
            ]
        else:
            source = part.get("methods")
            require(isinstance(source, dict) and set(source) == set(METHODS))
            methods = [(name, source[name]) for name in METHODS]
        for method, metric in methods:
            rows.append(
                (
                    fmt,
                    method,
                    str(complete[-1]),
                    *metric_cells(metric, totals if three_way else None),
                )
            )
    excluded = count(report.get("excluded_prior_test")) if three_way else None
    note = f"FantasyID research only | Analysis version {version}. " + (
        "Three-way validation." if three_way else "Held-out exploratory evaluation."
    )
    if excluded is not None:
        note += f" Prior test exclusions: {excluded}."
    return {"note": note, "coverage": coverage, "rows": rows}


def load_report(path):
    with Path(path).open("rb") as stream:
        raw = stream.read(MAX_REPORT_BYTES + 1)
    require(len(raw) <= MAX_REPORT_BYTES)
    try:
        return parse_report(json.loads(raw.decode("utf-8-sig")))
    except (ValueError, TypeError, OverflowError, RecursionError, KeyError) as exc:
        raise ValueError(INVALID) from exc
