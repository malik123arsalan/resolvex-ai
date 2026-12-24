import asyncio
import os
import secrets
from contextlib import asynccontextmanager, suppress
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from postgrest.exceptions import APIError
from pydantic import BaseModel, ConfigDict, Field, field_validator

from agents.runtime import db, log, StateConflict
from graph import start_pipeline, decide, incident_lock
from desk import review_version


@asynccontextmanager
async def lifespan(app):
    worker = None
    if os.getenv("ENABLE_PIPELINE", "true").lower() == "true":
        worker = asyncio.create_task(start_pipeline())
    try:
        yield
    finally:
        if worker:
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker


app = FastAPI(lifespan=lifespan)


@app.exception_handler(RequestValidationError)
async def invalid_input(request, error):
    return JSONResponse({"error": "Check the incident ID, severity and required fields."}, 422)


@app.exception_handler(HTTPException)
async def api_error(request, error):
    return JSONResponse({"error": error.detail}, error.status_code)


@app.middleware("http")
async def handle_service_errors(request: Request, call_next):
    try:
        return await call_next(request)
    except StateConflict:
        return JSONResponse({"error": "Incident changed. Refresh before deciding."}, 409)
    except Exception as exc:
        log.warning("Request failed (%s)", type(exc).__name__)
        return JSONResponse({"error": "Service unavailable. Refresh to check the current status."}, 503)


def require_operator(x_operator_token: str | None = Header(default=None)):
    expected = os.getenv("OPERATOR_TOKEN")
    if not expected and os.getenv("ALLOW_DEMO_WRITES", "false").lower() != "true":
        raise HTTPException(403, "This demo is read-only.")
    if expected and not secrets.compare_digest((x_operator_token or "").encode(), expected.encode()):
        raise HTTPException(403, "Operator authorization required.")


class Incident(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    id: int = Field(gt=0, le=2147483647, strict=True)
    problem_type: str = Field(min_length=1, max_length=100)
    problem_detail: str = Field(min_length=1, max_length=4000)
    severity: Literal["low", "medium", "high"]

    @field_validator("severity", mode="before")
    @classmethod
    def normalize(cls, value):
        return value.strip().lower() if isinstance(value, str) else value


@app.get("/")
def home():
    return {"message": "ResolveX API is live and working"}


@app.get("/healthz")
def health():
    return {"status": "ok", "version": os.getenv("RENDER_GIT_COMMIT", "")[:7]}


@app.get("/readyz")
def ready():
    if not all(os.getenv(key) for key in ("SUPABASE_URL", "SUPABASE_KEY", "GROQ_API_KEY")):
        raise HTTPException(503, "Service configuration incomplete.")
    db().table("incident_log").select("id,status,thread_id").limit(1).execute()
    db().table("incident_reports").select("incident_id").limit(1).execute()
    return {"status": "ready"}


@app.post("/incidents", dependencies=[Depends(require_operator)])
def create_incident(incident: Incident):
    try:
        response = db().table("incident_log").insert(incident.model_dump()).execute()
    except APIError as exc:
        if exc.code == "23505":
            raise HTTPException(409, "Incident ID already exists.") from None
        raise
    if not response.data:
        raise HTTPException(503, "Insert not confirmed. Check the incident before retrying.")
    return {"message": "Incident added successfully", "data": response.data}


@app.get("/incidents")
def get_all_incidents():
    return db().table("incident_log").select("*").order("created_at", desc=True).execute().data


@app.get("/incidents/{incident_id}")
def get_incident_by_id(incident_id: int):
    rows = db().table("incident_log").select("*").eq("id", incident_id).execute().data
    if not rows:
        raise HTTPException(404, "Incident not found.")
    return rows


def record_decision(incident_id, decision, version):
    with incident_lock(incident_id):
        row = get_incident_by_id(incident_id)[0]
        if row.get("status") != "pending_approval" or not row.get("thread_id"):
            raise StateConflict()
        if version and version != review_version(row):
            raise StateConflict()
        if decision == "approve" and (not row.get("fix_plan") or
                                      row.get("risk_level") not in {"low", "medium", "high"}):
            raise HTTPException(409, "No valid plan to approve.")
        try:
            result = decide(row, decision)
        except StateConflict:
            raise
        except Exception:
            current = get_incident_by_id(incident_id)[0]
            if decision == "approve" and current["status"] in {"approved_resolved", "reported"}:
                return JSONResponse({"message": "Approval saved. Refresh to check the report.",
                                     "status": current["status"]}, 202)
            if decision == "reject" and current["status"] == "rejected":
                return {"message": "Incident rejected", "status": "rejected"}
            raise
        expected = "reported" if decision == "approve" else "rejected"
        if result.get("status") != expected:
            raise StateConflict()
        return {"message": "Incident approved" if decision == "approve" else "Incident rejected",
                "state": result}


@app.post("/incidents/{incident_id}/approve", dependencies=[Depends(require_operator)])
def approve(incident_id: int, x_plan_version: str | None = Header(default=None)):
    return record_decision(incident_id, "approve", x_plan_version)


@app.post("/incidents/{incident_id}/reject", dependencies=[Depends(require_operator)])
def reject(incident_id: int, x_plan_version: str | None = Header(default=None)):
    return record_decision(incident_id, "reject", x_plan_version)
