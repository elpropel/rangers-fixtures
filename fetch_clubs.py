#!/usr/bin/env python3
"""Fetch Rangers Supporters Clubs worldwide from official & community directories,
geocode via postcodes.io (UK postcodes) and OpenStreetMap Nominatim (cached in
clubs_geocode_cache.json), and output clubs.json + clubs.csv.

Usage:
  python3 fetch_clubs.py [--dry-run] [--no-build] [--publish]
"""
import csv, datetime, html, json, re, subprocess, sys, time, urllib.parse, urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

D = Path(__file__).parent
CFG = json.load(open(D / "config.json"))
CACHE_PATH = D / "clubs_geocode_cache.json"
EXTRA_PATH = D / "clubs_extra.json"
PHONE_CACHE_PATH = D / "clubs_phone_cache.json"
UA = "RangersFixturesApp/1.0 (https://elpropel.github.io/rangers-fixtures/)"

RANGERS_URL = CFG.get("clubs_rangers_url", "https://www.rangers.co.uk/fans/supporters-clubs")
NARSA_USA_URL = CFG.get("clubs_narsa_usa_url", "https://narsa.ca/usa-club-directory/")
NARSA_CA_URL = CFG.get("clubs_narsa_ca_url", "https://narsa.ca/canada-club-directory/")
NARSA_API_URL = "https://narsa.ca/wp-json/wp/v2/pages?per_page=100&_fields=slug,title,link,content"
RANGERSPUBS_URL = CFG.get("clubs_rangerspubs_url", "https://www.rangerspubs.com/search?type=supporters_club")

UK_PC_RE = re.compile(r"\b([A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2})\b", re.I)

WELSH_HINTS = {
    "cardiff", "swansea", "wrexham", "newport", "bangor", "colwyn", "rhyl",
    "llandudno", "flint", "deeside", "caerphilly", "bridgend", "neath",
    "barry", "wales", "welsh", "cymru", "aberdare", "merthyr", "pontypridd",
    "llanelli", "aberystwyth", "carmarthen", "haverfordwest", "holyhead",
    "prestatyn", "mold", "shotton", "connah", "pembroke", "tenby", "penarth"
}
WELSH_PC_PREFIXES = ("CF", "SA", "LL", "NP", "LD")


def fetch_text(url: str, timeout: int = 30) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", errors="replace")


def strip_tags(s: str) -> str:
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s).replace("\xa0", " ")
    return re.sub(r"\s+", " ", s).strip()


