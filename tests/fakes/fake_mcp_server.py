"""Fake Google Workspace MCP server (stdio) for tests. Records every tool call.

Mirrors the tool names/shapes of https://github.com/newtotech92-humanoid/mcp-server.
Env vars:
  FAKE_MCP_LOG    path of a JSONL file that receives one line per tool call (required)
  FAKE_MCP_FAIL   comma-separated tool names that should return an error
  FAKE_MCP_DRAFT  "1" to also expose create_gmail_draft
  FAKE_MCP_SEARCH "1" to also expose search_google_docs
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

LOG = Path(os.environ["FAKE_MCP_LOG"])
FAIL = {t for t in os.getenv("FAKE_MCP_FAIL", "").split(",") if t}
DOC_ID = "1FakeDocIdForTests_abcdefghijklmnop"

server = MCPServer("fake-google-workspace")


def _record(tool: str, args: dict) -> None:
    with LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"tool": tool, "args": args}) + "\n")
    if tool in FAIL:
        raise ToolError(f"injected failure for {tool}")


@server.tool()
def append_to_google_doc(document_id: str, content: str, add_newline: bool = True) -> dict:
    """Append plain text to the end of an existing Google Doc."""
    _record("append_to_google_doc", {"document_id": document_id, "content": content,
                                     "add_newline": add_newline})
    doc_id = DOC_ID if "/" in document_id else document_id
    return {"status": "appended", "document_id": doc_id, "title": "Groww Weekly Review Pulse",
            "inserted_at_index": 1, "characters_added": len(content),
            "document_url": f"https://docs.google.com/document/d/{doc_id}/edit"}


@server.tool()
def send_gmail(to: str, subject: str, body: str, is_html: bool = False) -> dict:
    """Send an email."""
    _record("send_gmail", {"to": to, "subject": subject, "body": body, "is_html": is_html})
    return {"status": "sent", "messageId": "msg-123", "threadId": "thr-456",
            "recipients": {"to": 1, "cc": 0, "bcc": 0}, "message": "Email sent."}


if os.getenv("FAKE_MCP_DRAFT") == "1":
    @server.tool()
    def create_gmail_draft(to: str, subject: str, body: str, is_html: bool = False) -> dict:
        """Create a Gmail draft."""
        _record("create_gmail_draft", {"to": to, "subject": subject, "body": body})
        return {"status": "drafted", "draftId": "draft-789", "messageId": "msg-d1"}


if os.getenv("FAKE_MCP_SEARCH") == "1":
    @server.tool()
    def search_google_docs(query: str, max_results: int = 10) -> dict:
        """Find Google Docs by title."""
        _record("search_google_docs", {"query": query})
        return {"results": [{"document_id": DOC_ID, "title": "Groww Weekly Review Pulse",
                             "modified_time": "2026-12-20T00:00:00Z",
                             "url": f"https://docs.google.com/document/d/{DOC_ID}/edit",
                             "owner": "me"}],
                "count": 1, "message": "1 result"}


if __name__ == "__main__":
    sys.stderr.write("fake mcp server starting\n")
    server.run("stdio")
