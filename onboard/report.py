"""Reports written after each run.

  summary.json         machine-readable record of the run
  customer_update.md   what we send the customer: plain words, counts, what they need to fix
  internal_log.md      runbook entry for the onboarding team: hashes, encodings, retries, checks
  quarantine/*.csv     every set-aside row, with its line number and reason (PII redacted)
  run_summary.png      one chart of the run
"""
from __future__ import annotations

import csv
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from .contract import Contract
from .validate import REASONS

DELIMITER_NAMES = {",": "comma", ";": "semicolon", "|": "pipe", "\t": "tab"}
RUNBOOK_SECTIONS = {
    "MISSING_COLUMN": "4.1 Missing or renamed columns",
    "MISSING_REQUIRED": "4.2 Empty required fields",
    "BAD_TYPE": "4.3 Wrong types",
    "BAD_DATE": "4.4 Dates that won't parse",
    "NOT_ALLOWED": "4.5 Values outside the agreed list",
    "OUT_OF_RANGE": "4.5 Values outside the agreed list",
    "BAD_FORMAT": "4.6 Format problems (emails, codes)",
    "DUPLICATE_KEY": "4.7 Duplicate keys",
    "BAD_RECORD": "4.8 Broken lines",
}


def _n(x: int) -> str:
    return f"{x:,}"


def _plural(n: int, word: str, plural: str | None = None) -> str:
    return f"{_n(n)} {word if n == 1 else (plural or word + 's')}"


# --------------------------------------------------------------- quarantine

