"""One sanitized JSON record per Unity line, stored in bounded gzip batches."""

import gzip
import json
import re
import unicodedata

BATCH_BYTES = 64 * 1024
REDACTED = "[redacted]"

# Suppress whole lines for credentials and personal fields, including quoted,
# escaped JSON and headers. A partial replacement can leak the rest of a value.
PRIVATE = re.compile(
    r"authorization|authenticat(?:ion|e)|\bbearer\b|cookie|passw(?:or)?d|passphrase|"
    r"secret|credential|private[\s_-]*key|api[\s_-]*key|access[\s_-]*key|"
    r"token(?:\b|_)|refresh[_-]?token|jwt\b|signature\s*[:=]|auth[\s_-]*(?:key|code)|"
    r"(?:user|account|player|member|profile|device|android|advertising|client|session|"
    r"platform|kakao|firebase|install|hardware|guild|server|social|customer|app|login)"
    r"[\s_.-]*(?:unique[\s_.-]*)?(?:id|identifier|no|number|key|name|nick|code|uid|uuid|hash|tag|serial)\b|"
    r"(?<![a-z0-9])(?:uid|uuid|guid|udid|aid|gaid|adid|imei|imsi|idfa|androidid|"
    r"nickname|nick|email|telephone|phone|address|chat|birthdate|oauth|otp|pin|"
    r"serialnumber|ssid|networkid|x-auth|x-api-key|x-signature|ipaddress|hardwareidentifier)\b|"
    r"\b(?:id|name|user|account|player|login|key|auth|pwd|session|device|"
    r"email|mail|contact|profile|address|location|latitude|longitude|recipient|sender)"
    r"""[\s"'\\]*[:=]|<\s*(?:user|login|account|password|name|auth)\b|"""
    r"비밀번호|사용자명|닉네임|이메일|계정|전화번호|contraseña|correo electrónico",
    re.IGNORECASE,
)
# These values can usually be removed without losing the diagnostic message.
VALUE = re.compile(
    r"""(?:[a-z][a-z0-9+.-]{0,20}://|www\.|//)[^\s"'<>]+|"""
    r"""(?<!\S)\S+@\S+|"""
    r"""(?:[a-z]:[\\/]|/(?:Users|home|private|var|data|storage|mnt|sdcard|tmp|Volumes)/)[^\r\n]*|"""
    r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?\b|"
    r"(?<!\w)(?:[a-f0-9]{0,4}:){3,7}[a-f0-9]{0,4}(?!\w)|(?<!\w)::[a-f0-9]+\b|"
    r"\b(?:[a-f0-9]{2}[:-]){5}[a-f0-9]{2}\b|"
    r"\b[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}\b|"
    r"\b[a-f0-9]{16,}\b|(?:\+?\d[ .()-]?){8,}\d|"
    r"\beyJ[\w.-]+|(?<![\w])(?=[a-z0-9_+/=-]{24,})(?=[a-z0-9_+/=-]*\d)[a-z0-9_+/=-]+|"
    r"(?<![\w.])[a-z0-9_+/=-]{32,}(?![\w.(])|"
    r"\b(?:sk[-_]|gh[pousr]_|github_pat_|AKIA)[a-z0-9_-]{6,}",
    re.IGNORECASE | re.ASCII,
)
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\u200b-\u200f\u202a-\u202e\ufeff]")
ENCODED = re.compile(r"%[a-fA-F0-9]{2}|\\u[0-9a-fA-F]{4}")


class Filter:
    def __init__(self):
        self.hidden = {}

    def clean(self, body, thread):
        text = CONTROL.sub("", unicodedata.normalize("NFKC", body))
        if "-----BEGIN " in text and "PRIVATE KEY-----" in text:
            self.hidden[thread] = "key"
        if self.hidden.get(thread) == "key":
            if "-----END " in text:
                self.hidden.pop(thread)
            return REDACTED
        continuation = self.hidden.pop(thread, None) == "next"
        if PRIVATE.search(text) or ENCODED.search(text):
            if text.rstrip().lower().endswith((":", "=", "{", "[", "bearer", "basic")):
                self.hidden[thread] = "next"
            return REDACTED
        if continuation:
            return REDACTED
        return VALUE.sub(REDACTED, text)


class UnityLog:
    """Only filtered data enters the buffer. Every completed member stands alone."""

    def __init__(self, path, reserve):
        self.path = path / "unity.jsonl.gz"
        self.reserve = reserve
        self.buffer = bytearray()
        self.pending = self.saved = self.size = self.redacted = self.pending_redacted = 0

    def append(self, item):
        self.buffer.extend(json.dumps(item, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        self.buffer.append(10)
        self.pending += 1
        self.pending_redacted += REDACTED in item["message"]
        if len(self.buffer) >= BATCH_BYTES:
            self.flush()

    def flush(self):
        if not self.pending and self.size:
            return
        block = gzip.compress(self.buffer, compresslevel=1, mtime=0)
        self.reserve(len(block))
        with self.path.open("ab" if self.size else "xb", buffering=0) as output:
            try:
                if output.write(block) != len(block):
                    raise OSError("Incomplete Unity log block")
            except OSError:
                # A partial gzip member would make a normal reader fail at EOF.
                output.truncate(self.size)
                raise
        self.size += len(block)
        self.saved += self.pending
        self.redacted += self.pending_redacted
        self.pending = self.pending_redacted = 0
        self.buffer.clear()

    def stats(self, elapsed_s):
        estimate = round(self.size * 28800 / elapsed_s) if elapsed_s >= 60 and self.saved else None
        return dict(file=self.path.name, saved_lines=self.saved, redacted_lines=self.redacted,
                    bytes=self.size, estimated_bytes_8h=estimate)
