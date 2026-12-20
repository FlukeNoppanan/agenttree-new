# Changelog

All notable changes to AgentTree Studio are documented in this file.

## 0.1.0 - 2026-12-20

### Core Application & UX
- **Chat-First UI & Primary Assistant**: Added user-facing chat workspace with conversation persistence, PDF/file attachments, Primary Assistant selection, and seamless navigation to Studio tools.
- **AI Team Architect**: Added multi-stage team generation workflow producing Root/Manager/Specialist blueprints with tool/skill assignments, review checkpoints, and draft approval.
- **Visual Builder & Guided Wizard**: Unified tree authoring with drag-and-drop canvas, hierarchy validation, shared Tool/MCP nodes, templates, and backend-authoritative readiness checks.

### APIs, Runtime & Reliability
- **Public API V1 / V2 / V3**: Added synchronous (V1), background/SSE (V2), and conversation-aware concurrent (V3, documented in `docs/public-api-v3.openapi.json`) public APIs with API key authentication, incoming webhooks, and result destinations.
- **Core Runtime Integration (`0.2.3rc3`)**: Bundled checksummed `agenttree-0.2.3rc3` wheel with durable tool invocation events, PID 1 crash-recovery journal hardening, SQLite WAL/lock-retry concurrency fixes, and deterministic `hierarchical_deep` revision handling.
- **Tool & Secret Reliability**: Fixed null-delete edge case in `secret_service.py` and ensured Architect-assigned tools bind and record durable invocations in execution traces.

### Production Hardening & Operations
- **Production Compose (`compose.prod.yaml`)**: Added hardened production Docker Compose stack using Nginx-served frontend (`frontend/Dockerfile.railway`), `AGENTTREE_STUDIO_SECURE_COOKIES=true`, and fail-fast environment variable requirements.
- **Security Guards & Proxy Rate Limiting**: Extended fail-fast startup validation across all production deployment modes (`production`, `prod`, `railway`), added dynamic `resolve_cors_origins()`, and added opt-in trusted proxy `X-Forwarded-For` client IP resolution (`AGENTTREE_STUDIO_TRUST_PROXY_HEADERS`, default `false`).
- **Storage Maintenance (`scripts/prune_runtime_db.py`)**: Added retention pruning and `VACUUM` CLI with read-only `--dry-run` mode for managing `data/runtime.sqlite3` growth.

### Experimental / NOT CERTIFIED
- **Self-Learning (AKAA / RKSA)** and **Million-Record ANN Retrieval** remain **Experimental / NOT CERTIFIED** for production workloads.
