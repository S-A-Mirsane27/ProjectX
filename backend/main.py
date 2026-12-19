import hashlib, json, os, re, secrets
from functools import lru_cache
from pathlib import Path
from dotenv import load_dotenv
load_dotenv(Path(__file__).resolve().parents[1] / ".env")
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse
import httpx
from fastapi import FastAPI, HTTPException, Depends, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, EmailStr, Field
import database
import categories
import rate_limit
import security
import search_parser
import skill_extraction
from connectors import connector_ponisha, connector_karlancer, connector_parscoders
import io
from PIL import Image
app = FastAPI(title="ProjectX - Freelance Opportunity Radar", version="2.0.0")
from fastapi.staticfiles import StaticFiles
# سرو فایل‌های استاتیک (آواتارها)
# مسیر بر پایه‌ی محل فایل پروژه محاسبه می‌شود (نه current working directory)
# تا در fresh clone و در هر CWD هم به‌درستی کار کند.
def ensure_avatar_dir(directory) -> Path:
    """پوشه آواتار را در صورت نبود می‌سازد و همان مسیر را برمی‌گرداند.

    StaticFiles بدون پوشه موجود بالا نمی‌آید؛ بنابراین این تابع قبل از mount
    اجرا می‌شود تا راه‌اندازی Backend در clone تازه هم موفق باشد.
    """
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    return directory
_static_dir = Path(__file__).resolve().parent.parent / "public"
AVATAR_DIR = ensure_avatar_dir(_static_dir / "avatars")
app.mount("/avatars", StaticFiles(directory=AVATAR_DIR), name="avatars")
allowed_origins = [x.strip() for x in os.getenv("PROJECTX_ALLOWED_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",") if x.strip()]
# Register the origin guard before CORS so the CORS middleware stays outermost
# and still decorates guard rejections with the proper headers.
app.add_middleware(security.OriginGuardMiddleware)
app.add_middleware(CORSMiddleware, allow_origins=allowed_origins, allow_credentials=True, allow_methods=["GET","POST","PATCH","DELETE"], allow_headers=["Content-Type"])
@app.on_event("startup")
def startup(): database.init_db()
class RegisterInput(BaseModel):
    email: EmailStr
    name: str = Field(min_length=2, max_length=80)
    password: str = Field(min_length=10, max_length=128)
    specialty: str = Field(default="برنامه‌نویس وب", max_length=100)
class LoginInput(BaseModel): email: EmailStr; password: str
class GoogleAuthInput(BaseModel): credential: str
class PasswordSetInput(BaseModel):
    password: str = Field(min_length=10, max_length=128)
    current_password: str | None = Field(default=None, max_length=128)
    google_credential: str | None = Field(default=None, max_length=8192)
class ProfileUpdateInput(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    specialty: str = Field(default="برنامه‌نویس وب", max_length=100)
    skills: str = Field(max_length=2000)
    keywords: str = Field(max_length=2000)
class StateUpdate(BaseModel): user_state: str
class SearchParseInput(BaseModel):
    # سقف نهایی در search_parser هم بررسی می‌شود؛ این‌جا فقط از ورودی‌های
    # بسیار بزرگ جلوگیری می‌کند.
    query: str = Field(min_length=1, max_length=2000)
def pw_hash(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 310000)
    return f"pbkdf2_sha256$310000${salt.hex()}${digest.hex()}"
def verify_password(password: str, stored: str) -> bool:
    try:
        _, rounds, salt, digest = stored.split("$")
        actual = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(rounds)).hex()
        return secrets.compare_digest(actual, digest)
    except Exception: return False
def token_hash(token: str) -> str: return hashlib.sha256(token.encode()).hexdigest()
def utc_now_iso() -> str: return datetime.now(timezone.utc).isoformat()
def prune_expired_sessions(conn) -> int:
    # expires_at is written by issue_session with the same UTC ISO-8601 format,
    # so this comparison is consistent and never removes a still-valid session.
    return conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (utc_now_iso(),)).rowcount
def issue_session(conn, user_id: int) -> str:
    prune_expired_sessions(conn)
    token = secrets.token_urlsafe(40)
    expires = (datetime.now(timezone.utc) + timedelta(days=14)).isoformat()
    conn.execute("INSERT INTO sessions(token_hash,user_id,expires_at) VALUES(?,?,?)", (token_hash(token), user_id, expires))
    return token
def session_expires_at(conn, token: str) -> str:
    # Cookie Max-Age must match the stored session lifetime, never extend it.
    row = conn.execute("SELECT expires_at FROM sessions WHERE token_hash=?", (token_hash(token),)).fetchone()
    return row["expires_at"] if row else ""
def user_public(row):
    return {"id":row["id"],"email":row["email"],"name":row["name"],"role":row["specialty"],"specialty":row["specialty"],"avatar_url":row["avatar_url"],"skills":row["skills"],"keywords":row["keywords"],"account_role":row["account_role"],"has_password":bool(row["password_hash"]),"created_at":row["created_at"]}
def auth_user(request: Request):
    token = security.request_token(request)
    if not token: raise HTTPException(401,"برای ادامه وارد حساب کاربری شو.")
    security.log_auth_source()
    conn=database.get_connection()
    row=conn.execute("SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=? AND s.expires_at>?",(token_hash(token),utc_now_iso())).fetchone()
    conn.close()
    if not row: raise HTTPException(401,"نشست منقضی یا نامعتبر است؛ دوباره وارد شو.")
    return dict(row)
def admin_user(user=Depends(auth_user)):
    if user.get("account_role") != "admin": raise HTTPException(403,"دسترسی مدیر لازم است.")
    return user
def _norm_text(value):
    text = str(value or "").casefold().strip()
    text = text.replace("‌", " ").replace("ـ", "")
    text = re.sub(r"\s+", " ", text)
    return text
_SKILL_ALIASES = {
    "js": ("javascript", "js"),
    "javascript": ("javascript", "js"),
    "react.js": ("react", "react.js"),
    "reactjs": ("react", "reactjs"),
    "py": ("python", "py"),
    "fast api": ("fastapi", "fast api"),
    "node": ("node.js", "node"),
    "nodejs": ("node.js", "nodejs"),
    "wordpress": ("wordpress", "وردپرس"),
    "وردپرس": ("wordpress", "وردپرس"),
}
def _contains_term(text, term):
    term = _norm_text(term)
    if not term:
        return False
    # English tokens are bounded to avoid false matches such as "js" inside unrelated words.
    if re.search(r"[a-z0-9]", term):
        escaped = re.escape(term).replace(r"\ ", r"\s+")
        return bool(re.search(r"(?<![a-z0-9])" + escaped + r"(?![a-z0-9])", text))
    return term in text
def _search_terms(text):
    """عبارت آزاد را به ترم‌های نرمال تبدیل می‌کند (منطق AND قابل پیش‌بینی).
    اگر کل عبارت یک نام/alias مهارت باشد (مثل «ری‌اکت»)، به‌جای تقسیم حرف‌به‌حرف
    با واژگان مهارت تطبیق داده می‌شود تا شکل فارسی/انگلیسی و نیم‌فاصله هر دو
    پیدا شوند و React با React Native یا Java با JavaScript قاطی نشود.
    """
    normalized = categories.normalize(text)
    canonical = search_parser.canonical_skill(normalized)
    if canonical:
        return [("skill", canonical)]
    return [
        ("word", token)
        for token in re.split(r"[\s,;:.!?()\[\]{}\"'`«»]+", normalized)
        if len(token) >= 2
    ]
def _search_term_matches(text, term, detected=None):
    kind, value = term
    if kind == "skill":
        return search_parser.text_has_skill(text, value, detected)
    return _contains_term(text, value)
def _skill_forms(skill):
    normalized = _norm_text(skill)
    return _SKILL_ALIASES.get(normalized, (normalized,))
EVIDENCE_STRENGTH = {"tag": 1.0, "title": 0.9, "description": 0.55, "category": 0.3}
RELATED_FACTOR = 0.6
EVIDENCE_LABELS = {
    "tag": "تگ رسمی منبع", "title": "عنوان پروژه", "description": "توضیحات پروژه",
    "category": "هم‌دسته‌بودن با مهارت",
}
@lru_cache(maxsize=2048)
def _normalized_forms(normalized_skill):
    forms = search_parser.skill_forms(normalized_skill) or _SKILL_ALIASES.get(normalized_skill, (normalized_skill,))
    return tuple(categories.normalize(form) for form in forms if form)
def _make_ctx(title, description, tags, meta_json="[]"):
    """متن‌های نرمال‌شده‌ی یک فرصت برای سنجش شاهد مهارت (بدون SQL)."""
    try:
        meta = json.loads(meta_json or "[]")
    except (TypeError, ValueError):
        meta = []
    tag_list = [categories.normalize(tag) for tag in tags if tag]
    return {
        "tags": tag_list,
        "tags_text": " ، ".join(tag_list),
        "meta_tags": {m.get("name") for m in meta if isinstance(m, dict) and m.get("source") == "tag"},
        "title": categories.normalize(title or ""),
        "desc": categories.normalize((description or "")[:700]),
        "title_det": None, "desc_det": None, "tags_det": None,
        "title_skills": None, "desc_skills": None, "tags_skills": None,
    }
def _ctx_tag_skills(ctx):
    """مهارت‌های متعارفِ موجود در متن تگ‌های رسمی (تگ، شاهد صریح است؛ بدون فیلتر ابهام)."""
    if ctx["tags_skills"] is None:
        ctx["tags_skills"] = {canonical for _, _, canonical in _ctx_detected(ctx, "tags")}
    return ctx["tags_skills"]
def _ctx_skills(ctx, field):
    """مهارت‌های متعارفِ ذکرشده‌ی مثبت و غیرمبهم در عنوان/توضیحات (یک‌بار محاسبه)."""
    key = f"{field}_skills"
    if ctx[key] is None:
        ctx[key] = skill_extraction.free_text_skills(ctx[field])
    return ctx[key]
def _ctx_detected(ctx, field):
    key = f"{field}_det"
    if ctx[key] is None:
        ctx[key] = search_parser.detect_skills(ctx["tags_text" if field == "tags" else field])
    return ctx[key]
def _skill_level(ctx, skill, exact=False):
    """قوی‌ترین شاهد *مثبت* یک مهارت: tag | title | description | None.
    - tag: برابری با تگ رسمی منبع (یا مهارت استاندارد برگرفته از تگ).
    - exact فقط شاهد tag را می‌پذیرد.
    - ذکر منفی («بدون X») شاهد نیست و نبود اطلاعات هم شاهد منفی نیست.
    """
    normalized = _norm_text(skill)
    forms = _normalized_forms(normalized)
    if not forms:
        return None
    canonical = search_parser.canonical_skill(normalized)
    if any(tag in forms for tag in ctx["tags"]) or (canonical and canonical in ctx["meta_tags"]):
        return "tag"
    if exact:
        return None
    if canonical and ctx["tags_text"] and canonical in _ctx_tag_skills(ctx):
        return "tag"
    if not canonical and ctx["tags_text"] and search_parser.text_has_skill_positive(ctx["tags_text"], normalized, _ctx_detected(ctx, "tags")):
        return "tag"
    if canonical:
        # مهارت‌های واژگان استاندارد: ذکر مثبت و غیرمبهم (نه «نود درصد»، نه «بدون X»).
        if ctx["title"] and canonical in _ctx_skills(ctx, "title"):
            return "title"
        if ctx["desc"] and canonical in _ctx_skills(ctx, "desc"):
            return "description"
        return None
    if ctx["title"] and search_parser.text_has_skill_positive(ctx["title"], normalized, _ctx_detected(ctx, "title")):
        return "title"
    if ctx["desc"] and search_parser.text_has_skill_positive(ctx["desc"], normalized, _ctx_detected(ctx, "desc")):
        return "description"
    return None
def _skill_filter_evidence(ctx, skill, exact=False, category="", allow_category=True):
    """بهترین شاهد یک فیلتر مهارت با احتساب خانواده‌ی کنترل‌شده؛ None اگر شاهدی نیست.
    - exact_skills فقط برابری تگ را می‌سنجد و توسعه‌ی معنایی را دور می‌زند.
    - در حالت عادی مهارت پایه، فریم‌ورک‌های همان خانواده را هم می‌گیرد (Python → Django)
      ولی با ضریب ``RELATED_FACTOR`` تا شاهد ضعیف‌تر از مهارت اصلی امتیاز کامل نگیرد.
    - برای مهارت‌های حوزه‌ای (مثل طراحی گرافیک) دسته‌بندی محاسبه‌شده شاهد اضافی
      (ضعیف) است؛ برای NOT استفاده نمی‌شود تا «بدون فتوشاپ» همه‌ی طراحی‌ها را حذف نکند.
    """
    candidates = (skill,) if exact else search_parser.related_skills(skill)
    best = None
    for index, candidate in enumerate(candidates):
        level = _skill_level(ctx, candidate, exact)
        if not level:
            continue
        related = index > 0
        strength = EVIDENCE_STRENGTH[level] * (RELATED_FACTOR if related else 1.0)
        if best is None or strength > best["strength"]:
            best = {"level": level, "strength": strength, "via": candidate, "related": related}
    if best is None and not exact and allow_category:
        canonical = search_parser.canonical_skill(skill)
        if canonical and category and category in categories.skill_categories(canonical):
            best = {"level": "category", "strength": EVIDENCE_STRENGTH["category"], "via": canonical, "related": False}
    return best
def _skill_reason(skill, evidence):
    if evidence["related"]:
        label = f"فناوری مرتبط: {evidence['via']} (از خانواده‌ی {skill})"
    else:
        label = f"مهارت اصلی: {skill}"
    return {
        "type": "skill", "label": label,
        "details": EVIDENCE_LABELS[evidence["level"]],
        "strength": round(evidence["strength"] * 100),
    }
def _dedupe_text_key(item):
    """کلید متنی یکسان‌سازی آگهی تکراری میان منابع مختلف (عنوان + توضیح)."""
    title = re.sub(r"\s+", " ", categories.normalize(item.get("title") or "")).strip()
    desc = re.sub(r"\s+", " ", categories.normalize(item.get("description") or "")).strip()[:240]
    if title and desc:
        return (title, desc)
    return None
def _dedupe_url_key(item):
    """کلید یکسان‌سازی بر اساس URL (بدون میزبان www و اسلش انتهایی)."""
    url = str(item.get("url") or "").strip()
    if not url:
        return None
    parsed = urlparse(url)
    host = parsed.netloc.lower().removeprefix("www.")
    path = parsed.path.rstrip("/")
    return host + path
def _result_richness(item):
    return (
        1 if item.get("budget_value") is not None else 0,
        len(item.get("skills") or []),
        1 if item.get("proposal_count") is not None else 0,
        1 if item.get("age_days") is not None else 0,
        item.get("score") or 0,
        item.get("id") or 0,
    )
def _dedupe_results(results):
    """تکراری‌های واقعی را حذف می‌کند و آگهی‌های مستقل را نگه می‌دارد.
    - URL یکسان همیشه تکراری است.
    - عنوان و توضیح یکسان از «دو منبع مختلف» یک پروژه‌ی تجمیعی است و فقط
      غنی‌ترین ردیف نگه داشته می‌شود.
    - دو آگهی مستقل با URL متفاوت از یک منبع (مثلاً پروژه‌های جدا با عنوان
      کوتاه یکسان) حذف نمی‌شوند.
    """
    unique = []
    seen_urls = set()
    for item in results:
        url_key = _dedupe_url_key(item)
        if url_key:
            if url_key in seen_urls:
                continue
            seen_urls.add(url_key)
        unique.append(item)
    groups = {}
    for item in unique:
        text_key = _dedupe_text_key(item)
        if text_key:
            groups.setdefault(text_key, []).append(item)
    dropped = set()
    for items in groups.values():
        sources = {item.get("source") for item in items}
        if len(sources) <= 1:
            continue
        best = max(items, key=_result_richness)
        for item in items:
            if item is not best:
                dropped.add(id(item))
    return [item for item in unique if id(item) not in dropped]
SCORE_WEIGHTS = {"fit": 0.70, "freshness": 0.12, "competition": 0.10, "budget": 0.08}
FIT_PARTS = {"skills": 55, "keywords": 25, "role": 20}
def _tier(value, steps):
    """steps: [(upper_bound_exclusive, score), ...] + پایان با امتیاز بیشینه."""
    for bound, score in steps:
        if value < bound:
            return score
    return steps[-1][1]
def _freshness_component(age):
    if age is None:
        return None, "زمان انتشار مشخص نبود؛ در امتیاز لحاظ نشد."
    for limit, value in ((1, 100), (3, 90), (7, 75), (14, 50), (21, 25)):
        if age <= limit:
            return value, f"{age} روز"
    return 0, f"{age} روز"
def _competition_component(proposals):
    if proposals is None:
        return None, "تعداد پیشنهاد مشخص نبود؛ در امتیاز لحاظ نشد."
    if proposals <= 5:
        return 100, f"{proposals} پیشنهاد؛ رقابت کم"
    if proposals <= 10:
        return 80, f"{proposals} پیشنهاد؛ رقابت نسبتاً کم"
    if proposals <= 20:
        return 60, f"{proposals} پیشنهاد؛ رقابت متوسط"
    if proposals <= 40:
        return 35, f"{proposals} پیشنهاد؛ رقابت بالا"
    return 15, f"{proposals} پیشنهاد؛ رقابت بسیار بالا"
def _budget_component(value):
    if value is None:
        return None, "بودجه نامشخص؛ در امتیاز لحاظ نشد."
    if value < 300_000:
        return 25, f"{value:,} تومان؛ بودجه پایین"
    if value < 1_000_000:
        return 45, f"{value:,} تومان"
    if value < 3_000_000:
        return 65, f"{value:,} تومان"
    if value < 8_000_000:
        return 85, f"{value:,} تومان"
    return 100, f"{value:,} تومان؛ بودجه بالا"
def score_opportunity(item, skills, keywords, specialty=""):
    """امتیاز اولویت ۰ تا ۱۰۰؛ شفاف، قابل توضیح و بدون وابستگی به سرویس بیرونی.
    تناسب (fit، وزن ۷۰٪) = مهارت‌ها (حداکثر ۵۵) + کلیدواژه‌ها (۲۵) + تخصص/عنوان (۲۰):
    - مهارت پروفایل با شاهد تگ رسمی ۱٫۰، عنوان ۰٫۹، توضیحات ۰٫۵۵ امتیاز می‌گیرد و
      فناوری هم‌خانواده (مثلاً Django برای Python) فقط ۶۰٪ همان مقدار.
    - کلیدواژه‌ی موجود در عنوان کامل و فقط در توضیحات نصف امتیاز دارد.
    زمینه (۳۰٪) = تازگی ۱۲٪ + رقابت ۱۰٪ + بودجه ۸٪. مؤلفه‌ای که داده‌اش ناموجود است
    نه امتیاز مثبت می‌گیرد نه منفی: از میانگین حذف می‌شود. برای اینکه پروژه‌ی ناقص
    بی‌دلیل بالاتر از پروژه‌ی کامل نیاید، نتیجه در ضریب اطمینان ۰٫۹ تا ۱٫۰
    (متناسب با کامل بودن داده‌ی زمینه) ضرب می‌شود و دلیلش نمایش داده می‌شود.
    """
    title = _norm_text(item.get("title"))
    description = _norm_text(item.get("description"))
    source_skills = [_norm_text(x) for x in (item.get("skills") or []) if _norm_text(x)]
    profile_skills = [_norm_text(x) for x in skills if _norm_text(x)]
    profile_keywords = [_norm_text(x) for x in keywords if _norm_text(x)]
    ctx = _make_ctx(item.get("title"), item.get("description"), item.get("skills") or [], item.get("skills_meta_json") or "[]")
    matched_skills, strengths = [], []
    for skill in profile_skills:
        evidence = _skill_filter_evidence(ctx, skill, False, "", allow_category=False)
        if evidence:
            strengths.append(evidence["strength"])
            matched_skills.append(
                f"{skill} ({EVIDENCE_LABELS[evidence['level']]}" + (f"، مرتبط: {evidence['via']})" if evidence["related"] else ")")
            )
    top = sorted(strengths, reverse=True)[:2]
    skill_component = min(FIT_PARTS["skills"], round(FIT_PARTS["skills"] * sum(top) / max(1, min(2, len(profile_skills)))))
    keyword_hits, keyword_value = [], 0.0
    tags_text = " ".join(source_skills)
    for kw in profile_keywords:
        if _contains_term(title, kw) or _contains_term(tags_text, kw):
            keyword_value += 1.0
            keyword_hits.append(kw)
        elif _contains_term(description, kw):
            keyword_value += 0.5
            keyword_hits.append(kw)
    keyword_component = min(FIT_PARTS["keywords"], round(FIT_PARTS["keywords"] * keyword_value / max(1, min(3, len(profile_keywords)))))
    specialty = _norm_text(specialty)
    role_value = 0.0
    if specialty and specialty not in ("برنامه نویس وب", "برنامه‌نویس وب"):
        terms = [x for x in re.split(r"[,،\s]+", specialty) if len(x) >= 2]
        if any(_contains_term(title, x) for x in terms):
            role_value = 1.0
        elif any(_contains_term(description, x) for x in terms):
            role_value = 0.5
    else:
        web_terms = ("react", "javascript", "python", "fastapi", "wordpress", "وردپرس",
                     "وب", "سایت", "برنامه نویس", "برنامه‌نویس", "فروشگاه")
        if any(_contains_term(title, x) for x in web_terms):
            role_value = 1.0
        elif any(_contains_term(description, x) for x in web_terms):
            role_value = 0.4
    role_component = round(FIT_PARTS["role"] * role_value)
    fit_score = max(0, min(100, skill_component + keyword_component + role_component))
    fresh_score, fresh_detail = _freshness_component(item.get("age_days"))
    comp_score, comp_detail = _competition_component(item.get("proposal_count"))
    budget_value = item.get("budget_value")
    if budget_value is None:
        budget_value = _budget_value(item.get("budget"))
    budget_score, budget_detail = _budget_component(budget_value)
    context = {"freshness": fresh_score, "competition": comp_score, "budget": budget_score}
    known_weight = sum(SCORE_WEIGHTS[name] for name, value in context.items() if value is not None)
    context_total = sum(SCORE_WEIGHTS[name] * value for name, value in context.items() if value is not None)
    raw = (fit_score * SCORE_WEIGHTS["fit"] + context_total) / (SCORE_WEIGHTS["fit"] + known_weight)
    context_weight = 1 - SCORE_WEIGHTS["fit"]
    completeness = known_weight / context_weight
    confidence = round(0.9 + 0.1 * completeness, 3)
    priority_score = max(0, min(100, round(raw * confidence)))
    reasons = [
        {"points": skill_component, "label": "تطابق مهارت‌ها (تناسب)", "details": "، ".join(matched_skills) or "مهارتی از پروفایل تطبیق نیافت"},
        {"points": keyword_component, "label": "تطابق کلیدواژه‌ها (تناسب)", "details": ", ".join(keyword_hits) or "کلیدواژه‌ای تطبیق نیافت"},
        {"points": role_component, "label": "تناسب تخصص/عنوان", "details": specialty or "برنامه‌نویسی وب"},
        {"points": fresh_score or 0, "label": "تازگی (اولویت)", "details": fresh_detail},
        {"points": comp_score or 0, "label": "رقابت (اولویت)", "details": comp_detail},
        {"points": budget_score or 0, "label": "بودجه (اولویت)", "details": budget_detail},
    ]
    missing = [label for label, value in (("زمان انتشار", fresh_score), ("تعداد پیشنهاد", comp_score), ("بودجه", budget_score)) if value is None]
    if missing:
        reasons.append({
            "points": 0, "label": "اطلاعات ناقص",
            "details": f"{'، '.join(missing)} در منبع مشخص نبود و در امتیاز لحاظ نشد؛ ضریب اطمینان {confidence}",
        })
    components = {
        "fit_score": fit_score, "skill_score": skill_component,
        "keyword_score": keyword_component, "role_score": role_component,
        "freshness_score": fresh_score, "competition_score": comp_score, "budget_score": budget_score,
        "priority_score": priority_score, "confidence": confidence,
        "missing": missing,
        "weights": {"fit": 70, "freshness": 12, "competition": 10, "budget": 8},
    }
    return priority_score, reasons, components
@app.get("/api/health")
def health():
    try:
        c=database.get_connection(); c.execute("SELECT 1").fetchone(); c.close(); db="connected"
    except Exception: db="error"
    return {"status":"ok" if db=="connected" else "degraded","project":"ProjectX","database":db,"sources":["ponisha","karlancer","parscoders"]}
@app.post("/api/auth/register")
def register(p:RegisterInput, request: Request, response: Response):
    if rate_limit.ENABLED:
        key = rate_limit.ip_key("register", rate_limit.client_ip(request))
        wait = rate_limit.register_limiter.retry_after(key)
        if wait:
            raise rate_limit.limit_error(wait)
        rate_limit.register_limiter.hit(key)
    email=p.email.lower().strip(); conn=database.get_connection()
    if conn.execute("SELECT 1 FROM users WHERE email=?",(email,)).fetchone(): conn.close(); raise HTTPException(409,"این ایمیل قبلاً ثبت شده است.")
    cur=conn.execute("INSERT INTO users(email,name,specialty,password_hash) VALUES(?,?,?,?)",(email,p.name.strip(),p.specialty.strip(),pw_hash(p.password)))
    uid=cur.lastrowid
    token=issue_session(conn,uid); expires=session_expires_at(conn,token); conn.commit(); row=conn.execute("SELECT * FROM users WHERE id=?",(uid,)).fetchone(); conn.close()
    security.set_session_cookie(response, request, token, expires)
    return {"user":user_public(row)}
@app.post("/api/auth/login")
def login(p:LoginInput, request: Request, response: Response):
    limiter = rate_limit.login_limiter
    ip_key = rate_limit.ip_key("login", rate_limit.client_ip(request))
    acct_key = rate_limit.account_key(p.email)
    if rate_limit.ENABLED:
        wait = limiter.retry_after(ip_key)
        if wait:
            raise rate_limit.limit_error(wait)
    conn=database.get_connection(); row=conn.execute("SELECT * FROM users WHERE lower(email)=?",(p.email.lower(),)).fetchone()
    if not row or not row["password_hash"] or not verify_password(p.password,row["password_hash"]):
        conn.close()
        if rate_limit.ENABLED:
            limiter.hit(ip_key); limiter.hit(acct_key)
            wait = max(limiter.retry_after(ip_key), limiter.retry_after(acct_key))
            if wait:
                raise rate_limit.limit_error(wait)
        raise HTTPException(401,"ایمیل یا رمز عبور اشتباه است.")
    if rate_limit.ENABLED:
        limiter.reset(acct_key)
    token=issue_session(conn,row["id"]); expires=session_expires_at(conn,token); conn.execute("UPDATE users SET last_login_at=CURRENT_TIMESTAMP WHERE id=?",(row["id"],)); conn.commit(); row=conn.execute("SELECT * FROM users WHERE id=?",(row["id"],)).fetchone(); conn.close()
    security.set_session_cookie(response, request, token, expires)
    return {"user":user_public(row)}
async def verify_google_credential(credential: str) -> dict:
    """Validate a Google ID token exactly as the login endpoint always has."""
    client_id=os.getenv("GOOGLE_CLIENT_ID","").strip()
    if not client_id: raise HTTPException(503,"ورود گوگل هنوز در تنظیمات سرور فعال نشده است.")
    async with httpx.AsyncClient(timeout=10) as client: resp=await client.get("https://oauth2.googleapis.com/tokeninfo",params={"id_token":credential})
    if resp.status_code!=200: raise HTTPException(401,"توکن گوگل معتبر نیست.")
    info=resp.json()
    if info.get("aud")!=client_id or info.get("email_verified") not in (True,"true") or info.get("iss") not in ("accounts.google.com","https://accounts.google.com"):
        raise HTTPException(401,"اعتبارسنجی هویت گوگل ناموفق بود.")
    return info
@app.post("/api/auth/google")
async def google_auth(p:GoogleAuthInput, request: Request, response: Response):
    if rate_limit.ENABLED:
        key = rate_limit.ip_key("google", rate_limit.client_ip(request))
        wait = rate_limit.google_limiter.retry_after(key)
        if wait:
            raise rate_limit.limit_error(wait)
        rate_limit.google_limiter.hit(key)
    info=await verify_google_credential(p.credential)
    email=(info.get("email") or "").lower().strip(); sub=info.get("sub")
    if not email or not sub: raise HTTPException(401,"اطلاعات هویت گوگل ناقص است.")
    conn=database.get_connection(); row=conn.execute("SELECT * FROM users WHERE email=? OR google_sub=?",(email,sub)).fetchone()
    if row: conn.execute("UPDATE users SET google_sub=?,avatar_url=? WHERE id=?",(sub,info.get("picture") or row["avatar_url"],row["id"])); uid=row["id"]
    else: uid=conn.execute("INSERT INTO users(email,name,avatar_url,google_sub) VALUES(?,?,?,?)",(email,info.get("name") or email.split("@")[0],info.get("picture") or "",sub)).lastrowid
    token=issue_session(conn,uid); expires=session_expires_at(conn,token); conn.commit(); row=conn.execute("SELECT * FROM users WHERE id=?",(uid,)).fetchone(); conn.close()
    security.set_session_cookie(response, request, token, expires)
    return {"user":user_public(row)}
@app.post("/api/auth/logout")
def logout(request: Request, response: Response):
    # Logout must also work for an invalid/expired cookie, so it never depends
    # on a currently-valid session. It revokes only the session presented by
    # this request and always clears the cookie.
    token = request.cookies.get(security.COOKIE_NAME)
    if token:
        conn=database.get_connection()
        try:
            conn.execute("DELETE FROM sessions WHERE token_hash=?", (token_hash(token),))
            conn.commit()
        finally:
            conn.close()
    security.clear_session_cookie(response, request)
    return {"ok":True}
async def _verify_password_change_identity(p, user) -> bool:
    # A session alone is never enough. Accounts that have a password must present
    # it; Google-only accounts must present a fresh, valid Google credential that
    # belongs to the same Google subject.
    if user["password_hash"]:
        return bool(p.current_password) and verify_password(p.current_password, user["password_hash"])
    if not (user.get("google_sub") and p.google_credential):
        return False
    try:
        info = await verify_google_credential(p.google_credential)
    except HTTPException as exc:
        if exc.status_code == 503: raise
        return False
    return bool(info.get("sub")) and info["sub"] == user["google_sub"]
@app.post("/api/auth/set-password")
async def set_password(p:PasswordSetInput, request: Request, response: Response, user=Depends(auth_user)):
    reauth_key = rate_limit.user_key("pwchange", user["id"])
    src_key = rate_limit.source_user_key("pwchange", rate_limit.client_ip(request), user["id"])
    if rate_limit.ENABLED:
        wait = rate_limit.password_src_limiter.retry_after(src_key)
        if wait: raise rate_limit.limit_error(wait)
        rate_limit.password_src_limiter.hit(src_key)
    if not await _verify_password_change_identity(p, user):
        if rate_limit.ENABLED:
            rate_limit.password_limiter.hit(reauth_key)
            wait = rate_limit.password_limiter.retry_after(reauth_key)
            if wait: raise rate_limit.limit_error(wait)
        raise HTTPException(401,"تأیید هویت برای تغییر رمز انجام نشد.")
    if rate_limit.ENABLED:
        rate_limit.password_limiter.reset(reauth_key)
        rate_limit.password_src_limiter.reset(src_key)
    conn=database.get_connection()
    try:
        conn.execute("UPDATE users SET password_hash=? WHERE id=?",(pw_hash(p.password),user["id"]))
        revoked=conn.execute("DELETE FROM sessions WHERE user_id=?",(user["id"],)).rowcount
        token=issue_session(conn,user["id"])
        expires=session_expires_at(conn,token)
        row=conn.execute("SELECT * FROM users WHERE id=?",(user["id"],)).fetchone()
        conn.commit()
    except Exception:
        conn.rollback(); raise
    finally: conn.close()
    security.set_session_cookie(response, request, token, expires)
    return {"ok":True,"revoked_sessions":revoked,"user":user_public(row)}
@app.post("/api/auth/logout-all")
def logout_all(request: Request, response: Response, user=Depends(auth_user)):
    conn=database.get_connection()
    revoked=conn.execute("DELETE FROM sessions WHERE user_id=?",(user["id"],)).rowcount
    conn.commit(); conn.close()
    security.clear_session_cookie(response, request)
    return {"ok":True,"revoked_sessions":revoked}
@app.get("/api/users/me")
def me(user=Depends(auth_user)): return user_public(user)
@app.patch("/api/users/me")
def update_profile(p:ProfileUpdateInput,user=Depends(auth_user)):
    conn=database.get_connection(); conn.execute("UPDATE users SET name=?,specialty=?,skills=?,keywords=? WHERE id=?",(p.name.strip(),p.specialty.strip(),p.skills,p.keywords,user["id"])); conn.commit(); row=conn.execute("SELECT * FROM users WHERE id=?",(user["id"],)).fetchone(); conn.close(); return user_public(row)
# آپلود تصویر پروفایل — ذخیره در public/avatars با نام یکتا
# (AVATAR_DIR در ابتدای فایل و قبل از mount استاتیک تعریف شده است)
import uuid
from fastapi import UploadFile, File
ALLOWED_AVATAR_TYPES = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}
MAX_AVATAR_SIZE = 5 * 1024 * 1024  # 5MB
# اتصال به StaticFiles برای ارائه فایل‌های آواتار با Content-Type صحیح
# (StaticFiles به‌صورت خودکار Content-Type را از پسوند فایل استخراج می‌کند)
# حداکثر ابعاد تصویر برای جلوگیری از Decompression Bomb
MAX_AVATAR_DIMENSION = 2000
MIN_AVATAR_DIMENSION = 10
# Pillow Decompression Bomb Protection
Image.MAX_IMAGE_PIXELS = MAX_AVATAR_DIMENSION * MAX_AVATAR_DIMENSION * 2  # اجازه کمی بیشتر برای ابعاد نامعتبر
async def _read_file_bounded(file: UploadFile, max_size: int) -> bytes:
    """خواندن فایل در چانک‌های محدود — فوراً وقتی حجم بیش از حد شد، متوقف می‌شود."""
    chunks = []
    total = 0
    try:
        while True:
            chunk = await file.read(64 * 1024)  # 64KB در هر چانک
            if not chunk:
                break
            total += len(chunk)
            if total > max_size:
                # فوراً متوقف شو — حجم بیش از حد
                raise HTTPException(400, "حجم تصویر بیش از ۵ مگابایت است.")
            chunks.append(chunk)
    finally:
        await file.close()
    return b"".join(chunks)
