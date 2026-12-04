# Instagram (`skit ig`)

Instagram professional accounts, each linked to a Facebook Page. POST is one of your posts by id, link (`/p/…`, `/reel/…`) or shortcode; anyone else's posts, and all comments, by id. `@USER` reads another professional account instead of yours.

```
skit ig profile get [@USER]
skit ig profile insights [--metric M]... [--breakdown B]... [--since T] [--until T] [--daily]
skit ig profile audience [--by age|gender|country|city]... [--engaged] [--timeframe this_week|this_month]

skit ig post list [@USER] [--collab] [--since T] [--until T] [--insights] [--metric M]...
skit ig post get POST                    skit ig post insights POST [--metric M]... [--breakdown B]...
skit ig post create MEDIA... [--caption C] [--alt-text A] [--cover IMAGE] [--thumb-offset MS] [--no-feed]
    [--ai-generated] [--collaborator @U]... [--tag @U[:x,y]]... [--location PAGE_ID] [--audio AUDIO_ID]
    [--trial manual|auto] [--poll "A|B[|C|D]"] [--comment-prompt] [--sponsor @BRAND]...
skit ig post update POST --comments on|off
skit ig post delete POST                 skit ig post quota
skit ig post like|unlike POST            skit ig post tagged          skit ig post live

skit ig story list                       skit ig story create MEDIA
skit ig story insights STORY             skit ig story delete STORY

skit ig comment list POST [--order newest|top]        skit ig comment replies COMMENT
skit ig comment create POST TEXT         skit ig comment reply COMMENT TEXT
skit ig comment hide|unhide COMMENT      skit ig comment delete COMMENT
skit ig comment dm COMMENT --text T

skit ig dm list [--waiting] [--since T]  skit ig dm get CONVERSATION [--all] [--save DIR]
skit ig dm send TARGET [MEDIA...] --text T [--reply-to MESSAGE] [--human-agent]
skit ig dm react MESSAGE [--reaction love]                skit ig dm unreact MESSAGE
skit ig dm seen|block|unblock|spam TARGET

skit ig hashtag search TAG               skit ig hashtag posts TAG --top|--recent    skit ig hashtag searched
skit ig mention get LINK --from @AUTHOR
skit ig mention reply LINK TEXT --from @AUTHOR [--comment COMMENT]
skit ig collab list                      skit ig collab accept|decline INVITE
skit ig audio search QUERY --music|--original
```

## Caveats

- `post create`: one image is a photo, one video a reel, two or more items a carousel. Video processing can take up to 15 minutes before skit publishes.
- `post quota` shows publishes left in the rolling 24 h (Meta's limit, read live). Check it before a batch.
- `post update` only switches comments on or off: a caption can't be edited after publishing.
- `@USER` (business discovery) reads professional accounts only.
- `hashtag search` and `hashtag posts` each take one of 30 unique hashtags per rolling 7 days; `hashtag searched` shows the slots used.
- Mentions have no feed: `mention get` and `mention reply` start from a link the user has, and need a professional author whose caption mentions you. Story mentions arrive as DMs (`dm get`, kind `story_mention`).
- `comment reply` works on top-level comments only, and not on hidden ones.
- `comment dm`: one private reply per comment, within 7 days of it.
- DMs: past 24 h after their last message, sending needs `--human-agent` (up to 7 days). `dm list` shows `reply_window_left` in seconds. Reading marks nothing seen; `dm seen` does.
- Insights: totals cover at most 30 days (`range_too_long`); `--daily` takes longer ranges. Below 100 followers Meta withholds some metrics, listed in `missing`. Story insights last 24 h, longer when the story is in a highlight. `profile audience --timeframe` is `this_week` or `this_month` only.

## Recipes

```bash
# Top 10 posts by reach over the last 30 days
skit ig post list --since 30d --metric reach --limit 500 \
  | jq '.items | sort_by(-(.insights.reach // 0)) | .[:10]'

# Comments on your 5 latest posts that you haven't answered
me=$(skit ig profile get | jq -r .username)
skit ig post list --limit 5 | jq -r '.items[] | select(.comments_count > 0) | .id' | while read -r post; do
  skit ig comment list "$post" --limit 100 | jq -c --arg me "$me" '.items[] | select(.username != $me)' \
  | while read -r comment; do
      skit ig comment replies "$(jq -r .id <<<"$comment")" \
        | jq -e --arg me "$me" 'any(.items[]; .username == $me)' >/dev/null || echo "$comment"
    done
done

# Conversations waiting on you, with the hours left to answer freely
skit ig dm list --waiting \
  | jq '.items[] | {username, text: .last_message.text, hours_left: ((.reply_window_left // 0) / 3600 | floor)}'

# Publishes left before a batch
skit ig post quota | jq .left
```

Not in Meta's API: caption editing, a feed of mentions, personal accounts' posts, starting a live broadcast, bulk download. More, and what needs App Review: https://github.com/eukosh/social-kit/blob/main/docs/known-limitations.md#instagram
