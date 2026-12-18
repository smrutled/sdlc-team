import json
import os
import re
import shutil
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Timer
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, OpenerDirector, ProxyHandler, HTTPHandler, HTTPSHandler

from .common import Blocked, read_json, write_json


DEFAULT_MODEL = "gpt-6-luna"
COPILOT_MODEL_ID = re.compile(r"(?:gpt-|mai-code-|gemini-|o[134](?:-|$))[a-z0-9._-]{0,160}")
EXCLUDED = re.compile(r"claude|anthropic|haiku|sonnet|opus|^(auto|fusion)$", re.I)
COPILOT_REASONING_LEVELS = {"none", "minimal", "low", "medium", "high", "xhigh", "max"}
LEADING_THINK_BLOCK = re.compile(r"\A(?:\s*<think>.*?</think>)+", re.IGNORECASE | re.DOTALL)


@dataclass(frozen=True)
class Completion:
    text: str
    model: str | None
    skills: tuple[str, ...] = ()
    session_id: str | None = None


class TruncatedReply(Blocked):
    def __init__(self, content, *, reasoning="", usage=None):
        detail = "The model reached its output limit before finishing the JSON response"
        if (not isinstance(content, str) or not content.strip()) and reasoning:
            detail += " (exhausted budget during reasoning before emitting JSON)"
        super().__init__(detail)
        self.content = content if isinstance(content, str) else ""
        self.used_reasoning = bool(reasoning)


