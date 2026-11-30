"""Shared helpers: flatten reviews into one row per call, filters, rating badges."""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from callanalyzer import store  # noqa: E402
from callanalyzer.calltypes import NO_RESPONSE, CALL_TYPES, canonical_type, guess_type_from_purpose, is_positive, is_success  # noqa: E402
from callanalyzer.filenames import parse_file_name  # noqa: E402
from callanalyzer.review import PARAMETERS, RATING_SCORE  # noqa: E402

BADGE = {"Good": "✅ Good", "Partial": "🟡 Partial", "Weak": "❌ Weak", "Not applicable": "➖ N/A"}
RATED = ["business_probing", "need_generation", "pitch", "customer_queries", "objection_handling"]


def badge(rating: str | None) -> str:
    return BADGE.get(rating or "", "")


def flatten(df: pd.DataFrame) -> pd.DataFrame:
    """One row per reviewed call with the scorecard columns."""
    rows = []
    for _, r in df[df["status"] == "done"].iterrows():
        rv = r["review"]
        g = parse_file_name(r["file_name"])
        row = {
            "id": r["id"], "Date": r["call_date"],
            "Executive": _s(r.get("executive")) or g["executive"] or "Unknown",
            "Mobile": _s(r.get("mobile")) or g["mobile"],
            "Campaign": _s(r["campaign"]), "Pitch version": _s(r["pitch_version"]),
            "File": r["file_name"], "Customer": rv.get("customer_name", ""),
            "Purpose": rv.get("call_purpose", ""), "Outcome": rv.get("outcome", ""),
            # Unanswered calls aren't conversations: no score, so they don't drag averages down.
            "Score": None if rv.get("outcome") == NO_RESPONSE else rv.get("overall_score"),
            "Summary": rv.get("one_line_summary", ""),
            "Minutes": round((r["duration_sec"] or 0) / 60, 1),
        }
        ctype = canonical_type(_s(r.get("call_type")) or rv.get("call_type") or guess_type_from_purpose(rv.get("call_purpose", "")))
        checklist = rv.get("checklist") or []
        applicable = [c for c in checklist if c.get("done") in ("Yes", "No")]
        risk = rv.get("risk_level", "None")
        due = pd.to_datetime(rv.get("next_step_date") or None, errors="coerce")
        row.update({
            "Call type": ctype, "Checklist": checklist,
            "Checklist %": (sum(c["done"] == "Yes" for c in applicable) / len(applicable)) if applicable else None,
            "Next step": rv.get("next_step", ""), "Next step date": due,
            "Deal value": int(rv.get("deal_value_inr") or 0), "Deal note": rv.get("deal_value_note", ""),
            "Loss reason": rv.get("loss_reason", "None"), "Risk": risk, "Risk reason": rv.get("risk_reason", ""),
            "Sentiment end": rv.get("customer_sentiment_end", ""),
            "Success": is_success(ctype, row["Outcome"], risk), "Positive": is_positive(row["Outcome"]),
            "Follow-up done": _flag(r.get("followup_done")),
            "Objections": rv.get("objections") or [],
            "FAQ answers": rv.get("faq_answers") or [],
            "FAQ %": _faq_score(rv.get("faq_answers") or []),
            # Soft skills / fatal: None when the call was reviewed before these checks existed.
            "Assessed": "soft_skills" in rv,
            "Fatal": bool(rv.get("fatal_errors")) if "soft_skills" in rv else None,
            "Fatal errors": rv.get("fatal_errors") or [],
            "Empathy": ((rv.get("soft_skills") or {}).get("empathy") or {}).get("rating"),
            "Humility": ((rv.get("soft_skills") or {}).get("humility") or {}).get("rating"),
            "Fluency": ((rv.get("soft_skills") or {}).get("fluency") or {}).get("rating"),
            "Playbook %": _playbook_score(rv.get("objections") or []),
        })
        for key in RATED:
            a = rv.get(key, {})
            row[f"{key}__rating"] = a.get("rating")
            row[f"{key}__score"] = RATING_SCORE.get(a.get("rating"))
        q = rv.get("customer_queries", {})
        p = rv.get("pitch", {})
        row["business_probing__text"] = _txt(rv.get("business_probing"))
        row["need_generation__text"] = _txt(rv.get("need_generation"))
        row["pitch__text"] = "Features: " + (", ".join(p.get("features_mentioned", [])) or "none") + \
            " | Offers: " + (", ".join(p.get("offers_made", [])) or "none") + " | " + _txt(p)
        row["customer_queries__text"] = "; ".join(q.get("queries", [])) + \
            (f" | Unresolved: {'; '.join(q['unresolved'])}" if q.get("unresolved") else "")
        row["objection_handling__text"] = _txt(rv.get("objection_handling"))
        row["acpt_improvement__text"] = " • ".join(rv.get("acpt_improvement", []))
        rows.append(row)
    out = pd.DataFrame(rows)
    if not out.empty:
        out["Date"] = pd.to_datetime(out["Date"], errors="coerce")
    return out


