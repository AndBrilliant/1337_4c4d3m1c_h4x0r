#!/usr/bin/env python3
"""
check-citations — graduated-consensus citation verifier (v2).

Pipeline per citation:
  1. Parse the .tex: extract every \\bibitem{key}... entry, and every
     \\cite{...} call in the body (with surrounding context).
  2. Cross-check orphans: cite-without-bibitem and bibitem-without-cite.
  3. Resolve evidence in this order:
       a) Local PDF at <refs_dir>/<key>.pdf if --refs-dir given.
       b) Fetch the canonical URL (DOI > arXiv > raw URL).
       c) If bibitem is ISBN-only with no URL, mark as "no-fetch" but
          still pass to LLMs (books are verifiable by prior knowledge).
  4. CLASSIFY THE FETCH BEFORE CALLING LLMs:
       - OK         → substantive content present; proceed to LLM verdict.
       - BLOCKED    → CAPTCHA, "Redirecting" stub, cookie wall, etc.
                      → HARD FAIL, skip LLMs (no model spend, no
                        prior-knowledge PASS).
       - HTTP_ERROR → 4xx/5xx                                     → HARD FAIL.
       - NETWORK    → timeout/DNS/etc.                            → HARD FAIL.
       - NO_URL     → ISBN-only book (no URL in bibitem)          → LLM verdict.
       - PDF        → local PDF was extracted                     → LLM verdict.
  5. For OK / NO_URL / PDF cases, send to opus / gpt-5.4 / deepseek
     in parallel for the 4-dimension JSON verdict.
  6. Aggregate. Unanimous PASS = clean. Any dissent or hard FAIL is
     surfaced.

Usage:
  python3 check_citations.py <paper.tex>
      [--refs-dir <dir>]    # look for <dir>/<key>.pdf for each bibitem
      [--bib refs.bib]      # original BibTeX for the v3.6 completeness lint
                            # (journal/booktitle/volume/pages presence);
                            # auto-detected from \bibliography{} beside the tex
      [--report report.md]  # write Markdown report (else stdout)
      [--cap-usd 5.00]      # hard cost cap
      [--workers 3]         # parallel model calls per citation
      [--only KEY1,KEY2]    # subset for testing

api_client.py is vendored alongside this script — it handles API-key loading
from ~/.keys/<service>, cost capping, and model dispatch.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

# api_client.py + metadata_check.py are vendored next to this file.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import api_client  # type: ignore
from metadata_check import metadata_check, MetadataReport  # type: ignore
from bib_to_bibitems import parse_bib as parse_bibtex  # type: ignore

MODELS_TO_USE = ["opus55", "gpt62sol", "dsv4pro"]  # 2026-11-23: Drew's lineup (Opus5/GPT-6.2Sol/DS-V4Pro via router) — speed

# v4.0 — publication gate.  Version is machine-readable: every report
# (Markdown + JSON) states it, and clients (OpenCode, LibreChat) must show
# the same value; verify_checker.sh enforces this across machines.
CHECKER_VERSION = "4.1"


def checker_git_commit() -> str:
    try:
        out = subprocess.run(
            ["git", "-C", str(Path(__file__).resolve().parent),
             "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=5)
        return out.stdout.strip() or "unknown"
    except Exception:
        return "unknown"


def sha256_file(path: Path) -> str:
    import hashlib
    return hashlib.sha256(path.read_bytes()).hexdigest()
PDFTOTEXT_BIN = shutil.which("pdftotext") or "/opt/homebrew/bin/pdftotext"

# Full-text gate (v3.4, BINDING).  A citation may reach a green PASS ONLY when
# its claim was verified against the actual document text — i.e. a parsed PDF.
# Crossref metadata, publisher landing pages, and abstract stubs confirm that
# the citation *points to a real paper of the right identity*, but they do NOT
# let any model check whether that paper *supports the manuscript's claim*.
# Verifying claim-support without the text is not verification.  So: no parsed
# full-text PDF → never PASS.  Such citations land in a distinct "NEEDS FULL
# TEXT (PDF)" bucket, not in PASS and not in HARD FAIL.  A real paper's
# pdftotext output runs to many KB; this floor rejects abstract/stub captures.
FULL_TEXT_MIN_CHARS = 3000

# Mechanical PDF lock (v3.5, BINDING — Drew's rule).  When True (the default),
# a citation is HARD-FAILED *mechanically, before any LLM call*, unless a local
# file named exactly <key>.pdf exists in a refs location AND yields
# >= FULL_TEXT_MIN_CHARS of extractable text.  No file → fail.  Scanned/empty
# file → fail.  This is not a soft "needs full text" flag (that was v3.4): it
# is a pre-LLM gate, so the model layer is never even reached without the paper
# in hand.  The deterministic Crossref identity check still runs (it is free
# and catches fabricated DOIs), but it cannot upgrade a no-PDF citation to PASS.
# Disable with --no-pdf-required to restore the v3.4 URL-fallback behavior.
_PDF_REQUIRED = True

# ── .tex parsing ──────────────────────────────────────────────────────

CITE_RE = re.compile(r"\\cite[a-zA-Z]*\*?(?:\[[^\]]*\])?\{([^}]+)\}")
BIBITEM_SPLIT = re.compile(r"\\bibitem\s*(?:\[[^\]]*\])?\s*\{([^}]+)\}")
DOI_RE = re.compile(r"(?:https?://(?:dx\.)?doi\.org/|doi:\s*|DOI:\s*)"
                    r"([0-9]{2}\.[0-9]{3,9}/[^\s,}\\]+)", re.IGNORECASE)
DOI_BARE_RE = re.compile(r"\b(10\.[0-9]{3,9}/[^\s,}\\]+)")
ARXIV_RE = re.compile(
    r"arXiv:\s*([a-z\-]+(?:\.[A-Z]{2})?/?[0-9]{4,7}|[0-9]{4}\.[0-9]{4,5})",
    re.IGNORECASE,
)
URL_RE = re.compile(r"\\url\{([^}]+)\}|(https?://[^\s,}\\]+)")
ISBN_RE = re.compile(r"ISBN[\s:-]*([0-9X\-]{10,17})", re.IGNORECASE)


def strip_tex_comments(text: str) -> str:
    out = []
    for line in text.splitlines():
        i = 0
        while i < len(line):
            if line[i] == "%" and (i == 0 or line[i - 1] != "\\"):
                break
            i += 1
        out.append(line[:i])
    return "\n".join(out)


def split_body_and_bib(tex: str) -> tuple[str, str]:
    m = re.search(r"\\begin\{thebibliography\}.*?\\end\{thebibliography\}",
                  tex, re.DOTALL)
    if not m:
        return tex, ""
    return tex[:m.start()] + tex[m.end():], m.group(0)


@dataclass
class BibItem:
    key: str
    raw: str
    doi: str = ""
    arxiv: str = ""
    url: str = ""
    isbn: str = ""
    # v4.0 native-BibTeX fields (empty in \bibitem mode).  When present the
    # deterministic identity check uses these structured values instead of
    # re-parsing rendered bibitem text — the parser whose heuristics once
    # produced first-author "Systems" and "Human".
    entry_type: str = ""
    title: str = ""
    bib_authors: list[str] = field(default_factory=list)
    bib_etal: bool = False

    def canonical_url(self) -> str:
        if self.doi:
            return f"https://doi.org/{self.doi.rstrip('.,;)')}"
        if self.arxiv:
            return f"https://arxiv.org/abs/{self.arxiv.rstrip('.,;)')}"
        if self.url:
            return self.url
        return ""


def bib_surnames(author_field: str) -> tuple[list[str], bool]:
    """Surnames from a BibTeX author field + whether 'others' truncates.

    'and'-separated names; surname = final whitespace token, with a leading
    lowercase von-particle kept attached (van der Waals -> van der Waals).
    'others'/et-al. mark truncation.
    """
    names = re.split(r"\s+and\s+|\s*\&\s*", author_field.strip())
    out, etal = [], False
    for n in names:
        n = n.strip().strip(",")
        if not n:
            continue
        if re.fullmatch(r"(others|et al\.?|u\. a\.)", n, re.IGNORECASE):
            etal = True
            continue
        n = n.replace("{", " ").replace("}", " ")
        toks = [t for t in n.split() if t]
        if not toks:
            continue
        sur = toks[-1]
        if len(toks) > 1 and toks[-2][:1].islower():
            sur = toks[-2] + " " + sur
        out.append(sur.lower())
    return out, etal


def native_bibitems(bib_path: Path) -> tuple[list["BibItem"], list[str]]:
    """Parse a real .bib into BibItems. Returns (items, errors).

    v4.0 native mode: the checker audits the ACTUAL bibliography file
    (fields read structurally), never a converted rendering. Duplicate keys
    are a hard parse error — a duplicate silently shadows an entry and was
    one of the ways stale state masqueraded as an audit.
    """
    entries = parse_bibtex(bib_path.read_text(encoding="utf-8",
                                              errors="replace"))
    items, errors, seen = [], [], set()
    for e in entries:
        etype = (e.get("type") or "").lower()
        if etype in ("comment", "string", "preamble"):
            continue
        key = e.get("key", "?")
        if key in seen:
            errors.append(f"duplicate BibTeX key: '{key}'")
            continue
        seen.add(key)
        authors, etal = bib_surnames(e.get("author", ""))
        venue = (e.get("journal") or e.get("booktitle") or "").strip()
        raw_bits = [e.get("author", ""), e.get("title", "")]
        if venue:
            raw_bits.append(venue)
        for f in ("volume", "pages", "year"):
            if e.get(f):
                raw_bits.append(e[f])
        doi = (e.get("doi") or "").strip().rstrip(",")
        eprint = (e.get("eprint") or "").strip().rstrip(",")
        if doi:
            raw_bits.append(f"doi:{doi}")
        if eprint:
            raw_bits.append(f"arXiv:{eprint}")
        bi = BibItem(key=key, raw=" ".join(b for b in raw_bits if b),
                     doi=doi, arxiv=eprint,
                     url=(e.get("url") or "").strip(),
                     entry_type=etype,
                     title=re.sub(r"[{}]", "", e.get("title", "")),
                     bib_authors=authors, bib_etal=etal)
        items.append(bi)
    return items, errors


def parse_bibitems(bib: str) -> list[BibItem]:
    if not bib:
        return []
    parts = BIBITEM_SPLIT.split(bib)
    items: list[BibItem] = []
    for i in range(1, len(parts), 2):
        key = parts[i].strip()
        raw = parts[i + 1] if i + 1 < len(parts) else ""
        raw = re.split(r"\\end\{thebibliography\}", raw)[0].strip()
        bi = BibItem(key=key, raw=raw)
        if m := DOI_RE.search(raw):
            bi.doi = m.group(1)
        elif m := DOI_BARE_RE.search(raw):
            bi.doi = m.group(1)
        if m := ARXIV_RE.search(raw):
            bi.arxiv = m.group(1)
        if m := URL_RE.search(raw):
            bi.url = (m.group(1) or m.group(2) or "").rstrip(".,;)")
        if m := ISBN_RE.search(raw):
            bi.isbn = m.group(1)
        items.append(bi)
    return items


def find_cite_contexts(body: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for m in CITE_RE.finditer(body):
        keys = [k.strip() for k in m.group(1).split(",")]
        # Keep numerical tables attached to their citation. A 240-character
        # prefix can cut off every input row when the citation follows a table.
        start = max(0, m.start() - 1200)
        end = min(len(body), m.end() + 1200)
        ctx = re.sub(r"\s+", " ", body[start:end]).strip()
        for k in keys:
            out.setdefault(k, []).append(ctx)
    return out


# ── PDF extraction ────────────────────────────────────────────────────

def extract_pdf_text(pdf_path: Path, max_chars: int | None = 60000) -> tuple[str, str]:
    """Return (text, error). Uses pdftotext (Poppler) for reliability.

    We grab the first ~60 KB because we need enough for title, authors,
    abstract, and the body passages that carry a cited claim.  The old
    12 KB default silently truncated papers whose cited claim sits past
    the abstract (e.g. a mid-paper quote or a theorem stated late in the
    work), producing false CLAIM FAILs the LLM could not even see.
    """
    if not PDFTOTEXT_BIN or not Path(PDFTOTEXT_BIN).is_file():
        return "", (f"pdftotext binary not found at {PDFTOTEXT_BIN}; "
                    f"install poppler (brew install poppler)")
    try:
        result = subprocess.run(
            [PDFTOTEXT_BIN, "-q", "-layout", "-enc", "UTF-8",
             str(pdf_path), "-"],
            capture_output=True, text=True, timeout=30,
        )
        if result.returncode != 0:
            return "", f"pdftotext rc={result.returncode}: {result.stderr.strip()}"
        text = result.stdout
        # Collapse runs of whitespace but preserve paragraph breaks
        text = re.sub(r"[ \t]+", " ", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        return (text if max_chars is None else text[:max_chars]), ""
    except subprocess.TimeoutExpired:
        return "", "pdftotext timeout (30s)"
    except Exception as e:  # noqa: BLE001
        return "", f"{type(e).__name__}: {e}"


# ── URL fetching ──────────────────────────────────────────────────────

TAG_RE = re.compile(r"<[^>]+>")
SCRIPT_RE = re.compile(r"<(script|style)\b.*?</\1>", re.IGNORECASE | re.DOTALL)
META_RE = re.compile(
    r'<meta[^>]+(?:name|property)=["\']([^"\']+)["\'][^>]+content=["\']'
    r"([^\"']+)[\"'][^>]*>",
    re.IGNORECASE,
)

# Patterns that prove a fetch was bot-blocked or returned a redirect stub.
# These must match either the page title or appear within the first ~2 KB
# of stripped content for the fetch to be classified as BLOCKED.
BLOCK_TITLE_RES = [
    re.compile(r"^\s*Redirecting\s*$", re.IGNORECASE),
    re.compile(r"Captcha", re.IGNORECASE),
    re.compile(r"Just a moment", re.IGNORECASE),
    re.compile(r"Access\s*Denied", re.IGNORECASE),
    re.compile(r"Attention\s*Required", re.IGNORECASE),
    re.compile(r"Bot\s*Verification", re.IGNORECASE),
    re.compile(r"Are you (a )?human", re.IGNORECASE),
    re.compile(r"checking your browser", re.IGNORECASE),
]
BLOCK_CONTENT_RES = [
    re.compile(r"cookieAbsent", re.IGNORECASE),
    re.compile(r"cookies?_not_supported", re.IGNORECASE),
    re.compile(r"Please enable (cookies|JavaScript)", re.IGNORECASE),
    re.compile(r"cf-(error|browser-verification)", re.IGNORECASE),
    re.compile(r"Radware", re.IGNORECASE),
    re.compile(r"PerimeterX", re.IGNORECASE),
    re.compile(r"DataDome", re.IGNORECASE),
]
# Final-URL patterns that signal a bot-block redirect target.
BLOCK_URL_RES = [
    re.compile(r"validate\.perfdrive\.com", re.IGNORECASE),
    re.compile(r"cookieAbsent", re.IGNORECASE),
    re.compile(r"/captcha", re.IGNORECASE),
]


def fetch_url(url: str, *, timeout: float = 25.0,
              max_bytes: int = 200_000) -> dict[str, Any]:
    out: dict[str, Any] = {
        "status": 0, "final_url": "", "title": "", "meta": {},
        "text_excerpt": "", "pdf": False, "error": "",
    }
    if not url:
        out["error"] = "no canonical URL available"
        return out
    req = urllib.request.Request(url, headers={
        "User-Agent": "check-citations/2.0 (academic citation verifier)",
        "Accept": "text/html,application/xhtml+xml,application/pdf;q=0.9,*/*;q=0.5",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            out["status"] = resp.status
            out["final_url"] = resp.url
            ctype = resp.headers.get("Content-Type", "").lower()
            data = resp.read(max_bytes)
            if "application/pdf" in ctype or out["final_url"].endswith(".pdf"):
                out["pdf"] = True
                out["text_excerpt"] = f"[PDF at {out['final_url']}; not parsed]"
                return out
            try:
                html = data.decode("utf-8", errors="replace")
            except Exception:
                html = data.decode("latin-1", errors="replace")
            for m in META_RE.finditer(html):
                name = m.group(1).lower()
                if name.startswith(("citation_", "dc.", "og:", "og:title",
                                    "twitter:title", "description")):
                    out["meta"][name] = m.group(2)
            tm = re.search(r"<title[^>]*>(.*?)</title>", html,
                           re.IGNORECASE | re.DOTALL)
            if tm:
                out["title"] = re.sub(r"\s+", " ", tm.group(1)).strip()
            # v3.1: keep the raw <head>-meta block so author extraction can
            # recover ALL citation_author values (META_RE-based dict
            # collapses duplicates to the last value, losing co-authors).
            head_m = re.search(r"<head\b[^>]*>(.*?)</head>", html, re.IGNORECASE | re.DOTALL)
            out["raw_meta_text"] = head_m.group(1)[:20000] if head_m else html[:20000]
            visible = SCRIPT_RE.sub("", html)
            visible = TAG_RE.sub(" ", visible)
            visible = re.sub(r"\s+", " ", visible).strip()
            out["text_excerpt"] = visible[:6000]
    except urllib.error.HTTPError as e:
        out["status"] = e.code
        out["error"] = f"HTTP {e.code}: {e.reason}"
    except Exception as e:  # noqa: BLE001
        out["error"] = f"{type(e).__name__}: {e}"
    return out


def classify_fetch(fetched: dict[str, Any], url: str) -> tuple[str, str]:
    """Return (classification, reason).

    classification ∈ {"ok", "blocked", "http_error", "network_error", "no_url", "pdf_passthrough"}.
    """
    if not url:
        return "no_url", "bibitem has no URL (ISBN-only or other non-online)"
    if fetched.get("error") and not fetched.get("status"):
        return "network_error", fetched["error"]
    status = fetched.get("status", 0)
    if status and status >= 400:
        return "http_error", f"HTTP {status}: {fetched.get('error', '')}"
    if fetched.get("pdf"):
        return "pdf_passthrough", "fetched a PDF directly; not parsed"
    title = fetched.get("title", "")
    text = fetched.get("text_excerpt", "")
    final = fetched.get("final_url", "")
    for pat in BLOCK_TITLE_RES:
        if pat.search(title):
            return "blocked", f"title matches bot-block pattern: {title[:120]!r}"
    for pat in BLOCK_URL_RES:
        if pat.search(final):
            return "blocked", f"final URL matches bot-block redirect: {final[:120]!r}"
    for pat in BLOCK_CONTENT_RES:
        if pat.search(text[:3000]):
            return "blocked", f"content matches bot-block pattern: {pat.pattern}"
    # Sanity check: HTTP 200 with almost no content is suspicious
    if status == 200 and len(text) < 200 and not fetched.get("meta"):
        return "blocked", f"HTTP 200 but content is only {len(text)} chars and no meta"
    return "ok", ""


# ── Evidence assembly ─────────────────────────────────────────────────

@dataclass
class Evidence:
    """Unified container of whatever we have for one bibitem."""
    source: str       # "pdf" | "url" | "none"
    pdf_path: Path | None = None
    fetched: dict[str, Any] | None = None
    pdf_text: str = ""
    pdf_full_text: str = ""
    pdf_error: str = ""
    classification: str = ""    # ok / blocked / http_error / network_error / no_url / pdf
    reason: str = ""

    @property
    def is_hard_fail(self) -> bool:
        # Strict policy: no evidence → HARD FAIL.  This includes:
        #   - blocked / http_error / network_error: tried to fetch, server
        #     refused or returned garbage.
        #   - no_url: bibitem has no DOI / arXiv / URL at all (ISBN-only book,
        #     or a malformed bibitem).  Previously this went to LLMs which
        #     would PASS from prior knowledge — exactly the failure mode
        #     v3.0+ was designed to prevent.  If a citation can't be
        #     auto-resolved, the user must drop a local PDF at
        #     <refs_dir>/<key>.pdf so the local-PDF flow takes over.
        return self.classification in {"blocked", "http_error",
                                        "network_error", "no_url",
                                        "no_pdf", "pdf_no_text"}

    @property
    def has_full_text(self) -> bool:
        """True only when we hold the actual document body (a parsed PDF of
        real length).  This — not metadata identity — is what licenses a green
        PASS.  Landing pages, Crossref records, abstract stubs, and unparsed
        PDF pass-throughs all return False: the claim cannot be verified
        against them, so the citation must route to NEEDS FULL TEXT, not PASS.
        """
        return (self.source == "pdf"
                and len((self.pdf_text or "").strip()) >= FULL_TEXT_MIN_CHARS)

    @property
    def text_for_prompt(self) -> str:
        if self.source == "pdf":
            return self.pdf_text or f"[pdftotext error: {self.pdf_error}]"
        if self.fetched:
            return self.fetched.get("text_excerpt", "") or \
                   (f"[ERROR: {self.fetched.get('error','')}]"
                    if self.fetched.get("error") else "(empty)")
        return "(no evidence)"

    @property
    def title_for_prompt(self) -> str:
        if self.source == "pdf":
            return f"[local PDF: {self.pdf_path.name if self.pdf_path else '?'}]"
        if self.fetched:
            return self.fetched.get("title", "") or "(none)"
        return "(none)"

    @property
    def meta_for_prompt(self) -> dict[str, str]:
        if self.fetched:
            return self.fetched.get("meta", {}) or {}
        return {}

    @property
    def status_for_prompt(self) -> int:
        if self.source == "pdf":
            return 200  # treat PDF as successful
        if self.fetched:
            return self.fetched.get("status", 0)
        return 0

    @property
    def final_url_for_prompt(self) -> str:
        if self.source == "pdf":
            return f"file://{self.pdf_path}" if self.pdf_path else ""
        if self.fetched:
            return self.fetched.get("final_url", "") or "(no fetch)"
        return ""


def _camel_to_snake(s: str) -> str:
    """KaneMele2005 → kane_mele_2005.  XiaoChangNiu2010 → xiao_chang_niu_2010."""
    out: list[str] = []
    for i, ch in enumerate(s):
        if ch.isupper() and i > 0 and (s[i-1].islower() or s[i-1].isdigit()):
            out.append("_")
        if ch.isdigit() and i > 0 and s[i-1].isalpha():
            out.append("_")
        out.append(ch.lower())
    return "".join(out)


def _local_stash_paths(key: str) -> list[Path]:
    """Return candidate PDF paths to probe BEFORE web fetch.

    Order: (1) ~/refs/<key>.pdf (user's personal cache, exact-key match);
           (2) ~/claude/paper-tools/literature/**/<slot>/<slot>.pdf — the
           curated library, where slot is the snake_case'd key.

    The library is consulted ONLY for the PDF file itself — never for
    one_pager.md or any other metadata, which can be stale.  The PDF
    bytes are the evidence; everything else in the library is hearsay.
    """
    home = Path.home()
    out: list[Path] = []
    # 1) Personal stash
    out.append(home / "refs" / f"{key}.pdf")
    # 2) Curated literature library — direct slot-name guess
    lib = home / "claude" / "paper-tools" / "literature"
    if lib.is_dir():
        slot = _camel_to_snake(key)
        # Direct slot/slot.pdf hit (any topic folder)
        out.extend(lib.glob(f"*/{slot}/{slot}.pdf"))
        # Fuzzy glob: slot contains the snake-cased key as substring
        # (catches kane_mele_2005 when key is just KaneMele)
        out.extend(lib.glob(f"*/*{slot}*/*.pdf"))
    # Dedup while preserving order
    seen, dedup = set(), []
    for p in out:
        if p not in seen:
            seen.add(p)
            dedup.append(p)
    return dedup


# ── PDF acquisition ladder (v3.5) ─────────────────────────────────────
# When no local PDF exists, try to FETCH one automatically, in a strict
# order of trust, BEFORE giving up:
#     1. OPEN / PREPRINT  — Unpaywall, Semantic Scholar, OpenAlex, arXiv,
#                           institutional repositories.  Legal, free, preferred.
#     2. JOURNAL          — the publisher's own PDF via the DOI (usually
#                           paywalled / bot-blocked, but try).
#     3. LAST RESORT      — Sci-Hub mirrors.  OFF by default; enable with
#                           --allow-scihub.  "Dodgy shit", explicitly last.
# Every candidate is downloaded to a temp file and VERIFIED to (a) be a real
# PDF, (b) carry >= FULL_TEXT_MIN_CHARS of text, and (c) actually match the
# cited title — so we never save the wrong paper (cf. the hallucinated-HAL-URL
# incident).  Only a verified hit is written to <refs_dir>/<key>.pdf.  If the
# whole ladder fails, acquire_pdf returns None and the citation HARD-FAILS:
# the user must download it by hand.  No PDF, no audit — full stop.
UNPAYWALL_EMAIL = "andrew@amb-aero.com"
SCIHUB_MIRRORS = ["https://sci-hub.se", "https://sci-hub.st", "https://sci-hub.ru"]
_ALLOW_SCIHUB = True   # ON by default (Drew, 2026-08-09); disable with --no-scihub


def _bib_title(raw: str) -> str:
    """Pull the quoted title out of a bibitem (``Title,'' convention)."""
    m = re.search(r"``(.+?)''", raw, re.DOTALL)
    if not m:
        m = re.search(r'"(.+?)"', raw, re.DOTALL)
    t = (m.group(1) if m else "").strip().rstrip(",.")
    return re.sub(r"\s+", " ", re.sub(r"[\\{}]|\\emph|\\textbf", "", t))


def _bib_first_author(raw: str) -> str:
    """Surname of the first author in a bibitem (text before the ``title'')."""
    head = re.split(r"``|\"", raw, 1)[0]
    head = re.sub(r"[\\{}~]|\\emph|\\textbf|et al\.?", " ", head)
    first = re.split(r",| and ", head.strip())[0]
    words = [w for w in re.findall(r"[A-Za-z][A-Za-z'-]+", first) if len(w) > 1]
    return words[-1] if words else ""


def _http_json(url: str, timeout: float = 15.0) -> dict:
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": f"check-citations/3.5 (mailto:{UNPAYWALL_EMAIL})",
            "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read(800_000))
    except Exception:
        return {}


def _github_token() -> str:
    for p in (Path.home() / ".keys" / "github",):
        try:
            t = p.read_text(encoding="utf-8").strip()
            if t:
                return t
        except Exception:
            pass
    return ""


def _github_default_branch(repo: str, token: str) -> str:
    try:
        req = urllib.request.Request(
            f"https://api.github.com/repos/{repo}",
            headers={"Authorization": f"token {token}",
                     "User-Agent": "check-citations",
                     "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read(50_000)).get("default_branch", "main")
    except Exception:
        return "main"


def _github_pdf_candidates(item: BibItem) -> list[str]:
    """Best-effort GitHub library search (Phase I).  Many papers are mirrored
    in public repos — course-reading repos, paper-collection repos — which
    defeats publisher bot-blocks / Cloudflare.  Code search requires auth, so
    this only runs when a GitHub token is present (~/.keys/github)."""
    token = _github_token()
    if not token:
        return []
    title = item.title or _bib_title(item.raw)
    queries: list[str] = []
    if title:
        queries.append(f'"{title[:80]}" extension:pdf')
    if item.doi:
        queries.append(f'"{item.doi}" extension:pdf')
    urls: list[str] = []
    for q in queries:
        try:
            req = urllib.request.Request(
                "https://api.github.com/search/code?q="
                + urllib.parse.quote(q) + "&per_page=5",
                headers={"Authorization": f"token {token}",
                         "User-Agent": "check-citations",
                         "Accept": "application/vnd.github+json"})
            with urllib.request.urlopen(req, timeout=15) as r:
                data = json.loads(r.read(200_000))
            for itm in data.get("items", [])[:5]:
                repo = itm.get("repository", {}).get("full_name")
                path = itm.get("path")
                if not (repo and path):
                    continue
                branch = _github_default_branch(repo, token)
                urls.append("https://raw.githubusercontent.com/"
                            f"{repo}/{branch}/{urllib.parse.quote(path)}")
        except Exception:
            continue
    return urls


def _scihub_pdf_url(mirror: str, doi: str) -> str | None:
    """Fetch a sci-hub mirror's RAW HTML and extract the embedded PDF URL.

    Sci-hub serves the paper via an <object data="...pdf"> / <iframe src> /
    <embed src> tag, often with a RELATIVE path; the visible-text extractor
    strips those tags entirely, which is why the old regex on text_excerpt
    never found anything.  Read the raw HTML and resolve the URL against the
    mirror's base."""
    base = urllib.parse.urlsplit(mirror)
    try:
        req = urllib.request.Request(
            f"{mirror}/{doi}",
            headers={"User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                                    "AppleWebKit/537.36 Chrome/124 Safari/537.36"),
                     "Accept": "text/html,application/xhtml+xml,*/*"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            html = resp.read(400_000).decode("utf-8", errors="replace")
    except Exception:
        return None
    m = re.search(r'(?:src|href|data)\s*=\s*["\']([^"\']+?\.pdf[^"\']*)["\']',
                  html, re.IGNORECASE)
    if not m:
        return None
    u = m.group(1).strip()
    if u.startswith("//"):
        return "https:" + u
    if u.startswith("http://") or u.startswith("https://"):
        return u
    if u.startswith("/"):
        return f"{base.scheme}://{base.netloc}{u}"
    return f"{mirror}/{u}"


def _download_pdf(url: str, dest: Path, timeout: float = 30.0) -> bool:
    """Fetch url → dest iff the bytes are a real PDF.  Returns success."""
    if not url:
        return False
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                           "AppleWebKit/537.36 (KHTML, like Gecko) "
                           "Chrome/124.0 Safari/537.36"),
            "Accept": "application/pdf,*/*"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            head = resp.read(5)
            if head[:4] != b"%PDF":
                return False
            dest.write_bytes(head + resp.read(60_000_000))
        return True
    except Exception:
        return False


def _verify_pdf_is_paper(path: Path, item: BibItem) -> tuple[bool, str]:
    """A downloaded PDF must be readable, long enough, AND match the cited
    title — otherwise it is the wrong paper and must be discarded."""
    text, err = extract_pdf_text(path, max_chars=20000)
    body = (text or "").strip()
    if err:
        return False, f"pdftotext error: {err}"
    if len(body) < FULL_TEXT_MIN_CHARS:
        return False, f"only {len(body)} chars (< {FULL_TEXT_MIN_CHARS}); scan/stub"
    low = body[:14000].lower()
    title = _bib_title(item.raw)
    if title:
        toks = [w for w in re.findall(r"[a-z]+", title.lower()) if len(w) > 3]
        if toks:
            hit = sum(1 for w in toks if w in low)
            if hit / len(toks) < 0.6:
                return False, (f"title mismatch — only {hit}/{len(toks)} title "
                               f"words found; wrong paper")
    # First-author surname MUST appear — titles alone collide (e.g. a 2009
    # Nature paper vs a 2021 arXiv paper sharing the phrase "early warning
    # signals for critical transitions").  Author is the disambiguator.
    surname = _bib_first_author(item.raw)
    if surname and surname.lower() not in low:
        return False, (f"author mismatch — first author '{surname}' not found "
                       f"in the document; wrong paper")
    return True, "verified"


def acquire_pdf(item: BibItem, refs_dir: Path | None) -> Path | None:
    """Run the ordered acquisition ladder.  Return the saved Path or None."""
    dest_dir = refs_dir if refs_dir else (Path.home() / "refs")
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
    except Exception:
        return None
    doi = (item.doi or "").strip().rstrip(".,;)")
    tmp = dest_dir / f".{item.key}.acquire.pdf"

    def _ladder():
        # ---- Stage 1: OPEN / PREPRINT ----
        if doi:
            up = _http_json(f"https://api.unpaywall.org/v2/{urllib.parse.quote(doi)}"
                            f"?email={UNPAYWALL_EMAIL}")
            best = up.get("best_oa_location") or {}
            for loc in ([best] + (up.get("oa_locations") or [])):
                if loc:
                    yield "open/unpaywall", loc.get("url_for_pdf") or loc.get("url")
            s2 = _http_json(f"https://api.semanticscholar.org/graph/v1/paper/"
                            f"DOI:{urllib.parse.quote(doi)}?fields=openAccessPdf")
            yield "open/semanticscholar", (s2.get("openAccessPdf") or {}).get("url")
            oa = _http_json(f"https://api.openalex.org/works/doi:{urllib.parse.quote(doi)}")
            yield "open/openalex", (oa.get("open_access") or {}).get("oa_url")
            ploc = oa.get("primary_location") or {}
            yield "open/openalex", ploc.get("pdf_url")
            for loc in (oa.get("locations") or []):
                yield "open/openalex", loc.get("pdf_url")
        if item.arxiv:
            aid = item.arxiv.rstrip(".,;)")
            yield "open/arxiv", f"https://arxiv.org/pdf/{aid}.pdf"
        elif (t := _bib_title(item.raw)):
            aid = _arxiv_search_by_title(t)
            if aid:
                yield "open/arxiv", f"https://arxiv.org/pdf/{aid}.pdf"
        # ---- Stage 2: JOURNAL (publisher PDF via Crossref link / DOI) ----
        if doi:
            cr = _http_json(f"https://api.crossref.org/works/{urllib.parse.quote(doi)}")
            for ln in ((cr.get("message") or {}).get("link") or []):
                if "pdf" in (ln.get("content-type", "") + ln.get("URL", "")).lower():
                    yield "journal/crossref-link", ln.get("URL")
        # ---- Stage 2.5: GITHUB LIBRARIES (defeat bot-blocks) ----
        for u in _github_pdf_candidates(item):
            yield "github", u
        # ---- Stage 3: LAST RESORT (opt-in) ----
        if _ALLOW_SCIHUB and doi:
            for mirror in SCIHUB_MIRRORS:
                url = _scihub_pdf_url(mirror, doi)
                if url:
                    yield "lastresort/scihub", url

    for stage, url in _ladder():
        if not url:
            continue
        print(f"      ↳ try [{stage}] {url[:90]}", file=sys.stderr)
        if _download_pdf(url, tmp):
            ok, why = _verify_pdf_is_paper(tmp, item)
            if ok:
                final = dest_dir / f"{item.key}.pdf"
                tmp.replace(final)
                print(f"      ✓ acquired {item.key}.pdf via {stage}", file=sys.stderr)
                return final
            print(f"      ✗ rejected ({why})", file=sys.stderr)
        tmp.unlink(missing_ok=True)
    return None


def gather_evidence(item: BibItem, refs_dir: Path | None) -> Evidence:
    # 1) Try local PDF in --refs-dir, then fall back to known local stashes
    #    (~/refs/ and ~/claude/paper-tools/literature/**/<slot>/<slot>.pdf).
    #    When found in a fallback, copy to --refs-dir so subsequent runs
    #    find it directly without re-traversing.  Library PDFs are trusted
    #    as paper evidence; library *metadata* (one_pager.md etc.) is NOT
    #    consulted by this skill.
    candidates: list[Path] = []
    if refs_dir:
        candidates.append(refs_dir / f"{item.key}.pdf")
    candidates.extend(_local_stash_paths(item.key))
    for candidate in candidates:
        if candidate.is_file():
            text, err = extract_pdf_text(candidate)
            # Copy fallback hits into refs_dir for next-run stickiness
            if refs_dir and candidate.parent != refs_dir:
                try:
                    target = refs_dir / f"{item.key}.pdf"
                    if not target.is_file():
                        import shutil
                        shutil.copy2(candidate, target)
                except Exception:
                    pass  # best-effort; don't fail verification on copy errors
            ev = Evidence(source="pdf", pdf_path=candidate,
                          pdf_text=text, pdf_error=err)
            ev.classification = "pdf"
            origin = "refs_dir" if (refs_dir and candidate.parent == refs_dir) else f"stash {candidate}"
            ev.reason = f"using local PDF: {candidate.name} ({origin})"
            if err:
                # PDF extraction failed → hard fail
                ev.classification = "http_error"
                ev.reason = f"pdftotext failed on {candidate.name}: {err}"
            elif len((text or "").strip()) < FULL_TEXT_MIN_CHARS:
                # Mechanical lock: the file exists but has no usable text layer
                # (scanned image, or near-empty).  No text → no claim check →
                # hard fail BEFORE any LLM.  Recover by OCR'ing the PDF.
                ev.classification = "pdf_no_text"
                ev.reason = (f"local PDF {candidate.name} yields only "
                             f"{len((text or '').strip())} chars of extractable "
                             f"text (< {FULL_TEXT_MIN_CHARS}); likely a scan — "
                             f"OCR it (e.g. ocrmypdf / tesseract) and rerun.")
            return ev

    # 1a) ACQUISITION LADDER.  No local PDF — try to fetch one automatically,
    #     open/preprint → journal → last-resort, verifying the title matches
    #     before saving.  A verified hit is re-probed as a normal local PDF.
    if _PDF_REQUIRED:
        print(f"      no local PDF for {item.key} — running acquisition ladder…",
              file=sys.stderr)
        got = acquire_pdf(item, refs_dir)
        if got and got.is_file():
            text, err = extract_pdf_text(got)
            ev = Evidence(source="pdf", pdf_path=got, pdf_text=text, pdf_error=err)
            if err:
                ev.classification = "http_error"
                ev.reason = f"pdftotext failed on {got.name}: {err}"
            elif len((text or "").strip()) < FULL_TEXT_MIN_CHARS:
                ev.classification = "pdf_no_text"
                ev.reason = f"acquired {got.name} but no usable text layer"
            else:
                ev.classification = "pdf"
                ev.reason = f"acquired via ladder: {got.name}"
            return ev

    # 1b) MECHANICAL PDF LOCK (v3.5).  Acquisition failed (paywall / bot / not
    #     online).  The citation hard-fails here, before any URL fetch or LLM
    #     call — a landing page is not the paper.  We still pull the
    #     Crossref-by-DOI record (free, never bot-blocked) so the deterministic
    #     identity check can flag a fabricated DOI, but identity alone cannot
    #     make this PASS: the verdict is HARD FAIL until a PDF is provided
    #     BY HAND.  No PDF, no audit.
    if _PDF_REQUIRED:
        fetched_meta = _fetch_crossref_by_doi(item.doi) if item.doi else {}
        has_meta = bool(fetched_meta.get("title"))
        expected = (refs_dir / f"{item.key}.pdf") if refs_dir \
            else (Path.home() / "refs" / f"{item.key}.pdf")
        ev = Evidence(source="url" if has_meta else "none",
                      fetched=fetched_meta if has_meta else None,
                      classification="no_pdf",
                      reason=(f"PAYWALL/BOT — acquisition ladder (open→journal"
                              f"{'→last-resort' if _ALLOW_SCIHUB else ''}) found "
                              f"no free PDF and the publisher is paywalled or "
                              f"bot-blocked.  You MUST download it by hand to "
                              f"{expected} and rerun.  No PDF, no audit."))
        return ev

    # 2) Fall back to URL fetch  (only when --no-pdf-required disables the lock)
    url = item.canonical_url()
    if not url:
        ev = Evidence(source="none")
        ev.classification = "no_url"
        ev.reason = "ISBN-only or no URL in bibitem"
        return ev
    fetched = fetch_url(url)
    classification, reason = classify_fetch(fetched, url)
    # 3a) Bot-block fallback: Playwright-driven headless Chromium recovers
    # the landing page metadata for Cloudflare-protected publishers (OUP,
    # APS, Elsevier, etc.) where urllib gets 403'd. Skipped if Playwright
    # is not installed.
    if classification in ("blocked", "http_error"):
        try:
            from browser_fetch import fetch_url_browser, playwright_available
        except ImportError:
            fetch_url_browser = None
            playwright_available = lambda: False  # noqa: E731
        if fetch_url_browser and playwright_available():
            b_fetched = fetch_url_browser(url)
            if not b_fetched.get("error") or b_fetched.get("status", 0) == 200:
                b_class, b_reason = classify_fetch(b_fetched, url)
                if b_class == "ok":
                    fetched = b_fetched
                    classification = "ok"
                    reason = "(browser fallback) recovered from bot-block"
    # 3b) Crossref-by-DOI fallback.  The publisher's landing page may still
    # be Cloudflare-blocked even via the browser (Sciencedirect / Elsevier
    # in particular return a "Redirecting" stub).  api.crossref.org has the
    # same authoritative metadata (title, authors, venue, vol/page/year)
    # and never bot-blocks.  We treat the Crossref record as equivalent
    # evidence for the deterministic checks.
    if classification != "ok" and item.doi:
        cr = _fetch_crossref_by_doi(item.doi)
        if cr.get("title"):
            fetched = cr
            classification = "ok"
            reason = "(crossref fallback) DOI metadata recovered from api.crossref.org"
    # 3c) arXiv title-search fallback.  When the bib has a journal DOI but
    # the publisher won't serve metadata to us (and Crossref didn't help —
    # e.g. an older paper not in Crossref's index), search arXiv for a
    # preprint version of the same paper by title.  Drew's rule (2026-05-23):
    # "if there's an arXiv version, it's equivalent text to the journal —
    # use it to validate correct usage.  The bib's DOI stays journal-side
    # because that's what reviewers want, but verification can rely on the
    # arXiv preprint."
    if classification != "ok":
        bib_title = _bib_title_for_arxiv_search(item)
        if bib_title:
            aid = _arxiv_search_by_title(bib_title)
            if aid:
                arx_fetched = fetch_url(f"https://arxiv.org/abs/{aid}")
                arx_class, _ = classify_fetch(arx_fetched, f"https://arxiv.org/abs/{aid}")
                if arx_class == "ok":
                    fetched = arx_fetched
                    classification = "ok"
                    reason = (f"(arxiv-search fallback) journal DOI blocked; "
                              f"using arXiv preprint {aid} as equivalent evidence")
    # Final gate: STRICT mode requires substantive readable text to verify
    # supports_claim against.  Crossref metadata alone (~100 chars: just the
    # title) and bot-block stubs ("Redirecting", "Just a moment...", ~50 chars)
    # don't let the LLM check whether the paper supports the manuscript's
    # claim — only the deterministic identity check.  Drew's rule
    # (2026-05-23): "if there's no PDF to check, HARD FAIL".  arXiv abstract
    # pages count (the abstract IS substantive content); Crossref-only
    # records and Cloudflare stubs don't.
    if classification == "ok":
        text_len = len((fetched.get("text_excerpt") or "").strip())
        if text_len < 400:
            classification = "http_error"
            reason = (f"no substantive text to verify supports_claim "
                      f"(only {text_len} chars of body — metadata stub or "
                      f"Cloudflare interstitial).  Drop a PDF at "
                      f"<refs_dir>/{item.key}.pdf to recover.")
    ev = Evidence(source="url", fetched=fetched,
                  classification=classification, reason=reason)
    return ev


# ── Fallback helpers (DOI 403 / Crossref / arXiv title-search) ──────────

_DOI_HOST_RE = re.compile(r"^https?://(?:dx\.)?doi\.org/(.+)$", re.IGNORECASE)


def _fetch_crossref_by_doi(doi: str) -> dict:
    """Synthesize a fetched-shape dict from api.crossref.org.  No Cloudflare,
    no API key required (just a polite UA with a contact mailto).
    """
    out: dict[str, Any] = {"status": 0, "final_url": "", "title": "",
                           "meta": {}, "text_excerpt": "", "pdf": False,
                           "error": "", "raw_meta_text": ""}
    clean = doi.lstrip("doi:").strip().rstrip(".,;)")
    try:
        url = f"https://api.crossref.org/works/{urllib.parse.quote(clean, safe='/.()')}"
        req = urllib.request.Request(url, headers={
            "User-Agent": "papers-mcp/1.0 (mailto:andrew@amb-aero.com)",
            "Accept": "application/json",
        })
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read(400_000))
        msg = data.get("message", {})
        out["status"] = 200
        out["final_url"] = url
        title = (msg.get("title") or [""])[0]
        out["title"] = title
        meta = out["meta"]
        if title:
            meta["citation_title"] = title
        if msg.get("DOI"):
            meta["citation_doi"] = msg["DOI"]
        for a in msg.get("author", []) or []:
            family = a.get("family", "")
            given = a.get("given", "")
            if family:
                meta.setdefault("citation_author", f"{family}, {given}".strip(", "))
        if (msg.get("container-title") or [""])[0]:
            meta["citation_journal_title"] = msg["container-title"][0]
        if msg.get("volume"):
            meta["citation_volume"] = msg["volume"]
        if msg.get("page"):
            pg = msg["page"]
            if "-" in pg:
                fp, _ = pg.split("-", 1)
                meta["citation_firstpage"] = fp
            else:
                meta["citation_firstpage"] = pg
        try:
            year = msg.get("issued", {}).get("date-parts", [[None]])[0][0]
            if year:
                meta["citation_publication_date"] = str(year)
        except Exception:
            pass
        out["text_excerpt"] = title
    except Exception as e:  # noqa: BLE001
        out["error"] = f"{type(e).__name__}: {e}"
    return out


def _bib_title_for_arxiv_search(item: BibItem) -> str:
    """Extract a title from the bibitem suitable for an arXiv search.  Tries
    the metadata_check title extractor first (which handles MDPI + natbib
    forms); falls back to the longest plain text run between quotes /
    italics."""
    try:
        from metadata_check import extract_bibitem_title  # type: ignore
        t = extract_bibitem_title(item.raw or "")
        if t and len(t) >= 8:
            return t.strip()
    except Exception:
        pass
    return ""


def _arxiv_search_by_title(title: str, max_results: int = 5) -> str | None:
    """Return an arXiv ID whose title is a substring match (either direction)
    of `title`.  Honors a 3-second-between-fetches rate limit on arxiv.org.
    """
    if not title or len(title) < 8:
        return None
    try:
        url = ("https://export.arxiv.org/api/query?search_query=ti:"
               + urllib.parse.quote('"' + title[:200] + '"')
               + f"&max_results={max_results}")
        time.sleep(3.0)  # arXiv requests 3s between fetches
        req = urllib.request.Request(url, headers={
            "User-Agent": "check-citations/1.0 (academic citation verifier)",
        })
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = resp.read(200_000).decode("utf-8", errors="replace")
        import xml.etree.ElementTree as _ET
        root = _ET.fromstring(data)
    except Exception:
        return None
    ns = {"a": "http://www.w3.org/2005/Atom"}
    norm_q = re.sub(r"[^a-z0-9 ]+", " ", title.lower())
    norm_q = re.sub(r"\s+", " ", norm_q).strip()
    for e in root.findall("a:entry", ns):
        t = (e.findtext("a:title", default="", namespaces=ns) or "").strip().replace("\n", " ")
        norm_t = re.sub(r"[^a-z0-9 ]+", " ", t.lower())
        norm_t = re.sub(r"\s+", " ", norm_t).strip()
        if norm_q and norm_t and (norm_q in norm_t or norm_t in norm_q):
            aid = (e.findtext("a:id", default="", namespaces=ns) or "").rsplit("/", 1)[-1]
            return re.sub(r"v\d+$", "", aid)
    return None


# ── Prompt + verdict ──────────────────────────────────────────────────

def claim_targeted_pdf_text(ev: Evidence, contexts: list[str]) -> str:
    """Return the opening plus located numeric passages from the full PDF.

    Long reviews cannot fit in a model prompt, and a bare prefix silently hides
    exactly the tables and equations being cited.  Search the complete local
    text for decimal values in the citation contexts and include short, labeled
    windows around real matches.  This is extraction only: no model is used to
    locate evidence, and unmatched claims receive no fabricated passage.
    """
    if ev.source != "pdf" or not ev.pdf_path:
        return ev.text_for_prompt[:12000]
    if not ev.pdf_full_text:
        ev.pdf_full_text, err = extract_pdf_text(ev.pdf_path, max_chars=None)
        if err and not ev.pdf_full_text:
            return ev.text_for_prompt[:12000]
    full = ev.pdf_full_text
    if len(full) <= 40000:
        return full

    # PDG tables sometimes print digits in spaced groups (137.035 999 177).
    # Remove only intra-line inter-digit spaces; preserve page breaks for page
    # labels and leave all nonnumeric text untouched.
    normalized = re.sub(r"(?<=\d)[ \t]+(?=\d)", "", full)
    opening = normalized[:12000]
    joined_contexts = "\n".join(contexts)
    raw_needles = re.findall(r"(?<![\w.])\d+\.\d+", joined_contexts)
    # Particle-data shorthand 27.23(10) means 27.23 +/- 0.10.
    for match in re.finditer(r"\d+\.(\d+)\((\d+)\)", joined_contexts):
        decimals = len(match.group(1))
        error = int(match.group(2)) / (10 ** decimals)
        raw_needles.append(f"{error:.{decimals}f}")
    for match in re.finditer(
            r"(\d+\.\d+)\\times10\^\{(-?\d+)\}", joined_contexts):
        value = Decimal(match.group(1)) * (Decimal(10) ** int(match.group(2)))
        raw_needles.append(format(value, "f"))
    needles: list[str] = []
    for value in raw_needles:
        variants = [value]
        if "." in value and "e" not in value.lower():
            variants.append(value.rstrip("0").rstrip("."))
        for variant in variants:
            if variant and variant not in needles:
                needles.append(variant)

    passages: list[str] = []
    occupied: list[tuple[int, int]] = []
    for needle in needles[:80]:
        pos = normalized.find(needle)
        if pos < 0 or pos + len(needle) <= len(opening):
            continue
        start, end = max(0, pos - 650), min(len(normalized), pos + len(needle) + 650)
        if any(old_start <= pos and pos + len(needle) <= old_end
               for old_start, old_end in occupied):
            continue
        occupied.append((start, end))
        page = normalized.count("\f", 0, pos) + 1
        passages.append(
            f"\n[TARGETED PDF PASSAGE — page {page}, matched {needle}]\n"
            + normalized[start:end].strip())
        if len(passages) >= 36:
            break
    return opening + "\n" + "\n".join(passages)


PROMPT_TMPL = """You are auditing a single citation in an academic paper.
Return ONLY a JSON object — no prose outside the JSON, no markdown fences.

INPUT: bibitem entry, evidence about the cited work, and the snippets of
the manuscript where the citation is invoked.

DOI / arXiv-ID / title matching has ALREADY been done deterministically
by a separate matcher (see PRE-COMPUTED METADATA below). It is INFORMATION
ONLY — do not redo that comparison.

Important: a metadata verdict of "FLAG" means the matcher couldn't reach
a decision because the bibitem lacked a DOI or arXiv ID (or the venue
returned no metadata) — it does NOT mean the citation is wrong, and it
must NOT be used to fail the `standard` dimension. A conference-proceedings
or journal paper without an arXiv preprint is still a perfectly archival
source.

Your job is ONLY the two dimensions that genuinely require reading: does
the cited paper support the manuscript's claim about it, and is the
source archival.

If the evidence text is empty / placeholder / unfetchable, mark
`supports_claim` as "N/A" rather than "FAIL" — absence of evidence is
not evidence of absence. Only mark `supports_claim` FAIL when you have
actual contradicting evidence from the cited work.

BIBITEM (key = {key}):
\"\"\"
{bibitem_raw}
\"\"\"

PRE-COMPUTED METADATA (from deterministic matcher, NOT to be re-judged):
  verdict   : {meta_verdict}
  rationale : {meta_rationale}

EVIDENCE SOURCE: {source_kind}
CANONICAL URL: {canonical_url}
FETCH STATUS: {status} ({final_url})
PAGE/PDF TITLE: {page_title}
PAGE META: {page_meta}
PAGE/PDF TEXT (opening plus claim-targeted passages):
\"\"\"
{page_text}
\"\"\"

THE MANUSCRIPT CITES IT IN THESE CONTEXTS:
{contexts}

Evaluate per OCCURRENCE (v4.0, binding):
Each numbered context above is one citation occurrence in the manuscript.
For EVERY occurrence decide whether the cited work — as shown in the
evidence text — actually supports what THAT sentence claims. A paper being
topically related is NOT support. Judge claim strength: if the manuscript
says "causes/demonstrates/proves" but the source only shows
"associated/suggests/reports", that occurrence is FAIL (overstatement).
If the manuscript quotes or cites an exact number, verify that number
appears in the evidence with the same population/benchmark; a mismatch is
FAIL. PASS is only allowed when you can point to a passage: quote at least
15 characters VERBATIM from the cited work, using a full relevant phrase or
sentence rather than an isolated equation fragment, and give its location
(abstract / section / page / table). No adequate located quote -> no PASS.

Also judge once, for the source as a whole:
  standard — archival, citable source (journal, conference, arXiv, book,
             Zenodo-with-DOI)? Blog posts / dead links / marketing copy
             are FAIL.

Return ONLY JSON of this exact form:
{{
  "occurrences": [
    {{"id": <n>, "verdict": "PASS"|"FAIL",
      "evidence": "<verbatim quote from the cited work or empty>",
      "location": "<abstract|section|page|table>", "note": "<short>"}}
  ],
  "standard": {{"status": "PASS"|"FAIL", "note": "..."}},
  "overall_note": "<one-sentence summary>"
}}
Do NOT return an aggregate verdict field. One occurrence verdict must be
given per listed occurrence id. Be terse but specific."""


def build_prompt(item: BibItem, ev: Evidence,
                 contexts: list[str], meta_report: MetadataReport) -> str:
    # GUARD #3 (no-PDF-no-audit, defense-in-depth).  build_prompt is only ever
    # reached for the LLM claim-support check.  If we somehow got here without
    # full text, refuse — a prompt built on metadata would invite exactly the
    # landing-page "verification" this skill forbids.
    if _PDF_REQUIRED and not ev.has_full_text:
        raise RuntimeError(
            f"GUARD#3: refusing to build an LLM prompt for {item.key} without "
            f"full-text PDF evidence (source={ev.source}, "
            f"class={ev.classification}).  No PDF, no audit.")
    ctx_block = "\n".join(f"  [{i+1}] {c}" for i, c in enumerate(contexts)) \
                or "  (none — possibly orphaned in body)"
    meta = json.dumps(ev.meta_for_prompt)[:1500]
    source_kind = {
        "pdf": "local PDF extracted via pdftotext",
        "url": "fetched URL landing page",
        "none": "no URL (ISBN-only or no online source)",
    }.get(ev.source, ev.source)
    return PROMPT_TMPL.format(
        key=item.key,
        bibitem_raw=item.raw[:2000],
        source_kind=source_kind,
        canonical_url=item.canonical_url() or "(none)",
        status=ev.status_for_prompt,
        final_url=ev.final_url_for_prompt,
        page_title=ev.title_for_prompt,
        page_meta=meta,
        page_text=claim_targeted_pdf_text(ev, contexts),
        contexts=ctx_block,
        meta_verdict=meta_report.verdict,
        meta_rationale="; ".join(meta_report.rationale) or "(no rationale)",
    )


JSON_OBJ_RE = re.compile(r"\{.*\}", re.DOTALL)


def parse_verdict(text: str) -> dict[str, Any]:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\n?|\n?```$", "", text)
    try:
        return json.loads(text)
    except Exception:
        m = JSON_OBJ_RE.search(text)
        if m:
            try:
                return json.loads(m.group(0))
            except Exception:
                pass
    return {"verdict": "PARSE_ERROR", "raw": text[:800]}


def normalize_model_verdict(v: dict[str, Any],
                            n_occ: int) -> tuple[str, list[dict], str]:
    """v4.0 (A6/A7/A13): reduce a model's occurrence-level JSON to one
    verdict for the key + per-occurrence records.

    PASS requires: every occurrence PASS *with a verbatim evidence quote of
    a real length* AND standard != FAIL.  A PASS without located evidence is
    FLAG (no evidence, no PASS).  Any occurrence FAIL -> key FAIL.  Model /
    transport states (MODEL_UNAVAILABLE, CALL_ERROR, PARSE_ERROR, N/A) pass
    through unchanged — they are NOT dissent (A12).
    """
    state = v.get("verdict")
    if state in ("MODEL_UNAVAILABLE", "CALL_ERROR", "PARSE_ERROR", "N/A"):
        return state, (v.get("occurrences") or []), (
            v.get("overall_note") or v.get("error") or "")
    occs = v.get("occurrences") or []
    if not occs and state in ("FAIL", "FLAG"):
        return (state, [], (v.get("overall_note") or "")[:300])
    if not occs and state == "PASS":
        # A PASS with zero per-occurrence records has no located evidence.
        return ("FLAG" if n_occ else "PASS", [],
                "legacy verdict without per-occurrence evidence")
    std = (v.get("standard") or {})
    if not occs:
        return "FLAG", [], ("no per-occurrence verdicts returned (schema "
                            "violation) — treated as no located evidence")
    bad = []
    for o in occs:
        if o.get("verdict") == "FAIL":
            bad.append(f"occ {o.get('id')} FAIL: {o.get('note','')[:80]}")
        elif len((o.get("evidence") or "").strip()) < 15:
            bad.append(f"occ {o.get('id')} PASS-without-quote (A13)")
    if isinstance(std, dict) and std.get("status") == "FAIL":
        bad.append("standard FAIL: " + str(std.get("note", ""))[:80])
    if len(occs) < n_occ:
        bad.append(f"models judged {len(occs)}/{n_occ} occurrences")
    if bad:
        return "FAIL" if any("FAIL" in b for b in bad) else "FLAG", occs, \
            "; ".join(bad)[:300]
    return "PASS", occs, (v.get("overall_note") or "")[:300]


def needs_evidence_quote_repair(v: dict[str, Any], n_occ: int) -> bool:
    """True only for an otherwise-PASS response with an undersized quote.

    Substantive FAIL/FLAG judgments are never retried away. This narrow hook
    repairs the response schema, not the reviewer's assessment.
    """
    occs = v.get("occurrences") or []
    standard = (v.get("standard") or {}).get("status")
    return (len(occs) >= n_occ > 0
            and all(o.get("verdict") == "PASS" for o in occs)
            and any(len((o.get("evidence") or "").strip()) < 15 for o in occs)
            and standard != "FAIL")


# Per-process set of models that have proven unreachable (account-level
# spend cap, missing key, quota exhaustion).  Once we see a definitive
# unreachable error from a model, we stop dispatching to it for the rest
# of the run — there's no point burning a slot in MODELS_TO_USE on a model
# that will 400 every time and downgrade every verdict to non-unanimous.
_UNAVAILABLE_MODELS: set[str] = set()

# Patterns that identify an account-level / billing problem (vs. a real
# model dissent or a transient network glitch).  Treat these as
# "model unavailable for this run" rather than "model said FAIL".
_SPEND_LIMIT_PATTERNS = re.compile(
    r"reached your specified spending limit"
    r"|insufficient[_ ]quota"
    r"|insufficient[_ ]balance"
    r"|credit balance is too low"
    r"|exceeded.*quota"
    r"|account is on hold"
    r"|billing.+disabled"
    r"|invalid[_ ]api[_ ]key"
    r"|authentication[_ ]error",
    re.IGNORECASE,
)


def _is_spend_limit_error(err_msg: str) -> bool:
    return bool(_SPEND_LIMIT_PATTERNS.search(err_msg or ""))


def call_one(model: str, prompt: str, key: str) -> tuple[str, dict[str, Any]]:
    if model in _UNAVAILABLE_MODELS:
        return model, {
            "verdict": "MODEL_UNAVAILABLE",
            "error": "model previously hit a spend-limit / quota / auth error; "
                     "skipped for the rest of this run",
        }
    try:
        text = api_client.call_model(model, prompt,
                                     label=f"cite/{key}/{model}",
                                     temperature=0)
        return model, parse_verdict(text)
    except Exception as e:  # noqa: BLE001
        err = f"{type(e).__name__}: {e}"
        if _is_spend_limit_error(err):
            _UNAVAILABLE_MODELS.add(model)
            print(f"[unavailable] {model}: spend-limit / quota / auth error — "
                  f"dropped for the rest of this run", file=sys.stderr)
            return model, {
                "verdict": "MODEL_UNAVAILABLE",
                "error": err,
            }
        return model, {"verdict": "CALL_ERROR", "error": err}


def hard_fail_verdict(ev: Evidence) -> dict[str, Any]:
    """Synthesize a FAIL verdict for citations whose evidence cannot be
    obtained. We do NOT call the LLMs in this case — they have a habit of
    passing "well-known" citations from prior knowledge even when the URL
    is dead, which defeats the audit.
    """
    return {
        "verdict": "FAIL",
        "url_resolves":   {"status": "FAIL", "note": ev.reason or ev.classification},
        "metadata_match": {"status": "FAIL", "note": "no evidence to compare against"},
        "supports_claim": {"status": "FAIL", "note": "no evidence to compare against"},
        "standard":       {"status": "N/A",  "note": "cannot assess without evidence"},
        "overall_note": (f"HARD FAIL — fetch classification "
                         f"{ev.classification!r}: {ev.reason}"),
        "_hard_fail": True,
    }


# ── v3.6 bibliographic-completeness lint ──────────────────────────────
# WHY: the identity layer (DOI/arXiv/title/author) and the LLM claim layer
# can BOTH pass for a bib entry like "Madaan et al., Self-Refine, 2023."
# with no venue, no volume, no pages — the citation is *true* but the
# printed reference is not *findable*.  That is exactly the class of defect
# a journal referee desk-rejects over (JACIII, 2026-09: "Many references are
# not fully accessible because their journal (or proceedings) titles, volume
# numbers, and page numbers are missing").  Neither existing layer inspects
# the .bib fields themselves; this lint does.  Deterministic and free.
# Rules are per entry type, keyed to what a reader needs to LOCATE the paper.
COMPLETENESS_REQUIRED = {
    "article":       ["journal", "volume", "pages"],
    "inproceedings": ["booktitle", "pages"],
    "conference":    ["booktitle", "pages"],
    "incollection":  ["booktitle", "publisher", "pages"],
    "proceedings":   ["title"],
    "book":          ["publisher"],
    "phdthesis":     ["school"],
    "techreport":    ["institution"],
}


def completeness_lint(bib_path: Path) -> dict[str, dict[str, Any]]:
    """Per-bibkey: {"type", "missing": [...], "advisory": [...]}.

    "missing"     = fields REQUIRED for the entry type → blocks PASS.
    "advisory"    = worth fixing, does not block (missing DOI without an
                    arXiv eprint; arXiv-only @misc that may have a
                    published version).
    """
    out: dict[str, dict[str, Any]] = {}
    for e in parse_bibtex(bib_path.read_text(encoding="utf-8",
                                             errors="replace")):
        etype = (e.get("type") or "").lower()
        key = e.get("key", "?")
        missing: list[str] = []
        advisory: list[str] = []
        has_eprint = bool((e.get("eprint") or "").strip())
        for f in COMPLETENESS_REQUIRED.get(etype, []):
            if not (e.get(f) or "").strip():
                missing.append(f)
        # Venues that assign NO page numbers to papers: ICLR and COLM
        # (OpenReview proceedings) and TMLR (article-numbered).  Demanding
        # pages there would be a false positive; the venue+year is the
        # complete, findable citation.
        venue = (" ".join(str(e.get(f) or "") for f in
                          ("booktitle", "journal", "series")))
        if (re.search(r"Learning Representations|Language Modeling"
                      r"|\bICLR\b|\bCOLM\b|Machine Learning Research",
                      venue, re.IGNORECASE)
                and "pages" in missing):
            missing.remove("pages")
            advisory.append("venue assigns no page numbers "
                            "(ICLR/COLM/TMLR) — venue+year is complete")
        if (re.search(r"Machine Learning Research", venue, re.IGNORECASE)
                and "volume" in missing):
            missing.remove("volume")
        if etype == "misc":
            if not any((e.get(f) or "").strip()
                       for f in ("eprint", "howpublished", "note",
                                 "journal", "booktitle")):
                missing.append("eprint/howpublished/note")
            elif has_eprint:
                advisory.append("cited as arXiv-only preprint — check for a "
                                "published version (venue/volume/pages)")
        if etype != "misc" and has_eprint:
            advisory.append("arXiv eprint cited for a published-type entry — "
                            "confirm venue/volume/pages of the published "
                            "version are used")
        if not (e.get("doi") or "").strip() and not has_eprint:
            advisory.append("no DOI (recommended)")
        out[key] = {"type": etype, "missing": missing, "advisory": advisory}
    return out


def autodetect_bib(tex_path: Path, raw: str) -> Path | None:
    """If the .tex uses \\bibliography{name}, look for name.bib beside it."""
    m = re.search(r"\\bibliography\{([^}]*)\}", raw)
    if not m:
        return None
    for name in m.group(1).split(","):
        cand = tex_path.parent / f"{name.strip()}.bib"
        if cand.is_file():
            return cand
    return None


# ── Aggregation + report ──────────────────────────────────────────────

@dataclass
class CitationResult:
    key: str
    bibitem_raw: str
    canonical_url: str
    evidence: Evidence
    orphan_in_body: bool
    contexts: list[str]
    by_model: dict[str, dict[str, Any]] = field(default_factory=dict)
    hard_fail: bool = False
    meta_report: MetadataReport | None = None  # v3: deterministic metadata result
    incomplete_fields: list[str] = field(default_factory=list)  # v3.6 lint
    occurrence_count: int = 0        # v4: \cite occurrences of this key
    manual_override: dict | None = None  # v4: recorded manual override (E)

    def model_state(self, model: str) -> str:
        v = self.by_model.get(model) or {}
        return str(v.get("v4_verdict") or v.get("verdict") or "MISSING")

    @property
    def model_unavailable(self) -> bool:
        # A12: a model that could not run is NOT dissent and NOT a pass;
        # it blocks any policy requiring full-panel agreement.
        return any(self.model_state(m) in
                   ("MODEL_UNAVAILABLE", "CALL_ERROR", "PARSE_ERROR",
                    "MISSING") for m in MODELS_TO_USE)

    @property
    def has_claim_verdicts(self) -> bool:
        return any(self.model_state(m) in ("PASS", "FAIL", "FLAG")
                   for m in MODELS_TO_USE)

    @property
    def metadata_fail(self) -> bool:
        return bool(self.meta_report) and self.meta_report.verdict == "FAIL"

    @property
    def wrong_arxiv_same_paper(self) -> bool:
        return bool(self.meta_report) and self.meta_report.verdict == "WRONG_ARXIV_SAME_PAPER"

    @property
    def author_mismatch_same_paper(self) -> bool:
        return bool(self.meta_report) and self.meta_report.verdict == "AUTHOR_MISMATCH_SAME_PAPER"

    @property
    def journal_field_mismatch(self) -> bool:
        return bool(self.meta_report) and self.meta_report.verdict == "JOURNAL_FIELD_MISMATCH"

    @property
    def needs_full_text(self) -> bool:
        """The citation resolved to a real paper (no hard fail, no metadata
        disagreement) but we never obtained its full text — so claim-support
        was never actually verifiable.  Not a PASS, not a HARD FAIL: the user
        must drop a PDF at <refs_dir>/<key>.pdf to close it out.  (v3.4)
        """
        if (self.hard_fail or self.metadata_fail or
                self.wrong_arxiv_same_paper or self.author_mismatch_same_paper or
                self.journal_field_mismatch):
            return False
        return not self.evidence.has_full_text

    @property
    def unanimous_pass(self) -> bool:
        # Strict policy (citation verification is high-stakes — wrong PASSes
        # land in published papers): a citation is unanimous PASS ONLY when
        # every model in MODELS_TO_USE returned an explicit PASS.  Anything
        # else — CALL_ERROR, MODEL_UNAVAILABLE (spend cap / auth), PARSE_ERROR,
        # FLAG, FAIL — counts as non-PASS.  No feedback / not sure → FAIL.
        #
        # v3.4 full-text gate: PASS additionally REQUIRES actual document text
        # (a parsed PDF).  Claim-support verified against metadata or a landing
        # page is not verification — see FULL_TEXT_MIN_CHARS.  No full text →
        # never PASS (routes to needs_full_text instead).
        if (self.hard_fail or self.metadata_fail or
                self.wrong_arxiv_same_paper or self.author_mismatch_same_paper or
                self.journal_field_mismatch or not self.evidence.has_full_text
                or self.incomplete_fields):
            return False
        # v4 (A12): unanimity is evaluated over the FULL panel; a model that
        # did not run leaves state != PASS, so the key cannot pass — but the
        # status label distinguishes unavailability from real disagreement.
        verdicts = [self.model_state(m) for m in MODELS_TO_USE]
        return (len(verdicts) == len(MODELS_TO_USE)
                and all(v == "PASS" for v in verdicts))

    @property
    def status_label(self) -> str:
        if self.hard_fail:
            return "✗ HARD FAIL (no evidence)"
        if self.metadata_fail:
            return "✗ METADATA FAIL (deterministic check)"
        if self.wrong_arxiv_same_paper:
            return "⚠ WRONG ARXIV ID — same paper, autofix available"
        if self.author_mismatch_same_paper:
            return "⚠ AUTHOR MISMATCH — same paper, bib author correction needed"
        if self.journal_field_mismatch:
            return "⚠ JOURNAL FIELD MISMATCH — right paper, wrong volume/page/year/venue"
        if self.needs_full_text:
            return "⚠ NEEDS FULL TEXT (PDF) — identity OK, claim unverifiable without the paper"
        if self.incomplete_fields:
            return ("⚠ INCOMPLETE BIB FIELDS — right paper, but the entry is "
                    "not findable without: " + ", ".join(self.incomplete_fields))
        if self.unanimous_pass:
            return "✓ unanimous PASS"
        states = [self.model_state(m) for m in MODELS_TO_USE]
        if all(s == "N/A" for s in states):
            return "N/A — deterministic-only run (claim support unverified)"
        if any(s in ("MODEL_UNAVAILABLE", "CALL_ERROR", "PARSE_ERROR",
                     "MISSING") for s in states):
            return ("⛔ BLOCKED — model unavailable: full-panel claim verdict "
                    "missing (A12; NOT dissent)")
        if "FAIL" in states:
            return ("⚠ CLAIM FAIL — occurrence-level or standard FAIL "
                    "(A6/A7/A13)")
        return "⚠ FLAG — evidence/schema shortfall or model disagreement"


def md_report(results: list[CitationResult], orphan_bib: list[str],
              orphan_cite: list[str], cost: dict, refs_dir: Path | None,
              lint: dict[str, dict[str, Any]] | None = None) -> str:
    lines: list[str] = []
    lines.append("# Citation verification report")
    lines.append("")
    avail = [m for m in MODELS_TO_USE if m not in _UNAVAILABLE_MODELS]
    unav = sorted(_UNAVAILABLE_MODELS)
    if unav:
        lines.append(f"- models reachable: {', '.join(avail)} (verdicts above are from these)")
        lines.append(f"- models UNREACHABLE this run: {', '.join(unav)} "
                     f"(spend limit / quota / auth; v4.0 A12: NOT dissent, but "
                     f"blocks full-panel readiness)")
    else:
        lines.append(f"- models: {', '.join(MODELS_TO_USE)}")
    lines.append(f"- bibitems checked: {len(results)}")
    # Counters are mutually exclusive, in the same precedence order as
    # status_label: hard_fail wins over any Crossref-derived meta verdict
    # (a no_pdf citation may still carry an AUTHOR_MISMATCH note from the
    # truncated Crossref record, but it is reported as HARD FAIL, not counted
    # twice).  metadata_fail already implies not hard_fail (it short-circuits
    # earlier in the loop), but the guard is kept for clarity.
    n_pass = sum(1 for r in results if r.unanimous_pass)
    n_hard = sum(1 for r in results if r.hard_fail)
    n_metafail = sum(1 for r in results if r.metadata_fail and not r.hard_fail)
    n_autofix = sum(1 for r in results if r.wrong_arxiv_same_paper and not r.hard_fail)
    n_authmis = sum(1 for r in results if r.author_mismatch_same_paper and not r.hard_fail)
    n_jfmis = sum(1 for r in results if r.journal_field_mismatch and not r.hard_fail)
    n_needpdf = sum(1 for r in results if r.needs_full_text)
    n_soft = (len(results) - n_pass - n_hard - n_metafail - n_autofix
              - n_authmis - n_jfmis - n_needpdf)
    lines.append(f"- unanimous PASS (full text verified): {n_pass}")
    lines.append(f"- NEEDS FULL TEXT — identity OK, claim unverifiable w/o PDF: {n_needpdf}")
    lines.append(f"- metadata FAIL (deterministic — different paper): {n_metafail}")
    lines.append(f"- wrong arXiv ID but same paper (autofix): {n_autofix}")
    lines.append(f"- author mismatch (same paper, bib needs author fix): {n_authmis}")
    lines.append(f"- journal-field mismatch (volume/page/year/venue wrong): {n_jfmis}")
    lines.append(f"- LLM dissent / FLAG (claim or archival): {n_soft}")
    lines.append(f"- HARD FAIL (no evidence — bot-block or 404): {n_hard}")
    if lint:
        n_inc = sum(1 for v in lint.values() if v["missing"])
        lines.append(f"- INCOMPLETE bib fields (v3.6 lint, .bib check): "
                     f"{n_inc} of {len(lint)} entries")
    lines.append(f"- API spend: ${cost.get('total_cost_usd', 0):.4f} "
                 f"(cap ${cost.get('cap_usd', 0):.2f})")
    if refs_dir:
        lines.append(f"- refs dir: `{refs_dir}`")
    lines.append("")
    if orphan_bib:
        lines.append("## Orphan bibitems (in bibliography, never cited)")
        for k in orphan_bib:
            lines.append(f"- `{k}`")
        lines.append("")
    if orphan_cite:
        lines.append("## Orphan cites (cited in body, no matching bibitem)")
        for k in orphan_cite:
            lines.append(f"- `{k}`")
        lines.append("")

    needpdf = [r for r in results if r.needs_full_text]
    if needpdf:
        lines.append("## NEEDS FULL TEXT (PDF) — identity confirmed, claim NOT verified")
        lines.append("")
        lines.append("These citations resolve to the right paper (DOI / title / "
                     "author check did not disagree), but no full-text PDF was "
                     "available, so **no model could verify the paper actually "
                     "supports the manuscript's claim**.  Per the v3.4 full-text "
                     "gate, that is not a PASS.  Drop a PDF at "
                     "`<refs_dir>/<key>.pdf` (or `~/refs/<key>.pdf`) and rerun.")
        lines.append("")
        for r in needpdf:
            lines.append(f"- **`{r.key}`** — evidence was "
                         f"{r.evidence.source} ({r.evidence.classification}); "
                         f"no full text to verify claim support.")
            lines.append(f"  - URL: {r.canonical_url or '(none)'}")
        lines.append("")

    hard = [r for r in results if r.hard_fail]
    if hard:
        lines.append("## HARD FAILs — need local PDFs")
        lines.append("")
        lines.append("Put a PDF at `<refs_dir>/<key>.pdf` for each entry "
                     "below, then rerun with `--refs-dir <refs_dir>`.")
        lines.append("")
        for r in hard:
            lines.append(f"- **`{r.key}`** — {r.evidence.classification}: "
                         f"{r.evidence.reason}")
            lines.append(f"  - URL: {r.canonical_url or '(none)'}")
        lines.append("")

    # v3: special section for wrong-arxiv-id-same-paper autofixes
    autofix = [r for r in results if r.wrong_arxiv_same_paper and not r.hard_fail]
    if autofix:
        lines.append("## Wrong arXiv ID, same paper — proposed autofixes")
        lines.append("")
        lines.append("The bibitem's `arXiv:` field points to a different paper, "
                     "but the resolved paper's title matches the bibitem title. "
                     "Apply the swap below to the bibliography. No body text "
                     "needs to change.")
        lines.append("")
        for r in autofix:
            mr = r.meta_report
            lines.append(f"- **`{r.key}`** — `arXiv:{mr.bib_arxiv}` "
                         f"→ `arXiv:{mr.suggested_arxiv}`")
            lines.append(f"  - bib title : {mr.bib_title!r}")
            lines.append(f"  - resolved  : {mr.src_title!r}")
        lines.append("")

    # v3.1: author-name mismatch on the same paper — bib needs author fix
    auth_mis = [r for r in results if r.author_mismatch_same_paper and not r.hard_fail]
    if auth_mis:
        lines.append("## Author mismatch — same paper, bib author correction needed")
        lines.append("")
        lines.append("DOI/arXiv/title match (so the citation is to the right paper), "
                     "but the bib's authors don't match the source's authors. "
                     "Fix the bib entry; no body text change needed.")
        lines.append("")
        for r in auth_mis:
            mr = r.meta_report
            lines.append(f"- **`{r.key}`**")
            lines.append(f"  - bib authors    : {mr.bib_authors}"
                         f"{' + et al.' if mr.bib_etal else ''}")
            lines.append(f"  - source authors : {mr.src_authors}")
        lines.append("")

    # v3: deterministic metadata FAIL — the citation itself is wrong
    meta_fails = [r for r in results if r.metadata_fail and not r.hard_fail]
    if meta_fails:
        lines.append("## Metadata FAILs (deterministic) — different paper than cited")
        lines.append("")
        lines.append("Citations where the bib's DOI/arXiv/title disagrees with the "
                     "resolved evidence. Either the bib entry is wrong, or the "
                     "manuscript should cite a different paper. LLMs not called.")
        lines.append("")
        for r in meta_fails:
            mr = r.meta_report
            lines.append(f"- **`{r.key}`**")
            for line in mr.rationale:
                lines.append(f"  - {line}")
            if mr.bib_title:
                lines.append(f"  - bib title : {mr.bib_title!r}")
            if mr.src_title:
                lines.append(f"  - resolved  : {mr.src_title!r}")
        lines.append("")

    # v3: bot-blocked URLs table for manual collection
    blocked = [r for r in results
               if r.evidence.classification in ("blocked", "http_error")]
    if blocked:
        lines.append("## Bot-blocked URLs — manual collection needed")
        lines.append("")
        lines.append("These citations could not be auto-verified because the "
                     "publisher's site refused our request (Cloudflare, "
                     "cookie wall, 403, etc.). Manually fetch a PDF from one "
                     "of the alternate-source columns and drop it at "
                     "`<refs_dir>/<key>.pdf`, then rerun.")
        lines.append("")
        lines.append("| key | blocked URL | suggested alternate sources |")
        lines.append("|---|---|---|")
        for r in blocked:
            url = r.canonical_url or "(none)"
            alts = "arXiv search · INSPIRE-HEP · NASA ADS · Sci-Hub · KEK preprints"
            lines.append(f"| `{r.key}` | {url} | {alts} |")
        lines.append("")

    if lint:
        lines.append("## Bibliographic completeness (v3.6 lint — checks the .bib itself)")
        lines.append("")
        lines.append("A citation can be *true* (identity + claim PASS) while the "
                     "printed reference is still not *findable* because the entry "
                     "lacks journal/proceedings title, volume, or pages — the "
                     "classic desk-reject complaint. Required per type: "
                     "`@article` → journal+volume+pages; "
                     "`@inproceedings`/`@conference` → booktitle+pages; "
                     "`@incollection` → booktitle+publisher+pages; "
                     "`@book` → publisher; `@misc` → eprint/howpublished/note. "
                     "Entries with missing fields can never count as unanimous PASS.")
        lines.append("")
        for k, v in sorted(lint.items()):
            if v["missing"]:
                lines.append(f"- **`{k}`** [{v['type']}] — MISSING: "
                             + ", ".join(v["missing"]))
                if v["advisory"]:
                    lines.append("  - also: " + "; ".join(v["advisory"]))
            elif v["advisory"]:
                lines.append(f"- `{k}` [{v['type']}] — ok; note: "
                             + "; ".join(v["advisory"]))
        lines.append("")

    lines.append("## Per-citation verdicts")
    for r in results:
        lines.append(f"\n### `{r.key}` — {r.status_label}")
        lines.append(f"- URL: {r.canonical_url or '(none)'}")
        ev = r.evidence
        if ev.source == "pdf":
            lines.append(f"- evidence: local PDF "
                         f"`{ev.pdf_path.name if ev.pdf_path else '?'}` "
                         f"(pdftotext)")
        else:
            lines.append(f"- evidence: {ev.classification} — {ev.reason or 'OK'}")
        if r.meta_report:
            lines.append(f"- metadata-check: **{r.meta_report.verdict}** — "
                         f"{'; '.join(r.meta_report.rationale)}")
        if r.orphan_in_body:
            lines.append(f"- ⚠ never cited in body")
        if r.hard_fail:
            lines.append(f"- **HARD FAIL** — LLMs not called (fetch "
                         f"unavailable; cannot let prior-knowledge PASS).")
            continue
        if r.metadata_fail:
            lines.append(f"- **METADATA FAIL** — LLMs not called "
                         f"(deterministic mismatch is dispositive).")
            continue
        for m, v in r.by_model.items():
            verdict = v.get("verdict", "?")
            note = v.get("v4_note") or v.get("overall_note") or v.get("error") or ""
            lines.append(f"  - **{m}** → {verdict} — {note}")
            if verdict not in ("PASS", "PARSE_ERROR", "CALL_ERROR", "N/A"):
                for dim in ("supports_claim", "standard"):
                    d = v.get(dim, {})
                    if d.get("status") == "FAIL":
                        lines.append(f"    - {dim} FAIL: {d.get('note','')}")
    return "\n".join(lines)


# ── v4.1 three-state predicates + canonical audit JSON ──────────────────

def _aggregate(states: list[str]) -> str:
    """Fail-closed aggregation. PASS only when every state is PASS; FAIL when
    any is FAIL; otherwise UNKNOWN (missing/unavailable evidence is not
    agreement)."""
    if not states:
        return "UNKNOWN"
    if all(s == "PASS" for s in states):
        return "PASS"
    if any(s == "FAIL" for s in states):
        return "FAIL"
    return "UNKNOWN"


_QUOTE_RE = re.compile(r"``[^`]*''|\"[^\"]{10,}\"")
_NUM_RE = re.compile(r"\b\d+(?:\.\d+)?%?\b")


