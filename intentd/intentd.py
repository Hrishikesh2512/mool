#!/usr/bin/env python3
"""
intentd -- Mool's user-session intent daemon (v1 prototype).

Pipeline:   text intent -> IntentParser (deterministic grammar)
                        -> ContextEngine (vector search over activity spans)
                        -> ActionCompiler (systemd transient units)
                        -> Executor (allowlisted argv only)

v1 constraints (locked in the Phase 1 design review):
  * Parsing is a strict grammar, never generative. Embeddings are used only
    to *resolve* semantic queries against the span index.
  * Actuation is strictly restorative: spawn terminals/editors, set working
    directories, hold systemd inhibitor locks. No file mutation, no config
    edits, no process killing beyond units intentd itself created.
  * Observation is opt-in: `start <slug>` creates a mool-task-*.scope, which
    is the unit moold's eBPF sensors are allowed to watch in detail.

Runs in two modes:
  intentd one "resume billing bug"      # parse/compile/execute one intent
  intentd serve                         # JSON-lines daemon on a unix socket
                                        # (supports systemd socket activation)
Utilities:
  intentd seed-demo                     # insert fake spans so resume/gather
                                        # work before moold exists
  intentd --dry-run one "..."           # print the compiled plan, run nothing
"""

import json
import os
import re
import zlib
import shlex
import socket
import sqlite3
import struct
import subprocess
import sys
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path

# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------

XDG_DATA = Path(os.environ.get("XDG_DATA_HOME", "~/.local/share")).expanduser()
XDG_RUNTIME = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp"))

DB_PATH = Path(os.environ.get("MOOL_DB", XDG_DATA / "mool" / "spans.db"))
SOCKET_PATH = XDG_RUNTIME / "mool" / "intentd.sock"

TERMINAL = os.environ.get("MOOL_TERMINAL", "foot")
EDITOR = os.environ.get("MOOL_EDITOR", "nvim")

EMBED_DIM = 384  # all-MiniLM-L6-v2
SCORE_FLOOR = 0.25  # below this, refuse to guess what the user meant

# The only binaries the executor will ever invoke. This is the actuation
# blast-radius guarantee: even a bug in the compiler cannot produce an argv
# the executor will run unless it starts with one of these.
ALLOWED_BINARIES = {"systemd-run", "systemctl"}

TASK_SLICE = "mool-tasks.slice"
# Closing a task window kills the terminal mid-session; that's the normal
# end of a task's life, not a failure worth a red unit in systemctl.
TASK_EXIT_OK = "--property=SuccessExitStatus=1 SIGHUP SIGTERM"
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")


# --------------------------------------------------------------------------
# Data model
# --------------------------------------------------------------------------

@dataclass
class Span:
    """One sessionized activity span, as produced by moold's enricher."""
    id: int | None
    task: str                 # mool-task-<slug> this span belongs to
    digest: str               # NL summary; this is what gets embedded
    cwd: str
    branch: str | None
    started_at: float
    ended_at: float
    files: list = field(default_factory=list)      # [{"path":..., "line":...}]
    endpoints: list = field(default_factory=list)  # ["api.stripe.com", ...]


@dataclass
class Command:
    argv: list
    description: str


@dataclass
class Plan:
    intent: str
    commands: list            # list[Command]
    notes: list = field(default_factory=list)


class IntentError(Exception):
    pass


# --------------------------------------------------------------------------
# Embedder -- sentence-transformers if available, hashing fallback otherwise
# --------------------------------------------------------------------------

class Embedder:
    """Embeds digests and queries into the same 384-dim space.

    The hashing fallback exists so the whole pipeline is testable on a
    machine without the ML stack; it is *not* semantically meaningful
    beyond keyword overlap.
    """

    def __init__(self):
        self._model = None
        self._backend = None

    def _load(self):
        if self._backend:
            return
        try:
            from sentence_transformers import SentenceTransformer
            self._model = SentenceTransformer("all-MiniLM-L6-v2")
            self._backend = "minilm"
        except ImportError:
            self._backend = "hashing"

    def encode(self, text: str) -> list[float]:
        self._load()
        if self._backend == "minilm":
            vec = self._model.encode([text], normalize_embeddings=True)[0]
            return [float(x) for x in vec]
        return self._hash_embed(text)

    @staticmethod
    def _hash_embed(text: str) -> list[float]:
        vec = [0.0] * EMBED_DIM
        for token in re.findall(r"[a-z0-9]+", text.lower()):
            # crc32, not hash(): embeddings must be stable across processes
            h = zlib.crc32(token.encode())
            vec[h % EMBED_DIM] += 1.0 if (h >> 16) & 1 else -1.0
        norm = sum(x * x for x in vec) ** 0.5 or 1.0
        return [x / norm for x in vec]


