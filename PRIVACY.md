# Privacy

This policy covers using `skit` (social-kit) with your own Meta app. skit runs on your computer, and nobody operates a server for it. If your app does more than skit does, it needs its own policy.

- **What it stores:** your Meta app's ID and secret (and the Threads pair), the access tokens from each sign-in, the accounts and Pages those sign-ins reach, your default account per platform, and a log of recent writes (times and targets, no tokens, no content) used to pace them. All of it stays in your user config directory (`~/Library/Application Support/social-kit/` on macOS, `~/.config/social-kit/` on Linux, or `SKIT_CONFIG_DIR`), in files only your user can read.
- **Who it talks to:**
  - **Meta**, to do what you ask: sign in, read your accounts, publish, reply, moderate, message and fetch insights. Your tokens and app secret go only to Meta.
  - **Cloudflare**, when you post a local file to Instagram or Threads. Meta only publishes those from a public URL, so skit serves the file through a temporary Cloudflare Quick Tunnel at a random address while Meta fetches it, and closes the tunnel when the post is published. The file passes through Cloudflare's network in transit. Facebook posts and direct messages upload the file to Meta directly, and media you give as a URL goes to Meta untouched.
  - **PyPI**, once a day at most, to check for a newer skit release. That request shows PyPI your IP address and skit's version.
- **What it collects:** nothing. There is no telemetry, analytics or crash reporting.

Your use of Instagram, Facebook and Threads data also falls under [Meta's Platform Terms](https://developers.facebook.com/terms/), the [Meta Privacy Policy](https://www.facebook.com/privacy/policy/) and each platform's terms.

## Deleting your data

1. Run `skit auth logout --all` to delete your stored logins and tokens.
2. Delete the config directory above to remove your app credentials and everything else skit kept.
3. Revoke the app at Meta:
   - Facebook and Instagram: on Facebook, Settings & privacy → Settings → [Business Integrations](https://www.facebook.com/settings/?tab=business_tools), then remove the app.
   - Threads: in Threads, Settings → Account → Website permissions, then remove the app.

skit keeps no copy anywhere else, so after these steps nothing of yours is left with skit.
