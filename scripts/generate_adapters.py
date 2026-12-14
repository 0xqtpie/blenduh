#!/usr/bin/env python3
"""Generate the non-Claude adapters from ``skills/blender-production/SKILL.md``.

SKILL.md is the only place the workflow is written. This script derives

  adapters/universal-system-prompt.md      paste into any agent's system prompt
  adapters/cursor/blender-production.mdc   Cursor project rule (agent-requested)

so the adapters cannot drift. Output is deterministic (no timestamps).

  python3 scripts/generate_adapters.py           write the adapters
  python3 scripts/generate_adapters.py --check   exit 1 if an adapter is stale or SKILL.md
                                                 disagrees with the live toolkit (verb
                                                 signatures, CLI flags, preset names, references)

Pure stdlib. ``--check`` shells out to ``blender_cli.py api`` / ``--help``; no Blender needed.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILL_REL = "skills/blender-production"
SKILL_DIR = os.path.join(ROOT, *SKILL_REL.split("/"))
SKILL_MD = os.path.join(SKILL_DIR, "SKILL.md")
CLI = os.path.join(SKILL_DIR, "tools", "blender_cli.py")
REFERENCES = ("modeling", "materials", "lighting", "camera-render", "animation-rigging",
              "atmosphere-vfx", "api-5x")
MIN_LINES, MAX_LINES = 140, 185
# Verbs the `## Verbs` block must document: v2.0 tools 7-8, v3.0 tool 9 (ingest) and the widened
# placement / delivery calls.
REQUIRED_VERBS = ("decal_canvas", "apply_decal", "pine_tree", "tree_line", "terrain_patch", "scatter",
                  "mist_volume", "render_mp4", "place", "light_rig", "deliver", "import_asset",
                  "inspect_asset")
# Every name in a SKILL.md preset bullet must equal the toolkit tuple it documents (no stale or missing name).
SYNCED_LISTS = {"Light rigs": ("materials.py", "LIGHT_RIG_PRESETS")}

NO_HOOK_NOTE = (
    "> This host has no Stop hook. Nothing will stop you from ending the turn on an unviewed\n"
    "> render, so the `accept` step is yours to enforce: open the sheet, read the token, list\n"
    "> three defects, every pass."
)


def read_skill() -> tuple[dict, str, str]:
    """Return ``(frontmatter, body, raw_text)`` of SKILL.md."""
    with open(SKILL_MD, encoding="utf-8") as fh:
        raw = fh.read()
    m = re.match(r"\A---\n(.*?)\n---\n(.*)\Z", raw, re.S)
    if not m:
        sys.exit(f"generate_adapters: {SKILL_MD} has no YAML frontmatter")
    meta = {}
    for line in m.group(1).splitlines():
        key, sep, value = line.partition(":")
        if sep:
            meta[key.strip()] = value.strip()
    for key in ("name", "description", "license"):
        if not meta.get(key):
            sys.exit(f"generate_adapters: frontmatter is missing `{key}`")
    return meta, m.group(2).lstrip("\n"), raw


def repo_relative(body: str) -> str:
    """Rewrite skill-relative paths so they resolve from the repository root."""
    body = body.replace("<this skill's directory>", SKILL_REL)
    return re.sub(r"(?<![\w/.-])(references|templates|tools)/", SKILL_REL + r"/\1/", body)


def render(meta: dict, body: str, raw: str) -> dict[str, str]:
    """``{relative output path: content}`` for every adapter."""
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]
    stamp = (f"<!-- GENERATED from {SKILL_REL}/SKILL.md (sha256 {digest}) by "
             f"scripts/generate_adapters.py. Do not edit: change SKILL.md and regenerate. -->")
    shared = f"{NO_HOOK_NOTE}\n\n{repo_relative(body)}"
    meta = dict(meta, description=repo_relative(meta["description"]))
    universal = (f"{stamp}\n\n# System prompt: {meta['name']}\n\n"
                 f"Use these instructions when: {meta['description']}\n\n"
                 f"The toolkit lives in `{SKILL_REL}/` of this repository.\n\n{shared}")
    cursor = (f"---\ndescription: {meta['description']}\nglobs:\nalwaysApply: false\n---\n\n"
              f"{stamp}\n\n{shared}")
    return {"adapters/universal-system-prompt.md": universal,
            "adapters/cursor/blender-production.mdc": cursor}


# ---------------------------------------------------------------------------
# --check: SKILL.md against the live toolkit
# ---------------------------------------------------------------------------

def split_args(text: str) -> list[str]:
    """Split a call's argument text on top-level commas."""
    parts, depth, quote, cur = [], 0, "", ""
    for ch in text:
        if quote:
            quote = "" if ch == quote else quote
        elif ch in "'\"":
            quote = ch
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append(cur.strip())
            cur = ""
            continue
        cur += ch
    return [p for p in parts + [cur.strip()] if p and p != "*"]