# --------------------------------------------------------------------------
# VectorStore -- sqlite with brute-force cosine; sqlite-vec when present
# --------------------------------------------------------------------------

class VectorStore:
    """Spans + embeddings in a single sqlite file.

    Brute-force search is exact and fast enough well past 100k spans
    (a 384-dim dot product over 100k rows is ~15M multiply-adds).
    If the sqlite-vec extension is importable we use its vec0 virtual
    table for ANN instead, with the identical interface.
    """

    def __init__(self, path: Path = DB_PATH):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path))
        self.db.execute("PRAGMA journal_mode=WAL")
        self._vec_ext = self._try_load_sqlite_vec()
        self._migrate()

    def _try_load_sqlite_vec(self) -> bool:
        try:
            import sqlite_vec
            self.db.enable_load_extension(True)
            sqlite_vec.load(self.db)
            self.db.enable_load_extension(False)
            return True
        except (ImportError, sqlite3.OperationalError):
            return False

    def _migrate(self):
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS spans (
                id          INTEGER PRIMARY KEY,
                task        TEXT NOT NULL,
                digest      TEXT NOT NULL,
                cwd         TEXT NOT NULL,
                branch      TEXT,
                started_at  REAL NOT NULL,
                ended_at    REAL NOT NULL,
                files       TEXT NOT NULL DEFAULT '[]',
                endpoints   TEXT NOT NULL DEFAULT '[]'
            );
            CREATE TABLE IF NOT EXISTS vectors (
                span_id INTEGER PRIMARY KEY REFERENCES spans(id),
                vec     BLOB NOT NULL
            );
        """)
        if self._vec_ext:
            self.db.execute(
                f"CREATE VIRTUAL TABLE IF NOT EXISTS vec_index USING "
                f"vec0(span_id INTEGER PRIMARY KEY, embedding float[{EMBED_DIM}])"
            )
        self.db.commit()

    @staticmethod
    def _pack(vec: list[float]) -> bytes:
        return struct.pack(f"{len(vec)}f", *vec)

    @staticmethod
    def _unpack(blob: bytes) -> list[float]:
        return list(struct.unpack(f"{len(blob) // 4}f", blob))

    def add_span(self, span: Span, embedding: list[float]) -> int:
        cur = self.db.execute(
            "INSERT INTO spans (task, digest, cwd, branch, started_at, "
            "ended_at, files, endpoints) VALUES (?,?,?,?,?,?,?,?)",
            (span.task, span.digest, span.cwd, span.branch, span.started_at,
             span.ended_at, json.dumps(span.files), json.dumps(span.endpoints)),
        )
        span_id = cur.lastrowid
        blob = self._pack(embedding)
        self.db.execute(
            "INSERT INTO vectors (span_id, vec) VALUES (?,?)", (span_id, blob))
        if self._vec_ext:
            self.db.execute(
                "INSERT INTO vec_index (span_id, embedding) VALUES (?,?)",
                (span_id, blob))
        self.db.commit()
        return span_id

    def search(self, query_vec: list[float], k: int = 5) -> list[tuple]:
        """Returns [(cosine_score, Span)] best-first. Vectors are normalized
        at encode time, so dot product == cosine similarity."""
        if self._vec_ext:
            rows = self.db.execute(
                "SELECT span_id, distance FROM vec_index "
                "WHERE embedding MATCH ? ORDER BY distance LIMIT ?",
                (self._pack(query_vec), k)).fetchall()
            scored = [(1.0 - dist / 2.0, sid) for sid, dist in rows]
        else:
            scored = []
            for sid, blob in self.db.execute("SELECT span_id, vec FROM vectors"):
                vec = self._unpack(blob)
                score = sum(a * b for a, b in zip(query_vec, vec))
                scored.append((score, sid))
            scored.sort(reverse=True)
            scored = scored[:k]
        return [(score, self._load_span(sid)) for score, sid in scored]

    def _load_span(self, span_id: int) -> Span:
        row = self.db.execute(
            "SELECT id, task, digest, cwd, branch, started_at, ended_at, "
            "files, endpoints FROM spans WHERE id=?", (span_id,)).fetchone()
        return Span(id=row[0], task=row[1], digest=row[2], cwd=row[3],
                    branch=row[4], started_at=row[5], ended_at=row[6],
                    files=json.loads(row[7]), endpoints=json.loads(row[8]))

    def count(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM spans").fetchone()[0]


# --------------------------------------------------------------------------
# IntentParser -- strict grammar, no generation
# --------------------------------------------------------------------------

@dataclass
class Intent:
    verb: str
    slots: dict


class IntentParser:
    """Grammar:
        start <slug> [in <path>]
        resume <query...>
        gather <query...>
        hold awake <duration>        duration: 45m | 2h | 90s
        release
        status
    """

    DURATION_RE = re.compile(r"^(\d+)([smh])$")

    def parse(self, text: str) -> Intent:
        words = shlex.split(text.strip())
        if not words:
            raise IntentError("empty intent")
        verb, rest = words[0].lower(), words[1:]

        if verb == "start":
            if not rest:
                raise IntentError("usage: start <slug> [in <path>]")
            slug = rest[0]
            if not SLUG_RE.match(slug):
                raise IntentError(f"bad slug {slug!r}: lowercase, digits, dashes")
            cwd = None
            if len(rest) >= 3 and rest[1] == "in":
                cwd = str(Path(rest[2]).expanduser())
            return Intent("start", {"slug": slug, "cwd": cwd})

        if verb in ("resume", "gather"):
            if not rest:
                raise IntentError(f"usage: {verb} <query>")
            return Intent(verb, {"query": " ".join(rest)})

        if verb == "hold":
            if len(rest) != 2 or rest[0] != "awake":
                raise IntentError("usage: hold awake <duration>  e.g. hold awake 45m")
            m = self.DURATION_RE.match(rest[1])
            if not m:
                raise IntentError(f"bad duration {rest[1]!r}: use 90s, 45m, or 2h")
            secs = int(m.group(1)) * {"s": 1, "m": 60, "h": 3600}[m.group(2)]
            return Intent("hold", {"seconds": secs, "raw": rest[1]})

        if verb == "release":
            return Intent("release", {})

        if verb == "status":
            return Intent("status", {})

        raise IntentError(f"unknown verb {verb!r} "
                          "(know: start, resume, gather, hold, release, status)")


# --------------------------------------------------------------------------
# ActionCompiler -- intents to systemd transient units
# --------------------------------------------------------------------------

class ActionCompiler:
    """Every plan is a list of allowlisted argvs. The compiler builds them;
    it never executes anything itself."""

    def __init__(self, store: VectorStore, embedder: Embedder):
        self.store = store
        self.embedder = embedder

    def compile(self, intent: Intent) -> Plan:
        method = getattr(self, f"_compile_{intent.verb}")
        return method(intent.slots)

    # -- verbs ------------------------------------------------------------

    def _compile_start(self, slots) -> Plan:
        slug, cwd = slots["slug"], slots["cwd"] or str(Path.home())
        unit = f"mool-task-{slug}"
        return Plan(
            intent=f"start {slug}",
            commands=[Command(
                argv=["systemd-run", "--user", f"--unit={unit}",
                      f"--slice={TASK_SLICE}", TASK_EXIT_OK,
                      f"--description=Mool task: {slug}",
                      f"--property=WorkingDirectory={cwd}",
                      "--", TERMINAL],
                description=f"open terminal for task '{slug}' at {cwd}")],
            notes=[f"moold will now observe cgroup of {unit} in detail "
                   "(opt-in scope monitoring)"])

    def _compile_resume(self, slots) -> Plan:
        score, span = self._resolve(slots["query"])
        # systemd WorkingDirectory= does not expand ~/...; emit absolute paths.
        # Leave already-absolute POSIX paths untouched (moold stores those).
        if span.cwd.startswith("~"):
            span.cwd = str(Path(span.cwd).expanduser())
        slug = span.task.removeprefix("mool-task-")
        ts = time.strftime("%Y-%m-%d %H:%M", time.localtime(span.ended_at))
        commands = [Command(
            argv=["systemd-run", "--user", f"--unit={span.task}",
                  f"--slice={TASK_SLICE}", TASK_EXIT_OK,
                  f"--description=Mool task: {slug} (resumed)",
                  f"--property=WorkingDirectory={span.cwd}",
                  "--", TERMINAL],
            description=f"terminal at {span.cwd}")]
        if span.files:
            top = span.files[0]
            edit_cmd = [EDITOR]
            if top.get("line"):
                edit_cmd.append(f"+{top['line']}")
            edit_cmd.append(top["path"])
            commands.append(Command(
                argv=["systemd-run", "--user", f"--unit={span.task}-editor",
                      f"--slice={TASK_SLICE}", TASK_EXIT_OK,
                      f"--property=WorkingDirectory={span.cwd}",
                      "--", TERMINAL, "--"] + edit_cmd,
                description=f"editor at {top['path']}"
                            + (f":{top['line']}" if top.get("line") else "")))
        notes = [f"matched span (score {score:.2f}, last active {ts}): "
                 f"{span.digest}"]
        if span.branch:
            notes.append(f"git branch was: {span.branch} (not switched -- "
                         "restorative actions only)")
        return Plan(intent=f"resume -> {slug}", commands=commands, notes=notes)

    def _compile_gather(self, slots) -> Plan:
        query_vec = self.embedder.encode(slots["query"])
        hits = self.store.search(query_vec, k=8)
        notes = []
        for score, span in hits:
            if score < SCORE_FLOOR:
                continue
            ts = time.strftime("%Y-%m-%d", time.localtime(span.ended_at))
            files = ", ".join(f["path"] for f in span.files[:4]) or "(no files)"
            notes.append(f"[{score:.2f}] {ts} {span.task}: {span.digest}"
                         f"\n        {files}")
        if not notes:
            notes = ["nothing in semantic memory matches that query"]
        # gather is presentational: it compiles to zero system actions.
        return Plan(intent=f"gather: {slots['query']}", commands=[], notes=notes)

    def _compile_hold(self, slots) -> Plan:
        # systemd-inhibit holds the lock for exactly as long as its child
        # lives; wrapping it in a named transient unit makes the hold
        # visible in systemctl and cancellable via `release`.
        return Plan(
            intent=f"hold awake {slots['raw']}",
            commands=[Command(
                argv=["systemd-run", "--user", "--unit=mool-hold-awake",
                      "--description=Mool: holding machine awake",
                      "--", "systemd-inhibit", "--what=sleep:idle",
                      "--who=mool", f"--why=user intent: hold awake {slots['raw']}",
                      "sleep", str(slots["seconds"])],
                description=f"inhibit sleep/idle for {slots['raw']}")])

    def _compile_release(self, slots) -> Plan:
        return Plan(
            intent="release",
            commands=[Command(
                argv=["systemctl", "--user", "stop", "mool-hold-awake.service"],
                description="drop the awake hold")])

    def _compile_status(self, slots) -> Plan:
        return Plan(
            intent="status",
            commands=[Command(
                argv=["systemctl", "--user", "list-units", "mool-task-*",
                      "mool-hold-awake.service", "--output=json", "--no-pager"],
                description="list live Mool units")])

    # -- helpers ----------------------------------------------------------

    def _resolve(self, query: str) -> tuple:
        if self.store.count() == 0:
            raise IntentError("semantic memory is empty -- run "
                              "'intentd seed-demo' or start moold")
        hits = self.store.search(self.embedder.encode(query), k=1)
        score, span = hits[0]
        if score < SCORE_FLOOR:
            raise IntentError(
                f"no confident match for {query!r} (best score {score:.2f}); "
                "try 'gather' to browse instead")
        return score, span


# --------------------------------------------------------------------------
# Executor -- the only place subprocess is touched
# --------------------------------------------------------------------------

class Executor:
    def __init__(self, dry_run: bool = False):
        self.dry_run = dry_run

    def run(self, plan: Plan) -> list[str]:
        output = [f"intent: {plan.intent}"]
        output += [f"  note: {n}" for n in plan.notes]
        for cmd in plan.commands:
            self._validate(cmd.argv)
            line = " ".join(shlex.quote(a) for a in cmd.argv)
            if self.dry_run:
                output.append(f"  would run [{cmd.description}]: {line}")
                continue
            proc = subprocess.run(cmd.argv, capture_output=True, text=True)
            if proc.returncode != 0:
                output.append(f"  FAILED [{cmd.description}]: "
                              f"{proc.stderr.strip() or proc.returncode}")
            else:
                output.append(f"  ok [{cmd.description}]")
                if proc.stdout.strip():
                    output.append(proc.stdout.rstrip())
        return output

    @staticmethod
    def _validate(argv: list):
        if not argv or Path(argv[0]).name not in ALLOWED_BINARIES:
            raise IntentError(f"executor refuses {argv[:1]!r}: not allowlisted")
        if argv[0] in ("systemd-run", "systemctl") and "--user" not in argv:
            raise IntentError("executor refuses system-manager actions: "
                              "user units only in v1")


# --------------------------------------------------------------------------
# Daemon mode -- JSON lines over a unix socket, socket-activatable
# --------------------------------------------------------------------------

def serve(parser, compiler, executor):
    if os.environ.get("LISTEN_FDS") == "1":          # systemd socket activation
        sock = socket.socket(fileno=3)
    else:
        SOCKET_PATH.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        SOCKET_PATH.unlink(missing_ok=True)
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.bind(str(SOCKET_PATH))
        os.chmod(SOCKET_PATH, 0o600)
        sock.listen(8)
    print(f"intentd listening", file=sys.stderr)

    while True:
        conn, _ = sock.accept()
        with conn, conn.makefile("rw", encoding="utf-8") as stream:
            for line in stream:
                try:
                    req = json.loads(line)
                    plan = compiler.compile(parser.parse(req["intent"]))
                    out = executor.run(plan)
                    resp = {"ok": True, "output": out,
                            "plan": [asdict(c) for c in plan.commands]}
                except (IntentError, KeyError, json.JSONDecodeError) as e:
                    resp = {"ok": False, "error": str(e)}
                stream.write(json.dumps(resp) + "\n")
                stream.flush()


# --------------------------------------------------------------------------
# Demo seeds -- stand in for moold until the sensor mesh lands
# --------------------------------------------------------------------------

def seed_demo(store: VectorStore, embedder: Embedder):
    now = time.time()
    seeds = [
        Span(None, "mool-task-billing",
             "debugging the billing proration bug: edited invoice models and "
             "billing tests, ran pytest against the stripe sandbox",
             "~/work/billing", "fix/proration", now - 90000, now - 82000,
             files=[{"path": "models/invoice.py", "line": 88},
                    {"path": "tests/test_billing.py", "line": 142}],
             endpoints=["api.stripe.com"]),
        Span(None, "mool-task-visa",
             "preparing visa application: scanned bank statements, filled the "
             "DS-160 form notes, collected employment letters",
             "~/documents/visa-2026", None, now - 350000, now - 344000,
             files=[{"path": "ds160-notes.md", "line": 1},
                    {"path": "checklist.md", "line": 12}]),
        Span(None, "mool-task-blog",
             "drafting blog post about eBPF cgroup attribution and semantic "
             "operating systems, outline and intro section",
             "~/writing/blog", "main", now - 200000, now - 195000,
             files=[{"path": "drafts/semantic-os.md", "line": 40}]),
    ]
    for span in seeds:
        store.add_span(span, embedder.encode(span.digest))
    print(f"seeded {len(seeds)} demo spans ({store.count()} total)")


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------

def main(argv=None):
    args = list(argv if argv is not None else sys.argv[1:])
    dry_run = "--dry-run" in args
    if dry_run:
        args.remove("--dry-run")
    if not args:
        print(__doc__)
        return 2

    store = VectorStore()
    embedder = Embedder()
    parser = IntentParser()
    compiler = ActionCompiler(store, embedder)
    executor = Executor(dry_run=dry_run)

    mode, rest = args[0], args[1:]
    try:
        if mode == "one":
            plan = compiler.compile(parser.parse(" ".join(rest)))
            print("\n".join(executor.run(plan)))
        elif mode == "serve":
            serve(parser, compiler, executor)
        elif mode == "seed-demo":
            seed_demo(store, embedder)
        else:
            print(f"unknown mode {mode!r} (know: one, serve, seed-demo)",
                  file=sys.stderr)
            return 2
    except IntentError as e:
        print(f"intentd: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
