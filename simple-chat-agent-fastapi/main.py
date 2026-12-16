"""
Simple text-to-text chat agent served with FastAPI.

Local run:
    $env:ANTHROPIC_API_KEY="your-key"
    python main.py                    # or: uvicorn main:app --reload

Endpoints: POST /chat, DELETE /chat/{session_id}, GET /healthz,
           GET /.well-known/agent.json, docs at /docs
"""
import os
import uuid

import uvicorn
from anthropic import Anthropic
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

MODEL = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5-5")
SYSTEM_PROMPT = os.getenv(
    "SYSTEM_PROMPT",
    "You are a friendly, helpful assistant. Hold a natural conversation and "
    "answer every question clearly and concisely.",
)
PORT = int(os.getenv("AGENT_PORT", "8000"))
PUBLIC_AGENT_URL = os.getenv("PUBLIC_AGENT_URL", f"http://127.0.0.1:{PORT}")
MAX_TURNS = int(os.getenv("MAX_TURNS", "20"))  # messages of history kept per session

app = FastAPI(title="Simple Chat Agent")

_client: Anthropic | None = None


def get_client() -> Anthropic:
    """Create the client lazily so the app (and /healthz) starts without a key."""
    global _client
    if _client is None:
        if not os.getenv("ANTHROPIC_API_KEY"):
            raise HTTPException(status_code=503, detail="ANTHROPIC_API_KEY is not set")
        _client = Anthropic()
    return _client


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
    client = get_client()
    session_id = req.session_id or str(uuid.uuid4())
    history = sessions.setdefault(session_id, [])
    history.append({"role": "user", "content": req.message})

    # The API requires the first message to be from the user.
    window = history[-MAX_TURNS:]
    while window and window[0]["role"] != "user":
        window = window[1:]

    try:
        resp = client.messages.create(
            model=MODEL,
            max_tokens=1024,
            system=SYSTEM_PROMPT,
            messages=window,
        )
    except Exception as exc:
        history.pop()  # don't keep a user turn that got no answer
        raise HTTPException(status_code=502, detail=f"LLM call failed: {exc}")

    reply = "".join(b.text for b in resp.content if b.type == "text")
    history.append({"role": "assistant", "content": reply})
    del history[:-MAX_TURNS]  # bound memory use
    return ChatResponse(session_id=session_id, reply=reply)


@app.delete("/chat/{session_id}")
def reset(session_id: str) -> dict:
    """Forget a conversation."""
    sessions.pop(session_id, None)
    return {"status": "cleared", "session_id": session_id}


@app.get("/healthz")
def healthz() -> dict:
    return {"status": "ok", "model": MODEL, "llm_configured": bool(os.getenv("ANTHROPIC_API_KEY"))}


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
