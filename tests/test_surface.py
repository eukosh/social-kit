"""Both adapters expose every operation, the MCP surface is pinned, and core stays platform-neutral.

Regenerate the MCP snapshots deliberately with UPDATE_SNAPSHOTS=1 after an intended change or a
FastMCP upgrade, and review the diff.
"""

import ast
import importlib.util
import inspect
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import get_type_hints

import jsonschema
import pytest
from fastmcp import Client

from social_kit import surface
from social_kit.cli import app
from social_kit.core.models import Written
from social_kit.core.operation import info
from social_kit.core.platforms import PLATFORMS
from social_kit.mcp_server import LocalTool, build_server

from .fakes import write_login, write_threads_login
from .samples import SAMPLES

SNAPSHOTS = Path(__file__).parent / "snapshots" / "mcp"
PACKAGE = Path(surface.__file__).parent
CORE = PACKAGE / "core"


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def mcp():
    async with Client(build_server()) as connected:
        yield connected


@pytest.mark.parametrize("operation", surface.OPERATIONS, ids=lambda op: op.__name__)
def test_every_operation_is_a_cli_command_under_its_platform_and_alias(operation):
    op_info = info(operation)
    for platform in (op_info.platform.name, op_info.platform.alias):
        command = app[platform][op_info.noun]
        for word in op_info.verb.split():  # `settings set` nests under `settings`
            command = command[word]
        command = command.default_command
        assert command.__wrapped__ is operation


SKILL = PACKAGE.parent.parent / "skills" / "social-kit"


def _command_lines(path: Path) -> list[str]:
    """The lines of the file's fenced code blocks, where its command map lives."""
    return [line for block in path.read_text().split("```")[1::2] for line in block.splitlines()]


def _listed(lines: list[str], prefix: str, verb: str) -> bool:
    # `skit ig comment hide|unhide COMMENT` lists both verbs; a verb elsewhere on the line doesn't count.
    verbs = rf" (?:[a-z]+\|)*{re.escape(verb)}(?:\|[a-z]+)*" if verb else ""
    command = re.compile(rf"{re.escape(prefix)}{verbs}(?![\w-])")
    return any(command.search(line) for line in lines)


@pytest.mark.parametrize("platform", ["instagram", "facebook", "threads"])
def test_each_platform_reference_lists_every_command_of_its_platform(platform):
    lines = _command_lines(SKILL / "references" / f"{platform}.md")
    operations = [info(op) for op in surface.OPERATIONS if info(op).platform.name == platform]
    assert operations
    missing = [
        f"{op_info.noun} {op_info.verb}"
        for op_info in operations
        if not _listed(lines, f"skit {op_info.platform.alias} {op_info.noun}", op_info.verb)
    ]
    assert missing == []


def test_skill_lists_every_command_outside_the_platforms():
    lines = _command_lines(SKILL / "SKILL.md")
    platforms = {name for op in surface.OPERATIONS for name in (info(op).platform.name, info(op).platform.alias)}
    commands = [
        (name, verb)
        for name in app
        if not name.startswith("-") and name not in platforms | {"mcp"}  # MCP clients don't start the server
        for verb in ([""] if app[name].default_command else [verb for verb in app[name] if not verb.startswith("-")])
    ]
    assert ("auth", "login") in commands
    missing = [f"{name} {verb}".strip() for name, verb in commands if not _listed(lines, f"skit {name}", verb)]
    assert missing == []


def test_skill_stays_under_its_line_tripwire():
    # Past about 500 lines, move what only some tasks need into references/.
    assert len((SKILL / "SKILL.md").read_text().splitlines()) <= 500


@pytest.mark.parametrize(
    "operation", [op for op in surface.OPERATIONS if info(op).safety == "write"], ids=lambda op: op.__name__
)
def test_write_operations_declare_pacing_and_return_a_result_that_carries_it(operation):
    assert info(operation).pacing is not None
    assert issubclass(get_type_hints(operation)["return"], Written)


async def operation_tools() -> list:
    """Every tool but the local ones (setup_guide, auth_status), which hold no operation."""
    return [tool for tool in await build_server().list_tools() if not isinstance(tool, LocalTool)]


