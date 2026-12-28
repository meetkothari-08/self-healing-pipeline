"""Anonymous Wikipedia editors can appear as IP addresses. Replace them before showing data."""

import ipaddress
import re

IPV4 = re.compile(r"(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?![\d.]*\d)")
IPV6 = re.compile(r"(?<![0-9A-Za-z:])[0-9A-Fa-f]{0,4}(?::[0-9A-Fa-f]{0,4}){2,7}(?![0-9A-Za-z:])")

# Address ranges reserved for documentation, so they can never belong to a person.
FAKE_IPV4 = "192.0.2.1"
FAKE_IPV6 = "2001:db8::1"


def mask_ips(text: str) -> str:
    """Replace every IPv4/IPv6 address in the text with a documentation address."""

    def replace_with(fake: str):
        def replace(match: re.Match[str]) -> str:
            try:
                ipaddress.ip_address(match.group())
            except ValueError:  # e.g. the time 12:34:56 only looks like IPv6
                return match.group()
            return fake

        return replace

    return IPV6.sub(replace_with(FAKE_IPV6), IPV4.sub(replace_with(FAKE_IPV4), text))
