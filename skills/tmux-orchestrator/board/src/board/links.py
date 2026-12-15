"""Which Chrome profile opens a pull request link, by the repository's owner.

A page can only open a link in the Chrome profile it runs in. For an owner listed in links.json in the state
folder, the page asks the server instead, and the server asks Chrome for the profile set there:

    [{"owner": "acme", "chrome_profile": "Profile 2"}]

chrome_profile is the profile's folder name (chrome://version, Profile Path) or its account's email address.
Only a GitHub pull request URL is ever handed to Chrome.
"""
import json
import logging
import re
import subprocess
from collections.abc import Callable
from pathlib import Path

from .config import state_dir
from .prs import URL_RE

log = logging.getLogger(__name__)
OPEN_TIMEOUT = 10  # seconds for `open` to hand the link to Chrome
OWNER_RE = re.compile(r"[A-Za-z0-9_.-]{1,100}")
FOLDER_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _-]{0,63}")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,190}")


class LinkError(Exception):
    """Safe to show on the page."""


def link_rules(home: Path, config: Path | None = None) -> dict[str, str]:
    """Owner, in lower case (GitHub ignores case there), to its Chrome profile. Bad entries are skipped."""
    path = config if config is not None else state_dir(home) / "links.json"
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        log.warning("links file unreadable or not valid JSON; links open in the page's own profile")
        return {}
    rules: dict[str, str] = {}
    for i, e in enumerate(data if isinstance(data, list) else []):
        owner, profile = (e.get("owner"), e.get("chrome_profile")) if isinstance(e, dict) else (None, None)
        if not (isinstance(owner, str) and OWNER_RE.fullmatch(owner) and isinstance(profile, str)
                and (FOLDER_RE.fullmatch(profile) or EMAIL_RE.fullmatch(profile))):
            log.warning("links entry %d skipped: needs an owner and a chrome_profile (folder name or email)", i)
            continue
        rules.setdefault(owner.lower(), profile)
    return rules


def chrome_args(url, rules: dict[str, str]) -> list[str]:
    """The command that opens a pull request in its owner's Chrome profile. LinkError when there is none."""
    m = URL_RE.fullmatch(url) if isinstance(url, str) else None
    if m is None:
        raise LinkError("Not a GitHub pull request link")
    profile = rules.get(m.group(1).split("/")[0].lower())
    if profile is None:
        raise LinkError("No Chrome profile is set for this repository's owner")
    flag = "--profile-email" if "@" in profile else "--profile-directory"
    return ["open", "-na", "Google Chrome", "--args", f"{flag}={profile}", url]


def open_link(url, home: Path, run: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> str:
    argv = chrome_args(url, link_rules(home))
    try:
        r = run(argv, capture_output=True, text=True, timeout=OPEN_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise LinkError("Chrome did not open the link") from e
    if r.returncode != 0:
        raise LinkError("Chrome did not open the link")
    return "Opened in the Chrome profile set for this owner."
