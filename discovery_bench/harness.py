"""Invoke the installed native CLI, with isolated settings and API-key authentication."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time

MODELS = {"claude": "claude-opus-5-5", "codex": "gpt-6.1-sol", "dsh": "deepseek-v4.1-flash-1017"}
GATEWAY = "https://www.dmxapi.cn/v1"

def executable(name):
    if name == "dsh" and os.environ.get("DISCOVERY_DSH_CLI"):
        path = Path(os.environ["DISCOVERY_DSH_CLI"]).resolve(strict=True)
        return str(path)
    found = shutil.which(name + (".cmd" if os.name == "nt" else ""))
    if not found and name == "dsh":
        binary = "dsh.cmd" if os.name == "nt" else "dsh"
        installed = Path(__file__).resolve().parents[1]/"tmp/discovery_dsh_cli/node_modules/.bin"/binary
        if installed.is_file():
            return str(installed)
        local = Path.home() / "AppData/Local/Programs/DeepSeek Harness/resources/runtime/cli/bin/dsh.cmd"
        if local.exists():
            found = str(local)
    if not found:
        raise FileNotFoundError("Missing CLI: " + name)
    return found


def run_cli(args, prompt, work, env, timeout=240):
    with subprocess.Popen(args, cwd=work, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, encoding="utf8", errors="replace") as proc:
        try:
            stdout, stderr = proc.communicate(prompt, timeout=timeout)
        except subprocess.TimeoutExpired:
            # Windows npm shims own a CLI child that inherits the output pipes.
            # Stop that tree before killing the shim, while the parent PID still exists.
            if os.name == "nt" and proc.poll() is None:
                try:
                    subprocess.run(["taskkill.exe","/PID",str(proc.pid),"/T","/F"],
                                   stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=10)
                finally:
                    if proc.poll() is None:
                        proc.kill()
            elif proc.poll() is None:
                proc.kill()
            raise
        return subprocess.CompletedProcess(args,proc.returncode,stdout,stderr)


def author(agent, prompt, keyfile):
    key = os.environ.get("DISCOVERY_API_KEY")
    if keyfile:
        base, key = keyfile.read_text("utf-8-sig").strip().splitlines()
        if base.strip().rstrip("/") != GATEWAY:
            raise ValueError("This adapter is configured for DMX. Check the key's host.")
    if not key:
        raise ValueError("Set DISCOVERY_API_KEY or pass --keys.")
    model = MODELS[agent]
    exe = executable(agent)
    with tempfile.TemporaryDirectory(prefix="bench-author-") as tmp:
        root = Path(tmp)
        work = root / "task"
        work.mkdir()
        env = {k:v for k,v in os.environ.items() if k.upper() in {
            "PATH","SYSTEMROOT","WINDIR","COMSPEC","TEMP","TMP","PATHEXT","APPDATA","LOCALAPPDATA",
            "USERPROFILE","HOMEDRIVE","HOMEPATH","PROGRAMFILES","PROGRAMFILES(X86)","PROGRAMDATA",
            "LANG","LC_ALL","SYSTEMDRIVE","PROCESSOR_ARCHITECTURE","NUMBER_OF_PROCESSORS","TERM"}}
        env.update(DISCOVERY_API_KEY=key, NO_COLOR="1")
        if agent == "claude":
            env.update(ANTHROPIC_API_KEY=key, ANTHROPIC_BASE_URL=GATEWAY.removesuffix("/v1"),
                       CLAUDE_CONFIG_DIR=str(root/"claude"), CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1")
            args = [exe,"--bare","-p","--model",model,"--tools","","--no-session-persistence","--output-format","json"]
        elif agent == "codex":
            env["CODEX_HOME"] = str(root/"codex")
            Path(env["CODEX_HOME"]).mkdir()
            args = [exe,"exec","--ignore-user-config","--ignore-rules","--ephemeral","--skip-git-repo-check",
                    "--sandbox","read-only","--disable","shell_tool","--disable","unified_exec","--disable","apps",
                    "-c",'web_search="disabled"',"-c",'model_provider="gateway"',
                    "-c",'model_providers.gateway.name="DMX"',"-c",f'model_providers.gateway.base_url="{GATEWAY}"',
                    "-c",'model_providers.gateway.env_key="DISCOVERY_API_KEY"',"-c",'model_providers.gateway.wire_api="responses"',
                    "-m",model,"--json","-o",str(root/"answer.txt"),"-"]
        else:
            env.update(DSH_HOME=str(root/"dsh"), DSH_TELEMETRY_MODE="OFF")
            patch = root/"profile.yml"
            cfg = [{"id":"llm-pi-ai","config":{"providers":{"gateway":{"apiKeyEnv":"DISCOVERY_API_KEY",
                    "api":"openai-completions","baseURL":GATEWAY,"defaultMaxTokens":4096,
                    "compat":{"thinkingFormat":"deepseek","maxTokensField":"max_tokens",
                              "supportsStore":False,"supportsDeveloperRole":False},
                    "reasoning":"off","models":[{"id":model,"maxTokens":4096,
                                                "reasoningEfforts":{"off":None,"high":"high"}}]}}}},
                   {"id":"agent-default-model","config":{"provider":"gateway","model":model}}]
            cfg.extend({"id":name,"disabled":True} for name in
                       ["tool-fs","tool-fs-search","tool-web","tool-bash","tool-pwsh","tool-jobs","tool-skill",
                        "tool-subagent","tool-subagent-fork","tool-workflow","tool-goal","tool-todo","session-title-llm"])
            patch.write_text(json.dumps(cfg),encoding="utf8")
            args = [exe,"--profile","headless","--patch",str(patch),"--permission-mode","read-only","--approval-policy","never","-"]
            if os.name == "nt" and Path(exe).parent.name == "bin" and Path(exe).parents[3].name == "resources":
                resources = Path(exe).parents[3]
                host = resources.parent/"DeepSeek Harness.exe"
                entry = resources/"app.asar/dsh/node_modules/@deepseek-ai/dsh-desktop-host/lib/cli.js"
                env["ELECTRON_RUN_AS_NODE"] = "1"
                args = [str(host),"--expose-internals",str(entry),*args[1:]]
        start = time.monotonic()
        # Prompt never appears in shell arguments (including on Windows).
        try:
            proc = run_cli(args, prompt, work, env)
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"{agent} timed out at 240s; no final solver received.") from None
        if proc.returncode:
            diagnostic = (proc.stderr + "\n" + proc.stdout).replace(key,"[redacted]")
            errors=[line[:240] for line in diagnostic.splitlines() if re.match(r"^(Error|dsh: error|API Error|fatal|\[ERROR\])",line,re.I)]
            if agent=="claude":
                try:
                    failed=json.loads(proc.stdout)
                    if failed.get("is_error"):
                        errors.append(str(failed.get("result","")).replace(key,"[redacted]")[:240])
                except (ValueError,AttributeError):
                    pass
            raise RuntimeError(f"{agent} exited {proc.returncode}; no final solver. " + " ".join(errors[-2:]))
        metadata = {}
        if agent=="claude":
            obj=json.loads(proc.stdout)
            metadata={k:obj[k] for k in ("modelUsage","usage","total_cost_usd","is_error") if k in obj}
            if obj.get("is_error"):
                raise RuntimeError(str(obj.get("result","Claude error")).replace(key,"[redacted]")[:500])
            reply=obj["result"]
        elif agent=="codex":
            reply=(root/"answer.txt").read_text("utf8")
            for line in proc.stdout.splitlines():
                if line.startswith("{"):
                    event=json.loads(line)
                    if "usage" in event:
                        metadata["usage"]=event["usage"]
        else:
            reply=proc.stdout
        blocks=re.findall(r"```(?:javascript|js)?\s*\n(.*?)```",reply,re.S|re.I)
        code=next((b for b in blocks if "function policy" in b),reply.strip())
        if "function policy" not in code or len(code)>50000:
            raise ValueError(f"{agent} returned no usable solver: " + reply.replace(key,"[redacted]")[:350])
        return {"agent":agent,"requested_model":model,"seconds":round(time.monotonic()-start,2),
                "prompt":prompt,"code":code,"receipt":metadata}
