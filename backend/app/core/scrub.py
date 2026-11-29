"""Bounded, pure pattern filtering for error diagnostics, without a person directory."""

from http import HTTPStatus
import re
from uuid import UUID
from urllib.parse import parse_qsl

from app.core.iban import mod97
from app.core.request_id import is_valid_request_id

# Bound work and disclosure per diagnostic string, before running any patterns.
MAX_SCRUB_CHARS = 8192
REQUEST_HEADER_ALLOWLIST = ("content-type", "content-length", "accept", "user-agent", "x-request-id")

# Token-start anchors prevent retries at every suffix of a hostile long token.
# All token/whitespace repetitions are bounded; repeated groups have disjoint
# separators so they cannot partition the same input in exponentially many ways.
# Underscores delimit filename parts; preceding digits may delimit an IBAN.
_EMAIL = re.compile(r"(?<![^\W_]|[.!#$%&'*+/=?^`{|}~-])[\w.!#$%&'*+/=?^`{|}~-]{1,64}@(?:[^\W_]|-){1,63}(?:\.(?:[^\W_]|-){1,63}){1,127}(?![^\W_]|[.-])")
_IBAN = re.compile(r"(?<![^\W\d_])[A-Z]{2}\d{2}(?:[ -]?[A-Z0-9]){11,30}(?![^\W_])", re.I)
# IBANs that _IBAN refuses (dots between the groups, letters before the country code) are masked when the country
# is in the IBAN registry (SWIFT, ISO 13616), the candidate has exactly that country's length and the checksum
# holds. One length per country gives a candidate one end; no chain of words or dotted names can end a mask early.
_IBAN_LENGTHS = {code[:2]: int(code[2:]) for code in """
AD24 AE23 AL28 AT20 AZ28 BA20 BE16 BG22 BH22 BI27 BR29 BY28 CH21 CR22 CY28 CZ24 DE22 DJ27 DK18 DO28 EE20 EG29 ES24 FI18
FK18 FO18 FR27 GB22 GE22 GI23 GL18 GR27 GT28 HN28 HR21 HU28 IE22 IL23 IQ23 IS26 IT27 JO30 KW30 KZ20 LB28 LC32 LI21 LT20
LU20 LV21 LY25 MC27 MD24 ME22 MK19 MN20 MR27 MT31 MU30 NI28 NL18 NO15 OM23 PK24 PL28 PS29 PT25 QA29 RO24 RS22 RU33 SA24
SC31 SD18 SE24 SI19 SK24 SM27 SO23 ST25 SV28 TL23 TN24 TR26 UA29 VA22 VG24 XK20 YE30
""".split()}
_IBAN_START = re.compile(r"[A-Z]{2}\d{2}", re.I)
_IBAN_TAILS = {length: re.compile(rf"(?:[ .-]?[A-Z0-9]){{{length - 4}}}(?![^\W_])", re.I) for length in set(_IBAN_LENGTHS.values())}
_IBAN_SEPARATORS = re.compile(r"[ .-]")
# The IBAN, address, phone and key-value masks are written into the text as noncharacters (reserved for internal
# use), one per masked character, which no pattern reads as part of a word, a number or a date. The text keeps its
# length, so the rules behind a mask see the text as they saw it behind main's tags, and the checked IBANs, found on
# the text before any of these masks, are applied by position at the end; `_render_masks` turns each run of one mask
# into its tag.
_FILL = {"iban": "\ufdd0", "phone": "\ufdd1", "address": "\ufdd2", "name": "\ufdd3"}
_TAGS = {fill: f"[redacted:{kind}]" for kind, fill in _FILL.items()}
_FILLED = re.compile("([\ufdd0-\ufdd3])\\1*")
_UUID = re.compile(r"(?<![a-f0-9])[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}(?![a-f0-9])", re.I)
_PHONE_NUMBER = r"(?:\+\d|\(\d|\d)[\d ()/-]{5,62}\d"
# A phone number is no part of a word, path or decimal ("1.2345678"); a letter or
# a sentence-final "." around it is fine, a word character after "." is not.
_PHONE_BEFORE = r"(?<![\w+/-])(?<!\d\.)"
_PHONE_AFTER = r"(?![\w-]|\.\w)"
# The repetition of `_PHONE_NUMBER` is bounded, so one step reads at most 65 characters and a hostile run is not
# rescanned from every start. A masked number that ends before more phone characters goes on in steps of that size
# from its end, with the same end as the number (a protected UUID behind it is an end too): a run of phone
# characters is masked to its end whatever its length.
_PHONE_MORE = {right: re.compile(rf"[\d ()/-]{{0,62}}\d(?:{'(?=[ ()/-]*$)|' if right else ''}{_PHONE_AFTER})") for right in (False, True)}
# A protected UUID is a token boundary. Keep the existing anchors elsewhere;
# capture phone-grammar separators at those edges so they survive redaction.
# The leading separator branch is lazy to retain a semantic '(' phone prefix.
_PHONE_AT_UUID = {
    (left, right): re.compile(
        rf"(?P<prefix>{'^[ ()/-]*?|' if left else ''}{_PHONE_BEFORE})"
        rf"(?P<number>{_PHONE_NUMBER})"
        rf"(?P<suffix>{'[ ()/-]*$|' if right else ''}{_PHONE_AFTER})"
    )
    for left in (False, True)
    for right in (False, True)
}
_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_ADDRESS = re.compile(r"(?<![\w-])[\w-]{1,64}(?:straße|strasse|str\.)[ \t]{1,8}\d{1,6}[a-z]?(?:[ \t]{0,4}[-/][ \t]{0,4}\d{1,6}[a-z]?)?(?!\w)", re.I)
_TITLE_WORD = r"[A-ZÀ-ÖØ-Þ][a-zßà-öø-ÿ]{1,63}(?:-[A-ZÀ-ÖØ-Þ][a-zßà-öø-ÿ]{1,31})?"
_NAME_WORD = rf"(?:{_TITLE_WORD}|[A-ZÀ-ÖØ-Þ]{{2,64}})"
_NAME = re.compile(rf"\b{_TITLE_WORD}(?:[ \t]{{1,3}}{_TITLE_WORD}){{1,3}}\b")
_COMMA_NAME = re.compile(rf"\b{_NAME_WORD},[ \t]{{1,3}}{_NAME_WORD}\b", re.I)
_PARTICLE_NAME = re.compile(rf"\b(?:{_TITLE_WORD}[ \t]{{1,3}})?(?:(?:van|von|de|da|zu)[ \t]{{1,3}}){{1,3}}{_TITLE_WORD}\b")
_OWNER_NAME = re.compile(r"(?i)\b(owner[ \t]{1,8})[^\W\d_][\w'-]{0,63}([ \t]{1,8}not found)\b")
# Main masks the value of "Key (<key>)=(<value>)" when the key has at most 128 and the value at most 512 characters,
# counted behind its tags. The caps are judged by `_judged_length` on the text that still has the masks as fillers, so
# the masks that this module adds cannot push a detail over them; the pattern reads up to six times the caps, the
# most that a mask shortens a text (an address of 101 characters is a tag of 18).
_KEY_LIMIT, _VALUE_LIMIT = 128, 512
_KEY_VALUE = re.compile(rf"\b(Key[ \t]{{1,8}}\()([^()\r\n]{{1,{6 * _KEY_LIMIT}}})(\)[ \t]{{0,8}}=[ \t]{{0,8}}\()([^()\r\n]{{0,{6 * _VALUE_LIMIT}}})\)")
_ERROR_CONTEXT = re.compile(r"(?i)\b(?:exception|traceback)\b")
_INFO_LINE = re.compile(r"(?i)^[ \t]{0,8}INFO\b")
_HTTP_REASON = re.compile(r"\b(?:" + "|".join(re.escape(status.phrase) for status in sorted(HTTPStatus, key=lambda status: -len(status.phrase))) + r")\b", re.I)
_PG_DETAIL = re.compile(r"(?im)^[ \t]{0,32}(?:DETAIL:|HINT:|Failing row contains[ \t]{1,8}\(|Key[ \t]{1,8}\()[^\r\n]{0,8192}(?:\r?\n|$)")
_BEARER = re.compile(r"(?i)\bBearer[ \t]{1,8}[A-Za-z0-9._~+/-]{1,8192}={0,8}")
_JWT = re.compile(r"(?<![\w.-])\.?[A-Za-z0-9_-]{16,4096}\.[A-Za-z0-9_-]{0,4096}\.[A-Za-z0-9_-]{16,4096}(?![\w.-])")
_HEADER = re.compile(r'''(?i)(?<![\w-])(authorization|cookie|set-cookie)["']?[ \t]{0,8}[:=][ \t]{0,8}[^\r\n]{1,8192}''')
_ASSIGNMENT_KEY = re.compile(r'''(?<![\w-])([\w-]{1,64})["']?[ \t]{0,8}[:=][ \t]{0,8}''')
_CREDENTIAL_VALUE = re.compile(r'''"[^"\r\n]{0,8192}(?:"|$)|'[^'\r\n]{0,8192}(?:'|$)|[^\s,;&"']{1,8192}''')
_URI_AUTH = re.compile(r"(?i)(?<![a-z0-9+.-])([a-z][a-z0-9+.-]{0,31}://)[^/\s?#@]{1,512}@")
_QUERY = re.compile(r"([?&][^\s?&=#]{1,128})=([^&\s#\"'<>]{0,8192})")
_SECRET_KEY = re.compile(r"password|passwd|pwd|token|secret|api[_-]?key|session", re.I)
_PASSWORD_KEY = re.compile(r"password|passwd|pwd", re.I)
_TRACKER_ID = re.compile(r"[a-f0-9]{16,32}", re.I)
_TRACKER_ID_LENGTHS = {"event_id": 32, "trace_id": 32, "span_id": 16, "parent_span_id": 16}


