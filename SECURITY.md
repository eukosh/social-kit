# Security policy

## Reporting a vulnerability

Please report security issues privately through
[GitHub's private vulnerability reporting](https://github.com/eukosh/social-kit/security/advisories/new),
not in a public issue. You can expect a first reply within a week.

Only the latest release gets security fixes.

## What social-kit stores

`skit auth login` saves your Meta app secrets and the access tokens of each sign-in as
plain JSON files in the user config directory: the directory is owner-only (`0700`), the
files `0600`, and skit refuses to read or write them through a symlink. The CLI and the MCP
server share them. [ADR 0001](docs/adr/0001-secrets-in-plain-local-files.md) explains why
they are not in the OS keychain.

Facebook Page tokens don't expire, so treat these files like a password: don't commit or
share them. `skit auth logout` deletes a login, and removing the app under Business
Integrations on Facebook and under Website permissions on Threads revokes it at Meta.

Pass tokens to `skit auth login --token` at its prompt or on stdin, never as an argument
or in a URL: both end up in shell history and process lists.

## Local files and the tunnel

Posting a local file to Instagram or Threads serves it through a temporary Cloudflare
Quick Tunnel at an unguessable address, only that file, and only until the post is
published. Anyone who learns the address in that window can fetch the file. Pass a URL you
host instead if that matters for a file.

## Deletes

Deletes ask for confirmation, but that protects against mistakes, not against a malicious
program that holds a token. Anything with the token can call Meta's API directly.
