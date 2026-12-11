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


def create_demo(path, scenario="utilities"):
    path.mkdir(parents=True)
    if scenario == "game":
        for source in (Path(__file__).with_name("game") / "starter").iterdir():
            if source.is_file():
                (path / source.name).write_bytes(source.read_bytes())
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
    parser.add_argument("--scenario", choices=("utilities", "game"), default="utilities")
    args = parser.parse_args()
    create_demo(args.path, args.scenario)