def _unique_fields(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise Blocked(f"Duplicate JSON field {key[:80]!r}. Return each field exactly once")
        value[key] = item
    return value


def json_reply(raw):
    text = LEADING_THINK_BLOCK.sub("", raw).strip()
    fenced = re.fullmatch(r"```(?:json)?\s*\n(.*?)\n```", text, re.IGNORECASE | re.DOTALL)
    candidate = fenced[1].strip() if fenced else text
    try:
        result = json.loads(candidate, object_pairs_hook=_unique_fields)
    except json.JSONDecodeError:
        # Tolerate prose around one object, never pick one of several proposed answers.
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            raise
        result = json.loads(text[start:end + 1], object_pairs_hook=_unique_fields)
    if not isinstance(result, dict):
        raise Blocked("The model must return one JSON object")
    return result


def local_base_url(url):
    message = "Enter an HTTP(S) model URL without credentials, a query, or a fragment"
    try:
        endpoint = urlsplit(url)
        port = endpoint.port
    except ValueError as error:
        raise Blocked(message) from error
    if (endpoint.scheme not in {"http", "https"} or not endpoint.hostname or endpoint.username is not None
            or endpoint.query or endpoint.fragment or port == 0):
        raise Blocked(message)
    return url.rstrip("/")


def local_endpoints(value):
    if not value:
        return []
    raw_items = [value] if isinstance(value, str) else list(value)
    urls = []
    for item in raw_items:
        if not isinstance(item, str):
            raise Blocked("Local endpoints must be URL strings")
        for piece in item.split(","):
            piece = piece.strip()
            if piece:
                urls.append(local_base_url(piece))
    return list(dict.fromkeys(urls))


def local_json(url, timeout, body=None):
    headers = {"Accept": "application/json"}
    token = os.getenv("SDLC_LOCAL_API_KEY")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if body is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(body).encode("utf-8")
    request = Request(url, data=body, headers=headers)
    # Send requests only to the configured endpoint, without redirects or OS proxies.
    opener = OpenerDirector()
    for handler in (ProxyHandler({}), HTTPHandler(), HTTPSHandler()):
        opener.add_handler(handler)
    try:
        with opener.open(request, timeout=timeout) as response:
            if response.status != 200:
                raise Blocked(f"Local model returned HTTP {response.status}")
            raw = response.read(4_000_001)
            if len(raw) > 4_000_000:
                raise Blocked("Local model response exceeded 4 MB")
            return json.loads(raw)
    except HTTPError as error:
        raise Blocked(f"Local model returned HTTP {error.code}") from error
    except TimeoutError as error:
        raise Blocked(f"Local model timed out after {timeout}s at {url}") from error
    except (URLError, OSError, ValueError) as error:
        if isinstance(getattr(error, "reason", None), TimeoutError) or "timed out" in str(error).lower():
            raise Blocked(f"Local model timed out after {timeout}s at {url}") from error
        raise Blocked(f"Local model request failed at {url}: {error}") from error


def local_model_ids(endpoint):
    response = local_json(local_base_url(endpoint) + "/models", timeout=8)
    records = response.get("data") if isinstance(response, dict) else None
    if not isinstance(records, list):
        raise Blocked("The server did not return a model list")
    ids = (item.get("id") for item in records if isinstance(item, dict))
    return list(dict.fromkeys(model for model in ids if isinstance(model, str) and model.strip()
                              and not EXCLUDED.search(model.strip())))


class LocalModel:
    def __init__(self, args):
        configured = getattr(args, "endpoints", None) or getattr(args, "endpoint", None)
        endpoints = local_endpoints(configured)
        if not args.model or not endpoints:
            raise Blocked("The local provider requires --model and at least one --endpoint")
        self.urls = [url + "/chat/completions" for url in endpoints]
        self.url = self.urls[0]
        self.model = args.model
        validate_local_model(self.model)
        self.timeout = args.model_timeout
        self.reasoning = args.reasoning_effort
        self.max_output_tokens = args.max_output_tokens or 12000
        self._lock = threading.Lock()
        self._in_flight = [0] * len(self.urls)
        self._cursor = 0

    def _acquire_endpoint(self, excluded=()):
        with self._lock:
            candidates = [i for i in range(len(self.urls)) if i not in excluded]
            if not candidates:
                return None
            # Pick least-in-flight endpoint, breaking ties via round-robin cursor.
            order = sorted(candidates, key=lambda idx: (self._in_flight[idx], (idx - self._cursor) % len(self.urls)))
            chosen = order[0]
            self._in_flight[chosen] += 1
            self._cursor = (chosen + 1) % len(self.urls)
            return chosen

    def _release_endpoint(self, index):
        with self._lock:
            self._in_flight[index] = max(0, self._in_flight[index] - 1)

    def complete(self, role, payload, *, model=None, reasoning_effort=None):
        validate_local_model(model or self.model)
        body = {
            "model": model or self.model,
            "messages": [{"role": "system", "content": role}, {"role": "user", "content": payload}],
            "response_format": {"type": "json_object"},
            "max_tokens": self.max_output_tokens,
            "temperature": 0.2,
        }
        effort = reasoning_effort if reasoning_effort is not None else self.reasoning
        if effort == "none":
            body["chat_template_kwargs"] = {"enable_thinking": False}
        elif effort:
            body["reasoning_effort"] = effort
        tried = []
        last_error = None
        while len(tried) < len(self.urls):
            index = self._acquire_endpoint(excluded=tried)
            if index is None:
                break
            url = self.urls[index]
            try:
                data = local_json(url, self.timeout, body)
                break
            except Blocked as error:
                last_error = error
                tried.append(index)
                # Do not silently burn another full timeout cycle on a read timeout or 4xx error.
                msg = str(error)
                if "timed out" in msg or "HTTP 4" in msg or len(tried) >= len(self.urls):
                    raise
            finally:
                self._release_endpoint(index)
        else:
            raise last_error or Blocked("No healthy local model endpoints available")

        try:
            choice = data["choices"][0]
            message = choice["message"]
            content = message.get("content")
            reasoning = message.get("reasoning_content") or ""
            if choice.get("finish_reason") == "length":
                raise TruncatedReply(content, reasoning=reasoning, usage=data.get("usage"))
            if choice.get("finish_reason") != "stop" or not isinstance(content, str) or not content.strip():
                reason = choice.get("finish_reason")
                raise Blocked(f"Local model did not return complete text (finish reason: {reason!r})")
            reported = data.get("model")
            if reported is not None:
                validate_local_model(reported)
            return Completion(content, reported if isinstance(reported, str) else None)
        except (KeyError, IndexError, TypeError, AttributeError) as error:
            raise Blocked(f"Local model returned an invalid completion from {url}") from error


def validate_copilot_model(model):
    if not isinstance(model, str) or not COPILOT_MODEL_ID.fullmatch(model) or EXCLUDED.search(model):
        raise Blocked("Use a fixed Copilot subscription model ID from /model (GPT, o-series, MAI Code or Gemini). "
                      "Choose a supported preset in advanced setup.")


def validate_local_model(model):
    if not isinstance(model, str) or EXCLUDED.search(model.strip()):
        raise Blocked("Use a specific permitted local model")


def check_cli_settings(env, *, chat=False):
    home = Path(env.get("COPILOT_HOME") or Path.home() / ".copilot")
    path = home / "settings.json"
    if not path.is_file():
        return
    settings = read_json(path)
    if not isinstance(settings, dict) or settings.get("continueOnAutoMode"):
        raise Blocked("Disable continueOnAutoMode in Copilot CLI settings before starting SDLC Team")
    if chat:
        if settings.get("planModel"):
            validate_copilot_model(settings["planModel"])
        agents = settings.get("subagents", {})
        if isinstance(agents, dict) and isinstance(agents.get("agents"), dict):
            for config in agents["agents"].values():
                if isinstance(config, dict) and config.get("model") not in (None, "inherit"):
                    validate_copilot_model(config["model"])


def validate_copilot_reasoning_effort(level):
    if level not in COPILOT_REASONING_LEVELS:
        allowed = ", ".join(sorted(COPILOT_REASONING_LEVELS))
        raise Blocked(f"Invalid Copilot reasoning effort {level!r}. Use one of: {allowed}")


def copilot_subscription_env(directory):
    config = directory / "empty-providers.json"
    write_json(config, {"providers": [], "models": []})
    env = {key: value for key, value in os.environ.items()
           if not key.startswith("COPILOT_PROVIDER") and key not in {
               "COPILOT_MODEL", "COPILOT_OFFLINE", "SDLC_TEAM_CHIEF",
               "COPILOT_CUSTOM_INSTRUCTIONS_DIRS", "COPILOT_PLAN_THEN_AUTOPILOT",
           }}
    env.update(COPILOT_PROVIDERS_CONFIG=str(config), COPILOT_ALLOW_ALL="false",
               COPILOT_ASSISTED_APPROVAL="false", COPILOT_AUTO_UPDATE="false")
    return env


def acp_request(process, request_id, method, params):
    request = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
    process.stdin.write(json.dumps(request) + "\n")
    process.stdin.flush()
    for line in process.stdout:
        try:
            reply = json.loads(line)
        except ValueError:
            continue
        if isinstance(reply, dict) and reply.get("id") == request_id and "method" not in reply:
            if isinstance(reply.get("result"), dict):
                return reply["result"]
            raise Blocked("Copilot CLI rejected model discovery. Check its sign-in and access with /model.")
    raise Blocked("Copilot CLI closed or timed out while listing models. Check its sign-in and access with /model.")


def copilot_catalog(result):
    records = (result.get("models") or {}).get("availableModels") or []
    id_field = "modelId"
    for option in result.get("configOptions") or []:
        if option.get("category") == "model" or option.get("id") == "model":
            records = [item for entry in option.get("options", []) for item in entry.get("options", [entry])]
            id_field = "value"
            break

    models = {}
    for entry in records:
        model = entry.get(id_field)
        meta = entry.get("_meta") or {}
        if (not isinstance(model, str) or EXCLUDED.search(model) or not COPILOT_MODEL_ID.fullmatch(model)
                or meta.get("copilotEnablement", "enabled") != "enabled"):
            continue
        name = entry.get("name")
        models.setdefault(model, name if isinstance(name, str) and name.isprintable() else model)
    return dict(sorted(models.items(), key=lambda pair: (pair[1].casefold(), pair[0])))


def copilot_models(executable):
    # Open an empty ACP session for its catalog. No model prompt is sent.
    with TemporaryDirectory(prefix="sdlc-copilot-catalog-") as temp:
        directory = Path(temp)
        env = copilot_subscription_env(directory)
        env["COPILOT_ALLOW_PROCESS_SPAWN"] = "false"
        command = [executable, "--acp", f"--model={DEFAULT_MODEL}", "--no-auto-update", "--no-custom-instructions",
                   "--disable-builtin-mcps", "--disable-mcp-server=computer-use", "--sync-session=off"]
        try:
            with subprocess.Popen(command, cwd=directory, env=env, stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, encoding="utf-8",
                                  errors="replace") as process:
                deadline = Timer(12, process.kill)
                deadline.start()
                try:
                    acp_request(process, 1, "initialize", {"protocolVersion": 1, "clientCapabilities": {}})
                    result = acp_request(process, 2, "session/new", {"cwd": str(directory), "mcpServers": []})
                finally:
                    deadline.cancel()
                    process.kill()
                    deadline.join()
        except OSError as error:
            raise Blocked("Could not query the Copilot CLI model list. Check its installation and sign-in.") from error
    try:
        return copilot_catalog(result)
    except (AttributeError, TypeError) as error:
        raise Blocked("Copilot CLI returned an unexpected model list. Check for a CLI update or use /model.") from error


def copilot_events(output):
    # Other Unicode line separators can occur inside a JSON string.
    for line in output.split("\n"):
        try:
            event = json.loads(line)
        except ValueError:
            continue
        data = event.get("data") if isinstance(event, dict) else None
        if isinstance(data, dict):
            yield event.get("type"), data


def copilot_completion(output, requested):
    answer = None
    session_id = None
    completed_model = None
    pending = {}
    skills = []
    for event_type, data in copilot_events(output):
        if event_type == "session.start" and data.get("selectedModel") not in (None, requested):
            raise Blocked("Copilot started with a different model")
        if event_type == "session.start" and data.get("sessionId") is not None:
            value = data["sessionId"]
            if (not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", value)
                    or session_id is not None or data.get("alreadyInUse") is True):
                raise Blocked("Copilot did not identify a single independent session")
            session_id = value
        if event_type == "session.resume":
            raise Blocked("A worker unexpectedly resumed a previous Copilot session")
        # Discovery alone does not show use. Record only completed skill calls, never their contents.
        call = data.get("toolCallId")
        if isinstance(call, str) and call:
            if event_type == "tool.execution_start" and data.get("toolName") == "skill":
                arguments = data.get("arguments")
                name = arguments.get("skill") if isinstance(arguments, dict) else None
                if isinstance(name, str) and re.fullmatch(r"[\w.:-]{1,200}", name):
                    pending[call] = name
            elif event_type == "tool.execution_complete":
                name = pending.pop(call, None)
                if name and data.get("success") is True and name not in skills:
                    skills.append(name)
        if event_type == "session.error":
            detail = str(data.get("message", "Unknown session error"))[-1800:]
            raise Blocked(f"Copilot CLI session failed. {detail}")
        if event_type == "model.call_final_result":
            if data.get("isByok") is True:
                raise Blocked("Copilot reported a custom provider in subscription mode")
            if isinstance(data.get("model"), str):
                completed_model = data["model"]
                if completed_model != requested:
                    raise Blocked(f"Copilot requested {requested!r}, but reported {completed_model!r}")
        if (event_type == "assistant.message" and data.get("phase") in (None, "final_answer")
                and not data.get("toolRequests") and isinstance(data.get("content"), str)):
            if data.get("phase") == "final_answer" or not answer or answer.get("phase") is None:
                answer = data
    if answer is None:
        raise Blocked("Copilot CLI did not return a final answer event")
    reported = completed_model or answer.get("model")
    if reported != requested:
        raise Blocked(f"Copilot requested {requested!r}, but reported {reported!r}. Check model access with /model")
    if answer.get("model") and answer["model"] != requested:
        raise Blocked(f"Copilot requested {requested!r}, but the final answer reported {answer['model']!r}")
    return Completion(answer["content"], reported if isinstance(reported, str) else None, tuple(skills), session_id)


class CopilotModel:
    def __init__(self, args, run_dir):
        executable = find_copilot(args.copilot_exe)
        if not executable:
            raise Blocked("Copilot CLI executable not found. Set --copilot-exe to its full path")
        self.model = args.model or DEFAULT_MODEL
        validate_copilot_model(self.model)
        self.reasoning = getattr(args, "reasoning_effort", None)
        if self.reasoning:
            validate_copilot_reasoning_effort(self.reasoning)
        self.cwd = run_dir / "copilot"
        self.cwd.mkdir()
        self.env = copilot_subscription_env(self.cwd)
        if args.copilot_home:
            self.env["COPILOT_HOME"] = str(Path(args.copilot_home).resolve())
        self.timeout = args.model_timeout
        self.command = [str(Path(executable).resolve()), "--silent", "--output-format=json", "--no-color", "--no-auto-update",
                        "--no-ask-user", "--no-custom-instructions", "--disable-builtin-mcps",
                        "--disable-mcp-server=computer-use", "--available-tools=glob",
                        "--deny-tool=read",
                        "--deny-tool=write", "--deny-tool=shell", "--deny-tool=url", "--deny-tool=memory",
                        "--sync-session=off"]
        self.worker_skills = getattr(args, "worker_skills", False)
        self.command.append("--available-tools=skill" if self.worker_skills else "--deny-tool=skill")

    def complete(self, role, payload, *, model=None, reasoning_effort=None, session_name=None):
        requested = model or self.model
        validate_copilot_model(requested)
        effort = reasoning_effort if reasoning_effort is not None else getattr(self, "reasoning", None)
        cmd = [*self.command, f"--model={requested}"]
        if session_name:
            cmd.append(f"--name={session_name}")
        if effort:
            validate_copilot_reasoning_effort(effort)
            cmd.append(f"--reasoning-effort={effort}")
        if self.env is not None:
            check_cli_settings(self.env)
        # Use stdin to avoid the Windows command-line length limit. Neutralize @-mentions in data.
        prompt = role + "\n\nInput (JSON data):\n" + payload.replace("@", r"\u0040")
        try:
            result = subprocess.run(cmd, cwd=self.cwd, env=self.env, input=prompt, encoding="utf-8",
                                    errors="replace", capture_output=True, timeout=self.timeout, check=False)
        except subprocess.TimeoutExpired as error:
            raise Blocked(f"Copilot CLI timed out after {self.timeout}s waiting for {requested}. "
                          "Retry or increase --model-timeout.") from error
        except OSError as error:
            raise Blocked(f"Copilot CLI could not complete the request: {error}") from error
        if result.returncode:
            messages = [data["message"] for event_type, data in copilot_events(result.stdout)
                        if event_type == "session.error" and isinstance(data.get("message"), str)]
            detail = (messages[-1] if messages else result.stderr.strip())[-1800:]
            raise Blocked(f"Copilot CLI exited {result.returncode}. {detail}".rstrip())
        response = copilot_completion(result.stdout, requested)
        if response.skills and not self.worker_skills:
            raise Blocked("Copilot reported a skill call while worker skills were disabled")
        return response


def find_copilot(command="copilot"):
    executable = shutil.which(command)
    if executable and (os.name != "nt" or Path(executable).suffix.lower() == ".exe"):
        return str(Path(executable).resolve())
    if os.name == "nt" and command in {"copilot", "copilot.exe"}:
        candidates = [
            Path(os.environ.get("LOCALAPPDATA", "")) / "GitHubCopilotCLI" / "copilot.exe",
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "GitHub Copilot CLI" / "copilot.exe",
            Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links" / "copilot.exe",
        ]
        for candidate in candidates:
            if candidate.is_file():
                return str(candidate.resolve())
    return None
