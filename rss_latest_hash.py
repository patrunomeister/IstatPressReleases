import hashlib
import csv
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen
import xml.etree.ElementTree as ET


FEED_PREFIX_MAP: dict[str, str] = {
    "prezzi-al-consumo": "PRE",
    "produzione-industriale": "PRO",
    "occupati-e-disoccupati": "OCC",
    "conti-nazionali": "CON",
    "poverta-relativa-e-assoluta": "POV",
    "natalita-e-fecondita": "NAT",
    "produzione-editoriale": "EDI",
    "viaggi-e-vacanze": "VIA",
    "statistiche-today": "STA",
}

TITLE_CODE_RULES: list[tuple[str, str]] = [
    ("prezzi al consumo", "CON"),
    ("produzione industriale", "IND"),
    ("prezzi alla produzione dell'industria", "IND"),
    ("occupati e disoccupati", "DIS"),
]

MONTH_MAP: dict[str, str] = {
    "gennaio": "GEN",
    "febbraio": "FEB",
    "marzo": "MAR",
    "aprile": "APR",
    "maggio": "MAG",
    "giugno": "GIU",
    "luglio": "LUG",
    "agosto": "AGO",
    "settembre": "SET",
    "ottobre": "OTT",
    "novembre": "NOV",
    "dicembre": "DIC",
}

MONTH_YEAR_RE = re.compile(rf"\b({'|'.join(MONTH_MAP.keys())})\s+(\d{{4}})\b")
ANNUAL_YEAR_RE = re.compile(r"\banno\s+(\d{4})\b")
ANNUAL_YEAR_RANGE_RE = re.compile(r"\banni\s+\d{4}\s*[-–]\s*(\d{4})\b")
MONTH_ABBR_BY_NUMBER = {
    number: abbreviation
    for number, abbreviation in enumerate(MONTH_MAP.values(), start=1)
}
HEADER_5_NEW = ["data", "titolo", "codice", "id_hash", "link"]
HEADER_4_NEW = ["titolo", "codice", "id_hash", "link"]
HEADER_4_OLD = ["titolo", "codice", "hashtag", "link"]
HEADER_3_OLD = ["titolo", "hashtag", "link"]
KNOWN_HEADERS = (HEADER_5_NEW, HEADER_4_NEW, HEADER_4_OLD, HEADER_3_OLD)


def read_feed_urls(file_path: Path) -> list[str]:
    if not file_path.exists():
        raise FileNotFoundError(f"File non trovato: {file_path}")

    urls: list[str] = []
    for line in file_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            urls.append(stripped)
    return urls


def to_utc(date_value: str | None) -> datetime:
    if not date_value:
        return datetime.min.replace(tzinfo=timezone.utc)

    try:
        dt = parsedate_to_datetime(date_value)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return datetime.min.replace(tzinfo=timezone.utc)


