"""Packaging stays consistent across channels, and the docs never teach an unsafe or wrong install."""

import json
import re
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent


def load(path: str) -> dict:
    return json.loads((ROOT / path).read_text())


def _entry(marketplace: dict) -> dict:
    (entry,) = marketplace["plugins"]
    source = entry["source"]
    # Codex writes a local source as {"source": "local", "path": ...}; Claude Code as a plain path.
    path = source["path"] if isinstance(source, dict) else source
    return {"name": entry["name"], "source": path, "description": entry["description"]}


def test_both_marketplaces_list_the_same_plugin():
    claude = load(".claude-plugin/marketplace.json")
    codex = load(".agents/plugins/marketplace.json")
    assert claude["name"] == codex["name"] == "social-kit"
    assert (
        _entry(claude)
        == _entry(codex)
        == {
            "name": "social-kit",
            "source": "./",
            "description": load(".claude-plugin/plugin.json")["description"],
        }
    )


def test_codex_marketplace_policy():
    (entry,) = load(".agents/plugins/marketplace.json")["plugins"]
    assert entry["policy"] == {"installation": "AVAILABLE", "authentication": "ON_INSTALL"}
    assert entry["category"] == "Productivity"


def test_versions_agree_across_release_files():
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    server = load("server.json")
    assert load(".claude-plugin/plugin.json")["version"] == version
    assert server["version"] == server["packages"][0]["version"] == version
    assert load(".release-please-manifest.json")["."] == version


def test_server_json_marks_only_the_app_secrets_secret():
    (package,) = load("server.json")["packages"]
    assert package["identifier"] == "social-kit"
    assert package["runtimeHint"] == "uvx"
    assert package["transport"] == {"type": "stdio"}
    assert package["packageArguments"] == [{"type": "positional", "value": "mcp"}]
    secret = {var["name"]: var.get("isSecret", False) for var in package["environmentVariables"]}
    assert secret == {
        "SKIT_CONFIG_DIR": False,
        "SKIT_META_APP_ID": False,
        "SKIT_META_APP_SECRET": True,
        "SKIT_META_THREADS_APP_ID": False,
        "SKIT_META_THREADS_APP_SECRET": True,
        "SKIT_INSTAGRAM": False,
        "SKIT_FACEBOOK": False,
        "SKIT_THREADS": False,
    }


def test_readme_claims_the_registry_name():
    name = load("server.json")["name"]
    assert name == "io.github.eukosh/social-kit"
    assert f"<!-- mcp-name: {name} -->" in (ROOT / "README.md").read_text()


def test_privacy_keeps_the_pinned_deletion_heading():
    # The dashboard's data deletion URL links to PRIVACY.md#deleting-your-data.
    assert re.search(r"^## Deleting your data$", (ROOT / "PRIVACY.md").read_text(), re.MULTILINE)


# Docs policy: tokens and secrets reach skit through a prompt or stdin, never an argument or a URL;
# the only package anyone is told to pip install is social-kit.

CODE = re.compile(r"```.*?```|`[^`\n]+`", re.DOTALL)
SECRET_FLAG = re.compile(r"--[\w-]*(?:token|secret|password|api-key)[ =](?![\s<|\\-])", re.IGNORECASE)
SECRET_PARAM = re.compile(
    r"[?&#](?:access_token|input_token|fb_exchange_token|client_secret|app_secret|token|secret|password|api_key)=",
    re.IGNORECASE,
)
META_TOKEN = re.compile(r"\b(?:EAA|THAA|IGAA|IGQV)[A-Za-z0-9]{16,}")
PIP_INSTALL = re.compile(r"\bpip3? install\b([^\n;&|#`]*)")


def policy_violations(text: str) -> list[str]:
    found = []
    for code in (m.group() for m in CODE.finditer(text)):
        found += [f"secret passed as an argument: {m.group()!r}" for m in SECRET_FLAG.finditer(code)]
        for m in PIP_INSTALL.finditer(code):
            for arg in (a.strip("\"'") for a in m.group(1).split()):
                name = re.split(r"[\[=<>~!]", arg, maxsplit=1)[0].lower().replace("_", "-")
                if not arg.startswith("-") and name != "social-kit" and arg != ".":
                    found.append(f"pip install of {arg!r}")
    found += [f"secret in a URL: {m.group()!r}" for m in SECRET_PARAM.finditer(text)]
    found += [f"literal Meta token: {m.group()[:8]}…" for m in META_TOKEN.finditer(text)]
    return found


@pytest.mark.parametrize(
    "text",
    [
        "`skit auth login --token EAABsbCS1iHgBAKZBf`",
        '```sh\nskit auth login --token "$TOKEN"\n```',
        "```sh\nskit auth login --app-secret=abc123\n```",
        "See https://graph.facebook.com/v25.0/me?access_token=abc",
        "Open https://graph.threads.net/oauth/access_token?client_secret=xyz&code=1",
        "```sh\npip install skit\n```",
        "```sh\npip install -U social-kit requests\n```",
        "`pipx run pip install social_kit_extras`",
        "a pasted EAABwzLixnjYBO0ZAZCZBXYZ1234 token",
    ],
)
def test_docs_policy_catches(text):
    assert policy_violations(text)


@pytest.mark.parametrize(
    "text",
    [
        "`skit auth login --token`",
        "```sh\nskit auth login --token            # paste it at the prompt\n```",
        "```sh\npbpaste | skit auth login --token\n```",
        "```sh\nskit auth login --token < token.txt\n```",
        "(`--no-browser` over SSH, `--token` for system-user or Threads tokens)",
        "```sh\npip install social-kit\npip install --upgrade 'social-kit==0.2.0'\n```",
        "on any `pip install` of a name other than `social-kit`",
        "```sh\nuv pip install -e .\n```",
        "https://developers.facebook.com/docs/graph-api/reference/user/accounts?locale=en_US",
    ],
)
def test_docs_policy_allows(text):
    assert not policy_violations(text)


def policed_docs() -> list[Path]:
    paths = {*ROOT.glob("*.md"), *ROOT.glob("docs/**/*.md"), *ROOT.glob("skills/**/*.md")}
    return sorted({path.resolve() for path in paths})


def test_docs_follow_the_policy():
    docs = policed_docs()
    assert ROOT.resolve() / "README.md" in docs
    violations = {str(path.relative_to(ROOT.resolve())): policy_violations(path.read_text()) for path in docs}
    assert {path: found for path, found in violations.items() if found} == {}
