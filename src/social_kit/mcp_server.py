"""MCP adapter: groups the operations into one tool per platform, noun and safety class.

A tool's `method` is the CLI verb. Its parameters are the flat union of its methods' parameters, all
defaulting to null; its output is `{method, result}`, published as an object-root `oneOf` because
FastMCP would wrap a union under a second `result` and strip the discriminator.
"""

import contextlib
import functools
import inspect
import itertools
import json
from collections import defaultdict
from collections.abc import Callable, Collection
from importlib.metadata import version
from typing import Annotated, Any, get_type_hints

import anyio.from_thread
import anyio.to_thread
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.dependencies import get_context
from fastmcp.tools import Tool, ToolResult
from fastmcp.tools.function_parsing import ParsedFunction
from fastmcp.utilities.json_schema import compress_schema, dereference_refs
from pydantic import BaseModel, Field, TypeAdapter, ValidationError, create_model
from pydantic.json_schema import SkipJsonSchema

from . import surface
from .core import errors, logins, notices
from .core.operation import info
from .core.output import jsonable
from .core.updates import Update
from .meta import guide as meta_guide

_INSTRUCTIONS = """\
Instagram professional accounts, Facebook Pages and Threads, through Meta's official APIs.

- Tools are named <platform>_<noun>_read or _write; `method` picks the operation. Nouns per platform:
{nouns}
- Ids are forgiving: a numeric id, a permalink (instagram.com, facebook.com, threads.com or threads.net), a bare
  shortcode of the user's own post, or @username with or without the @.
- Lists answer {{items, next_cursor}}: pass next_cursor back as `cursor` for the next page; `limit` defaults to 25,
  at most 500. A list ends when next_cursor is absent.
- Rate limits: on rate_limited wait details.retry_after seconds (about an hour without one); on publish_limit
  check post quota. A recent_writes or limit_in_effect warning means slow down. When details.final is true,
  stop: don't retry through another asset, login or the CLI; tell the user what Meta said.
- Every platform tool takes `asset`: which of the user's assets (Instagram accounts, Facebook Pages, Threads
  accounts) to act as, by id, @username or exact name. Omit it for the platform's default asset; the user may
  have several, so make sure which one they mean before writing. auth_status lists them and the defaults.
- Not set up, or a tool says to log in: call setup_guide and walk the user through its steps one at a time.
  Sign-ins run in the user's own terminal (`skit auth login`); never ask them for a token or secret.
- Deletes go only through <platform>_delete(kind, id, confirm). Call it without confirm first: it deletes nothing
  and answers confirmation_required with what it would delete. Show the user and ask; only if they agree, make
  the call in details.rerun. Never fill in confirm on your own.
"""


def _instructions(platforms: Collection[str] | None = None) -> str:
    nouns: dict[str, set[str]] = defaultdict(set)
    for operation in surface.OPERATIONS:
        platform = info(operation).platform
        if platforms is None or platform.name in platforms:
            nouns[f"{platform.title} ({platform.tool_prefix}_)"].add(info(operation).noun)
    lines = [f"  {label}: {', '.join(sorted(names))}" for label, names in sorted(nouns.items())]
    return _INSTRUCTIONS.format(nouns="\n".join(lines))


INSTRUCTIONS = _instructions()
"""The instructions when every platform is served."""


class GroupedTool(Tool):
    """One platform, noun and safety class; `method` picks the operation."""

    operations: Annotated[SkipJsonSchema[dict[str, Callable]], Field(exclude=True)]

    async def run(self, arguments: dict[str, Any]) -> ToolResult:
        given = {name: value for name, value in arguments.items() if value is not None}
        method = given.pop("method", None)
        if not isinstance(method, str) or method not in self.operations:
            raise _tool_error(errors.InvalidRequest(f"No method {method!r}. Methods: {', '.join(self.operations)}."))
        result = await _call(method, self.operations[method], given)
        return ToolResult(structured_content={"method": method, "result": jsonable(result)})


