"""MCP adapter: grouped tools with a `method`, flat null-default parameters, `{method, result}` output."""

import json
import os
import sys
from typing import Literal

import pytest
from fastmcp import Client
from fastmcp.client.transports import StdioTransport
from fastmcp.exceptions import ToolError
from pydantic import BaseModel

from social_kit.cli import main
from social_kit.core import notices
from social_kit.core.operation import operation
from social_kit.instagram import PLATFORM
from social_kit.mcp_server import build_server

from .fakes import (
    FB_COMMENT,
    IG_ID,
    PAGE_TOKEN,
    USER_TOKEN,
    fb_comment,
    ig_media,
    ig_user,
    instagram,
    page,
    write_login,
)

pytestmark = pytest.mark.anyio
PROFILE_URL = f"graph.facebook.com/v26.0/{IG_ID}"


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def mcp():
    async with Client(build_server()) as connected:
        yield connected


async def test_profile_get_returns_method_and_result(mcp, config_dir, fake_graph):
    write_login(config_dir)
    fake_graph.on("GET", PROFILE_URL, ig_user(website=None))

    result = await mcp.call_tool("ig_profile_read", {"method": "get"})

    assert result.structured_content["method"] == "get"
    assert result.structured_content["result"]["username"] == "language_ranch"
    assert "website" not in result.structured_content["result"]


async def test_a_write_is_marked_destructive_and_returns_its_pacing(mcp, config_dir, fake_graph):
    write_login(config_dir)
    fake_graph.on("POST", "graph.facebook.com/v26.0/1/comments", {"id": "4"})
    fake_graph.on("GET", "graph.facebook.com/v26.0/4", {"id": "4", "text": "Thanks!"})
    [tool] = [tool for tool in await mcp.list_tools() if tool.name == "ig_comment_write"]

    result = await mcp.call_tool("ig_comment_write", {"method": "create", "post": "1", "text": "Thanks!"})

    assert (tool.annotations.destructive_hint, tool.annotations.idempotent_hint) == (True, False)
    assert result.structured_content["result"]["details"] == {"pacing": {"writes_last_hour": 0}}


FB_COMMENT_URL = f"graph.facebook.com/v26.0/{FB_COMMENT}"


async def test_fb_delete_deletes_a_comment_once_confirmed(mcp, config_dir, fake_graph):
    write_login(config_dir)
    fake_graph.on("GET", FB_COMMENT_URL, fb_comment())
    fake_graph.on("DELETE", FB_COMMENT_URL, {"success": True})

    result = await mcp.call_tool("fb_delete", {"kind": "comment", "id": FB_COMMENT, "confirm": FB_COMMENT})

    assert (result.structured_content["kind"], result.structured_content["result"]["id"]) == ("comment", FB_COMMENT)
    assert [call.method for call in fake_graph.calls] == ["GET", "DELETE"]


async def test_text_from_stdin_is_refused_as_stdin_carries_mcp(mcp, config_dir, fake_graph):
    write_login(config_dir)

    with pytest.raises(ToolError, match="text_file can't be -"):
        await mcp.call_tool("ig_comment_write", {"method": "create", "post": "1", "text_file": "-"})
    assert not fake_graph.calls


async def test_read_tools_are_marked_read_only(mcp):
    [tool] = [tool for tool in await mcp.list_tools() if tool.name == "ig_profile_read"]

    assert tool.annotations.read_only_hint is True
    assert tool.input_schema["properties"]["method"]["enum"] == ["get", "insights", "audience"]
    assert tool.input_schema["properties"]["asset"]["default"] is None


async def test_asset_picks_the_asset_per_call(mcp, config_dir, fake_graph):
    write_login(config_dir)
    write_login(config_dir, page("200"), instagram("17841400000000002", "other", via="200"), login_id="facebook-2")
    fake_graph.on("GET", "graph.facebook.com/v26.0/17841400000000002", ig_user(id="17841400000000002"))

    await mcp.call_tool("ig_profile_read", {"method": "get", "asset": "@other"})

    assert fake_graph.calls[-1].url.path == "/v26.0/17841400000000002"


async def test_nulls_are_dropped_before_the_operation_sees_them(mcp, config_dir, fake_graph):
    write_login(config_dir)
    fake_graph.on("GET", PROFILE_URL, ig_user())

    result = await mcp.call_tool("ig_profile_read", {"method": "get", "asset": None})

    assert result.structured_content["method"] == "get"


async def test_a_stray_parameter_is_rejected_with_the_method_parameters(mcp, config_dir, fake_graph):
    with pytest.raises(ToolError, match=r"get takes no limit\. Its parameters: user, asset"):
        await mcp.call_tool("ig_profile_read", {"method": "get", "limit": 3})
    assert not fake_graph.calls