def write_quarantine(run_dir: Path, contracts: list[Contract], files: list[dict[str, Any]],
                     quarantine_rows: dict[str, list]) -> list[str]:
    qdir = run_dir / "quarantine"
    written = []
    by_ds: dict[str, list] = defaultdict(list)
    for f in files:
        for q in quarantine_rows.get(f["file"], []):
            by_ds[f["dataset"]].append((f["file"], f.get("row_label", "line"), q))
    for c in contracts:
        rows = by_ds.get(c.dataset)
        if not rows:
            continue
        qdir.mkdir(parents=True, exist_ok=True)
        path = qdir / f"{c.dataset}.csv"
        with path.open("w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["source_file", "row_type", "row_number", "reason_codes", "details", *c.columns])
            for file_name, label, q in rows:
                w.writerow([file_name, label, q.row_number, ";".join(q.reason_codes), " | ".join(q.details),
                            *[q.record.get(col, "") if q.record.get(col) is not None else "" for col in c.columns]])
        written.append(str(path))
    return written


# --------------------------------------------------------- customer update

def render_customer_update(summary: dict[str, Any], project: dict[str, Any]) -> str:
    customer = project.get("customer_name", "Customer")
    t = summary["totals"]
    files = summary["files"]
    loaded_files = [f for f in files if f["status"] == "loaded"]
    lines = [f"# Data onboarding update for {customer}", "",
             f"Run `{summary['run_id']}`, {summary['started_at'].replace('T', ' ').replace('Z', ' UTC')}", "",
             f"Hi {customer} team,", ""]

    if not loaded_files:
        lines += ["We checked your drop folder and API again. There was nothing new since the last load, "
                  "so nothing was loaded or changed this time.", ""]
        skipped = [f for f in files if f["status"].startswith("skipped")]
        if skipped:
            lines += [f"We saw {_plural(len(skipped), 'file')} we had already loaded and skipped them.", ""]
    else:
        lines += [
            f"Here's where your data load stands. We received {_plural(t.get('rows_read', 0), 'row')} "
            f"across {_plural(len(loaded_files), 'new file')}. **{_n(t.get('rows_loaded', 0))} rows are loaded**, "
            f"{_n(t.get('rows_quarantined', 0))} are set aside for you to check, and "
            f"{_n(t.get('exact_duplicates_removed', 0))} were exact duplicates we removed.", ""]

    lines += ["## Summary", "",
              "| Data | Files received | Rows received | Loaded | Set aside for your review | Exact duplicates removed |",
              "|---|---:|---:|---:|---:|---:|"]
    for ds, d in summary["datasets"].items():
        if not d.get("files_received"):
            continue
        lines.append(f"| {ds} | {d['files_received']} | {_n(d['rows_read'])} | {_n(d['rows_loaded'])} | "
                     f"{_n(d['rows_quarantined'])} | {_n(d['exact_duplicates_removed'])} |")
    lines.append(f"| **Total** | {t.get('files_received', 0)} | {_n(t.get('rows_read', 0))} | "
                 f"{_n(t.get('rows_loaded', 0))} | {_n(t.get('rows_quarantined', 0))} | "
                 f"{_n(t.get('exact_duplicates_removed', 0))} |")
    if t.get("rows_loaded"):
        lines += ["", f"Of the rows loaded, {_n(t.get('rows_inserted', 0))} are new records and "
                      f"{_n(t.get('rows_updated', 0))} updated records we already had."]
    lines.append("")

    # What we need from them
    if t.get("rows_quarantined"):
        lines += ["## What we need from you", "",
                  "Some rows had problems, so we set them aside instead of loading them. That way one bad row "
                  "doesn't hold up everything else. Each one is listed in the attached `quarantine/` files with "
                  "the line number from your original file and the reason.", ""]
        for ds, d in summary["datasets"].items():
            if not d.get("rows_quarantined"):
                continue
            lines += [f"### {ds}: {_plural(d['rows_quarantined'], 'row')} (see `quarantine/{ds}.csv`)", ""]
            for code, count in sorted(d["reason_counts"].items(), key=lambda kv: -kv[1]):
                label, help_text = REASONS[code]
                lines.append(f"- **{label.capitalize()}** ({_plural(count, 'row')}). {help_text}")
                examples = []
                for f in loaded_files:
                    if f["dataset"] != ds:
                        continue
                    for s in f["quarantine_samples"]:
                        if code in s["reasons"]:
                            key = ", ".join(f"{k} {v}" for k, v in s["key"].items() if v not in (None, ""))
                            detail = next((d for d, dc in zip(s["details"], s.get("detail_codes", [])) if dc == code),
                                          s["details"][0])
                            where = f"{f['file']} {f.get('row_label', 'line')} {s['row']}"
                            examples.append(f"  - {where}{f' ({key})' if key else ''}: {detail}")
                lines += examples[:3]
                if len(examples) > 3:
                    lines.append(f"  - ...and {len(examples) - 3} more in the file")
            lines.append("")

    # Things handled for them
    handled = []
    for f in loaded_files:
        bits = []
        if f.get("encoding") and f["encoding"] != "utf-8":
            enc_name = {"cp1252": "Latin-1 / Windows-1252", "latin-1": "Latin-1"}.get(f["encoding"], f["encoding"])
            bits.append(f"saved in {enc_name} encoding rather than UTF-8 (common for Excel exports); "
                        "we converted it and accented characters came through fine")
        if f.get("delimiter") and f["delimiter"] != ",":
            bits.append(f"uses {DELIMITER_NAMES.get(f['delimiter'], repr(f['delimiter']))}s between columns; we detected that")
        renamed = [(a, b) for a, b in f.get("columns_renamed", []) if a.strip().lower() != b]
        renamed_real = [(a, b) for a, b in renamed if a.lower().replace(" ", "_") != b]
        if renamed_real:
            bits.append("we read " + ", ".join(f"`{a}` as `{b}`" for a, b in renamed_real))
        if f.get("unknown_columns"):
            bits.append("has column(s) " + ", ".join(f"`{c}`" for c in f["unknown_columns"]) +
                        " that aren't in the agreed layout, so we didn't load them. Tell us if you need them")
        if f.get("missing_optional_columns"):
            bits.append("doesn't include optional column(s) " +
                        ", ".join(f"`{c}`" for c in f["missing_optional_columns"]) +
                        "; existing values for those were left as they were")
        if f.get("exact_duplicates_removed"):
            bits.append(f"had {_plural(f['exact_duplicates_removed'], 'exact duplicate row')}, removed")
        if bits:
            handled.append(f"- `{f['file']}`: " + "; ".join(bits) + ".")
    for f in files:
        if f["status"] == "skipped_duplicate_content":
            handled.append(f"- `{f['file']}`: {f['detail']}, so we skipped it.")
        elif f["status"] == "unrecognized":
            handled.append(f"- `{f['file']}`: we didn't load this ({f['detail']}). If it should be loaded, "
                           "tell us what's in it.")
        elif f["status"] in ("unreadable", "failed"):
            handled.append(f"- `{f['file']}`: we couldn't load this file yet. We're looking into it and will "
                           "get back to you.")
    if handled:
        lines += ["## Things we sorted out on our side (please confirm they look right)", "", *handled, ""]

    warns = [c for c in summary["checks"] if c["status"] in ("warn", "fail")]
    if warns:
        lines += ["## Worth a look together", ""]
        for c in warns:
            if c["name"].startswith("fk:"):
                lines.append(f"- {c['dataset']}: {c['detail']}. These rows are loaded. Often the matching "
                             "record is one of the set-aside rows, so fixing those may clear this up.")
            elif c["name"].startswith("null_rate:"):
                col = c["name"].split(":", 1)[1]
                lines.append(f"- {c['dataset']}.{col} is {c['detail']}. Is that expected?")
            else:
                lines.append(f"- {c['dataset']}: we're checking an internal consistency issue ({c['name']}) "
                             "and will follow up.")
        lines.append("")

    for a in summary["api"]:
        if a["status"] == "complete":
            retried = a.get("retries", 0)
            text = (f"We pulled {_plural(a['records'], 'record')} of {a['dataset']} from your API "
                    f"in {_plural(a['pages'], 'page')}.")
            if retried:
                text += (f" The API briefly rate-limited us or returned errors {_plural(retried, 'time')}; "
                         "we waited and retried automatically, and nothing was missed.")
            if a.get("resumed_from_page"):
                text += f" (This picked up from page {a['resumed_from_page']} where the previous attempt stopped.)"
        elif a["status"] == "incomplete":
            text = (f"Your API stopped responding while we were pulling {a['dataset']} "
                    f"(we got {_plural(a['pages'], 'page')} so far). We saved our place and will continue from there "
                    "on the next run; nothing needs doing on your side unless this keeps happening.")
        else:
            continue
        lines += ["## API", "", text, ""]
        break

    if summary["pii"]["hashed_columns"] or summary["pii"]["masked_columns"]:
        lines += ["## Personal data", "",
                  "Email addresses are stored only as one-way hashes, and phone numbers are masked except for the "
                  "last two digits. The set-aside files and this update hide them as well.", ""]

    steps = []
    if t.get("rows_quarantined"):
        steps.append("Fix the set-aside rows and send them back. You only need to send the corrected rows, "
                     "as a new file in the same folder.")
    if any(f["status"] == "unrecognized" for f in files):
        steps.append("Let us know whether the files we didn't recognize should be loaded.")
    if any(c["name"].startswith("null_rate") and c["status"] == "warn" for c in summary["checks"]):
        steps.append("Confirm whether the mostly-empty columns above are expected.")
    if not steps:
        steps.append("Nothing needed from you right now.")
    lines += ["## Next steps", ""] + [f"{i}. {s}" for i, s in enumerate(steps, 1)]
    lines += ["", "Thanks,", project.get("contact_name", "The onboarding team"), ""]
    return "\n".join(lines)


# ------------------------------------------------------------- internal log

def render_internal_log(summary: dict[str, Any]) -> str:
    s = summary
    lines = [f"# Runbook entry: {s['run_id']}", "",
             f"- Customer: {s['customer']}",
             f"- Status: **{s['status']}**",
             f"- Started: {s['started_at']}, took {s['duration_seconds']}s",
             f"- Tool {s['tool_version']}, Python {s['environment']['python']}, DuckDB {s['environment']['duckdb']}",
             f"- Drop folder: `{s['inputs']['drop_dir']}`; database: `{s['inputs']['database']}`; "
             f"API: `{s['inputs']['api_base'] or 'not used'}`",
             "- Operator: (fill in)", ""]
    if s["pii"]["salt_source"] != "env":
        lines += ["> **WARNING:** PII hashes used the built-in demo salt. Set `ONBOARD_PII_SALT` from the secret "
                  "store before any real customer load, and re-run with `--require-salt`.", ""]
    if s["interrupted_runs_found"]:
        lines += [f"> Previous run(s) {', '.join(s['interrupted_runs_found'])} were interrupted. Committed files "
                  "were kept (manifest), the rest were picked up in this run.", ""]

    lines += ["## Files", "",
              "| File | Dataset | Status | sha256 | Enc / delim | Read | Inserted | Updated | Set aside | Dupes |",
              "|---|---|---|---|---|---:|---:|---:|---:|---:|"]
    for f in s["files"]:
        enc = f"{f.get('encoding') or '-'} / {DELIMITER_NAMES.get(f.get('delimiter'), '-') if f.get('delimiter') else '-'}"
        lines.append(f"| {f['file']} | {f.get('dataset') or '-'} | {f['status']} | `{f['sha256'][:12]}` | {enc} | "
                     f"{_n(f.get('rows_read', 0))} | {_n(f.get('rows_inserted', 0))} | {_n(f.get('rows_updated', 0))} | "
                     f"{_n(f.get('rows_quarantined', 0))} | {_n(f.get('exact_duplicates_removed', 0))} |")
    lines.append("")
    notes = []
    for f in s["files"]:
        if f.get("detail"):
            notes.append(f"- `{f['file']}`: {f['detail']}")
        for a, b in f.get("columns_renamed", []):
            notes.append(f"- `{f['file']}`: header `{a}` mapped to `{b}`")
        for col in f.get("unknown_columns", []):
            notes.append(f"- `{f['file']}`: unknown column `{col}` dropped (not loaded, not stored)")
        for col in f.get("missing_optional_columns", []):
            notes.append(f"- `{f['file']}`: optional column `{col}` absent; upsert leaves existing values alone")
        for msg in f.get("header_conflicts", []):
            notes.append(f"- `{f['file']}`: header conflict: {msg}")
    if notes:
        lines += ["### File notes", "", *notes, ""]

    lines += ["## Checks", "", "| Dataset | Check | Result | Detail |", "|---|---|---|---|"]
    for c in s["checks"]:
        lines.append(f"| {c['dataset']} | {c['name']} | {c['status'].upper()} | {c['detail']} |")
    lines.append("")

    if s["api"]:
        lines += ["## API extraction", ""]
        for a in s["api"]:
            lines.append(f"- {a['dataset']}: **{a['status']}**"
                         + (f", {a['pages']} pages, {a['records']} records, {a['requests']} requests, "
                            f"{a['retries']} retries, waited {a['waited_seconds']}s, statuses {a['status_counts']}"
                            if a["status"] != "skipped" else f" ({a['error']})"))
            if a.get("resumed_from_page"):
                lines.append(f"  - resumed from page {a['resumed_from_page']} using the saved checkpoint")
            if a.get("error") and a["status"] != "skipped":
                lines.append(f"  - error: {a['error']} (checkpoint kept; next run resumes)")
            for e in a.get("events", [])[:20]:
                lines.append(f"  - {e}")
        lines.append("")

    reasons = defaultdict(int)
    for d in s["datasets"].values():
        for code, n in d.get("reason_counts", {}).items():
            reasons[code] += n
    follow = []
    for code, n in sorted(reasons.items(), key=lambda kv: -kv[1]):
        follow.append(f"- {code} x{n}: see RUNBOOK {RUNBOOK_SECTIONS[code]}")
    for c in s["checks"]:
        if c["status"] == "fail":
            follow.append(f"- FAILED check {c['dataset']}.{c['name']}: stop and investigate before telling the "
                          "customer the load is complete (RUNBOOK 5 Reconciliation failures)")
        elif c["status"] == "warn":
            follow.append(f"- warning {c['dataset']}.{c['name']}: {c['detail']}")
    for f in s["files"]:
        if f["status"] in ("failed", "unreadable"):
            follow.append(f"- `{f['file']}` {f['status']}: {f.get('detail')} (RUNBOOK 6)")
    if follow:
        lines += ["## Follow-ups", "", *follow, ""]
    if s["log"]:
        lines += ["## Log", "", *[f"- {line}" for line in s["log"]], ""]
    return "\n".join(lines)


# -------------------------------------------------------------------- chart

def render_chart(summary: dict[str, Any], path: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    text, muted, grid = "#191919", "#666666", "#e6e6e6"
    colors = {"Loaded": "#257de0", "Set aside": "#f47230"}
    ds = [k for k, v in summary["datasets"].items() if v.get("rows_read")]
    if not ds:
        ds = list(summary["datasets"])
    values = {
        "Loaded": [summary["datasets"][d].get("rows_loaded", 0) for d in ds],
        "Set aside": [summary["datasets"][d].get("rows_quarantined", 0) for d in ds],
    }
    reasons = defaultdict(int)
    for d in summary["datasets"].values():
        for code, n in d.get("reason_counts", {}).items():
            reasons[code] += n

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11, 4.2), gridspec_kw={"width_ratios": [1.35, 1]})
    fig.patch.set_facecolor("white")
    for ax in (ax1, ax2):
        ax.set_facecolor("white")
        for side in ("top", "right", "left"):
            ax.spines[side].set_visible(False)
        ax.spines["bottom"].set_color(grid)
        ax.tick_params(colors=muted, labelsize=9, length=0)
        ax.xaxis.grid(True, color=grid, linewidth=0.8)
        ax.set_axisbelow(True)

    y = list(range(len(ds)))[::-1]
    loaded = values["Loaded"]
    ax1.barh(y, loaded, color=colors["Loaded"], height=0.55)
    for yi, d, n in zip(y, ds, loaded):
        dd = summary["datasets"][d]
        read = dd.get("rows_read", 0) or 1
        ax1.text(n + max(loaded + [1]) * 0.015, yi,
                 f"{n:,} loaded · {dd.get('rows_quarantined', 0)} set aside ({dd.get('rows_quarantined', 0) / read:.1%})",
                 va="center", fontsize=8.5, color=text)
    ax1.set_yticks(y)
    ax1.set_yticklabels(ds, fontsize=10, color=text)
    ax1.set_xlim(0, max(loaded + [1]) * 1.6)
    ax1.set_title("Rows loaded per dataset", loc="left", fontsize=11, color=text, pad=10)

    codes = sorted(reasons, key=lambda c: reasons[c])
    if codes:
        ax2.barh(codes, [reasons[c] for c in codes], color=colors["Set aside"], height=0.55)
        for i, c in enumerate(codes):
            ax2.text(reasons[c] + 0.3, i, str(reasons[c]), va="center", fontsize=8.5, color=text)
        ax2.set_xlim(0, max(reasons.values()) * 1.2)
        from matplotlib.ticker import MaxNLocator
        ax2.xaxis.set_major_locator(MaxNLocator(integer=True))
    else:
        ax2.text(0.5, 0.5, "No rows set aside", ha="center", va="center", color=muted, transform=ax2.transAxes)
        ax2.set_yticks([])
    ax2.tick_params(axis="y", labelsize=8.5, labelcolor=text)
    ax2.set_title("Why rows were set aside", loc="left", fontsize=11, color=text, pad=10)

    t = summary["totals"]
    fig.suptitle(f"Onboarding run {summary['run_id']}: {t.get('rows_read', 0):,} rows read, "
                 f"{t.get('rows_loaded', 0):,} loaded, {t.get('rows_quarantined', 0):,} set aside, "
                 f"{t.get('exact_duplicates_removed', 0):,} duplicates removed",
                 x=0.01, ha="left", fontsize=11.5, color=text)
    fig.tight_layout(rect=(0, 0, 1, 0.93))
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=150)
    plt.close(fig)


