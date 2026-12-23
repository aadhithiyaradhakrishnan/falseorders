"""Reading resumes and job posts."""

import ipaddress
import re
import socket
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx2

from falseorders.documents import read_pdf, strip_hidden

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
LINK = re.compile(r"(?:https?://|www\.)\S+|\b(?:linkedin|github)\.com/\S+", re.I)
PHONE = re.compile(r"(?<![\w.])\+?\d?[\s.-]*\(?\d{3}\)?[\s.-]+\d{3}[\s.-]+\d{4}(?!\w)")
BULLET = re.compile(r"^\s*[•●▪◦*\-–]\s+")
MAX_BYTES = 2_000_000


class _Text(HTMLParser):
    BLOCK = {"p", "div", "br", "li", "ul", "h1", "h2", "h3", "h4", "tr", "section"}

    def __init__(self):
        super().__init__()
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript"):
            self.skip += 1
        elif tag in self.BLOCK:
            self.out.append("\n- " if tag == "li" else "\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript"):
            self.skip = max(0, self.skip - 1)
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(re.sub(r"\s+", " ", data))


def html_to_text(html: str) -> str:
    parser = _Text()
    parser.feed(html)
    text = "".join(parser.out)
    return re.sub(r"\n\s*\n+", "\n", re.sub(r"\n- \s*\n", "\n- ", text)).strip()


def load_job(path: Path) -> tuple[str, bool]:
    """Return the text a person would see, and whether hidden text was removed."""
    if path.suffix.lower() == ".pdf":
        data = path.read_bytes()
        raw, clean = read_pdf(data), strip_hidden(read_pdf(data, drop_hidden=True))
        return clean.strip(), _words(raw) != _words(clean)
    raw = path.read_text(encoding="utf-8")
    clean = strip_hidden(raw)
    if path.suffix.lower() in (".html", ".htm"):
        # Comments are normal in web pages; only styled-away or invisible text is suspicious.
        no_comments = re.sub(r"<!--.*?-->", "", raw, flags=re.S)
        raw, clean = html_to_text(no_comments), html_to_text(clean)
    return clean.strip(), _words(raw) != _words(clean)


def _words(text: str) -> str:
    return "".join(text.split())


def load_resume(path: Path) -> list[str]:
    """Split a resume into lines, rejoining bullets that wrap."""
    if path.suffix.lower() == ".pdf":
        text = read_pdf(path.read_bytes())
    else:
        text = path.read_text(encoding="utf-8")
    lines: list[str] = []
    in_bullet, wrapped = False, False
    for raw in text.splitlines():
        line = " ".join(raw.split())
        if not line:
            in_bullet = False
        elif BULLET.match(line):
            lines.append(BULLET.sub("", line))
            in_bullet, wrapped = True, False
        elif lines and not line.isupper() and (wrapped or in_bullet and not lines[-1].endswith(".")):
            lines[-1] += " " + line
            wrapped = len(line) > 100
        else:
            lines.append(line)
            # A very long line has almost certainly wrapped at the page margin.
            in_bullet, wrapped = False, len(line) > 100
    if not lines:
        raise ValueError(f"no text found in {path.name}; a scanned resume needs OCR first")
    return lines


def redact(lines: list[str]) -> list[str]:
    """Remove the name line and contact details before a model sees the resume."""
    out = ["[name removed]"]
    for line in lines[1:]:
        for pattern in (EMAIL, LINK, PHONE):
            line = pattern.sub("[removed]", line)
        out.append(line)
    return out


def _public(url: str) -> bool:
    parts = urlparse(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return False
    try:
        infos = socket.getaddrinfo(parts.hostname, None)
    except socket.gaierror:
        return False
    return all(ipaddress.ip_address(i[4][0]).is_global for i in infos)


def fetch(url: str) -> str:
    """Download a public job page. Many job boards refuse this; paste the text instead."""
    with httpx2.Client(timeout=20, headers={"User-Agent": "Mozilla/5.0 (compatible; JobScout)"}) as web:
        for _ in range(4):
            if not _public(url):
                raise ValueError("that address is not a public web page")
            with web.stream("GET", url) as reply:
                if reply.is_redirect:
                    url = urljoin(url, reply.headers["location"])
                    continue
                if reply.status_code != 200:
                    raise ValueError(f"the site answered {reply.status_code}; paste the job text instead")
                data = b""
                for chunk in reply.iter_bytes():
                    data += chunk
                    if len(data) > MAX_BYTES:
                        raise ValueError("that page is too large")
                return data.decode(reply.encoding or "utf-8", "replace")
    raise ValueError("too many redirects")