async def test_an_unknown_method_is_rejected(mcp):
    with pytest.raises(ToolError, match="Methods: get"):
        await mcp.call_tool("ig_profile_read", {"method": "list"})


async def test_errors_carry_type_reason_and_details(mcp, config_dir, fake_graph):
    write_login(config_dir)
    fake_graph.on("GET", PROFILE_URL, {}, status=503)

    with pytest.raises(ToolError) as caught:
        await mcp.call_tool("ig_profile_read", {"method": "get"})

    message, _, details = str(caught.value).partition(" Details: ")
    assert message == "Meta is unavailable (HTTP 503). Retry later. (network, meta_unavailable)"
    assert json.loads(details) == {"reason": "meta_unavailable"}


async def test_an_expired_login_is_login_expired_and_never_opens_a_sign_in(mcp, config_dir, fake_graph, monkeypatch):
    write_login(config_dir)
    fake_graph.error("GET", PROFILE_URL, code=190, subcode=463, message="Session has expired.")
    monkeypatch.setattr("webbrowser.open", lambda *args, **kwargs: pytest.fail("MCP opened a browser"))

    with pytest.raises(ToolError) as caught:
        await mcp.call_tool("ig_profile_read", {"method": "get"})

    message, _, details = str(caught.value).partition(" Details: ")
    assert message.endswith("(not_authorized, login_expired)")
    assert "skit auth login" in message
    assert json.loads(details)["login"] == "facebook-1"


async def test_unexpected_errors_are_masked(mcp, config_dir, fake_graph):
    write_login(config_dir)
    fake_graph.on("GET", PROFILE_URL, {"unexpected": "shape"})

    with pytest.raises(ToolError) as caught:
        await mcp.call_tool("ig_profile_read", {"method": "get"})

    assert "username" not in str(caught.value)


POST = "17900000000000001"
POST_URL = f"graph.facebook.com/v26.0/{POST}"


async def test_ig_delete_without_confirm_answers_confirmation_required_with_the_call_to_make(
    mcp, config_dir, fake_graph
):
    write_login(config_dir)
    fake_graph.on("GET", POST_URL, ig_media())

    with pytest.raises(ToolError) as caught:
        await mcp.call_tool("ig_delete", {"kind": "post", "id": POST})

    message, _, details = str(caught.value).partition(" Details: ")
    assert message.endswith("(confirmation_required)")
    plan = json.loads(details)
    assert (plan["kind"], plan["text"], plan["confirm"]) == ("photo", "Ranch day", POST)
    assert plan["rerun"] == {
        "tool": "ig_delete",
        "arguments": {"kind": "post", "id": POST, "confirm": POST, "asset": IG_ID},
    }
    assert [call.method for call in fake_graph.calls] == ["GET"]


async def test_ig_delete_with_confirm_deletes_and_returns_kind_and_result(mcp, config_dir, fake_graph):
    write_login(config_dir)
    fake_graph.on("GET", POST_URL, ig_media())
    fake_graph.on("DELETE", POST_URL, {"success": True})

    result = await mcp.call_tool("ig_delete", {"kind": "post", "id": POST, "confirm": POST})

    assert result.structured_content["kind"] == "post"
    assert result.structured_content["result"]["id"] == POST
    assert fake_graph.calls[-1].method == "DELETE"


async def test_ig_delete_refuses_a_wrong_confirmation(mcp, config_dir, fake_graph):
    write_login(config_dir)

    with pytest.raises(ToolError, match="invalid_request"):
        await mcp.call_tool("ig_delete", {"kind": "comment", "id": "17950000000000001", "confirm": POST})
    assert not fake_graph.calls


async def test_ig_delete_rejects_an_unknown_kind_and_a_stray_parameter(mcp, config_dir, fake_graph):
    write_login(config_dir)

    with pytest.raises(ToolError, match="Kinds: post, comment"):
        await mcp.call_tool("ig_delete", {"kind": "profile", "id": POST})
    with pytest.raises(ToolError, match="takes no method"):
        await mcp.call_tool("ig_delete", {"kind": "post", "id": POST, "method": "delete"})
    assert not fake_graph.calls


async def test_ig_delete_lists_the_kinds_and_is_marked_destructive(mcp):
    [tool] = [tool for tool in await mcp.list_tools() if tool.name == "ig_delete"]

    assert tool.input_schema["properties"]["kind"]["enum"] == ["post", "comment", "story"]
    assert tool.description.startswith("Delete a post, comment or story:")
    assert tool.input_schema["required"] == ["kind", "id"]
    assert (tool.annotations.destructive_hint, tool.annotations.idempotent_hint) == (True, False)
    assert tool.output_schema["discriminator"] == {"propertyName": "kind"}