# -------------------------------------------------------------------- write

def write_reports(summary: dict[str, Any], contracts: list[Contract], quarantine_rows: dict[str, list],
                  out_dir: Path, project: dict[str, Any]) -> dict[str, Any]:
    run_dir = Path(out_dir) / "runs" / summary["run_id"]
    run_dir.mkdir(parents=True, exist_ok=True)
    outputs = {
        "run_dir": str(run_dir),
        "summary_json": str(run_dir / "summary.json"),
        "customer_update": str(run_dir / "customer_update.md"),
        "internal_log": str(run_dir / "internal_log.md"),
        "chart": str(run_dir / "run_summary.png"),
        "quarantine_files": write_quarantine(run_dir, contracts, summary["files"], quarantine_rows),
    }
    (run_dir / "customer_update.md").write_text(render_customer_update(summary, project), encoding="utf-8")
    (run_dir / "internal_log.md").write_text(render_internal_log(summary), encoding="utf-8")
    render_chart(summary, run_dir / "run_summary.png")
    (run_dir / "summary.json").write_text(json.dumps({**summary, "outputs": outputs}, indent=2, default=str),
                                          encoding="utf-8")
    (Path(out_dir) / "LATEST_RUN").write_text(summary["run_id"] + "\n", encoding="utf-8")
    return outputs