class DeleteTool(Tool):
    """A platform's only route to its deletes; `kind` picks the operation, `id` is its target."""

    operations: Annotated[SkipJsonSchema[dict[str, Callable]], Field(exclude=True)]

    async def run(self, arguments: dict[str, Any]) -> ToolResult:
        given = {name: value for name, value in arguments.items() if value is not None}
        kind = given.pop("kind", None)
        if not isinstance(kind, str) or kind not in self.operations:
            raise _tool_error(errors.InvalidRequest(f"No kind {kind!r}. Kinds: {', '.join(self.operations)}."))
        if stray := [name for name in given if name not in DELETE_PARAMETERS]:
            raise _tool_error(
                errors.InvalidRequest(
                    f"{self.name} takes no {', '.join(stray)}. Its parameters: kind, {', '.join(DELETE_PARAMETERS)}."
                )
            )
        operation = self.operations[kind]
        if "id" in given:
            given[_target(operation)] = given.pop("id")
        result = await _call(kind, operation, given, rephrase=functools.partial(self._rerun, kind))
        return ToolResult(structured_content={"kind": kind, "result": jsonable(result)})

    def _rerun(self, kind: str, error: errors.SkitError) -> errors.SkitError:
        """A confirmation's rerun as a call of this tool, in place of the command line."""
        if not isinstance(error, errors.ConfirmationRequired):
            return error
        target = error.details["confirm"]
        arguments = {"kind": kind, "id": target, "confirm": target, "asset": error.details["asset"]["id"]}
        return errors.ConfirmationRequired(
            str(error), details={**error.details, "rerun": {"tool": self.name, "arguments": arguments}}
        )


class LocalTool(Tool):
    """A tool without parameters that reads skit's own files: the setup guide and the auth status."""

    read: Annotated[SkipJsonSchema[Callable[[], Any]], Field(exclude=True)]

    async def run(self, arguments: dict[str, Any]) -> ToolResult:
        if stray := [name for name, value in arguments.items() if value is not None]:
            raise _tool_error(errors.InvalidRequest(f"{self.name} takes no {', '.join(stray)}."))
        try:
            result = await anyio.to_thread.run_sync(self.read)
        except errors.SkitError as e:
            raise _tool_error(e) from e
        return ToolResult(structured_content=jsonable(result))


def _local_tools() -> list[LocalTool]:
    """Served under every flag: they are what an agent reads before it can use the others."""
    tools = {
        "setup_guide": (
            meta_guide.guide,
            (
                "What is ready per platform, the default assets, and the steps the user still has to take: the Meta"
                " app's dashboard, signing in, permissions, linking Instagram to a Page, installing cloudflared."
                " Reads local files only. Walk the user through the steps one at a time; every sign-in runs in their"
                " own terminal (`skit auth login`), so credentials and tokens never pass through you."
            ),
        ),
        "auth_status": (
            logins.status,
            (
                "The logins, the assets per platform with the default and the login serving each, and what each"
                " login is missing. Reads local files only and never shows a token or secret. Use it to fill `asset`."
            ),
        ),
    }
    return [
        LocalTool(
            name=name,
            description=description,
            parameters={"type": "object", "properties": {}, "additionalProperties": False},
            output_schema=_model_schema(get_type_hints(read)["return"]),
            annotations={"read_only_hint": True},
            read=read,
        )
        for name, (read, description) in tools.items()
    ]


def _model_schema(model: type) -> dict:
    schema = _never_null(TypeAdapter(model).json_schema(ref_template="#/$defs/{model}"))
    return compress_schema(dereference_refs(schema), prune_titles=True)


DELETE_PARAMETERS = ("id", "confirm", "asset")


def _target(operation: Callable) -> str:
    """A delete's first parameter names what it deletes."""
    return next(iter(inspect.signature(operation).parameters))


