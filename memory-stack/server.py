import functools
import re
import sys
import os
import json
import uuid
sys.path.insert(0, os.path.dirname(__file__))

from contextlib import asynccontextmanager
from typing import Optional
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from mem0 import Memory
from llm_claude_cli import ClaudeCLIConfig, ClaudeCLILLM
from reranker_fastembed import FastEmbedReranker

# Fact extraction via a minimal Haiku `claude -p` call (~1k tokens) instead of a
# full OpenClaw agent turn (~98k tokens). Set MEM0_LLM=openclaw to revert.
USE_CLAUDE_CLI = os.environ.get("MEM0_LLM", "claude-cli") == "claude-cli"

COLLECTION = os.environ.get("MEM0_COLLECTION", "homemaster_memory")
# get_all is a paged scroll in mem0; this only has to exceed the store size.
ALL_LIMIT = 100_000


def _gateway_token() -> str:
    try:
        with open('/home/user/.openclaw/openclaw.json') as f:
            cfg = json.load(f)
        return cfg.get('gateway', {}).get('auth', {}).get('token', '')
    except Exception:
        return os.environ.get('OPENCLAW_GATEWAY_TOKEN', '')


MEM0_CONFIG = {
    "embedder": {
        "provider": "ollama",
        "config": {
            "model": "nomic-embed-text",
            "embedding_dims": 768,
            "ollama_base_url": "http://localhost:11434",
        },
    },
    "vector_store": {
        "provider": "qdrant",
        "config": {
            "url": "http://localhost:6333",
            "collection_name": COLLECTION,
            "embedding_model_dims": 768,
            "api_key": os.environ.get("QDRANT_API_KEY"),
        },
    },
    # mem0's config validator only accepts built-in providers, so with claude-cli this
    # openai entry is a never-called placeholder that build_memory() swaps out.
    "llm": {
        "provider": "openai",
        "config": {
            "model": os.environ.get("MEM0_MODEL", "openclaw/main"),
            "openai_base_url": "http://localhost:18789/v1",
            "api_key": "unused-placeholder" if USE_CLAUDE_CLI else _gateway_token(),
        },
    },
    # Appended to mem0's extraction prompt. Recall rewrites "I/my" queries to "Sami", and the
    # cross-encoder scores third-person text far higher, so facts must name Sami.
    "custom_instructions": """\
- The user is Sami Nasser. Write every memory in third person with his name ("Sami drives a Hyundai Tucson PHEV"), never "User", "I" or "the user".
- Do not extract: greetings, thanks, acknowledgements, questions or requests to the assistant, one-off commands (turn on a light, run a script, check email), or the assistant's own status updates. Extract only lasting facts about Sami, his people, home, projects, preferences and decisions.
- Time-bound facts: if a memory is only true or useful until a specific date (an appointment, interview, trip, deadline, delivery, temporary situation), give the event an absolute date and end the memory text with " [expires YYYY-MM-DD]", set 7 days after the event ends. Never tag lasting facts, even dated ones (birthdays, wedding date, moves, completed milestones).""",
}

EXPIRY_TAG = re.compile(r"\s*\[expires (\d{4}-\d{2}-\d{2})\]\s*$")
# Hybrid candidates handed to the cross-encoder (mem0's rerank guidance: a wider pool than the
# final top_k, so a relevant memory ranked below the cut can still be promoted).
RERANK_POOL = int(os.environ.get("MEM0_RERANK_POOL", "30"))


def build_memory() -> Memory:
    mem = Memory.from_config(MEM0_CONFIG)
    if USE_CLAUDE_CLI:
        mem.llm = ClaudeCLILLM(ClaudeCLIConfig(model=os.environ.get("MEM0_CLI_MODEL", "haiku")))
    # Same swap for the reranker: mem0 calls mem.reranker.rerank() when search(rerank=True).
    mem.reranker = FastEmbedReranker()
    # Ollama unloads a model after 5 idle minutes; reloading nomic-embed-text adds ~0.3 s to
    # the first recall after a pause. Keep it resident (~570 MB RAM).
    client = mem.embedding_model.client
    client.embed = functools.partial(client.embed, keep_alive=-1)
    return mem


_memory: Optional[Memory] = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _memory
    _memory = build_memory()
    yield


app = FastAPI(title="HomeMaster Memory API", lifespan=lifespan)


class AddRequest(BaseModel):
    content: str
    user_id: str = "sami"
    metadata: Optional[dict] = None
    infer: bool = True
    # YYYY-MM-DD; mem0 hides the memory from search/get_all after this date (UTC), never deletes it.
    expiration_date: Optional[str] = None


class ExpiryRequest(BaseModel):
    # None clears the expiry and makes the memory permanent again.
    expiration_date: Optional[str] = None


