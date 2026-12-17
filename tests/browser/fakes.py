"""Fake Paperless-ngx and fake AI providers as small real HTTP servers on 127.0.0.1.

:class:`FakePaperless` serves the REST API the app calls (documents with paging
and filters, thumbnails, PDFs, taxonomy, edits). :class:`FakeAI` serves the
OpenAI API under ``/v1``, the Anthropic API at its root (told apart by the
``anthropic-version`` header) and an Ollama-style OpenAI-compatible API under
``/ollama/v1``. Their chat calls play the answering agent's tool loop
deterministically: search, read the documents it will cite, then answer. Both are stdlib only and reach nothing beyond loopback.
"""

from __future__ import annotations

import calendar
import copy
import hashlib
import json
import math
import re
import struct
import threading
import time
import zlib
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

from tests.browser.sample import (
    CLARIFY_QUESTIONS,
    FOLLOW_UPS,
    KNOWN_ANSWERS,
    UNANSWERABLE_QUESTIONS,
    UNREADABLE_MARKER,
    Archive,
    normalise_question,
)

PAPERLESS_TOKEN = "stage-paperless-token"
OPENAI_KEY = "sk-stage-openai-key"
ANTHROPIC_KEY = "sk-ant-stage-key"
CHAT_MODEL = "gpt-stage"
EMBEDDING_MODEL = "text-embedding-stage"
ANTHROPIC_MODEL = "claude-stage"
DEFAULT_DIMENSIONS = 64

# Seconds the fake model takes to ask for documents, so the reading step shows.
READ_DELAY = 0.15

_Response = tuple[int, Any, str]


class _HTTPServer(ThreadingHTTPServer):
    # The default backlog of 5 resets connections when a page asks for many thumbnails at once.
    request_queue_size = 128


