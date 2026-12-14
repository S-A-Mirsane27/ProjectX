import asyncio
import hashlib
import re
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0 Safari/537.36",
    "Accept-Language": "fa-IR,fa;q=0.9,en;q=0.8",
}
DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def parse_int_value(value):
    if value is None:
        return None
    translated = str(value).translate(DIGITS)
    digits = re.sub(r"[^0-9]", "", translated)
    return int(digits) if digits else None


def parse_age(text):
    t = str(text).translate(DIGITS)
    if any(x in t for x in ("دقیقه پیش", "ساعت پیش", "امروز", "لحظاتی پیش")):
        return 0
    if "دیروز" in t:
        return 1
    m = re.search(r"(\d+)\s*روز\s*پیش", t)
    if m:
        return int(m.group(1))
    m = re.search(r"(\d+)\s*هفته\s*پیش", t)
    if m:
        return int(m.group(1)) * 7
    m = re.search(r"(\d+)\s*ماه\s*پیش", t)
    if m:
        return int(m.group(1)) * 30
    return None


def clean_title(value):
    text = BeautifulSoup(str(value or ""), "html.parser").get_text(" ", strip=True)
    text = re.sub(r"\s+", " ", text).strip(" |—-:،")
    # Remove common page/response artifacts from titles.
    text = re.sub(r"\b(?:not found|page not found|404)\b", "", text, flags=re.I)
    text = re.sub(r"\s+", " ", text).strip(" |—-:،")
    return text



def extract_title(anchor):
    # Prefer semantic title elements; some sites put the entire card inside the link.
    for selector in ("h1", "h2", "h3", "h4", "[class*=title]", "[class*=name]"):
        node = anchor.select_one(selector)
        if node:
            candidate = clean_title(node.get_text(" ", strip=True))
            if 8 <= len(candidate) <= 180 and not re.search(r"not found|page not found|404", candidate, re.I):
                return candidate
    return clean_title(anchor.get_text(" ", strip=True))


def find_card(anchor, title):
    for parent in anchor.find_parents(["article", "li"]):
        text = parent.get_text(" ", strip=True)
        if len(text) > len(title) + 15 and len(text) <= 2500:
            return parent
    parent = anchor.parent
    for _ in range(4):
        if parent is None:
            break
        text = parent.get_text(" ", strip=True)
        if len(text) > len(title) + 25 and len(text) <= 1800:
            return parent
        parent = parent.parent
    return None


async def scrape(source, listing_url, domain, id_pattern, limit=250, max_days=21, max_pages=5):
    out, seen, errors = [], set(), []
    try:
        async with httpx.AsyncClient(headers=HEADERS, timeout=25, follow_redirects=True) as client:
            for page in range(1, max_pages + 1):
                url = listing_url if page == 1 else f"{listing_url}{'&' if '?' in listing_url else '?'}page={page}"
                resp = await client.get(url)
                if resp.status_code != 200:
                    errors.append(f"HTTP {resp.status_code} در صفحه {page}")
                    break
                soup = BeautifulSoup(resp.text, "html.parser")
                page_count = 0
                for a in soup.find_all("a", href=True):
                    href = urljoin(url, a["href"])
                    parsed = urlparse(href)
                    if parsed.netloc.lower().removeprefix("www.") != domain:
                        continue
                    if not re.search(id_pattern, parsed.path, re.I):
                        continue
                    href = parsed._replace(query="", fragment="").geturl()
                    if href in seen:
                        continue
                    title = extract_title(a)
                    # Avoid labels, navigation links and error-page artifacts.
                    if len(title) < 8 or len(title) > 180 or re.search(r"not found|page not found|404", title, re.I):
                        continue
                    seen.add(href)
                    card = find_card(a, title)
                    card_text = clean_title(card.get_text(" ", strip=True)) if card else title
                    age = parse_age(card_text)
                    if age is not None and age > max_days:
                        continue
                    pm = re.search(r"([\d,،۰-۹٠-٩]+)\s*پیشنهاد", card_text)
                    proposals = parse_int_value(pm.group(1)) if pm else None
                    bm = re.search(r"(?:حداکثر\s*بودجه|بودجه)\s*[:：]?\s*([\d,،۰-۹٠-٩]+\s*(?:تومان|ریال))", card_text)
                    budget = bm.group(1) if bm else "نامشخص"
                    skills = []
                    if card:
                        skill_nodes = card.select('a[href*="skill"], [class*="skill"] a, [class*="tag"]')
                        for tag in skill_nodes:
                            skill = clean_title(tag.get_text(" ", strip=True))
                            if skill and skill != title and 2 <= len(skill) <= 30 and not re.search(r"تومان|پیشنهاد|روز پیش|not found", skill, re.I):
                                if skill not in skills:
                                    skills.append(skill)
                    ident = re.search(id_pattern, parsed.path, re.I)
                    project_id = ident.group(0) if ident else href
                    stable = hashlib.sha256(f"{source}|{project_id}".encode("utf-8")).hexdigest()
                    published_match = re.search(r"(لحظاتی پیش|[\d۰-۹]+\s*(?:ثانیه|دقیقه|ساعت|روز|هفته|ماه)\s*پیش|امروز|دیروز)", card_text)
                    published_text = published_match.group(0) if published_match else ""
                    source_fields = {
                        "title": title, "budget_text": budget, "proposal_count": proposals,
                        "published_text": published_text, "skills": skills[:10], "age_days": age,
                    }
                    out.append({
                        "source": source, "source_project_id": project_id, "title": title,
                        "description": card_text[:600], "url": href, "skills": skills[:10],
                        "budget": budget, "proposal_count": proposals, "age_days": age,
                        "published_text": published_text, "source_fields": source_fields,
                        "raw_data": {"listing_card_text": card_text[:2500], "listing_url": url, "parser": "generic_public_v3"},
                        "content_hash": stable,
                    })
                    page_count += 1
                    if len(out) >= limit:
                        return out, ""
                if page_count == 0:
                    break
                await asyncio.sleep(1.3)
        if not out:
            return [], "هیچ فرصت قابل استخراجی پیدا نشد؛ ممکن است سایت نیازمند JavaScript باشد یا ساختار صفحه تغییر کرده باشد."
        return out, "; ".join(errors)
    except Exception as exc:
        return [], f"خطای اتصال/استخراج: {type(exc).__name__}: {exc}"