PLAYBOOK_POINTS = {"Yes": 1.0, "Partly": 0.5, "No": 0.0}


def _playbook_score(objs: list) -> float | None:
    """Share of objections handled the playbook way (Partly counts half). None if no objections."""
    pts = [PLAYBOOK_POINTS[o["playbook_followed"]] for o in objs if o.get("playbook_followed") in PLAYBOOK_POINTS]
    return sum(pts) / len(pts) if pts else None


FAQ_POINTS = {"Correct": 1.0, "Partly correct": 0.5, "Wrong": 0.0, "Not answered": 0.0}


def _faq_score(answers: list) -> float | None:
    pts = [FAQ_POINTS[a["accuracy"]] for a in answers if a.get("accuracy") in FAQ_POINTS]
    return sum(pts) / len(pts) if pts else None


def faq_summary(answers: list) -> str:
    mark = {"Correct": "✅", "Partly correct": "🟡", "Wrong": "❌", "Not answered": "➖"}
    return "; ".join(f"{mark.get(a.get('accuracy'), '')} {a.get('customer_question')}" for a in answers or []
                     if a.get("accuracy") != "Correct")


def fatal_summary(errs: list) -> str:
    from callanalyzer.quality import SHORT_FATAL
    return "; ".join(f"{SHORT_FATAL.get(e.get('category'), e.get('category'))}: {e.get('evidence', '')}" for e in errs or [])


def objections_summary(objs: list) -> str:
    mark = {"Yes": "✅", "Partly": "🟡", "No": "❌"}
    return "; ".join(f"{mark.get(o.get('playbook_followed'), '')} {o.get('objection')}" for o in objs or []
                     if o.get("playbook_followed") != "Yes")


def _flag(v) -> bool:
    """1/0 database flag; None and NaN (empty cells) count as not set."""
    try:
        return bool(pd.notna(v) and int(v) == 1)
    except (TypeError, ValueError):
        return False


def _s(v) -> str:
    """Text value from a DataFrame cell; empty for None/NaN."""
    return "" if v is None or (isinstance(v, float) and pd.isna(v)) else str(v).strip()


def _txt(a: dict | None) -> str:
    if not a:
        return ""
    return f"{a.get('observed', '')} → Improve: {a.get('improvement', '')}"


