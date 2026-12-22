from .base import Link, LinkConfig, LinkState
from .plain import PlainLink
from .secure import SecureLink

def make_link(name: str, cfg: LinkConfig) -> Link | None:
    """Returns None for an unknown name. Add "secure" here."""
    if name == "plain":
        return PlainLink(cfg)
    if name == "secure":
        return SecureLink(cfg)
    return None


__all__ = ["Link", "LinkConfig", "LinkState", "make_link"]