@pytest.mark.anyio
async def test_every_operation_is_one_method_of_exactly_one_tool_of_its_class():
    tools = await operation_tools()
    for operation in surface.OPERATIONS:
        op_info = info(operation)
        if op_info.safety == "delete":
            continue
        [tool] = [tool for tool in tools if operation in tool.operations.values()]
        assert tool.name == f"{op_info.platform.tool_prefix}_{op_info.noun}_{op_info.safety}"
        assert tool.operations[op_info.verb] is operation
        assert tool.annotations.read_only_hint is (op_info.safety == "read")


@pytest.mark.anyio
async def test_deletes_live_only_in_their_platforms_guarded_delete_tool():
    tools = await operation_tools()
    deletes = [op for op in surface.OPERATIONS if info(op).safety == "delete"]
    assert deletes
    for operation in deletes:
        op_info = info(operation)
        [tool] = [tool for tool in tools if operation in tool.operations.values()]
        assert tool.name == f"{op_info.platform.tool_prefix}_delete"
        assert tool.operations[op_info.noun] is operation
        assert "confirm" in tool.parameters["properties"]
        assert (tool.annotations.destructive_hint, tool.annotations.idempotent_hint) == (True, False)
    for tool in tools:
        held = {info(op).safety for op in tool.operations.values()}
        assert ("delete" in held) is tool.name.endswith("_delete"), tool.name
        assert held == {"delete"} or "delete" not in held, tool.name


@pytest.mark.parametrize(
    "operation", [op for op in surface.OPERATIONS if info(op).safety == "delete"], ids=lambda op: op.__name__
)
def test_delete_operations_take_a_confirmation(operation):
    confirm = inspect.signature(operation).parameters["confirm"]
    assert (confirm.kind, confirm.default) == (inspect.Parameter.KEYWORD_ONLY, None)


@pytest.mark.anyio
async def test_read_only_serves_no_delete_tool():
    assert not [tool for tool in await build_server(read_only=True).list_tools() if tool.name.endswith("_delete")]


@pytest.mark.anyio
async def test_tool_surface_matches_snapshots(mcp):
    fields = {"description", "input_schema", "output_schema", "annotations"}
    tools = {tool.name: tool.model_dump(mode="json", include=fields) for tool in await mcp.list_tools()}
    if os.environ.get("UPDATE_SNAPSHOTS"):
        shutil.rmtree(SNAPSHOTS, ignore_errors=True)
        SNAPSHOTS.mkdir(parents=True)
        for name, tool in tools.items():
            text = json.dumps(tool, indent=2, sort_keys=True, ensure_ascii=False)
            (SNAPSHOTS / f"{name}.json").write_text(text + "\n")
    snapshots = {path.stem: json.loads(path.read_text()) for path in SNAPSHOTS.glob("*.json")}
    assert sorted(tools) == sorted(snapshots)
    for name, tool in tools.items():
        assert tool == snapshots[name], f"{name} differs from its snapshot"


@pytest.mark.anyio
async def test_every_method_output_validates_against_its_tool_schema(mcp, config_dir, fake_graph):
    write_login(config_dir)
    write_threads_login(config_dir)
    tools = await mcp.list_tools()
    # A delete tool picks its operation by `kind`, a tool without parameters has one "" method, the rest `method`.
    selectors = {tool.name: "kind" if tool.name.endswith("_delete") else "method" for tool in tools}
    methods = {
        (tool.name, method)
        for tool in tools
        for method in tool.input_schema["properties"].get(selectors[tool.name], {"enum": [""]})["enum"]
    }
    assert methods == {key[:2] for key in SAMPLES}, "add a sample for each new method in tests/samples.py"
    schemas = {tool.name: tool.output_schema for tool in tools}
    for (name, method, *_), sample in SAMPLES.items():
        sample.answer(fake_graph)
        selected = {selectors[name]: method} if method else {}
        result = await mcp.call_tool(name, {**selected, **sample.arguments})
        jsonschema.validate(result.structured_content, schemas[name])