def parse_feed(feed_url: str) -> list[dict[str, str | datetime]]:
    with urlopen(feed_url, timeout=20) as response:
        xml_content = response.read()

    root = ET.fromstring(xml_content)
    entries: list[dict[str, str | datetime]] = []

    # RSS 2.0 format
    for item in root.findall("./channel/item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        pub_date_raw = (item.findtext("pubDate") or "").strip()

        if title and link:
            entries.append(
                {
                    "title": title,
                    "link": link,
                    "published": to_utc(pub_date_raw),
                }
            )

    # Atom fallback
    ns = {"atom": "http://www.w3.org/2005/Atom"}
    for entry in root.findall("./atom:entry", ns):
        title = (entry.findtext("atom:title", default="", namespaces=ns) or "").strip()
        updated_raw = (
            entry.findtext("atom:updated", default="", namespaces=ns) or ""
        ).strip()
        published_raw = (
            entry.findtext("atom:published", default="", namespaces=ns) or ""
        ).strip()

        link_elem = entry.find("atom:link[@rel='alternate']", ns)
        if link_elem is None:
            link_elem = entry.find("atom:link", ns)
        link = (link_elem.get("href") if link_elem is not None else "") or ""
        link = link.strip()

        if title and link:
            entries.append(
                {
                    "title": title,
                    "link": link,
                    "published": to_utc(updated_raw or published_raw),
                }
            )

    return entries


def extract_feed_slug(feed_url: str) -> str:
    match = re.search(r"/(?:tag|documenti)/([^/]+)/feed/", feed_url)
    if not match:
        raise ValueError(f"URL feed non valido o non supportato: {feed_url}")
    return match.group(1).strip().lower()


def build_press_code(
    feed_url: str, title: str, published: datetime | None = None
) -> str:
    feed_slug = extract_feed_slug(feed_url)
    feed_prefix = FEED_PREFIX_MAP.get(feed_slug)
    if not feed_prefix:
        raise ValueError(f"Feed non mappato: {feed_slug}")

    lowered_title = title.lower().replace("’", "'").strip()

    if feed_slug == "produzione-editoriale":
        if published and published != datetime.min.replace(tzinfo=timezone.utc):
            month_abbr = MONTH_ABBR_BY_NUMBER[published.month]
            return f"{feed_prefix}{month_abbr}{published.year}"
        raise ValueError(
            f"Data di pubblicazione non trovata per il contenuto editoriale: {title}"
        )

    if feed_slug == "natalita-e-fecondita":
        title_code = "FEC"
    elif feed_slug == "poverta-relativa-e-assoluta":
        title_code = "POV"
    else:
        title_code = ""
        for needle, code in TITLE_CODE_RULES:
            if needle in lowered_title:
                title_code = code
                break
    if not title_code:
        title_code = "NCL"

    provisional_code = "PRO" if "(dati provvisori)" in lowered_title else ""

    month_match = MONTH_YEAR_RE.search(lowered_title)
    if month_match:
        month_abbr = MONTH_MAP[month_match.group(1)]
        year = month_match.group(2)
    elif feed_slug in {"natalita-e-fecondita", "poverta-relativa-e-assoluta"}:
        annual_year_match = ANNUAL_YEAR_RE.search(lowered_title)
        if annual_year_match:
            return f"{feed_prefix}{title_code}{provisional_code}{annual_year_match.group(1)}"
    elif title_code == "NCL":
        annual_year_range_match = ANNUAL_YEAR_RANGE_RE.search(lowered_title)
        if annual_year_range_match:
            return (
                f"{feed_prefix}{title_code}{provisional_code}"
                f"{annual_year_range_match.group(1)}"
            )
    if not month_match and not (
        feed_slug in {"natalita-e-fecondita", "poverta-relativa-e-assoluta"}
        and ANNUAL_YEAR_RE.search(lowered_title)
    ):
        if published and published != datetime.min.replace(tzinfo=timezone.utc):
            month_abbr = MONTH_ABBR_BY_NUMBER[published.month]
            year = str(published.year)
        else:
            raise ValueError(
                f"Mese/anno o data di pubblicazione non trovati nel titolo: {title}"
            )

    return f"{feed_prefix}{title_code}{provisional_code}{month_abbr}{year}"


def compute_id_hash(link: str) -> str:
    """Identificativo del comunicato: MD5 dell'URL (univoco per comunicato)."""
    return hashlib.md5(link.strip().encode("utf-8"), usedforsecurity=False).hexdigest()


EDITORIAL_CODE_RE = re.compile(r"^(EDI[A-Z]{3}\d{4})(\d{2})?$")


def assign_editorial_progressives(rows: dict[str, tuple[str, str, str, str]]) -> None:
    """Aggiunge un progressivo a due cifre ai codici EDI (es. EDILUG202601).

    Piu' contenuti editoriali dello stesso mese condividono il codice base:
    il progressivo li rende univoci. I progressivi gia' assegnati non
    cambiano mai; i nuovi contenuti ricevono il numero successivo, in ordine
    di data e poi di link. `rows` e' {link: (data, titolo, codice, id_hash)}."""
    last_by_base: dict[str, int] = {}
    pending: list[tuple[str, str]] = []
    for link, (date_value, _, code, _) in rows.items():
        match = EDITORIAL_CODE_RE.match(code)
        if not match:
            continue
        base, suffix = match.groups()
        if suffix:
            last_by_base[base] = max(last_by_base.get(base, 0), int(suffix))
        else:
            pending.append((date_value, link))

    for _, link in sorted(pending):
        date_value, title_value, code, id_hash = rows[link]
        last_by_base[code] = last_by_base.get(code, 0) + 1
        rows[link] = (date_value, title_value, f"{code}{last_by_base[code]:02d}", id_hash)


def main() -> None:
    feeds_file = Path(__file__).with_name("rss_feeds.txt")
    output_file = Path(__file__).with_name("rss_latest_hash_output.csv")
    feed_urls = read_feed_urls(feeds_file)

    if not feed_urls:
        raise ValueError("Nessun feed trovato nel file di input.")

    rows_to_add: list[list[str]] = []
    for feed_url in feed_urls:
        try:
            feed_entries = parse_feed(feed_url)
        except (URLError, ET.ParseError) as exc:
            print(f"Feed non leggibile ({feed_url}): {exc}")
            continue

        if not feed_entries:
            continue

        # Vengono elaborati tutti gli elementi del feed (non solo il piu'
        # recente), cosi' da non perdere comunicati pubblicati tra
        # un'esecuzione e l'altra dello script.
        for entry in feed_entries:
            title = str(entry["title"])
            link = str(entry["link"])
            published = entry["published"]
            assert isinstance(published, datetime)
            data_str = (
                "" if published == datetime.min.replace(tzinfo=timezone.utc)
                else published.strftime("%Y-%m-%d")
            )
            try:
                code = build_press_code(feed_url, title, published)
            except ValueError as exc:
                print(f"Classificazione non riuscita ({feed_url}): {exc}")
                continue

            rows_to_add.append([data_str, title, code, link])

    if not rows_to_add:
        raise RuntimeError("Nessun elemento valido trovato nei feed RSS.")

    # existing_rows: link -> (data, titolo, codice, id_hash)
    existing_rows: dict[str, tuple[str, str, str, str]] = {}

    if output_file.exists():
        with output_file.open("r", encoding="utf-8", newline="") as csvfile:
            reader = csv.reader(csvfile)
            rows = [row for row in reader if row]

        if rows:
            header_normalized = [col.strip().lower() for col in rows[0]]
            is_new_5_header = header_normalized == HEADER_5_NEW
            data_rows = rows[1:] if header_normalized in KNOWN_HEADERS else rows

            for row in data_rows:
                if is_new_5_header and len(row) >= 5:
                    # Formato aggiornato: data, titolo, codice, id_hash, link
                    date_value, title_value, code_value, _, link_value = row[:5]
                    existing_rows[link_value] = (date_value, title_value, code_value, "")
                elif len(row) >= 4:
                    # Formato legacy (senza colonna "data"): titolo, codice,
                    # id_hash, link. La data di rilascio non e' nota per
                    # queste righe: viene lasciata vuota.
                    title_value, code_value, _, link_value = row[:4]
                    existing_rows[link_value] = ("", title_value, code_value, "")

    for data_value, title_value, code_value, link_value in rows_to_add:
        if link_value in existing_rows:
            # Elemento gia' presente nel file di output: non viene
            # re-inserito ne' sovrascritto.
            continue
        existing_rows[link_value] = (data_value, title_value, code_value, "")

    # L'id_hash e' sempre derivato dall'URL, che identifica il comunicato.
    for link_value, (date_value, title_value, code_value, _) in existing_rows.items():
        existing_rows[link_value] = (date_value, title_value, code_value, compute_id_hash(link_value))

    assign_editorial_progressives(existing_rows)

    def sort_date_key(date_str: str) -> datetime:
        if not date_str:
            return datetime.min
        try:
            return datetime.strptime(date_str, "%Y-%m-%d")
        except ValueError:
            return datetime.min

    # Ordina il file di output per data dalla piu' recente alla piu' remota
    # (le righe con data sconosciuta vengono messe in fondo). A parita' di
    # data l'ordine e' per link, grazie alla stabilita' dell'ordinamento.
    sorted_items = sorted(existing_rows.items())
    sorted_items.sort(key=lambda item: sort_date_key(item[1][0]), reverse=True)

    with output_file.open("w", encoding="utf-8", newline="") as csvfile:
        writer = csv.writer(csvfile)
        writer.writerow(HEADER_5_NEW)
        for link_value, (date_value, title_value, code_value, id_hash_value) in sorted_items:
            writer.writerow([date_value, title_value, code_value, id_hash_value, link_value])


if __name__ == "__main__":
    main()