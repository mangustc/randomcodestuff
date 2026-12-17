import argparse
import sys
from urllib.parse import unquote, urldefrag, urljoin

import requests
import spacy
from bs4 import BeautifulSoup
from mpi4py import MPI
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

ROOT_URL = "https://en.wikipedia.org/wiki/Climate_of_the_United_States"
HEADERS = {"User-Agent": "PVIS-Lab3-MPI/1.0 (educational project)"}
ENTITY_LABELS = {"GPE", "LOC"}
SKIP_PREFIXES = ("/wiki/Special:", "/wiki/Template:", "/wiki/File:")


def make_session(exit_on_network_error: bool = False) -> requests.Session:
    session = requests.Session()
    session.headers.update(HEADERS)
    if not exit_on_network_error:
        retry = Retry(total=5, backoff_factor=1.0, status_forcelist=(429, 500, 502, 503, 504))
        adapter = HTTPAdapter(max_retries=retry)
        session.mount("https://", adapter)
        session.mount("http://", adapter)
    return session


def fetch_region_links(session: requests.Session) -> dict[str, str]:
    resp = session.get(ROOT_URL, timeout=30)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "lxml")

    target_navbox = None
    for navbox in soup.select(".navbox"):
        title = navbox.select_one(".navbox-title")
        if title and "Climate of the United States" in title.get_text(" ", strip=True):
            if not any(
                "Climate of the United States" in t.get_text(" ", strip=True)
                for inner in navbox.select(".navbox")
                if (t := inner.select_one(".navbox-title"))
            ):
                target_navbox = navbox
                break

    if target_navbox is None:
        raise RuntimeError("Could not find 'Climate of the United States' navbox")

    links: dict[str, str] = {}
    for cell in target_navbox.select("td.navbox-list")[:3]:
        for a in cell.select("a[href]"):
            if "new" in (a.get("class") or []):
                continue
            url = urljoin("https://en.wikipedia.org", a["href"])
            path = urldefrag(url)[0].removeprefix("https://en.wikipedia.org")
            if not path.startswith("/wiki/") or path.startswith(SKIP_PREFIXES):
                continue
            text = a.get_text(" ", strip=True)
            if text:
                links[url] = text
    return links


def strip_from_references(content) -> None:
    ref_heading = None
    for h in content.select("h2, h3, h4, h5, h6"):
        if h.get("id") == "References" or h.get_text(" ", strip=True).lower() == "references":
            ref_heading = h
            break
    if ref_heading is None:
        return

    node = ref_heading.find_parent("section") or ref_heading
    while node is not None and node.parent is not None:
        for sib in list(node.find_next_siblings()):
            sib.decompose()
        if node.parent is content:
            node.decompose()
            break
        parent = node.parent
        node.decompose()
        node = parent


def extract_text(html: str, fragment: str) -> str:
    soup = BeautifulSoup(html, "lxml")
    if not fragment:
        canon = soup.select_one("link[rel=canonical]")
        if canon and canon.get("href"):
            fragment = urldefrag(canon["href"])[1]

    content = soup.select_one("#mw-content-text .mw-parser-output")
    if content is None:
        return ""

    for tag in content.select(
        "sup.reference, .mw-editsection, style, script, .navbox, .sistersitebox, .reflist, .mw-references-wrap"
    ):
        tag.decompose()

    strip_from_references(content)

    if fragment:
        decoded = unquote(fragment)
        anchor = content.find(id=fragment) or content.find(id=decoded)
        if anchor is not None:
            sec = anchor.find_parent("section")
            if sec is not None:
                return sec.get_text(" ", strip=True)

            cur = anchor
            while cur.parent is not None and cur.parent is not content:
                cur = cur.parent
            level = int(anchor.name[1]) if anchor.name in ("h1", "h2", "h3", "h4", "h5", "h6") else 2
            parts = [cur.get_text(" ", strip=True)]
            for sib in cur.find_next_siblings():
                heading = sib if sib.name in ("h1", "h2", "h3", "h4", "h5", "h6") else sib.find(["h1", "h2", "h3", "h4", "h5", "h6"])
                if heading is not None and int(heading.name[1]) <= level:
                    break
                parts.append(sib.get_text(" ", strip=True))
            text = "\n".join(p for p in parts if p)
            if text:
                return text

    return "\n".join(t for child in content.find_all(recursive=False) if (t := child.get_text(" ", strip=True)))


def count_territories(nlp, text: str) -> int:
    if not text:
        return 0
    if len(text) > nlp.max_length:
        nlp.max_length = len(text) + 100
    doc = nlp(text)
    return sum(1 for ent in doc.ents if ent.label_ in ENTITY_LABELS)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--exit-on-network-error", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    comm = MPI.COMM_WORLD
    rank = comm.Get_rank()
    size = comm.Get_size()

    nlp = spacy.load("en_core_web_sm", enable=["tok2vec", "ner"])
    session = make_session(args.exit_on_network_error)

    comm.Barrier()
    start = MPI.Wtime()

    try:
        if rank == 0:
            links = fetch_region_links(session)
            urls = list(links)
            chunks = [urls[i::size] for i in range(size)]
        else:
            links = None
            chunks = None

        my_urls = comm.scatter(chunks, root=0)
        local_counts: dict[str, int] = {}
        for url in my_urls:
            base_url, fragment = urldefrag(url)
            resp = session.get(base_url, timeout=30)
            resp.raise_for_status()
            text = extract_text(resp.text, fragment)
            local_counts[url] = count_territories(nlp, text)

        gathered = comm.gather(local_counts, root=0)
    except requests.RequestException as e:
        print(f"rank {rank} network error: {e}", file=sys.stderr, flush=True)
        comm.Abort(1)

    if rank == 0:
        counts: dict[str, int] = {}
        for part in gathered:
            counts.update(part)
        elapsed = MPI.Wtime() - start

        top5 = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)[:5]
        for i, (url, count) in enumerate(top5, start=1):
            print(f"{i}. {links[url]} ({url}): {count}")
        print(f"time: {elapsed:.4f} s")


if __name__ == "__main__":
    main()
