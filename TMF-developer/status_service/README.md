# status_service

Simulated site-status backend for network operations. Maintains an in-memory registry of "red" sites. A site not in the registry is considered "green".

## Features

- **Simple REST API** — Set, reset, and query site status
- **In-memory state** — Fast, zero-dependency registry
- **Production-ready** — Type hints, error handling, logging, comprehensive tests
- **Docker-ready** — Includes Dockerfile with health checks
- **FastAPI** — Auto-generated OpenAPI documentation

## Quick Start

### Development

```bash
# Install dependencies
pip install -r requirements.txt

# Run service
uvicorn main:app --host 0.0.0.0 --port 8085 --reload

# View docs
open http://localhost:8085/api/docs
```

### Testing

```bash
# Run all tests
pytest -v

# With coverage
pytest --cov=. --cov-report=html

# Specific test class
pytest tests/test_main.py::TestSiteRegistry -v
```

### Code Quality

```bash
# Type checking
mypy main.py

# Linting
ruff check .

# Formatting
black main.py tests/
```

### Docker

```bash
# Build image
docker build -t status-service:1.0.0 .

# Run container
docker run -p 8085:8085 \
  -e STATUS_LOG_LEVEL=INFO \
  status-service:1.0.0

# Health check
curl http://localhost:8085/healthz
```

## API Endpoints

### Set Site Red
```
POST /site/{site_id}/set
```
Adds the site to the red-set (marks it as red).

**Response (200):**
```json
{
  "site_id": "site-42",
  "status": "red"
}
```

**Error (400):**
```json
{
  "detail": "site_id must be a non-empty string"
}
```

---

### Reset Site Green
```
POST /site/{site_id}/reset
```
Removes the site from the red-set (marks it as green). Idempotent — safe to call multiple times.

**Response (200):**
```json
{
  "site_id": "site-42",
  "status": "green"
}
```

---

### Get Site Status
```
GET /site/{site_id}/status
```
Query the current status of a site.

**Response (200):**
```json
{
  "site_id": "site-42",
  "status": "red"
}
```

Sites not in the red-set return `"status": "green"`.

---

### Health Check
```
GET /healthz
```
Liveness probe.

**Response (200):**
```json
{
  "ok": true
}
```

---

## Configuration

Configure via environment variables (prefix: `STATUS_`) or `.env` file:

| Variable | Default | Description |
|----------|---------|-------------|
| `STATUS_HOST` | `0.0.0.0` | Bind address |
| `STATUS_PORT` | `8085` | Listen port |
| `STATUS_LOG_LEVEL` | `INFO` | Log level: DEBUG, INFO, WARNING, ERROR, CRITICAL |

Example `.env`:
```
STATUS_PORT=8085
STATUS_LOG_LEVEL=DEBUG
```

## Code Structure

```
status_service/
├── main.py                 # Service implementation (production-ready)
├── tests/
│   └── test_main.py       # 40+ comprehensive unit + integration tests
├── requirements.txt        # Python dependencies
├── pyproject.toml         # Project metadata + tool config (pytest, mypy, ruff, black)
├── Dockerfile             # Production Docker image with health check
├── .env.example           # Configuration template
├── .gitignore             # Git ignore patterns
└── README.md              # This file
```

## Testing

**Test Coverage:**
- `SiteRegistry` unit tests (9 tests)
  - Initialization, add/remove sites, status queries
  - Validation and error handling
  - Idempotency guarantees
- API endpoint tests (11 tests)
  - Set, reset, status endpoints
  - Success and error cases
- End-to-end workflows (2 tests)
  - Multi-site scenarios
  - State independence
- Response format validation (2 tests)

**Run tests with coverage:**
```bash
pytest --cov=. --cov-report=html
# Open htmlcov/index.html to view coverage
```

## Design

### In-Memory Registry
- Thread-safe `SiteRegistry` class
- Uses Python `set` for O(1) lookups
- Idempotent set/reset operations
- No database, no persistence (intentional for simulation)

### API Design
- RESTful endpoints following resource-oriented design
- Clear request/response models via Pydantic
- Comprehensive error handling (400, 500)
- OpenAPI 3.0 auto-generated documentation

### Production Considerations
- Full type annotations (mypy strict mode)
- Structured logging with context
- Request validation via Pydantic
- Docker health checks
- Gunicorn for multi-worker deployments
- Configurable via environment (12-factor app compliance)

## Integration

### Docker Compose Example
```yaml
services:
  status_service:
    build: ./status_service
    ports:
      - "8085:8085"
    environment:
      STATUS_LOG_LEVEL: INFO
    healthcheck:
      test: ["CMD", "curl", "-f", "http://localhost:8085/healthz"]
      interval: 10s
      timeout: 5s
      retries: 3
```

### Upstream Integration
When integrating with other services (e.g., `agent_proxy`), call status endpoints:

```python
import httpx

async with httpx.AsyncClient() as client:
    resp = await client.post("http://status_service:8085/site/site-1/set")
    print(resp.json())  # {"site_id": "site-1", "status": "red"}
```

## Deployment

### Local
```bash
python main.py
```

### Production (with Gunicorn)
```bash
gunicorn --workers=4 \
         --worker-class=uvicorn.workers.UvicornWorker \
         --bind=0.0.0.0:8085 \
         main:app
```

### Cloud (Cloud Run, App Engine, etc.)
```bash
docker build -t status-service .
docker push gcr.io/my-project/status-service
# Deploy image
```

## License

MIT

## Support

For issues or questions, contact the Network Operations team.
