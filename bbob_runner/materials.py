"""Immutable versions and separate study projections. Contents remain trainer-defined."""

from __future__ import annotations

import binascii

from bbob_crossgroup.handoff import package_id, snapshot

from .store import Invalid, must, sha, unpack_file

SYSTEM = {"dialog", "observations", "validation", "notes", "analysis"}


def valid(ok, message):
    if not ok:
        raise Invalid(message)


def protected(name):
    return name.split("/", 1)[0].casefold() in SYSTEM


def items(files):
    try:
        return dict(snapshot(files))
    except (ValueError, TypeError, UnicodeError):
        raise Invalid("文件名必须是无冲突的相对路径。") from None


def workspace(blobs, base, new, remove=()):
    valid(
        type(new) is dict and isinstance(remove, (tuple, list)), "files 应为对象，remove 为列表。"
    )
    current = dict(base)
    for name in remove:
        valid(type(name) is str and name in current and not protected(name), "只能移除自己的文件。")
        del current[name]
    try:
        updates = items({name: unpack_file(data) for name, data in new.items()})
    except (binascii.Error, UnicodeError):
        raise Invalid("请检查 base64 或文本编码。") from None
    valid(all(not protected(n) for n in updates), "系统记录目录只读。")
    current.update(blobs.files(updates))
    check_tree(current)
    return current


def check_tree(current):
    items({n: b"" for n in current})


def paths(data, field, current, *, internal=False):
    values = data.get(field, [])
    valid(
        type(values) is list
        and all(type(n) is str and n in current for n in values)
        and len(set(values)) == len(values),
        f"{field} 应为现有文件路径列表。",
    )
    for n in values:
        valid(
            not protected(n) or (internal and n.split("/")[0] in {"notes", "analysis"}),
            f"{field} 不可传递原始记录。",
        )
    return values


def digest(files):
    """Hash name and byte digest exactly as the cross-group register does."""
    return sha(sorted(files.items()))


def capture(track, blobs, state, data, program):
    current = dict(state["files"])
    before = state["versions"]
    if track == "cross":
        names = paths(data, "method", current)
        valid("method" in data, "以 method 列出交接文件，未准备时可用空列表。")
        allow = {n: current[n] for n in names}
        # Block literal copies of system records. Semantic review remains separate.
        raw = {h for n, h in current.items() if protected(n)}
        valid(not raw.intersection(allow.values()), "方法包中有训练记录原件。")
        return {"files": current, "method": allow, "program": program}
    direct = paths(data, "rules", current)
    deps = paths(data, "dependencies", current)
    copies = paths(data, "copies", current, internal=True)
    valid("rules" in data, "请列出规律所在文件，如没有则填空列表。")
    valid(direct or not (deps or copies), "无规律时不用指定依赖或副本。")
    marked = set(direct + copies)
    valid(not set(deps) & marked and len(marked) == len(direct + copies), "目录角色不能重叠。")
    restore = data.get("restore", {})
    erase = data.get("erase", {})
    valid(
        type(restore) is dict
        and type(erase) is dict
        and set(restore) | set(erase) <= marked
        and not (set(restore) & set(erase)),
        "restore、erase 只能处理已标明的文件，每个文件选一种。",
    )
    for n, v in restore.items():
        valid(
            type(v) is str
            and v in before
            and n in before[v]["files"]
            and before[v]["files"][n] != current[n],
            "回滚须指向已有版本的同路径原件。",
        )
    for n, parts in erase.items():
        valid(isinstance(parts, list) and parts, "erase 请给出非空原文片段列表。")
        redact(blobs.get(current[n]), parts)
    valid(type(data.get("inseparable", False)) is bool, "inseparable 应为布尔值。")
    return {
        "files": current,
        "program": program,
        "rules": direct,
        "dependencies": deps,
        "copies": copies,
        "restore": restore,
        "erase": erase,
        "inseparable": data.get("inseparable", False),
    }


def redact(raw, parts):
    previous = raw
    for p in parts:
        valid(
            isinstance(p, str)
            and p
            and previous.count(p.encode()) == 1
            and raw.count(p.encode()) == 1,
            "仅可撤掉原件中唯一出现的非空连续文字。",
        )
        previous = previous.replace(p.encode(), b"", 1)
    return previous


def project_same(blobs, versions, v):
    selected = versions[v]
    full = selected["files"]
    direct = selected["rules"]
    marked = set(direct + selected["copies"])
    inherited = {n: full[n] for n in direct + selected["dependencies"]}
    minus = dict(full)
    changes = {}
    fragments = set()
    for n in sorted(marked):
        if n in selected["restore"]:
            older = selected["restore"][n]
            minus[n] = versions[older]["files"][n]
            changes[n] = {"action": "restore", "version": older}
        elif n in selected["erase"]:
            parts = selected["erase"][n]
            new = redact(blobs.get(full[n]), parts)
            fragments.update(p.encode() for p in parts)
            minus[n] = blobs.put(new)
            changes[n] = {"action": "erase", "pieces": len(parts)}
        else:
            del minus[n]
            changes[n] = {"action": "remove"}
            fragments.add(blobs.get(full[n]))
    removed = {full[n] for n in marked if blobs.get(full[n])}
    for n, h in full.items():
        if (
            n not in marked
            and h in removed
            and not n.startswith(("observations/", "validation/", "dialog/"))
        ):
            del minus[n]
            changes[n] = {"action": "same_bytes"}
    candidates = []
    # A substring match is evidence to inspect, never a silent decision to rewrite an unrelated tool.
    if marked:
        for n, h in minus.items():
            if h in removed or any(b and b in blobs.get(h) for b in fragments):
                candidates.append(n)
    identical = full == minus
    review = {
        "kind": "same",
        "changes": changes,
        "possible_residual": sorted(candidates),
        "declared_inseparable": selected["inseparable"],
        "identical": identical,
        "status": "no_contrast"
        if identical
        else "inseparable"
        if selected["inseparable"]
        else "review_required",
    }
    return {"H": full, "R": inherited, "P": minus}, review


def projections(run, blobs, state):
    versions = state["versions"]
    v = state.get("selected")
    if run.track == "cross":
        before = versions.get("v0", {}).get("method") or None
        after = versions.get(v, {}).get("method") or None
        data = {"A": {}, "M0": before, "M1": after}
        review = {
            "kind": "cross",
            "identical": before == after if before and after else None,
            "status": "review_required" if before and after else "method_missing",
        }
    elif v is None:
        data = {a: None for a in run.arms}
        review = {"kind": "same", "status": "checkpoint_missing"}
    else:
        data, review = project_same(blobs, versions, v)
    for mapping in data.values():
        if mapping is not None:
            must(
                digest(mapping) == package_id(snapshot(blobs.materialize(mapping))),
                "Package bytes changed",
            )
    return {
        "inputs": data,
        "review": review,
        "selected": v,
        "digests": {a: digest(m) if m is not None else None for a, m in data.items()},
    }
