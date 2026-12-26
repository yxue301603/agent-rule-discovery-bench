"""Two offline Docker namespaces. Only the host is allowed to use the gateway."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import platform
import queue
import subprocess
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from .config import CLI_PINS, NODE_IMAGE, PY_IMAGE, seconds
from .store import Failed, Stop, load, must, pack, sha, write_public

HERE = Path(__file__).resolve().parent


class Deadline:
    """Optional user-approved runtime, never an implicit number of turns."""

    def __init__(self, seconds_left):
        self.end = time.monotonic() + seconds_left if seconds_left is not None else None

    def check(self):
        self.remaining(None)

    def remaining(self, other):
        if self.end is None:
            return other
        value = self.end - time.monotonic()
        must(value > 0, "Approved runtime reached")
        return min(value, other) if other is not None else value


def mount(path, dest):
    p = Path(path).resolve()
    must(p.exists() and ":" not in str(p), "Invalid engine mount")
    return ["-v", str(p) + ":" + dest + ":ro"]


def tree_id(path):
    """Pin exactly what is mounted in Docker, including internal symlinks and executable bits."""
    root = path.resolve()
    manifest = {}
    for folder, dirs, files in os.walk(root):
        for item in dirs + files:
            p = Path(folder) / item
            name = p.relative_to(root).as_posix()
            if p.is_symlink():
                must(p.resolve().is_relative_to(root), "Runtime links may not leave their mount")
                manifest[name] = ["link", os.readlink(p)]
            elif p.is_file():
                with p.open("rb") as stream:
                    manifest[name] = [
                        p.stat().st_mode & 0o111,
                        hashlib.file_digest(stream, "sha256").hexdigest(),
                    ]
    must(manifest, "Empty runtime dependency directory")
    return sha(manifest)


def inspect(cache):
    """No objective, no credential, no model request."""
    from protocols.bbob.run import versions

    packages = versions()
    tools = cache / "clients-linux/node_modules"
    deps = cache / "policy-linux/deps"
    actual = {}
    for c, (module, pin) in CLI_PINS.items():
        actual[c] = load(tools / module / "package.json")["version"]
        must(
            actual[c] == pin and (tools / ".bin" / c).is_file(),
            "Install the pinned " + c + " client",
        )
    for name in ("numpy", "scipy"):
        must(
            (deps / (name + "-" + packages[name] + ".dist-info")).is_dir(),
            "Missing solver dependency " + name,
        )
    images = {}
    for image in (NODE_IMAGE, PY_IMAGE):
        result = subprocess.run(
            ["docker", "image", "inspect", "--format", "{{.Id}} {{.Architecture}}", image],
            text=True,
            capture_output=True,
            check=False,
        )
        must(result.returncode == 0, "Docker image unavailable: " + image)
        digest, arch = result.stdout.strip().split()
        must(arch in ("arm64", "amd64"), "Unsupported image architecture")
        images[image] = digest
        if image == NODE_IMAGE:
            native = "arm64" if arch == "arm64" else "x64"
            must(
                (tools / f"@anthropic-ai/claude-code-linux-{native}/claude").is_file(),
                "Missing native Claude Linux client",
            )
            must(
                (tools / f"@openai/codex-linux-{native}").exists(),
                "Missing native Codex Linux client",
            )
    return {
        "cli": actual,
        "images": images,
        "host": platform.machine(),
        "packages": packages,
        "python": platform.python_version(),
        "client_tree": tree_id(tools),
        "policy_tree": tree_id(deps),
    }


@contextmanager
def process(args, timeout):
    name = "bbob-" + uuid.uuid4().hex
    cmd = [
        "docker",
        "run",
        "--name",
        name,
        "--rm",
        "--pull=never",
        "-i",
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--tmpfs",
        "/tmp:exec,mode=1777",
        *args,
    ]
    with tempfile.TemporaryFile() as err:
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err)
        buf = queue.Queue()

        def receive():
            try:
                for line in p.stdout:
                    buf.put(line)
            finally:
                buf.put(None)

        t = threading.Thread(target=receive, daemon=True)
        t.start()
        end = Deadline(timeout)

        def send(obj):
            try:
                p.stdin.write(pack(obj) + b"\n")
                p.stdin.flush()
            except BrokenPipeError as e:
                raise Failed("Worker closed unexpectedly") from e

        def lines():
            while True:
                try:
                    raw = buf.get(timeout=end.remaining(None))
                except queue.Empty as e:
                    raise Failed("Worker time limit reached") from e
                if raw is None:
                    break
                try:
                    msg = json.loads(raw)
                    if type(msg) is not dict:
                        raise ValueError
                except (TypeError, ValueError) as e:
                    raise Failed("Invalid worker output") from e
                yield msg

        try:
            yield send, lines()
            try:
                p.wait(timeout=end.remaining(None))
            except subprocess.TimeoutExpired:
                raise Failed("Worker did not terminate") from None
            if p.returncode in (125, 126, 127, 137, 143):
                raise Stop("Container infrastructure failure, check the local Docker service")
            if p.returncode != 0:
                raise Failed("Worker exited unsuccessfully")
        finally:
            if p.poll() is None:
                try:
                    p.stdin.close()
                except OSError:
                    pass
                if p.poll() is None:
                    subprocess.run(["docker", "kill", name], capture_output=True, check=False)
                    p.kill()
                p.wait()
            t.join()
            if not p.stdin.closed:
                p.stdin.close()
            p.stdout.close()


class Client:
    def __init__(self, run, gateway, deadline):
        self.run, self.gateway, self.deadline = run, gateway, deadline

    def ask(self, slot, context, prompt, files):
        """Recreate the CLI, reattach exactly one logical agent's visible workspace."""
        with tempfile.TemporaryDirectory() as tmp:
            view = Path(tmp) / "input"
            write_public(
                view,
                {"prompt.txt": prompt.encode(), **{"materials/" + k: v for k, v in files.items()}},
            )
            args = [
                "--user",
                "node",
                "--tmpfs",
                "/home/node:exec,mode=0700,uid=1000,gid=1000",
                *mount(self.run.cache / "clients-linux/node_modules", "/clients/node_modules"),
                *mount(HERE / "client.mjs", "/client.mjs"),
                *mount(view, "/input"),
                "-w",
                "/input",
                NODE_IMAGE,
                "node",
                "/client.mjs",
            ]
            answer = None
            sent = 0
            with process(args, self.deadline.remaining(None)) as (post, events):
                post(
                    {
                        "type": "launch",
                        "client": slot.client,
                        "model": self.run.config["clients"][slot.client]["requested"],
                        "prompt": prompt,
                    }
                )
                for event in events:
                    if event.get("type") == "done":
                        if event.get("code") != 0 or not event.get("answer"):
                            raise Failed("Client ended without an answer")
                        answer = event["answer"]
                        continue
                    if event.get("type") != "request" or answer is not None:
                        raise Failed("Unexpected CLI transport state")
                    mime, body = self.gateway.exchange(slot, context, event)
                    sent += 1
                    ident = event["id"]
                    post({"id": ident, "type": "headers", "status": 200, "mime": mime})
                    for start in range(0, len(body), 65536):
                        post(
                            {
                                "id": ident,
                                "type": "chunk",
                                "b64": base64.b64encode(body[start : start + 65536]).decode(),
                            }
                        )
                    post({"id": ident, "type": "end"})
            if not sent or not isinstance(answer, str):
                raise Failed("Unconfirmed client response")
            return answer


