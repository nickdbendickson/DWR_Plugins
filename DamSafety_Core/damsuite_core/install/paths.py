"""Windows install-root rules from the desk plan.

A root is refused when it would hit the failures seen on the PC install:
a space, a tilde, a file:// URL, or a long path. Nothing is created.
"""


class InstallError(ValueError):
    """The install root is not usable. The message names the path."""


def check_root(path):
    """Return None, or raise InstallError. Does not touch the filesystem."""
    text = "" if path is None else str(path)
    reasons = []
    if not text or text.strip() != text or not text.strip():
        reasons.append("empty")
    low = text.lower()
    if " " in text:
        reasons.append("a space")
    if "~" in text:
        reasons.append("a tilde")
    if low.startswith("file:") or "file://" in low:
        reasons.append("a file:// URL")
    # The conda failure was a long path under a user profile. 60 covers
    # C:\\dwr and /opt/dwr and refuses a path built under AppData.
    if len(text) > 60:
        reasons.append("longer than 60 characters")
    if reasons:
        raise InstallError("{}: {}".format(text, ", ".join(reasons)))
    return None


def anuga_choice(argv):
    """-OnlyAnuga installs ANUGA and not LISFLOOD-FP. -SkipAnuga is the reverse.

    Both, or neither spelled two ways, is an error. Absent means install both
    when the buttons say so; this function does not install anything.
    """
    flags = []
    for arg in argv or ():
        word = str(arg).lstrip("-").lower()
        if word in ("onlyanuga", "skipanuga"):
            flags.append(word)
    if len(flags) > 1:
        raise InstallError("give only one of -OnlyAnuga and -SkipAnuga")
    if not flags:
        return "both"
    return "anuga" if flags[0] == "onlyanuga" else "lisflood"
