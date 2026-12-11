import asyncio
import json
import os
import re
from contextlib import AsyncExitStack
from urllib.parse import urlsplit

from .common import Blocked, read_json, string, strings, write_json


def config_values(values):
    if not isinstance(values, dict) or not all(isinstance(value, str) for value in values.values()):
        raise Blocked("MCP env and headers must map names to strings")
    result = {}
    for name, value in values.items():
        variable = re.fullmatch(r"\$\{([a-zA-Z_][a-zA-Z_0-9]*)\}", value)
        if variable:
            value = os.getenv(variable[1])
            if value is None:
                raise Blocked(f"Set environment variable {variable[1]} before connecting to MCP")
        result[name] = value
    return result


async def access_mcp(config, tool=None, arguments=None):
    try:
        import httpx
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.sse import sse_client
        from mcp.client.stdio import stdio_client
        from mcp.client.streamable_http import streamable_http_client
    except ImportError as error:
        raise Blocked("Install the optional MCP adapter with python -m pip install -r requirements-mcp.txt") from error

    async with asyncio.timeout(60), AsyncExitStack() as stack:
        transport = config.get("type", "stdio")
        if transport in ("stdio", "local"):
            stdio = StdioServerParameters(command=string(config.get("command")), args=strings(config.get("args", [])),
                                          env=config_values(config.get("env", {})), cwd=config.get("cwd"))
            streams = await stack.enter_async_context(stdio_client(stdio))
        elif transport in ("http", "sse"):
            url = string(config.get("url"))
            parsed = urlsplit(url)
            if parsed.scheme not in {"https", "http"} or not parsed.hostname or parsed.username:
                raise Blocked("Expected an MCP HTTP(S) URL without credentials in the URL")
            headers = config_values(config.get("headers", {}))
            if transport == "http":
                client = await stack.enter_async_context(httpx.AsyncClient(headers=headers, follow_redirects=False))
                streams = await stack.enter_async_context(streamable_http_client(url, http_client=client))
            else:
                streams = await stack.enter_async_context(sse_client(url, headers=headers))
        else:
            raise Blocked(f"Unsupported MCP transport {transport!r}")
        session = await stack.enter_async_context(ClientSession(*streams[:2]))
        await session.initialize()
        if tool:
            allowed = config.get("tools", ["*"])
            if "*" not in allowed and tool not in allowed:
                raise Blocked(f"Tool {tool!r} is not enabled in the chosen MCP config")
            return await session.call_tool(tool, arguments=arguments)
        tools = []
        cursor = None
        while True:
            page = await session.list_tools(cursor=cursor)
            tools.extend({"name": tool.name, "description": tool.description, "inputSchema": tool.inputSchema}
                         for tool in page.tools)
            cursor = page.nextCursor
            if not cursor:
                return tools


def mcp_command(args):
    settings = read_json(args.config)
    servers = settings.get("mcpServers", settings.get("servers", {})) if isinstance(settings, dict) else {}
    if not isinstance(servers, dict) or not isinstance(servers.get(args.server), dict):
        raise Blocked(f"MCP config does not contain server {args.server!r}")
    config = servers[args.server]
    tool = getattr(args, "tool", None)
    arguments = None
    if tool:
        if not re.fullmatch(r"[A-Z][A-Z0-9_]*-[0-9]+", args.issue):
            raise Blocked("Expected a ticket ID such as APP-123")
        arguments = read_json(args.arguments) if args.arguments else {}
        if not isinstance(arguments, dict):
            raise Blocked("MCP tool arguments file must contain a JSON object")
        arguments[args.key_arg] = args.issue
    try:
        result = asyncio.run(access_mcp(config, tool, arguments))
    except TimeoutError as error:
        raise Blocked("MCP request timed out") from error
    except ExceptionGroup as error:
        cause = error.exceptions[0]
        while isinstance(cause, ExceptionGroup):
            cause = cause.exceptions[0]
        raise Blocked(f"MCP request failed: {cause}") from error
    if not tool:
        print(json.dumps(result, indent=2))
        return
    if result.isError:
        raise Blocked(f"ticket MCP tool {tool!r} returned an error")
    issue = result.structuredContent
    if not issue and len(result.content) == 1 and result.content[0].type == "text":
        try:
            issue = json.loads(result.content[0].text)
        except ValueError as error:
            raise Blocked("ticket MCP must return an issue as structured JSON or a JSON text result") from error
    if not isinstance(issue, dict) or issue.get("key") != args.issue:
        raise Blocked("ticket MCP output must contain the requested issue key and fields or flat summary and description")
    if args.output.exists():
        raise Blocked(f"Output file already exists: {args.output}")
    write_json(args.output, issue)
