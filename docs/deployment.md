# Deployment & Operations Guide

ReconPilot is a single-process Python application (`api/app.py`) that serves both the FastAPI backend and the static frontend (`web/`) backed by local SQLite (`db/reconpilot.db`). No separate frontend server, external database, or Dockerfile is required.

---

## 1. Local Startup (Single Command)

From the project root:

```bash
./run_web.sh
```

`run_web.sh` automatically:
1. Activates `.venv/bin/activate` if present.
2. Sets `PYTHONPATH` to the repo root.
3. Initializes SQLite (`python -m db.database`).
4. Imports the benchmark dataset (`python scripts/import_benchmark.py`).
5. Runs reconciliation (`python -m src.db_reconciliation`).
6. Starts `uvicorn api.app:app --reload --port 8000`.

---

## 2. Free Render Deployment

1. Push the repository to GitHub (ensure `.env` is not committed).
2. On [render.com](https://render.com), create **New → Web Service**, connect the repo, choose **Python 3**, and select **Free**.
3. Configure:
   - **Root Directory:** *(leave blank)*
   - **Build Command:**
     ```bash
     pip install -r requirements.txt
     ```
   - **Start Command:**
     ```bash
     python -m db.database && python scripts/import_benchmark.py && python -m src.db_reconciliation && uvicorn api.app:app --host 0.0.0.0 --port ${PORT:-8000}
     ```
   - **Health Check Path:** `/health`
4. Add Environment Variables:
   - `GEMINI_API_KEY` = your Google AI Studio key
   - `GEMINI_MODEL` = `gemini-2.5-flash-lite` *(recommended over `gemini-3.1-flash-lite` to avoid 503 demand spikes)*
   - `USE_LIVE_LLM` = `true`
   - `LLM_PROVIDER` = `gemini`
   - `MERCHANT_ID` = `merchant_demo`

> **Razorpay Config:** Not required when using synthetic/CSV data. `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, and `RAZORPAY_WEBHOOK_SECRET` can remain unset or placeholder values.

### Keeping Render Free Awake

Render Free instances spin down after 15 minutes of inactivity. Point a free uptime monitor (such as **UptimeRobot** or **cron-job.org**) at:

```text
https://<your-service>.onrender.com/health
```

every 5–10 minutes. `/health` accepts both `GET` and `HEAD` requests and performs a lightweight `SELECT 1` SQLite check.

---

## 3. Reliability & Performance Notes

- **Gemini API 503 / 429 Fallback (`ai/gemini_investigator.py`):**
  Transient `500`/`502`/`503`/`504` and `429` responses automatically retry with backoff and fall back through `FALLBACK_MODELS` (`gemini-2.5-flash-lite`, `gemini-2.0-flash`, `gemini-1.5-flash`) if the primary model is overloaded.
- **Reconciliation Engine (`src/db_reconciliation.py`):**
  Pre-normalizes payment records, indexes exact references, caches normalized name similarity (`_sim_norm`), and prunes candidates whose upper-bound score cannot beat the current top-2 (`O(1)` top-2 tracking). This reduces a 500 × 531 reconciliation pass from ~17s to ~0.34s locally with identical match results (`389` reconciled, `73` review, `38` unresolved).
