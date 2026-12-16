"""Boot the real app (search server serving web/dist, plus its daemons) against the fakes.

    python -m tests.browser.stage populated fresh [--documents N] [--json FILE] [--keep]

Each named state gets its own fakes, free loopback ports and a temporary data
folder, so states never share a database. The command prints each state's URL
and sign-in details, writes them as JSON with ``--json``, and runs until
interrupted, then stops everything and deletes the data (``--keep`` keeps it).

States:
  fresh           never set up: the setup wizard, with a known setup token
  fresh-N         another fresh install (fresh-1, fresh-2 ...), for specs that finish setup
  populated       admin, member and read-only users; the sample archive indexed
  paperless-down  populated, then Paperless stops answering
  ai-quota        populated, then the AI providers report their quota used up
  rebuilding      populated, then an index rebuild held part-way by a slow Paperless

The last three index 300 generated documents, not --documents, to boot faster.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from tests.browser.fakes import (
    ANTHROPIC_KEY,
    OPENAI_KEY,
    PAPERLESS_TOKEN,
    FakeAI,
    FakePaperless,
)
from tests.browser.sample import build_archive

REPO = Path(__file__).resolve().parents[2]
DIST = REPO / "web" / "dist"
STATES = ("fresh", "populated", "paperless-down", "ai-quota", "rebuilding")
# Someone else's development servers listen here.
_RESERVED_PORTS = frozenset({8772, 8773})
_REBUILD_PAGE_DELAY = 300.0
_BROKEN_BULK = 300

USERS = [
    {
        "username": "admin",
        "password": "Stage-Admin-Pass-2026",
        "role": "admin",
        "display_name": "Alex Morgan",
        "email": "alex@example.test",
    },
    {
        "username": "maria",
        "password": "Stage-Member-Pass-2026",
        "role": "member",
        "display_name": "Maria Lopes",
        "email": "maria@example.test",
    },
    {
        "username": "tom",
        "password": "Stage-Reader-Pass-2026",
        "role": "readonly",
        "display_name": "Tom Reader",
        "email": None,
    },
]

_DAEMONS = {
    "indexer": "indexer.daemon",
    "ocr": "ocr.daemon",
    "classifier": "classifier.daemon",
}


def state_kind(name: str) -> str:
    """The state a name stands for: ``fresh-3`` is a third, separate ``fresh``."""
    return "fresh" if re.fullmatch(r"fresh-\d+", name) else name


def _state_name(name: str) -> str:
    if name not in STATES and state_kind(name) not in STATES:
        raise argparse.ArgumentTypeError(f"unknown state {name!r}")
    return name


class StageError(RuntimeError):
    pass


def free_port() -> int:
    """A loopback port nothing listens on, never one of the reserved ones."""
    while True:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = int(sock.getsockname()[1])
        if port not in _RESERVED_PORTS:
            return port


class _Client:
    """JSON over HTTP to one app, carrying the session cookie once signed in."""

    def __init__(self, base: str) -> None:
        self.base = base
        self.cookie = ""

    def call(self, method: str, path: str, body: dict | None = None) -> tuple[int, Any]:
        headers = {"Origin": self.base, "Content-Type": "application/json"}
        if self.cookie:
            headers["Cookie"] = self.cookie
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(self.base + path, data, headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 - loopback
                cookie = response.headers.get("Set-Cookie")
                if cookie:
                    self.cookie = cookie.split(";", 1)[0]
                raw = response.read()
                return response.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode(errors="replace")

    def expect(self, method: str, path: str, body: dict | None = None) -> Any:
        status, payload = self.call(method, path, body)
        if status >= 400:
            raise StageError(f"{method} {path} answered {status}: {payload}")
        return payload


class Stage:
    """One named state: its fakes, its data folder and its app processes."""

    def __init__(
        self, state: str, root: Path, documents: int, stop: threading.Event
    ) -> None:
        self.state = state
        self.kind = state_kind(state)
        self._stop = stop
        self.dir = root / state
        self.dir.mkdir(parents=True)
        # The broken states only need an archive to break, which boots much faster.
        bulk = (
            documents
            if self.kind in ("populated", "fresh")
            else min(documents, _BROKEN_BULK)
        )
        self.archive = build_archive(bulk)
        self.paperless = FakePaperless(self.archive)
        self.ai = FakeAI()
        self.port = free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self.setup_token: str | None = None
        self._processes: dict[str, subprocess.Popen[bytes]] = {}

    def _env(self) -> dict[str, str]:
        keep = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "SYSTEMROOT")
        # Built from scratch so no real key or URL in the caller's shell reaches the app.
        env = {k: os.environ[k] for k in keep if k in os.environ}
        env.update(
            {
                "PYTHONPATH": str(REPO / "src"),
                "TZ": "UTC",
                "LOG_FORMAT": "json",
                "ALLOW_INSECURE_HTTP": "true",
                "SEARCH_SERVER_HOST": "127.0.0.1",
                "SEARCH_SERVER_PORT": str(self.port),
                "FRONTEND_DIST": str(DIST),
                "APP_DB_PATH": str(self.dir / "app.db"),
                "INDEX_DB_PATH": str(self.dir / "index.db"),
                # The SDKs read these, so a key typed into a Test button reaches the fake.
                "OPENAI_BASE_URL": self.ai.openai_base_url,
                "ANTHROPIC_BASE_URL": self.ai.url,
                "OLLAMA_BASE_URL": self.ai.ollama_base_url,
                "NO_PROXY": "*",
                "no_proxy": "*",
                "MAX_RETRY_BACKOFF_SECONDS": "2",
                # Hashed-word vectors score far below real embeddings, so the
                # similarity floor tuned for those would turn good questions away;
                # set here, a wizard-made install starts with it off as well.
                "SEARCH_GATE_RELEVANCE": "false",
                # The least a lookup may read whole, so the sample's long insurance
                # documents overflow it and are noted instead.
                "SEARCH_LOOKUP_READ_TOKENS": "8000",
            }
        )
        if self.kind == "fresh":
            # What docker compose gives a first run: every secret passed, blank.
            env.update(
                {
                    "PAPERLESS_URL": "",
                    "PAPERLESS_TOKEN": "",
                    "OPENAI_API_KEY": "",
                    "ANTHROPIC_API_KEY": "",
                    "LLM_PROVIDER": "",
                    "PRE_TAG_ID": "",
                    "POST_TAG_ID": "",
                    "ERROR_TAG_ID": "",
                    "APP_SECRET_KEY": "",
                }
            )
        else:
            env.update(
                {
                    "PAPERLESS_URL": self.paperless.url,
                    "PAPERLESS_TOKEN": PAPERLESS_TOKEN,
                    "OPENAI_API_KEY": OPENAI_KEY,
                    "LLM_PROVIDER": "openai",
                    "EMBEDDING_PROVIDER": "openai",
                    "EMBEDDING_DIMENSIONS": "64",
                }
            )
        return env

    def _spawn(self, name: str, module: str) -> None:
        log = (self.dir / f"{name}.log").open("wb")
        self._processes[name] = subprocess.Popen(  # noqa: S603 - fixed argv
            [sys.executable, "-c", f"from {module} import main; main()"],
            env=self._env(),
            cwd=REPO,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        log.close()

    def _log_tail(self, name: str, lines: int = 15) -> str:
        text = (self.dir / f"{name}.log").read_text(errors="replace")
        return "\n".join(text.splitlines()[-lines:])

    def _wait(self, what: str, check: Any, timeout: float) -> Any:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self._stop.is_set():
                raise StageError(f"{self.state}: stopped while waiting for {what}")
            for name, proc in self._processes.items():
                if proc.poll() is not None:
                    raise StageError(
                        f"{self.state}: {name} exited\n{self._log_tail(name)}"
                    )
            result = check()
            if result:
                return result
            time.sleep(0.5)
        raise StageError(f"{self.state}: timed out waiting for {what}")

    def boot(self) -> None:
        self._spawn("server", "search.api")
        client = _Client(self.url)

        def answering() -> bool:
            try:
                return client.call("GET", "/api/setup/status")[0] == 200
            except OSError:
                return False

        self._wait("the server", answering, 90)
        match = re.search(
            r"SETUP TOKEN: ([\w-]+)", (self.dir / "server.log").read_text()
        )
        self.setup_token = match.group(1) if match else None
        if self.kind == "fresh":
            status, _ = client.call("GET", "/api/healthz")
            if status != 200:
                raise StageError(f"{self.state}: healthz answered {status}, not 200")
            # As in compose, the workers run from the start and wait for setup.
            self._spawn_daemons()
        else:
            self._populate(client)

    def _spawn_daemons(self) -> None:
        # One at a time: each daemon runs the databases' migrations on start.
        for name, module in _DAEMONS.items():
            self._spawn(name, module)
            time.sleep(1)

    def _populate(self, client: _Client) -> None:
        admin, *others = USERS
        client.expect(
            "POST",
            "/api/setup",
            {
                "token": self.setup_token,
                "username": admin["username"],
                "password": admin["password"],
            },
        )
        self.setup_token = None
        client.expect(
            "POST",
            "/api/auth/login",
            {
                "username": admin["username"],
                "password": admin["password"],
                "remember": True,
            },
        )
        me = client.expect("GET", "/api/auth/me")["user"]
        client.expect(
            "PATCH",
            f"/api/users/{me['id']}",
            {"display_name": admin["display_name"], "email": admin["email"]},
        )
        for user in others:
            client.expect(
                "POST", "/api/users", {k: v for k, v in user.items() if v is not None}
            )
        self._spawn_daemons()
        expected = self.archive.indexable_count()
        self._wait(
            f"{expected} documents to be indexed",
            lambda: (
                client.expect("GET", "/api/stats/public")["document_count"] >= expected
            ),
            600,
        )
        if self.kind == "paperless-down":
            self.paperless.set_down(True)
        elif self.kind == "ai-quota":
            self.ai.quota_exceeded = True
        elif self.kind == "rebuilding":
            self.paperless.list_delay = _REBUILD_PAGE_DELAY
            client.expect("POST", "/api/index/rebuild")
            self._wait(
                "the rebuild to start",
                lambda: (
                    client.expect("GET", "/api/stats/public")["document_count"]
                    < expected
                ),
                120,
            )

    def describe(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "setup_token": self.setup_token,
            "users": [] if self.kind == "fresh" else USERS,
            "paperless_url": self.paperless.url,
            "paperless_token": PAPERLESS_TOKEN,
            "openai_key": OPENAI_KEY,
            "anthropic_key": ANTHROPIC_KEY,
            "ollama_url": self.ai.ollama_base_url,
            "logs": str(self.dir),
        }

    def check_alive(self) -> None:
        for name, proc in self._processes.items():
            if proc.poll() is not None:
                raise StageError(f"{self.state}: {name} exited\n{self._log_tail(name)}")

    def stop(self) -> None:
        for proc in self._processes.values():
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGTERM)
        for proc in self._processes.values():
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
        self.paperless.close()
        self.ai.close()


def _summary(stages: list[Stage]) -> str:
    lines = []
    for stage in stages:
        lines.append(f"{stage.state:<15} {stage.url}")
        if stage.setup_token:
            lines.append(f"{'':<15} setup token  {stage.setup_token}")
        for user in [] if stage.kind == "fresh" else USERS:
            lines.append(
                f"{'':<15} {user['role']:<12} {user['username']} / {user['password']}"
            )
        lines.append(
            f"{'':<15} Paperless    {stage.paperless.url}  token {PAPERLESS_TOKEN}"
        )
        lines.append(
            f"{'':<15} OpenAI key   {OPENAI_KEY}   Anthropic key {ANTHROPIC_KEY}"
        )
        lines.append(f"{'':<15} Ollama       {stage.ai.ollama_base_url}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m tests.browser.stage",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("states", nargs="+", type=_state_name, metavar="STATE")
    parser.add_argument(
        "--documents",
        type=int,
        default=2400,
        help="generated documents on top of the hand-written ones (default 2400)",
    )
    parser.add_argument(
        "--json", type=Path, help="write each state's URL and details here once ready"
    )
    parser.add_argument(
        "--keep", action="store_true", help="keep the data folder on exit"
    )
    args = parser.parse_args(argv)

    if not (DIST / "index.html").is_file():
        print(
            f"{DIST}/index.html is missing: run `npm run build` in web/ first.",
            file=sys.stderr,
        )
        return 2

    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda *_: stop.set())

    root = Path(tempfile.mkdtemp(prefix="paperless-ai-stage-"))
    stages: list[Stage] = []
    code = 0
    try:
        for state in dict.fromkeys(args.states):
            if stop.is_set():
                raise StageError("stopped before the stage was ready")
            stages.append(Stage(state, root, args.documents, stop))
        with ThreadPoolExecutor(len(stages)) as pool:
            for future in [pool.submit(stage.boot) for stage in stages]:
                try:
                    future.result()
                except BaseException:
                    # The pool's exit waits for the other boots: tell them to give up now.
                    stop.set()
                    raise
        if args.json:
            temp = args.json.with_suffix(".tmp")
            temp.write_text(
                json.dumps({s.state: s.describe() for s in stages}, indent=2)
            )
            temp.replace(args.json)
        print(_summary(stages), flush=True)
        print(f"\nData in {root}. Stop with Ctrl-C.", flush=True)
        while not stop.wait(1):
            for stage in stages:
                stage.check_alive()
    except StageError as exc:
        print(exc, file=sys.stderr)
        code = 1
    finally:
        for stage in stages:
            stage.stop()
        if not args.keep:
            shutil.rmtree(root, ignore_errors=True)
    return code


if __name__ == "__main__":
    sys.exit(main())