@app.post("/api/users/me/avatar")
async def upload_avatar(file: UploadFile = File(...), user=Depends(auth_user), request: Request = None):
    # Rate Limiting برای جلوگیری از سوءاستفاده
    if rate_limit.ENABLED:
        key = rate_limit.user_key("avatar_upload", user["id"])
        wait = rate_limit.avatar_upload_limiter.retry_after(key)
        if wait:
            raise rate_limit.limit_error(wait)
        rate_limit.avatar_upload_limiter.hit(key)
    # خواندن محتوای فایل با محدودیت حجم (Task 1)
    content = await _read_file_bounded(file, MAX_AVATAR_SIZE)
    # اعتبارسنجی محتوای تصویر با Pillow (بدون اعتماد به Content-Type)
    try:
        img = Image.open(io.BytesIO(content))
        img.verify()  # بررسی اعتبار فایل
        img = Image.open(io.BytesIO(content))  # باز abertura مجدد بعد از verify
        # نام فرمت Pillow برای WebP بزرگ‌نوشته «WEBP» است (نه «WebP»)
        fmt = (img.format or "").upper()
        if fmt not in ("JPEG", "PNG", "WEBP"):
            raise HTTPException(400, "فرمت تصویر مجاز نیست. فقط JPEG، PNG و WebP.")
        # بررسی ابعاد معقول (جلوگیری از Decompression Bomb)
        width, height = img.size
        if width < MIN_AVATAR_DIMENSION or height < MIN_AVATAR_DIMENSION:
            raise HTTPException(400, "ابعاد تصویر بسیار کوچک است.")
        if width > MAX_AVATAR_DIMENSION or height > MAX_AVATAR_DIMENSION:
            raise HTTPException(400, "ابعاد تصویر بیش از حد مجاز است.")
        # Re-encode برای حذف متادیتا و محتوای اضافی
        output = io.BytesIO()
        if fmt == "JPEG":
            img.convert("RGB").save(output, format="JPEG", quality=85, optimize=True)
        elif fmt == "PNG":
            img.save(output, format="PNG", optimize=True)
        elif fmt == "WEBP":
            img.save(output, format="WEBP", quality=85, optimize=True)
        content = output.getvalue()
        if len(content) > MAX_AVATAR_SIZE:
            raise HTTPException(400, "حجم تصویر پس از پردازش بیش از ۵ مگابایت است.")
        ext = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}[fmt]
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(400, "فایل تصویر نامعتبر یا خراب است.")
    # Task 2: نوشتن فایل جدید ابتدا، سپس حذف قدیمی
    # نام فایل جدید تصادفی و امن
    new_filename = f"{user['id']}_{uuid.uuid4().hex[:12]}{ext}"
    new_filepath = AVATAR_DIR / new_filename
    # ذخیره فایل جدید (قبل از حذف قدیمی)
    new_filepath.write_bytes(content)
    # به‌روزرسانی دیتابیس
    avatar_url = f"/avatars/{new_filename}"
    conn = database.get_connection()
    try:
        # دریافت avatar_url قدیمی
        old_row = conn.execute("SELECT avatar_url FROM users WHERE id=?", (user["id"],)).fetchone()
        old_avatar_url = old_row["avatar_url"] if old_row else ""
        # به‌روزرسانی دیتابیس
        conn.execute("UPDATE users SET avatar_url=? WHERE id=?", (avatar_url, user["id"]))
        conn.commit()
        # فقط پس از موفقیت دیتابیس، فایل قدیمی را حذف کن
        if old_avatar_url and old_avatar_url.startswith("/avatars/"):
            old_path = AVATAR_DIR / Path(old_avatar_url).name
            if old_path.exists() and old_path != new_filepath:
                try:
                    old_path.unlink()
                except OSError:
                    pass  # نتوانستیم قدیمی را حذف کنیم — فایل جدید معتبر است
        row = conn.execute("SELECT * FROM users WHERE id=?", (user["id"],)).fetchone()
        return user_public(row)
    except Exception:
        # در صورت خطا، فایل جدید را حذف کن تا فایل یتیم ایجاد نشود
        try:
            new_filepath.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    finally:
        conn.close()
