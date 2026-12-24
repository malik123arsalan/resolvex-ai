"""Shared clients and guarded writes. Never log provider bodies or incident text."""
import logging
import os
from functools import lru_cache

from dotenv import load_dotenv
from groq import Groq
from supabase import create_client

load_dotenv()
log = logging.getLogger("resolvex")


@lru_cache(maxsize=1)
def db():
    return create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_KEY"])


@lru_cache(maxsize=1)
def model():
    return Groq(api_key=os.environ["GROQ_API_KEY"], timeout=18, max_retries=1)


class StateConflict(Exception):
    """Another worker already changed this record."""


def transition(state, status, **fields):
    """Compare and set on both incident identity and expected status."""
    result = (db().table("incident_log").update({"status": status, **fields})
              .eq("id", state["id"]).eq("thread_id", state["thread_id"])
              .eq("status", state["status"]))
    if state["status"] == "pending_approval":
        for key in ("fix_plan", "risk_level"):
            if state.get(key) is not None:
                result = result.eq(key, state[key])
    result = result.execute()
    if not result.data:
        raise StateConflict()
    return {"status": status, **fields}


def failed(state, status, error):
    log.warning("Incident %s: %s (%s)", state["id"], status, type(error).__name__)
    return transition(state, status)