async def test_platform_and_read_only_flags_fix_the_tool_list():
    async with Client(build_server({"instagram"}, read_only=True)) as only_ig:
        assert "ig_profile_read" in {tool.name for tool in await only_ig.list_tools()}
    async with Client(build_server(set())) as none:
        assert {tool.name for tool in await none.list_tools()} == LOCAL_TOOLS


LOCAL_TOOLS = {"setup_guide", "auth_status"}


async def test_auth_status_lists_logins_assets_and_the_default_per_platform_without_a_token(
    mcp, config_dir, fake_graph
):
    write_login(config_dir)

    result = (await mcp.call_tool("auth_status", {})).structured_content

    assert [login["id"] for login in result["logins"]] == ["facebook-1"]
    assert [asset["id"] for asset in result["assets"]["instagram"]] == [IG_ID]
    assert result["defaults"]["instagram"] == IG_ID
    assert USER_TOKEN not in json.dumps(result) and PAGE_TOKEN not in json.dumps(result)
    assert not fake_graph.calls


async def test_setup_guide_says_what_is_ready_and_the_steps_left(mcp, config_dir, fake_graph, monkeypatch):
    monkeypatch.setenv("PATH", "")
    write_login(config_dir, page())

    result = (await mcp.call_tool("setup_guide", {})).structured_content

    assert result["ready"] == {"instagram": False, "facebook": True, "threads": False}
    assert "Link Instagram to a Page" in [step["title"] for step in result["steps"]]
    assert result["cloudflared"] == "not installed"
    assert not fake_graph.calls


async def test_setup_guide_and_auth_status_are_read_only_and_served_under_every_flag():
    async with Client(build_server({"threads"}, read_only=True)) as served:
        tools = {tool.name: tool for tool in await served.list_tools()}
    assert set(tools) >= LOCAL_TOOLS
    for name in LOCAL_TOOLS:
        assert tools[name].annotations.read_only_hint is True
        assert tools[name].input_schema["properties"] == {}


async def test_output_schema_is_an_object_root_one_of_with_its_discriminator(mcp):
    [tool] = [tool for tool in await mcp.list_tools() if tool.name == "ig_profile_read"]

    schema = tool.output_schema
    assert schema["type"] == "object"
    assert schema["discriminator"] == {"propertyName": "method"}
    branch = schema["oneOf"][0]
    assert branch["properties"]["method"] == {"const": "get"}
    assert branch["properties"]["result"]["properties"]["biography"] == {"type": "string"}


async def test_skit_mcp_serves_over_stdio_with_its_flags(isolated_env):
    code = "import sys; from social_kit.cli import main; sys.exit(main(sys.argv[1:]))"
    transport = StdioTransport(
        sys.executable,
        ["-c", code, "mcp", "--platform", "ig", "--read-only"],
        env={**os.environ, "SKIT_CONFIG_DIR": str(isolated_env)},
    )
    async with Client(transport) as served:
        names = {tool.name for tool in await served.list_tools()}
    assert {"ig_post_read", "ig_profile_read", "ig_story_read"} <= names
    assert all(name.startswith("ig_") and name.endswith("_read") for name in names - LOCAL_TOOLS)


def test_skit_mcp_refuses_an_unknown_platform(capsys):
    assert main(["mcp", "--platform", "ig,tiktok"]) == 2
    assert "No platform 'tiktok'" in json.loads(capsys.readouterr().err)["error"]["message"]


async def test_a_method_that_is_not_a_string_is_rejected(mcp):
    with pytest.raises(ToolError, match="Methods: get"):
        await mcp.call_tool("ig_profile_read", {"method": ["get"]})


class Counted(BaseModel):
    value: int | None


def register_test_tool(**limits) -> None:
    """Two methods of one ig_test_read tool sharing `limit`, typed and defaulted as given."""
    for verb, (annotation, default) in limits.items():

        def method(limit: annotation = default) -> Counted:  # type: ignore
            """Count things.

            Args:
                limit: How many.

            Returns:
                The count.
            """
            return Counted(value=None)

        method.__name__ = verb
        operation(platform=PLATFORM, noun="test", verb=verb, safety="read")(method)


async def test_shared_parameters_with_different_types_fail_the_build(registry):
    register_test_tool(one=(int, 5), two=(str, "a"))

    with pytest.raises(TypeError, match="limit"):
        build_server()


async def test_shared_parameters_document_their_defaults_per_method(registry):
    register_test_tool(one=(int, 5), two=(int, 10))

    async with Client(build_server()) as served:
        [tool] = [tool for tool in await served.list_tools() if tool.name == "ig_test_read"]

    description = tool.input_schema["properties"]["limit"]["description"]
    assert "Default: 5 (one), 10 (two)." in description


async def test_operations_with_later_docstring_sections_still_describe_asset(registry):
    register_test_tool(one=(int, 5))

    async with Client(build_server()) as served:
        [tool] = [tool for tool in await served.list_tools() if tool.name == "ig_test_read"]

    assert tool.input_schema["properties"]["asset"]["description"].startswith("Which of your Instagram accounts")


