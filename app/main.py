from __future__ import annotations

import json
import logging
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

load_dotenv()

from app.agent import SalesAgent
from app.memory import sanitize_customer_id

_log = logging.getLogger("recall")
STATIC = Path(__file__).parent / "static"
app = FastAPI(title="Recall")
app.mount("/static", StaticFiles(directory=STATIC), name="static")


class ChatRequest(BaseModel):
    customer_id: str = Field(default="acme", min_length=1)
    message: str = Field(min_length=1)


@app.get("/")
def index() -> FileResponse:
    return FileResponse(
        STATIC / "index.html",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/memory/{customer_id}")
def memory_snapshot(customer_id: str) -> dict:
    cid = sanitize_customer_id(customer_id)
    try:
        return SalesAgent().snapshot(cid)
    except Exception:
        _log.exception("Memory snapshot failed")
        raise HTTPException(
            status_code=503,
            detail="Persistent memory is temporarily unavailable.",
        ) from None


@app.post("/chat")
def chat(req: ChatRequest) -> dict:
    cid = sanitize_customer_id(req.customer_id)
    try:
        return SalesAgent().handle(cid, req.message.strip())
    except Exception:
        _log.exception("Chat failed")
        raise HTTPException(
            status_code=503,
            detail="Recall could not complete this recommendation. Try again.",
        ) from None


@app.post("/chat/stream")
def chat_stream(req: ChatRequest) -> StreamingResponse:
    cid = sanitize_customer_id(req.customer_id)
    message = req.message.strip()

    def generate():
        try:
            for event in SalesAgent().handle_events(cid, message):
                yield json.dumps(event) + "\n"
        except Exception:
            _log.exception("Chat stream failed")
            yield json.dumps(
                {
                    "stage": "error",
                    "label": "Recall could not complete this recommendation. Try again.",
                }
            ) + "\n"

    return StreamingResponse(generate(), media_type="application/x-ndjson")


@app.post("/session/reset")
def reset_session() -> dict:
    """Clear the browser chat only. Sibyl SQLite is unchanged."""
    return {"ok": True, "note": "Chat session reset; persistent memory kept."}


@app.exception_handler(HTTPException)
async def http_errors(_, exc: HTTPException) -> JSONResponse:
    detail = exc.detail
    if not isinstance(detail, str):
        detail = "Request could not be completed."
    return JSONResponse(status_code=exc.status_code, content={"detail": detail})