@app.delete("/api/users/me/avatar")
def delete_avatar(user=Depends(auth_user), request: Request = None):
    # Rate Limiting برای جلوگیری از سوءاستفاده
    if rate_limit.ENABLED:
        key = rate_limit.user_key("avatar_delete", user["id"])
        wait = rate_limit.avatar_delete_limiter.retry_after(key)
        if wait:
            raise rate_limit.limit_error(wait)
        rate_limit.avatar_delete_limiter.hit(key)
    conn = database.get_connection()
    # ۱) اعتبارسنجی مالکیت و مسیر فایل موجود ( فقط مسیرهای داخل AVATAR_DIR )
    row = conn.execute("SELECT avatar_url FROM users WHERE id=?", (user["id"],)).fetchone()
    avatar_url = (row["avatar_url"] if row else "") or ""
    filepath = None
    if avatar_url.startswith("/avatars/"):
        base_name = Path(avatar_url).name  # هر بخش مسیر (../ و غیره) حذف می‌شود
        if base_name:
            candidate = (AVATAR_DIR / base_name).resolve()
            try:
                candidate.relative_to(AVATAR_DIR.resolve())
            except ValueError:
                candidate = None  # خارج از پوشه آواتار — هرگز حذف نمی‌شود
            filepath = candidate
    # ۲) ابتدا به‌روزرسانی و کامیت دیتابیس؛ در صورت شکست، فایل و رکورد قبلی دست‌نخورده می‌مانند
    try:
        conn.execute("UPDATE users SET avatar_url='' WHERE id=?", (user["id"],))
        conn.commit()
    except Exception:
        conn.close()
        raise
    # ۳) فقط پس از کامیت موفق، فایل فیزیکی حذف می‌شود (فایل غایب بی‌خطر است)
    if filepath is not None:
        try:
            filepath.unlink(missing_ok=True)
        except OSError:
            pass  # حذف فایل شکست خورده باشد، رکورد دیتابیس قبلاً درست شده است
    row = conn.execute("SELECT * FROM users WHERE id=?", (user["id"],)).fetchone()
    conn.close()
    return user_public(row)
