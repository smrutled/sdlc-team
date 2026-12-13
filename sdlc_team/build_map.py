"""Bounded, static build declarations. Never evaluate CMake or load MSBuild imports."""
import posixpath
import re
from xml.etree import ElementTree

from .msbuild import CppProjects, project_xml


MAX_MANIFESTS = 24
MAX_ROWS = 12
TARGET = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_.:+-]{0,127}")
TOKEN = re.compile(r'\[(=*)\[.*?\]\1\]|#\[(=*)\[.*?\]\2\]|#[^\n]*|"(?:\\.|[^"\\])*"|[()]|[^\s()#"]+', re.S)
VISIBILITY = {"PUBLIC", "PRIVATE", "INTERFACE", "debug", "optimized", "general"}


def _commands(text):
    """Collect simple calls, ignoring comments, bracket strings and nested arguments."""
    previous = ""
    depth = 0
    for match in TOKEN.finditer(text):
        token = match.group()
        if token.startswith("#"):
            continue
        if token == "(":
            if not depth:
                name, args = previous.lower(), []
            depth += 1
        elif token == ")" and depth:
            depth -= 1
            if not depth:
                yield name, args
                previous = ""
        elif not depth:
            previous = token
        elif depth == 1:
            args.append(token.strip('"'))


def _tracked(snapshot, manifest, value):
    value = value.replace("\\", "/")
    if value.startswith("/") or any(c in value for c in "$*?;:"):
        return None
    key = posixpath.normpath(posixpath.join(posixpath.dirname(manifest), value))
    return key if key in snapshot.entries else None


def _row(path, target, kind):
    return {"manifest": path, "target": target, "kind": kind, "sources": [], "dependencies": [], "tests": []}


def _cmake(snapshot, path, content):
    rows = {}
    omitted = 0
    for name, args in _commands(content):
        if name not in {"add_library", "add_executable", "target_sources", "target_link_libraries",
                        "add_dependencies", "add_test"} or not args:
            continue
        if name == "add_test":
            if args[0] == "NAME" and len(args) >= 4 and args[2] == "COMMAND":
                test, executable = args[1], args[3]
            elif args[0] != "NAME" and len(args) >= 2:
                test, executable = args[:2]
            else:
                omitted += 1
                continue
            if not TARGET.fullmatch(test) or not TARGET.fullmatch(executable):
                omitted += 1
                continue
            rows.setdefault(executable, _row(path, executable, "command"))["tests"].append(test)
            continue
        target, *values = args
        if not TARGET.fullmatch(target):
            omitted += 1
            continue
        row = rows.setdefault(target, _row(path, target, "reference"))
        if name in {"add_library", "add_executable"}:
            row["kind"] = name.removeprefix("add_")
        if name in {"target_link_libraries", "add_dependencies"}:
            row["dependencies"].extend(v for v in values if v not in VISIBILITY and TARGET.fullmatch(v))
        else:
            for value in values:
                source = _tracked(snapshot, path, value)
                if source:
                    row["sources"].append(source)
    return list(rows.values()), omitted


def _msbuild(snapshot, path, content):
    project = project_xml(content)
    row = _row(path, posixpath.basename(path), "project")
    omitted = 0
    for group in project.findall("{*}ItemGroup"):
        for item in group:
            name = item.tag.split("}")[-1]
            if name not in {"ClCompile", "ClInclude", "Compile", "ProjectReference"} or "Include" not in item.attrib:
                continue
            target = _tracked(snapshot, path, item.attrib["Include"])
            if target:
                row["dependencies" if name == "ProjectReference" else "sources"].append(target)
            else:
                omitted += 1
    return [row], omitted


def _folders(path):
    folder = posixpath.dirname(path)
    while folder:
        yield folder
        folder = posixpath.dirname(folder)
    yield ""


