"""The untrusted side of Code Mode: runs one generated program, alone.

Started by ``codemode.Broker`` as ``python -I -B _codemode_child.py`` with the
program on stdin. It holds no tool objects and no dispatcher — its only way to
reach a tool is a JSON line on the RPC channel, which the broker answers after
routing the call through the real ``ToolExecutor``. Everything the program
could do *without* the channel is what the audit hook below denies: sockets,
child processes, reading, writing or listing a path outside the working
directory. ``os.stat`` and friends raise no audit event at all, so metadata
about a path outside the workdir (does it exist, its size, its mtime) stays
reachable regardless — the hook can only gate what CPython tells it about.

Never imported by the package — it runs isolated, stdlib only.
"""

from __future__ import annotations

import builtins
import io
import json
import os
import sys
import traceback

# Events denied outright: each is a way out of this process (a socket, a child
# process, or the C level under the interpreter) and none is reachable through
# the RPC channel, so a program touching one is bypassing the broker.
_DENIED_PREFIXES = (
    "socket.",
    "subprocess.",
    "ctypes.",
    "http.client.",
    "ftplib.",
    "smtplib.",
    "imaplib.",
    "poplib.",
    "nntplib.",
    "telnetlib.",
    "urllib.",
    "webbrowser.",
    "pty.spawn",
    "os.system",
    "os.exec",
    "os.spawn",
    "os.posix_spawn",
    "os.fork",
    "os.startfile",
    "cpython.run_",
    "pickle.find_class",
)

# Root packages a program has no honest use for: they exist to reach the
# network or another process, both of which belong to the broker.
_DENIED_MODULES = frozenset(
    {
        "socket",
        "ssl",
        "subprocess",
        "multiprocessing",
        "ctypes",
        "mmap",
        "http",
        "ftplib",
        "smtplib",
        "imaplib",
        "poplib",
        "telnetlib",
        "webbrowser",
        "asyncio",
        "socketserver",
        "xmlrpc",
        "requests",
        "pty",
    }
)

# Submodules denied by exact dotted name rather than by root package: the rest
# of their package (``urllib.parse``, ``.error``, ``.response``) is pure string
# and data handling that ``pathlib``, ``mimetypes`` and others import for free,
# so denying the whole root package broke honest stdlib use for no security
# gain. ``urllib.robotparser`` needs no entry of its own — it does
# ``import urllib.request`` itself, and that import is the one denied here.
_DENIED_SUBMODULES = frozenset({"urllib.request"})

# Path-taking events that mutate the filesystem, with how many leading
# arguments are paths.
_WRITE_EVENTS = {
    "os.mkdir": 1,
    "os.rmdir": 1,
    "os.remove": 1,
    "os.truncate": 1,
    "os.chmod": 1,
    "os.chown": 1,
    "os.utime": 1,
    "os.rename": 2,
    "os.replace": 2,
    "os.link": 2,
    "os.symlink": 2,
    "shutil.copyfile": 2,
    "shutil.copymode": 2,
    "shutil.copystat": 2,
    "shutil.move": 2,
    "shutil.rmtree": 1,
}

# Path-taking events that only enumerate a directory's names, checked against
# the same roots as a read ``open`` — ``os.stat`` has no audit event at all,
# so metadata probing (existence, size, mtime) stays reachable outside the
# workdir whatever this dict covers; this closes name enumeration, not that.
_LISTDIR_EVENTS = {
    "os.listdir": 1,
    "os.scandir": 1,
}

_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC


class Denied(Exception):
    """The program tried to act on the world without going through the broker."""


class ToolError(Exception):
    """A tool call the broker refused or that failed inside the real dispatch."""


def _under(path: object, roots: tuple[str, ...]) -> bool:
    if not isinstance(path, (str, bytes, os.PathLike)):
        # A file descriptor, not a path: it can only be one this process was
        # handed, and those are already accounted for.
        return True
    real = os.path.realpath(os.fsdecode(path))
    return any(real == root or real.startswith(root + os.sep) for root in roots)


