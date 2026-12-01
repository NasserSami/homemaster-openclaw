# Memory stack

Long-term memory for the assistant. It runs on a small home server with no GPU.

- **API** (`server.py`): FastAPI around [mem0](https://github.com/mem0ai/mem0). Endpoints: `/add`, `/search`, `/all`, `/delete/{id}`, `/expire/{id}`, `/health`.
- **Vector store**: Qdrant, started by `docker-compose.yml`, API key from the environment, bound to localhost.
- **Embeddings**: `nomic-embed-text` (768 dimensions) served by a local Ollama.
- **Hybrid search**: vector similarity, BM25 keyword score and entity matching are combined.
- **Reranker** (`reranker_fastembed.py`): a local cross-encoder (`Xenova/ms-marco-MiniLM-L-6-v2`) reorders a wider candidate pool, then the top results are returned with a `rerank_score`. It adds roughly 0.2 to 0.5 seconds on a low-power CPU.
- **Fact extraction** (`llm_claude_cli.py`): a small mem0 LLM provider that calls the Claude CLI with a cheap model, so memory writes do not need a separate API key.
- **Expiry**: facts can carry an expiry date so stale items such as a one-off appointment disappear.
- **MCP and plugin** (`mcp_server.py`, `openclaw-plugin/`): expose `mem0_search`, `mem0_add` and friends as agent tools.
- **Maintenance**: `backfill_hybrid.py` rebuilds keyword indexes, and the dedup scripts in `../scripts/` find near duplicates.

Run it:

```
docker compose up -d qdrant
pip install -r requirements.txt
QDRANT_API_KEY=... uvicorn server:app --port 8888
```

Search:

```
curl -s -X POST localhost:8888/search -H 'Content-Type: application/json' \
  -d '{"query": "3D printer", "user_id": "me", "limit": 5, "rerank": true}'
```
