"""Create a disposable example Git repository at a new path."""

import argparse
import subprocess
from pathlib import Path


FILES = {
    "numbers_tool.py": '"""Integer helpers."""\n\n\ndef double(value):\n    return 2 * value\n',
    "text_tool.py": '"""Text helpers."""\n\n\ndef strip_spaces(text):\n    return text.strip()\n',
    "test_numbers.py": 'import unittest\n\nfrom numbers_tool import double\n\n\nclass NumberTests(unittest.TestCase):\n    def test_double(self):\n        self.assertEqual(double(2), 4)\n',
    "test_text.py": 'import unittest\n\nfrom text_tool import strip_spaces\n\n\nclass TextTests(unittest.TestCase):\n    def test_strip_spaces(self):\n        self.assertEqual(strip_spaces("  a  "), "a")\n',
    ".gitignore": "__pycache__/\n",
    ".gitattributes": "* text=auto eol=lf\n",
}


def _copy_tree(source_root: Path, dest_root: Path):
    for source in source_root.rglob("*"):
        relative = source.relative_to(source_root)
        if relative.parts[0] == "build":
            continue
        target = dest_root / relative
        if source.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        elif source.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(source.read_bytes())


def create_demo(path, scenario="utilities"):
    path.mkdir(parents=True)
    if scenario == "tideglass":
        _copy_tree(Path(__file__).with_name("tideglass") / "game", path)
        # Introduce two independent regressions only in the disposable checkout.
        for source, correct, broken in (
            ("sail.cpp", "if (water[y][x] == '*')", "if (water[y][x] == '*' && water[y + dy][x + dx] == '#')"),
            ("history.cpp", "history.push_back(before)", "history.push_back(current)"),
        ):
            target = path / "src" / source
            content = target.read_text(encoding="utf-8")
            if content.count(correct) != 1:
                raise ValueError(f"Tideglass regression setup needs updating for {source}")
            target.write_text(content.replace(correct, broken), encoding="utf-8", newline="\n")
    elif scenario in {"game", "desktop"}:
        _copy_tree(Path(__file__).with_name(scenario) / "starter", path)
    else:
        for name, content in FILES.items():
            (path / name).write_text(content, encoding="utf-8", newline="\n")
    subprocess.run(["git", "init", "-b", "main", "--quiet"], cwd=path, check=True)
    subprocess.run(["git", "add", "--all"], cwd=path, check=True)
    subprocess.run(["git", "-c", "user.name=SDLC Demo", "-c", "user.email=demo@localhost",
                    "-c", "commit.gpgsign=false", "commit", "--quiet", "-m", "Demo baseline"], cwd=path, check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--scenario", choices=("utilities", "game", "desktop", "tideglass"), default="utilities")
    args = parser.parse_args()
    create_demo(args.path, args.scenario)