def filters(flat: pd.DataFrame, key: str) -> pd.DataFrame:
    """One row of filters above the content."""
    if flat.empty:
        return flat
    q = st.text_input("🔎 Search", key=f"{key}_q", placeholder="Mobile number, customer, executive or file name")
    c0, c1, c2, c3 = st.columns([2, 2, 2, 2])
    types = [t for t in CALL_TYPES if t in set(flat["Call type"])]
    sel_t = c0.multiselect("Call type", types, key=f"{key}_t", placeholder="All call types",
                           format_func=lambda t: f"{CALL_TYPES[t]['icon']} {t}")
    execs = sorted(flat["Executive"].dropna().unique())
    camps = sorted(c for c in flat["Campaign"].dropna().unique() if c)
    sel_e = c1.multiselect("Executive", execs, key=f"{key}_e", placeholder="All executives")
    sel_c = c2.multiselect("Campaign", camps, key=f"{key}_c", placeholder="All campaigns")
    dates = flat["Date"].dropna()
    rng = None
    if not dates.empty:
        rng = c3.date_input("Call date", (dates.min().date(), dates.max().date()), key=f"{key}_d")
    out = flat
    if q.strip():
        needle = q.strip().lower()
        digits = "".join(ch for ch in needle if ch.isdigit())
        hay = (out["Mobile"].fillna("") + " " + out["Customer"].fillna("") + " " + out["Executive"].fillna("")
               + " " + out["File"].fillna("")).str.lower()
        hit = hay.str.contains(needle, regex=False)
        if len(digits) >= 4:  # match numbers typed with spaces / +91
            hit |= out["Mobile"].fillna("").str.contains(digits[-10:], regex=False)
        out = out[hit]
    if sel_t:
        out = out[out["Call type"].isin(sel_t)]
    if sel_e:
        out = out[out["Executive"].isin(sel_e)]
    if sel_c:
        out = out[out["Campaign"].isin(sel_c)]
    if rng and isinstance(rng, tuple) and len(rng) == 2:
        d = out["Date"]
        out = out[d.isna() | ((d.dt.date >= rng[0]) & (d.dt.date <= rng[1]))]
    return out


def export_frame(flat: pd.DataFrame) -> pd.DataFrame:
    """Spreadsheet layout: your six columns against each call."""
    cols = {"Date": flat["Date"].dt.strftime("%Y-%m-%d"), "Executive": flat["Executive"],
            "Mobile": flat["Mobile"],
            "Campaign": flat["Campaign"], "Pitch version": flat["Pitch version"], "File": flat["File"],
            "Call type": flat["Call type"], "Customer": flat["Customer"], "Outcome": flat["Outcome"],
            "Next step": flat["Next step"], "Next step date": flat["Next step date"].dt.strftime("%Y-%m-%d").fillna(""),
            "Deal value (₹)": flat["Deal value"], "Loss reason": flat["Loss reason"].replace("None", ""),
            "Risk": flat["Risk"].replace("None", ""), "Checklist": flat["Checklist"].map(checklist_summary),
            "Objections not handled (playbook)": flat["Objections"].map(objections_summary),
            "Product questions not answered properly (FAQ)": flat["FAQ answers"].map(faq_summary),
            "FATAL": flat["Fatal"].map({True: "FATAL", False: "", None: ""}),
            "Fatal errors": flat["Fatal errors"].map(fatal_summary),
            "Empathy": flat["Empathy"].fillna(""), "Humility & courtesy": flat["Humility"].fillna(""),
            "Fluency & confidence": flat["Fluency"].fillna(""),
            "Score (1-10)": flat["Score"]}
    for key, label in PARAMETERS.items():
        text = flat[f"{key}__text"]
        if key in RATED:
            cols[label] = flat[f"{key}__rating"].fillna("") + " – " + text
        else:
            cols[label] = text
    return pd.DataFrame(cols)


def checklist_summary(items: list) -> str:
    app = [c for c in items or [] if c.get("done") in ("Yes", "No")]
    if not app:
        return ""
    missed = [c["item"] for c in app if c["done"] == "No"]
    return f"{len(app) - len(missed)}/{len(app)} done" + (f" · Missed: {'; '.join(missed)}" if missed else "")


def inr(v: float) -> str:
    """₹ amount in Indian style: ₹1,25,000 / ₹2.4 L / ₹1.2 Cr."""
    v = float(v or 0)
    if v >= 1e7:
        return f"₹{v / 1e7:.2f}".rstrip("0").rstrip(".") + " Cr"
    if v >= 1e5:
        return f"₹{v / 1e5:.2f}".rstrip("0").rstrip(".") + " L"
    s = f"{int(round(v)):d}"
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        head = ",".join([head[max(0, i - 2):i] for i in range(len(head), 0, -2)][::-1])
        s = f"{head},{tail}"
    return f"₹{s}"