CONNECTORS={"ponisha":connector_ponisha.fetch_projects,"karlancer":connector_karlancer.fetch_projects,"parscoders":connector_parscoders.fetch_projects}
def _opt_int(value):
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None
def _store_item(conn, key, item):
    """یک آیتم کانکتور را بدون از دست دادن داده‌ی معتبر قبلی ذخیره می‌کند.
    - مقدار ناموجود (None) هرگز جایگزین مقدار معتبر قبلی نمی‌شود.
    - ``proposal_count`` فقط وقتی تغییر می‌کند که منبع مقدار صریح داده باشد (۰ هم معتبر است).
    - مهارت‌های استاندارد (با منبع و روش استخراج) همراه ردیف ذخیره می‌شوند.
    """
    title = str(item.get("title") or "").strip()
    url = urlparse(item.get("url") or "")._replace(fragment="").geturl()
    if not title or not url:
        return "skipped"
    project_id = item.get("source_project_id") or url or item.get("content_hash")
    like = item.get("match_url_like")
    old = conn.execute(
        "SELECT * FROM opportunities WHERE source=? AND (source_project_id=? OR url=? OR (? IS NOT NULL AND url LIKE ?)) "
        "ORDER BY (source_project_id=?) DESC, id LIMIT 1",
        (key, project_id, url, like, like, project_id),
    ).fetchone()
    old_skills = json.loads(old["skills"] or "[]") if old else []
    skills = [str(s) for s in (item.get("skills") or []) if str(s).strip()] or old_skills
    description = str(item.get("description") or "").strip() or (old["description"] if old else "")
    new_budget_type = item.get("budget_type") or ("unknown" if str(item.get("budget") or "نامشخص") == "نامشخص" else "max_only")
    budget_text = item.get("budget") or "نامشخص"
    budget_min, budget_max, budget_type = _opt_int(item.get("budget_min")), _opt_int(item.get("budget_max")), new_budget_type
    if budget_type == "unknown" and old and _budget_value(old["budget"]) is not None:
        budget_text, budget_type = old["budget"], old["budget_type"] if old["budget_type"] not in (None, "unknown") else "max_only"
        budget_min, budget_max = old["budget_min"], old["budget_max"] if old["budget_max"] is not None else _budget_value(old["budget"])
    proposals = _opt_int(item.get("proposal_count"))
    proposals_changed = proposals is not None
    if proposals is None and old:
        proposals = old["proposal_count"]
    def keep(name):
        return item.get(name) if item.get(name) is not None else (old[name] if old else None)
    skills_meta = skill_extraction.extract(title, description, skills)
    fingerprint = json.dumps({
        "title": title, "description": description, "budget": budget_text,
        "skills": skills, "proposal_count": proposals,
    }, ensure_ascii=False, sort_keys=True)
    content_hash = hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()
    raw_json = json.dumps(item.get("raw_data") or {}, ensure_ascii=False, sort_keys=True, default=str)
    fields_json = json.dumps(item.get("source_fields") or {}, ensure_ascii=False, sort_keys=True, default=str)
    meta_json = json.dumps(skills_meta, ensure_ascii=False)
    published = item.get("published_text", "") or ""
    if old:
        conn.execute(
            """UPDATE opportunities SET title=?,description=?,url=?,skills=?,budget=?,budget_min=?,budget_max=?,
               budget_type=?,proposal_count=?,
               proposal_count_updated_at=CASE WHEN ? THEN CURRENT_TIMESTAMP ELSE proposal_count_updated_at END,
               age_days=?,content_hash=?,raw_data_json=?,source_fields_json=?,source_last_published_text=?,
               source_updated_at=?,source_created_at=?,deadline=?,project_type=?,skills_meta_json=?,
               last_seen_at=CURRENT_TIMESTAMP,
               updated_at=CASE WHEN ? THEN CURRENT_TIMESTAMP ELSE updated_at END WHERE id=?""",
            (title, description, url, json.dumps(skills, ensure_ascii=False), budget_text, budget_min, budget_max,
             budget_type, proposals, 1 if proposals_changed else 0, item.get("age_days"), content_hash, raw_json,
             fields_json, published, item.get("source_updated_at", ""), keep("source_created_at"),
             keep("deadline"), keep("project_type"), meta_json,
             1 if old["content_hash"] != content_hash else 0, old["id"]),
        )
        return "updated" if old["content_hash"] != content_hash else "seen"
    conn.execute(
        """INSERT INTO opportunities(source,source_project_id,title,description,url,skills,budget,budget_min,
           budget_max,budget_type,proposal_count,proposal_count_updated_at,age_days,content_hash,raw_data_json,
           source_fields_json,source_last_published_text,source_updated_at,source_created_at,deadline,
           project_type,skills_meta_json)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,CASE WHEN ? THEN CURRENT_TIMESTAMP END,?,?,?,?,?,?,?,?,?,?)""",
        (key, project_id, title, description, url, json.dumps(skills, ensure_ascii=False), budget_text,
         budget_min, budget_max, budget_type, proposals, 1 if proposals_changed else 0, item.get("age_days"),
         content_hash, raw_json, fields_json, published, item.get("source_updated_at", ""),
         item.get("source_created_at"), item.get("deadline"), item.get("project_type"), meta_json),
    )
    return "new"