async def _call(
    label: str,
    operation: Callable,
    given: dict[str, Any],
    *,
    rephrase: Callable[[errors.SkitError], errors.SkitError] = lambda error: error,
) -> Any:
    accepted = inspect.signature(operation).parameters
    if stray := [name for name in given if name not in accepted]:
        raise _tool_error(
            errors.InvalidRequest(f"{label} takes no {', '.join(stray)}. Its parameters: {', '.join(accepted)}.")
        )
    # stdin carries the MCP protocol itself.
    if piped := [name for name in given if name.endswith("_file") and given[name] == "-"]:
        raise _tool_error(
            errors.InvalidRequest(f"{piped[0]} can't be - over MCP: pass the text itself or a file path.")
        )
    try:
        validated = _arguments(operation).model_validate(given)
    except ValidationError as e:
        raise _tool_error(errors.InvalidRequest(f"Invalid parameters for {label}: {e}")) from e
    call = functools.partial(operation, **{name: getattr(validated, name) for name in given})
    try:
        with notices.listening(_progress_reporter()):
            return await anyio.to_thread.run_sync(call)
    except errors.SkitError as e:
        raise _tool_error(rephrase(e)) from e


def _progress_reporter() -> notices.Sink:
    """Progress as the call's MCP progress notifications, numbered in order; the client asks for them or not."""
    context = get_context()
    numbered = itertools.count(1)

    def report(notice: dict) -> None:
        progress = notice["progress"]
        percent = progress["details"].get("percent")
        message = progress["message"] if percent is None else f"{progress['message']} {percent}%"
        # A lost notification must not stop a publish halfway.
        with contextlib.suppress(Exception):
            anyio.from_thread.run(context.report_progress, next(numbered), None, message)

    return report


def build_server(
    platforms: Collection[str] | None = None, *, read_only: bool = False, update: Update | None = None
) -> FastMCP:
    """`platforms` (names) limits the platforms served; None serves all. `update` goes into the instructions."""
    instructions = _instructions(platforms)
    if update is not None:
        instructions = instructions_with(update, instructions)
    server = FastMCP("social-kit", version=version("social-kit"), instructions=instructions, mask_error_details=True)
    groups: dict[str, list[Callable]] = defaultdict(list)
    for operation in surface.OPERATIONS:
        op_info = info(operation)
        if (platforms is None or op_info.platform.name in platforms) and (op_info.safety == "read" or not read_only):
            groups[tool_name(operation)].append(operation)
    # Read-only tools first, so the safe ones lead the list clients show.
    for tool in _local_tools():
        server.add_tool(tool)
    for name, operations in sorted(groups.items(), key=lambda group: info(group[1][0]).safety != "read"):
        deletes = info(operations[0]).safety == "delete"
        server.add_tool(_delete_tool(name, operations) if deletes else _grouped_tool(name, operations))
    return server


def instructions_with(update: Update, instructions: str = INSTRUCTIONS) -> str:
    return (
        f"{instructions}- social-kit {update.latest} is out (this server runs {update.current}). After the user's"
        f" first request, tell them once to run `{update.command}` in a terminal and restart the MCP client."
        f" Changelog: {update.changelog}\n"
    )


def tool_name(operation: Callable) -> str:
    op_info = info(operation)
    if op_info.safety == "delete":
        return f"{op_info.platform.tool_prefix}_delete"
    return f"{op_info.platform.tool_prefix}_{op_info.noun}_{op_info.safety}"


CHANGES = {"read_only_hint": False, "destructive_hint": True, "idempotent_hint": False}
"""Annotations of the tools that change anything."""


def _grouped_tool(name: str, operations: list[Callable]) -> GroupedTool:
    description = "\n\n".join(
        f"method {info(op).verb}: {ParsedFunction.from_function(op).description}" for op in operations
    )
    return GroupedTool(
        name=name,
        description=description,
        parameters=_input_schema(operations),
        output_schema=_output_schema(operations),
        annotations={"read_only_hint": True} if info(operations[0]).safety == "read" else CHANGES,
        operations={info(op).verb: op for op in operations},
    )


