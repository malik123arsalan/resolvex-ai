"""Optional retrieval. Index only after the durable report is saved."""
import os
from functools import lru_cache

from agents.runtime import log


@lru_cache(maxsize=1)
def collection():
    import chromadb
    client = chromadb.PersistentClient(path=os.getenv("CHROMA_PATH", "./chroma_data"))
    return client.get_or_create_collection(name="incidents")


def lookup(query):
    if os.getenv("ENABLE_HISTORY", "false").lower() != "true":
        return "History disabled."
    try:
        index = collection()
        if index.count():
            results = index.query(query_texts=[query], n_results=1,
                                  where={"kind": "reported"})
            if results["distances"][0] and results["distances"][0][0] <= 1.0:
                return "Past simulation, not current evidence: " + results["documents"][0][0][:1200]
    except Exception as exc:
        log.warning("History unavailable (%s)", type(exc).__name__)
    return "No matching completed case available."


def remember(incident_id, report):
    if os.getenv("ENABLE_HISTORY", "false").lower() != "true":
        return
    try:
        collection().upsert(documents=[report.model_dump_json()],
                            ids=[f"report_{incident_id}"], metadatas=[{"kind": "reported"}])
    except Exception as exc:
        log.warning("History indexing skipped (%s)", type(exc).__name__)
