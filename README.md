# Cassava Build: AI Content Moderator Agent (AG-01) · v0.2

A standalone AI moderation microservice (pre-launch: the Community Guidelines v2.0 (CT-CB-POL-001) awaits sign-off and the production model is not yet connected). The Cassava Build backend calls it over HTTP whenever someone creates, edits, or reports content, automatically setting content status (`published`, `under_review`, `removed`) based on deterministic rules and LLM reasoning. Moderators utilize the same service to manage review queues, track human overrides, record account actions (strikes) and handle appeals, as set out in the Cassava Build Community Guidelines.

---

## 🌟 Comprehensive System Architecture & Workflow

```
[Platform Backend] ──(HTTP POST /v1/moderate or /v1/reports)──► [Moderation Pipeline]
                                                                    │
           ┌────────────────────────────────────────────────────────┘
           ▼
[Tier-1: Deterministic Rules Engine (`rules.yaml` & `app/rules.py`)]
- Blazing-fast regex & keyword scanning in milliseconds.
- Catches zero-tolerance threats (scams, PII leaks, API keys, adult links, hate speech, dangerous weapons).
           │
           ├─► [Match Found] ──► Immediate Action (`block` or `review`) + Audit Logging
           │
           └─► [No Match] ──► [Tier-2: AI Policy Reasoner (`community_guidelines.md` + Group Rules)]
                               - Sends content, metadata, and group rules to the LLM.
                               - Evaluates context, slang, and multi-lingual nuance.
                               - Returns structured JSON verdict (`violation`, `confidence`, `violations[]`).
                               │
                               ▼
                        [Decision Engine]
                        - Maps confidence against thresholds (`REVIEW_THRESHOLD`, `BLOCK_THRESHOLD`).
                        - Applies `AUTO_BLOCK` mode (`off`, `rules`, `all`). Account actions are never automatic.
                        - Returns platform status (`published`, `under_review`, `removed`), priority, user messages.
                               │
                               ▼
                        [SQLite WAL Audit Store (`app/store.py`)]
                        - Records every AI decision, human review, account action (strike) and appeal.
```

---

## 🔍 Key Subsystems & Capabilities

### 1. Two-Tier Detection Engine
- **Tier 1 (Deterministic Rules Engine)**:
  - Covers 17+ comprehensive rule sets including Job Scams, Advance-Fee Mobile Money Scams (M-Pesa/Momo/Airtel), Phishing/OTP Traps, Payment Card & API Key Leaks, Hate Speech & Tribalism, War Incitement, Dangerous Weapons/Explosives, Suicide/Self-Harm Methods, Adult Content & Pornographic Links (Pornhub, Xvideos, XXX, etc.), Obfuscated L33tspeak Evasion, Terrorist Recruitment, Market Manipulation/Pump-and-Dump, and Forged Identity Documents.
  - Action mappings reconcile enterprise rule actions (`BLOCK_PUBLISH`, `INSTANT_REDACT_AND_WARN`, etc.) with pipeline actions (`block`, `review`).
- **Tier 2 (AI Policy Reasoner)**:
  - Evaluates content against `policy/community_guidelines.md` and group-specific rules (`policy/groups/<group_id>.md`).
  - `media` URLs are accepted but not yet moderated: the production model (gpt-oss-safeguard-20b) reads text only. Images are a backlog item (ShieldGemma 2 + hash matching).
  - Features robust fallback handling (`ON_LLM_FAILURE=review`) to hold content securely if the LLM backend is unreachable.

### 2. Human-in-the-Loop Moderator Workflow
- **Review Queue (`GET /v1/reviews`)**: Filterable queue sorted by the Guidelines v2.0 triage tiers, then oldest: `critical` (P0: threats, self-harm, CSAM/NCII, active malware or phishing), `high` (P1: hate, harassment, scams, impersonation, misinformation, other), `normal` (P2: spam).
- **Resolution (`POST /v1/reviews/{id}/resolve`)**: Moderators `approve` or `remove` content, optionally with an `account_action` (`warning`, `restriction` 7 days, `suspension` 30 days, `ban`). Each counts as a strike for 90 days unless the moderator says otherwise; removal on its own is not a strike.
- **Content Edits & Superseding**: When content is edited or re-reported (`is_edit`), pending review items for older versions are automatically marked as `superseded`.
- **Member standing (`GET /v1/users/{user_id}/standing`)**: Active strikes and a suggested next step: the standard ladder (warning → 7-day restriction → 30-day suspension → ban), raised to the category's typical floor from Guidelines v2.0 Table 4.1 (e.g. sexual content → ban, scams → suspension) when `?category=` is given or when viewing a decision. Self-harm flags suggest support, not a sanction. Also shows how many of the member's reports in the last 90 days were dismissed (false or retaliatory reporting is a violation, section 7.2). Moderators may depart from any suggestion. There is no automatic shadow-ban: the Community Guidelines leave enforcement to reviewers.
- **Appeals**: The author can appeal a removal or account action within 30 days (`POST /v1/decisions/{id}/appeal`). Moderators work `GET /v1/appeals` and `POST /v1/appeals/{id}/resolve`; a different reviewer decides where possible, a reversal restores the content and lifts the strike, and decisions on appeal are final.
- **Platform webhook**: Review and appeal outcomes are pushed to `WEBHOOK_URL` after the response, retried and logged, and signed with `WEBHOOK_SECRET` (`X-Cassava-Signature: sha256=…`).