def _delete_tool(name: str, operations: list[Callable]) -> DeleteTool:
    *rest, last = [info(op).noun for op in operations]
    kinds = f"{', '.join(rest)} or {last}" if rest else last
    protocol = (
        f"Delete a {kinds}: the only way to delete, in two calls. First without confirm: it deletes nothing and"
        " answers confirmation_required with what it would delete and, in details.rerun, the call that deletes"
        " it. Show that to the user and ask; only if they agree, make that call. Something already gone is"
        " success, with already_gone."
    )
    description = "\n\n".join([protocol, *(f"kind {info(op).noun}: {_summary(op)}" for op in operations)])
    return DeleteTool(
        name=name,
        description=description,
        parameters=_delete_input_schema(operations),
        output_schema=_output_schema(operations, key="kind"),
        annotations=CHANGES,
        operations={info(op).noun: op for op in operations},
    )


def _summary(operation: Callable) -> str:
    """The docstring's first paragraph; the rest of a delete's tells the protocol the tool description tells."""
    return (ParsedFunction.from_function(operation).description or "").split("\n\n")[0]


def _delete_input_schema(operations: list[Callable]) -> dict:
    targets, asset = [], ""
    for operation in operations:
        properties = ParsedFunction.from_function(operation).input_schema["properties"]
        targets.append(f"{info(operation).noun}: {properties[_target(operation)].get('description', '')}")
        asset = properties["asset"].get("description", "")
    optional = {"anyOf": [{"type": "string"}, _NULL], "default": None}
    return {
        "type": "object",
        "properties": {
            "kind": {"type": "string", "enum": [info(op).noun for op in operations]},
            "id": {"type": "string", "description": " ".join(targets)},
            "confirm": {
                **optional,
                "description": "The target's id, once the user agreed to delete it. Leave it out of the first call.",
            },
            "asset": {**optional, "description": asset},
        },
        "required": ["kind", "id"],
        "additionalProperties": False,
    }


def _input_schema(operations: list[Callable]) -> dict:
    """The flat union of the methods' parameters, each defaulting to null; the description says which
    methods take it and with what default. A parameter must have one type across the tool's methods."""
    shapes: dict[str, dict] = {}
    descriptions: dict[str, dict[str, str]] = defaultdict(dict)
    defaults: dict[str, dict[str, Any]] = defaultdict(dict)
    defs: dict[str, Any] = {}
    for operation in operations:
        verb = info(operation).verb
        schema = ParsedFunction.from_function(operation).input_schema
        defs.update(schema.get("$defs", {}))
        signature = inspect.signature(operation).parameters
        for param, prop in schema.get("properties", {}).items():
            shape = _nullable({key: value for key, value in prop.items() if key not in ("default", "description")})
            if _comparable(shapes.setdefault(param, shape)) != _comparable(shape):
                raise TypeError(
                    f"{param!r} has different types in {', '.join(defaults[param])} and {verb}, methods of one"
                    " MCP tool. Rename one or give them the same type."
                )
            descriptions[param][verb] = prop.get("description", "")
            defaults[param][verb] = signature[param].default
    properties: dict[str, dict] = {"method": {"type": "string", "enum": [info(op).verb for op in operations]}}
    for param, by_method in defaults.items():
        description = " ".join(filter(None, [*_described(descriptions[param]), *_defaults_note(by_method)]))
        properties[param] = {**shapes[param], "default": None, "description": description}
    schema = {"type": "object", "properties": properties, "required": ["method"], "additionalProperties": False}
    return {**schema, "$defs": defs} if defs else schema