@app.post("/api/agent/run")
async def run_collectors(source:str="all",demo:bool=False,user=Depends(admin_user)):
    selected=list(CONNECTORS) if source=="all" else [source]
    if any(s not in CONNECTORS for s in selected): raise HTTPException(400,"منبع نامعتبر است.")
    overall=[]
    for key in selected:
        try:
            if demo and key=="ponisha": items=connector_ponisha.get_demo_projects(); error=""
            else: items,error=await CONNECTORS[key](limit=250,max_days=21)
        except Exception as exc:
            # خطای یک منبع نباید تجمیع بقیه‌ی منابع را متوقف کند.
            items, error = [], f"خطای اجرای منبع: {type(exc).__name__}: {exc}"
        conn=database.get_connection(); new=updated=failed=0
        try:
            for item in items:
                try:
                    outcome = _store_item(conn, key, item)
                except Exception as exc:
                    # یک آیتم خراب نباید ذخیره‌ی بقیه را متوقف کند.
                    failed += 1
                    error = (error + "; " if error else "") + f"آیتم نامعتبر نادیده گرفته شد ({type(exc).__name__})" if failed == 1 else error
                    continue
                if outcome == "new": new += 1
                elif outcome == "updated": updated += 1
            status="success" if not error else "warning"
            conn.execute("INSERT INTO agent_runs(source,status,items_found,items_new,items_updated,error_message) VALUES(?,?,?,?,?,?)",(key,status,len(items),new,updated,error)); conn.commit()
        finally:
            conn.close()
        overall.append({"source":key,"status":status,"items_found":len(items),"items_new":new,"items_updated":updated,"items_failed":failed,"error":error,"stats":getattr(items,"stats",{})})
    return {"results":overall,"items_found":sum(x["items_found"] for x in overall),"items_new":sum(x["items_new"] for x in overall)}
