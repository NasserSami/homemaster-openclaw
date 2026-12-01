import httpx
from mcp.server.fastmcp import FastMCP

API = "http://localhost:8888"
mcp = FastMCP("homemaster-memory")

@mcp.tool()
def memory_add(content: str, user_id: str = "sami") -> str:
    """Store a new memory. Use this to save facts, preferences, decisions, or context about the user."""
    # infer=True runs an LLM extraction pass server-side; it can take tens of seconds.
    r = httpx.post(f"{API}/add", json={"content": content, "user_id": user_id}, timeout=120)
    r.raise_for_status()
    d = r.json()
    return f"Stored memory {d['id']}" if d.get("id") else "No new fact stored (already known)."

@mcp.tool()
def memory_search(query: str, user_id: str = "sami", limit: int = 5) -> str:
    """Search memories semantically. Returns most relevant stored memories for a query."""
    r = httpx.post(f"{API}/search", json={"query": query, "user_id": user_id, "limit": limit}, timeout=10)
    r.raise_for_status()
    results = r.json()["results"]
    if not results:
        return "No relevant memories found."
    return "\n\n".join(f"[{i+1}] (score: {m['score']:.2f})\n{m['content']}" for i, m in enumerate(results))

@mcp.tool()
def memory_get_all(user_id: str = "sami") -> str:
    """List all stored memories for a user."""
    r = httpx.get(f"{API}/all", params={"user_id": user_id}, timeout=10)
    r.raise_for_status()
    mems = r.json()["memories"]
    if not mems:
        return "No memories stored."
    # Full IDs: memory_delete needs the whole UUID.
    return "\n\n".join(f"[{m['id']}] {m['content']}" for m in mems)

@mcp.tool()
def memory_delete(memory_id: str) -> str:
    """Delete a specific memory by ID."""
    r = httpx.delete(f"{API}/delete/{memory_id}", timeout=10)
    r.raise_for_status()
    return f"Deleted memory {memory_id}"

if __name__ == "__main__":
    mcp.run(transport="stdio")
