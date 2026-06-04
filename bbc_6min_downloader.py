#!/usr/bin/env python3
"""
Download BBC Learning English 6 Minute English episodes for personal study.

The script uses the public podcast RSS feed for episode metadata and audio,
then visits each episode page to locate transcript PDF links when available.
It avoids aggressive crawling by default and skips files that already exist.
"""

from __future__ import annotations

import argparse
import dataclasses
import email.utils
import html
import json
import re
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Iterable
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlparse
from urllib.request import Request, urlopen


DEFAULT_RSS_URL = "https://podcasts.files.bbci.co.uk/p02pc9tn.rss"
USER_AGENT = "Mozilla/5.0 (compatible; personal-study-downloader/1.0)"


@dataclasses.dataclass
class Episode:
    title: str
    page_url: str
    audio_url: str
    pub_date: str
    description: str
    guid: str


@dataclasses.dataclass
class PageAssets:
    audio_url: str | None
    transcript_pdf_url: str | None
    all_pdf_urls: list[str]
    html_transcript: str | None


class LinkExtractor(HTMLParser):
    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.links: list[tuple[str, str]] = []
        self._href: str | None = None
        self._text_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "a":
            return
        attrs_dict = dict(attrs)
        href = attrs_dict.get("href")
        if href:
            self._href = urljoin(self.base_url, href)
            self._text_parts = []

    def handle_data(self, data: str) -> None:
        if self._href:
            self._text_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "a" and self._href:
            text = clean_text(" ".join(self._text_parts))
            self.links.append((self._href, text))
            self._href = None
            self._text_parts = []


class VisibleTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in {"script", "style", "noscript", "svg"}:
            self._skip_depth += 1

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in {"script", "style", "noscript", "svg"} and self._skip_depth:
            self._skip_depth -= 1

    def handle_data(self, data: str) -> None:
        if not self._skip_depth:
            text = data.strip()
            if text:
                self.parts.append(text)

    def text(self) -> str:
        return normalize_lines("\n".join(self.parts))


class HttpClient:
    def __init__(self, timeout: int, delay: float) -> None:
        self.timeout = timeout
        self.delay = delay
        self._last_request_at = 0.0

    def fetch(self, url: str) -> bytes:
        self._wait()
        request = Request(url, headers={"User-Agent": USER_AGENT})
        with urlopen(request, timeout=self.timeout) as response:
            return response.read()

    def download(self, url: str, target: Path, force: bool = False) -> bool:
        if target.exists() and target.stat().st_size > 0 and not force:
            return False

        target.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = target.with_suffix(target.suffix + ".part")

        self._wait()
        request = Request(url, headers={"User-Agent": USER_AGENT})
        with urlopen(request, timeout=self.timeout) as response:
            with tmp_path.open("wb") as file:
                shutil.copyfileobj(response, file)

        tmp_path.replace(target)
        return True

    def _wait(self) -> None:
        elapsed = time.monotonic() - self._last_request_at
        if elapsed < self.delay:
            time.sleep(self.delay - elapsed)
        self._last_request_at = time.monotonic()


def clean_text(value: str) -> str:
    value = html.unescape(value or "")
    value = re.sub(r"\s+", " ", value)
    return value.strip()


def normalize_lines(value: str) -> str:
    lines = [clean_text(line) for line in value.splitlines()]
    lines = [line for line in lines if line]
    return "\n".join(lines).strip()


def child_text(parent: ET.Element, tag: str) -> str:
    child = parent.find(tag)
    return clean_text(child.text if child is not None and child.text else "")


def raw_child_text(parent: ET.Element, tag: str) -> str:
    child = parent.find(tag)
    return child.text if child is not None and child.text else ""


def extract_urls(value: str, base_url: str | None = None) -> list[str]:
    urls: list[str] = []
    normalized_value = value.replace("\\/", "/")
    patterns = (
        re.compile(r"""href=["']([^"']+)["']""", re.IGNORECASE),
        re.compile(r"""https?://[^"'<>\s]+""", re.IGNORECASE),
    )

    for pattern in patterns:
        for match in pattern.findall(normalized_value):
            url = html.unescape(match).rstrip(".,)")
            if base_url:
                url = urljoin(base_url, url)
            if url not in urls:
                urls.append(url)
    return urls


def choose_learning_english_page(urls: Iterable[str]) -> str | None:
    for url in urls:
        lower = url.lower()
        if "bbc.co.uk/learningenglish" in lower and "6-minute-english" in lower:
            return url
    return None


def parse_rss(xml_bytes: bytes) -> list[Episode]:
    root = ET.fromstring(xml_bytes)
    channel = root.find("channel")
    if channel is None:
        raise ValueError("RSS feed does not contain a channel element.")

    episodes: list[Episode] = []
    for item in channel.findall("item"):
        enclosure = item.find("enclosure")
        audio_url = enclosure.attrib.get("url", "") if enclosure is not None else ""
        raw_description = raw_child_text(item, "description")
        description_urls = extract_urls(raw_description)
        page_url = choose_learning_english_page(description_urls) or child_text(item, "link")
        episodes.append(
            Episode(
                title=child_text(item, "title") or "Untitled episode",
                page_url=page_url,
                audio_url=audio_url,
                pub_date=child_text(item, "pubDate"),
                description=strip_html(raw_description),
                guid=child_text(item, "guid"),
            )
        )
    return episodes


