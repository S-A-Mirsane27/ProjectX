import asyncio, hashlib, re
from urllib.parse import urljoin, urlparse
import httpx
from bs4 import BeautifulSoup

HEADERS={"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0 Safari/537.36","Accept-Language":"fa-IR,fa;q=0.9,en;q=0.8"}
DIGITS=str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩","01234567890123456789")
def parse_age(text):
    t=text.translate(DIGITS)
    if any(x in t for x in ("دقیقه پیش","ساعت پیش","امروز","لحظاتی پیش")): return 0
    if "دیروز" in t:return 1
    m=re.search(r"(\d+)\s*روز\s*پیش",t)
    if m:return int(m.group(1))
    m=re.search(r"(\d+)\s*هفته\s*پیش",t)
    if m:return int(m.group(1))*7
    return None
async def scrape(source, listing_url, domain, id_pattern, limit=250, max_days=21, max_pages=5):
    out=[]; seen=set(); errors=[]
    try:
        async with httpx.AsyncClient(headers=HEADERS,timeout=25,follow_redirects=True) as client:
            for page in range(1,max_pages+1):
                url=listing_url if page==1 else f"{listing_url}{'&' if '?' in listing_url else '?'}page={page}"
                resp=await client.get(url)
                if resp.status_code!=200:
                    errors.append(f"HTTP {resp.status_code} در صفحه {page}"); break
                soup=BeautifulSoup(resp.text,"html.parser"); page_count=0
                for a in soup.find_all("a",href=True):
                    href=urljoin(url,a["href"]); parsed=urlparse(href)
                    if parsed.netloc.lower().removeprefix("www.")!=domain: continue
                    if not re.search(id_pattern,parsed.path,re.I): continue
                    href=parsed._replace(query="",fragment="").geturl()
                    if href in seen:continue
                    title=a.get_text(" ",strip=True)
                    if len(title)<8: continue
                    seen.add(href)
                    card=a.find_parent(["article","li"])
                    if not card:
                        parent=a.parent
                        for _ in range(4):
                            if parent is None:break
                            txt=parent.get_text(" ",strip=True)
                            if len(txt)>len(title)+25 and len(txt)<2500: card=parent;break
                            parent=parent.parent
                    text=card.get_text(" ",strip=True) if card else title
                    age=parse_age(text)
                    if age is not None and age>max_days:continue
                    pm=re.search(r"([\d,،۰-۹]+)\s*پیشنهاد",text)
                    proposals=int(pm.group(1).translate(DIGITS).replace(",","").replace("،","")) if pm else None
                    bm=re.search(r"(?:حداکثر\s*بودجه|بودجه)\s*[:：]?\s*([\d,،۰-۹]+\s*(?:تومان|ریال))",text)
                    budget=bm.group(1) if bm else "نامشخص"
                    skills=[]
                    if card:
                        skill_nodes=card.select('a[href*="skill"], [class*="skill"] a, [class*="tag"]')
                        for tag in skill_nodes:
                            skill=tag.get_text(" ",strip=True)
                            if skill and skill!=title and 2<=len(skill)<=30 and not re.search(r"تومان|پیشنهاد|روز پیش",skill):
                                if skill not in skills:skills.append(skill)
                    ident=re.search(id_pattern,parsed.path,re.I)
                    project_id=ident.group(0) if ident else href
                    raw=f"{source}|{project_id}"; stable=hashlib.sha256(raw.encode()).hexdigest()
                    out.append({"source":source,"source_project_id":project_id,"title":title,"description":text[:600],"url":href,"skills":skills[:10],"budget":budget,"proposal_count":proposals,"age_days":age,"content_hash":stable})
                    page_count+=1
                    if len(out)>=limit:return out,""
                if page_count==0:break
                await asyncio.sleep(1.3)
        if not out:return [],"هیچ فرصت قابل استخراجی پیدا نشد؛ ممکن است سایت نیازمند JavaScript باشد یا ساختار صفحه تغییر کرده باشد."
        return out,"; ".join(errors)
    except Exception as exc:return [],f"خطای اتصال/استخراج: {type(exc).__name__}: {exc}"
