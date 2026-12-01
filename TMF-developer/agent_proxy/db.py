"""agent_proxy.db — async PostgreSQL layer for kid -> agent URL routing.

Table schema:

    CREATE TABLE IF NOT EXISTS agents (
        kid           TEXT PRIMARY KEY,
        name          TEXT NOT NULL,
        internal_url  TEXT NOT NULL,
        agent_id      TEXT,
        status        TEXT NOT NULL DEFAULT 'ACTIVE',
        registered_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        metadata      JSONB
    );

Usage:
    pool = await create_pool(dsn)
    await init_schema(pool)
    await upsert_agent(pool, kid=..., name=..., internal_url=...)
    url = await get_agent_url(pool, kid)
"""

from __future__ import annotations

import logging
from typing import Any

import asyncpg

logger = logging.getLogger(__name__)


_SCHEMA = """
CREATE TABLE IF NOT EXISTS agents (
    kid           TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    internal_url  TEXT NOT NULL,
    agent_id      TEXT,
    status        TEXT NOT NULL DEFAULT 'ACTIVE',
    registered_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    metadata      JSONB
);

CREATE TABLE IF NOT EXISTS historical_conversations (
    task_id       TEXT,
    context_id    TEXT,
    message_id    TEXT,
    state         TEXT,
    query         TEXT,
    response      JSONB,
    req_type      TEXT NOT NULL,
    kid           TEXT,
    agent_id      TEXT,
    agent_status  TEXT,
    timestamp     TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Additive migration: ensure new columns exist on pre-existing tables.
ALTER TABLE historical_conversations ADD COLUMN IF NOT EXISTS kid          TEXT;
ALTER TABLE historical_conversations ADD COLUMN IF NOT EXISTS agent_id     TEXT;
ALTER TABLE historical_conversations ADD COLUMN IF NOT EXISTS agent_status TEXT;

CREATE TABLE IF NOT EXISTS execution_history (
    context_id        TEXT PRIMARY KEY,
    task_id           TEXT,
    kid               TEXT,
    agent_id          TEXT,
    execution_status  TEXT,
    timestamp         TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Approval tracking: written when a HITL awaiting_approval frame is emitted
-- (approval_status='pending') and updated to 'approved' when the UI approves.
-- This table is the authoritative source for the notification bell.
CREATE TABLE IF NOT EXISTS execution_approvals (
    execution_id      TEXT PRIMARY KEY,
    context_id        TEXT,
    kid               TEXT,
    task_id           TEXT,
    interrupt_reason  TEXT,
    approval_status   TEXT NOT NULL DEFAULT 'pending',
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
"""


async def create_pool(dsn: str, min_size: int = 1, max_size: int = 5) -> asyncpg.Pool:
    """Create a connection pool. Raises if DB unreachable."""
    pool = await asyncpg.create_pool(dsn=dsn, min_size=min_size, max_size=max_size)
    logger.info("Created Postgres pool (min=%d max=%d)", min_size, max_size)
    return pool


async def init_schema(pool: asyncpg.Pool) -> None:
    async with pool.acquire() as conn:
        await conn.execute(_SCHEMA)
    logger.info("Ensured `agents` table exists")