def _budget_value(text):
    """بودجه‌ی متنی (مثل «۴۲,۰۰۰,۰۰۰ تومان») را به عدد تومان تبدیل می‌کند؛ نامشخص ← None."""
    raw = str(text or "")
    if not raw or "نامشخص" in raw:
        return None
    digits = re.sub(r"[^0-9]", "", raw.translate(categories._AR_DIGITS))
    if not digits:
        return None
    value = int(digits)
    return value // 10 if "ریال" in raw else value
def _parse_ts(value):
    try:
        return datetime.strptime(str(value)[:19], "%Y-%m-%d %H:%M:%S")
    except Exception:
        return None
def _effective_ts(row):
    """زمان انتشار تقریبی: آخرین مشاهده منهای سن اعلام‌شده؛ اگر سن نامشخص بود، زمان دریافت."""
    seen = _parse_ts(row["last_seen_at"])
    if row["age_days"] is not None and seen:
        return seen - timedelta(days=row["age_days"])
    return _parse_ts(row["first_seen_at"]) or seen or datetime(1970, 1, 1)
def _csv(value):
    return [x.strip() for x in str(value or "").split(",") if x.strip()]
SORT_MODES = ("relevance", "fit", "priority", "newest", "competition")
@app.post("/api/search/parse")
def search_parse(p: SearchParseInput, user=Depends(auth_user)):
    """تحلیل عبارت فارسی به فیلترهای ساختاریافته؛ فقط استخراج، بدون جست‌وجو.
    احراز هویت با کوکی نشست انجام می‌شود و OriginGuard مانند سایر
    درخواست‌های POST روی /api اعمال می‌شود. هیچ Provider بیرونی فعال نیست.
    """
    query = p.query.strip()
    if not query:
        raise HTTPException(400, "عبارت جست‌وجو خالی است.")
    try:
        return search_parser.parse(query)
    except search_parser.QueryTooLong as exc:
        raise HTTPException(400, f"عبارت جست‌وجو حداکثر {exc.limit} نویسه است.")
    except search_parser.ProviderDisabled:
        raise HTTPException(503, "سرویس تحلیل زبان طبیعی در حال حاضر غیرفعال است.")
