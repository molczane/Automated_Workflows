"""Redact download credentials from user facing messages."""

import re


def redact(text: str) -> str:
    text = re.sub(r"(https?://)[^\s/@]+@", r"\1<redacted>@", text)
    return re.sub(r"([?&](?:token|access_token|sig|key|credential|password)=)[^&\s]+",
                  r"\1<redacted>", text, flags=re.I)
