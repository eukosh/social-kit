"""What the user does in Meta's dashboard, and how a missing permission maps to the commands it breaks and its fix."""

from dataclasses import dataclass

from ..core import operation

APPS = "https://developers.facebook.com/apps/"
CREATE_APP = f"{APPS}creation/"
FACEBOOK_REDIRECT = "http://localhost:8765/callback"
THREADS_REDIRECT = "https://localhost:8765/callback"
PRIVACY_URL = "https://github.com/eukosh/social-kit/blob/main/PRIVACY.md"
DELETION_URL = f"{PRIVACY_URL}#deleting-your-data"
THREADS_INVITES = "https://www.threads.com/settings/account"
PAGE_SETTINGS = "https://www.facebook.com/settings/?tab=linked_instagram"

FACEBOOK_SCOPES = (
    "pages_show_list",
    "pages_read_engagement",
    "pages_manage_posts",
    "pages_manage_engagement",
    "pages_read_user_content",
    "pages_manage_metadata",
    "pages_messaging",
    "read_insights",
    "business_management",
    "instagram_basic",
    "instagram_content_publish",
    "instagram_manage_comments",
    "instagram_manage_insights",
    "instagram_manage_messages",
    "instagram_manage_contents",
    "instagram_manage_engagement",
)
"""What Facebook Login asks for. The live check signed in with exactly these."""
LEAD_SCOPES = ("leads_retrieval", "pages_manage_ads", "ads_management")
"""Only `fb lead` uses them, and only `skit auth login facebook --leads` asks for them: never missed at sign-in."""
THREADS_SCOPES = (
    "threads_basic",
    "threads_content_publish",
    "threads_delete",
    "threads_keyword_search",
    "threads_location_tagging",
    "threads_manage_insights",
    "threads_manage_mentions",
    "threads_manage_replies",
    "threads_profile_discovery",
    "threads_read_replies",
)
"""What Threads' sign-in asks for: every permission the Threads use case offers."""

FB, IG, TH = "facebook", "instagram", "threads"
PAGES_FIX = "Manage everything on your Page → Customize → Permissions: add every permission offered."
INSTAGRAM_FIX = (
    'Manage messaging and content on Instagram → Customize → API setup with Facebook login: click "Add all required '
    'permissions" and "Add required messaging permissions".'
)
INSTAGRAM_EXTRAS = ("instagram_manage_comments", "instagram_manage_insights", "instagram_manage_contents")
INSTAGRAM_EXTRAS_FIX = (
    f"Manage messaging and content on Instagram → Customize → Permissions: add {', '.join(INSTAGRAM_EXTRAS)} "
    "(the button misses them; without the last, posts can't be deleted)."
)
MESSENGER_FIX = (
    "Engage with customers on Messenger from Meta → Customize → Permissions: add every permission offered "
    "(Instagram DMs need it)."
)
LINK_INSTAGRAM = (
    "In the Instagram app, signed in as the account: Profile → Edit profile → Page → connect your Page.",
    f"Or on Facebook, switched to the Page: Settings → Linked accounts → Instagram → Connect ({PAGE_SETTINGS}).",
)
"""The two ways to link an Instagram account to a Page."""
PROFESSIONAL = "The Instagram account must be a professional (business or creator) account."
CLOUDFLARED_NEEDED_FOR = "needed to post local files to Instagram and Threads"
THREADS_FIX = "Access the Threads API → Customize → Permissions: add every permission offered."
REDIRECT_FIX = f"Facebook Login for Business → Settings → Valid OAuth Redirect URIs: add {FACEBOOK_REDIRECT}"


@dataclass(frozen=True)
class Step:
    text: str
    sign_in: str
    """The sign-in that needs it: "facebook" (Facebook Login, for Instagram and Pages alike) or "threads"."""


