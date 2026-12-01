import { definePluginEntry } from "openclaw/plugin-sdk/plugin-entry";

const DEFAULT_API = "http://localhost:8888";
const DEFAULT_USER = "sami";

export default definePluginEntry({
  id: "mem0",
  name: "mem0 Memory",
  description: "Semantic memory tools backed by the local mem0 vector DB.",

  register(api) {
    const cfg = api.config ?? {};
    const API = cfg.apiUrl ?? DEFAULT_API;
    const USER = cfg.defaultUserId ?? DEFAULT_USER;

    api.registerTool({
      name: "mem0_add",
      label: "mem0 Add",
      description:
        "Store a new fact in mem0. Use for any new thing worth remembering about Sami, his preferences, projects, or the system. One clear sentence per call.",
      parameters: {
        type: "object",
        properties: {
          content: {
            type: "string",
            description: "One clear sentence to remember, e.g. 'The owner prefers X'.",
          },
          user_id: {
            type: "string",
            description: "User ID (default: sami)",
          },
        },
        required: ["content"],
        additionalProperties: false,
      },
      async execute(_id, params) {
        const res = await fetch(`${API}/add`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            content: params.content,
            user_id: params.user_id ?? USER,
          }),
        });
        if (!res.ok) throw new Error(`mem0 /add failed: ${res.status}`);
        const data = await res.json();
        const id = data.id ?? data.results?.[0]?.id ?? "unknown";
        return { content: [{ type: "text", text: `Stored memory ${id}: ${params.content}` }] };
      },
    });

    api.registerTool({
      name: "mem0_search",
      label: "mem0 Search",
      description:
        "Semantically search mem0 for relevant memories. Use at the start of every session and whenever you need context about Sami or the system.",
      parameters: {
        type: "object",
        properties: {
          query: {
            type: "string",
            description: "Natural language search query, e.g. 'wedding groomsmen' or 'Home Assistant setup'.",
          },
          limit: {
            type: "number",
            description: "Max results to return (default: 5).",
          },
        },
        required: ["query"],
        additionalProperties: false,
      },
      async execute(_id, params) {
        const res = await fetch(`${API}/search`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            query: params.query,
            user_id: USER,
            limit: params.limit ?? 5,
          }),
        });
        if (!res.ok) throw new Error(`mem0 /search failed: ${res.status}`);
        const data = await res.json();
        const results = data.results ?? [];
        if (!results.length) return { content: [{ type: "text", text: "No relevant memories found." }] };
        const text = results
          .map((r, i) => `[${i + 1}] (score: ${r.score?.toFixed(2) ?? "?"}) ${r.content}`)
          .join("\n\n");
        return { content: [{ type: "text", text }] };
      },
    });

    api.registerTool({
      name: "mem0_get_all",
      label: "mem0 Get All",
      description: "List every memory stored in mem0 for the current user.",
      parameters: {
        type: "object",
        properties: {},
        additionalProperties: false,
      },
      async execute(_id, _params) {
        const res = await fetch(`${API}/all?user_id=${USER}`);
        if (!res.ok) throw new Error(`mem0 /all failed: ${res.status}`);
        const data = await res.json();
        const mems = data.memories ?? [];
        if (!mems.length) return { content: [{ type: "text", text: "No memories stored." }] };
        const text = mems.map((m) => `[${m.id.slice(0, 8)}] ${m.content}`).join("\n");
        return { content: [{ type: "text", text }] };
      },
    });

    api.registerTool({
      name: "mem0_delete",
      label: "mem0 Delete",
      description: "Delete a specific memory by ID. Use mem0_get_all to find the ID first.",
      parameters: {
        type: "object",
        properties: {
          memory_id: {
            type: "string",
            description: "Full memory ID to delete.",
          },
        },
        required: ["memory_id"],
        additionalProperties: false,
      },
      async execute(_id, params) {
        const res = await fetch(`${API}/delete/${params.memory_id}`, { method: "DELETE" });
        if (!res.ok) throw new Error(`mem0 /delete failed: ${res.status}`);
        return { content: [{ type: "text", text: `Deleted memory ${params.memory_id}` }] };
      },
    });
  },
});
