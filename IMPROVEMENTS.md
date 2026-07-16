# ExplainDB — improvements

## Applied in this pass (safe, low-risk fixes)

- **Fixed a real bug:** the per-chart explanation was rewritten by GPT into user-friendly prose, then **thrown away** — the raw LIDA text was appended instead, and GPT was called a second time and discarded. Every chart paid for two wasted calls and the feature never took effect. Now the rewritten explanation is actually used (`core.py`).
- **`exit(1)` → graceful error.** A bad row used to kill the entire web server. It now returns a clean "please rephrase" result (`core.py`).
- **Removed shared-file writes** (`json_output/output.json`) that were a race condition the moment two people queried at once — data is kept in memory (`core.py`).
- **Flask hardening:** secret key from `FLASK_SECRET_KEY` env (was hardcoded `"your_secret_key"`); `debug` off by default (was `debug=True`, which exposes the Werkzeug RCE debugger) — opt in with `FLASK_DEBUG=1` (`app.py`).
- **Swappable models via env** (`EXPLAINDB_MODEL`, `EXPLAINDB_AGENT_MODEL`) instead of hardcoded `gpt-4.1` everywhere; agent prompt now uses the real `{db.dialect}` instead of hardcoded "PostgreSQL".

## Recommended next (bigger refactors — need a live key to test, so left as a roadmap)

1. **Structured outputs to kill the retry hell.** `core.py` asks GPT for JSON then greps it (`re.search(r'\[\s*{.*?}\s*]')`) and retries up to 5×; charts retry, explanations retry. Replace with OpenAI JSON-schema / `response_format`, or LangChain `.with_structured_output(PydanticModel)`. Valid JSON first try → delete the regex and most retries → faster and far cheaper.
2. **Stop repr-`eval`-ing the agent result.** `core.py` `eval()`s a stringified row repr, and `agent_runner.py` guesses the result is the *second-to-last* message — both break when message order shifts. Have the SQL tool return structured rows (or capture the tool observation explicitly) and drop the eval.
3. **Stream the pipeline.** `/ask` blocks 30–60s with no feedback. The agent already `.stream()`s — surface it over SSE so users watch "inspecting schema → writing SQL → running query → charting…".
4. **Interactive charts.** LIDA renders matplotlib → base64 PNG (static). Plotly is already a dependency — render Plotly/Vega-Lite for zoom/hover, or generate a Vega-Lite spec directly via structured output and drop most of the vendored `lida/` + aging `llmx`.
5. **Enforce read-only DB access** at the connection level (a read-only Postgres role, or SQLite `?mode=ro`). Today "no DML" is only a line in the system prompt — one injection away from damage.
6. **Cache** schema summaries and repeated queries (the deps already include `diskcache`) for instant, cheap demos.
7. **Deploy properly:** gunicorn behind the app; move sessions off the local filesystem (Redis) so it scales and works on serverless hosts.

## Running locally

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
export OPENAI_API_KEY=sk-...        # your own key
python app.py                       # http://127.0.0.1:5000
```
