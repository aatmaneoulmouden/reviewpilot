"""Bounded, local secret screening. Findings contain offsets, never values.

One Screening instance belongs to one operation. Its optional known-value cache
exists only in memory to catch literal echoes in otherwise unrecognizable text.
"""

import re
from dataclasses import dataclass, field


class ScreeningError(Exception):
    def __init__(self):
        super().__init__("Sensitive content could not be safely screened.")


@dataclass(frozen=True)
class Detection:
    start: int
    end: int
    category: str
    confidence: str = "high"


@dataclass(frozen=True)
class ScreenedText:
    text: str = field(repr=False)
    detections: tuple[Detection, ...]

    @property
    def detected(self) -> bool:
        return bool(self.detections)


# Fixed alternatives and bounded character classes avoid nested quantifiers.
# Assignment matches are deliberately conservative (medium confidence).
_NAME = r"[\w.-]{0,80}(?:api[_-]?key|password|passwd|pwd|secret(?:[_-]?key)?|token|credential|accountkey|sharedaccesskey|clientsecret|private[_-]?key)[\w.-]{0,80}"
_RULES = (
    ("PRIVATE_KEY", re.compile(r"-----BEGIN (?:[A-Z0-9 ]{0,40})PRIVATE KEY-----"), "high"),
    ("GITHUB_TOKEN", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,255}|github_pat_[A-Za-z0-9_]{20,255})\b"), "high"),
    ("OPENAI_KEY", re.compile(r"\bsk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{16,255}\b"), "high"),
    ("AWS_KEY", re.compile(r"\b(?:AKIA|ASIA|AIDA|AROA)[A-Z0-9]{16}\b"), "high"),
    ("CLOUD_KEY", re.compile(r"\b(?:AIza[A-Za-z0-9_-]{35}|xox[baprs]-[A-Za-z0-9-]{10,200})\b"), "high"),
    ("AUTHORIZATION", re.compile(r"(?i)\b(?:bearer|basic)[ \t]+(?P<value>[A-Za-z0-9_~+/.=-]{4,256000})"), "high"),
    ("URL_CREDENTIAL", re.compile(r"[a-zA-Z][a-zA-Z0-9+.-]{0,30}://(?P<value>[^\s/@\"'<>]{1,256000})(?=@)"), "high"),
    ("SECRET_ASSIGNMENT", re.compile(
        rf'''(?ix)(?<![\w.-])(?:["']?{_NAME}["']?)[ \t]{{0,16}}[:=][ \t]{{0,16}}
        (?P<value>"[^"\r\n]{{1,256000}}"|'[^'\r\n]{{1,256000}}'|[^\s,;\r\n"']{{1,256000}})'''), "medium"),
    ("CONNECTION_SECRET", re.compile(r"(?i)\b(?:sig|signature|SharedAccessSignature)[ \t]{0,8}=[ \t]{0,8}(?P<value>[^\s;&\"']{4,256000})"), "medium"),
)
_END_KEY = re.compile(r"-----END (?:[A-Z0-9 ]{0,40})PRIVATE KEY-----")
_PLACEHOLDER = re.compile(r"\[REDACTED:[A-Z_]+\]")


@dataclass(repr=False)
class Screening:
    max_text_bytes: int = 256_000
    max_total_bytes: int = 1_000_000
    max_matches: int = 512
    _known: set[str] = field(default_factory=set, init=False, repr=False)
    _total: int = field(default=0, init=False, repr=False)
    _nodes: int = field(default=0, init=False, repr=False)

    def text(self, value: str) -> ScreenedText:
        try:
            return self._text(value)
        except Exception:
            # Scanner failures must not carry inputs or regex/encoding details.
            raise ScreeningError() from None

    def _text(self, value: str) -> ScreenedText:
        size = len(value.encode("utf-8"))
        self._total += size
        if size > self.max_text_bytes or self._total > self.max_total_bytes or "\x00" in value:
            raise ScreeningError()
        matches = []
        for category, pattern, confidence in _RULES:
            for match in pattern.finditer(value):
                start, end = match.span("value") if "value" in pattern.groupindex else match.span()
                if category == "PRIVATE_KEY":
                    end_key = _END_KEY.search(value, end)
                    if end_key is None:
                        # An incomplete block may conceal arbitrary material.
                        raise ScreeningError()
                    end = end_key.end()
                raw = value[start:end]
                if category == "SECRET_ASSIGNMENT" and raw in {"|", ">", "|-", ">-", "|+", ">+"}:
                    raise ScreeningError()  # Unsupported YAML secret block scalar.
                # Preserve assignment quotes, allowing idempotent screening.
                if len(raw) > 1 and raw[0] in "\"'" and raw[-1] == raw[0]:
                    start, end = start + 1, end - 1
                    raw = value[start:end]
                if _PLACEHOLDER.fullmatch(raw):
                    continue
                matches.append(Detection(start, end, category, confidence))
                if len(matches) > self.max_matches:
                    raise ScreeningError()
        # Literal matching catches echoes without keeping global or persisted maps.
        placeholders = [match.span() for match in _PLACEHOLDER.finditer(value)]
        for secret in self._known:
            offset = 0
            while (start := value.find(secret, offset)) >= 0:
                offset = start + len(secret)
                if any(start < end and offset > begin for begin, end in placeholders):
                    continue
                matches.append(Detection(start, offset, "KNOWN_SECRET"))
                if len(matches) > self.max_matches:
                    raise ScreeningError()
        matches.sort(key=lambda item: (item.start, -item.end))
        merged = []
        for item in matches:
            if merged and item.start < merged[-1].end:
                prev = merged[-1]
                merged[-1] = Detection(prev.start, max(prev.end, item.end), prev.category, prev.confidence)
            else:
                merged.append(item)
        parts, offset = [], 0
        for item in merged:
            raw = value[item.start:item.end]
            if len(raw) >= 4:
                self._known.add(raw)
            if len(self._known) > self.max_matches:
                raise ScreeningError()
            parts.append(value[offset:item.start])
            # Retain physical line count, including diff prefixes on key blocks.
            lines = raw.split("\n")
            parts.append("\n".join(
                (line[:1] if i and line.startswith(("+", "-", " ")) else "")
                + f"[REDACTED:{item.category}]" for i, line in enumerate(lines)))
            offset = item.end
        parts.append(value[offset:])
        return ScreenedText("".join(parts), tuple(merged))

    def tree(self, value, depth: int = 0):
        """Screen every string in JSON-shaped structures, including object keys."""
        try:
            self._nodes += 1
            if depth > 16 or self._nodes > 10_000:
                raise ScreeningError()
            if isinstance(value, str):
                return self.text(value).text
            if isinstance(value, list):
                return [self.tree(item, depth + 1) for item in value]
            if isinstance(value, dict):
                result = {}
                for key, item in value.items():
                    safe_key = self.tree(key, depth + 1)
                    if not isinstance(safe_key, str) or safe_key in result:
                        raise ScreeningError()
                    result[safe_key] = self.tree(item, depth + 1)
                return result
            if value is None or type(value) in (bool, int, float):
                return value
            raise ScreeningError()
        except Exception:
            raise ScreeningError() from None


def screen_model(model, screening: Screening | None = None):
    """Revalidate after redaction: oversized replacements or invalid paths fail closed."""
    try:
        import json

        screening = screening or Screening()
        source = model.model_dump(mode="json")
        screening.tree(source)
        safe = screening.tree(source)
        return type(model).model_validate_json(json.dumps(safe))
    except Exception:
        raise ScreeningError() from None
