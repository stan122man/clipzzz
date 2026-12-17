"""Public Clipzzz destinations. A fork should change these before publishing."""

from __future__ import annotations

import re
from urllib.parse import urlencode

REPOSITORY = "stan122man/clipzzz"
GITHUB = f"https://github.com/{REPOSITORY}"
X_HANDLE = "thestandard122"
# X's DM composer takes the numeric user ID, not the screen name.
X_RECIPIENT = "1965523664884977664"


def support_links(version: str) -> dict[str, str]:
    """Only the public version goes to the issue form. Never include the draft or captures."""
    params = {"template": "bug_report.yml"}
    if re.fullmatch(r"[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}", version):
        params["version"] = version
    return {
        "issue": f"{GITHUB}/issues/new?{urlencode(params)}",
        "feature": f"{GITHUB}/discussions/new?category=ideas",
        "message": f"https://x.com/messages/compose?recipient_id={X_RECIPIENT}",
        "profile": f"https://x.com/{X_HANDLE}",
        "handle": f"@{X_HANDLE}",
        "releases": f"{GITHUB}/releases",
    }
