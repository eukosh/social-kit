# social-kit

<!-- mcp-name: io.github.eukosh/social-kit -->

[![CI](https://github.com/eukosh/social-kit/actions/workflows/ci.yml/badge.svg)](https://github.com/eukosh/social-kit/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/social-kit?cacheSeconds=3600)](https://pypi.org/project/social-kit/)
[![Python](https://img.shields.io/pypi/pyversions/social-kit?cacheSeconds=3600)](https://pypi.org/project/social-kit/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](https://github.com/eukosh/social-kit/blob/main/LICENSE)

CLI (`skit`) and MCP server for Instagram, Facebook Pages and Threads, built on Meta's official APIs. Let Claude Code, Codex, Cursor or Claude Desktop publish, reply, moderate, answer messages and read insights on your accounts, or run the same commands in your own terminal.

social-kit is an independent open-source project. It is not affiliated with, endorsed by or sponsored by Meta.

## Quick start

```sh
uv tool install social-kit
skit auth login      # one-time Meta app setup, then sign in
```

Or run it without installing: `uvx --from social-kit skit auth login`.

You need [uv](https://docs.astral.sh/uv/getting-started/installation/), an Instagram professional account linked to a Facebook Page, a Page, a Threads account, or any mix of them, and your own Meta developer app. `skit auth login` walks you through creating the app: it opens each dashboard page, says what to click, and signs you in. The app stays in development mode, so there is no business verification and no App Review. To post local files to Instagram and Threads, also install [`cloudflared`](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/).

```sh
skit ig profile get                               # your Instagram account
skit ig post list --since 30d --metric reach      # last month's posts with their reach
skit fb comment list POST                         # comments on a Page post
skit th post create photo.jpg --text "Hello"      # a Threads image post
```

Every command prints JSON. `skit --help` lists them all.

## Use it from your agent

### Skill: Claude Code, Codex, Cursor and other shell agents

A skill teaches the agent the CLI. It loads only when a task touches Instagram, Facebook or Threads.

```sh
claude plugin install social-kit --marketplace eukosh/social-kit   # Claude Code
codex plugin marketplace add eukosh/social-kit                     # Codex, then:
codex plugin add social-kit@social-kit
npx skills add eukosh/social-kit -g                                # Cursor and others
```

The plugin carries the skill only. Install `skit` itself with `uv tool install social-kit`.

### MCP: Claude Desktop and other MCP clients

`skit mcp` serves the same operations as tools. In Claude Code:

```sh
claude mcp add skit -- uvx social-kit mcp
```

In clients configured with JSON:

```json
{
  "mcpServers": {
    "skit": { "command": "uvx", "args": ["social-kit", "mcp"] }
  }
}
```

The server uses the logins from `skit auth login`, which you run in your own terminal: sign-ins and secrets never pass through the agent. Not set up yet? The model can walk you through the dashboard steps with the `setup_guide` tool.

## Files and environment variables

App credentials and logins live in the user config directory (`~/Library/Application Support/social-kit/` on macOS, `~/.config/social-kit/` on Linux) as owner-only files. These environment variables override them:

| Variable | Purpose |
|---|---|
| `SKIT_CONFIG_DIR` | The whole config directory |
| `SKIT_META_APP_ID`, `SKIT_META_APP_SECRET` | Your Meta app's ID and secret |
| `SKIT_META_THREADS_APP_ID`, `SKIT_META_THREADS_APP_SECRET` | Your Meta app's Threads ID and secret |
| `SKIT_INSTAGRAM`, `SKIT_FACEBOOK`, `SKIT_THREADS` | The account or Page to work on by default |

## Privacy and terms

skit runs on your machine with your own Meta app. Your tokens go only to Meta. [PRIVACY.md](https://github.com/eukosh/social-kit/blob/main/PRIVACY.md) says what it stores and who it talks to, and how to delete everything; [TERMS.md](https://github.com/eukosh/social-kit/blob/main/TERMS.md) covers use. What Meta's APIs don't let skit do is in [known limitations](https://github.com/eukosh/social-kit/blob/main/docs/known-limitations.md).

## Contributing

See [CONTRIBUTING.md](https://github.com/eukosh/social-kit/blob/main/CONTRIBUTING.md). Report security issues privately, as [SECURITY.md](https://github.com/eukosh/social-kit/blob/main/SECURITY.md) describes.

## License

[MIT](https://github.com/eukosh/social-kit/blob/main/LICENSE). social-kit is not affiliated with Meta. Instagram, Facebook and Threads are trademarks of Meta Platforms, Inc.
