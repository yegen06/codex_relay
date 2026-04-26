# Changelog

## v0.1.0 - 2026-04-26

Initial public release.

### Highlights

- Feishu long-connection relay for local `codex` CLI
- Interactive chat replies for private Feishu messages
- Image message support, with Feishu image download and Codex image input
- Background long jobs with proactive final replies
- Auto-detection for some long-running execution requests
- `/chat` to force interactive replies
- `/longjob`, `/longjobs`, `/longstatus`, `/longcancel`
- `/sendfile` and `[send_file:/path]` file delivery support
- Local SQLite storage for sessions, memory, and job state

### Notes

- This repository intentionally ignores local runtime data such as `var/`, `workspace/`, and `.env`.
- Feishu app credentials must be provided locally through `.env`.