def _install_hook(workdir: str) -> None:
    """Deny, for the rest of this process, everything the broker does not route."""
    write_roots = (workdir,)
    read_roots = (workdir, *_stdlib_roots())

    def hook(event: str, args: tuple) -> None:
        if event.startswith(_DENIED_PREFIXES):
            raise Denied(f"{event} is not available to a Code Mode program")
        if event == "import":
            name = str(args[0])
            root = name.split(".")[0]
            if root in _DENIED_MODULES or name in _DENIED_SUBMODULES:
                raise Denied(f"importing '{args[0]}' is not available to a Code Mode program")
            return
        if event == "open":
            path, mode, flags = args
            writing = bool(mode and set(mode) & set("wxa+")) or bool(
                isinstance(flags, int) and flags & _WRITE_FLAGS
            )
            roots = write_roots if writing else read_roots
            if not _under(path, roots):
                verb = "write" if writing else "read"
                raise Denied(f"cannot {verb} {path!r}: outside the program's working directory")
            return
        count = _WRITE_EVENTS.get(event)
        if count is not None:
            for path in args[:count]:
                if not _under(path, write_roots):
                    raise Denied(f"cannot {event} {path!r}: outside the working directory")
            return
        count = _LISTDIR_EVENTS.get(event)
        if count is not None:
            for path in args[:count]:
                if not _under(path, read_roots):
                    raise Denied(f"cannot {event} {path!r}: outside the working directory")

    sys.addaudithook(hook)


def _stdlib_roots() -> tuple[str, ...]:
    """Where reads stay legal: the interpreter's own files, so imports work."""
    roots = [*sys.path, sys.prefix, sys.base_prefix, os.path.dirname(os.__file__)]
    return tuple(sorted({os.path.realpath(p) for p in roots if p}))


class Tools:
    """The program's whole outside world: one RPC call per tool invocation."""

    def __init__(self, channel: io.TextIOBase, replies: io.TextIOBase, allowed: frozenset[str]):
        self._channel = channel
        self._replies = replies
        self._allowed = allowed

    def call(self, name: str, **arguments: object) -> str:
        if name not in self._allowed:
            raise ToolError(f"tool '{name}' is not in this program's allow-list")
        self._channel.write(json.dumps({"tool": name, "arguments": arguments}) + "\n")
        self._channel.flush()
        line = self._replies.readline()
        if not line:
            raise ToolError("the broker closed the channel")
        reply = json.loads(line)
        if not reply.get("ok"):
            raise ToolError(str(reply.get("content", "tool call failed")))
        return str(reply.get("content", ""))

    def __getattr__(self, name: str):
        if name.startswith("_"):
            raise AttributeError(name)
        return lambda **arguments: self.call(name, **arguments)


def main() -> int:
    request = json.loads(sys.stdin.readline() or "{}")
    workdir = os.path.realpath(request.get("workdir") or os.getcwd())
    allowed = frozenset(request.get("allowed") or ())

    # fd 1 becomes the RPC channel and nothing else; whatever the program
    # prints is captured separately, so it can never forge a tool reply.
    channel = os.fdopen(os.dup(1), "w")
    os.dup2(2, 1)
    printed = io.StringIO()
    sys.stdout = printed

    tools = Tools(channel, sys.stdin, allowed)
    namespace: dict[str, object] = {
        "__name__": "__codemode__",
        "__builtins__": builtins,
        "tools": tools,
        "ToolError": ToolError,
        "result": None,
    }

    _install_hook(workdir)
    try:
        exec(compile(request.get("program", ""), "<program>", "exec"), namespace)
    except BaseException:  # noqa: B036 - the program failing is a result, not our error
        lines = traceback.format_exception(*sys.exc_info())
        answer = {"done": True, "ok": False, "error": "".join(lines).strip()[-2000:]}
    else:
        answer = {"done": True, "ok": True, "result": _jsonable(namespace.get("result"))}
    answer["stdout"] = printed.getvalue()[-4000:]
    channel.write(json.dumps(answer) + "\n")
    channel.flush()
    return 0


def _jsonable(value: object) -> object:
    try:
        json.dumps(value)
    except (TypeError, ValueError):
        return repr(value)
    return value


if __name__ == "__main__":
    raise SystemExit(main())