def _mask_assignments(value: str) -> str:
    # Scan disjoint spans. Nonsecret keys consume only their prefix, so a
    # traceback prefix or nested assignment cannot hide a following secret.
    parts = []
    start = position = 0
    while match := _ASSIGNMENT_KEY.search(value, position):
        position = match.end()
        if not _SECRET_KEY.search(match[1]):
            continue
        credential = _CREDENTIAL_VALUE.match(value, position)
        if credential is None:
            continue
        kind = "password" if _PASSWORD_KEY.search(match[1]) else "token"
        parts.extend((value[start:match.start()], f"{match[1]}=[redacted:{kind}]"))
        start = position = credential.end()
    parts.append(value[start:])
    return "".join(parts)


def _outside_uuids(value: str):
    # The spans between canonical UUIDs, with whether a UUID bounds each on the left or right.
    start = 0
    for identity in (*_UUID.finditer(value), None):
        end = identity.start() if identity is not None else len(value)
        yield start, end, start > 0, identity is not None
        if identity is not None:
            start = identity.end()


def _mask_outside_uuids(value: str, mask) -> str:
    # Exclude canonical UUID spans from IBAN/phone matching. `mask` learns whether
    # a UUID bounds the text on the left or right. Other candidates retain their
    # existing conservative filtering; only dotted or glued IBANs need a registry length and a checksum.
    parts = []
    position = 0
    for start, end, left, right in _outside_uuids(value):
        parts.extend((value[position:start], mask(value[start:end], left, right)))
        position = end
    parts.append(value[position:])
    return "".join(parts)


