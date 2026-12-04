# Facebook Pages (`skit fb`)

Facebook Pages, acting as the Page. POST is an id (`PAGEID_POSTID`, a bare post id, or a reel's video id) or a facebook.com link carrying the numeric id (`/posts/…`, `/reel/…`, `/videos/…`, `story_fbid=`, `fbid=`). `facebook.com/share/…` and `pfbid…` links carry no usable id: find the post in `fb post list`. Comments, forms and leads by id.

```
skit fb page get
skit fb page insights [--metric M]... [--breakdown B]... [--since T] [--until T] [--daily]
skit fb page audience [--by country|city]...
skit fb page update [--about A] [--description D] [--website URL] [--phone P] [--email E]... [--hours JSON]
    [--picture IMAGE] [--cover IMAGE]
skit fb page settings                    skit fb page settings set NAME VALUE
skit fb page blocked                     skit fb page unblock USER

skit fb post list [--scheduled] [--since T] [--until T] [--insights] [--metric M]...
skit fb post get POST                    skit fb post insights POST [--metric M]... [--breakdown B]...
skit fb post create [MEDIA...] [--text T] [--link URL] [--alt-text A]... [--title T] [--thumb FILE]
    [--reel|--no-reel] [--schedule ISO] [--ai-generated] [--place PAGE_ID] [--collaborator PAGE_ID]...
    [--button TYPE] [--link-title T] [--link-description D] [--link-image URL]
skit fb post update POST [--text T] [--schedule ISO]
skit fb post delete POST                 skit fb post like|unlike POST       skit fb post tagged

skit fb story list                       skit fb story create MEDIA [--ai-generated]
skit fb story delete STORY

skit fb comment list POST [--all] [--order chronological|reverse]           skit fb comment replies COMMENT
skit fb comment create POST [TEXT] [--image IMAGE]
skit fb comment reply COMMENT [TEXT] [--image IMAGE]
skit fb comment update COMMENT TEXT      skit fb comment delete COMMENT
skit fb comment hide|unhide|like|unlike|block COMMENT
skit fb comment dm COMMENT --text T

skit fb dm list [--waiting] [--unread] [--since T]    skit fb dm get CONVERSATION [--all] [--save DIR]
skit fb dm send TARGET [MEDIA...] --text T [--reply-to MESSAGE] [--human-agent]
skit fb dm react MESSAGE [--reaction R]               skit fb dm unreact MESSAGE
skit fb dm seen|block|unblock|spam TARGET

skit fb lead forms                       skit fb lead list FORM [--since T]  skit fb lead get LEAD
```

## Caveats

- `post create` picks the kind from the media: none is a text post (a link post with `--link`), one image a photo, several images one multi-photo post, one video a reel when vertical and 3 to 90 s, else a long-form video (`--reel` / `--no-reel` decide instead). Images and videos never mix.
- `--schedule` takes text, link, photo posts and reels up to 29 days ahead, long-form video up to 6 months. `post list --scheduled` lists them, `post update --schedule` moves one, `post delete` cancels one.
- Meta takes 30 reels per Page per rolling 24 h. Facebook has no `post quota`.
- `story delete` works on video stories only; photo stories expire after 24 h.
- `page update` needs full control of the Page, which a system user's token lacks.
- `comment list --all` lists every reply too, flat, each with its `parent_id`.
- `fb lead` needs extra permissions: the user runs `skit auth login facebook --leads`.
- Insights: totals cover at most 93 days (`range_too_long`); `--daily` takes longer ranges. `post list --metric` asks posts only: reels then carry no `insights` and a `note` says so; `--insights` gives each kind its default set.
- Earnings: `content_monetization_earnings` and `monetization_approximate_earnings` come only through `fb page insights --metric NAME`, for Page admins only, in two value shapes: the first `{currency, microAmount}` (in development at Meta), the second plain USD.

## Recipes

```bash
# Top 10 posts by unique reach over the last 30 days (reels carry no insights with --metric)
skit fb post list --since 30d --metric post_total_media_view_unique --limit 500 \
  | jq '.items | sort_by(-(.insights.post_total_media_view_unique // 0)) | .[:10]'

# Comments on your 5 latest posts that your Page hasn't answered
page=$(skit fb page get | jq -r .id)
skit fb post list --limit 5 | jq -r '.items[].id' | while read -r post; do
  skit fb comment list "$post" --all --limit 500 | jq -c --arg page "$page" '.items as $all
    | ($all | map(select(.user_id == $page) | .parent_id)) as $answered
    | $all[] | select(.user_id != $page and .parent_id == null and (.id | IN($answered[]) | not))'
done

# Conversations waiting on you, with the hours left to answer freely
skit fb dm list --waiting \
  | jq '.items[] | {user_name, text: .last_message.text, hours_left: ((.reply_window_left // 0) / 3600 | floor)}'

# Scheduled posts, soonest first
skit fb post list --scheduled | jq -r '.items | sort_by(.scheduled_publish_time)[]
  | "\(.scheduled_publish_time)  \(.id)  \(.message // "" | .[:60])"'
```

Not in Meta's API: deleting a photo story, story insights, followers by age or gender, a publish quota, reactions other than like, events, albums, Page roles, live video, creating lead forms. More, and what needs App Review: https://github.com/eukosh/social-kit/blob/main/docs/known-limitations.md#facebook-pages
