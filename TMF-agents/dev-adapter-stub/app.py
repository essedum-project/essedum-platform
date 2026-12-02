"""DEV-ONLY Adapter + Fabric stand-in.

Implements the calls the Triaging Agent makes to the Adapter so registration can
be exercised end to end WITHOUT the real GCP Adapter / Agent Fabric:

  POST   /register              {agent_card, fabric_profile} -> {kid, agent_id}
  GET    /agents                list registered agents (inspection aid)
  GET    /agents/{id}/status    {"status": "active"}
  DELETE /agents/{id}
  GET    /healthz

It does NOT sign cards (no JWS), does NOT use mTLS, and does NOT talk to the
real Fabric. State is in memory. Never use it as the production Adapter.
"""
import re
import uuid

from fastapi import FastAPI, HTTPException, Request

app = FastAPI(title="TMF dev adapter stub (not for production)")
_agents: dict[str, dict] = {}


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "agent"


@app.get("/healthz")
def healthz() -> dict:
    return {"status": "ok", "mode": "dev-stub"}


@app.post("/register")
async def register(request: Request) -> dict:
    body = await request.json()
    card = body.get("agent_card") or {}
    if not card.get("name"):
        raise HTTPException(400, "agent_card.name is required")
    # Idempotent per agent name, like a real registry would key on identity.
    for aid, rec in _agents.items():
        if rec["card"].get("name") == card["name"]:
            rec.update(card=card, fabric_profile=body.get("fabric_profile"))
            return {"kid": rec["kid"], "agent_id": aid, "status": "active"}
    agent_id = f"agent-{uuid.uuid4().hex[:8]}"
    kid = f"infosys--{_slug(card['name'])}-{uuid.uuid4().hex[:8]}"
    _agents[agent_id] = {"kid": kid, "card": card,
                         "fabric_profile": body.get("fabric_profile")}
    return {"kid": kid, "agent_id": agent_id, "status": "active"}


@app.get("/agents")
def list_agents() -> list[dict]:
    return [{"agent_id": a, "kid": r["kid"], "name": r["card"].get("name"),
             "url": (r["card"].get("supported_interfaces") or [{}])[0].get("url")}
            for a, r in _agents.items()]


@app.get("/agents/{agent_id}/status")
def status(agent_id: str) -> dict:
    if agent_id not in _agents:
        raise HTTPException(404, "unknown agent_id")
    return {"status": "active", "agent_id": agent_id, "kid": _agents[agent_id]["kid"]}


@app.delete("/agents/{agent_id}")
def delete(agent_id: str) -> dict:
    if _agents.pop(agent_id, None) is None:
        raise HTTPException(404, "unknown agent_id")
    return {"status": "deleted", "agent_id": agent_id}