def _mask_iban_text(text: str, *_) -> str:
    return _IBAN.sub(lambda match: _FILL["iban"] * len(match[0]), text)


def _checked_iban_spans(value: str) -> list[tuple[int, int]]:
    # The IBANs that _IBAN refuses (dots between the groups, letters before the country code) and that pass the
    # registry's length and the checksum. Every start is tried on its own, so a token in front of an IBAN ("WE51",
    # "MD47", the "DB11" in a BIC) cannot end a mask inside the IBAN behind it; the spans may overlap what _IBAN masks.
    spans = []
    for begin, end, *_ in _outside_uuids(value):
        text = value[begin:end]
        for start in _IBAN_START.finditer(text):
            length = _IBAN_LENGTHS.get(start[0][:2].upper())
            tail = _IBAN_TAILS[length].match(text, start.end()) if length else None
            if tail is not None:
                iban = _IBAN_SEPARATORS.sub("", text[start.start():tail.end()]).upper()
                if mod97(iban[4:] + iban[:4]) == 1:
                    spans.append((begin + start.start(), begin + tail.end()))
    return spans


def _is_phone_number(number: str) -> bool:
    if _ISO_DATE.fullmatch(number):
        return False
    return number.startswith(("+", "0", "(")) or any(separator in number for separator in " ()/-")