class _Server:
    """One ThreadingHTTPServer on a loopback port that can be stopped and restarted."""

    def __init__(self, route: Any, port: int = 0) -> None:
        self._route = route
        self._httpd: _HTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.port = port
        self.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def running(self) -> bool:
        return self._httpd is not None

    def start(self) -> None:
        if self._httpd is not None:
            return
        route = self._route

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_: object) -> None:
                pass

            def _handle(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                code, body, ctype = route(self.command, self.path, self.headers, raw)
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PATCH = do_PUT = do_DELETE = _handle

        self._httpd = _HTTPServer(("127.0.0.1", self.port), Handler)
        self._httpd.daemon_threads = True
        self.port = self._httpd.server_address[1]
        self._thread = threading.Thread(
            target=self._httpd.serve_forever, args=(0.05,), daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        """Close the listening socket, so connections are refused as if the host were down."""
        if self._httpd is None:
            return
        self._httpd.shutdown()
        self._httpd.server_close()
        self._httpd = None


def _json(code: int, body: Any) -> _Response:
    return code, body, "application/json"


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class FakePaperless:
    """The Paperless REST API over an in-memory copy of *archive*.

    Edits (PATCH, new tags, correspondents and types) change only this copy.
    ``list_delay`` slows each document-list page, to hold the indexer mid-run.
    """

    def __init__(self, archive: Archive, token: str = PAPERLESS_TOKEN) -> None:
        self.token = token
        self.list_delay = 0.0
        self._lock = threading.Lock()
        self._documents = {d["id"]: copy.deepcopy(d) for d in archive.documents}
        self._named = {
            "tags": dict(archive.tags),
            "correspondents": dict(archive.correspondents),
            "document_types": dict(archive.document_types),
        }
        self._server = _Server(self._route)

    @property
    def url(self) -> str:
        return self._server.url

    def set_down(self, down: bool) -> None:
        """Refuse every connection (*down*) or listen again on the same port."""
        if down:
            self._server.stop()
        else:
            self._server.start()

    def close(self) -> None:
        self._server.stop()

    def _route(
        self, method: str, raw_path: str, headers: Any, body: bytes
    ) -> _Response:
        url = urlparse(raw_path)
        path = url.path.rstrip("/") + "/"
        query = {k: v[-1] for k, v in parse_qs(url.query).items()}
        if not path.startswith("/api/"):
            return _json(404, {"detail": "Not found."})
        if headers.get("Authorization") != f"Token {self.token}":
            return _json(401, {"detail": "Invalid token."})
        if path in ("/api/", "/api/status/"):
            return _json(
                200, {"version": "2.14.0", "documents": f"{self.url}/api/documents/"}
            )
        if path == "/api/documents/" and method == "GET":
            return self._list_documents(query)
        if path == "/api/documents/bulk_edit/":
            return _json(200, {"result": "OK"})
        match = re.fullmatch(r"/api/documents/(\d+)/(?:(\w+)/)?", path)
        if match:
            return self._document(method, int(match.group(1)), match.group(2), body)
        match = re.fullmatch(r"/api/(tags|correspondents|document_types)/", path)
        if match:
            return self._named_items(method, match.group(1), query, body)
        if path == "/api/custom_fields/":
            return _json(200, self._page([], query, path))
        return _json(404, {"detail": "Not found."})

    def _page(self, rows: list[dict], query: dict[str, str], path: str) -> dict:
        size = max(1, int(query.get("page_size", 25)))
        page = max(1, int(query.get("page", 1)))
        chunk = rows[(page - 1) * size : page * size]

        def link(n: int) -> str | None:
            if n < 1 or (n - 1) * size >= len(rows):
                return None
            return f"{self.url}{path}?{urlencode({**query, 'page': n})}"

        return {
            "count": len(rows),
            "next": link(page + 1),
            "previous": link(page - 1),
            "all": [r.get("id") for r in rows],
            "results": chunk,
        }

    def _list_documents(self, query: dict[str, str]) -> _Response:
        if self.list_delay:
            time.sleep(self.list_delay)
        with self._lock:
            rows = list(self._documents.values())
        if "modified__gt" in query:
            rows = [d for d in rows if d["modified"] > query["modified__gt"]]
        if "tags__id" in query:
            rows = [d for d in rows if int(query["tags__id"]) in d["tags"]]
        if "id__in" in query:
            wanted = {int(i) for i in query["id__in"].split(",") if i}
            rows = [d for d in rows if d["id"] in wanted]
        ordering = query.get("ordering", "id")
        key = ordering.lstrip("-")
        rows.sort(
            key=lambda d: (d.get(key) is None, d.get(key) or 0, d["id"]),
            reverse=ordering.startswith("-"),
        )
        if "fields" in query:
            fields = query["fields"].split(",")
            rows = [{f: d[f] for f in fields if f in d} for d in rows]
        return _json(200, self._page(rows, query, "/api/documents/"))

    def _document(
        self,
        method: str,
        doc_id: int,
        part: str | None,
        body: bytes,
    ) -> _Response:
        with self._lock:
            doc = self._documents.get(doc_id)
            if doc is None:
                return _json(404, {"detail": "No Document matches the given query."})
            if part is None and method == "PATCH":
                changes = json.loads(body or b"{}")
                editable = (
                    "title",
                    "tags",
                    "correspondent",
                    "document_type",
                    "created",
                    "custom_fields",
                    "archive_serial_number",
                )
                doc.update({k: v for k, v in changes.items() if k in editable})
                doc["modified"] = _now()
            doc = copy.deepcopy(doc)
        if part is None:
            return _json(200, doc)
        if part == "thumb":
            return 200, thumbnail_png(), "image/png"
        if part in ("download", "preview"):
            return 200, document_pdf(doc["title"], doc["content"]), "application/pdf"
        if part == "notes":
            return _json(200, [])
        if part == "metadata":
            return _json(
                200,
                {"original_mime_type": "application/pdf", "has_archive_version": True},
            )
        return _json(404, {"detail": "Not found."})

    def _named_items(
        self, method: str, kind: str, query: dict[str, str], body: bytes
    ) -> _Response:
        with self._lock:
            items = self._named[kind]
            if method == "POST":
                name = str(json.loads(body or b"{}").get("name", "")).strip()
                if not name:
                    return _json(400, {"name": ["This field may not be blank."]})
                if any(n.lower() == name.lower() for n in items.values()):
                    return _json(
                        400, {"name": [f"{kind} with this name already exists."]}
                    )
                new_id = max(items, default=0) + 1
                items[new_id] = name
                return _json(201, self._named_row(kind, new_id, name))
            rows = [self._named_row(kind, i, n) for i, n in sorted(items.items())]
        return _json(200, self._page(rows, query, f"/api/{kind}/"))

    def _named_row(self, kind: str, item_id: int, name: str) -> dict:
        def counts(d: dict) -> bool:
            if kind == "tags":
                return item_id in d["tags"]
            return (
                d["correspondent" if kind == "correspondents" else "document_type"]
                == item_id
            )

        return {
            "id": item_id,
            "slug": re.sub(r"\W+", "-", name.lower()).strip("-"),
            "name": name,
            "match": "",
            "matching_algorithm": 0,
            "is_insensitive": True,
            "document_count": sum(1 for d in self._documents.values() if counts(d)),
            "owner": 1,
            "user_can_change": True,
            **({"color": "#a6cee3", "is_inbox_tag": False} if kind == "tags" else {}),
        }


class FakeAI:
    """OpenAI, Anthropic and Ollama-style APIs with deterministic search answers.

    With ``quota_exceeded`` set, the OpenAI and Anthropic APIs answer every call
    with their out-of-credit error; the self-hosted Ollama API is unaffected.
    """

    def __init__(
        self, openai_key: str = OPENAI_KEY, anthropic_key: str = ANTHROPIC_KEY
    ) -> None:
        self.openai_key = openai_key
        self.anthropic_key = anthropic_key
        self.quota_exceeded = False
        self._server = _Server(self._route)

    @property
    def url(self) -> str:
        return self._server.url

    @property
    def openai_base_url(self) -> str:
        return f"{self.url}/v1"

    @property
    def ollama_base_url(self) -> str:
        return f"{self.url}/ollama/v1/"

    def close(self) -> None:
        self._server.stop()

    def _route(
        self, method: str, raw_path: str, headers: Any, body: bytes
    ) -> _Response:
        path = urlparse(raw_path).path.rstrip("/")
        if path.startswith("/ollama/v1"):
            return self._openai_style(method, path.removeprefix("/ollama"), body)
        if headers.get("anthropic-version"):
            # Newer SDKs send the key as a bearer token, older ones as x-api-key.
            sent = headers.get("x-api-key") or headers.get(
                "Authorization", ""
            ).removeprefix("Bearer ")
            if sent != self.anthropic_key:
                return _json(
                    401, _anthropic_error("authentication_error", "invalid x-api-key")
                )
            if self.quota_exceeded:
                return _json(
                    400,
                    _anthropic_error(
                        "invalid_request_error",
                        "Your credit balance is too low to access the Anthropic API.",
                    ),
                )
            return self._anthropic(method, path, body)
        if headers.get("Authorization") != f"Bearer {self.openai_key}":
            return _json(
                401,
                _openai_error(
                    "invalid_api_key",
                    "invalid_request_error",
                    "Incorrect API key provided.",
                ),
            )
        if self.quota_exceeded:
            return _json(
                429,
                _openai_error(
                    "insufficient_quota",
                    "insufficient_quota",
                    "You exceeded your current quota, please check your plan and billing details.",
                ),
            )
        return self._openai_style(method, path, body)

    def _openai_style(self, method: str, path: str, body: bytes) -> _Response:
        if path == "/v1/models" and method == "GET":
            models = [CHAT_MODEL, EMBEDDING_MODEL]
            return _json(
                200,
                {
                    "object": "list",
                    "data": [
                        {"id": m, "object": "model", "created": 0, "owned_by": "stage"}
                        for m in models
                    ],
                },
            )
        request = json.loads(body or b"{}")
        if path == "/v1/embeddings":
            inputs = request.get("input")
            inputs = [inputs] if isinstance(inputs, str) else list(inputs or [])
            if any(UNREADABLE_MARKER in str(text) for text in inputs):
                return _json(
                    400,
                    _openai_error(
                        "invalid_input",
                        "invalid_request_error",
                        "The input could not be embedded.",
                    ),
                )
            dims = int(request.get("dimensions") or DEFAULT_DIMENSIONS)
            return _json(
                200,
                {
                    "object": "list",
                    "model": request.get("model", EMBEDDING_MODEL),
                    "data": [
                        {
                            "object": "embedding",
                            "index": i,
                            "embedding": embed(str(t), dims),
                        }
                        for i, t in enumerate(inputs)
                    ],
                    "usage": {
                        "prompt_tokens": len(inputs),
                        "total_tokens": len(inputs),
                    },
                },
            )
        if path == "/v1/chat/completions":
            messages = [_openai_message(m) for m in request.get("messages", [])]
            text, calls = _play(messages, bool(request.get("tools")))
            message: dict[str, Any] = {"role": "assistant", "content": text or None}
            if calls:
                message["tool_calls"] = [
                    {
                        "id": call_id,
                        "type": "function",
                        "function": {"name": name, "arguments": json.dumps(args)},
                    }
                    for call_id, name, args in calls
                ]
            return _json(
                200,
                {
                    "id": "chatcmpl-stage",
                    "object": "chat.completion",
                    "created": 0,
                    "model": request.get("model", CHAT_MODEL),
                    "choices": [
                        {
                            "index": 0,
                            "finish_reason": "tool_calls" if calls else "stop",
                            "message": message,
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 1200,
                        "completion_tokens": 80,
                        "total_tokens": 1280,
                    },
                },
            )
        return _json(404, {"error": {"message": f"Unknown path {path}"}})

    def _anthropic(self, method: str, path: str, body: bytes) -> _Response:
        if path == "/v1/models" and method == "GET":
            row = {
                "type": "model",
                "id": ANTHROPIC_MODEL,
                "display_name": "Claude (stage)",
                "created_at": "2026-01-01T00:00:00Z",
            }
            return _json(
                200,
                {
                    "data": [row],
                    "has_more": False,
                    "first_id": ANTHROPIC_MODEL,
                    "last_id": ANTHROPIC_MODEL,
                },
            )
        if path == "/v1/messages":
            request = json.loads(body or b"{}")
            messages = _anthropic_messages(request.get("messages", []))
            text, calls = _play(messages, bool(request.get("tools")))
            content: list[dict[str, Any]] = (
                [{"type": "text", "text": text}] if text else []
            )
            content.extend(
                {"type": "tool_use", "id": call_id, "name": name, "input": args}
                for call_id, name, args in calls
            )
            return _json(
                200,
                {
                    "id": "msg_stage",
                    "type": "message",
                    "role": "assistant",
                    "model": request.get("model", ANTHROPIC_MODEL),
                    "content": content or [{"type": "text", "text": "{}"}],
                    "stop_reason": "tool_use" if calls else "end_turn",
                    "stop_sequence": None,
                    "usage": {"input_tokens": 1200, "output_tokens": 80},
                },
            )
        return _json(404, _anthropic_error("not_found_error", f"Unknown path {path}"))


def _openai_error(code: str, kind: str, message: str) -> dict:
    return {"error": {"message": message, "type": kind, "param": None, "code": code}}


def _anthropic_error(kind: str, message: str) -> dict:
    return {"type": "error", "error": {"type": kind, "message": message}}


def _text(content: Any) -> str:
    """Flatten a message's content, a string or a list of text parts, to one string."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(p.get("text", "")) for p in content if isinstance(p, dict))
    return ""


_STOPWORDS = frozenset(
    "a an and are by for from how in is it my of on or the to was what when where which who "
    "with your our does do did much many".split()
)


def _words(text: str) -> list[str]:
    return [w for w in re.findall(r"\w+", text.lower()) if w not in _STOPWORDS]


def embed(text: str, dims: int = DEFAULT_DIMENSIONS) -> list[float]:
    """A unit vector from hashed words, so texts that share words lie close together."""
    vector = [0.0] * dims
    for word in _words(text):
        h = int(hashlib.md5(word.encode()).hexdigest(), 16)  # noqa: S324 - not security
        vector[h % dims] += 1.0 if (h >> 8) % 2 else -1.0
        vector[(h >> 16) % dims] += 0.5
    norm = math.sqrt(sum(x * x for x in vector)) or 1.0
    return [x / norm for x in vector]


_MONTH = re.compile(r"\b(?:from|in) ([A-Z][a-z]+) (\d{4})\b")
# The stage cannot import the app's title reminder, so it cuts at its opening;
# test_fakes checks the app's reminder still starts with this.
TITLE_REMINDER_MARKER = "\n\nThis is the start of a conversation:"
_TODAY_LINE = re.compile(
    r"\AToday's date is [^\n]*\n(?:The person asking is [^\n]*\n)?\n"
)
_DOC_MARK = re.compile(r"\[(\d+)\]")

# One model turn the fake plays: its text and the tool calls it makes.
_Turn = tuple[str, list[tuple[str, dict[str, Any]]]]


def _openai_message(message: dict[str, Any]) -> dict[str, Any]:
    """A chat-completions message in the shape :func:`_agent_turn` reads."""
    role = message.get("role")
    if role == "assistant":
        calls = [
            (c["id"], c["function"]["name"]) for c in message.get("tool_calls") or []
        ]
        return {"role": "assistant", "calls": calls}
    if role == "tool":
        return {"role": "tool", "content": _text(message.get("content"))}
    return {"role": str(role), "text": _text(message.get("content"))}


def _anthropic_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Messages-API messages in the shape :func:`_agent_turn` reads."""
    out: list[dict[str, Any]] = []
    for message in messages:
        content = message.get("content")
        blocks = (
            [{"type": "text", "text": content}] if isinstance(content, str) else content
        )
        if message.get("role") == "assistant":
            calls = [
                (b["id"], b["name"]) for b in blocks if b.get("type") == "tool_use"
            ]
            out.append({"role": "assistant", "calls": calls})
            continue
        for block in blocks:
            if block.get("type") == "tool_result":
                out.append({"role": "tool", "content": _text(block.get("content"))})
            elif block.get("type") == "text":
                out.append({"role": "user", "text": block.get("text", "")})
    return out


def _play(
    messages: list[dict[str, Any]], with_tools: bool
) -> tuple[str, list[tuple[str, str, dict[str, Any]]]]:
    """The fake model's next turn: its text and its tool calls as (id, name, input).

    A call without tools is not the answering agent's, and gets an empty object.
    """
    if not with_tools:
        return "{}", []
    text, calls = _agent_turn(messages)
    made = sum(len(m["calls"]) for m in messages if m["role"] == "assistant")
    return text, [
        (f"call_{made + n}", name, args) for n, (name, args) in enumerate(calls)
    ]


def _question(text: str) -> str:
    """The question of a user message: the text after its date and asker lines."""
    text = text.split(TITLE_REMINDER_MARKER, 1)[0]
    return _TODAY_LINE.sub("", text, count=1).strip()


def _tool_json(content: str) -> dict:
    try:
        value = json.loads(content)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _documents(messages: list[dict[str, Any]]) -> dict[int, tuple[str, str]]:
    """Each document the tool results name, in the order met: id to (title, date)."""
    found: dict[int, tuple[str, str]] = {}
    for message in messages:
        if message["role"] != "tool":
            continue
        result = _tool_json(message["content"])
        for row in result.get("sources", []) + result.get("documents", []):
            ident = row.get("document_id", row.get("id"))
            if not isinstance(ident, int):
                continue
            title, date = found.get(ident, ("", ""))
            found[ident] = (
                row.get("title") or title,
                str(row.get("created") or date)[:10],
            )
    return found


def _agent_turn(messages: list[dict[str, Any]]) -> _Turn:
    """The turn the fake model plays next in the answering agent's tool loop.

    *messages* are ``{"role": "user", "text"}``, ``{"role": "assistant",
    "calls": [(id, name)]}`` and ``{"role": "tool", "content"}``. A new question
    searches, reads the documents it will cite, then gives its answer; a
    follow-up answers from the documents the earlier turns already hold.
    """
    last = max(i for i, m in enumerate(messages) if m["role"] == "user")
    asked = _question(messages[last]["text"])
    this_turn = messages[last + 1 :]
    key = normalise_question(asked)
    if key in CLARIFY_QUESTIONS:
        return CLARIFY_QUESTIONS[key], [
            ("final_answer", {"answer": CLARIFY_QUESTIONS[key]})
        ]
    follow_up = FOLLOW_UPS.get(key)
    if follow_up is not None:
        # The earlier answer may have come from the cache, with none of its tool
        # results kept; then the question is searched afresh.
        key = normalise_question(follow_up)
        earlier = _final_answer(key, _documents(messages[:last]), None)
        if earlier["sources"]:
            return "", [("final_answer", earlier)]
        asked = follow_up
    month = _MONTH.search(asked)
    asked_month = None
    if month:
        try:
            asked_month = datetime.strptime(f"{month[1]} {month[2]}", "%B %Y")  # noqa: DTZ007
        except ValueError:
            pass
    docs = _documents(this_turn)
    called = [
        name for m in this_turn if m["role"] == "assistant" for _, name in m["calls"]
    ]
    if not called:
        args: dict[str, Any] = {"query": asked}
        if asked_month:
            last_day = calendar.monthrange(asked_month.year, asked_month.month)[1]
            args["query"] = _MONTH.sub("", asked).strip()
            args["filters"] = {
                "date_from": asked_month.strftime("%Y-%m-01"),
                "date_to": asked_month.strftime(f"%Y-%m-{last_day}"),
            }
        return "", [("semantic_search", args)]
    known = KNOWN_ANSWERS.get(key)
    held = {title for title, _ in docs.values()}
    missing = [title for title in known.titles if title not in held] if known else []
    if missing and called.count("semantic_search") < 3:
        # The first search missed a document the answer needs; look for it by name.
        return "", [("semantic_search", {"query": missing[0]})]
    answer = _final_answer(key, docs, asked_month)
    if called[-1] == "semantic_search" and answer["sources"]:
        time.sleep(READ_DELAY)
        return "", [("fetch_documents", {"document_ids": answer["sources"][:5]})]
    return "", [("final_answer", answer)]


def _long_date(iso: str) -> str:
    day = datetime.strptime(iso, "%Y-%m-%d")  # noqa: DTZ007 - a calendar date
    return f"{day.day} {day:%B}"


def _final_answer(
    key: str, docs: dict[int, tuple[str, str]], month: datetime | None
) -> dict[str, Any]:
    """The arguments of ``final_answer`` for *key*, given the documents found."""
    known = KNOWN_ANSWERS.get(key)
    titles = {i: t for i, (t, _) in docs.items()}
    dates = {i: d for i, (_, d) in docs.items() if d}
    if key in UNANSWERABLE_QUESTIONS:
        return {
            "answer": "Nothing in your documents answers that.",
            "sources": [],
            "status": "not_found",
        }
    by_title = {t: i for i, t in titles.items()}
    if known and all(t in by_title for t in known.titles):
        cited = [by_title[t] for t in known.titles]
        return {
            "answer": _DOC_MARK.sub(r"[doc \1]", known.text.format(*cited)),
            "blocks": [_cite_ids(block, cited) for block in known.blocks],
            "sources": cited,
            "status": "answered",
        }
    if month and (
        in_month := [i for i in docs if dates.get(i, "").startswith(f"{month:%Y-%m}")]
    ):
        # A question about a month is a listing: name each document dated in it
        # and its day, earliest first.
        cited = sorted(in_month, key=lambda i: dates[i])
        items = [
            f"**{titles.get(i) or 'a document'}** [doc {i}] on {_long_date(dates[i])}"
            for i in cited
        ]
        listed = (
            items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"
        )
        count = f"{len(items)} document{'s' if len(items) > 1 else ''}"
        text = f"You have {count} dated {month:%B %Y}: {listed}."
    elif docs:
        cited = list(docs)[:2]
        names = " and ".join(
            f"**{titles.get(i) or 'a document'}** [doc {i}]" for i in cited
        )
        text = (
            f"The closest matches in your documents are {names}. Open a source to read "
            "the amounts, dates and references in full."
        )
    else:
        return {
            "answer": "Nothing in your documents answers that.",
            "sources": [],
            "status": "answered",
        }
    return {"answer": text, "sources": cited, "status": "answered"}


def _cite_ids(value: Any, cited: list[int]) -> Any:
    """*value* with each ``cite`` list of title indexes turned into document ids."""
    if isinstance(value, dict):
        return {
            k: [cited[n] for n in v] if k == "cite" else _cite_ids(v, cited)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_cite_ids(v, cited) for v in value]
    return value


_PNG_CACHE: list[bytes] = []


def thumbnail_png(width: int = 300, height: int = 420) -> bytes:
    """A small page-like PNG: off-white paper with grey lines of 'text'."""
    if _PNG_CACHE:
        return _PNG_CACHE[0]
    rows = []
    for y in range(height):
        row = bytearray([0])
        for x in range(width):
            ink = (
                40 < x < width - 40
                and 50 < y < height - 40
                and y % 14 < 3
                and (y > 90 or x < 140)
            )
            row += bytes((70, 80, 100) if ink else (250, 249, 245))
        rows.append(bytes(row))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data))
        )

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(b"".join(rows)))
        + chunk(b"IEND", b"")
    )
    _PNG_CACHE.append(png)
    return png