async def upsert_agent(
    pool: asyncpg.Pool,
    *,
    kid: str,
    name: str,
    internal_url: str,
    agent_id: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> None:
    """Insert or update an agent registration."""
    import json
    metadata_json = json.dumps(metadata) if metadata is not None else None
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO agents (kid, name, internal_url, agent_id, status, metadata)
            VALUES ($1, $2, $3, $4, 'ACTIVE', $5::jsonb)
            ON CONFLICT (kid) DO UPDATE SET
                name         = EXCLUDED.name,
                internal_url = EXCLUDED.internal_url,
                agent_id     = COALESCE(EXCLUDED.agent_id, agents.agent_id),
                status       = 'ACTIVE',
                updated_at   = NOW(),
                metadata     = COALESCE(EXCLUDED.metadata, agents.metadata)
            """,
            kid, name, internal_url, agent_id, metadata_json,
        )


async def get_agent_url(pool: asyncpg.Pool, kid: str) -> str | None:
    """Return the internal URL for an ACTIVE agent with this kid, or None."""
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT internal_url FROM agents WHERE kid = $1 AND status = 'ACTIVE'",
            kid,
        )
    return row["internal_url"] if row else None


async def get_agent_by_url(pool: asyncpg.Pool, internal_url: str) -> dict[str, Any] | None:
    """Look up an agent registration by its internal_url. Returns the most
    recently updated row (any status), or None if none exists.

    Used by agent.py at startup to decide whether to re-register with Fabric:
      - ACTIVE row -> reuse existing kid, skip Fabric registration
      - INACTIVE row -> re-register (upsert will flip status back to ACTIVE)
      - None        -> first-time registration
    """
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """SELECT kid, name, internal_url, agent_id, status,
                      registered_at, updated_at, metadata
               FROM agents
               WHERE internal_url = $1
               ORDER BY updated_at DESC
               LIMIT 1""",
            internal_url,
        )
    return dict(row) if row else None


async def list_agents(pool: asyncpg.Pool) -> list[dict[str, Any]]:
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """SELECT kid, name, internal_url, agent_id, status,
                      registered_at, updated_at, metadata
               FROM agents ORDER BY registered_at DESC"""
        )
    return [dict(r) for r in rows]


async def delete_agent(pool: asyncpg.Pool, kid: str) -> bool:
    """Hard delete by kid. Returns True if a row was removed."""
    async with pool.acquire() as conn:
        result = await conn.execute("DELETE FROM agents WHERE kid = $1", kid)
    # asyncpg returns command tag like 'DELETE 1'
    return result.endswith(" 1")


async def deactivate_agent(pool: asyncpg.Pool, kid: str) -> bool:
    """Soft delete: mark INACTIVE so it stops routing but row stays for audit."""
    async with pool.acquire() as conn:
        result = await conn.execute(
            "UPDATE agents SET status='INACTIVE', updated_at=NOW() WHERE kid=$1",
            kid,
        )
    return result.endswith(" 1")


async def mark_history_agent_status(pool: asyncpg.Pool, kid: str, new_status: str) -> int:
    """Bulk-update agent_status on every historical_conversations row for this kid.

    Used after deregister/deactivate so audit rows reflect the agent's final
    lifecycle state (e.g. 'DEREGISTERED' or 'INACTIVE') instead of the
    snapshotted 'ACTIVE' value taken at request time. Returns row count.
    """
    async with pool.acquire() as conn:
        result = await conn.execute(
            "UPDATE historical_conversations SET agent_status=$2 WHERE kid=$1",
            kid, new_status,
        )
    # asyncpg returns 'UPDATE <n>'
    try:
        return int(result.split()[-1])
    except (ValueError, IndexError):
        return 0


async def insert_conversation(
    pool: asyncpg.Pool,
    *,
    task_id: str | None,
    context_id: str | None,
    message_id: str | None,
    state: str | None,
    query: str | None,
    response: Any,
    req_type: str,
    kid: str | None = None,
    agent_id: str | None = None,
    agent_status: str | None = None,
) -> None:
    """Append one row to historical_conversations.

    `response` is JSON-serialised before insert (stored as JSONB).
    `timestamp` is auto-populated by Postgres DEFAULT NOW().
    `kid` / `agent_id` / `agent_status` are snapshotted at request time so the
    audit row survives even after the agent is deregistered (deleted from
    `agents`).
    """
    import json
    response_json = json.dumps(response) if response is not None else None
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO historical_conversations
                (task_id, context_id, message_id, state, query, response,
                 req_type, kid, agent_id, agent_status)
            VALUES ($1, $2, $3, $4, $5, $6::jsonb, $7, $8, $9, $10)
            """,
            task_id, context_id, message_id, state, query, response_json,
            req_type, kid, agent_id, agent_status,
        )


