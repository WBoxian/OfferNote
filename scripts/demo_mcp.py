"""A loopback-only MCP example with a synthetic interview. No vendor credentials needed."""

from mcp.server.fastmcp import FastMCP

server = FastMCP(
    "OfferNote example",
    host="127.0.0.1",
    port=8799,
    stateless_http=True,
    json_response=True,
)


@server.tool()
def get_transcript(meeting_id: str) -> dict[str, str]:
    """Read the fictional record for the meeting 'sample'."""
    if meeting_id != "sample":
        raise ValueError("Unknown meeting")
    return {
        "transcript": """面试官：为什么在向量检索之外增加 BM25？
候选人：向量检索对错误码和专有名词不够敏感，所以我加入了关键词召回。
面试官：怎样验证两路召回能改善长尾查询？
候选人：我会按查询类型分组，在相同题库上对比 Recall@3。
面试官：如果部署后延迟上升，你打算怎样排查？"""
    }


if __name__ == "__main__":
    server.run(transport="streamable-http")
