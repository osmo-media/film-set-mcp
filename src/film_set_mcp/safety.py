"""Safety rules shared by every driver.

Three tiers:
  observe   read only. The default.
  operate   change settings, start and stop recording, drive lights.
  never     erase, format, delete, firmware, licenses, network. Not reachable
            from any tool in this server, whatever the mode.
"""

from __future__ import annotations

import re

OBSERVE = "observe"
OPERATE = "operate"
MODES = (OBSERVE, OPERATE)

# Values that must never leave the server (the ARRI Web Remote, for one,
# returns the WiFi password of the network it joined in clear text).
SECRET_NAME = re.compile(r"(password|passphrase|secret|pin$)", re.I)

# Raw variable names an agent may never write, in any mode.
NEVER_WRITE = re.compile(
    r"(password|wlan|network|license|systemdate|erase|format|factory|update|"
    r"bluetooth|cap|boot|power|lock|delete|reset|sup|shutdown|eject|wifi|pin|upgrade|import|export|auth)",
    re.I,
)


class Refused(Exception):
    """An action was blocked by a safety rule. The message says which one."""


def redact(name: str, value):
    if isinstance(value, str) and value and SECRET_NAME.search(name):
        return "[redacted]"
    return value


def require_operate(mode: str, what: str) -> None:
    if mode != OPERATE:
        raise Refused(
            f"{what} is blocked: the server is in '{mode}' mode (read only). "
            "A person has to turn on operate mode (FILM_SET_MODE=operate, or mode in the config file) to allow changes."
        )


def require_writable_name(name: str) -> None:
    if NEVER_WRITE.search(name):
        raise Refused(
            f"'{name}' is on the never-write list (network, passwords, licenses, "
            "erase, format, firmware, power). No mode unlocks it."
        )