async def upsert_execution_history(
    pool: asyncpg.Pool,
    *,
    context_id: str,
    task_id: str | None = None,
    kid: str | None = None,
    agent_id: str | None = None,
    execution_status: str | None = None,
) -> None:
    """Upsert one row in execution_history keyed by context_id.

    Used for a per-context view of agent execution progress (submitted ->
    running -> completed). Each stream frame updates the same row so there
    is exactly one row per context_id.
    """
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO execution_history
                (context_id, task_id, kid, agent_id, execution_status, timestamp)
            VALUES ($1, $2, $3, $4, $5, NOW())
            ON CONFLICT (context_id) DO UPDATE SET
                task_id          = EXCLUDED.task_id,
                kid              = EXCLUDED.kid,
                agent_id         = EXCLUDED.agent_id,
                execution_status = EXCLUDED.execution_status,
                timestamp        = NOW()
            """,
            context_id, task_id, kid, agent_id, execution_status,
        )


async def get_latest_execution_status_by_kid(
    pool: asyncpg.Pool,
    *,
    kid: str,
) -> dict[str, Any] | None:
    """Fetch context_id + execution_status of the most recently updated
    execution_history row for this kid. Returns None if no row exists."""
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """SELECT context_id, execution_status
               FROM execution_history
               WHERE kid = $1
               ORDER BY timestamp DESC
               LIMIT 1""",
            kid,
        )
    return dict(row) if row else None


async def list_all_execution_history(
    pool: asyncpg.Pool,
    *,
    context_id: str | None = None,
    task_id: str | None = None,
    kid: str | None = None,
    agent_id: str | None = None,
    execution_status: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[dict[str, Any]]:
    """Fetch execution_history rows, newest first.

    Optional filters: context_id / task_id / kid / agent_id / execution_status.
    Pagination: limit (default 100), offset (default 0).
    """
    conditions: list[str] = []
    params: list[Any] = []
    if context_id is not None:
        params.append(context_id)
        conditions.append(f"context_id = ${len(params)}")
    if task_id is not None:
        params.append(task_id)
        conditions.append(f"task_id = ${len(params)}")
    if kid is not None:
        params.append(kid)
        conditions.append(f"kid = ${len(params)}")
    if agent_id is not None:
        params.append(agent_id)
        conditions.append(f"agent_id = ${len(params)}")
    if execution_status is not None:
        params.append(execution_status)
        conditions.append(f"execution_status = ${len(params)}")
    where_clause = ("WHERE " + " AND ".join(conditions)) if conditions else ""

    params.append(limit)
    limit_idx = f"${len(params)}"
    params.append(offset)
    offset_idx = f"${len(params)}"

    query = f"""
        SELECT context_id, task_id, kid, agent_id,
               execution_status, timestamp
        FROM execution_history
        {where_clause}
        ORDER BY timestamp DESC
        LIMIT {limit_idx} OFFSET {offset_idx}
    """
    async with pool.acquire() as conn:
        rows = await conn.fetch(query, *params)
    out: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        ts = d.get("timestamp")
        if ts is not None:
            d["timestamp"] = ts.isoformat()
        out.append(d)
    return out


async def get_recent_executions(
    pool: asyncpg.Pool,
    *,
    minutes: int = 30,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """Fetch recent user-facing executions from historical_conversations.

    The conversation table is the source of truth for what the UI can replay.
    One row is returned per A2A context_id touched in the requested window.
    """
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT
                context_id AS execution_id,
                context_id,
                (ARRAY_AGG(task_id ORDER BY timestamp DESC))[1] AS task_id,
                (ARRAY_AGG(kid ORDER BY timestamp DESC))[1] AS kid,
                (ARRAY_AGG(agent_id ORDER BY timestamp DESC))[1] AS agent_id,
                CASE
                    WHEN BOOL_OR(state = 'TASK_STATE_COMPLETED') THEN 'completed'
                    ELSE 'running'
                END AS execution_status,
                MAX(timestamp) AS timestamp
            FROM historical_conversations
            WHERE timestamp > NOW() - ($1::int * INTERVAL '1 minute')
              AND kid IS NOT NULL
              AND context_id IS NOT NULL
            GROUP BY context_id
            ORDER BY timestamp DESC
            LIMIT $2
            """,
            minutes,
            limit,
        )
    out: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        ts = d.get("timestamp")
        if ts is not None:
            d["timestamp"] = ts.isoformat()
        out.append(d)
    return out


