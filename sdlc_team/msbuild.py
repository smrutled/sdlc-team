"""Read literal C++ project declarations from Git. No MSBuild, property functions or environment."""
import json
import posixpath
import re
from xml.etree import ElementTree as ET

from .common import Blocked, repo_path


CPP = (".cpp", ".cxx", ".cc", ".c", ".h", ".hpp", ".hxx", ".inl")
HEADERS = (".h", ".hpp", ".hxx", ".inl")
IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z_0-9]{0,127}")
PROPERTY = re.compile(r"\$\(([A-Za-z_][A-Za-z_0-9]*)\)")


def _guards(text):
    text = re.sub(r"//[^\n]*|/\*.*?\*/", " ", text.replace("\\\n", " "), flags=re.S)
    names = set()
    for expression in re.findall(r"^\s*#\s*(?:ifdef|ifndef|if|elif|elifdef|elifndef)\b([^\n]*)", text, re.M):
        names.update(re.findall(r"\b[A-Za-z_][A-Za-z_0-9]{0,127}\b", expression))
    return sorted(names - {"defined", "true", "false", "and", "or", "not"})


def _parents(path):
    directory = posixpath.dirname(path)
    while directory:
        yield directory
        directory = posixpath.dirname(directory)
    yield ""


def _condition(*nodes):
    labels = []
    for node in nodes:
        condition = node.get("Condition", "").strip()
        if condition:
            match = re.fullmatch(r"""['"]?\$\((?:Configuration|Platform)\)(?:\|\$\(Platform\))?['"]?\s*==\s*['"]([A-Za-z0-9_. |+-]{1,80})['"]""",
                                 condition, re.I)
            labels.append(match[1] if match else "conditional")
    return " and ".join(dict.fromkeys(labels)) or "unconditional declaration"


def _tag(node):
    return node.tag.split("}")[-1]


def project_xml(text):
    if "<!DOCTYPE" in text or "<!ENTITY" in text:
        raise ValueError("DTD disabled")
    root = ET.fromstring(text)
    if _tag(root) != "Project":
        raise ValueError("Unknown project root")
    return root