class SearchRequest(BaseModel):
    query: str
    user_id: str = "sami"
    limit: int = 5
    # False = dense-only cosine search (old behaviour, faster); used by the dedup scan.
    hybrid: bool = True
    # Cross-encoder pass over the hybrid top `limit` (mem0's documented precision step).
    # Adds rerank_score in [0, 1]; ~0.2-0.5 s on the N150 for 10 results. Ignored when hybrid=False.
    rerank: bool = False


def _mem():
    if _memory is None:
        raise HTTPException(status_code=503, detail="Memory not initialized")
    return _memory


def _valid_id(memory_id: str) -> str:
    try:
        return str(uuid.UUID(memory_id))
    except ValueError:
        raise HTTPException(status_code=400, detail="memory_id must be a full UUID")


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/add")
def add_memory(req: AddRequest):
    mem = _mem()
    try:
        result = mem.add(
            req.content,
            user_id=req.user_id,
            metadata=req.metadata or {},
            infer=req.infer,
            expiration_date=req.expiration_date,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    results = result.get("results", []) if isinstance(result, dict) else (result or [])
    # The extractor tags time-bound facts "[expires YYYY-MM-DD]" (custom_instructions); move the
    # tag into mem0's expiration_date. An explicit request date wins.
    for r in results:
        tag = EXPIRY_TAG.search(r.get("memory") or "")
        if r.get("id") and tag:
            r["memory"] = EXPIRY_TAG.sub("", r["memory"])
            r["expiration_date"] = req.expiration_date or tag.group(1)
            try:
                mem.update(r["id"], text=r["memory"], expiration_date=r["expiration_date"])
            except ValueError:
                mem.update(r["id"], text=r["memory"])
                r.pop("expiration_date")
    if not req.infer:
        # mem0 only links entities on the infer=True path; do it for raw adds too.
        for r in results:
            if r.get("id") and r.get("memory"):
                mem._link_entities_for_memory(r["id"], r["memory"], {"user_id": req.user_id})
    if results:
        return {"status": "stored", "id": results[0].get("id"), "results": results}
    return {"status": "no_change", "id": None, "results": []}


@app.post("/search")
def search_memory(req: SearchRequest):
    mem = _mem()
    filters = {"user_id": req.user_id}
    if not req.hybrid:
        vec = mem.embedding_model.embed(req.query, "search")
        hits = mem.vector_store.search(query=req.query, vectors=vec, top_k=req.limit, filters=filters)
        return {
            "results": [
                {"id": str(h.id), "content": (h.payload or {}).get("data"), "score": h.score}
                for h in hits
            ]
        }
    # Ranking uses mem0's hybrid score (semantic + BM25 + entity boost). `score` stays the
    # cosine similarity so callers' thresholds (auto-recall 0.6, capture dedup 0.9) keep meaning.
    # mem0's own rerank only reorders the hybrid top `limit`; widen the pool first.
    pool = max(req.limit, RERANK_POOL) if req.rerank else req.limit
    result = mem.search(req.query, filters=filters, top_k=pool, explain=True)
    memories = result.get("results", []) if isinstance(result, dict) else (result or [])
    if req.rerank and memories:
        try:
            memories = mem.reranker.rerank(req.query, memories, req.limit)
        except Exception:
            memories = memories[: req.limit]
    out = []
    for m in memories:
        details = m.get("score_details") or {}
        item = {
            "id": m.get("id"),
            "content": m.get("memory"),
            "score": details.get("semantic_score", m.get("score", 0)),
            "hybrid_score": m.get("score", 0),
            "bm25_score": details.get("bm25_score", 0),
            "entity_boost": details.get("entity_boost", 0),
        }
        if "rerank_score" in m:
            item["rerank_score"] = m["rerank_score"]
        if m.get("expiration_date"):
            item["expiration_date"] = m["expiration_date"]
        out.append(item)
    return {"results": out}


@app.post("/expire/{memory_id}")
def set_expiry(memory_id: str, req: ExpiryRequest):
    memory_id = _valid_id(memory_id)
    try:
        _mem().update(memory_id, expiration_date=req.expiration_date)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"id": memory_id, "expiration_date": req.expiration_date}


@app.get("/all")
def get_all(user_id: str = "sami"):
    result = _mem().get_all(filters={"user_id": user_id}, top_k=ALL_LIMIT)
    memories = result.get("results", []) if isinstance(result, dict) else (result or [])
    return {
        "memories": [
            {"id": m.get("id"), "content": m.get("memory")}
            for m in memories
        ]
    }


@app.delete("/delete/{memory_id}")
def delete_memory(memory_id: str):
    memory_id = _valid_id(memory_id)
    try:
        _mem().delete(memory_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="memory not found")
    return {"deleted": memory_id}
