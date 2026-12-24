# 🤖 ResolveX AI

**A DevOps incident-response simulation** — powered by a multi-agent LangGraph pipeline with human-in-the-loop approval for risky fixes.

🔗 **Live Dashboard:** [resolvex-ai.streamlit.app](https://malik123arsalan-resolvex-ai-dashboard-2yp3db.streamlit.app/)
🔗 **Backend API:** [resolvex-ai-backend.onrender.com](https://resolvex-ai-backend.onrender.com)

## Workflow and safeguards

ResolveX generates synthetic incidents and simulates decisions through status changes. It does not execute infrastructure commands or verify that a service recovered. The live links above refer to the existing deployment. A feature branch does not update those services.

1. Monitoring samples latency, CPU, memory, disk or database symptoms. Processing starts only after Supabase confirms the insert.
2. The detective proposes a hypothesis and checks. Deployment history, rollback availability and actual logs are unknown unless connected. Historical reports are examples from other simulations.
3. Planning proposes a fix. The model gets up to two tool rounds and one correction for invalid structured output. Only a low-risk plan for a low-severity incident with model confidence of at least 0.8 qualifies for simulated auto-resolution. A conservative keyword check routes some disruptive changes to review. Model confidence is self-reported, not calibrated.
4. Other plans wait for an operator. A failed Slack notification leaves the review queue available. Decisions compare the incident, workflow, status and plan before updating. Missing SQLite files can be recovered from the saved pending row.
5. Reporting saves a summary or falls back to stored facts if the model fails. A failed report write leaves the decision intact for recovery. Optional ChromaDB indexing happens after reporting.

The dashboard lists the latest 500 incidents and 500 reports. Its separate review queue pages through pending incidents across all dates. Legacy records without a workflow reference are view-only.

## Local checks

Use Python 3.12 in a virtual environment.

```sh
python -m pip install -r requirements.txt pytest==9.2.0
python -m pytest -q
```

The default test suite lives in `tests/offline`. It uses real LangGraph execution with temporary SQLite and stubbed external services. Older scripts directly under `tests/` are manual experiments that can contact external services. Do not run those against production data.

## Running the simulation

Supply credentials through a local ignored environment file or the hosting provider’s secret settings. Never commit credentials, checkpoints or incident data. Use a separate Supabase project and point the dashboard at a local API when developing.

| Setting | Purpose |
| --- | --- |
| `SUPABASE_URL`, `SUPABASE_KEY` | Existing project with the two tables below. Use minimum necessary access for each service. |
| `GROQ_API_KEY`, optional `GROQ_MODEL` | Backend inference. Default model is `openai/gpt-oss-120b`. |
| `FASTAPI_BASE_URL` | Set to `http://127.0.0.1:8000` for local testing. The compatibility default is the existing Render API. |
| `OPERATOR_TOKEN` | Backend write protection. Set before exposing writes publicly. Writes are disabled by default. Use ALLOW_DEMO_WRITES=true only for isolated local tests. Reads are public. |
| `REQUIRE_OPERATOR_TOKEN=true` | Show the operator input in Streamlit when write protection is configured. Use HTTPS for remote access. |
| `SLACK_WEBHOOK_URL` | Disabled unless ENABLE_SLACK=true. Omit outside a designated simulation channel. |
| `ENABLE_HISTORY=true` | Optional ChromaDB history requires requirements-history.txt. Off by default. |
| `ENABLE_SIMULATION=false` | Pause new simulated incidents while keeping periodic recovery. |
| `ENABLE_PIPELINE=false` | Disable all background work, including recovery. |
| `CHECKPOINT_PATH`, `CHROMA_PATH` | Optional writable paths for SQLite and vector storage. Defaults are local to the service. |

Use the existing Supabase schema. The backend needs insert, select and update access to `incident_log` with unique integer `id`, `thread_id`, `created_at`, `status`, `problem_type`, `problem_detail`, `severity`, `root_cause`, `fix_plan` and `risk_level`. Reports use `incident_reports` with `incident_id`, `created_at`, `summary`, `root_cause_recap`, `fix_applied`, `outcome` and `additional_notes`. Check for duplicates before adding a unique constraint on report incident IDs. No schema changes run automatically.

```sh
python -m uvicorn main:app --host 127.0.0.1 --port 8000
# In a second terminal with the dashboard settings above
python -m streamlit run dashboard.py
```

## Render verification for a future release

- Run one backend worker and one replica. Recovery and approval locks are process-local. The application also checks state transitions in Supabase. Avoid overlapping deployments writing to the same tables.
- Build with `python -m pip install -r requirements.txt`. Start with `python -m uvicorn main:app --host 0.0.0.0 --port $PORT`.
- Check `GET /healthz` for liveness. `GET /readyz` checks required settings and database reads, without calling Groq or Slack. Neither proves inference quality.
- Use staging to verify an approval, rejection, restart, report and notification. Check that a duplicate decision returns 409. The dashboard and backend should be released together.
- An accepted approval with report work outstanding returns 202. Refresh before retrying a timed-out request. Recovery scans up to 50 active rows per pass. Check malformed rows and persistent provider failures in logs. AI stage failures are terminal to avoid retry loops.
- The existing `POST /incidents` endpoint logs operator-supplied records only. It does not start a paid model run. Simulations use the LangGraph monitoring entry point.
- Local storage may disappear on a redeploy. Recovery uses the saved Supabase state. Missing confidence during recovery results in human review. Historical embeddings require persistent storage.

## 👤 About This Project

Built by **Arsalan Malik** as a hands-on portfolio project while learning agentic AI engineering — going from zero prior experience with FastAPI, LLM APIs, or agent frameworks to a deployed, end-to-end multi-agent system. Developed entirely in GitHub Codespaces.

Connect: [LinkedIn](https://www.linkedin.com/in/arsalan-mustafa-malik/) · [GitHub](https://github.com/malik123arsalan)

## Public demo access and notifications

The manual [demo RLS script](supabase/rls_public_demo.sql) assumes every row and column in these two tables is intentionally public synthetic data. It keeps anonymous reads for the Streamlit demo and removes anonymous writes. For private data, use an authenticated dashboard and per-user policies instead. Do not run this script until the backend is using a dedicated server-only secret and server reads and writes have been verified. Never give the backend secret to the dashboard.

The test job applies the script twice to a disposable PostgreSQL database. It checks dashboard reads, denied public changes and server writes. The workflow has no production database connection. Check your live grants and existing policies separately. RLS does not protect a public API using server credentials. Set operator authorization before giving a deployed backend privileged access.

Slack only receives a simulated incident ID and risk. An HTTP 429 with a short valid Retry-After gets one retry. Timeouts are ambiguous and do not trigger resends. A notification failure never removes the incident from the review queue.
