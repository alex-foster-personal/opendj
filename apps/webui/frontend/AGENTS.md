# Agent guidance: apps/webui/frontend

- Svelte work (any `.svelte` or `.svelte.ts` edit): use the official Svelte MCP (`dev.svelte/mcp`, on the fleet gateway as `devsveltemcp__*`, or `https://mcp.svelte.dev/mcp` direct). Look up Svelte 5 and SvelteKit docs with `list-sections` then `get-documentation`, and run `svelte-autofixer` (pass `desired_svelte_version: 5`) on every component you change until it reports no issues you introduced.