def document_pdf(title: str, content: str) -> bytes:
    """A one-page PDF with the title and the start of the text, wrapped."""
    words = (title + ". " + content).split()
    lines, line = [], ""
    for word in words:
        if len(line) + len(word) > 80:
            lines.append(line)
            line = ""
        line = f"{line} {word}".strip()
    lines.append(line)

    def escape(s: str) -> str:
        s = s.encode("latin-1", "replace").decode("latin-1")
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    text = " ".join(f"({escape(s)}) Tj T*" for s in lines[:48])
    stream = f"BT /F1 11 Tf 14 TL 56 780 Td {text} ET"
    objects = [
        "<</Type/Catalog/Pages 2 0 R>>",
        "<</Type/Pages/Kids[3 0 R]/Count 1>>",
        "<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Contents 4 0 R"
        "/Resources<</Font<</F1 5 0 R>>>>>>",
        f"<</Length {len(stream.encode('latin-1'))}>>\nstream\n{stream}\nendstream",
        "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for n, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{n} 0 obj\n{obj}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += "".join(f"{o:010d} 00000 n \n" for o in offsets).encode()
    trailer = (
        f"trailer<</Size {len(objects) + 1}/Root 1 0 R>>\nstartxref\n{xref}\n%%EOF"
    )
    return out + trailer.encode()
