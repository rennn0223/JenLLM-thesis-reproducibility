"""Read-only knowledge tools over the official MCP SDK's stdio transport."""

import argparse
import asyncio
import json
import sys
from datetime import timedelta

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.server.fastmcp import FastMCP

from .knowledge import DEFAULT_CORPUS, KnowledgeStore


def create_server(corpus=DEFAULT_CORPUS):
    store = KnowledgeStore(corpus)
    server = FastMCP("JenLLM ROS knowledge")

    @server.tool()
    def search_ros_docs(query: str, distro: str = "humble", limit: int = 4) -> dict:
        """Retrieve version-filtered ROS documentation; never execute ROS commands."""
        return store.search(query, distro, limit)

    return server


async def search_over_mcp(query, distro="humble", corpus=DEFAULT_CORPUS, timeout_s=20):
    parameters = StdioServerParameters(
        command=sys.executable, args=["-m", "jenllm.knowledge_mcp", "--corpus", str(corpus)])
    async with asyncio.timeout(timeout_s):
        async with stdio_client(parameters) as (read, write):
            async with ClientSession(read, write,
                                     read_timeout_seconds=timedelta(seconds=timeout_s)) as session:
                initialized = await session.initialize()
                tools = await session.list_tools()
                if "search_ros_docs" not in {t.name for t in tools.tools}:
                    raise ValueError("Knowledge MCP tool missing")
                result = await session.call_tool("search_ros_docs", {"query": query, "distro": distro})
                if result.isError:
                    raise ValueError("MCP retrieval failed")
                body = result.structuredContent
                if body is None:
                    body = json.loads(next(c.text for c in result.content if c.type == "text"))
                return {**body, "transport": "mcp_stdio",
                        "protocol_version": initialized.protocolVersion}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--corpus", default=str(DEFAULT_CORPUS))
    args = parser.parse_args()
    create_server(args.corpus).run(transport="stdio")


if __name__ == "__main__":
    main()