class CppProjects:
    def __init__(self, snapshot, focus, projects):
        self.snapshot = snapshot
        self.solutions = {posixpath.dirname(p).casefold() for p in snapshot.entries
                          if p.casefold().endswith((".sln", ".slnx"))}
        self.canonical = snapshot.canonical
        files = list(dict.fromkeys(self.canonical.get(p.casefold(), p) for p in focus if p.lower().endswith(CPP)))
        self.limited = len(files) > 8
        self.files = files[:8]
        texts = snapshot.sample_text([p for p in self.files if p in snapshot.entries], 512_000)
        self.guards = {p: _guards(texts[p]) if p in texts else None for p in self.files}
        self.matches = {p: [] for p in self.files}
        self.counts = {p: dict.fromkeys((self.guards[p] or [])[:32], 0) for p in self.files}
        self.imports = {}
        self.unresolved = 0
        self.implicit = {}
        for project in projects:
            for parent in _parents(project):
                props = self.canonical.get(posixpath.join(parent, "directory.build.props").casefold())
                if props:
                    self.implicit[project] = props
                    break
        sheets = list(dict.fromkeys(self.implicit.values()))
        sheets.extend(p for p in snapshot.entries if p.lower().endswith((".props", ".vcxitems")))
        for path, text in snapshot.sample_text(list(dict.fromkeys(sheets))[:256], 2_000_000).items():
            try:
                self.imports[path] = project_xml(text)
            except (ET.ParseError, ValueError):
                continue

    def scan(self, row, project):
        path = row["manifest"]
        directory = posixpath.dirname(path)
        props = {"projectdir": "@/" + (directory + "/" if directory else ""),
                 "msbuildprojectdirectory": "@/" + directory, "projectname": posixpath.splitext(row["target"])[0]}
        solution = next((p for p in _parents(path) if p.casefold() in self.solutions), None)
        if solution is not None:
            props["solutiondir"] = "@/" + (solution + "/" if solution else "")
        entries = []
        sheets = []
        definitions = []
        exclusions = []
        dll = False
        issues = set()

        def expand(value):
            if len(value) > 2048:
                return ""
            result = PROPERTY.sub(lambda m: props.get(m[1].casefold(), m[0]), value)
            return result if len(result) <= 4096 else ""

        def relative(value, base):
            value = expand(value.strip()).replace("\\", "/")
            if not value or value.startswith("/") or any(c in value for c in "$%*?;:"):
                return None
            if value.startswith("@/"):
                value = value[2:]
                base = ""
            name = posixpath.normpath(posixpath.join(base, value))
            if name == ".":
                return ""
            try:
                repo_path(name)
            except Blocked:
                return None
            return self.canonical.get(name.casefold(), name)

        def parse(root, source, inherited=()):
            nonlocal dll
            parent = posixpath.dirname(source)
            for group in root:
                props["msbuildthisfiledirectory"] = "@/" + (parent + "/" if parent else "")
                kind = _tag(group)
                if kind in {"Import", "ImportGroup"}:
                    imports = [group] if kind == "Import" else group.findall("{*}Import")
                    for item in imports:
                        value = item.get("Project", "")
                        if value.lower().startswith(("$(vctargetspath)", "$(visualstudioversion)", "$(userrootdir)")):
                            continue
                        ref = relative(value, parent)
                        if ref not in self.imports or ref in sheets or len(sheets) >= 16:
                            issues.add("unresolved import")
                            continue
                        sheets.append(ref)
                        parse(self.imports[ref], ref, (*inherited, group, item))
                    continue
                if kind == "PropertyGroup":
                    for item in group:
                        name = _tag(item).lower()
                        value = (item.text or "").strip()
                        if name == "configurationtype" and value == "DynamicLibrary":
                            dll = True
                        if name in {"importdirectorybuildprops", "directorybuildpropspath"}:
                            issues.add("custom props selection")
                        if name == "includepath":
                            entries.append(("include_path", value, source, None))
                        if _condition(*inherited, group, item) == "unconditional declaration" and value:
                            props[name] = expand(value)
                    continue
                if kind not in {"ItemGroup", "ItemDefinitionGroup"}:
                    continue
                for item in group:
                    tag = _tag(item)
                    if tag not in {"ClCompile", "ClInclude", "ProjectReference"}:
                        continue
                    target = None
                    if kind == "ItemGroup":
                        target = relative(item.get("Include", ""), directory)
                        if target is None:
                            issues.add("unresolved item")
                            continue
                        if target in self.snapshot.entries:
                            row["dependencies" if tag == "ProjectReference" else "sources"].append(target)
                        if tag != "ProjectReference":
                            entries.append((tag, target, source, target))
                    for child in item:
                        value = (child.text or "").strip()
                        condition = _condition(*inherited, group, item, child)
                        if _tag(child) == "PreprocessorDefinitions":
                            for part in expand(value).split(";"):
                                symbol = part.partition("=")[0].strip()
                                if IDENTIFIER.fullmatch(symbol):
                                    definitions.append((target, symbol, condition, source))
                                elif symbol and symbol != "%(PreprocessorDefinitions)":
                                    issues.add("unresolved definition")
                        elif _tag(child) == "AdditionalIncludeDirectories":
                            entries.append(("include_path", value, source, target))
                        elif _tag(child) == "ExcludedFromBuild" and value.lower() != "false":
                            exclusions.append((target, condition, source))
        if path in self.implicit:
            sheet = self.implicit[path]
            if sheet in self.imports:
                sheets.append(sheet)
                parse(self.imports[sheet], sheet)
            else:
                issues.add("unreadable Directory.Build.props")
        parse(project, path)
        if dll:
            row["declares_dll"] = True
        if sheets:
            row["property_files"] = sheets[:8]
        matches = {}
        for via, value, source, target in entries:
            if via == "include_path":
                for item in value.split(";"):
                    if not item or item.strip() in {"%(AdditionalIncludeDirectories)", "$(IncludePath)"}:
                        continue
                    folder = relative(item, directory)
                    if folder is None:
                        issues.add("unresolved include directory")
                        continue
                    for file in self.files:
                        if file.lower().endswith(HEADERS) and (not folder or file.casefold().startswith(folder.casefold() + "/")):
                            matches.setdefault(file, (via, source))
            elif target in self.matches:
                matches[target] = (via, source)
        self.unresolved += len(issues)
        for file, (via, source) in matches.items():
            guards = self.counts[file]
            flags = [{"name": name, "condition": cond, "from": origin}
                     for target, name, cond, origin in definitions if target in (None, file) and name in guards]
            for name in {item["name"] for item in flags}:
                guards[name] += 1
            excluded = [{"condition": cond, "from": origin} for target, cond, origin in exclusions
                        if target in (None, file)]
            if len(flags) > 24 or len(excluded) > 8:
                self.limited = True
            self.matches[file].append({"project": path, "declares_dll": dll, "via": via, "from": source,
                                       "matching_definitions": flags[:24], "possible_exclusions": excluded[:8],
                                       "unresolved": sorted(issues)})

    def summary(self):
        result = {}
        for path, matches in self.matches.items():
            guards = self.guards[path]
            visible = []
            budget = 24000 // max(1, len(self.files))
            for match in matches:
                budget -= len(json.dumps(match))
                if budget >= 0 and len(visible) < 24:
                    visible.append(match)
            if len(matches) > len(visible) or len(guards or []) > 32:
                self.limited = True
            result[path] = {"guards": guards[:32] if guards is not None else None,
                            "project_count": len(matches), "dll_count": sum(m["declares_dll"] for m in matches),
                            "projects_with_declaration": self.counts[path], "projects": visible}
        return result
