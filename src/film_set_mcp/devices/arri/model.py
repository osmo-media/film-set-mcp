"""Learn a camera's variable types, value tables and command ids from the camera itself.

The Web Remote is a browser app the camera serves. Inside that app are the
tables this driver needs: which variable is which type, the label for each
enum index, the column layout of table variables, and the id each button
sends. Rather than ship a copy of those tables, the driver downloads the app
from the camera it is talking to and reads them out. That keeps this project
free of ARRI's data and means a camera on different firmware describes itself.

The result is cached per app version under ~/.cache/film-set/arri/.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import urllib.request
from pathlib import Path

CACHE = Path(os.environ.get("FILM_SET_CACHE", "~/.cache/film-set")).expanduser() / "arri"
FORMAT = 2  # bump when the extracted shape changes, so old caches are ignored

# Commands this project will never learn, so no code path can fire them.
NEVER_COMMANDS = {"MediumErase"}

_STRING = r'"(?:[^"\\]|\\.)*"'


def _object_at(s: str, open_brace: int) -> str:
    """The balanced {...} starting at open_brace, skipping over string contents."""
    depth, i, n = 0, open_brace, len(s)
    while i < n:
        ch = s[i]
        if ch == '"':
            i += 1
            while i < n and s[i] != '"':
                i += 2 if s[i] == "\\" else 1
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return s[open_brace : i + 1]
        i += 1
    raise ValueError("unbalanced object literal")


def _enclosing_object(s: str, anchor: int) -> str:
    """The object literal that directly contains position anchor."""
    depth, i = 0, anchor
    while i >= 0:
        ch = s[i]
        if ch == "}":
            depth += 1
        elif ch == "{":
            if depth == 0:
                return _object_at(s, i)
            depth -= 1
        i -= 1
    raise ValueError("no enclosing object")


def _to_json(literal: str):
    """Turn a simple JavaScript object literal (strings, numbers, arrays) into data."""
    out, i, n = [], 0, len(literal)
    while i < n:  # copy strings through untouched, tidy everything between them
        m = re.compile(_STRING).match(literal, i)
        if m:
            split = re.compile(r'\.split\("([^"]*)"\)').match(literal, m.end())
            if split:  # "A B C".split(" ") is how the app writes long lists
                text, sep = json.loads(m.group()), split.group(1)
                out.append(json.dumps(text.split(sep) if sep else list(text)))
                i = split.end()
            else:
                out.append(m.group())
                i = m.end()
            continue
        j = literal.find('"', i)
        j = n if j < 0 else j
        chunk = literal[i:j].replace("!0", "true").replace("!1", "false")
        chunk = re.sub(r"([{,]\s*)([A-Za-z_$][\w$]*)\s*:", r'\1"\2":', chunk)
        out.append(chunk)
        i = j
    return json.loads("".join(out))


def extract(app_js: str, controllers: dict[str, str] | None = None) -> dict:
    """Pull variables, enum tables, table layouts and command ids out of the app's code."""
    variables = {}
    for name, type_name in re.findall(r'\{name:"(\w+)"[^{}]*?type:"([^"]+)"', app_js):
        if not name.startswith("_"):
            variables[name] = type_name

    types, structs = {}, {}
    # Several objects in the app are keyed by variable name. The enum tables are the
    # one where MajorState lists the camera states.
    for anchor in re.finditer(r'[{,]\s*MajorState:(?:\[|")', app_js):
        try:
            found = _to_json(_enclosing_object(app_js, anchor.start()))
        except ValueError:
            continue
        states = found.get("MajorState")
        if isinstance(states, list) and "STBY" in states and "REC" in states:
            types = {k: v for k, v in found.items() if isinstance(v, list)}
            break
    anchor = re.search(r"[{,]\s*ClipInfo:\[", app_js)
    if anchor:
        structs = {k: v for k, v in _to_json(_enclosing_object(app_js, anchor.start())).items() if isinstance(v, list)}

    commands: dict[str, list] = {}
    for page, src in (controllers or {}).items():
        for m in re.finditer(r'publishSysCmd\("([^"]+)",([A-Za-z_$][\w$]*)\)', src):
            name, var = m.group(1), re.escape(m.group(2))
            if name in NEVER_COMMANDS:
                continue
            back = src[max(0, m.start() - 1500) : m.start()]
            starts = [x.start() for x in re.finditer(rf"(?<![\w$]){var}=\[\]", back)]
            if not starts:
                continue
            pushed = re.findall(rf'(?<![\w$]){var}\.push\("([^"]*)"\)', back[starts[-1]:])
            if not pushed:
                continue
            entry = {"id": pushed[0], "params": pushed[1:], "page": page}
            if entry not in commands.setdefault(name, []):
                commands[name].append(entry)

    if not variables or "MajorState" not in types:
        raise ValueError("could not read the Web Remote app: its layout is not one this driver knows")
    return {"format": FORMAT, "variables": variables, "types": types, "structs": structs, "commands": commands}


def _fetch(url: str, timeout: float) -> tuple[str, str]:
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace"), (r.headers.get("ETag") or r.headers.get("Last-Modified") or "")


def learn(base: str, timeout: float = 20.0, use_cache: bool = True) -> dict:
    """Describe the camera at base (http://host:port), from cache when its app is unchanged."""
    page, tag = _fetch(base + "/webremote.html", timeout)
    scripts = re.findall(r'<script[^>]+src="([^"]+)"', page)
    app = next((s for s in scripts if re.search(r"(^|/)all[^/]*\.js", s)), None)
    if app is None:
        raise ValueError("the camera's Web Remote page does not reference the app script this driver reads")
    key = hashlib.sha256((tag + "|" + "|".join(scripts)).encode()).hexdigest()[:16]
    cached = CACHE / f"{key}.json"
    if use_cache and cached.exists():
        try:
            data = json.loads(cached.read_text())
            if data.get("format") == FORMAT:
                return data
        except (OSError, ValueError):
            pass
    app_js, _ = _fetch(f"{base}/{app}", timeout)
    controllers = {}
    for s in scripts:
        if "/controllers/" in s:
            name = re.sub(r"(-dg)?(\.min)?\.js$", "", s.rsplit("/", 1)[-1])
            controllers[name] = _fetch(f"{base}/{s}", timeout)[0]
    data = extract(app_js, controllers)
    try:
        CACHE.mkdir(parents=True, exist_ok=True)
        cached.write_text(json.dumps(data, separators=(",", ":")))
    except OSError:
        pass
    return data