async def get_active_context_id(pool: asyncpg.Pool) -> str | None:
    """Most-recently-updated context_id whose execution is still in flight.

    Returns the context_id with execution_status 'submitted' or 'running'
    that was touched most recently. Returns None if no execution is active.
    Used by the live-stream endpoint to pick which conversation to tail.
    """
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """SELECT context_id FROM execution_history
               WHERE execution_status IN ('submitted', 'running')
               ORDER BY timestamp DESC
               LIMIT 1"""
        )
    return row["context_id"] if row else None


async def list_conversations_since(
    pool: asyncpg.Pool,
    *,
    context_id: str,
    since_ts: Any = None,
) -> list[dict[str, Any]]:
    """All historical_conversations rows for one context_id, chronological.

    If `since_ts` is provided, only rows with timestamp > since_ts.
    `response` JSONB is parsed back to dict. `timestamp` is kept as the raw
    datetime so the caller can use it to compute the next `since_ts`.
    """
    import json
    query_parts = [
        "SELECT task_id, context_id, message_id, state, query, response,",
        "       req_type, kid, agent_id, agent_status, timestamp",
        "FROM historical_conversations",
        "WHERE context_id = $1",
    ]
    params: list[Any] = [context_id]
    if since_ts is not None:
        params.append(since_ts)
        query_parts.append(f"AND timestamp > ${len(params)}")
    query_parts.append("ORDER BY timestamp ASC")
    query = "\n".join(query_parts)
    async with pool.acquire() as conn:
        rows = await conn.fetch(query, *params)
    out: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        if isinstance(d.get("response"), str):
            try:
                d["response"] = json.loads(d["response"])
            except (json.JSONDecodeError, TypeError):
                pass
        out.append(d)
    return out


