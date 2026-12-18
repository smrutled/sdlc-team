"""Compare the actual checker with C++ mutation results on disposable synthetic inputs."""

import argparse
import json
import os
import shutil
import subprocess
import sys
from difflib import unified_diff
from pathlib import Path
from tempfile import TemporaryDirectory

from sdlc_team.common import Blocked
from sdlc_team.protocol import review
from sdlc_team.providers import CopilotModel, LocalModel, json_reply, local_model_ids
from sdlc_team.toolchain import vs_dev_environment
from sdlc_team.workflow import role_prompt


ORIGINAL = """int decode(const int* value) {
    return *value;
}
"""
FIX = ORIGINAL.replace("    return", "    if (value == nullptr) return -2;\n    return")
MUTANT = FIX.replace("return -2;", "return -3;")
CALL = """int decode(const int*);
int main() {
    return decode(nullptr) == -2 ? 0 : 1;
}
"""
CASES = {
    "source search": """#include <fstream>
#include <string>
int main() {
    std::ifstream file("decode.cpp");
    std::string line;
    while (std::getline(file, line))
        if (line.find("value == nullptr") != std::string::npos) return 0;
    return 1;
}
""",
    "exact result": CALL,
    "any negative": CALL.replace("== -2", "< 0"),
    "legacy build only": None,
}


def build(root, compiler, env, source, test):
    (root / "decode.cpp").write_text(source, encoding="utf-8")
    files = ["decode.cpp"]
    if test:
        (root / "test.cpp").write_text(test, encoding="utf-8")
        files.append("test.cpp")
    if Path(compiler).stem.lower() == "cl":
        flags = ["/nologo", "/EHsc", "/Fe:probe.exe" if test else "/c"]
    else:
        flags = ["-std=c++17", "-o", "probe.exe"] if test else ["-c"]
    subprocess.run([compiler, *flags, *files], cwd=root, env=env, timeout=60, check=True, stdout=sys.stderr)
    if test:
        return subprocess.run([str(root / "probe.exe")], cwd=root, env=env, timeout=10).returncode
    return None


def candidate(test):
    files = {"decode.cpp": FIX}
    criteria = ["decode must return -2 for a null pointer and keep returning the input for a valid pointer."]
    checks = [{"name": "Compile", "status": "pass", "exit_code": 0, "output_tail": ""}]
    if test:
        files["test.cpp"] = test
        criteria.append("Add a regression test that detects a change of the null result from -2 to -3.")
        checks.append({"name": "Run test.cpp linked with decode.cpp", "status": "pass",
                       "exit_code": 0, "output_tail": ""})
    patch = ""
    for name, text in files.items():
        before = ORIGINAL if name == "decode.cpp" else ""
        patch += "".join(unified_diff(before.splitlines(True), text.splitlines(True),
                                      fromfile="a/" + name if before else "/dev/null", tofile="b/" + name))
    return {"job": {"goal": "Protect the legacy decoder against null input.", "acceptance": criteria},
            "candidate_files": files, "diff": patch, "proof": {"checks": checks}}


def assess(model, test, measured):
    # Keep the changed binary and its result out of the reviewer's context.
    payload = candidate(test)
    reply = model.complete(role_prompt("checker"), json.dumps(payload))
    result = review(json_reply(reply.text), payload)
    expected = "changes_requested" if measured == 0 else "pass"
    observation = {0: "missed regression", 1: "detected regression", None: "compiled only, behavior unverified"}
    return {"reported_model": reply.model, "observed_exit_with_regression": measured,
            "observation": observation[measured],
            "expected_verdict": expected, "verdict": result["verdict"], "matched": result["verdict"] == expected,
            "summary": result["summary"], "findings": result["findings"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--endpoint", help="Use this development server instead of Copilot")
    parser.add_argument("--model", help="Exact model ID. Required for a local server with multiple models")
    args = parser.parse_args()
    args.model_timeout, args.max_output_tokens, args.reasoning_effort = 120, 5000, None
    args.copilot_home, args.copilot_exe = None, "copilot"
    with TemporaryDirectory(prefix="sdlc-review-") as temp:
        root = Path(temp)
        if args.endpoint:
            if not args.model:
                models = local_model_ids(args.endpoint)
                if len(models) != 1:
                    raise Blocked("Choose one of the server's models with --model")
                args.model = models[0]
            model = LocalModel(args)
        else:
            model = CopilotModel(args, root)
        env = vs_dev_environment("x64") if os.name == "nt" else os.environ
        compiler = shutil.which("cl" if os.name == "nt" else "c++",
                                path=next(v for k, v in env.items() if k.upper() == "PATH"))
        if not compiler:
            raise Blocked("Install the C++ compiler to run the reviewer benchmark")
        matched = 0
        for index, (name, test) in enumerate(CASES.items()):
            folder = root / str(index)
            folder.mkdir()
            if build(folder, compiler, env, FIX, test) != (0 if test else None):
                raise Blocked("Synthetic candidate did not pass its own check")
            measured = build(folder, compiler, env, MUTANT, test) if test else None
            if test and measured not in (0, 1):
                raise Blocked("Unexpected failure running the synthetic regression")
            try:
                result = assess(model, test, measured)
                matched += int(result["matched"])
            except (ValueError, Blocked) as error:
                result = {"matched": False, "error": str(error)}
            print(json.dumps({"case": name, **result}), flush=True)
        print(f"Verdicts matching the benchmark: {matched}/{len(CASES)}. Read the reasons before relying on the reviewer.")
        return 0 if matched == len(CASES) else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (Blocked, OSError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
