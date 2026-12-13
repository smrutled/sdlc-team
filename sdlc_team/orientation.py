"""Bounded, deterministic orientation over the file names in one Git tree."""
import json
import re
from collections import Counter

from .common import expand_focus_patterns, is_glob_pattern
from .guidance import Guidance
from .repository import NOISY_DIRS


NOISE = NOISY_DIRS | {"build", "out", "generated", "vendor", "third_party", "thirdparty", "external", "_deps"}
BUILD = {"cmakelists.txt", "cmakepresets.json", "directory.build.props", "makefile", "meson.build"}
DOCS = {"readme.md", "contributing.md", "architecture.md", "building.md", "testing.md", "coding-standards.md"}


class Orientation:
    def __init__(self, snapshot, focus, goal="", writes=()):
        self.guidance = Guidance(snapshot)
        self.focus = expand_focus_patterns(focus, sorted(snapshot.entries))
        self.explicit = list(dict.fromkeys(
            [p for p in focus if not is_glob_pattern(p) and p in self.focus]
            + [p for p in writes if not is_glob_pattern(p)]))
        terms = list(dict.fromkeys(re.findall(r"[a-z0-9_]{3,}", goal.casefold())))[:24]
        directories = Counter()
        nearby = {p.rpartition("/")[0].casefold() for p in self.explicit if "/" in p}
        exact = set(self.explicit)
        selected = set(self.focus)
        groups = {"build": [], "documentation": [], "tests": []}
        ranked = []
        for path in snapshot.entries:
            key = path.casefold()
            parts = key.split("/")
            name = parts[-1]
            if len(parts) > 1:
                directories[parts[0]] += 1
            group = None
            if name in BUILD or name.endswith((".sln", ".slnx", ".vcxproj", ".csproj", ".cmake")):
                group = "build"
            elif name in DOCS:
                group = "documentation"
            elif re.search(r"(^|[./_-])tests?([./_-]|$)|tests?\.", key):
                group = "tests"
            noise = not NOISE.isdisjoint(parts[:-1])
            hits = sum(term in key for term in terms)
            priority = (path not in exact, noise, path not in selected, -hits,
                        key.rpartition("/")[0] not in nearby, not group, len(parts), path)
            ranked.append((priority, path, group))
        ranked.sort()
        self.inventory = {"paths": [], "total": len(ranked)}
        remaining = snapshot.max_inventory
        self.optional = []
        for _, path, group in ranked:
            if remaining > 0:
                remaining -= len(json.dumps(path, ensure_ascii=False).encode()) + 2
                if remaining >= 0:
                    self.inventory["paths"].append(path)
            if group and len(groups[group]) < 10:
                groups[group].append(path)
            if (path in selected and path not in exact and path not in self.guidance.paths
                    and len(self.optional) < 32):
                self.optional.append(path)
        self.summary = {"indexed": len(ranked), "skipped_nonportable": snapshot.skipped,
                        "inventory_shown": len(self.inventory["paths"]),
                        "largest_directories": dict(directories.most_common(12)), **groups}
        self.catalog = self.guidance.catalog(terms)

    def preview(self):
        targets = list(dict.fromkeys([*self.explicit, *self.optional]))
        scope = self.guidance.scope(targets)
        self.guidance.materialize(scope)
        return {**self.summary, "catalog": self.catalog, "sampled_focus": targets,
                "focus_matches": len(self.focus), "applicable_instructions": scope["instructions"],
                "suggested_paths": self.inventory["paths"][:12]}