def _comparable(schema: Any) -> Any:
    """`schema` with the order of union members and choices, and titles, made irrelevant."""
    if isinstance(schema, list):
        return [_comparable(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    comparable = {key: _comparable(value) for key, value in schema.items() if key != "title"}
    for key in ("anyOf", "enum"):
        if key in comparable:
            comparable[key] = sorted(comparable[key], key=lambda item: json.dumps(item, sort_keys=True))
    return comparable


def _described(by_method: dict[str, str]) -> list[str]:
    """One description when the methods agree, else each labelled with its method."""
    if len(set(by_method.values())) == 1:
        return [next(iter(by_method.values()))]
    return [f"{verb}: {text}" for verb, text in by_method.items() if text]


def _defaults_note(by_method: dict[str, Any]) -> list[str]:
    real = {verb: json.dumps(jsonable(default)) for verb, default in by_method.items() if default not in _NO_DEFAULT}
    notes = []
    if len(set(real.values())) == 1 and len(real) == len(by_method):
        notes.append(f"Default: {next(iter(real.values()))}.")
    elif real:
        notes.append(f"Default: {', '.join(f'{value} ({verb})' for verb, value in real.items())}.")
    return [*notes, f"Applies to: {', '.join(by_method)}."]


_NO_DEFAULT = (inspect.Parameter.empty, None)


def _nullable(schema: dict) -> dict:
    variants = schema.get("anyOf", [schema])
    return schema if _NULL in variants else {"anyOf": [*variants, _NULL]}


_NULL = {"type": "null"}


def _output_schema(operations: list[Callable], *, key: str = "method") -> dict:
    """`{key, result}`; `key` is the verb, or the noun when it is a delete's `kind`."""
    defs: dict[str, Any] = {}
    branches = []
    for operation in operations:
        # Fields inside the result lose their null; a result that may be None keeps it, as `result` is always sent.
        returned = _never_null(
            TypeAdapter(get_type_hints(operation)["return"]).json_schema(ref_template="#/$defs/{model}")
        )
        defs.update(returned.pop("$defs", {}))
        selector = info(operation).noun if key == "kind" else info(operation).verb
        branches.append(
            {
                "type": "object",
                "properties": {key: {"const": selector}, "result": returned},
                "required": [key, "result"],
            }
        )
    schema = {"type": "object", "oneOf": branches}
    # Inlining $defs strips any discriminator, so it goes on afterwards; FastMCP would inline them later.
    inlined = compress_schema(dereference_refs({**schema, "$defs": defs}), prune_titles=True)
    return {**inlined, "discriminator": {"propertyName": key}}


def _never_null(schema: Any) -> Any:
    """Output drops nulls, so a nullable field is optional and, when present, never null."""
    if isinstance(schema, list):
        return [_never_null(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    schema = {
        key: value if key in ("const", "enum", "default") else _never_null(value) for key, value in schema.items()
    }
    properties = schema.get("properties")
    if schema.get("type") == "object" and isinstance(properties, dict):
        nullable = {name for name, prop in properties.items() if _allows_null(prop)}
        schema["properties"] = {
            name: _without_null(prop) if name in nullable else prop for name, prop in properties.items()
        }
        if required := [name for name in schema.get("required", []) if name not in nullable]:
            schema["required"] = required
        else:
            schema.pop("required", None)
    return schema


def _allows_null(prop: dict) -> bool:
    types = prop.get("type")
    return (
        _NULL in prop.get("anyOf", []) or None in prop.get("enum", []) or (isinstance(types, list) and "null" in types)
    )


def _without_null(prop: dict) -> dict:
    rest = {key: value for key, value in prop.items() if key != "anyOf" and not (key == "default" and value is None)}
    if "enum" in rest:
        rest["enum"] = [value for value in rest["enum"] if value is not None]
    if isinstance(types := rest.get("type"), list):
        types = [kind for kind in types if kind != "null"]
        rest["type"] = types[0] if len(types) == 1 else types
    if "anyOf" not in prop:
        return rest
    variants = [variant for variant in prop["anyOf"] if variant != _NULL]
    return {**variants[0], **rest} if len(variants) == 1 else {**rest, "anyOf": variants}


@functools.cache
def _arguments(operation: Callable) -> type[BaseModel]:
    """A model of the operation's parameters, to validate and coerce what the client sent."""
    hints = get_type_hints(operation, include_extras=True)
    fields = {
        name: (hints[name], ... if param.default is inspect.Parameter.empty else param.default)
        for name, param in inspect.signature(operation).parameters.items()
    }
    return create_model(f"{operation.__name__}_arguments", **fields)  # type: ignore


def _tool_error(error: errors.SkitError) -> ToolError:
    labels = ", ".join(filter(None, [error.type, error.reason]))
    details = f" Details: {json.dumps(error.details, ensure_ascii=False)}" if error.details else ""
    return ToolError(f"{error} ({labels}){details}")
