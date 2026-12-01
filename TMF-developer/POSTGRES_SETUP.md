# PostgreSQL setup for the agent registry

The `agent_proxy` looks up `kid -> internal_url` mappings from a Postgres DB
that lives on `100.88.40.49`. Agents self-register into this DB right after
they get their kid from boyle Fabric.

## 1. Install Postgres on 100.88.40.49

```bash
sudo apt update
sudo apt install -y postgresql postgresql-contrib
sudo systemctl enable --now postgresql
```

## 2. Create the DB user + database

```bash
sudo -u postgres psql <<'SQL'
CREATE USER agentproxy WITH PASSWORD 'agentproxy';
CREATE DATABASE agentproxy OWNER agentproxy;
GRANT ALL PRIVILEGES ON DATABASE agentproxy TO agentproxy;
SQL
```

> ⚠️ Change `agentproxy` to a real password and update `PROXY_DB_DSN` (or the
> hardcoded default in [agent_proxy/main.py](agent_proxy/main.py)) accordingly.

## 3. Allow remote connections from `100.88.40.47` (agent_proxy host)

Edit `/etc/postgresql/16/main/postgresql.conf` (path may vary by version):
```
listen_addresses = '*'
```

Edit `/etc/postgresql/16/main/pg_hba.conf` — add:
```
host    agentproxy    agentproxy    100.88.40.47/32    md5
host    agentproxy    agentproxy    100.88.40.49/32    md5
```

Restart:
```bash
sudo systemctl restart postgresql
```

## 4. Open port 5432 in the VPC SG / firewall

Ensure security group on `100.88.40.49` allows TCP/5432 inbound from the
agent_proxy host (`100.88.40.47`) and from agent hosts that may register
locally (`100.88.40.49` itself).

```bash
sudo ufw allow from 100.88.40.47 to any port 5432 proto tcp
sudo ufw allow from 100.88.40.49 to any port 5432 proto tcp
```

## 5. Verify from 100.88.40.47

```bash
sudo apt install -y postgresql-client
psql 'postgresql://agentproxy:agentproxy@100.88.40.49:5432/agentproxy' -c '\dt'
```

Should print: `Did not find any relations.` (table is created by agent_proxy
on first startup.)

## 6. Restart agent_proxy on 100.88.40.47

Schema (table `agents`) is auto-created by `db.init_schema()` on startup.

```bash
cd /home/ubuntu/TMF/GIT/TMF
git pull origin developer
pip3 install -r agent_proxy/requirements.txt    # picks up asyncpg

sudo kill $(sudo lsof -ti :8082)
cd agent_proxy
nohup python3 main.py > agent_proxy.out 2>&1 &
disown

# Verify
grep "Postgres registry connected" agent_proxy.out
# Should print: Postgres registry connected (100.88.40.49:5432/agentproxy)
```

## 7. Verify the table is created

```bash
psql 'postgresql://agentproxy:agentproxy@100.88.40.49:5432/agentproxy' -c '\d agents'
```

Expected columns: `kid, name, internal_url, agent_id, status, registered_at,
updated_at, metadata`.

## 8. Start the agent and watch it register

On `100.88.40.49`:
```bash
cd /home/ubuntu/TMF/GIT/TMF/proxy_flow
AGENT_PORT=8086 nohup python3 agent.py > agent.out 2>&1 &
disown

# Trigger self-registration with Fabric + agent_proxy
curl -X POST http://localhost:8086/register
```

Expected `agent.out` lines:
```
[AGENT]   Registered via Adapter  kid=infosys--...  agent_id=...
[AGENT]   -> Proxy POST http://100.88.40.47:8082/agents/register  kid=...
[AGENT]   Registered with Proxy  (201) {"status":"registered",...}
```

## 9. Inspect what's registered

From anywhere that can reach the proxy:
```bash
curl http://100.88.40.47:8082/agents | jq .
```

Or directly in SQL:
```bash
psql 'postgresql://agentproxy:agentproxy@100.88.40.49:5432/agentproxy' \
  -c 'SELECT kid, name, internal_url, status FROM agents;'
```

## Adding a 2nd agent later

On the new host (e.g. `100.88.40.50`):
```bash
# Optional overrides
export AGENT_INTERNAL_URL="http://100.88.40.50:8086/a2a"
export PROXY_REGISTER_URL="http://100.88.40.47:8082/agents/register"

cd /home/ubuntu/TMF/GIT/TMF/proxy_flow
AGENT_PORT=8086 nohup python3 agent.py > agent.out 2>&1 &
disown
curl -X POST http://localhost:8086/register
```

That's it. agent_proxy now routes both kids — no restart of the proxy needed.

## Removing an agent

Soft delete (keeps row, stops routing):
```bash
curl -X DELETE http://100.88.40.47:8082/agents/{kid}
```

Hard delete (wipes the row):
```bash
curl -X DELETE "http://100.88.40.47:8082/agents/{kid}?hard=true"
```

## Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| agent_proxy fails to start, `asyncpg.exceptions.InvalidPasswordError` or similar | DB not reachable / wrong creds | `psql` from 100.88.40.47 with the same DSN; fix `pg_hba.conf` or SG |
| `/agents/register` returns 503 | DB pool not initialised (proxy started before DB came up) | Restart agent_proxy |
| `[AGENT] WARNING: proxy registration failed` | agent_proxy unreachable from agent host | Confirm 100.88.40.49 can reach `100.88.40.47:8082` (telnet/curl) |
| Message arrives at agent_proxy but returns 404 `no agent registered with kid=...` | Agent never registered (or was deactivated) | On the agent host, `curl -X POST http://localhost:8086/register` |
| Message arrives at agent_proxy but returns 503 `agent registry DB error` | DB went down after startup | Check Postgres on `:49`; restart if needed |
