# AgentTree Monorepo (`agenttree-new`)

Hierarchical Multi-Agent Orchestration Platform (`Root → Manager → Specialist`) combining **AgentTree Core** and **AgentTree Studio** in a single monorepo.

## Repository Structure

- **[`Agenttree Core/`](Agenttree%20Core/)** (`v0.2.3rc3`) — Python SDK and domain-agnostic hierarchical multi-agent orchestration framework featuring capability-based routing, bounded review/revision loops, dependency scheduling, context budgeting, provider failover/traffic governance, and Tool/MCP runtime.
- **[`Agenttree-Studio/`](Agenttree-Studio/)** (`v0.1.0`) — Full-stack FastAPI + React/TypeScript web application featuring Chat-First Workspace, Primary Assistant, AI Team Architect, Visual Builder, Guided Wizard, Provider/Model Qualification, Self-Learning Center (AKAA/RKSA + pluggable SearXNG/Brave Search), PostgreSQL + pgvector migrations, and Public APIs `v1` / `v2` / `v3`.

## Quick Start

### 1. Run AgentTree Studio with Docker Compose

```bash
cd Agenttree-Studio
cp .env.example .env
# Edit .env with your encryption key, database password, and optional provider keys
docker compose up -d --build
```

- Frontend UI: `http://127.0.0.1:5173`
- Backend API: `http://127.0.0.1:8000` (health check: `GET /api/health`)

### 2. Local Development & Tests

```bash
# AgentTree Core tests
cd "Agenttree Core"
pytest -q

# AgentTree Studio backend & frontend tests
cd ../Agenttree-Studio
pytest -q
cd frontend && npm test
```

## Documentation

- Core documentation: [`Agenttree Core/README.md`](Agenttree%20Core/README.md) · [`Agenttree Core/docs/`](Agenttree%20Core/docs/)
- Studio documentation: [`Agenttree-Studio/README.md`](Agenttree%20Studio/README.md) · [`Agenttree-Studio/docs/`](Agenttree-Studio/docs/)
- Public API v3 OpenAPI spec: [`Agenttree-Studio/docs/public-api-v3.openapi.json`](Agenttree-Studio/docs/public-api-v3.openapi.json)