def citation_predicates(r: "CitationResult",
                        lint: dict[str, dict[str, Any]] | None) -> dict[str, str]:
    """Three-state (PASS/FAIL/UNKNOWN) predicates for one citation."""
    mr = r.meta_report
    verdict = mr.verdict if mr else None

    # identity — does this cite point to the right paper?
    if verdict == "FAIL":
        identity = "FAIL"          # deterministically a different paper
    elif verdict in ("PASS", "WRONG_ARXIV_SAME_PAPER",
                     "AUTHOR_MISMATCH_SAME_PAPER", "JOURNAL_FIELD_MISMATCH"):
        identity = "PASS"          # same paper confirmed by DOI/arXiv/title
    else:
        identity = "UNKNOWN"       # FLAG / no deterministic signal

    # metadata — are the printed fields correct and complete?
    if (verdict == "PASS" and not r.incomplete_fields
            and not r.wrong_arxiv_same_paper and not r.author_mismatch_same_paper
            and not r.journal_field_mismatch):
        metadata = "PASS"
    elif (r.wrong_arxiv_same_paper or r.author_mismatch_same_paper
          or r.journal_field_mismatch or r.incomplete_fields or verdict == "FAIL"):
        metadata = "FAIL"
    else:
        metadata = "UNKNOWN"

    # fulltext — do we hold the readable document body?
    fulltext = "PASS" if r.evidence.has_full_text else "UNKNOWN"

    # source_type_policy — every available reviewer must accept the source as
    # archival. Optional BibTeX completeness lint can add a FAIL, but its absence
    # in inline-bibitem mode must not turn an otherwise verified PDF UNKNOWN.
    standard_states: list[str] = []
    for model in MODELS_TO_USE:
        verdict = r.by_model.get(model) or {}
        status = (verdict.get("standard") or {}).get("status")
        standard_states.append(
            "PASS" if status == "PASS" else
            ("FAIL" if status == "FAIL" else "UNKNOWN"))
    source_type_policy = _aggregate(standard_states)
    if lint is not None:
        entry = lint.get(r.key)
        if entry is None:
            source_type_policy = "UNKNOWN"
        elif entry.get("missing"):
            source_type_policy = "FAIL"

    return {"identity": identity, "metadata": metadata,
            "fulltext": fulltext, "source_type_policy": source_type_policy}


