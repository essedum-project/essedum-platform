"""
Simple text-to-text chat agent served with FastAPI.

Local run:
    export LITELLM_API_KEY="your-key"
    python main.py                    # or: uvicorn main:app --reload

Endpoints: POST /ask (Agent Playground), POST /chat, DELETE /chat/{session_id}, GET /healthz,
           GET /.well-known/agent.json, docs at /docs
"""
import json
import os
import uuid

import uvicorn
import httpx
from typing import Any

from fastapi import Body, FastAPI, HTTPException
from pydantic import BaseModel, Field

MODEL = os.getenv("LITELLM_MODEL", "gemma4")
LITELLM_BASE_URL = os.getenv(
    "LITELLM_BASE_URL", "http://litellm.aipns.svc.cluster.local:4000/v1"
).rstrip("/")
LLM_TIMEOUT = float(os.getenv("LLM_TIMEOUT_SECONDS", "60"))
MAX_TOKENS = int(os.getenv("MAX_TOKENS", "300"))  # shorter answers return sooner
SYSTEM_PROMPT = os.getenv(
    "SYSTEM_PROMPT",
    "You are a friendly, helpful assistant. Hold a natural conversation and "
    "answer every question clearly and concisely.",
)
PORT = int(os.getenv("AGENT_PORT", "8000"))
PUBLIC_AGENT_URL = os.getenv("PUBLIC_AGENT_URL", f"http://127.0.0.1:{PORT}")
MAX_TURNS = int(os.getenv("MAX_TURNS", "20"))  # messages of history kept per session

app = FastAPI(title="Simple Chat Agent")

# One pooled client: keeps the connection to LiteLLM alive between messages.
http = httpx.Client(timeout=LLM_TIMEOUT)

# In-memory conversation store: session_id -> list of {"role", "content"}
sessions: dict[str, list[dict]] = {}


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=20000)
    session_id: str | None = None  # omit to start a new conversation


class ChatResponse(BaseModel):
    session_id: str
    reply: str


@app.post("/chat", response_model=ChatResponse)
def chat(req: ChatRequest) -> ChatResponse:
    api_key = os.getenv("LITELLM_API_KEY")
    if not api_key:
        raise HTTPException(status_code=503, detail="LITELLM_API_KEY is not set")
    session_id = req.session_id or str(uuid.uuid4())
    history = sessions.setdefault(session_id, [])
    history.append({"role": "user", "content": req.message})

    # The API requires the first message to be from the user.
    window = history[-MAX_TURNS:]
    while window and window[0]["role"] != "user":
        window = window[1:]

    try:
        resp = http.post(
            f"{LITELLM_BASE_URL}/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"},
            json={
                "model": MODEL,
                "max_tokens": MAX_TOKENS,
                "messages": [{"role": "system", "content": SYSTEM_PROMPT}, *window],
            },
        )
        resp.raise_for_status()
        reply = resp.json()["choices"][0]["message"]["content"] or ""
    except Exception as exc:
        history.pop()  # don't keep a user turn that got no answer
        raise HTTPException(status_code=502, detail=f"LLM call failed: {exc}")

    history.append({"role": "assistant", "content": reply})
    del history[:-MAX_TURNS]  # bound memory use
    return ChatResponse(session_id=session_id, reply=reply)


@app.post("/ask")
def ask(payload: Any = Body(...)) -> dict:
    """Agent Playground entry point.

    The playground posts either a bare JSON string ("Hi") or a JSON object, and
    reads `answer` from the reply.
    """
    session_id = None
    if isinstance(payload, dict):
        session_id = payload.get("session_id")
        message = next(
            (payload[k] for k in ("message", "question", "input", "query", "text") if payload.get(k)),
            None,
        )
        if message is None:
            message = json.dumps(payload)
    else:
        message = str(payload)
    if not message.strip():
        raise HTTPException(status_code=422, detail="Empty message")
    result = chat(ChatRequest(message=message[:20000], session_id=session_id))
    return {"answer": result.reply, "session_id": result.session_id}


@app.delete("/chat/{session_id}")
def reset(session_id: str) -> dict:
    """Forget a conversation."""
    sessions.pop(session_id, None)
    return {"status": "cleared", "session_id": session_id}


@app.get("/healthz")
def healthz() -> dict:
    return {"status": "ok", "model": MODEL, "llm_configured": bool(os.getenv("LITELLM_API_KEY"))}


@app.get("/.well-known/agent.json")
def agent_card() -> dict:
    return {
        "name": "SimpleChatAgent",
        "description": "General-purpose text-to-text conversational agent.",
        "version": "1.0.0",
        "url": PUBLIC_AGENT_URL,
        "capabilities": ["chat"],
        "endpoints": {"chat": "/chat", "health": "/healthz"},
        "input_modes": ["text"],
        "output_modes": ["text"],
    }


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=PORT)