async def list_conversations(
    pool: asyncpg.Pool,
    *,
    task_id: str | None = None,
    req_type: str | None = None,
    state: str | None = None,
    kid: str | None = None,
    agent_id: str | None = None,
    agent_status: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[dict[str, Any]]:
    """Fetch rows from historical_conversations, newest first.

    Optional filters: task_id / req_type / state / kid / agent_id / agent_status.
    Pagination: limit (default 100), offset (default 0).
    `response` is returned as a parsed dict (asyncpg gives JSONB as text).
    """
    import json
    conditions: list[str] = []
    params: list[Any] = []
    if task_id is not None:
        params.append(task_id)
        conditions.append(f"task_id = ${len(params)}")
    if req_type is not None:
        params.append(req_type)
        conditions.append(f"req_type = ${len(params)}")
    if state is not None:
        params.append(state)
        conditions.append(f"state = ${len(params)}")
    if kid is not None:
        params.append(kid)
        conditions.append(f"kid = ${len(params)}")
    if agent_id is not None:
        params.append(agent_id)
        conditions.append(f"agent_id = ${len(params)}")
    if agent_status is not None:
        params.append(agent_status)
        conditions.append(f"agent_status = ${len(params)}")
    where_clause = ("WHERE " + " AND ".join(conditions)) if conditions else ""

    params.append(limit)
    limit_idx = f"${len(params)}"
    params.append(offset)
    offset_idx = f"${len(params)}"

    query = f"""
        SELECT task_id, context_id, message_id, state, query, response,
               req_type, kid, agent_id, agent_status, timestamp
        FROM historical_conversations
        {where_clause}
        ORDER BY timestamp DESC
        LIMIT {limit_idx} OFFSET {offset_idx}
    """
    async with pool.acquire() as conn:
        rows = await conn.fetch(query, *params)
    out: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        # asyncpg returns JSONB as a string by default; parse back to dict.
        if isinstance(d.get("response"), str):
            try:
                d["response"] = json.loads(d["response"])
            except (json.JSONDecodeError, TypeError):
                pass
        # Stringify timestamp for JSON-clean output.
        ts = d.get("timestamp")
        if ts is not None:
            d["timestamp"] = ts.isoformat()
        out.append(d)
    return out


async def upsert_execution_approval(
    pool: asyncpg.Pool,
    *,
    execution_id: str,
    context_id: str | None = None,
    kid: str | None = None,
    task_id: str | None = None,
    interrupt_reason: str | None = None,
    approval_status: str,  # 'pending' | 'approved'
) -> None:
    """Insert or update an execution_approvals row.

    On first call (awaiting_approval frame): inserts with approval_status='pending'.
    On approval (resume 200): updates approval_status='approved', updated_at=NOW().
    The execution_id is the planning-agent execution id (from frame metadata.executionId).
    """
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO execution_approvals
                (execution_id, context_id, kid, task_id, interrupt_reason,
                 approval_status, created_at, updated_at)
            VALUES ($1, $2, $3, $4, $5, $6, NOW(), NOW())
            ON CONFLICT (execution_id) DO UPDATE SET
                approval_status = CASE
                    WHEN execution_approvals.approval_status = 'approved' THEN 'approved'
                    ELSE EXCLUDED.approval_status
                END,
                updated_at = NOW()
            """,
            execution_id, context_id, kid, task_id, interrupt_reason, approval_status,
        )


async def get_pending_approvals(pool: asyncpg.Pool) -> list[dict[str, Any]]:
    """Return all HITL approval entries from the last 30 minutes.

    Returns both 'pending' and 'approved' rows so the UI can show the full
    recent approval history (pending = needs action, approved = already done).
    LEFT JOINs execution_history by both original A2A context_id and resume
    execution_id so the caller can derive a combined status (PENDING_APPROVAL /
    IN_PROGRESS / COMPLETED). Resume rows are preferred when present.
    Ordered newest first.
    """
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT
                ea.execution_id,
                ea.context_id,
                ea.kid,
                ea.task_id,
                ea.interrupt_reason,
                ea.approval_status,
                COALESCE(eh_exec.execution_status, eh_ctx.execution_status) AS execution_status,
                ea.created_at  AS timestamp
            FROM execution_approvals ea
            LEFT JOIN execution_history eh_ctx ON eh_ctx.context_id = ea.context_id
            LEFT JOIN execution_history eh_exec ON eh_exec.context_id = ea.execution_id
            WHERE ea.created_at > NOW() - INTERVAL '30 minutes'
            ORDER BY ea.created_at DESC
            """
        )
    out: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        ts = d.get("timestamp")
        if ts is not None:
            d["timestamp"] = ts.isoformat()
        out.append(d)
    return out


async def get_context_id_for_execution(
    pool: asyncpg.Pool,
    *,
    execution_id: str,
) -> str | None:
    """Resolve a HITL execution_id to its original A2A context_id.

    Recent-execution cards identify the approval/resume execution by UUID, but
    the original triage conversation rows are stored under the A2A context_id.
    """
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT context_id
            FROM execution_approvals
            WHERE execution_id = $1
            LIMIT 1
            """,
            execution_id,
        )
    if not row:
        return None
    return row["context_id"]