def _mask_phone_text(text: str, left: bool, right: bool) -> str:
    pattern = _PHONE_AT_UUID[left, right]
    parts = []
    position = 0
    while match := pattern.search(text, position):
        if not _is_phone_number(match["number"]):
            parts.append(text[position:match.end()])
            position = match.end()
            continue
        start = match.start("number")
        end = match.end("number")
        while more := _PHONE_MORE[right].match(text, end):
            end = more.end()
        parts.extend((text[position:start], _FILL["phone"] * (end - start)))
        position = end
    parts.append(text[position:])
    return "".join(parts)


def _judged_length(text: str) -> int:
    # The length that main judged: a run of one mask is a tag there. A run longer than its tag counts as the tag, a
    # shorter one as itself, so a text is never judged longer than main judged it.
    return len(text) - sum(max(0, len(run[0]) - len(_TAGS[run[1]])) for run in _FILLED.finditer(text))


def _within_caps(key: str, value: str) -> bool:
    return _judged_length(key) <= _KEY_LIMIT and _judged_length(value) <= _VALUE_LIMIT


def _mask_key_value(match: re.Match) -> str:
    if not _within_caps(match[2], match[4]):
        return match[0]
    return match[1] + match[2] + match[3] + _FILL["name"] + ")"


def _render_masks(plain: str, value: str, ibans: list[tuple[int, int]]) -> str:
    # `plain` is the text before the IBAN, address and phone masks, `value` the same text with them. The checked IBANs
    # win over what was masked inside them. A "Key (...)=(...)" detail is found on `plain`, so that a phone number
    # which runs on across its closing parenthesis cannot hide it, and again on `value`, where a parenthesis inside
    # a mask is gone as it is behind main's tags; its caps are judged on `value`. Each run of one mask becomes one tag.
    chars = list(value)
    for start, end in ibans:
        chars[start:end] = _FILL["iban"] * (end - start)
    for match in _KEY_VALUE.finditer(plain):
        if match[4] and _within_caps("".join(chars[match.start(2):match.end(2)]), "".join(chars[match.start(4):match.end(4)])):
            chars[match.start(4):match.end(4)] = _FILL["name"] * len(match[4])
    value = _KEY_VALUE.sub(_mask_key_value, "".join(chars))
    return _FILLED.sub(lambda match: _TAGS[match[1]], value)


def _mask_names(value: str, *, error_context: bool) -> str:
    value = _COMMA_NAME.sub("[redacted:name]", value)
    value = _PARTICLE_NAME.sub("[redacted:name]", value)
    if not error_context:
        return value
    # Keep HTTP reason phrases intact even next to other capitalized words.
    parts = []
    start = 0
    for match in _HTTP_REASON.finditer(value):
        parts.extend((_NAME.sub("[redacted:name]", value[start:match.start()]), match[0]))
        start = match.end()
    parts.append(_NAME.sub("[redacted:name]", value[start:]))
    return "".join(parts)


