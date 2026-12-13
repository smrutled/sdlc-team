"""Resolve committed conventions as data. No includes, commands or skill tools."""
import re

from .common import Blocked, match_path, path_patterns


def _metadata(text, path):
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    result = {}
    key = None
    for line in lines[1:]:
        if line.strip() == "---":
            return result
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line[0].isspace() or line.startswith("- "):
            if key:
                result[key].append(line.strip())
            continue
        name, _, value = line.partition(":")
        key = name.strip().casefold()
        if key in result:
            raise Blocked(f"Duplicate {name} in {path}")
        result[key] = [value.strip()]
    raise Blocked(f"Missing closing --- in {path}")


def _scalar(value):
    return re.sub(r"\s+#.*$", "", value).strip().strip("'\"")


def _patterns(lines, path):
    # Common applyTo forms without a YAML dependency or evaluation of YAML tags.
    value, *extra = lines
    if value.startswith(("'", '"')):
        value = re.sub(r"\s+#.*$", "", value).strip()
        if len(value) < 2 or value[-1] != value[0]:
            raise Blocked(f"Unclosed applyTo quote in {path}")
    if extra and not value and all(line.startswith("- ") for line in extra):
        items = [_scalar(line[2:]) for line in extra]
    elif not extra:
        value = _scalar(value)
        if value.startswith("[") and value.endswith("]"):
            value = value[1:-1]
        items = [_scalar(item) for item in re.split(r",(?![^{}]*\})", value)]
    else:
        items = []
    patterns = []
    for item in items:
        match = re.fullmatch(r"([^{}]*)\{([^{}]+)\}([^{}]*)", item)
        if match:
            before, choices, after = match.groups()
            patterns.extend(before + choice.strip() + after for choice in choices.split(","))
        else:
            patterns.append(item)
    try:
        if not patterns or any(re.search(r"""[{}\[\]'"]""", p) or p.count("**") > 3
                               or p.startswith(("|", ">", "&", "!<")) for p in patterns):
            raise Blocked()
        return path_patterns(patterns)
    except Blocked as error:
        raise Blocked(f"Unsupported applyTo in {path}. Use quoted repo-relative globs such as "
                      '"**/*.cpp,**/*.h"') from error


def _skill(path):
    return "/skills/" in "/" + path and path.endswith("/skill.md")


class Guidance:
    def __init__(self, snapshot):
        self.snapshot = snapshot
        self.agents = {}
        self.rules = {}
        self.skills = {}
        self.manual = []
        self.disabled = set()
        self.global_files = []
        self.paths = set()
        modular = []
        for path in sorted(snapshot.entries):
            key = path.casefold()
            if key.rpartition("/")[2] == "agents.md":
                self.agents[key.rpartition("/")[0]] = path
            elif key == ".github/copilot-instructions.md":
                self.global_files.append(path)
            elif key.endswith(".instructions.md") or _skill(key):
                modular.append(path)
            else:
                continue
            if snapshot.canonical[key] != path:
                raise Blocked(f"Ambiguous case for repository guidance {path}")
            self.paths.add(path)
        snapshot.preload(modular)
        for path in modular:
            meta = _metadata(snapshot.read(path), path)
            if _skill(path.casefold()):
                disabled = _scalar(meta.get("disable-model-invocation", ["false"])[0]).casefold()
                if disabled != "false":
                    self.manual.append(path)
                    self.disabled.add(path)
                    continue
                description = " ".join(meta.get("description", []))
                self.skills[path] = _scalar(description.lstrip(">| "))[:240]
            elif "applyto" in meta:
                self.rules[path] = _patterns(meta["applyto"], path)
            else:
                self.manual.append(path)

    def scope(self, targets, reads=()):
        """Return exact matches per path, including files a ticket proposes to create."""
        instructions = {path: [] for path in self.global_files}
        if "" in self.agents:
            instructions[self.agents[""]] = []
        for path, patterns in self.rules.items():
            if patterns in (["**"], ["**/*"]):
                instructions[path] = []
        for target in dict.fromkeys(targets):
            for path in self.global_files:
                instructions[path].append(target)
            if "" in self.agents:
                instructions[self.agents[""]].append(target)
            folder = ""
            for part in target.casefold().split("/")[:-1]:
                folder = f"{folder}/{part}" if folder else part
                if folder in self.agents:
                    instructions.setdefault(self.agents[folder], []).append(target)
            for path, patterns in self.rules.items():
                if match_path(target, patterns):
                    instructions.setdefault(path, []).append(target)
        return {"instructions": instructions, "skills": list(dict.fromkeys(p for p in reads if p in self.skills))}

    def check_reads(self, reads):
        for path in reads:
            if path in self.disabled:
                raise Blocked(f"{path} is a manual skill. Remove it from automatic read requests")

    def materialize(self, scope):
        paths = [*scope["instructions"], *scope["skills"]]
        self.snapshot.preload(paths)
        files = {p: self.snapshot.read(p) for p in paths}
        if size(files) > self.snapshot.max_context:
            raise Blocked("Applicable repository guidance exceeds max_context_chars. Narrow the ticket scope")
        return {**scope, "files": files}

    def catalog(self, terms):
        ranked = sorted(self.skills, key=lambda p: -sum(t in (p + " " + self.skills[p]).casefold() for t in terms))
        return {"agents": len(self.agents), "rules": len(self.rules), "skills": len(self.skills),
                "agent_paths": list(self.agents.values())[:20], "rule_paths": list(self.rules)[:20],
                "available_skills": {p: self.skills[p] for p in ranked[:20]},
                "manual_count": len(self.manual), "manual_only": self.manual[:12]}


def size(files):
    return sum(len(value or "") for value in files.values())
