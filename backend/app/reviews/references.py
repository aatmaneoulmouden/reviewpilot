"""Shared validation for repository-relative paths and immutable report links."""

import re
from urllib.parse import quote

MAX_LINE = 2_147_483_647


def valid_path(path: str) -> bool:
    return (
        1 <= len(path) <= 512
        and "\\" not in path
        and not re.match(r"^[A-Za-z]:", path)
        and all(part not in {"", ".", ".."} for part in path.split("/"))
        and all(ord(char) >= 32 and ord(char) != 127 and not 0xD800 <= ord(char) <= 0xDFFF for char in path)
    )


def code_link(repository: str, sha: str, path: str | None,
              start: int | None, end: int | None) -> str | None:
    if (not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+", repository)
            or repository.split("/")[1] in {".", ".."}
            or not re.fullmatch(r"[0-9a-f]{40}", sha)
            or path is None or not valid_path(path)
            or type(start) is not int or type(end) is not int
            or not 1 <= start <= end <= min(start + 50, MAX_LINE)):
        return None
    anchor = f"#L{start}" if start == end else f"#L{start}-L{end}"
    query = "?plain=1" if path.lower().endswith(".md") else ""
    return f"https://github.com/{repository}/blob/{sha}/{quote(path, safe='/')}{query}{anchor}"