async def test_a_nullable_field_left_out_of_the_result_still_validates(registry, config_dir):
    write_login(config_dir)
    register_test_tool(one=(int, 5))

    async with Client(build_server()) as served:
        result = await served.call_tool("ig_test_read", {"method": "one"})

    assert result.structured_content == {"method": "one", "result": {}}


def test_an_empty_platform_list_is_refused(capsys):
    assert main(["mcp", "--platform", ""]) == 2


async def listed(served: Client, name: str = "ig_test_read"):
    return next(tool for tool in await served.list_tools() if tool.name == name)


def register(verb: str, fn) -> None:
    fn.__name__ = verb
    operation(platform=PLATFORM, noun="test", verb=verb, safety="read")(fn)


@pytest.mark.parametrize(
    ("one", "two"), [(int | str, str | int), (Literal["a", "b"], Literal["b", "a"])], ids=["union", "literal"]
)
async def test_shared_parameters_spelled_in_another_order_have_one_type(registry, one, two):
    register_test_tool(one=(one, "a"), two=(two, "a"))

    build_server()


class Job(BaseModel):
    status: Literal["pending", "finished", None]  # noqa: PYI061  -- the spelling under test


async def test_a_nullable_choice_left_out_of_the_result_still_validates(registry, config_dir):
    write_login(config_dir)

    def job() -> Job:
        """Get a job."""
        return Job(status=None)

    register("job", job)

    async with Client(build_server()) as served:
        result = await served.call_tool("ig_test_read", {"method": "job"})

    assert result.structured_content == {"method": "job", "result": {}}


async def test_a_method_that_finds_nothing_returns_a_null_result(registry, config_dir):
    write_login(config_dir)

    def find() -> Counted | None:
        """Find a count."""
        return None

    register("find", find)

    async with Client(build_server()) as served:
        result = await served.call_tool("ig_test_read", {"method": "find"})

    assert result.structured_content == {"method": "find", "result": None}


async def test_a_shared_parameter_keeps_each_methods_description(registry):
    for noun in ("posts", "replies"):

        def count(limit: int = 5) -> Counted:
            return Counted(value=None)

        count.__doc__ = f"Count {noun}.\n\nArgs:\n    limit: How many {noun}.\n"
        register(noun, count)

    async with Client(build_server()) as served:
        description = (await listed(served)).input_schema["properties"]["limit"]["description"]

    assert "posts: How many posts." in description
    assert "replies: How many replies." in description


@pytest.mark.parametrize("indent", ["  ", "        "], ids=["two", "eight"])
async def test_the_asset_line_follows_the_args_indentation(registry, indent):
    def count(limit: int = 5, cursor: str | None = None) -> Counted:
        return Counted(value=None)

    count.__doc__ = f"Count things.\n\nArgs:\n{indent}limit: How many.\n{indent}cursor: Where to start.\n"
    register("count", count)

    async with Client(build_server()) as served:
        properties = (await listed(served)).input_schema["properties"]

    assert properties["limit"]["description"].startswith("How many.")
    assert properties["cursor"]["description"].startswith("Where to start.")
    assert "How many" not in properties["asset"]["description"]


def test_the_instructions_cover_nouns_ids_pagination_and_rate_limits():
    text = build_server().instructions

    assert len(text) < 4096
    assert "  Threads (threads_): mention, post, profile, reply\n" in text
    assert "  Instagram (ig_): audio, collab, comment, dm, hashtag, mention, post, profile, story\n" in text
    for term in ("permalink", "next_cursor", "retry_after", "publish_limit", "details.final"):
        assert term in text


def test_the_instructions_name_only_the_platforms_served():
    text = build_server({"threads"}).instructions

    assert "Threads (threads_)" in text
    assert "Instagram (ig_)" not in text


async def test_progress_reaches_the_client_as_progress_notifications(registry, config_dir):
    write_login(config_dir)

    def upload() -> Counted:
        """Upload a thing."""
        notices.progress("uploading", "uploading the thing", percent=0)
        notices.progress("uploading", "uploading the thing", percent=50)
        notices.progress("processing", "waiting for Meta to process it")
        return Counted(value=1)

    register("upload", upload)
    seen: list[tuple[float, float | None, str | None]] = []

    async def heard(progress: float, total: float | None, message: str | None) -> None:
        seen.append((progress, total, message))

    async with Client(build_server()) as served:
        await served.call_tool("ig_test_read", {"method": "upload"}, progress_handler=heard)

    assert [message for _, _, message in seen] == [
        "uploading the thing 0%",
        "uploading the thing 50%",
        "waiting for Meta to process it",
    ]
    assert [progress for progress, _, _ in seen] == sorted({progress for progress, _, _ in seen})