def occurrence_predicates(r: "CitationResult") -> list[dict[str, Any]]:
    """One three-state record per manuscript \\cite occurrence, aggregated
    across models fail-closed.  The current model prompt folds claim support,
    claim strength, numeric verification, and verbatim-quote location into a
    single per-occurrence PASS/FAIL; we conservatively split that back out
    here (a future prompt can make the four dimensions first-class)."""
    out: list[dict[str, Any]] = []
    n = len(r.contexts)
    for i in range(1, n + 1):
        ctx = r.contexts[i - 1] if i - 1 < len(r.contexts) else ""
        per_model: list[str] = []
        quotes: list[str] = []
        for m in MODELS_TO_USE:
            mv = r.by_model.get(m) or {}
            state = str(mv.get("v4_verdict") or mv.get("verdict") or "MISSING")
            occ = None
            for o in (mv.get("v4_occurrences") or []):
                if str(o.get("id")) == str(i):
                    occ = o
                    break
            if occ is None:
                per_model.append("PASS" if state == "PASS" else
                                 ("FAIL" if state == "FAIL" else "UNKNOWN"))
                quotes.append("")
            else:
                ov = occ.get("verdict")
                quote = (occ.get("evidence") or "").strip()
                # Claim support includes located evidence, whether or not the
                # manuscript itself contains a direct quotation. Otherwise a
                # short/missing source quote could normalize to FLAG yet still
                # pass the independent publication gate.
                adequate_quote = len(quote) >= 15
                per_model.append(
                    "PASS" if ov == "PASS" and state == "PASS" and adequate_quote
                    else ("FAIL" if ov == "FAIL" or state == "FAIL" else "UNKNOWN"))
                quotes.append(quote)
        claim = _aggregate(per_model)
        claim_strength = claim  # folded into the same verdict (conservative)
        quotation = ("PASS" if (claim == "PASS" and all(len(q) >= 15 for q in quotes))
                     else ("FAIL" if claim == "FAIL" else "UNKNOWN")) \
            if _QUOTE_RE.search(ctx) else "NOT_APPLICABLE"
        quantitative = claim if _NUM_RE.search(ctx) else "NOT_APPLICABLE"
        out.append({
            "id": f"{r.key}:{i}",
            "key": r.key,
            "claim_support": claim,
            "claim_strength": claim_strength,
            "quantitative_check": quantitative,
            "quotation_check": quotation,
        })
    return out


