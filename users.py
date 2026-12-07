"""Username handling shared by the web app and the consumer."""
import re

_SPACES = re.compile(r"[\s_]+")


def canonical_username(name):
    """MediaWiki form of a username: underscores become spaces, the first letter is uppercase.

    Usernames are otherwise case-sensitive, so the rest is left alone.
    """
    name = _SPACES.sub(" ", (name or "")).strip()
    return name[:1].upper() + name[1:]