def build_map(snapshot, manifests, focus):
    """Prefer a focused file's nearest build files, even beyond the inventory cutoff."""
    exact = set(focus)
    distance = {}
    for path in exact:
        for level, folder in enumerate(_folders(path)):
            distance[folder] = min(level, distance.get(folder, level))
    candidates = sorted(manifests, key=lambda path: (
        path not in exact, distance.get(posixpath.dirname(path), 999)))
    # Shared code often lives far from every project that compiles it.
    native = [p for p in candidates if p.casefold().endswith(".vcxproj")][:1024]
    others = [p for p in candidates if not p.casefold().endswith(".vcxproj")][:MAX_MANIFESTS]
    selection = list(dict.fromkeys([*candidates[:MAX_MANIFESTS], *native, *others]))
    texts = snapshot.sample_text(others, 1_000_000)
    cpp = CppProjects(snapshot, focus, native) if native else None
    budget = 16_000_000
    for start in range(0, len(native), 64):
        sample = snapshot.sample_text(native[start:start + 64], min(budget, 8_000_000))
        texts.update(sample)
        budget -= sum(len(text.encode()) for text in sample.values())
        if budget <= 0:
            break
    skipped = []
    rows = []
    omitted = 0
    for path in selection:
        if path not in texts:
            skipped.append(path)
            continue
        reader = _cmake if path.casefold().endswith("cmakelists.txt") else _msbuild
        try:
            if path.casefold().endswith(".vcxproj"):
                row = _row(path, posixpath.basename(path), "project")
                cpp.scan(row, project_xml(texts[path]))
                items, unresolved = [row], 0
            else:
                items, unresolved = reader(snapshot, path, texts[path])
        except (ElementTree.ParseError, ValueError):
            skipped.append(path)
            continue
        rows.extend(items)
        omitted += unresolved

    # A CMake name can recur in independent subprojects. Don't infer cross-file links.
    direct = set()
    for row in rows:
        if (row["manifest"] in exact or exact.intersection(row["sources"])
                or exact.intersection(row.get("property_files", []))):
            row["relation"] = "focus"
            direct.add((row["manifest"], row["target"]) if row["kind"] != "project" else row["manifest"])
    for row in rows:
        if "relation" not in row:
            keys = (row["dependencies"] if row["kind"] == "project" else
                    [(row["manifest"], name) for name in row["dependencies"]])
            row["relation"] = "direct_consumer" if direct.intersection(keys) else "other"
    rows.sort(key=lambda row: ({"focus": 0, "direct_consumer": 1, "other": 2}[row["relation"]], not row["tests"]))
    truncated = len(rows) > MAX_ROWS
    for row in rows[:MAX_ROWS]:
        row["sources"].sort(key=lambda path: path not in exact)
        for key, limit in (("sources", 6), ("dependencies", 8), ("tests", 12)):
            items = list(dict.fromkeys(row[key]))
            if len(items) > limit:
                truncated = True
            row[key] = items[:limit]
    result = {"manifests_found": len(manifests), "inspected": len(selection) - len(skipped),
              "skipped": skipped[:12], "unresolved_declarations": omitted, "targets": rows[:MAX_ROWS]}
    if cpp:
        result["source_variants"] = cpp.summary()
        result["unresolved_declarations"] += cpp.unresolved
        truncated |= cpp.limited
    result["limited"] = truncated or len(manifests) > len(selection) or len(skipped) > 12
    return result


def related_test_names(build):
    return {name for row in build.get("targets", []) if row["relation"] != "other" for name in row["tests"]}


def plan_lines(build):
    if not build:
        return []
    lines = []
    variants = build.get("source_variants", {})
    lines.extend(["", "### Build declarations", "",
                  f"Inspected {build['inspected']} of {build['manifests_found']} CMake and MSBuild files. "
                  "These are static hints. Configuration, compilation and test execution are unverified."])
    related = [row for row in build["targets"] if row["relation"] != "other"]
    if not related:
        lines.append("No direct target match for the proposed edits in the sampled declarations.")
    for row in related:
        label = "Direct consumer" if row["relation"] == "direct_consumer" else "Edit target"
        lines.append(f"- {label} `{row['target']}` in `{row['manifest']}`")
        if row["tests"]:
            lines.append("  - Declared tests " + ", ".join(f"`{t}`" for t in row["tests"]))
    if build["limited"] or build["skipped"] or build["unresolved_declarations"]:
        lines.append("\nSome build files or declarations could not be shown or resolved. Check the relevant manifests.")
    if build["outside_ctest_required"]:
        lines.append("\n**Check test selection.** The following related names are absent from "
                     "`ctest.required`. They may still run as part of a suite.")
        lines.append(", ".join(f"`{name}`" for name in build["outside_ctest_required"]))
    if variants:
        lines.extend(["", "### C++ project variants", "",
                      "These are base declarations. Include paths indicate possible use. "
                      "A missing definition may be inherited. Confirm both sides of changed guards "
                      "and any required compatibility or size constraints separately.", ""])
        for path, variant in variants.items():
            lines.append(f"- `{path}` · {variant['project_count']} project matches, "
                         f"{variant['dll_count']} with a DLL declaration")
            if variant["guards"] is None:
                lines.append("  - Guard text unavailable at the base commit.")
            for name, count in variant["projects_with_declaration"].items():
                lines.append(f"  - `{name}` declared in {count} matching projects")
            for project in variant["projects"]:
                lines.append(f"  - `{project['project']}` via {project['via']} in `{project['from']}`")
                for item in project["matching_definitions"]:
                    lines.append(f"    - `{item['name']}` · {item['condition']} · `{item['from']}`")
                for item in project["possible_exclusions"]:
                    lines.append(f"    - Possible build exclusion · {item['condition']} · `{item['from']}`")
            if variant["project_count"] > len(variant["projects"]):
                lines.append("  - Project list shortened. Confirm the remaining projects before approval.")
    return lines