NON_PROJECT_TITLES = ("پاداش برای مجری", "پروژه مخفی")
def _row_budget_range(row):
    """(کف، سقف) بودجه‌ی یک ردیف؛ ستون‌های ساختاریافته اولویت دارند و بعد متن قدیمی."""
    text_value = _budget_value(row["budget"])
    high = row["budget_max"] if row["budget_max"] else text_value
    low = row["budget_min"] if row["budget_min"] else high
    return low, high
@app.get("/api/opportunities")
def opportunities(state: str = "all", min_score: int = 0, search: str = "", source: str = "all", limit: int = 15, offset: int = 0,
                  sort: str = "priority", category: str = "", skill: str = "", budget_min: int | None = None,
                  budget_max: int | None = None, min_fit: int = 0, max_age_days: int | None = None,
                  max_proposals: int | None = None, skills_all: str = "", skills_any: str = "",
                  skills_excluded: str = "", exact_skills: bool = False, user=Depends(auth_user)):
    """
    پارامترهای قدیمی (state, min_score, search, source, limit, offset) بدون تغییر کار می‌کنند.
    پارامترهای اختیاری: sort, category (چندتا با کاما), skill (چندتا با کاما), budget_min/max (تومان),
    min_fit, max_age_days, max_proposals. مقدار relevance مرتب‌سازی بر پایه‌ی قدرت ارتباط با جست‌وجو است.
    فیلترهای جست‌وجوی زبان طبیعی (همه اختیاری):
    skills_all (همه با هم)، skills_any (یکی کافی است)، skills_excluded (هیچ‌کدام نباشند)
    و exact_skills (فقط تگ رسمی). ردیف‌ها با SQL پارامتری و به‌صورت جریانی خوانده می‌شوند
    (بدون fetchall) و فقط نتایج منطبق در حافظه می‌مانند.
    شفافیت: هر نتیجه ``match_reasons`` (چرا مرتبط است) و ``match_score`` (۰–۱۰۰، قدرت شاهد) دارد.
    فیلتر بودجه/تعداد پیشنهاد روی ردیفی که آن اطلاعات را ندارد قابل ارزیابی نیست؛
    چنین ردیف‌هایی حذف می‌شوند ولی تعدادشان در ``unevaluated`` گزارش می‌شود.
    """
    limit = max(1, min(limit, 50)); offset = max(0, offset); conn = database.get_connection()
    skills = [x.strip() for x in (user["skills"] or "").split(",") if x.strip()]
    keywords = [x.strip() for x in (user["keywords"] or "").split(",") if x.strip()]
    sort = sort if sort in SORT_MODES else "priority"
    wanted_categories = {c for c in _csv(category) if c in categories.SLUGS}
    skill_filters = [x for x in _csv(skill)]
    all_skill_filters = _csv(skills_all)
    any_skill_filters = _csv(skills_any)
    excluded_skill_filters = _csv(skills_excluded)
    placeholders = ",".join("?" for _ in NON_PROJECT_TITLES)
    sql = ("SELECT o.*,COALESCE(s.state,'new') AS user_state FROM opportunities o "
           "LEFT JOIN user_opportunity_states s ON s.opportunity_id=o.id AND s.user_id=? "
           f"WHERE NOT (o.source='parscoders' AND o.title IN ({placeholders}))")
    args = [user["id"], *NON_PROJECT_TITLES]
    if source != "all": sql += " AND o.source=?"; args.append(source)
    search_text = search.strip()
    search_terms = _search_terms(search_text)
    has_skill_terms = any(kind == "skill" for kind, _ in search_terms)
    nl_skill_filters = bool(all_skill_filters or any_skill_filters or excluded_skill_filters)
    wants_reasons = bool(nl_skill_filters or search_terms or skill_filters or wanted_categories)
    rows = conn.execute(sql, args); results = []
    unevaluated = {"proposal_count": 0, "budget": 0}
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    for r in rows:
        if state != "all" and r["user_state"] != state: continue
        skill_list = json.loads(r["skills"] or "[]")
        cat = categories.classify(r["title"], r["description"], skill_list)
        if wanted_categories and cat not in wanted_categories: continue
        budget_low, budget_value = _row_budget_range(r)
        if budget_min is not None and budget_value is not None and budget_value < budget_min: continue
        if budget_max is not None and budget_low is not None and budget_low > budget_max: continue
        ts = _effective_ts(r); eff_age = max(0, (now - ts).days)
        if max_age_days is not None and eff_age > max_age_days: continue
        if max_proposals is not None and r["proposal_count"] is not None and r["proposal_count"] > max_proposals: continue
        # اطلاعات ناموجود با «صفر» یکی نیست: ردیف قابل ارزیابی نیست و شمرده می‌شود.
        budget_unknown = (budget_min is not None or budget_max is not None) and budget_value is None
        proposals_unknown = max_proposals is not None and r["proposal_count"] is None
        needs_blob = bool(skill_filters or all_skill_filters or any_skill_filters
                          or excluded_skill_filters or search_terms)
        skill_blob = categories.normalize(" ".join([
            r["title"] or "", (r["description"] or "")[:700], " ".join(skill_list)])) if needs_blob else ""
        detected_skills = search_parser.detect_skills(skill_blob) if has_skill_terms else []
        if skill_filters:
            if not any(_contains_term(skill_blob, form) for sk in skill_filters for form in _skill_forms(sk)): continue
        reasons_match, strengths = [], []
        if search_terms:
            # همه‌ی واژه‌ها باید در عنوان/توضیحات/تگ‌ها باشند؛ ترتیب عبارت مهم
            # نیست و نرمال‌سازی فارسی/نیم‌فاصله و مرز واژه‌ی لاتین رعایت می‌شود.
            if not all(_search_term_matches(skill_blob, term, detected_skills) for term in search_terms): continue
            norm_title = categories.normalize(r["title"] or "")
            detected_title = search_parser.detect_skills(norm_title) if has_skill_terms else None
            for term in search_terms:
                in_title = _search_term_matches(norm_title, term, detected_title)
                strength = 1.0 if in_title else 0.55
                strengths.append(strength)
                reasons_match.append({
                    "type": "text", "label": f"عبارت «{term[1]}»",
                    "details": "عنوان پروژه" if in_title else "توضیحات یا تگ‌ها", "strength": round(strength * 100),
                })
        ctx = None
        if nl_skill_filters:
            ctx = _make_ctx(r["title"], r["description"], skill_list, r["skills_meta_json"])
            positives = []
            for sk in all_skill_filters:
                evidence = _skill_filter_evidence(ctx, sk, exact_skills, cat)
                if not evidence: positives = None; break
                positives.append((sk, evidence))
            if positives is None: continue
            if any_skill_filters:
                found = [(sk, ev) for sk in any_skill_filters if (ev := _skill_filter_evidence(ctx, sk, exact_skills, cat))]
                if not found: continue
                positives.append(max(found, key=lambda pair: pair[1]["strength"]))
            if excluded_skill_filters and any(
                _skill_filter_evidence(ctx, sk, exact_skills, cat, allow_category=False)
                for sk in excluded_skill_filters
            ): continue
            for sk, evidence in positives:
                strengths.append(evidence["strength"])
                reasons_match.append(_skill_reason(sk, evidence))
            for sk in excluded_skill_filters:
                reasons_match.append({"type": "excluded", "label": f"بدون {sk}",
                                      "details": "شاهد مثبتی از نیاز به آن یافت نشد", "strength": 0})
        if wanted_categories:
            reasons_match.append({"type": "category", "label": f"دسته‌بندی: {cat}", "details": "منطبق با فیلتر دسته", "strength": 100})
        item_meta = r["skills_meta_json"] or "[]"
        score, reasons, components = score_opportunity(
            {"title": r["title"], "description": r["description"], "skills": skill_list,
             "skills_meta_json": item_meta, "budget": r["budget"], "budget_value": budget_value,
             "proposal_count": r["proposal_count"], "age_days": r["age_days"]},
            skills, keywords, user.get("specialty") or user.get("role") or ""
        )
        if score < min_score or components["fit_score"] < min_fit: continue
        if budget_unknown or proposals_unknown:
            if budget_unknown: unevaluated["budget"] += 1
            if proposals_unknown: unevaluated["proposal_count"] += 1
            continue
        if budget_min is not None or budget_max is not None:
            reasons_match.append({"type": "budget", "label": "بودجه", "details": "در بازه‌ی خواسته‌شده", "strength": 100})
        if max_proposals is not None:
            reasons_match.append({"type": "proposals", "label": "تعداد پیشنهاد", "details": f"{r['proposal_count']} پیشنهاد (حداکثر {max_proposals})", "strength": 100})
        match_score = round(100 * sum(strengths) / len(strengths)) if strengths else None
        title_hit = sum(1 for reason in reasons_match if reason["type"] == "text" and reason["details"] == "عنوان پروژه")
        try:
            skills_meta = json.loads(item_meta)
        except (TypeError, ValueError):
            skills_meta = []
        results.append({
            "id": r["id"], "source": r["source"], "title": r["title"], "description": r["description"],
            "url": r["url"], "skills": skill_list, "skills_meta": skills_meta, "budget": r["budget"],
            "budget_min": r["budget_min"], "budget_max": r["budget_max"], "budget_type": r["budget_type"],
            "proposal_count": r["proposal_count"], "proposal_known": r["proposal_count"] is not None,
            "age_days": r["age_days"], "source_created_at": r["source_created_at"], "deadline": r["deadline"],
            "project_type": r["project_type"],
            "score": score, "fit_score": components["fit_score"],
            "freshness_score": components["freshness_score"],
            "competition_score": components["competition_score"],
            "score_components": components, "score_reasons": reasons,
            "match_score": match_score, "match_reasons": reasons_match if wants_reasons else [],
            "user_state": r["user_state"], "first_seen_at": r["first_seen_at"],
            "last_seen_at": r["last_seen_at"], "updated_at": r["updated_at"],
            "category": cat, "budget_value": budget_value, "effective_age_days": eff_age,
            "_ts": ts, "_title_hit": title_hit,
        })
    conn.close()
    results = _dedupe_results(results)
    if sort == "fit":
        results.sort(key=lambda x: (x["fit_score"], x["score"], x["id"]), reverse=True)
    elif sort == "priority":
        results.sort(key=lambda x: (x["score"], x["id"]), reverse=True)
    elif sort == "newest":
        results.sort(key=lambda x: (x["_ts"], x["id"]), reverse=True)
    elif sort == "competition":
        # فقط فرصت‌هایی که تعداد پیشنهاد معتبر دارند مقایسه می‌شوند؛ نامشخص‌ها به انتها می‌روند
        results.sort(key=lambda x: (x["proposal_count"] is None, x["proposal_count"] if x["proposal_count"] is not None else 0, -x["score"], -x["id"]))
    else:  # relevance: قدرت شاهد جست‌وجو، بعد تطبیق عنوان، بعد امتیاز اولویت
        results.sort(key=lambda x: (x["match_score"] or 0, x["_title_hit"], x["score"], x["id"]), reverse=True)
    for item in results:
        item.pop("_ts", None); item.pop("_title_hit", None)
    return {"items": results[offset:offset + limit], "total": len(results), "limit": limit, "offset": offset,
            "has_more": offset + limit < len(results), "unevaluated": unevaluated}