def call_args(line: str):
    """``(verb, [arg tokens])`` for a line starting ``B.verb(...)``, else ``None``."""
    m = re.match(r"B\.(\w+)\(", line)
    if not m:
        return None
    depth, start = 0, m.end()
    for i in range(start - 1, len(line)):
        depth += {"(": 1, ")": -1}.get(line[i], 0)
        if depth == 0:
            return m.group(1), split_args(line[start:i])
    return None


def cli(*args: str) -> str:
    return subprocess.run([sys.executable, CLI, *args], capture_output=True, text=True,
                          check=True).stdout


def fenced(body: str, heading: str) -> list[str]:
    """Lines of the first fenced block under ``## heading``."""
    section = body.split(f"## {heading}", 1)[-1].split("\n## ", 1)[0]
    m = re.search(r"```\w*\n(.*?)```", section, re.S)
    return m.group(1).splitlines() if m else []


def source_tuple(fname: str, name: str) -> tuple:
    """Literal value of the module-level ``name = (...)`` in ``tools/blenduh/<fname>``."""
    path = os.path.join(SKILL_DIR, "tools", "blenduh", fname)
    with open(path, encoding="utf-8") as fh:
        tree = ast.parse(fh.read(), filename=path)
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == name for t in node.targets):
            return tuple(ast.literal_eval(node.value))
    sys.exit(f"generate_adapters: {name} not found in {fname}")


def check_reference_calls(live: dict) -> list[str]:
    """Every ``B.verb(kw=...)`` in references/*.md must use keywords the live signature has."""
    problems = []
    for ref in REFERENCES:
        path = os.path.join(SKILL_DIR, "references", f"{ref}.md")
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        for m in re.finditer(r"\bB\.(\w+)\(", text):
            verb = m.group(1)
            if verb not in live or any(a.startswith("**") for a in live[verb]):
                continue
            depth, j = 1, m.end()
            while j < len(text) and depth:
                depth += {"(": 1, ")": -1}.get(text[j], 0)
                j += 1
            names = {a.split("=")[0].strip("* ") for a in live[verb]}
            for arg in split_args(text[m.end():j - 1].replace("\n", " ")):
                kw = re.match(r"([A-Za-z_]\w*)\s*=(?!=)", arg)
                if kw and kw.group(1) not in names:
                    problems.append(f"references/{ref}.md: B.{verb}({kw.group(1)}=...) is not in the live "
                                    f"signature ({', '.join(live[verb])})")
    return problems