def strip_html(value: str) -> str:
    parser = VisibleTextExtractor()
    parser.feed(value)
    text = parser.text()
    return text or clean_text(re.sub(r"<[^>]+>", " ", value))


def parse_pub_date(value: str) -> str:
    if not value:
        return "unknown-date"
    try:
        parsed = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return "unknown-date"
    if isinstance(parsed, datetime):
        return parsed.strftime("%Y-%m-%d")
    return "unknown-date"


def slugify(value: str, fallback: str) -> str:
    value = value.lower()
    value = re.sub(r"[^a-z0-9]+", "-", value)
    value = value.strip("-")
    return value[:80] or fallback


def extension_from_url(url: str, default: str) -> str:
    path = urlparse(url).path.lower()
    suffix = Path(path).suffix
    return suffix if suffix else default


def choose_transcript_pdf(
    links: Iterable[tuple[str, str]],
    raw_urls: Iterable[str] = (),
) -> tuple[str | None, list[str]]:
    pdfs: list[tuple[str, str]] = []
    for href, text in links:
        lower = f"{href} {text}".lower()
        if ".pdf" in urlparse(href).path.lower():
            pdfs.append((href, lower))

    for url in raw_urls:
        lower = url.lower()
        if ".pdf" in urlparse(url).path.lower() and all(url != href for href, _ in pdfs):
            pdfs.append((url, lower))

    if not pdfs:
        return None, []

    all_pdf_urls = list(dict.fromkeys(item[0] for item in pdfs))
    for href, lower in pdfs:
        if "transcript" in lower:
            return href, all_pdf_urls

    non_worksheets = [(href, lower) for href, lower in pdfs if "worksheet" not in lower]
    if non_worksheets:
        return non_worksheets[0][0], all_pdf_urls

    preferred_words = ("downloads/pdf", "learningenglish", "6min", "6-minute")
    for href, lower in pdfs:
        if any(word in lower for word in preferred_words):
            return href, all_pdf_urls
    return pdfs[0][0], all_pdf_urls


def choose_audio_link(links: Iterable[tuple[str, str]]) -> str | None:
    for href, text in links:
        lower = f"{href} {text}".lower()
        if ".mp3" in urlparse(href).path.lower() or "download audio" in lower:
            return href
    return None


def extract_html_transcript(html_bytes: bytes) -> str | None:
    parser = VisibleTextExtractor()
    parser.feed(html_bytes.decode("utf-8", errors="replace"))
    lines = parser.text().splitlines()
    lower_lines = [line.casefold() for line in lines]

    start = None
    for index, line in enumerate(lower_lines):
        if line in {"transcript", "the transcript"} or line.startswith("transcript "):
            start = index + 1
            break
        if "this is not a word-for-word transcript" in line:
            start = index
            break

    if start is None:
        return None

    end_markers = {
        "vocabulary",
        "more 6 minute english",
        "downloads",
        "download",
        "related content",
    }
    end = len(lines)
    for index in range(start + 1, len(lines)):
        line = lower_lines[index]
        if line in end_markers or line.startswith("more from bbc learning english"):
            end = index
            break

    transcript = normalize_lines("\n".join(lines[start:end]))
    return transcript if len(transcript.split()) >= 50 else None


def parse_page_assets(html_bytes: bytes, page_url: str) -> PageAssets:
    html_text = html_bytes.decode("utf-8", errors="replace")
    link_parser = LinkExtractor(page_url)
    link_parser.feed(html_text)
    raw_urls = extract_urls(html_text, page_url)
    transcript_pdf_url, pdf_urls = choose_transcript_pdf(link_parser.links, raw_urls)
    audio_url = choose_audio_link(link_parser.links)
    return PageAssets(
        audio_url=audio_url,
        transcript_pdf_url=transcript_pdf_url,
        all_pdf_urls=pdf_urls,
        html_transcript=extract_html_transcript(html_bytes),
    )


