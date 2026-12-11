import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, OpenerDirector, ProxyHandler, HTTPHandler, HTTPSHandler

from .common import Blocked, write_json


def json_reply(raw):
    raw = raw.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*\n(.*?)\n```", raw, re.IGNORECASE | re.DOTALL)
    result = json.loads(fenced[1] if fenced else raw)
    if not isinstance(result, dict):
        raise Blocked("The model must return one JSON object")
    return result


class LocalModel:
    def __init__(self, args):
        if not args.model or not args.endpoint:
            raise Blocked("The local provider requires --model and --endpoint")
        endpoint = urlsplit(args.endpoint)
        if endpoint.scheme not in {"http", "https"} or not endpoint.hostname or endpoint.username or endpoint.query or endpoint.fragment:
            raise Blocked("Expected an HTTP(S) endpoint URL without user info, query or fragment")
        self.url = args.endpoint.rstrip("/") + "/chat/completions"
        self.model = args.model
        self.timeout = args.model_timeout
        self.reasoning = args.reasoning_effort
        self.token = os.getenv("SDLC_LOCAL_API_KEY")

    def complete(self, role, payload):
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": role}, {"role": "user", "content": payload}],
            "response_format": {"type": "json_object"},
            "max_tokens": 8000,
            "temperature": 0.2,
        }
        if self.reasoning:
            body["reasoning_effort"] = self.reasoning
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        request = Request(self.url, json.dumps(body).encode("utf-8"), headers=headers)
        # Send requests only to the configured endpoint, without redirects or OS proxies.
        opener = OpenerDirector()
        for handler in (ProxyHandler({}), HTTPHandler(), HTTPSHandler()):
            opener.add_handler(handler)
        try:
            with opener.open(request, timeout=self.timeout) as response:
                if response.status != 200:
                    raise Blocked(f"Local model returned HTTP {response.status}")
                raw = response.read(2_000_001)
                if len(raw) > 2_000_000:
                    raise Blocked("Local model response exceeded 2 MB")
                data = json.loads(raw)
            choice = data["choices"][0]
            content = choice["message"]["content"]
            if choice.get("finish_reason") != "stop" or not isinstance(content, str) or not content.strip():
                raise Blocked("Local model did not finish with a complete text response")
            return content
        except HTTPError as error:
            raise Blocked(f"Local model returned HTTP {error.code}") from error
        except (URLError, OSError, ValueError, KeyError, IndexError, TypeError) as error:
            raise Blocked(f"Local model request failed at {self.url}: {error}") from error


class CopilotModel:
    def __init__(self, args, run_dir):
        executable = shutil.which(args.copilot_exe)
        if not executable or (os.name == "nt" and Path(executable).suffix.lower() != ".exe"):
            raise Blocked("Copilot CLI executable not found. Set --copilot-exe to its full path")
        if args.model and ("/" in args.model or not re.fullmatch(r"[a-zA-Z0-9._-]+", args.model)):
            raise Blocked("Use a Copilot subscription model ID from /model, or omit --model")
        self.cwd = run_dir / "copilot"
        self.cwd.mkdir()
        config = self.cwd / "empty-providers.json"
        write_json(config, {"providers": [], "models": []})
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith("COPILOT_PROVIDER") and key not in {
                        "COPILOT_MODEL", "COPILOT_OFFLINE", "COPILOT_SKILLS_DIRS",
                        "COPILOT_CUSTOM_INSTRUCTIONS_DIRS", "COPILOT_PLAN_THEN_AUTOPILOT",
                    }}
        self.env.update(COPILOT_PROVIDERS_CONFIG=str(config), COPILOT_ALLOW_ALL="false",
                        COPILOT_ASSISTED_APPROVAL="false", COPILOT_AUTO_UPDATE="false")
        if args.copilot_home:
            self.env["COPILOT_HOME"] = str(Path(args.copilot_home).resolve())
        self.timeout = args.model_timeout
        self.command = [str(Path(executable).resolve()), "--silent", "--no-color", "--no-auto-update",
                        "--no-ask-user", "--no-custom-instructions", "--disable-builtin-mcps",
                        "--disable-mcp-server=computer-use", "--available-tools=glob", "--deny-tool=read",
                        "--deny-tool=write", "--deny-tool=shell", "--deny-tool=url", "--deny-tool=memory",
                        "--sync-session=off"]
        # Explicit model selection also prevents a saved custom model becoming the default.
        self.command += [f"--model={args.model or 'auto'}"]

    def complete(self, role, payload):
        # Use stdin to avoid the Windows command-line length limit. Neutralize @-mentions in data.
        prompt = role + "\n\nInput (JSON data):\n" + payload.replace("@", r"\u0040")
        try:
            result = subprocess.run(self.command, cwd=self.cwd, env=self.env, input=prompt, encoding="utf-8",
                                    errors="replace", capture_output=True, timeout=self.timeout, check=False)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise Blocked(f"Copilot CLI could not complete the request: {error}") from error
        if result.returncode:
            detail = (result.stderr.strip() or result.stdout.strip())[-1800:]
            raise Blocked(f"Copilot CLI exited {result.returncode}. {detail}")
        return result.stdout