@app.get("/api/opportunities/facets")
def opportunity_facets(user=Depends(auth_user)):
    """شمارش‌های واقعی برای فیلترها و صفحه‌ی دسته‌بندی‌ها (بدون تغییر در داده‌ها)."""
    conn = database.get_connection()
    rows = conn.execute("SELECT source,title,description,skills,budget,proposal_count,age_days FROM opportunities").fetchall()
    conn.close()
    by_cat, by_source = {}, {}
    with_budget = with_proposals = with_age = 0
    for r in rows:
        cat = categories.classify(r["title"], r["description"], json.loads(r["skills"] or "[]"))
        by_cat[cat] = by_cat.get(cat, 0) + 1
        by_source[r["source"]] = by_source.get(r["source"], 0) + 1
        with_budget += 1 if _budget_value(r["budget"]) is not None else 0
        with_proposals += 1 if r["proposal_count"] is not None else 0
        with_age += 1 if r["age_days"] is not None else 0
    return {"total": len(rows), "categories": by_cat, "sources": by_source,
            "with_budget": with_budget, "with_proposals": with_proposals, "with_age": with_age}
@app.patch("/api/opportunities/{opp_id}/state")
def update_state(opp_id:int,p:StateUpdate,user=Depends(auth_user)):
    if p.user_state not in ("new","saved","completed","rejected"): raise HTTPException(400,"وضعیت نامعتبر است.")
    conn=database.get_connection(); conn.execute("INSERT INTO user_opportunity_states(user_id,opportunity_id,state,updated_at) VALUES(?,?,?,CURRENT_TIMESTAMP) ON CONFLICT(user_id,opportunity_id) DO UPDATE SET state=excluded.state,updated_at=CURRENT_TIMESTAMP",(user["id"],opp_id,p.user_state)); conn.commit(); conn.close(); return {"id":opp_id,"user_state":p.user_state}
@app.get("/api/runs")
def runs(user=Depends(auth_user)):
    conn=database.get_connection(); rows=conn.execute("SELECT * FROM agent_runs ORDER BY created_at DESC LIMIT 20").fetchall(); conn.close(); return [dict(r) for r in rows]
@app.get("/api/admin/overview")
def admin_overview(admin=Depends(admin_user)):
    conn=database.get_connection(); users=conn.execute("SELECT id,email,name,specialty,account_role,created_at,last_login_at FROM users ORDER BY created_at DESC LIMIT 100").fetchall();
    counts={"users":conn.execute("SELECT COUNT(*) FROM users").fetchone()[0],"opportunities":conn.execute("SELECT COUNT(*) FROM opportunities").fetchone()[0],"runs":conn.execute("SELECT COUNT(*) FROM agent_runs").fetchone()[0],"saved":conn.execute("SELECT COUNT(*) FROM user_opportunity_states WHERE state='saved'").fetchone()[0],"new_24h":conn.execute("SELECT COUNT(*) FROM opportunities WHERE first_seen_at >= datetime('now','-1 day')").fetchone()[0]}
    recent=conn.execute("SELECT * FROM agent_runs ORDER BY created_at DESC LIMIT 15").fetchall(); sources=conn.execute("SELECT source,COUNT(*) AS count,MAX(last_seen_at) AS last_seen FROM opportunities GROUP BY source").fetchall(); conn.close()
    return {"counts":counts,"users":[dict(x) for x in users],"recent_runs":[dict(x) for x in recent],"sources":[dict(x) for x in sources]}
@app.get("/api/admin/opportunities")
def admin_opportunities(admin=Depends(admin_user)):
    conn=database.get_connection(); rows=conn.execute("SELECT id,source,title,url,budget,proposal_count,first_seen_at,last_seen_at FROM opportunities ORDER BY last_seen_at DESC LIMIT 300").fetchall(); conn.close(); return [dict(x) for x in rows]
@app.post("/api/admin/audit")
def audit(action:str,target:str="",details:str="",admin=Depends(admin_user)):
    conn=database.get_connection(); conn.execute("INSERT INTO admin_audit(admin_user_id,action,target,details) VALUES(?,?,?,?)",(admin["id"],action[:100],target[:200],details[:1000])); conn.commit(); conn.close(); return {"ok":True}