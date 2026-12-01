"""One-off backfill for memories written before hybrid search was enabled.

For every point in the collection: add the `text_lemmatized` payload field, write the
BM25 sparse vector (mem0's own qdrant.update path), and link entities into
`<collection>_entities` (mem0's own _link_entities_for_memory). Idempotent.

Usage: MEM0_COLLECTION=<name> venv312/bin/python backfill_hybrid.py [--copy-from SRC]
  --copy-from SRC  first (re)create MEM0_COLLECTION as a copy of SRC (for dry runs).
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from qdrant_client.models import PointStruct, SparseVectorParams, Modifier, VectorParams, Distance

from mem0.utils.lemmatization import lemmatize_for_bm25
from server import build_memory, COLLECTION


def copy_collection(client, src, dst):
    if client.collection_exists(dst):
        client.delete_collection(dst)
    if client.collection_exists(f"{dst}_entities"):
        client.delete_collection(f"{dst}_entities")
    client.create_collection(
        dst,
        vectors_config=VectorParams(size=768, distance=Distance.COSINE),
        sparse_vectors_config={"bm25": SparseVectorParams(modifier=Modifier.IDF)},
    )
    offset = None
    while True:
        pts, offset = client.scroll(src, limit=256, offset=offset, with_payload=True, with_vectors=True)
        client.upsert(dst, [PointStruct(id=p.id, vector={"": p.vector[""] if isinstance(p.vector, dict) else p.vector}, payload=p.payload) for p in pts])
        if offset is None:
            break


def main():
    mem = build_memory()
    vs = mem.vector_store
    client = vs.client
    if "--copy-from" in sys.argv:
        src = sys.argv[sys.argv.index("--copy-from") + 1]
        copy_collection(client, src, COLLECTION)
        mem = build_memory()
        vs = mem.vector_store
        client = vs.client
        print(f"copied {src} -> {COLLECTION}: {client.count(COLLECTION).count} points")
    assert vs._has_bm25_slot, "collection has no bm25 sparse slot"
    assert vs._get_bm25_encoder() is not None, "fastembed missing"

    t0 = time.time()
    done = linked = 0
    offset = None
    while True:
        pts, offset = client.scroll(COLLECTION, limit=128, offset=offset, with_payload=True, with_vectors=True)
        for p in pts:
            payload = dict(p.payload or {})
            text = payload.get("data")
            if not text:
                continue
            dense = p.vector[""] if isinstance(p.vector, dict) else p.vector
            payload["text_lemmatized"] = lemmatize_for_bm25(text)
            vs.update(vector_id=str(p.id), vector=dense, payload=payload)
            filters = {k: payload[k] for k in ("user_id", "agent_id", "run_id") if payload.get(k)}
            if filters:
                mem._link_entities_for_memory(str(p.id), text, filters)
                linked += 1
            done += 1
            if done % 100 == 0:
                print(f"{done} done, {time.time() - t0:.0f}s", flush=True)
        if offset is None:
            break
    ents = client.count(f"{COLLECTION}_entities").count if client.collection_exists(f"{COLLECTION}_entities") else 0
    print(f"BACKFILL_DONE points={done} entity_linked={linked} entities={ents} secs={time.time() - t0:.0f}")


if __name__ == "__main__":
    main()
