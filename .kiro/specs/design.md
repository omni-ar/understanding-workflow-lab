# Design

The current design and the reasons behind it are in `docs/ARCHITECTURE.md`. This file holds only
the plan for what is not built yet.

## M2: MCP server

- A stdio server that calls the existing `workflows` functions. No rules move into it.
- The session token comes from the server's environment at launch. No tool has a parameter for
  user, role or session, so a model has nothing to forge.
- Read tools: `search_parts`, `get_part_revision`, `get_bom`, `where_used`,
  `get_related_documents`, `analyze_change_impact`, `get_publication_status`.
- Preparing tools: `prepare_change_request`, `prepare_publication`.
- **No tool for deciding, applying, publishing or granting roles.** Those stay in the CLI. This
  is stronger than offering them and refusing, because there is nothing to call.
- Open point: who supplies the idempotency key. A model that invents a new key on each retry
  defeats it, so the server should probably derive one.

## M3: agent

- One agent with a fixed tool list, a step limit, a timeout and token accounting.
- Recorded replay is for regression tests and is labelled as replay, not inference.
- Check current Strands and MCP documentation on the day. Do not rely on remembered APIs.