---

## 📊 Requirement Coverage (Tracker AG-01)

| Req | Requirement | Implementation Details |
|---|---|---|
| R01 | Review posts, comments, replies & user content | `content_type`: post, project, comment, reply, message, group, event, job_post, profile. Edits re-checked (`is_edit`). |
| R02 | Detect inappropriate, abusive, harmful content | LLM policy reasoner evaluates against `policy/community_guidelines.md`. |
| R03 | Spam, harassment, hate speech & prohibited content | 9 categories, identical to the report reasons in the Community Guidelines: spam, harassment, hate, violence, sexual_content, scam, impersonation, misinformation, other. |
| R04 | Flag violating or potentially violating content | Confidence ≥ `REVIEW_THRESHOLD` flagged for review. |
| R05 | Flagged content automatically set to Under Review | Response `status: "under_review"`. With `AUTO_BLOCK=off` (default), AI flags rather than auto-removes. |
| R06 | Reasons and structured classification | `violations[]` with category, rule ID, one-line explanation, and confidence score. |
| R07 | Human moderator review and intervention | Prioritized review queue, approve/remove actions, and AI overturn tracking. |
| R08 | Audit trails & logs | SQLite WAL storage linking AI decisions, human reviews, appeals, and history per content item. |
| R09 | Configurable & reloadable policies | Text-based rules, group overrides, dynamic reloading without restarts, and `.env` thresholds. |

---

## 🚀 API Endpoints

All requests require an `X-API-Key` header (`MODERATION_API_KEYS` vs `MODERATOR_API_KEYS`).

### Platform Endpoints
- `POST /v1/moderate`: Check new or edited content before publication.
- `POST /v1/reports`: Member reported content -> AI assessment + review queue entry.
- `POST /v1/decisions/{decision_id}/appeal`: The author appeals a removal or account action (within 30 days).

### Moderator Endpoints
- `GET /v1/reviews`: Under review queue, sorted by priority.
- `GET /v1/decisions/{decision_id}`: Detailed decision info with human reviews.
- `POST /v1/reviews/{decision_id}/resolve`: Approve or remove content, optionally with an `account_action`.
- `GET /v1/appeals`: Appeals queue, oldest first.
- `POST /v1/appeals/{appeal_id}/resolve`: Uphold or reverse an appeal.
- `GET /v1/content/{content_id}/history`: Full audit trail for a content item.
- `GET /v1/stats`: Volumes, queue size, and AI overturn rates.
- `POST /v1/admin/reload-policy`: Reload rules and group policies dynamically.
- `GET /v1/users/{user_id}/standing`: Active strikes and the usual next enforcement step.

---

## 🛠️ Local Development & Testing

```bash
# Install dependencies
pip install -r requirements.txt

# Configure environment (set LLM_BACKEND=mock for testing without GPU)
cp .env.example .env

# Run test suite (70+ tests)
pytest -v

# Run evaluation dataset benchmark
python eval/run_eval.py eval/sample.jsonl --key change-me-platform --show-errors

# Start development server
uvicorn app.main:app --port 8080 --reload
```

---

## 🗄️ Database Architecture & PostgreSQL Migration

### Why We Migrated to PostgreSQL
While **SQLite with WAL mode** is ideal for initial launch volumes, single-process workers, and local unit testing, scaling to **1,000+ concurrent users** and multi-replica production environments requires enterprise-grade relational storage. 

1. **Elimination of Write Contention**: SQLite serializes all write operations at the file level. Under high concurrency (1,000+ simultaneous submissions, reports, and moderator resolutions), write locks cause queuing bottlenecks. PostgreSQL uses advanced **Multi-Version Concurrency Control (MVCC)** and row-level locking to handle thousands of concurrent writes effortlessly.
2. **Horizontal Scaling**: Production deployments run multiple Uvicorn/FastAPI replicas behind a load balancer. PostgreSQL enables all pods to share a centralized, highly available, and replicated state.
3. **Data Integrity & JSONB Support**: PostgreSQL provides strict foreign key constraints, connection pooling via `psycopg`, and native `JSONB` indexing capabilities for complex violation metadata queries.

*Note: The storage layer (`app/store.py`) writes each query once and runs it on SQLite (local work and tests) or PostgreSQL (set `DB_PATH=postgresql://...` and `pip install "psycopg[binary]"`). Before running several replicas, also move the per-user rate limiter (currently in process memory) to a shared store such as Redis.*

---

## 🐳 Deployment & CI/CD

- **Docker**:
  ```bash
  docker build -t cassava-moderator .
  docker run -p 8080:8080 -v /srv/data:/srv/data cassava-moderator
  ```
- **CI/CD Pipeline**: GitHub Actions (`.github/workflows/ci.yml`) automatically runs tests across Python 3.11, 3.12, and 3.13, executes evaluation benchmarks, and validates Docker image builds on every push and pull request.
