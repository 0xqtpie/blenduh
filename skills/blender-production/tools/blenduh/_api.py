"""blenduh._api — one-line-per-verb cheat sheet, built from source (stdlib only).

The sheet is generated from each tool module's ``__all__`` and the function definitions'
real signatures and first docstring lines, so ``SKILL.md``, ``B.api_sheet()`` and
``blender_cli.py api`` can never drift from the code. It parses source with ``ast`` and
never imports ``bpy``/``numpy``: ``blender_cli.py`` loads this file directly with plain
``python3`` (no Blender needed), and ``blenduh.api_sheet()`` calls the same builder.
"""

from __future__ import annotations

import ast
import os

__all__ = ["MODULE_ORDER", "ALIASES", "api_sheet", "collect_verbs"]

# Section order of the sheet (module file stem -> section title).
MODULE_ORDER = (
    ("_compat", "core / scene / render / canvas"),
    ("geometry", "geometry (Tool 1)"),
    ("textures", "textures (Tool 2)"),
    ("materials", "materials, light, post (Tool 3)"),
    ("uv_inspect", "uv (Tool 4)"),
    ("camera", "camera, render, review, deliver (Tool 5)"),
    ("motion", "motion & rigging (Tool 6)"),
    ("graphics", "graphics: decals, labels, panel art (Tool 7)"),
    ("environment", "environment: trees, terrain, scatter, mist (Tool 8)"),
    ("ingest", "ingest: real-world assets (Tool 9)"),
)

# Flat convenience aliases exported by ``blenduh/__init__.py`` (alias -> target verb).
ALIASES = {"hero": "hero_objects"}

_PKG_DIR = os.path.dirname(os.path.abspath(__file__))
_MAX_DEFAULT = 30


def _all_names(tree: ast.Module) -> list[str]:
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "__all__" for t in node.targets):
            return list(ast.literal_eval(node.value))
    return []


def _short(expr) -> str:
    text = ast.unparse(expr)
    return text if len(text) <= _MAX_DEFAULT else text[:_MAX_DEFAULT - 1] + "…"


def _params(args: ast.arguments) -> str:
    out = []
    pos = list(args.posonlyargs) + list(args.args)
    defaults = [None] * (len(pos) - len(args.defaults)) + list(args.defaults)
    for i, (a, d) in enumerate(zip(pos, defaults)):
        out.append(a.arg if d is None else f"{a.arg}={_short(d)}")
        if args.posonlyargs and i == len(args.posonlyargs) - 1:
            out.append("/")
    if args.vararg is not None:
        out.append(f"*{args.vararg.arg}")
    elif args.kwonlyargs:
        out.append("*")
    for a, d in zip(args.kwonlyargs, args.kw_defaults):
        out.append(a.arg if d is None else f"{a.arg}={_short(d)}")
    if args.kwarg is not None:
        out.append(f"**{args.kwarg.arg}")
    return ", ".join(out)


def _first_doc_line(node) -> str:
    doc = ast.get_docstring(node) or ""
    for line in doc.strip().splitlines():
        line = line.strip()
        if line:
            return line
    return ""


def _const_summary(node: ast.Assign | ast.AnnAssign) -> str:
    value = node.value
    if isinstance(value, ast.Dict):
        return f"dict[{len(value.keys)}]"
    if isinstance(value, (ast.Tuple, ast.List, ast.Set)):
        return f"{type(value).__name__.lower()}[{len(value.elts)}]"
    return _short(value)


def _package_functions(pkg_dir: str) -> list[dict]:
    """Public functions defined in ``blenduh/__init__.py`` itself (e.g. ``api_sheet``)."""
    path = os.path.join(pkg_dir, "__init__.py")
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as fh:
        tree = ast.parse(fh.read(), filename=path)
    out = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and not node.name.startswith("_"):
            ret = f" -> {ast.unparse(node.returns)}" if node.returns is not None else ""
            out.append({"name": node.name, "kind": "function", "module": "__init__",
                        "sig": f"({_params(node.args)}){ret}", "doc": _first_doc_line(node)})
    return out


def collect_verbs(pkg_dir: str | None = None) -> list[tuple[str, list[dict]]]:
    """Return ``[(section_title, [{name, kind, sig, doc, module}, ...]), ...]``.

    ``kind`` is ``"function"``, ``"class"`` or ``"constant"``. Re-exported names (``from x
    import y`` inside a module's ``__all__``) are attributed to the module that defines them.
    Modules that do not exist yet are skipped.
    """
    pkg_dir = pkg_dir or _PKG_DIR
    sections = []
    for stem, title in MODULE_ORDER:
        path = os.path.join(pkg_dir, f"{stem}.py")
        if not os.path.exists(path):
            continue
        with open(path, encoding="utf-8") as fh:
            tree = ast.parse(fh.read(), filename=path)
        defs = {}
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                defs[node.name] = node
            elif isinstance(node, ast.Assign):
                for t in node.targets:
                    if isinstance(t, ast.Name):
                        defs[t.id] = node
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                defs[node.target.id] = node
        entries = []
        for name in _all_names(tree):
            node = defs.get(name)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                ret = f" -> {ast.unparse(node.returns)}" if node.returns is not None else ""
                entries.append({"name": name, "kind": "function", "module": stem,
                                "sig": f"({_params(node.args)}){ret}", "doc": _first_doc_line(node)})
            elif isinstance(node, ast.ClassDef):
                entries.append({"name": name, "kind": "class", "module": stem, "sig": "",
                                "doc": _first_doc_line(node)})
            elif isinstance(node, ast.Assign) and isinstance(node.value, ast.Name):
                entries.append({"name": name, "kind": "alias", "module": stem,
                                "sig": f" = {node.value.id}", "doc": ""})
            elif node is not None:
                entries.append({"name": name, "kind": "constant", "module": stem,
                                "sig": f": {_const_summary(node)}", "doc": ""})
        if stem == "_compat":
            for alias, target in ALIASES.items():
                entries.append({"name": alias, "kind": "alias", "module": "__init__",
                                "sig": f" = {target}", "doc": ""})
            entries.extend(_package_functions(pkg_dir))
        sections.append((title, entries))
    return sections


def api_sheet(pkg_dir: str | None = None, width: int = 150) -> str:
    """Compact cheat sheet: one line per exported verb, ``B.name(sig)  # first doc line``.

    Signatures are always complete (long defaults abbreviated with an ellipsis); the doc
    line is trimmed to fit ``width`` and dropped when the signature alone fills the line.
    """
    lines = ["blenduh API  (import blenduh as B)  -- generated from live signatures + docstrings"]
    for title, entries in collect_verbs(pkg_dir):
        lines.append(f"\n## {title}")
        consts = [e for e in entries if e["kind"] == "constant"]
        for e in entries:
            if e["kind"] == "constant":
                continue
            line = f"B.{e['name']}{e['sig']}"  # the full signature is never truncated
            doc = e["doc"].replace("``", "`")
            room = width - len(line) - 4
            if doc and room >= 24:
                line += "  # " + (doc if len(doc) <= room else doc[:room - 1].rstrip() + "…")
            lines.append(line)
        if consts:
            lines.append("constants: " + ", ".join(f"B.{c['name']}{c['sig']}" for c in consts))
    return "\n".join(lines)


if __name__ == "__main__":  # pragma: no cover
    print(api_sheet())
