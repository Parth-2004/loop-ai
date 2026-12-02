"""External signal sources used to learn the brand: the public website and the owner's mailbox (IMAP)."""
import email
import html as html_lib
import imaplib
import ipaddress
import re
import socket
from email import policy
from urllib.parse import urljoin, urlsplit

import httpx


MAX_PAGE_BYTES = 1_000_000
MAX_REDIRECTS = 5
_REDIRECT_CODES = {301, 302, 303, 307, 308}


def _validate_public_url(url: str) -> str:
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Invalid website URL") from exc
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Website URL must be a public HTTP or HTTPS address")
    if port not in (None, 80 if parsed.scheme == "http" else 443):
        raise ValueError("Website URLs may only use the standard HTTP or HTTPS port")
    host = parsed.hostname
    try:
        addresses = [ipaddress.ip_address(host)]
    except ValueError:
        try:
            addresses = [ipaddress.ip_address(item[4][0]) for item in socket.getaddrinfo(
                host, port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM
            )]
        except (OSError, ValueError) as exc:
            raise ValueError("Website host could not be resolved") from exc
    if not addresses or any(not address.is_global for address in addresses):
        raise ValueError("Website host must resolve only to public IP addresses")
    return url


def fetch_website_text(url: str) -> str:
    if not url:
        return ""
    target = url if re.match(r"^https?://", url, re.I) else f"https://{url}"
    headers = {"User-Agent": "Mozilla/5.0 (compatible; LoopAI/1.0; +brand-analysis)"}
    with httpx.Client(headers=headers, timeout=15, follow_redirects=False) as client:
        for redirect_count in range(MAX_REDIRECTS + 1):
            target = _validate_public_url(target)
            with client.stream("GET", target) as r:
                if r.status_code in _REDIRECT_CODES:
                    if redirect_count == MAX_REDIRECTS:
                        raise ValueError("Website exceeded the redirect limit")
                    location = r.headers.get("location")
                    if not location:
                        r.raise_for_status()
                        raise ValueError("Website redirect has no destination")
                    target = urljoin(target, location)
                    continue
                r.raise_for_status()
                chunks = []
                size = 0
                for chunk in r.iter_bytes():
                    size += len(chunk)
                    if size > MAX_PAGE_BYTES:
                        raise ValueError("Website response is too large")
                    chunks.append(chunk)
                page = b"".join(chunks).decode(r.encoding or "utf-8", errors="replace")
                break
        else:
            raise ValueError("Website exceeded the redirect limit")
    meta = "\n".join(
        re.findall(r"<meta[^>]+(?:name|property)=[\"'](?:description|og:description|og:title)[\"'][^>]*content=[\"']([^\"']+)", page, re.I)
    )
    return f"{meta}\n{html_to_text(page)}"[:30000]

def html_to_text(page: str) -> str:
    page = re.sub(r"<(script|style|noscript|svg|iframe)[\s\S]*?</\1>", " ", page, flags=re.I)
    page = re.sub(r"<[^>]+>", " ", page)
    return re.sub(r"\s+", " ", html_lib.unescape(page)).strip()


# ---------- IMAP ----------
def _connect(cfg: dict) -> imaplib.IMAP4:
    port = int(cfg.get("port") or 993)
    m = imaplib.IMAP4_SSL(cfg["host"], port, timeout=30) if cfg.get("secure", True) else imaplib.IMAP4(cfg["host"], port, timeout=30)
    m.login(cfg["user"], cfg["pass"])
    return m


def test_imap(cfg: dict):
    m = _connect(cfg)
    m.logout()


def _find_sent(m: imaplib.IMAP4) -> str | None:
    typ, boxes = m.list()
    names = []
    for raw in boxes or []:
        line = raw.decode(errors="ignore") if isinstance(raw, bytes) else str(raw)
        match = re.match(r'\((?P<flags>[^)]*)\) "?(?P<sep>[^"]*)"? (?P<name>.+)$', line)
        if not match:
            continue
        name = match.group("name").strip()
        if "\\Sent" in match.group("flags"):
            return name
        names.append(name)
    return next((n for n in names if "sent" in n.lower()), None)


def _read_folder(m: imaplib.IMAP4, mailbox: str, limit: int, label: str) -> list[dict]:
    typ, _ = m.select(mailbox if mailbox.startswith('"') else f'"{mailbox}"', readonly=True)
    if typ != "OK":
        return []
    typ, data = m.search(None, "ALL")
    ids = (data[0] or b"").split()[-limit:]
    out = []
    for mid in ids:
        typ, msg_data = m.fetch(mid, "(RFC822)")
        raw = next((part[1] for part in msg_data if isinstance(part, tuple)), None)
        if not raw:
            continue
        msg = email.message_from_bytes(raw, policy=policy.default)
        body = msg.get_body(preferencelist=("plain", "html"))
        text = body.get_content() if body else ""
        if body is not None and body.get_content_type() == "text/html":
            text = html_to_text(text)
        text = re.sub(r"(?m)^>.*$", "", text).strip()  # strip quoted replies
        if text:
            out.append({"folder": label, "subject": str(msg.get("subject", "")), "text": text[:4000]})
    return out


def fetch_email_samples(cfg: dict, sent_limit: int = 25, inbox_limit: int = 25) -> list[dict]:
    """Reads the most recent sent mail (style) and inbox mail (topics)."""
    m = _connect(cfg)
    try:
        emails = []
        sent = _find_sent(m)
        if sent:
            emails += _read_folder(m, sent, sent_limit, "sent")
        emails += _read_folder(m, "INBOX", inbox_limit, "inbox")
        return emails
    finally:
        try:
            m.logout()
        except Exception:
            pass