def scrub_text(value: str, *, error_context: bool = False) -> str:
    """Mask bounded diagnostic text; generic names need an error context."""
    truncated = len(value) > MAX_SCRUB_CHARS
    value = value[:MAX_SCRUB_CHARS]
    error_context = error_context or (bool(_ERROR_CONTEXT.search(value)) and not _INFO_LINE.match(value))
    value = _PG_DETAIL.sub("", value)
    value = _HEADER.sub(lambda m: f"{m[1]}: [redacted:header]", value)
    value = _QUERY.sub(r"\1=[redacted:query]", value)
    value = _URI_AUTH.sub(r"\1[redacted:password]@", value)
    value = _mask_assignments(value)
    value = _BEARER.sub("[redacted:token]", value)
    value = _JWT.sub("[redacted:token]", value)
    value = _EMAIL.sub("[redacted:email]", value)
    ibans = _checked_iban_spans(value)
    plain = value
    value = _mask_outside_uuids(value, _mask_iban_text)
    value = _ADDRESS.sub(lambda match: _FILL["address"] * len(match[0]), value)
    value = _mask_outside_uuids(value, _mask_phone_text)
    value = _render_masks(plain, value, ibans)
    value = _OWNER_NAME.sub(r"\1[redacted:name]\2", value)
    value = _mask_names(value, error_context=error_context)
    return value + ("[truncated]" if truncated else "")


def scrub(value, *, error_context: bool = True):
    """Copy an error event, filtering every container and allowed header value."""
    if isinstance(value, str):
        return scrub_text(value, error_context=error_context)
    if isinstance(value, (list, tuple)):
        return [scrub(item, error_context=error_context) for item in value]
    if not isinstance(value, dict):
        return value
    result = {}
    for key, item in value.items():
        normalized = str(key).lower().replace("-", "_")
        if normalized in {"user", "vars", "body", "request_body", "cookies", "pre_context", "context_line", "post_context", "server_name"}:
            continue
        if normalized == "request" and isinstance(item, dict):
            result[key] = scrub({k: v for k, v in item.items() if str(k).lower() not in {"data", "body", "cookies"}}, error_context=error_context)
        elif normalized == "headers":
            allowed = {k: v for k, v in item.items() if str(k).lower() in REQUEST_HEADER_ALLOWLIST} if isinstance(item, dict) else {}
            result[key] = scrub(allowed, error_context=error_context)
        elif normalized in {"request_id", "x_request_id"} and is_valid_request_id(item):
            result[key] = item
        elif normalized in _TRACKER_ID_LENGTHS and isinstance(item, str) and len(item) == _TRACKER_ID_LENGTHS[normalized] and _TRACKER_ID.fullmatch(item):
            result[key] = item
        elif normalized == "organization_id" and isinstance(item, str):
            try:
                result[key] = str(UUID(item))
            except ValueError:
                result[key] = scrub(item, error_context=error_context)
        elif normalized in {"authorization", "cookie", "set_cookie", "proxy_authorization"}:
            result[key] = "[redacted:header]"
        elif normalized in {"query_string", "query"}:
            if isinstance(item, str):
                result[key] = "&".join(f"{scrub_text(k)}=[redacted:query]" for k, _ in parse_qsl(item[:MAX_SCRUB_CHARS], keep_blank_values=True))
                if len(item) > MAX_SCRUB_CHARS:
                    result[key] += "[truncated]"
            else:
                result[key] = "[redacted:query]"
        elif _SECRET_KEY.search(normalized):
            result[key] = "[redacted:password]" if _PASSWORD_KEY.search(normalized) else "[redacted:token]"
        elif normalized in {"name", "first_name", "last_name", "full_name", "display_name", "username"}:
            result[key] = "[redacted:name]"
        else:
            result[scrub_text(str(key))] = scrub(item, error_context=error_context or normalized == "exception")
    return result