# ── Driver ────────────────────────────────────────────────────────────

def run(tex_path: Path, *, report_path: Path | None,
        cap_usd: float, workers: int,
        only: set[str] | None,
        refs_dir: Path | None,
        no_llm: bool = False,
        bib_path: Path | None = None,
        json_path: Path | None = None) -> int:
    raw = tex_path.read_text(encoding="utf-8")
    tex_path = tex_path.resolve()
    text = strip_tex_comments(raw)
    body, bib = split_body_and_bib(text)
    bibitems = parse_bibitems(bib)
    cite_ctx = find_cite_contexts(body)

    # v4.0 — input hashing (A2): record exactly what is being audited, and
    # recheck at the end; a file that moved under us invalidates the run.
    if bib_path is None:
        bib_path = autodetect_bib(tex_path, text)
    if bib_path:
        bib_path = bib_path.resolve()
    tex_sha = sha256_file(tex_path)
    bib_sha = sha256_file(bib_path) if (bib_path and bib_path.is_file()) else None

    integrity_errors: list[str] = []
    native_mode = False
    if bib_path and bib_path.is_file():
        native_items, dup_errors = native_bibitems(bib_path)
        if native_items:
            native_mode = True
            integrity_errors.extend(dup_errors)
            bibitems = native_items
            print(f"[mode ] native BibTeX audit: {len(bibitems)} entries from "
                  f"{bib_path.name} (fields read structurally; "
                  f"bibitem-text heuristics bypassed)", file=sys.stderr)
    if not bibitems:
        integrity_errors.append("no bibliographic entries found in tex/bib")

    lint: dict[str, dict[str, Any]] | None = None
    if bib_path and bib_path.is_file():
        lint = completeness_lint(bib_path)
        n_inc = sum(1 for v in lint.values() if v["missing"])
        print(f"[lint ] {bib_path.name}: {n_inc}/{len(lint)} entries missing "
              f"required fields", file=sys.stderr)
    else:
        print("[lint ] no .bib found (pass --bib refs.bib) — completeness "
              "lint skipped", file=sys.stderr)

    bib_keys = {b.key for b in bibitems}
    cite_keys = set(cite_ctx.keys())
    orphan_bib = sorted(bib_keys - cite_keys)
    orphan_cite = sorted(cite_keys - bib_keys)

    print(f"[parse] {len(bibitems)} bibitems, "
          f"{len(cite_keys)} distinct keys cited", file=sys.stderr)
    print(f"[parse] {len(orphan_bib)} orphan bibitems, "
          f"{len(orphan_cite)} orphan cites", file=sys.stderr)
    if refs_dir:
        n_pdfs = sum(1 for b in bibitems if (refs_dir / f"{b.key}.pdf").is_file())
        print(f"[refs ] {n_pdfs}/{len(bibitems)} bibitems have local PDF "
              f"at {refs_dir}", file=sys.stderr)

    if only:
        bibitems = [b for b in bibitems if b.key in only]
        print(f"[filter] limited to {len(bibitems)} keys: "
              f"{sorted(only)}", file=sys.stderr)

    # ── PHASE I: PDF HARD LOCKOUT (front-loaded, BEFORE any LLM API call) ──
    # Every citation must have a readable local PDF *before* the audit starts.
    # The acquisition ladder (open/preprint → journal → github → sci-hub) runs
    # here, once, up-front.  If ANY source is unobtainable programmatically,
    # the whole run stops here — no model calls, no claim verification — and
    # the missing papers are listed with DOI/arXiv http links for the user to
    # go obtain.  A manuscript that can never pass the gate must not cost
    # model money to audit.
    evidence_cache: dict[str, Evidence] = {}
    missing_pdfs: list[tuple[BibItem, Evidence]] = []
    if _PDF_REQUIRED:
        for item in bibitems:
            ev = gather_evidence(item, refs_dir)
            evidence_cache[item.key] = ev
            if not ev.has_full_text:
                missing_pdfs.append((item, ev))
        if missing_pdfs:
            print("\nPDF HARD LOCKOUT — cannot proceed: "
                  f"{len(missing_pdfs)} source(s) unobtainable programmatically.",
                  file=sys.stderr)
            print("The acquisition ladder (open/preprint → journal → github → "
                  "sci-hub) failed for the following papers.  Obtain each one, "
                  "place it at `<refs_dir>/<key>.pdf`, and rerun.  No LLM calls "
                  "were made.", file=sys.stderr)
            for item, _ev in missing_pdfs:
                link = (item.canonical_url()
                        or (f"https://arxiv.org/abs/{item.arxiv}"
                            if item.arxiv else "(no DOI/URL — provide a local PDF)"))
                print(f"  - {item.key}  →  {link}", file=sys.stderr)
            # Emit a fail-closed audit JSON so the deterministic gate produces
            # the authoritative FAIL (missing fulltext -> UNKNOWN -> false).
            jp = json_path or tex_path.with_name(
                tex_path.stem + ".citation_audit.json")
            jp.parent.mkdir(parents=True, exist_ok=True)
            lockout_audit = {
                "schema_version": "1",
                "checker_version": CHECKER_VERSION,
                "inputs": {
                    "main_tex": {"path": str(tex_path), "sha256": tex_sha},
                    "refs_bib": {"path": str(bib_path) if bib_path else "",
                                 "sha256": bib_sha or ""},
                    "git_commit": checker_git_commit(),
                },
                "build": {"status": "UNKNOWN"},
                "citation_keys": {"status": "FAIL",
                                  "expected_count": len(bibitems),
                                  "audited_count": 0},
                "bibliography": [
                    {"key": b.key,
                     "identity": "UNKNOWN", "metadata": "UNKNOWN",
                     "fulltext": ("PASS"
                                  if (evidence_cache.get(b.key)
                                      and evidence_cache[b.key].has_full_text)
                                  else "UNKNOWN"),
                     "source_type_policy": "UNKNOWN"}
                    for b in bibitems],
                "citation_occurrences": [],
                "consistency": {"summary_counts": "FAIL",
                                "input_hashes": "PASS",
                                "no_stale_cache": "PASS"},
            }
            jp.write_text(json.dumps(lockout_audit, indent=2), encoding="utf-8")
            print(f"[done] citation_audit.json → {jp}", file=sys.stderr)
            return 4  # distinct exit code: PDF hard lockout

    # In --no-llm mode we never call the model layer, so skip the API-key
    # bootstrap entirely.  This lets the script run from a venv that doesn't
    # have the anthropic / openai / deepseek SDKs installed — the
    # deterministic metadata check is what catches the citation bugs anyway.
    if not no_llm:
        api_client.configure_tracker(cap_usd=cap_usd)
        api_client.load_keys()
        # Preflight probe: catch account-level spend limits / missing keys
        # BEFORE the per-citation loop wastes 30+ calls per blocked model.
        # A 1-token completion costs <$0.001 per model.
        print("[preflight] probing each model with a 1-token completion …",
              file=sys.stderr)
        for m in list(MODELS_TO_USE):
            try:
                api_client.call_model(m, "Reply with the single character: 1",
                                       label=f"preflight/{m}",
                                       temperature=0)
                print(f"[preflight] {m:10s} OK", file=sys.stderr)
            except Exception as e:  # noqa: BLE001
                err = f"{type(e).__name__}: {e}"
                if _is_spend_limit_error(err):
                    _UNAVAILABLE_MODELS.add(m)
                    print(f"[preflight] {m:10s} UNAVAILABLE — {err[:200]}",
                          file=sys.stderr)
                else:
                    print(f"[preflight] {m:10s} transient error (will retry "
                          f"per-citation): {err[:200]}", file=sys.stderr)
        available = [m for m in MODELS_TO_USE if m not in _UNAVAILABLE_MODELS]
        if not available:
            print("[preflight] ABORT: no models are reachable.  Add credits / "
                  "fix API keys for at least one of "
                  f"{MODELS_TO_USE}.", file=sys.stderr)
            return 2
        if _UNAVAILABLE_MODELS:
            print(f"[preflight] proceeding with {len(available)}/{len(MODELS_TO_USE)} "
                  f"models: {available}.  Unanimity will not require the "
                  f"unreachable model(s).", file=sys.stderr)
    else:
        print("[mode] --no-llm: deterministic metadata check only "
              "(no LLM calls, no API cost)", file=sys.stderr)

    results: list[CitationResult] = []
    for idx, item in enumerate(bibitems, 1):
        # Reuse the evidence acquired in the Phase I lockout pass (no
        # double-acquisition of the ladder / sci-hub).
        ev = evidence_cache.get(item.key) or gather_evidence(item, refs_dir)
        url = item.canonical_url()
        print(f"\n──[{idx}/{len(bibitems)}] {item.key} "
              f"{'─' * max(0, 60 - len(item.key))}",
              file=sys.stderr)
        print(f"  bibitem    : {item.raw[:200].strip()}"
              f"{'…' if len(item.raw) > 200 else ''}",
              file=sys.stderr)
        print(f"  source     : {ev.source} ({ev.classification})",
              file=sys.stderr)
        if ev.source == "pdf":
            print(f"  pdf        : {ev.pdf_path.name if ev.pdf_path else '?'} "
                  f"({len(ev.pdf_text)} chars)", file=sys.stderr)
        elif ev.source == "url":
            print(f"  url        : {url}", file=sys.stderr)
            print(f"  HTTP       : {ev.fetched.get('status', 0)}  "
                  f"final={ev.fetched.get('final_url') or '(none)'}",
                  file=sys.stderr)
            if ev.fetched.get("title"):
                print(f"  title      : {ev.fetched['title'][:160]}",
                      file=sys.stderr)
        if ev.reason and ev.classification != "ok":
            print(f"  reason     : {ev.reason}", file=sys.stderr)
        ctxs = cite_ctx.get(item.key, [])
        for i, c in enumerate(ctxs, 1):
            print(f"  cite[{i}]    : …{c[:200]}…", file=sys.stderr)

        # v3: run deterministic metadata check up-front (DOI/arXiv/title)
        meta_report = metadata_check(
            item.raw,
            ev.fetched if ev.source == "url" else None,
            ev.pdf_path.name if ev.source == "pdf" and ev.pdf_path else None,
            bib_title_override=item.title or None,
            bib_authors_override=item.bib_authors or None,
            bib_etal_override=item.bib_etal if item.bib_authors else None,
            bib_doi_override=item.doi or None,
            bib_arxiv_override=item.arxiv or None,
        )
        print(f"  meta-check : {meta_report.verdict} — "
              f"{'; '.join(meta_report.rationale)[:200]}",
              file=sys.stderr)

        # Deterministic metadata FAIL takes precedence over a no-PDF hard fail:
        # a fabricated DOI should be labeled as fabricated even when its PDF is
        # absent (the Crossref identity check runs without the paper).  Skip LLM
        # either way — the bibitem points to the wrong paper.
        if meta_report.verdict == "FAIL":
            print(f"  ▸ METADATA FAIL — skipping LLM call "
                  f"(deterministic mismatch, see rationale)",
                  file=sys.stderr)
            by_model = {m: {"verdict": "N/A",
                            "overall_note": "skipped — deterministic metadata FAIL"}
                        for m in MODELS_TO_USE}
            r = CitationResult(
                key=item.key, bibitem_raw=item.raw, canonical_url=url,
                evidence=ev, orphan_in_body=(item.key in orphan_bib),
                contexts=ctxs, by_model=by_model, hard_fail=False,
                meta_report=meta_report,
            )
            results.append(r)
            continue

        # MECHANICAL LOCK / no-evidence hard fail.  Reached only when the
        # citation's identity did not deterministically FAIL.  Includes the
        # v3.5 no_pdf / pdf_no_text classifications: no readable local PDF →
        # HARD FAIL here, before any LLM call.
        if ev.is_hard_fail:
            print(f"  ▸ HARD FAIL — skipping LLM call "
                  f"({ev.classification})", file=sys.stderr)
            by_model = {m: hard_fail_verdict(ev) for m in MODELS_TO_USE}
            r = CitationResult(
                key=item.key, bibitem_raw=item.raw, canonical_url=url,
                evidence=ev, orphan_in_body=(item.key in orphan_bib),
                contexts=ctxs, by_model=by_model, hard_fail=True,
                meta_report=meta_report,
            )
            results.append(r)
            continue

        if no_llm:
            # Deterministic-only mode: skip the LLM dispatch entirely.  The
            # report still surfaces every deterministic verdict (PASS, FAIL,
            # WRONG_ARXIV_SAME_PAPER, AUTHOR_MISMATCH_SAME_PAPER,
            # JOURNAL_FIELD_MISMATCH), just no claim-support / archival
            # judgments.
            by_model = {m: {"verdict": "N/A",
                            "overall_note": "skipped — --no-llm mode"}
                        for m in MODELS_TO_USE}
            r = CitationResult(
                key=item.key, bibitem_raw=item.raw, canonical_url=url,
                evidence=ev, orphan_in_body=(item.key in orphan_bib),
                contexts=ctxs, by_model=by_model, hard_fail=False,
                meta_report=meta_report,
            )
            results.append(r)
            continue

        # GUARD #2 (no-PDF-no-audit).  Last gate before any model call: the
        # evidence MUST be a parsed full-text PDF.  Guard #1 is the mechanical
        # lock in gather_evidence; Guard #3 is inside build_prompt; this is the
        # belt between them.  Anything here without full text is hard-failed,
        # never sent to an LLM.
        if _PDF_REQUIRED and not ev.has_full_text:
            print(f"  ▸ GUARD#2 HARD FAIL — no full-text PDF, skipping LLM",
                  file=sys.stderr)
            by_model = {m: hard_fail_verdict(ev) for m in MODELS_TO_USE}
            results.append(CitationResult(
                key=item.key, bibitem_raw=item.raw, canonical_url=url,
                evidence=ev, orphan_in_body=(item.key in orphan_bib),
                contexts=ctxs, by_model=by_model, hard_fail=True,
                meta_report=meta_report))
            continue

        prompt = build_prompt(item, ev, ctxs, meta_report)
        by_model: dict[str, dict[str, Any]] = {}
        with cf.ThreadPoolExecutor(max_workers=min(workers, len(MODELS_TO_USE))) as ex:
            futs = {ex.submit(call_one, m, prompt, item.key): m
                    for m in MODELS_TO_USE}
            for f in cf.as_completed(futs):
                m, v = f.result()
                by_model[m] = v
                verdict = v.get("verdict", "?")
                note = (v.get("overall_note") or v.get("error") or "")[:140]
                print(f"  ▸ {m:9s} → {verdict:5s}  {note}",
                      file=sys.stderr)

        # v4.0 (A6/A7/A13): reduce each model's per-occurrence JSON to one
        # verdict; PASS without a located quote is not a PASS.
        for m, mv in list(by_model.items()):
            nv, occs, note = normalize_model_verdict(mv, len(ctxs))
            if needs_evidence_quote_repair(mv, len(ctxs)):
                repair_prompt = prompt + """

SCHEMA REPAIR REQUEST:
The previous response marked every occurrence PASS but supplied an evidence
quote shorter than 15 characters. Re-audit the SAME citation and return the
complete requested JSON. For every PASS occurrence, evidence must be a verbatim
contiguous quote of at least 15 characters from PAGE/PDF TEXT that directly
supports that occurrence, with a precise location. Use a full relevant phrase
or sentence, not an isolated equation fragment. Do not omit any occurrence.
Judge the claim and archival standard independently; do not invent support.
"""
                _, repaired = call_one(m, repair_prompt, item.key)
                repaired["schema_repair_attempted"] = True
                repaired["previous_v4_verdict"] = nv
                mv = repaired
                by_model[m] = mv
                nv, occs, note = normalize_model_verdict(mv, len(ctxs))
                print(f"  ▸ {m:9s} quote-repair → {nv}  {note[:140]}",
                      file=sys.stderr)
            mv["v4_verdict"] = nv
            mv["v4_occurrences"] = occs
            mv["v4_note"] = note

        r = CitationResult(
            key=item.key, bibitem_raw=item.raw, canonical_url=url,
            evidence=ev, orphan_in_body=(item.key in orphan_bib),
            contexts=ctxs, by_model=by_model, hard_fail=False,
            meta_report=meta_report, occurrence_count=len(ctxs),
        )
        results.append(r)

        try:
            api_client.get_tracker().check(projected_cost=0.0)
        except api_client.BudgetExceeded as e:
            print(f"[budget] {e}", file=sys.stderr)
            break

    if no_llm:
        cost = {"total_cost_usd": 0.0, "cap_usd": cap_usd}
    else:
        cost = api_client.get_tracker().summary()
    print(f"[cost] total ${cost['total_cost_usd']:.4f} of "
          f"${cost['cap_usd']:.2f}", file=sys.stderr)

    if lint:
        for r in results:
            r.incomplete_fields = list(
                lint.get(r.key, {}).get("missing", []))

    # v4.1: manual overrides are a RECORD ONLY (for the report and for a human
    # to review).  They can no longer convert a FAIL into a PASS.  An override
    # may *supply new evidence*, which the checker then re-verifies; it never
    # bypasses a required predicate.  The deterministic gate never consults it.
    overrides: dict[str, Any] = {}
    if refs_dir and (refs_dir / "overrides.json").is_file():
        try:
            overrides = json.loads(
                (refs_dir / "overrides.json").read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            integrity_errors.append(f"overrides.json parse error: {e}")
    for r in results:
        if r.key in overrides:
            r.manual_override = overrides[r.key]

    # v4.0 (A2): inputs must not have moved during the run.
    aborted = (sha256_file(tex_path) != tex_sha
               or (sha256_file(bib_path)
                   if bib_path and bib_path.is_file() else None) != bib_sha)

    # ── canonical three-state citation_audit.json ──────────────────────
    json_path = json_path or tex_path.with_name(
        tex_path.stem + ".citation_audit.json")
    result_by_key = {r.key: r for r in results}
    bibliography: list[dict[str, Any]] = []
    for b in bibitems:
        r = result_by_key.get(b.key)
        if r is None:
            bibliography.append({"key": b.key, "identity": "UNKNOWN",
                                 "metadata": "UNKNOWN", "fulltext": "UNKNOWN",
                                 "source_type_policy": "UNKNOWN"})
        else:
            bibliography.append({"key": b.key, **citation_predicates(r, lint)})
    occurrences: list[dict[str, Any]] = []
    for r in results:
        occurrences.extend(occurrence_predicates(r))

    build_status = "PASS"
    if aborted:
        build_status = "FAIL"
    elif no_llm or len(results) < len(bibitems):
        build_status = "UNKNOWN"

    ck_status = "PASS"
    if orphan_cite:
        ck_status = "FAIL"
    elif len(results) != len(bibitems):
        ck_status = "UNKNOWN"

    expected_count = len(bibitems)
    audited_count = len(results)
    occ_expected = sum(len(cite_ctx.get(b.key, [])) for b in bibitems)
    occ_audited = len(occurrences)
    summary_counts = "PASS" if (len(bibliography) == expected_count
                                and audited_count == expected_count
                                and occ_audited == occ_expected) else "FAIL"
    input_hashes = "FAIL" if aborted else "PASS"
    no_stale_cache = "PASS"  # the checker keeps no cache; every run is fresh

    audit = {
        "schema_version": "1",
        "checker_version": CHECKER_VERSION,
        "inputs": {
            "main_tex": {"path": str(tex_path), "sha256": tex_sha},
            "refs_bib": {"path": str(bib_path) if bib_path else "",
                         "sha256": bib_sha or ""},
            "git_commit": checker_git_commit(),
        },
        "build": {"status": build_status},
        "citation_keys": {"status": ck_status,
                          "expected_count": expected_count,
                          "audited_count": audited_count},
        "bibliography": bibliography,
        "citation_occurrences": occurrences,
        "consistency": {"summary_counts": summary_counts,
                        "input_hashes": input_hashes,
                        "no_stale_cache": no_stale_cache},
    }
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(audit, indent=2), encoding="utf-8")
    print(f"[done] citation_audit.json → {json_path}", file=sys.stderr)

    # The Markdown report carries diagnostic detail only.  It does NOT decide
    # readiness; the deterministic gate (publication_gate.py) does, and its
    # verdict is the single source of truth.
    report = md_report(results, orphan_bib, orphan_cite, cost, refs_dir, lint)
    gate = ["", "## Publication gate (v4.1 — delegated)", "",
            f"- AUDITOR RUN: {'ABORTED — input file changed during run (A2)' if aborted else 'COMPLETED'}",
            f"- manuscript: `{tex_path}`  sha256 `{tex_sha[:16]}…`",
            f"- bibliography: `{bib_path or '(bibitem mode)'}`  sha256 `{(bib_sha or 'n/a')[:16]}…`",
            f"- checker v{CHECKER_VERSION} (commit {checker_git_commit()})",
            f"- citation occurrences audited: {occ_audited} across {audited_count} keys",
            f"- publication readiness is decided by the deterministic gate ONLY:",
            f"  `python publication_gate.py {json_path}`"]
    report += "\n".join(gate) + "\n"

    if report_path:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(report, encoding="utf-8")
        print(f"[done] report → {report_path}", file=sys.stderr)
    else:
        print(report)

    # The auditor reports whether the AUDIT ran, never whether the manuscript
    # is publication-ready.  That is the gate's job alone (publication_gate.py).
    if aborted:
        print("AUDITOR RUN: ABORTED — an input file changed during the run",
              file=sys.stderr)
        print(f"Gate it with: python publication_gate.py {json_path}",
              file=sys.stderr)
        return 3
    print(f"AUDITOR RUN: COMPLETED — checker v{CHECKER_VERSION}",
          file=sys.stderr)
    print(f"Gate it with: python publication_gate.py {json_path}",
          file=sys.stderr)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(prog="check-citations",
                                  description=__doc__.splitlines()[0])
    ap.add_argument("tex", type=Path, help="Path to the .tex file.")
    ap.add_argument("--refs-dir", type=Path, default=None,
                    help="Directory containing <key>.pdf files. "
                         "If present, used in place of URL fetch.")
    ap.add_argument("--report", type=Path, default=None,
                    help="Write report to this Markdown file "
                         "(default: stdout).")
    ap.add_argument("--cap-usd", type=float, default=5.00,
                    help="Hard cost cap in USD. Default 5.00.")
    ap.add_argument("--workers", type=int, default=3,
                    help="Parallel model calls per citation. Default 3.")
    ap.add_argument("--only", type=str, default="",
                    help="Comma-separated bibitem keys to check "
                         "(default: all).")
    ap.add_argument("--no-llm", action="store_true",
                    help="Skip LLM dispatch entirely — only run the "
                         "deterministic metadata checks (PASS/FAIL/"
                         "WRONG_ARXIV/AUTHOR_MISMATCH/JOURNAL_FIELD). "
                         "Free, no API keys needed, no SDK imports.  Catches "
                         "every bib bug the LLM layer wouldn't have caught "
                         "anyway (the LLM only judges fuzzy supports_claim).")
    ap.add_argument("--no-pdf-required", action="store_true",
                    help="Disable the v3.5 mechanical PDF lock.  By default a "
                         "citation HARD-FAILS before any LLM call unless a "
                         "readable local <key>.pdf exists.  This flag restores "
                         "the older behavior where a publisher landing page / "
                         "Crossref record can carry a citation to the LLM layer "
                         "(NOT recommended — that is verification-in-name-only).")
    ap.add_argument("--allow-scihub", action="store_true", default=True,
                    help="Enable the last-resort (Sci-Hub) stage of the PDF "
                         "acquisition ladder.  ON by default since 2026-08-09; "
                         "open/preprint and publisher sources are still tried "
                         "first and this stage only runs if they all fail.")
    ap.add_argument("--no-scihub", dest="allow_scihub", action="store_false",
                    help="Disable the last-resort (Sci-Hub) stage; restrict the "
                         "ladder to open/preprint and publisher sources.")
    ap.add_argument("--bib", type=Path, default=None,
                    help="Original BibTeX .bib file for the v3.6 "
                         "completeness lint (journal/booktitle/volume/pages "
                         "presence). Auto-detected from \\bibliography{...} "
                         "beside the .tex when omitted; required when the "
                         "checker runs on a bibitem-converted copy. "
                         "v4.0: when a real .bib is supplied it is audited "
                         "NATIVELY (structured fields; no conversion step).")
    ap.add_argument("--json", type=Path, default=None,
                    help="v4.1: write the canonical three-state "
                         "citation_audit.json to this path (default: "
                         "<tex>.citation_audit.json beside the tex). The "
                         "deterministic gate consumes this file; it is the "
                         "single source of truth.")
    args = ap.parse_args()
    only = {k.strip() for k in args.only.split(",") if k.strip()} or None
    global _PDF_REQUIRED, _ALLOW_SCIHUB
    _PDF_REQUIRED = not args.no_pdf_required
    _ALLOW_SCIHUB = args.allow_scihub
    if not args.tex.is_file():
        sys.exit(f"[check-citations] no such file: {args.tex}")
    if args.refs_dir and not args.refs_dir.is_dir():
        sys.exit(f"[check-citations] --refs-dir is not a directory: "
                 f"{args.refs_dir}")
    return run(args.tex, report_path=args.report,
               cap_usd=args.cap_usd, workers=args.workers, only=only,
               refs_dir=args.refs_dir, no_llm=args.no_llm,
               bib_path=args.bib, json_path=args.json)


if __name__ == "__main__":
    sys.exit(main())
