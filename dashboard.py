import os
from pathlib import Path

import streamlit as st
from dotenv import load_dotenv
from supabase import create_client

from desk import field, label, send_decision, stamp, trail

load_dotenv()
st.set_page_config(page_title="ResolveX AI · Incident desk", layout="wide")
st.html(Path(__file__).with_name("desk.css"))


@st.cache_resource
def database():
    return create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_KEY"])


@st.cache_data(ttl=10, show_spinner=False)
def records(table):
    return (database().table(table).select("*").order("created_at", desc=True)
            .limit(500).execute().data or [])


@st.cache_data(ttl=10, show_spinner=False)
def review_queue():
    # Fetch pending work independently so newer closed cases cannot hide it.
    result = {}
    offset = 0
    while True:
        batch = (database().table("incident_log").select("*").eq("status", "pending_approval")
                 .order("id").range(offset, offset + 199).execute().data or [])
        for row in batch:
            result[row["id"]] = row
        if len(batch) < 200:
            return sorted(result.values(), key=lambda r: (not r.get("thread_id"), str(r.get("created_at") or "")))
        offset += len(batch)


def refresh():
    review_queue.clear()
    records.clear()


def show_text(title, value, fallback):
    st.html(f'<div class="detail"><b>{title}</b><p>{field(value, fallback)}</p></div>')


def choose(rows, title, key):
    options = {r["id"]: r for r in rows}
    selected = st.selectbox(title, list(options), key=key,
                            format_func=lambda i: f"#{i}   ·   {label(options[i].get('problem_type'))}")
    return options[selected]


def inspect(row):
    st.html(f"""<div class="case"><div>
    <span class="ref">#{field(row['id'])}</span> {field(label(row.get('problem_type')))}</div>
    <small>{stamp(row.get('created_at'))} UTC</small></div>
    {trail(row)}""")
    st.caption(f"Severity · {label(row.get('severity'))}     /     Plan risk · "
               f"{label(row.get('risk_level'))}     /     Status · {label(row.get('status'))}")
    show_text("Observation", row.get("problem_detail"), "No description provided")
    show_text("Root cause analysis", row.get("root_cause"), "Awaiting investigation")
    show_text("Proposed fix", row.get("fix_plan"), "No plan recorded")


def review(rows):
    if not rows:
        st.info("No incidents are waiting for a decision.")
        return
    row = choose(rows, "Awaiting review", "queue")
    with st.container(border=True):
        inspect(row)
        if not row.get("thread_id"):
            st.warning("View only. This record has no workflow reference.")
            return
        if (os.getenv("REQUIRE_OPERATOR_TOKEN", "false").lower() != "true"
                and os.getenv("ALLOW_DEMO_WRITES", "false").lower() != "true"):
            st.caption("Read-only demo · Decisions are reserved for operators")
            return
        token = None
        if os.getenv("REQUIRE_OPERATOR_TOKEN", "false").lower() == "true":
            token = st.text_input("Operator token", type="password", key="operator_access")
        controls = st.columns([1, 1, 2])
        allowed = bool(row.get("fix_plan")) and row.get("risk_level") in {"low", "medium", "high"}
        approve = controls[0].button("Approve plan", type="primary", width="stretch",
                                     disabled=not allowed, key=f"approve_{row['id']}")
        reject = controls[1].button("Reject plan", width="stretch", key=f"reject_{row['id']}")
        if not allowed:
            st.caption("Approval requires a valid plan and risk level.")
        if approve or reject:
            with st.spinner("Saving your decision…"):
                ok, message = send_decision(row, "approve" if approve else "reject", token)
            refresh()
            if ok:
                st.session_state["confirmation"] = message
                st.rerun()
            else:
                st.error(message)


def reports():
    try:
        rows = records("incident_reports")
    except Exception:
        st.warning("Reports are unavailable. Refresh to retry.")
        return
    if not rows:
        st.info("No reports yet.")
        return
    index = st.selectbox("Incident report", range(len(rows)),
                         format_func=lambda i: f"#{rows[i]['incident_id']} · {stamp(rows[i].get('created_at'))} UTC")
    with st.container(border=True):
        row = rows[index]
        for key, title in (("summary", "Summary"), ("root_cause_recap", "Root cause"),
                           ("fix_applied", "Simulated fix"), ("outcome", "Outcome"),
                           ("additional_notes", "Notes")):
            if row.get(key):
                show_text(title, row[key], "")


def main():
    title, action = st.columns([5, 1])
    title.html('<div class="brand"><span>ResolveX</span> AI <em>Incident desk</em></div>')
    action.button("Refresh", icon=":material/refresh:", on_click=refresh, width="stretch")
    if "confirmation" in st.session_state:
        st.success(st.session_state.pop("confirmation"))
    try:
        rows = records("incident_log")
    except Exception:
        st.error("Incident data is unavailable. Check the database connection and refresh.")
        return
    try:
        pending = review_queue()
    except Exception:
        st.warning("Full queue unavailable. Showing pending cases from recent incidents only.")
        pending = [r for r in rows if r.get("status") == "pending_approval"]
    failed = [r for r in rows if str(r.get("status")).endswith("_failed")]
    reported = sum(r.get("status") == "reported" for r in rows)
    st.html(f"""<section class="overview" aria-label="Incident totals">
        <div><small>Incidents</small><strong>{len(rows):,}</strong></div>
        <div class="attention"><small>Awaiting review</small><strong>{len(pending):,}</strong></div>
        <div><small>Failed workflows</small><strong>{len(failed):,}</strong></div>
        <div><small>Reported</small><strong>{reported:,}</strong></div>
        </section>""")
    st.caption("Simulation · Review queue across all dates · Other counts cover the latest 500 incidents · UTC")
    queue_name = f"Review ({len(pending)})"
    if pending:
        queue, log, report = st.tabs([queue_name, "Incident log", "Reports"])
    else:
        log, queue, report = st.tabs(["Incident log", queue_name, "Reports"])
    with queue:
        review(pending)
    with log:
        query = st.text_input("Search incidents", placeholder="ID, symptom, severity or status").strip().casefold()
        matches = [r for r in rows if query in " ".join(str(r.get(k) or "") for k in
                   ("id", "problem_type", "problem_detail", "severity", "status")).replace("_", " ").casefold()]
        if matches:
            st.dataframe([{"ID": str(r["id"]), "Created (UTC)": stamp(r.get("created_at")),
                           "Incident": label(r.get("problem_type")), "Severity": label(r.get("severity")),
                           "Status": label(r.get("status")), "Plan risk": label(r.get("risk_level")),
                           "Observation": r.get("problem_detail") or ""} for r in matches],
                         width="stretch", hide_index=True, height="auto")
            with st.container(border=True):
                inspect(choose(matches, "Inspect incident", "inspect"))
        else:
            st.info("No matching incidents." if query else "No incidents recorded.")
    with report:
        reports()


main()