class Solver:
    def __init__(self, run, deadline):
        self.run, self.deadline = run, deadline

    def execute(self, program, files, opening, seed, callback, log, *, analysis=False):
        """Fresh filesystem for every execution, including a failed submission."""
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "input"
            write_public(
                folder,
                {"submission.py": program, **{"materials/" + k: v for k, v in files.items()}},
            )
            if not files:
                (folder / "materials").mkdir()
                (folder / "materials").chmod(0o755)
            args = [
                "--user",
                "65534:65534",
                "--env",
                f"PYTHONHASHSEED={seed}",
                *mount(HERE / "worker.py", "/worker.py"),
                *mount(folder, "/input"),
                *mount(self.run.cache / "policy-linux/deps", "/deps"),
                "-w",
                "/tmp",
                PY_IMAGE,
                "python",
                "-s",
                "-P",
                "-B",
                "-u",
                "/worker.py",
            ]
            notes = []
            count = 0
            used = opening.get("used", 0)
            stop_at = opening.get("stop_at", opening.get("budget"))
            returned = False
            exhausted = False
            done = False
            exports = {}
            limit = self.deadline.remaining(seconds(self.run.config["worker_timeout_seconds"]))
            with process(args, limit) as (send, lines):
                if next(lines, None) != {"clean": True}:
                    raise Stop("Python worker did not initialize in isolation")
                send({"analysis": analysis, "opening": opening, "seed": seed})
                for msg in lines:
                    if done:
                        raise Failed("Worker continued after submission")
                    if returned and msg != {"done": True}:
                        raise Failed("Program continued after returning its final point")
                    if (
                        set(msg) == {"material"}
                        and isinstance(msg["material"], str)
                        and msg["material"] in files
                    ):
                        log({"before": used + count + 1, "material_open": msg["material"]})
                    elif set(msg) == {"note"} and isinstance(msg["note"], str):
                        log({"before": used + count + 1, "note": msg["note"]})
                        if analysis:
                            notes.append(msg["note"])
                    elif set(msg) == {"ask"} and not analysis:
                        x = msg["ask"]
                        log({"before": used + count + 1, "action": x})
                        reply = callback(x)
                        if not reply.get("stop"):
                            count += 1
                        else:
                            exhausted = True
                        log({"after": used + count, "feedback": reply})
                        send(reply)
                    elif set(msg) == {"returned"} and not analysis:
                        returned = True
                        if used + count < stop_at:
                            x = msg["returned"]
                            log({"before": used + count + 1, "action": x, "returned": True})
                            reply = callback(x)
                            must(not reply.get("stop"), "Final evaluation counter mismatch")
                            count += 1
                            log({"after": used + count, "feedback": reply})
                    elif set(msg) == {"exports"} and analysis and type(msg["exports"]) is dict:
                        exports.update(msg["exports"])
                    elif msg == {"done": True}:
                        done = True
                    elif set(msg) == {"failure"}:
                        log({"error": str(msg["failure"])})
                        raise Failed("Submission failed: " + str(msg["failure"]))
                    else:
                        raise Failed("Invalid command from submission")
            if not done or (not analysis and (count == 0 or not (returned or exhausted))):
                raise Failed("No valid program result")
            return {"calls": count, "notes": notes, "exports": exports}


def program_id(program, files):
    return sha([sha(program), {k: sha(v) for k, v in files.items()}])
