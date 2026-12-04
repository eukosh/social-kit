# Threads (`skit th`)

Threads accounts, on their own login. A reply is a post in its own right. POST and REPLY are your own by id, threads.com or threads.net link, or shortcode; anyone else's by id. A link to someone else's reply under your post won't resolve: find it in `th reply list POST`. `@USER` reads another account instead of yours.

```
skit th profile get [@USER]              skit th profile follow @USER [--no-browser]
skit th profile insights [--metric M]... [--since T] [--until T] [--daily]
skit th profile audience [--by age|gender|country|city]...

skit th post list [@USER] [--ghost] [--since T] [--until T] [--insights] [--metric M]...
skit th post get POST                    skit th post insights POST [--metric M]...
skit th post create [MEDIA...] [--text T] [--alt-text A]... [--topic NAME] [--link URL]
    [--who-can-reply everyone|following|followers|mentioned|author] [--quote POST] [--poll "A|B[|C|D]"]
    [--ghost] [--spoiler] [--long-text T | --long-text-file PATH] [--long-text-link URL] [--gif GIPHY_ID]
    [--reply-approval] [--countries DE,AT] [--raw]
skit th post delete POST                 skit th post quota
skit th post repost|unrepost POST
skit th post search QUERY [--topic] [--recent] [--author @U] [--type text|image|video] [--since T] [--until T]
skit th post search --history

skit th reply list [TARGET] [--all]      skit th reply insights REPLY [--metric M]...
skit th reply create TARGET [MEDIA...] [--text T] [post create's options, but --ghost and --countries]
skit th reply hide|unhide REPLY          skit th reply delete REPLY
skit th reply pending POST [--ignored]   skit th reply approve|ignore REPLY

skit th mention list [--since T] [--until T]
```

## Caveats

- `post create`: no media is a text post, one image or video an image or video post, 2 to 20 items a carousel. Meta caps text at 500, counting emoji as their UTF-8 bytes; longer text goes in `--long-text` (text posts only). At most 5 distinct links per post.
- Styling works in long text only: `**bold**`, `*italic*`, `==highlight==`, `++underline++`, `~~strike~~`. `||spoiler||` works in both. A backslash escapes a marker; `--raw` sends text as written.
- Conflicting options are refused before anything is sent; `--help` lists them. `--ghost` is text only and archives after 24 h.
- `reply list` without a target lists replies you wrote; with a post, the replies directly under it; `--all` on a root post, the whole conversation flat.
- `reply hide` works on top-level replies under your posts only.
- Per rolling 24 h: 250 posts, 1,000 replies, 100 deletes (`unrepost` counts as one). `post quota` shows them, with a delay.
- No scheduling: run `skit th post create` from a scheduler (recipe below).
- `profile follow` only gives Threads' follow page (opened at a terminal); the user clicks Follow there.
- Insights: profile `views` counts views of the profile, not of posts. Post and reply `views` and `shares` are "in development" at Meta.

## Recipes

```bash
# Publish later: Threads has no scheduling, so hand the command to `at`, cron, launchd or your scheduled tasks
echo "$(command -v skit) th post create --text-file $PWD/post.txt" | at 09:00 tomorrow

# Replies under your 5 latest posts that you haven't answered
me=$(skit th profile get | jq -r .username)
skit th post list --limit 5 | jq -r '.items[] | select(.reposted_post == null) | .id' | while read -r post; do
  skit th reply list "$post" --all --limit 500 | jq -c --arg me "$me" '.items as $all
    | ($all | map(select(.username == $me) | .replied_to)) as $answered
    | $all[] | select(.username != $me and (.id | IN($answered[]) | not))'
done

# Top 10 posts by views over the last 30 days
skit th post list --since 30d --metric views --limit 500 \
  | jq '.items | sort_by(-(.insights.views // 0)) | .[:10]'
```

Not in Meta's API: scheduling, editing, likes, follower and following lists, following, DMs, styling in the main text, poll duration. More, and what needs App Review: https://github.com/eukosh/social-kit/blob/main/docs/known-limitations.md#threads