def load_flat() -> tuple[pd.DataFrame, pd.DataFrame]:
    raw = store.load_calls()
    return raw, flatten(raw)


def transcripts_excel(view: pd.DataFrame, raw: pd.DataFrame) -> tuple[bytes, int]:
    """Excel workbook of the transcripts of the calls in view. Sheet 'Call scripts' (first): one row per call with
    the whole conversation in one cell, each line as said (original language) with its English underneath.
    Sheet 'Lines': one row per line, for filtering. Returns (bytes, calls with a transcript)."""
    from io import BytesIO

    from openpyxl.styles import Alignment, Font, PatternFill

    def mm(t) -> str:
        t = int(float(t or 0))
        return f"{t // 60}:{t % 60:02d}"

    raw_by_id = raw.set_index("id")
    lines, calls_rows = [], []
    for _, r in view.iterrows():
        segs = raw_by_id.at[r["id"], "segments"] if r["id"] in raw_by_id.index else []
        if not segs:
            continue
        rv = raw_by_id.at[r["id"], "review"] or {}
        ex = set(rv.get("executive_lines") or [])
        who = (lambda i: "Executive" if i in ex else "Customer") if ex else (lambda i: "")
        info = {"Call ID": int(r["id"]), "Date": r["Date"].date() if pd.notna(r["Date"]) else None,
                "Executive": r["Executive"], "Mobile": str(r["Mobile"] or ""), "Customer": r["Customer"],
                "Call type": r["Call type"], "Outcome": r["Outcome"], "Score": r["Score"], "File": r["File"]}
        script = []
        for i, s_ in enumerate(segs):
            lines.append({**info, "Line": i + 1, "Time": mm(s_.get("start")), "Speaker": who(i),
                          "As spoken (original)": s_.get("orig", ""), "English": s_.get("text", "")})
            head = f"[{mm(s_.get('start'))}] {who(i) + ': ' if who(i) else ''}"
            if s_.get("orig"):
                script.append(f"{head}{s_['orig']}\n        ({s_.get('text', '')})")
            else:
                script.append(f"{head}{s_.get('text', '')}")
        has_orig = any(s_.get("orig") for s_ in segs)
        calls_rows.append({"Call ID": info["Call ID"], "Date": info["Date"], "Executive": info["Executive"],
                           "Mobile": info["Mobile"], "Call type": info["Call type"], "Outcome": info["Outcome"],
                           "Script": "\n".join(script)[:32000],          # Excel's limit per cell
                           "Summary": r["Summary"], "Score": info["Score"], "Minutes": r["Minutes"],
                           "Customer": info["Customer"], "File": info["File"],
                           "Language": "As spoken + English" if has_orig else "English only"})
    buf = BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        pd.DataFrame(calls_rows).to_excel(xw, index=False, sheet_name="Call scripts")
        pd.DataFrame(lines).to_excel(xw, index=False, sheet_name="Lines")
        head_fill = PatternFill("solid", fgColor="DCE8F8")
        widths = {"Call scripts": [8, 11, 14, 13, 13, 20, 100, 40, 7, 8, 20, 24, 18],
                  "Lines": [8, 11, 14, 13, 20, 13, 20, 7, 24, 6, 7, 11, 60, 60]}
        for name, ws in xw.sheets.items():
            for i, w in enumerate(widths[name]):
                ws.column_dimensions[chr(65 + i)].width = w
            ws.freeze_panes = "A2"
            for c in ws[1]:
                c.font, c.fill = Font(bold=True), head_fill
            for row in ws.iter_rows(min_row=2):
                for c in row:
                    c.alignment = Alignment(wrap_text=True, vertical="top")
            ws.auto_filter.ref = ws.dimensions
        ws = xw.sheets["Call scripts"]
        for i, row in enumerate(calls_rows, start=2):   # tall rows so the script can be read in the cell
            ws.row_dimensions[i].height = min(409, 15 * (row["Script"].count("\n") + 1))
    return buf.getvalue(), len(calls_rows)
