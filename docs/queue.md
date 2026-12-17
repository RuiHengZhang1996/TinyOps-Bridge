# CLI queue

The lane values are codex and claude-cli. Use one request ID per logical job.
Query the same ID until it completes instead of resubmitting under another ID.
An accepted task is queued; this is not delivery or execution confirmation.
The list kind is a no-model check. Start, resume and selftest can call a model.
MCP uses stdio; see the outer Chat.txt for the optional private tunnel.