def extract_pdf_text(pdf_path: Path) -> str | None:
    pdftotext = shutil.which("pdftotext")
    if pdftotext:
        result = subprocess.run(
            [pdftotext, "-layout", str(pdf_path), "-"],
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
        if result.returncode == 0 and result.stdout.strip():
            return normalize_lines(result.stdout)

    try:
        from pypdf import PdfReader  # type: ignore
    except ImportError:
        return None

    try:
        reader = PdfReader(str(pdf_path))
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
    except Exception:
        return None
    text = normalize_lines(text)
    return text or None


def write_text(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value.rstrip() + "\n", encoding="utf-8")


def write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def episode_dir(base_dir: Path, episode: Episode, index: int) -> Path:
    date = parse_pub_date(episode.pub_date)
    slug = slugify(episode.title, f"episode-{index:03d}")
    return base_dir / f"{date}_{slug}"


def process_episode(
    client: HttpClient,
    episode: Episode,
    out_dir: Path,
    index: int,
    args: argparse.Namespace,
) -> None:
    target_dir = episode_dir(out_dir, episode, index)
    target_dir.mkdir(parents=True, exist_ok=True)

    print(f"[{index}] {episode.title}")
    assets: PageAssets | None = None
    page_error = ""

    if episode.page_url:
        try:
            page_html = client.fetch(episode.page_url)
            if args.save_html:
                (target_dir / "page.html").write_bytes(page_html)
            assets = parse_page_assets(page_html, episode.page_url)
        except (HTTPError, URLError, TimeoutError, ValueError) as error:
            page_error = str(error)
            print(f"  page skipped: {page_error}")

    audio_url = episode.audio_url or (assets.audio_url if assets else "")
    transcript_pdf_url = assets.transcript_pdf_url if assets else None

    if audio_url and not args.skip_audio:
        audio_ext = extension_from_url(audio_url, ".mp3")
        audio_path = target_dir / f"audio{audio_ext}"
        try:
            changed = client.download(audio_url, audio_path, force=args.force)
            print(f"  audio {'downloaded' if changed else 'exists'}: {audio_path.name}")
        except (HTTPError, URLError, TimeoutError) as error:
            print(f"  audio failed: {error}")

    transcript_text: str | None = assets.html_transcript if assets else None
    transcript_pdf_path: Path | None = None
    if transcript_pdf_url and not args.skip_pdf:
        transcript_pdf_path = target_dir / "transcript.pdf"
        try:
            changed = client.download(transcript_pdf_url, transcript_pdf_path, force=args.force)
            print(f"  transcript PDF {'downloaded' if changed else 'exists'}")
            pdf_text = extract_pdf_text(transcript_pdf_path)
            if pdf_text:
                transcript_text = pdf_text
        except (HTTPError, URLError, TimeoutError) as error:
            print(f"  transcript PDF failed: {error}")

    if transcript_text:
        write_text(target_dir / "transcript.txt", transcript_text)
        print("  transcript text saved")
    elif episode.description:
        fallback = (
            "Full transcript text was not extracted automatically.\n"
            "The episode summary is saved below. If transcript.pdf exists, install pypdf or pdftotext "
            "and rerun this script to create transcript.txt from the PDF.\n\n"
            f"{episode.description}"
        )
        write_text(target_dir / "summary.txt", fallback)
        print("  transcript text unavailable; summary saved")

    write_json(
        target_dir / "metadata.json",
        {
            "title": episode.title,
            "pub_date": episode.pub_date,
            "page_url": episode.page_url,
            "audio_url": audio_url,
            "transcript_pdf_url": transcript_pdf_url,
            "all_pdf_urls": assets.all_pdf_urls if assets else [],
            "guid": episode.guid,
            "description": episode.description,
            "page_error": page_error,
        },
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Download BBC Learning English 6 Minute English audio and transcripts."
    )
    parser.add_argument("--rss-url", default=DEFAULT_RSS_URL, help="Podcast RSS URL.")
    parser.add_argument("--output", default="downloads/bbc_6min_english", help="Output directory.")
    parser.add_argument("--limit", type=int, default=5, help="Number of latest episodes to download.")
    parser.add_argument("--delay", type=float, default=1.5, help="Delay between HTTP requests in seconds.")
    parser.add_argument("--timeout", type=int, default=30, help="HTTP timeout in seconds.")
    parser.add_argument("--force", action="store_true", help="Overwrite existing downloaded files.")
    parser.add_argument("--skip-audio", action="store_true", help="Do not download audio files.")
    parser.add_argument("--skip-pdf", action="store_true", help="Do not download transcript PDFs.")
    parser.add_argument("--save-html", action="store_true", help="Save episode page HTML for debugging.")
    parser.add_argument("--dry-run", action="store_true", help="List matching episodes without downloading.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.limit < 1:
        print("--limit must be at least 1", file=sys.stderr)
        return 2

    client = HttpClient(timeout=args.timeout, delay=args.delay)
    out_dir = Path(args.output).expanduser().resolve()

    try:
        rss_xml = client.fetch(args.rss_url)
        episodes = parse_rss(rss_xml)
    except (HTTPError, URLError, TimeoutError, ValueError, ET.ParseError) as error:
        print(f"RSS failed: {error}", file=sys.stderr)
        return 1

    selected = episodes[: args.limit]
    if args.dry_run:
        for index, episode in enumerate(selected, start=1):
            print(f"{index}. {parse_pub_date(episode.pub_date)} {episode.title}")
            print(f"   audio: {episode.audio_url or '(not in RSS)'}")
            print(f"   page:  {episode.page_url or '(not in RSS)'}")
        return 0

    print(f"Saving to: {out_dir}")
    for index, episode in enumerate(selected, start=1):
        try:
            process_episode(client, episode, out_dir, index, args)
        except KeyboardInterrupt:
            raise
        except Exception as error:
            print(f"  episode failed: {error}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