def norm_key(name: str, country: str) -> str:
    s = re.sub(r"\([^)]*\)", " ", name.lower())
    s = re.sub(r"&amp;|&", " and ", s)
    s = re.sub(r"\b(glasgow rangers|rangers|supporters|supportes|club|clubs|rsc|the|fc|official|branch|no\.?\s*\d+)\b", " ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    s = re.sub(r"\s+", " ", s)
    c = country.lower().strip()
    if c in ("usa", "us", "united states of america"):
        c = "united states"
    return f"{s}|{c}"


def infer_town_from_name(name: str, region: str) -> str:
    # Remove common RSC suffixes/prefixes to extract the place name
    s = name.strip()
    s = re.sub(r"\([^)]*\)", "", s).strip()
    s = re.sub(r"\s*(?:&|and)\s+District\b", "", s, flags=re.I)
    s = re.sub(r"\b(Glasgow Rangers Supporters Club|Rangers Supporters Club|Rangers Supporters Association|Supporters Club|RSC|True Blues|Chosen Few|Loyal|Bears|Ibrox Exiles|Exiles|No\.?\s*\d+|1st|2nd|3rd)\b", "", s, flags=re.I)
    s = re.sub(r"^\s*(The|Official)\s+", "", s, flags=re.I)
    s = re.sub(r"[\-,/]+$", "", s).strip()
    s = re.sub(r"\s+", " ", s).strip()
    # If empty or generic (e.g. a player's name only), fall back to region
    if not s or len(s) < 3:
        return region.split(",")[0].strip()
    return s


def infer_town_from_address(addr: str) -> str:
    if not addr:
        return ""
    # Strip parenthetical notes like (Bus departure point: ...)
    a = re.sub(r"\([^)]*\)", "", addr).strip()
    # Remove UK postcode
    a_no_pc = UK_PC_RE.sub("", a).strip(" ,.-")
    parts = [p.strip() for p in a_no_pc.split(",") if p.strip()]
    if len(parts) >= 2:
        # Usually last part before postcode is town/city (or county/country)
        cand = parts[-1]
        if cand.lower() in ("scotland", "england", "wales", "northern ireland", "uk", "united kingdom", "australia", "thailand", "canada", "usa", "united states", "spain"):
            cand = parts[-2] if len(parts) >= 2 else cand
        # Strip Australian/US/CA state+postcode like "NSW 2010" or "WA 6007"
        cand = re.sub(r"\b(NSW|VIC|QLD|WA|SA|TAS|ACT|NT|ON|BC|AB|QC|NS|MB|SK|NL|NB|PE|TX|CA|NY|FL|IL|NJ|NV|PA|AZ|GA|NC|VA|OH|MA|MI|WA|OR|CO)\b.*$", "", cand).strip(" ,.-")
        if cand:
            return cand
    return ""


def infer_rangers_country(section: str, name: str, meeting: str) -> str:
    sec = section.lower()
    blob = f"{name} {meeting}".lower()
    if "scarborough" in blob:
        return "England"
    if sec in (
        "ayrshire", "dumfries & galloway", "edinburgh, lothians & borders", "fife",
        "forth valley & central scotland", "glasgow",
        "greater glasgow, renfrewshire & dunbartonshire",
        "highlands, islands & argyll", "lanarkshire", "perthshire, north east & moray"
    ):
        return "Scotland"
    if sec == "northern ireland":
        return "Northern Ireland"
    if sec == "england and wales":
        pc = UK_PC_RE.search(meeting or "")
        if pc and pc.group(1).upper().startswith(WELSH_PC_PREFIXES):
            return "Wales"
        if any(w in blob for w in WELSH_HINTS):
            return "Wales"
        if "isle of man" in blob:
            return "Isle of Man"
        return "England"
    if sec == "overseas territories":
        if "gibraltar" in blob:
            return "Gibraltar"
        return "Overseas Territories"
    if sec == "north america":
        if any(k in blob for k in ("ottawa", "toronto", "canada", "calgary", "vancouver", "montreal", "ontario", "alberta")):
            return "Canada"
        return "United States"
    if sec == "oceania":
        if any(k in blob for k in ("new zealand", "auckland", "wellington", "christchurch", "nz")):
            return "New Zealand"
        return "Australia"
    # "Other"
    if "benalmádena" in blob or "benalmadena" in blob or "lanzarote" in blob or "spain" in blob or "tenerife" in blob or "benidorm" in blob:
        return "Spain"
    if "thailand" in blob or "hua hin" in blob or "bangkok" in blob or "pattaya" in blob:
        return "Thailand"
    if "luxembourg" in blob:
        return "Luxembourg"
    if "tel-aviv" in blob or "tel aviv" in blob or "israel" in blob:
        return "Israel"
    if "dawn beach" in blob:
        return "Turkey"
    if "humber" in blob:
        return "England"
    return "Other"


def parse_rangers_official() -> list[dict]:
    raw = fetch_text(RANGERS_URL)
    clubs = []
    acc_re = re.compile(
        r'<a[^>]*class="[^"]*m-accordion__title[^"]*"[^>]*>.*?<p>([^<]+)</p>.*?</a>'
        r'\s*<div[^>]*class="[^"]*m-accordion__content[^"]*"[^>]*>(.*?)</div>',
        re.S | re.I
    )
    for m in acc_re.finditer(raw):
        section = html.unescape(m.group(1)).strip()
        body = m.group(2)
        # Split into club blocks starting at <p><strong>...</strong></p>
        parts = re.split(r'(?=<p>\s*<strong>)', body, flags=re.I)
        for p in parts:
            nm = re.match(r'<p>\s*<strong>(.*?)</strong>\s*</p>(.*)', p, re.S | re.I)
            if not nm:
                continue
            name = strip_tags(nm.group(1))
            if not name or len(name) < 2:
                continue
            rest = nm.group(2)
            meeting = ""
            established = ""
            website = ""
            social = ""
            for li_m in re.finditer(r'<li[^>]*>(.*?)</li>', rest, re.S | re.I):
                li_html = li_m.group(1)
                li_txt = strip_tags(li_html)
                low = li_txt.lower()
                if low.startswith("established:"):
                    established = li_txt.split(":", 1)[1].strip()
                elif low.startswith("meeting place:"):
                    meeting = li_txt.split(":", 1)[1].strip()
                elif low.startswith("website:"):
                    href = re.search(r'href="(https?://[^"]+)"', li_html, re.I)
                    if href:
                        website = html.unescape(href.group(1)).strip()
                    else:
                        val = li_txt.split(":", 1)[1].strip()
                        if val and "." in val and " " not in val:
                            website = ("https://" + val) if not val.startswith("http") else val
                elif low.startswith("social media:"):
                    href = re.search(r'href="(https?://[^"]+)"', li_html, re.I)
                    if href:
                        social = html.unescape(href.group(1)).strip()
            country = infer_rangers_country(section, name, meeting)
            town = infer_town_from_address(meeting) or infer_town_from_name(name, section)
            # Clean special cases
            if "benalmádena" in name.lower():
                town = "Benalmádena"
            elif "lanzarote" in name.lower():
                town = "Puerto del Carmen, Las Palmas"
            elif "hua hin" in name.lower():
                town = "Hua Hin"
            elif "tel-aviv" in name.lower():
                town = "Tel Aviv"
            elif "luxembourg" in name.lower():
                town = "Luxembourg"
            elif "gibraltar" in name.lower():
                town = "Gibraltar"
            elif "sydney" in name.lower() and not infer_town_from_address(meeting):
                town = "Sydney"
            elif "rockingham" in name.lower():
                town = "Rockingham"
            elif "adelaide" in name.lower() and not town:
                town = "Adelaide"
            elif "dawn beach" in name.lower():
                town = "Fethiye"
            elif "humber pilot" in name.lower():
                town = "Kingston upon Hull"
            elif "new livingston" in name.lower():
                town = "Livingston"
            elif "scarborough" in name.lower():
                town = "Scarborough"
                country = "England"
            elif meeting.strip().upper() == "FK1":
                town = "Falkirk"
            clubs.append({
                "name": name,
                "town": town,
                "country": country,
                "region": section,
                "association": "Rangers FC Official Directory",
                "established": established,
                "meeting_place": meeting,
                "website": website or social,
                "source_url": RANGERS_URL,
                "source_name": "Rangers FC Official Directory",
            })
    return clubs


def parse_narsa() -> list[dict]:
    narsa_cache = D / "clubs_narsa.json"
    try:
        usa_html = fetch_text(NARSA_USA_URL)
        ca_html = fetch_text(NARSA_CA_URL)
        raw_api = fetch_text(NARSA_API_URL)
        if not raw_api.lstrip().startswith("["):
            raise ValueError("NARSA returned non-JSON challenge")
        pages_json = json.loads(raw_api)
    except Exception as exc:
        if narsa_cache.exists():
            print(f"NARSA live fetch skipped ({exc}); using clubs_narsa.json", file=sys.stderr)
            return json.loads(narsa_cache.read_text())
        raise
    by_slug = {p["slug"]: p for p in pages_json}

    ignore_slugs = {
        "executive", "application", "past-presidents", "tom-plunkett", "sammy-cox",
        "narsa-podcast", "tickets", "faq", "history", "constitution", "club-directory",
        "usa-club-directory", "canada-club-directory", "contact", "about", "news",
        "convention", "membership", "privacy-policy", "gallery", "hall-of-fame",
        "tributes-to-walter-smith", "hummel-na", "narsa-north-american-rangers-supporters-association"
    }

    def extract_slugs(page_html: str) -> list[str]:
        found = []
        for m in re.finditer(r'href="https://narsa\.ca/([a-z0-9-]+)/"', page_html, re.I):
            slug = m.group(1).lower()
            if slug not in ignore_slugs and slug in by_slug and slug not in found:
                found.append(slug)
        return found

    clubs = []
    for country, slugs in (("United States", extract_slugs(usa_html)), ("Canada", extract_slugs(ca_html))):
        for slug in slugs:
            p = by_slug[slug]
            name = html.unescape(p["title"]["rendered"]).strip()
            content_html = p["content"]["rendered"]
            txt = strip_tags(content_html)
            # Extract venue/address after "Where to find us"
            meeting = ""
            m_where = re.search(r"Where to find us\s*(.+?)(?:Tweets by|Facebook|Instagram|Twitter|$)", txt, re.I)
            if m_where:
                meeting = m_where.group(1).strip(" :-")
                if len(meeting) > 160:
                    meeting = meeting[:160].rsplit(" ", 1)[0]
            # Extract best external link (prefer non-twitter-widget website/facebook/x)
            links = [html.unescape(u) for u in re.findall(r'href="(https?://[^"]+)"', content_html)]
            website = ""
            for u in links:
                if "narsa.ca" in u or "ref_src=twsrc" in u or "maps.google" in u or "goo.gl" in u:
                    continue
                if not any(s in u for s in ("facebook.com", "twitter.com", "x.com", "instagram.com")):
                    website = u
                    break
            if not website:
                for u in links:
                    if "narsa.ca" in u or "ref_src=twsrc" in u:
                        continue
                    website = u
                    break
            if not website:
                website = p["link"]

            town = infer_town_from_address(meeting) or infer_town_from_name(name, country)
            # Clean known NARSA club towns
            slug_towns = {
                "bayou-city-loyal-rsc": "Houston, TX",
                "big-apple-bears-rsc": "New York, NY",
                "manateecountyrsc": "Bradenton, FL",
                "texas-true-blue-rsc": "Dallas, TX",
                "orange-county-rsc": "Orange County, CA",
                "kearny-scots-american-rsc": "Kearny, NJ",
                "grey-bruce-rsc": "Owen Sound, ON",
                "kawarthas-loyal-rsc": "Peterborough, ON",
                "niagara-true-blues-rsc": "Niagara Falls, ON",
                "bramalea-rsc": "Brampton, ON",
                "hamilton-ibrox-exiles-rsc": "Hamilton, ON",
                "cambridge-true-blues-rsc": "Cambridge, ON",
                "windsor-true-blues-rsc": "Windsor, ON",
                "toronto-central-rsc": "Toronto, ON",
                "toronto-midtown-rsc": "Toronto, ON",
                "london-rsc": "London, ON",
                "barrie-rsc": "Barrie, ON",
                "burlington-rsc": "Burlington, ON",
                "cobourg-glasgow-rsc": "Cobourg, ON",
                "ottawa-rsc": "Ottawa, ON",
                "montreal-rsc": "Montreal, QC",
                "rsc-of-calgary": "Calgary, AB",
                "victoria-rsc": "Victoria, BC",
                "las-vegas-loyal-rsc": "Las Vegas, NV",
                "chicago-rsc": "Chicago, IL",
                "los-angeles-true-blues-rsc": "Los Angeles, CA",
                "orlando-rsc": "Orlando, FL",
                "philadelphia-rsc": "Philadelphia, PA",
                "phoenix": "Phoenix, AZ",
                "san-francisco-rsc": "San Francisco, CA",
                "tampa-bay-rsc": "Tampa, FL",
            }
            if slug in slug_towns:
                town = slug_towns[slug]
            clubs.append({
                "name": name,
                "town": town,
                "country": country,
                "region": "North America",
                "association": "NARSA",
                "established": "",
                "meeting_place": meeting,
                "website": website,
                "source_url": p["link"],
                "source_name": "NARSA",
            })
    return clubs


def parse_rangerspubs() -> list[dict]:
    raw = fetch_text(RANGERSPUBS_URL)
    clubs = []
    card_re = re.compile(r'<a[^>]*href="(/pubs/[^"]+)"[^>]*>(.*?)</a>', re.S | re.I)
    for m in card_re.finditer(raw):
        href = "https://www.rangerspubs.com" + m.group(1)
        body = m.group(2)
        h2_m = re.search(r'<h2[^>]*>(.*?)</h2>', body, re.S | re.I)
        club_m = re.search(r'<p class="text-xs text-navy-light[^>]*>(.*?)</p>', body, re.S | re.I)
        loc_m = re.search(r'<svg.*?</svg><span>(.*?)</span>', body, re.S | re.I)
        addr_m = re.search(r'<p class="text-sm text-silver/80[^>]*>(.*?)</p>', body, re.S | re.I)
        venue = strip_tags(h2_m.group(1)) if h2_m else ""
        club_name = strip_tags(club_m.group(1)) if club_m else ""
        loc = strip_tags(loc_m.group(1)) if loc_m else ""
        addr = strip_tags(addr_m.group(1)) if addr_m else ""
        # Keep only actual Rangers Supporters Clubs (explicit club subtitle, or venue IS a Rangers SC)
        if not club_name:
            if re.search(r"rangers\s+supporters|\brsc\b", venue, re.I) and "linfield" not in venue.lower():
                club_name = venue
            else:
                continue
        loc_parts = [p.strip() for p in loc.split(",") if p.strip()]
        town = loc_parts[0] if loc_parts else ""
        country = loc_parts[-1] if len(loc_parts) >= 2 else ""
        if not country:
            continue
        if town.lower() == "scarborough" and country == "Scotland":
            country = "England"
        meeting = f"{venue}, {addr}" if (venue and addr and venue.lower() not in addr.lower()) else (addr or venue)
        clubs.append({
            "name": club_name,
            "town": town,
            "country": country,
            "region": country,
            "association": "RangersPubs.com Directory",
            "established": "",
            "meeting_place": meeting,
            "website": href,
            "source_url": href,
            "source_name": "RangersPubs.com",
        })
    return clubs


def merge_clubs(raw_list: list[dict]) -> list[dict]:
    merged: dict[str, dict] = {}
    order: list[str] = []
    for c in raw_list:
        k = norm_key(c["name"], c["country"])
        if k not in merged:
            entry = dict(c)
            entry["associations"] = [c["association"]] if c.get("association") else []
            entry["source_urls"] = [c["source_url"]] if c.get("source_url") else []
            merged[k] = entry
            order.append(k)
        else:
            ex = merged[k]
            if c.get("association") and c["association"] not in ex["associations"]:
                ex["associations"].append(c["association"])
            if c.get("source_url") and c["source_url"] not in ex["source_urls"]:
                ex["source_urls"].append(c["source_url"])
            # Prefer richer meeting place (with postcode or longer street address)
            if c.get("meeting_place"):
                if not ex.get("meeting_place") or (UK_PC_RE.search(c["meeting_place"]) and not UK_PC_RE.search(ex["meeting_place"])):
                    ex["meeting_place"] = c["meeting_place"]
            # Prefer non-rangerspubs website over rangerspubs fallback
            if c.get("website"):
                if not ex.get("website") or ("rangerspubs.com" in ex["website"] and "rangerspubs.com" not in c["website"]):
                    ex["website"] = c["website"]
            if c.get("established") and not ex.get("established"):
                ex["established"] = c["established"]
            if c.get("town") and (not ex.get("town") or len(c["town"]) < len(ex["town"])):
                ex["town"] = c["town"]
            if c.get("phone_e164") and not ex.get("phone_e164"):
                ex["phone"] = c.get("phone", "")
                ex["phone_e164"] = c["phone_e164"]
                ex["phone_label"] = c.get("phone_label", "")
    out = []
    for k in order:
        item = merged[k]
        # Clean association display string
        assocs = [a for a in item["associations"] if a != "RangersPubs.com Directory"] or item["associations"]
        item["association"] = " · ".join(assocs)
        out.append(item)
    return out


def bulk_postcodes(postcodes: list[str], cache: dict) -> int:
    todo = [p for p in dict.fromkeys(postcodes) if f"pc:{p}" not in cache]
    added = 0
    for i in range(0, len(todo), 100):
        batch = todo[i:i + 100]
        body = json.dumps({"postcodes": batch}).encode("utf-8")
        req = urllib.request.Request(
            "https://api.postcodes.io/postcodes",
            data=body,
            headers={"Content-Type": "application/json", "User-Agent": UA},
            method="POST"
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                data = json.loads(r.read().decode("utf-8"))
            for row in data.get("result") or []:
                q = row.get("query", "").upper().strip()
                res = row.get("result")
                if res and res.get("latitude") is not None:
                    cache[f"pc:{q}"] = {
                        "lat": round(float(res["latitude"]), 6),
                        "lng": round(float(res["longitude"]), 6),
                        "display_name": f"{res.get('admin_district') or ''}, {res.get('country') or ''}".strip(", "),
                        "source": "postcodes.io"
                    }
                    added += 1
                else:
                    cache[f"pc:{q}"] = None
        except Exception as exc:
            print("postcodes.io batch error:", exc, file=sys.stderr)
    return added


def nominatim_lookup(query: str, cache: dict) -> dict | None:
    key = f"nom:{query.lower().strip()}"
    if key in cache:
        return cache[key]
    url = "https://nominatim.openstreetmap.org/search?" + urllib.parse.urlencode({
        "q": query,
        "format": "json",
        "limit": 1,
    })
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    time.sleep(1.1)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            arr = json.loads(r.read().decode("utf-8"))
        if arr:
            res = {
                "lat": round(float(arr[0]["lat"]), 6),
                "lng": round(float(arr[0]["lon"]), 6),
                "display_name": arr[0].get("display_name", ""),
                "source": "nominatim"
            }
            cache[key] = res
            return res
        cache[key] = None
        return None
    except Exception as exc:
        print(f"Nominatim error for {query!r}: {exc}", file=sys.stderr)
        return None


def save_cache(cache: dict) -> None:
    CACHE_PATH.write_text(json.dumps(cache, indent=1, sort_keys=True, ensure_ascii=False) + "\n")


def geocode_all(clubs: list[dict]) -> None:
    cache = json.loads(CACHE_PATH.read_text()) if CACHE_PATH.exists() else {}

    # Pass 1: bulk UK postcodes via postcodes.io
    pcs = []
    for c in clubs:
        m = UK_PC_RE.search(c.get("meeting_place") or "")
        if m:
            pcs.append(re.sub(r"\s+", " ", m.group(1).upper().strip()))
    if pcs:
        n_pc = bulk_postcodes(pcs, cache)
        if n_pc:
            save_cache(cache)
            print(f"Bulk geocoded {n_pc} UK postcodes via postcodes.io")

    # Pass 2: assign postcode hits, then Nominatim for remaining (town/address)
    nom_calls = 0
    for c in clubs:
        c.setdefault("lat", None)
        c.setdefault("lng", None)
        c.setdefault("precision", "")
        c.setdefault("location_note", c.get("location_note", ""))
        if c.get("precision") == "manual" and c.get("lat") is not None:
            continue  # hand-set coordinates from clubs_extra.json

        m = UK_PC_RE.search(c.get("meeting_place") or "")
        if m:
            pc = re.sub(r"\s+", " ", m.group(1).upper().strip())
            hit = cache.get(f"pc:{pc}")
            if hit:
                c["lat"], c["lng"], c["precision"] = hit["lat"], hit["lng"], "postcode"
                continue

        # Try town + country via Nominatim
        town = (c.get("town") or "").strip()
        country = (c.get("country") or "").strip()
        queries = []
        # If there is a clear non-UK street address with digits, try it first?
        # Town + country is cleaner, faster, and deduplicates heavily across clubs in the same city.
        # For non-UK clubs with full street addresses, try street address first ONLY if it has a number & comma.
        mp = (c.get("meeting_place") or "").strip()
        if mp and re.search(r"\d", mp) and "," in mp and country not in ("Scotland", "England", "Wales", "Northern Ireland"):
            # Clean venue prefix before street if too long
            addr_q = mp.split(",", 1)[1].strip() if len(mp.split(",")) >= 3 else mp
            if country.lower() not in addr_q.lower():
                addr_q = f"{addr_q}, {country}"
            queries.append((addr_q, "address"))

        if town and country and country != "Other":
            q_town = town if country.lower() in town.lower() else f"{town}, {country}"
            queries.append((q_town, "town"))
        if c.get("region") and c["region"].lower() != "other" and country and country != "Other" and c["region"].lower() != town.lower():
            q_reg = f"{c['region'].split(',')[0].strip()}, {country}"
            queries.append((q_reg, "region"))

        for q, prec in queries:
            was_cached = f"nom:{q.lower().strip()}" in cache
            hit = nominatim_lookup(q, cache)
            if not was_cached:
                nom_calls += 1
                if nom_calls % 10 == 0:
                    save_cache(cache)
            if hit:
                c["lat"], c["lng"], c["precision"] = hit["lat"], hit["lng"], prec
                if prec in ("town", "region") and not c["location_note"]:
                    c["location_note"] = f"Town-level location ({town or c['region']}, {country})"
                break

    save_cache(cache)
    print(f"Nominatim live lookups made: {nom_calls}")


def attach_phones(clubs: list[dict]) -> None:
    pcache = json.loads(PHONE_CACHE_PATH.read_text()) if PHONE_CACHE_PATH.exists() else {}
    for c in clubs:
        c.setdefault("phone", "")
        c.setdefault("phone_e164", "")
        c.setdefault("phone_label", "")
        if c.get("phone_e164"):
            continue
        hit = pcache.get(f"{c['name']}|{c['country']}")
        if hit and hit.get("phone_e164"):
            c["phone"] = hit.get("phone") or hit["phone_e164"]
            c["phone_e164"] = hit["phone_e164"]
            c["phone_label"] = hit.get("phone_label") or "Venue"


def main() -> None:
    dry_run = "--dry-run" in sys.argv
    no_build = "--no-build" in sys.argv

    rangers_clubs = parse_rangers_official()
    narsa_clubs = parse_narsa()
    pubs_clubs = parse_rangerspubs()
    extra_clubs = json.loads(EXTRA_PATH.read_text()) if EXTRA_PATH.exists() else []
    for ec in extra_clubs:
        ec.setdefault("source_name", "Curated")

    print(f"Fetched raw: Rangers FC={len(rangers_clubs)}, NARSA={len(narsa_clubs)}, RangersPubs={len(pubs_clubs)}, Extra={len(extra_clubs)}")
    # Order: Rangers FC first (official names), then NARSA, then Extra, then RangersPubs
    clubs = merge_clubs(rangers_clubs + narsa_clubs + extra_clubs + pubs_clubs)
    print(f"Merged unique clubs: {len(clubs)}")

    by_country: dict[str, int] = {}
    for c in clubs:
        by_country[c["country"]] = by_country.get(c["country"], 0) + 1
    for k, v in sorted(by_country.items(), key=lambda kv: (-kv[1], kv[0])):
        print(f"  {k}: {v}")

    if dry_run:
        return

    geocode_all(clubs)
    attach_phones(clubs)

    # Sort nicely by country, town, name
    clubs.sort(key=lambda c: (c["country"].lower(), c["town"].lower(), c["name"].lower()))
    geocoded = sum(1 for c in clubs if c.get("lat") is not None and c.get("lng") is not None)
    missing = [c for c in clubs if c.get("lat") is None]
    print(f"Geocoded: {geocoded}/{len(clubs)} (missing: {len(missing)})")
    for mc in missing[:15]:
        print(f"  MISSING: {mc['name']} | town={mc['town']!r} | country={mc['country']!r}")

    # Clean output objects
    out_clubs = []
    for c in clubs:
        out_clubs.append({
            "name": c["name"],
            "town": c["town"],
            "country": c["country"],
            "region": c.get("region", ""),
            "association": c.get("association", ""),
            "established": c.get("established", ""),
            "meeting_place": c.get("meeting_place", ""),
            "website": c.get("website", ""),
            "phone": c.get("phone", ""),
            "phone_e164": c.get("phone_e164", ""),
            "phone_label": c.get("phone_label", ""),
            "lat": c.get("lat"),
            "lng": c.get("lng"),
            "precision": c.get("precision", ""),
            "location_note": c.get("location_note", ""),
            "source_url": c.get("source_url", ""),
        })

    fetched_ts = datetime.datetime.now(ZoneInfo("Europe/London")).strftime("%d %b %Y %H:%M %Z")
    payload = {
        "fetched": fetched_ts,
        "total": len(out_clubs),
        "geocoded": geocoded,
        "with_phone": sum(1 for x in out_clubs if x.get("phone_e164")),
        "sources": [
            {"name": "Rangers FC Official Directory", "url": RANGERS_URL},
            {"name": "NARSA (North American Rangers Supporters Association)", "url": "https://narsa.ca/club-directory/"},
            {"name": "RangersPubs.com Supporters Clubs", "url": RANGERSPUBS_URL},
        ],
        "clubs": out_clubs,
    }
    (D / "clubs.json").write_text(json.dumps(payload, indent=1, ensure_ascii=False) + "\n")

    with open(D / "clubs.csv", "w", newline="", encoding="utf-8") as f:
        cols = ["name", "town", "country", "region", "association", "established", "meeting_place", "website", "phone", "phone_e164", "phone_label", "lat", "lng", "precision", "location_note", "source_url"]
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for row in out_clubs:
            w.writerow(row)

    print(f"Wrote clubs.json ({len(out_clubs)} clubs) and clubs.csv")

    if not no_build:
        subprocess.run([sys.executable, str(D / "build.py")], check=True)
    if "--publish" in sys.argv:
        subprocess.run(["git", "-C", str(D), "add", "-A"], check=True)
        if subprocess.run(["git", "-C", str(D), "diff", "--cached", "--quiet"]).returncode:
            subprocess.run(["git", "-C", str(D), "commit", "-qm", "Supporters clubs update"], check=True)
            subprocess.run(["git", "-C", str(D), "push", "-q"], check=True)


if __name__ == "__main__":
    main()
