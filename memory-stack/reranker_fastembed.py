"""Local cross-encoder reranker for mem0 via fastembed (ONNX, no torch).

mem0's built-in sentence_transformer reranker runs the same model family but pulls in torch;
fastembed is already installed for BM25. Scores are sigmoid-normalized to [0, 1], matching
mem0's TypeScript reranker (normalize=true).
"""
import math
import os
import re
from typing import Any, Dict, List, Optional

import onnxruntime as ort
from fastembed.rerank.cross_encoder import TextCrossEncoder


class _NoSpinSessionOptions(ort.SessionOptions):
    # ONNX Runtime's worker threads busy-spin after each run and hogged all 4 N150 cores, so
    # the ollama query embedding that follows took ~940 ms instead of ~57 ms (measured
    # 2026-11-01). Rerank time is unchanged without spinning.
    def __init__(self):
        super().__init__()
        self.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.add_session_config_entry("session.inter_op.allow_spinning", "0")


# fastembed builds its session with ort.SessionOptions(); this process only uses ONNX here.
ort.SessionOptions = _NoSpinSessionOptions

DEFAULT_MODEL = "Xenova/ms-marco-MiniLM-L-6-v2"
MAX_QUERY_CHARS = 300


def third_person(query: str, name: str) -> str:
    """Memories are stored in third person ("Sami lives in ..."); the cross-encoder scores
    "where do I live" against them at ~0.001 and "where does Sami live" at ~0.999."""
    q = re.sub(r"\b(I'm|I am)\b", f"{name} is", query)
    q = re.sub(r"\bI've\b", f"{name} has", q)
    q = re.sub(r"\b(my|mine)\b", f"{name}'s", q, flags=re.I)
    q = re.sub(r"\b(I|me|myself)\b", name, q)
    return re.sub(rf"\bdo {name}\b", f"does {name}", q)


class FastEmbedReranker:
    def __init__(self, model: Optional[str] = None):
        self.model = TextCrossEncoder(model_name=model or os.environ.get("MEM0_RERANK_MODEL", DEFAULT_MODEL))
        self.user_name = os.environ.get("MEM0_USER_NAME", "Sami")

    def rerank(self, query: str, documents: List[Dict[str, Any]], top_k: Optional[int] = None) -> List[Dict[str, Any]]:
        if not documents:
            return documents
        texts = [d.get("memory") or d.get("text") or d.get("content") or "" for d in documents]
        # The query is re-encoded with every document; long chat prompts made a 10-doc pass take
        # 1.5-3.5 s on the N150. The head of a prompt carries the request.
        logits = list(self.model.rerank(third_person(query[:MAX_QUERY_CHARS], self.user_name), texts))
        ranked = sorted(
            ({**d, "rerank_score": 1.0 / (1.0 + math.exp(-float(s)))} for d, s in zip(documents, logits)),
            key=lambda d: d["rerank_score"],
            reverse=True,
        )
        return ranked[:top_k] if top_k else ranked