# One Facebook Login covers Instagram and Pages and asks for every Meta scope, so its steps go together.
USE_CASES = (
    Step("Manage everything on your Page", FB),
    Step("Manage messaging and content on Instagram (API setup with Facebook login)", FB),
    Step("Engage with customers on Messenger from Meta", FB),
    Step("Access the Threads API", TH),
)
STEPS = (
    Step(PAGES_FIX, FB),
    Step(
        f"{INSTAGRAM_FIX} Then on its Permissions, add {', '.join(INSTAGRAM_EXTRAS)} (the button misses them; "
        "without the last, posts can't be deleted).",
        FB,
    ),
    Step(MESSENGER_FIX, FB),
    Step(f"{REDIRECT_FIX}. Development mode accepts any localhost address anyway, so this is belt and braces.", FB),
    Step(
        f"{THREADS_FIX} Then Settings → Redirect "
        f"Callback URLs: add {THREADS_REDIRECT} (Threads refuses http). The Threads app ID and secret are on "
        "App settings → Basic.",
        TH,
    ),
    Step(
        "App roles → Roles → Add People → Threads Tester → your Threads account. Accept the invite on Threads, "
        f"signed in as that account: Settings → Account → Website permissions → Invites ({THREADS_INVITES}).",
        TH,
    ),
)


PRIVACY_STEP = (
    f"App settings → Basic: Privacy Policy URL: {PRIVACY_URL} and Data deletion instructions URL: {DELETION_URL}. "
    "That policy covers skit; an app that does more than skit needs its own. Development mode doesn't enforce "
    "either field."
)


def dashboard(platforms: set[str]) -> str:
    """The one-screen dashboard pass, numbered, with only the steps the sign-ins for `platforms` need."""
    return _numbered(dashboard_steps(platforms))


def dashboard_steps(platforms: set[str]) -> list[str]:
    sign_ins = {TH if platform == TH else FB for platform in platforms}
    cases = "; ".join(case.text for case in USE_CASES if case.sign_in in sign_ins)
    create = (
        f"Create a Business app named social-kit ({CREATE_APP}) with the use cases: {cases}. Leave it in "
        "Development; skip business verification and App Review: your own accounts need neither."
    )
    return [create, *(step.text for step in STEPS if step.sign_in in sign_ins), PRIVACY_STEP]


def facebook_steps() -> str:
    """The Facebook Login steps of the dashboard pass alone: the "check the app" list before a first sign-in."""
    return _numbered(steps_for(FB))


def threads_steps() -> str:
    """The Threads steps of the dashboard pass alone: the "check the app" list before a first Threads sign-in."""
    return _numbered(steps_for(TH))


def steps_for(sign_in: str) -> list[str]:
    return [step.text for step in STEPS if step.sign_in == sign_in]


def _numbered(lines: list[str]) -> str:
    return "\n".join(f"  {number}. {line}" for number, line in enumerate(lines, 1))


def used_scopes(platforms: set[str]) -> set[str]:
    """Every permission an operation on `platforms` declares."""
    return {
        scope
        for each in map(operation.info, operation.OPERATIONS)
        if each.platform.name in platforms
        for scope in each.scopes
        if scope not in each.platform.optional_scopes
    }


def commands_needing(scope: str, platforms: set[str]) -> list[str]:
    return [
        f"skit {each.platform.alias} {each.noun} {each.verb}"
        for each in map(operation.info, operation.OPERATIONS)
        if each.platform.name in platforms and scope in each.scopes
    ]


def fix(scope: str) -> str:
    """Where in the dashboard the app gets `scope`."""
    if scope in INSTAGRAM_EXTRAS:
        return INSTAGRAM_EXTRAS_FIX
    if scope == "pages_messaging":
        return MESSENGER_FIX
    if scope.startswith("instagram_"):
        return INSTAGRAM_FIX
    if scope.startswith("pages_") or scope in ("read_insights", "business_management"):
        return PAGES_FIX
    if scope.startswith("threads_"):
        return THREADS_FIX
    return f"Add {scope} on your app's Use cases page."