def test_cli_startup_does_not_import_fastmcp():
    code = "import sys, social_kit.cli; sys.exit('fastmcp' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0


def _imported(path: Path, tree: ast.AST) -> list[str]:
    """Every name the file imports as a dotted path (`from a import b` is `a.b`), relative ones resolved."""
    parts = path.relative_to(PACKAGE.parent).with_suffix("").parts
    package = ".".join(parts if path.name == "__init__.py" else parts[:-1]).removesuffix(".__init__")
    names = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            module = importlib.util.resolve_name("." * node.level + (node.module or ""), package)
            names += [f"{module}.{alias.name}" for alias in node.names]
    return names


def _outside_core(name: str) -> bool:
    top = name.split(".")[0]
    in_package = name == "social_kit" or name.startswith("social_kit.")
    in_core = name == "social_kit.core" or name.startswith("social_kit.core.")
    return top in ("cyclopts", "fastmcp") or (in_package and not in_core)


@pytest.mark.parametrize("path", sorted(CORE.rglob("*.py")), ids=lambda path: path.name)
def test_core_imports_only_core_and_never_prints_or_exits(path):
    tree = ast.parse(path.read_text())
    assert not [name for name in _imported(path, tree) if _outside_core(name)], path.name
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            assert node.func.id not in ("print", "exit"), f"{path.name} calls {node.func.id}"
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            assert (node.value.id, node.attr) != ("sys", "exit"), f"{path.name} exits"


def _platform_words() -> re.Pattern:
    names = {word for p in PLATFORMS.values() for word in (p.name, p.alias, p.tool_prefix, *p.title.split())}
    names -= {"Pages"}
    return re.compile(rf"(?<![a-z0-9])(?:{'|'.join(sorted(map(re.escape, names)))})(?![a-z0-9])", re.IGNORECASE)


def _platform_names_in(tree: ast.AST) -> list[str]:
    """Platform names and aliases in the code's strings; docstrings may name them as examples."""
    docstrings = {
        id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
    }
    words = _platform_words()
    return [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in docstrings
        and words.search(node.value)
    ]


@pytest.mark.parametrize("path", sorted(CORE.rglob("*.py")), ids=lambda path: path.name)
def test_core_names_no_platform(path):
    assert _platform_names_in(ast.parse(path.read_text())) == []


@pytest.mark.parametrize(
    "source",
    [
        'if "facebook" in names: pass',
        'NOTE = "needed to post local files to Instagram and Threads"',
        'x = f"skit fb post {y}"',
        'prefix = "threads_"',
    ],
)
def test_the_platform_name_check_catches_a_platform_in_core_code(source):
    assert _platform_names_in(ast.parse(source))


@pytest.mark.parametrize(
    ("file", "source"),
    [
        ("core/media/tunnel.py", "from ...meta import graph"),
        ("core/media/tunnel.py", "from ... import instagram"),
        ("core/assets.py", "from social_kit.tiktok import client"),
        ("core/__init__.py", "from .. import meta"),
        ("core/assets.py", "import social_kit.coretools"),
    ],
)
def test_the_core_import_check_catches_nested_and_future_packages(file, source):
    assert any(_outside_core(name) for name in _imported(CORE.parent / file, ast.parse(source)))


@pytest.mark.parametrize(
    "source",
    [
        "from social_kit import core",
        "from social_kit.core import errors",
        "from .. import core",
        "from . import config",
    ],
)
def test_the_core_import_check_allows_core_however_it_is_spelled(source):
    assert not [name for name in _imported(CORE / "assets.py", ast.parse(source)) if _outside_core(name)]


def test_every_operations_module_is_loaded_by_the_surface():
    on_disk = {
        ".".join(path.relative_to(PACKAGE.parent).with_suffix("").parts)
        for path in PACKAGE.glob("*/ops/*.py")
        if path.name != "__init__.py"
    }
    # A fresh interpreter, so modules this test session imported for other reasons don't count.
    code = "import sys, social_kit.surface; print('\\n'.join(sys.modules))"
    loaded = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout.split()
    assert on_disk
    assert on_disk <= set(loaded), "import every ops module in its package's ops/__init__.py"
