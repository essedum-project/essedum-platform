# Auto-Approver Manual

Automatically approves pending HITL plan approvals without any UI interaction.
Use this when the team is offline and you don't want flows stuck at the approval stage.

---

## Turn ON

```bash
cd /home/ubuntu/TMF/GIT/TMF/agent_proxy
nohup /home/ubuntu/TMF/venv/bin/python3 auto_approver.py >> auto_approver.out 2>&1 &
echo "Started PID=$!"
```

## Turn OFF

```bash
kill $(pgrep -f auto_approver.py)
```

## Check if running

```bash
pgrep -a -f auto_approver.py
```

If it prints a PID + path → it is running.
If it prints nothing → it is not running.

## Watch live logs

```bash
tail -f /home/ubuntu/TMF/GIT/TMF/agent_proxy/auto_approver.out
```

---

## What it does

- Polls `GET /api/approvals/pending` on agent_proxy every 15 seconds
- For each pending execution found, calls `POST /executions/{id}/resume` with `status: approved`
- Agent_proxy forwards the approval to the agent gateway and marks the DB row as `approved`
- If the gateway says the execution is already processed (400) it skips silently

## Configuration (optional env vars)

| Variable        | Default                  | Description                        |
|-----------------|--------------------------|------------------------------------|
| `PROXY_BASE`    | `http://localhost:8082`  | agent_proxy base URL               |
| `POLL_INTERVAL` | `15`                     | seconds between polls              |

Example with custom poll interval:

```bash
POLL_INTERVAL=30 nohup /home/ubuntu/TMF/venv/bin/python3 auto_approver.py >> auto_approver.out 2>&1 &
```

---

## Notes

- Safe to run alongside normal UI approvals — if a user approves from the UI first, the auto-approver will get a 400 from the gateway on its next poll and skip that execution
- Does not require restart of agent_proxy
- Logs are appended to `auto_approver.out` in the same directory
