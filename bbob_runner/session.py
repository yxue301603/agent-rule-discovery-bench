"""Participant actions for one logical trainer or one independent Test writer."""

from __future__ import annotations

import copy

from bbob_crossgroup.metrics import dev_feedback

from .materials import capture, check_tree, valid, workspace
from .native import coordinates
from .store import Failed, Invalid, Stop, must, now, pack, sha, write
from .tasks import action, role


def initial(run, slot, kind, inputs):
    st = {
        "kind": kind,
        "turn": 0,
        "status": "active",
        "feedback": None,
        "files": dict(inputs or {}),
        "versions": {},
        "selected": None,
        "submission": None,
    }
    if kind == "train":
        ordered = sorted(
            slot.unit.cases("fit"),
            key=lambda c: sha([run.seed, run.track, slot.repeat, slot.unit.key, "alias", c]),
        )
        aliases = {f"t{i}": case for i, case in enumerate(ordered, 1)}
        st.update(
            aliases=aliases, used={k: 0 for k in aliases}, hits={k: False for k in aliases}, dev=0
        )
    elif inputs is None:
        st.update(status="missing", reason="Training checkpoint or method not available")
    return st


class Session:
    def __init__(self, run, slot, trials):
        self.run, self.slot, self.trials = run, slot, trials
        self.blobs = trials.blobs

    def record(self, st, name, content):
        entry = self.blobs.put(content if isinstance(content, bytes) else pack(content) + b"\n")
        must(name not in st["files"], "Attempt to overwrite existing history")
        st["files"][name] = entry

    def open(self, st, data):
        alias = data.get("id")
        valid(type(alias) is str and alias in st["aliases"], "请选择自己的可用训练题。")
        case = st["aliases"][alias]
        start = self.run.opening(self.slot, case)["opening"]
        return {
            **start["public"],
            "start": start["x0"],
            "budget": start["budget"],
            "remaining": start["budget"] - st["used"][alias],
            "final_target_hit": st["hits"][alias],
        }

    def fit(self, st, data, path):
        left = self.open(st, data)["remaining"]
        valid(left > 0, "本题额度已用完。")
        n = data["id"]
        take = data.get("take", left)
        valid(type(take) is int and 0 < take <= left, "take 须为正整数且不能超过所剩次数。")
        which = [k for k in ("point", "points", "program") if k in data]
        valid(len(which) == 1, "一次只能选择 point、points 或 program。")
        points = None
        if which[0] != "program":
            points = [data["point"]] if which[0] == "point" else data["points"]
            valid(isinstance(points, list) and points, "请给出非空点列表。")
            points = [coordinates(x, self.slot.unit.dimension) for x in points[:take]]
            take = min(take, len(points))
        row, obs = self.trials.fit(
            self.slot,
            st["aliases"][n],
            path / "fit",
            st["used"][n],
            st["hits"][n],
            take,
            points=points,
            files=st["files"],
            name=data.get("program"),
        )
        st["used"][n] += row["calls"]
        st["hits"][n] = row["hit"]
        filename = "observations/" + n + ".jsonl"
        prior = self.blobs.get(st["files"][filename]) if filename in st["files"] else b""
        st["files"][filename] = self.blobs.put(prior + b"".join(pack(x) + b"\n" for x in obs))
        result = {
            "status": row["status"],
            "id": n,
            "used": row["calls"],
            "remaining": left - row["calls"],
            "history": filename,
        }
        if len(obs) == 1:
            result["observation"] = obs[0]
        if row["reason"]:
            result["error"] = row["reason"]
        return result

    def dev(self, st, data, path):
        key = data.get("version")
        valid(type(key) is str and key in st["versions"], "请指定已保存的版本。")
        version = st["versions"][key]
        name = data.get("program", version["program"])
        valid(name is not None, "该版本需要可运行的程序。")
        files = version["files"]
        if name != version["program"] or not version.get("checked"):
            pid = self.trials.check(self.slot, files, name, path)
        else:
            pid = version["checked"]
        request = st["dev"] + 1
        folder = path / "dev"
        write(
            folder / "request.json",
            {"request": request, "version": key, "program": pid, "start": now()},
        )
        st["dev"] = request
        rows = []
        for c in self.slot.unit.cases("dev"):
            row = self.trials.trial(self.slot, "dev", c, folder / c, files, name, pid)
            rows.append(row)
        feedback = (
            dev_feedback(self.slot.unit, rows)
            if all(r["status"] == "scored" for r in rows)
            else {"status": "failed"}
        )
        write(
            folder / "finished.json",
            {
                "request": request,
                "version": key,
                "feedback": feedback,
                "finished": now(),
                "cases": len(rows),
                "used_fe": sum(
                    r["metrics"]["calls"] if "metrics" in r else r["used_fe"] or 0 for r in rows
                ),
                "unknown": sum(r.get("used_fe", 0) is None for r in rows),
            },
        )
        self.record(st, f"validation/{request}.json", dict(version=key, **feedback))
        return feedback

    def save(self, st, data, path, stage):
        key = f"v{len(st['versions'])}"
        name = data.get("program")
        if stage == "fit" and self.run.track == "same":
            valid(type(name) is str, "保存时请给出求解程序的文件名。")
        if stage == "prior" and self.run.track == "same":
            info = {
                "files": dict(st["files"]),
                "program": name,
                "rules": [],
                "copies": [],
                "dependencies": [],
                "restore": {},
                "erase": {},
                "inseparable": False,
            }
        else:
            info = capture(self.run.track, self.blobs, st, data, name)
        if name is not None:
            info["checked"] = self.trials.check(self.slot, st["files"], name, path)
        info.update(turn=st["turn"], created=now())
        st["versions"][key] = info
        return {"saved": key, "checked": bool(info.get("checked"))}

    def operate(self, st, data, path, num):
        op = data["op"]
        stage = role(st)
        if op == "abandon":
            st.update(status="missing", reason="Participant declined to submit")
            return {"status": "missing"}
        if op == "write":
            return {"status": "saved", "files": sorted(data.get("files", {}))}
        if op == "read":
            name = data.get("path")
            valid(type(name) is str and name in st["files"], "文件不存在。")
            try:
                return {"path": name, "content": self.blobs.get(st["files"][name]).decode()}
            except UnicodeError:
                raise Invalid("二进制文件请在分析程序中读取。") from None
        if op == "analyze":
            result = self.trials.analysis(self.slot, st["files"], data.get("program"), path)
            st["files"] = workspace(self.blobs, st["files"], result["exports"])
            name = f"analysis/{num}.txt"
            self.record(st, name, "\n".join(result["notes"]).encode())
            return {"output": name, "files": sorted(result["exports"])}
        if op == "check":
            self.trials.check(self.slot, st["files"], data.get("program"), path)
            return {"interface": "passed"}
        if stage == "test":
            valid(op == "submit", "本阶段请用 submit 提交程序。")
            name = data.get("program")
            code = self.trials.check(self.slot, st["files"], name, path)
            st.update(
                submission={"files": dict(st["files"]), "name": name, "program": code},
                status="submitted",
            )
            return {"status": "submitted"}
        if stage == "prior":
            valid(op == "prior", "先用 prior 保存先验。")
            return self.save(st, data, path, stage)
        if op == "open":
            return self.open(st, data)
        if op == "fit":
            return self.fit(st, data, path)
        if op == "save":
            return self.save(st, data, path, stage)
        if op == "dev":
            return self.dev(st, data, path)
        if op == "select":
            v = data.get("version")
            valid(type(v) is str and v in st["versions"], "请选择已有版本。")
            chosen = st["versions"][v]
            if self.run.track == "same":
                valid(bool(chosen.get("checked")), "请先保存通过接口自检的版本。")
            else:
                valid(bool(chosen["method"]), "选中的版本没有可交接方法。")
            st.update(selected=v, status="selected")
            return {"status": "selected", "version": v}
        raise Invalid("请按说明选择可用动作。")

    def step(self, state, answer, path):
        """Work on a private copy. Never route raw host receipts into another agent."""
        st = copy.deepcopy(state)
        st["turn"] += 1
        local = ("" if st["kind"] == "train" else "current/") + str(st["turn"])
        data = {}
        try:
            data = action(answer)
            st["files"] = workspace(
                self.blobs, st["files"], data.get("files", {}), data.get("remove", [])
            )
            if data.get("note"):
                self.record(st, "notes/" + local + ".txt", data["note"].encode())
            feedback = self.operate(st, data, path, local)
        except (Invalid, Failed) as exc:
            # Only Fit and synthetic diagnostics may be shown. No errors from a private Dev case.
            if (path / "dev" / "request.json").exists():
                raise Stop("Dev attempt incomplete; consult its journal") from exc
            feedback = {"status": "invalid", "error": str(exc)}
        st["feedback"] = feedback
        # Public conversation refers to the workspace, without copying file payloads into it.
        event = {"op": data.get("op"), "turn": st["turn"]}
        for k in ("version", "program", "id", "path", "take"):
            if k in data and isinstance(data[k], (int, str)):
                event[k] = data[k]
        if type(data.get("files")) is dict:
            event["written"] = sorted(data["files"])
        if data.get("note"):
            event["note_path"] = "notes/" + local + ".txt"
        if "content" not in feedback and "error" not in feedback:
            event["result"] = feedback
        else:
            event["result"] = feedback.get("status", "read")
        self.record(st, "dialog/" + local + ".json", event)
        check_tree(st["files"])
        return st
