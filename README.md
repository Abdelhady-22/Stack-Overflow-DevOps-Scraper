# Stack Overflow DevOps Scraper

Scrapes DevOps-tagged Stack Overflow Q&A pairs → classifies via rule-based filters + LLM → extracts structured **RAG entries** (JSONL) for a DevOps incident knowledge base.

Question = problem. Accepted answer = fix. Perfect format for RAG.

Supports **OpenAI**, **Anthropic**, and **local Ollama** as LLM providers.

---

## Table of Contents

- [Architecture](#architecture)
- [Prerequisites](#prerequisites)
- [Installation](#installation)
- [Configuration](#configuration)
  - [Stack Overflow API Key](#1-stack-overflow-api-key)
  - [LLM Provider](#2-llm-provider)
  - [Tag Config](#3-tag-config)
  - [Tuning Parameters](#4-tuning-parameters)
- [Running the Pipeline](#running-the-pipeline)
  - [Full Pipeline](#full-pipeline-recommended)
  - [Individual Phases](#individual-phases)
- [Docker Deployment](#docker-deployment)
- [API Quota Strategy](#api-quota-strategy)
- [Output Format](#output-format)
- [Expected Volume](#expected-volume)
- [File Reference](#file-reference)
- [Troubleshooting](#troubleshooting)

---

## Architecture

The scraper runs as a **4-phase pipeline**. Each phase is independently restartable — progress is saved to `so_progress.json` after every batch. If any phase crashes, re-run the same command and it resumes from where it stopped.

```
Phase 1 ─► Phase 2 ─► Phase 3 ─► Phase 4 ─► JSONL output
discover    enrich     classify    extract     (RAG entries)
(Q IDs)    (Q + A)    (rules+LLM) (LLM→JSON)
```

| Phase | What it does | API calls | Time estimate |
|---|---|---|---|
| **Phase 1** | Discovers candidate question IDs per tag | SO API | 30–60 min per tag |
| **Phase 2** | Fetches full question + accepted answer bodies | SO API | 1–2 hours |
| **Phase 3** | Rule-based filters + LLM batch classification | LLM | 1–2 hours |
| **Phase 4** | LLM extraction → structured RAG entries | LLM | 2–4 hours |

---

## Prerequisites

- **Python 3.10+** (3.12 recommended)
- **Stack Overflow API key** (free, strongly recommended — without key: 300 req/day; with key: 10,000 req/day)
- **LLM provider** — one of:
  - [Ollama](https://ollama.ai/) installed locally (free, no API key)
  - OpenAI API key
  - Anthropic API key
- **Docker** (optional, for containerized deployment)

---

## Installation

### Option A: Local Setup

```bash
# 1. Clone the repository
git clone https://github.com/Abdelhady-22/Stack-Overflow-DevOps-Scraper.git
cd Stack-Overflow-DevOps-Scraper

# 2. Create a virtual environment (recommended)
python -m venv venv

# Windows
venv\Scripts\activate

# macOS/Linux
source venv/bin/activate

# 3. Install dependencies
pip install -r requirements.txt

# 4. Install your LLM provider's package (pick one)
pip install openai        # for OpenAI
pip install anthropic     # for Anthropic
# Ollama needs no pip package — install it from https://ollama.ai
```

### Option B: Docker

```bash
docker compose build
```

See [Docker Deployment](#docker-deployment) for details.

---

## Configuration

All configuration is done in **two places**:

| What | Where |
|---|---|
| Pipeline settings (tags, thresholds, LLM models) | `so_config.yaml` |
| Secrets (API keys) | `.env` file or environment variables |

### 1. Stack Overflow API Key

Get a free key to increase your quota from 300 to **10,000 requests/day**:

1. Go to [https://stackapps.com/apps/oauth/register](https://stackapps.com/apps/oauth/register)
2. Fill in any app name, description, and website
3. Copy the **Key** value (not the secret)

**Option A — In config file:**

```yaml
api:
  key: "your_key_here"
```

**Option B — In `.env` file (recommended):**

```bash
cp .env.example .env
```

Then edit `.env`:

```env
SO_API_KEY=your_key_here
```

> **Note:** The env var `SO_API_KEY` takes priority over the config file.

### 2. LLM Provider

Edit the `llm` section in `so_config.yaml`:

#### Ollama (local, free — recommended for testing)

```yaml
llm:
  provider: "ollama"
  ollama_base_url: "http://localhost:11434"
  ollama_classification_model: "llama3.1:8b"
  ollama_extraction_model: "llama3.1:8b"
```

Setup:
```bash
ollama serve                  # start the server
ollama pull llama3.1:8b       # download the model (~4.7 GB)
```

#### OpenAI

```yaml
llm:
  provider: "openai"
  openai_classification_model: "gpt-4o-mini"
  openai_extraction_model: "gpt-4o"
```

Set your API key in `.env`:
```env
OPENAI_API_KEY=sk-...
```

#### Anthropic

```yaml
llm:
  provider: "anthropic"
  anthropic_classification_model: "claude-haiku-4-5-20251001"
  anthropic_extraction_model: "claude-sonnet-4-6"
```

Set your API key in `.env`:
```env
ANTHROPIC_API_KEY=sk-ant-...
```

### 3. Tag Config

The `tags` section in `so_config.yaml` defines which Stack Overflow tags to scrape:

```yaml
tags:
  - name: kubernetes
    category: kubernetes
  - name: docker
    category: infrastructure
  - name: postgresql
    category: database
```

**Default tags (14):** kubernetes, docker, postgresql, redis, nginx, prometheus, github-actions, helm, terraform, elasticsearch, rabbitmq, celery, fastapi, django

### 4. Tuning Parameters

| Setting | Location | Default | Purpose |
|---|---|---|---|
| `llm.provider` | yaml | `ollama` | LLM backend: `ollama` / `openai` / `anthropic` |
| `llm.min_extraction_confidence` | yaml | `7` | Minimum confidence (1-10) for RAG entries |
| `classification.llm_min_confidence` | yaml | `0.70` | LLM confidence threshold for keeping Q&A pairs |
| `classification.batch_size` | yaml | `20` | Pairs per LLM classification batch |
| `discovery.min_question_score` | yaml | `5` | Minimum question upvotes to keep |
| `discovery.from_date` | yaml | `1546300800` | Unix timestamp (2019-01-01) — only newer questions |
| `discovery.max_per_tag` | yaml | `50000` | Max questions per tag (null = unlimited) |
| `classification.min_answer_score` | yaml | `1` | Minimum accepted answer score |
| `api.request_delay` | yaml | `1.0` | Seconds between API calls (don't lower!) |

---

## Running the Pipeline

### Full Pipeline (Recommended)

```bash
# Run all phases in sequence
python so_run_all.py

# Run for a single tag only
python so_run_all.py --tag kubernetes

# Run only specific phases
python so_run_all.py --phases 3 4
```

The orchestrator:
- Runs each phase sequentially
- Stops on the first failure
- Prints a timing summary at the end
- Saves a `so_run_summary.json` file with full run details

### Individual Phases

```bash
# Phase 1 — Discover candidate question IDs
python so_phase1_discover.py
python so_phase1_discover.py --tag kubernetes

# Phase 2 — Fetch full question + accepted answer body
python so_phase2_enrich.py
python so_phase2_enrich.py --tag kubernetes

# Phase 3 — Classify: rule-based + LLM batch
python so_phase3_classify.py
python so_phase3_classify.py --tag kubernetes

# Phase 4 — Extract structured RAG entries via LLM
python so_phase4_extract.py
python so_phase4_extract.py --tag kubernetes
```

> **Safe to restart:** Every script saves progress after each batch. If it crashes, re-run the same command and it continues where it stopped.

---

## Docker Deployment

### Build and Run

```bash
# Build the image
docker compose build

# Run the full pipeline
docker compose up

# Run for a single tag
docker compose run so-scraper python so_run_all.py --tag kubernetes

# Run specific phases
docker compose run so-scraper python so_run_all.py --phases 3 4
```

### Using Ollama with Docker

If using Ollama as the LLM provider inside Docker, update `so_config.yaml`:

```yaml
llm:
  provider: "ollama"
  ollama_base_url: "http://host.docker.internal:11434"  # Docker host
```

---

## API Quota Strategy

With a free API key (10,000 requests/day) and 14 tags:

| Phase | Calls per tag | Total calls |
|---|---|---|
| Phase 1 discovery | ~500 pages × 100 = 50k questions → ~500 calls | 7,000 |
| Phase 2 enrichment | answer batches of 100 → ~500 calls per tag | 7,000 |
| Total | | ~14,000 → **2 days** |

**Tips:**
- Run one tag per day while testing, then run all once quality is confirmed
- The `request_delay: 1.0` keeps you within limits
- The client automatically respects any `backoff` field the API returns
- Without a key: 300 req/day — good for testing one tag only

---

## Output Format

Final RAG entries are saved as JSONL files:

```
so_processed/
  kubernetes/entries.jsonl
  docker/entries.jsonl
  postgresql/entries.jsonl
  ...
```

Each line is one JSON object:

```json
{
  "source": "stackoverflow",
  "source_url": "https://stackoverflow.com/q/12345",
  "source_answer_url": "https://stackoverflow.com/a/67890",
  "problem_signature": "Kubernetes Pod Stuck in Terminating State",
  "problem_description": "Pod remains in Terminating state indefinitely after kubectl delete...",
  "error_indicators": ["Terminating", "DeletionTimestamp"],
  "root_cause": "Finalizer not removed before pod deletion",
  "proposed_fix": "Remove stuck finalizer from pod spec",
  "execution_steps": [
    "kubectl get pod <name> -o json | jq '.metadata.finalizers'",
    "kubectl patch pod <name> -p '{\"metadata\":{\"finalizers\":[]}}' --type=merge"
  ],
  "fix_type": "config",
  "confidence_score": 5,
  "question_score": 127,
  "answer_score": 89
}
```

These entries are designed to be imported directly into a vector database like **Qdrant** for RAG queries.

---

## Expected Volume

| Tag | Est. clean pairs |
|---|---|
| kubernetes | 8,000–12,000 |
| docker | 10,000–15,000 |
| postgresql | 5,000–8,000 |
| redis | 3,000–5,000 |
| nginx | 4,000–6,000 |
| github-actions | 3,000–5,000 |
| helm | 2,000–4,000 |
| terraform | 3,000–5,000 |
| elasticsearch | 4,000–6,000 |
| rabbitmq | 2,000–3,000 |
| prometheus | 1,500–3,000 |
| celery | 1,500–2,500 |
| fastapi | 1,500–2,000 |
| django | 2,000–4,000 |
| **TOTAL** | **~50,000–80,000** |

Combined with GitHub scraper: **~60,000–90,000 total RAG entries**.

---

## File Reference

### Core Modules
| File | Purpose |
|---|---|
| `so_config.py` | Loads `so_config.yaml`, validates all settings, supports `.env` |
| `so_llm.py` | Unified LLM caller with retry logic (OpenAI/Anthropic/Ollama) |
| `so_client.py` | Stack Exchange API wrapper with quota + backoff handling |
| `so_progress.py` | Crash-safe progress tracking via `so_progress.json` |
| `so_logger.py` | Centralized structured logging (console + file) |
| `so_schemas.py` | Pydantic validation models for RAG entries |

### Phase Scripts
| File | Purpose |
|---|---|
| `so_phase1_discover.py` | Pages through SO tags, saves candidate question IDs |
| `so_phase2_enrich.py` | Fetches full question + accepted answer bodies |
| `so_phase3_classify.py` | Rule-based filtering + LLM batch classification |
| `so_phase4_extract.py` | LLM extraction → structured RAG entries |

### Deployment
| File | Purpose |
|---|---|
| `so_run_all.py` | Full pipeline orchestrator |
| `Dockerfile` | Container build definition |
| `docker-compose.yml` | Docker Compose with volume mounts |
| `.env.example` | Template for environment variables |
| `.gitignore` | Git ignore rules for output/secrets |
| `so_config.yaml` | All pipeline settings |
| `requirements.txt` | Python dependencies |

---

## Troubleshooting

### "Config file not found" error
- Make sure `so_config.yaml` is in the same directory as the scripts
- If using Docker, ensure the file is mounted correctly

### SO API 502 errors
- These are common with Stack Exchange — the client retries automatically
- If persistent, increase `api.request_delay` in config

### Quota exhausted (300 req/day without key)
- Get a free API key at [stackapps.com](https://stackapps.com/apps/oauth/register) for 10,000 req/day
- Or set `SO_API_KEY` in `.env`

### LLM timeouts with Ollama
- Ensure Ollama is running: `ollama serve`
- Ensure the model is downloaded: `ollama pull llama3.1:8b`
- For Docker: use `ollama_base_url: "http://host.docker.internal:11434"`

### Pipeline stopped mid-run
- Just re-run the same command — all phases resume from their last checkpoint
- Check `so_progress.json` to see what was completed
- Check `logs/` for detailed error logs

### Schema validation warnings in Phase 4
- Some LLM responses may not meet the minimum quality threshold
- These entries are skipped and logged — not a critical error
- Lower `min_extraction_confidence` in config to keep more entries (default: 7)