def check_skill(body: str, raw: str) -> list[str]:
    problems = []
    n = len(raw.splitlines())
    if not MIN_LINES <= n <= MAX_LINES:
        problems.append(f"SKILL.md is {n} lines (want {MIN_LINES}-{MAX_LINES})")
    cited = set(re.findall(r"references/([\w-]+)\.md", body))
    if cited != set(REFERENCES):
        problems.append(f"references cited {sorted(cited)} != expected {sorted(REFERENCES)}")

    # Live verbs: signatures, aliases and constants from `blender_cli.py api`.
    live, names = {}, set()
    for line in cli("api").splitlines():
        alias = re.match(r"B\.(\w+) = (\w+)$", line)
        if alias:
            names.add(alias.group(1))
            live[alias.group(1)] = live.get(alias.group(2), [])
        elif call_args(line):
            verb, args = call_args(line)
            live[verb] = args
            names.add(verb)
        names.update(re.findall(r"B\.([A-Z][A-Z_]+)", line))
    for name in sorted(set(re.findall(r"\bB\.([A-Za-z_]\w*)", body)) - names):
        problems.append(f"SKILL.md mentions B.{name}, which the live API does not export")
    documented = set()
    for line in fenced(body, "Verbs"):
        parsed = call_args(line)
        if not parsed or parsed[0] not in live:
            continue
        verb, args = parsed
        documented.add(verb)
        live_names = {a.split("=")[0].strip("* ") for a in live[verb]}
        for arg in args:
            if ("=" in arg and arg not in live[verb]) or arg.split("=")[0] not in live_names:
                problems.append(f"B.{verb}: `{arg}` is not in the live signature "
                                f"({', '.join(live[verb])})")

    for verb in REQUIRED_VERBS:
        if verb not in documented:
            problems.append(f"B.{verb} must have a live signature line in the Verbs block")
    problems += check_reference_calls(live)

    # CLI block: subcommands and flags against argparse --help.
    subs = set(re.search(r"\{([\w,]+)\}", cli("--help")).group(1).split(","))
    listed = {}
    for line in fenced(body, "CLI"):
        m = re.match(r"cli (\w+)", line)
        if m:
            listed[m.group(1)] = re.findall(r"(?<![\w-])--[a-z][a-z-]*", line.split("#")[0])
    if set(listed) != subs:
        problems.append(f"CLI block lists {sorted(listed)}; the parser has {sorted(subs)}")
    for sub in sorted(set(listed) & subs):
        text = cli(sub, "--help")
        problems += [f"cli {sub}: flag {f} is not in `{sub} --help`"
                     for f in listed[sub] if f not in text]

    # Preset / pattern / rig names must exist as string literals in the toolkit source.
    source = ""
    pkg = os.path.join(SKILL_DIR, "tools", "blenduh")
    for fname in sorted(os.listdir(pkg)):
        if fname.endswith(".py"):
            with open(os.path.join(pkg, fname), encoding="utf-8") as fh:
                source += fh.read()
    for line in body.splitlines():
        m = re.match(r"- \*\*(Materials|Patterns|Light rigs|Backdrops)\*\*", line)
        if m:
            tokens = re.findall(r"`([A-Za-z][A-Za-z0-9_]+)`", line.split(":", 1)[1])
            for token in tokens:
                if f'"{token}"' not in source and f"'{token}'" not in source:
                    problems.append(f"`{token}` is not a name in tools/blenduh/*.py")
            if m.group(1) in SYNCED_LISTS:
                fname, const = SYNCED_LISTS[m.group(1)]
                want = source_tuple(fname, const)
                if [t for t in tokens if t in want] != list(want):
                    problems.append(f"{m.group(1)} bullet lists {tokens}; {fname} {const} is {list(want)}")
    return problems


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--check", action="store_true",
                    help="verify adapters and SKILL.md instead of writing")
    args = ap.parse_args(argv)
    meta, body, raw = read_skill()
    outputs = render(meta, body, raw)
    if not args.check:
        for rel, content in outputs.items():
            path = os.path.join(ROOT, *rel.split("/"))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(content)
            print(f"wrote {rel}  ({len(content.splitlines())} lines)")
        return 0
    problems = check_skill(body, raw)
    for rel, content in outputs.items():
        try:
            with open(os.path.join(ROOT, *rel.split("/")), encoding="utf-8") as fh:
                stale = fh.read() != content
        except OSError:
            stale = True
        if stale:
            problems.append(f"{rel} is stale or missing: run scripts/generate_adapters.py")
    for p in problems:
        print(f"DRIFT {p}")
    print(f"generate_adapters --check: {'FAILED, ' + str(len(problems)) + ' problem(s)' if problems else 'OK'}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
