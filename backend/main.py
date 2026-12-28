import asyncio, hashlib, json, os, re, secrets
from functools import lru_cache
from pathlib import Path
from dotenv import load_dotenv
load_dotenv(Path(__file__).resolve().parents[1] / ".env")
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse
import httpx
from google.auth.exceptions import TransportError as GoogleTransportError
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2.id_token import verify_oauth2_token
from fastapi import FastAPI, HTTPException, Depends, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, EmailStr, Field
import database
import categories
import email_service
import otp
import rate_limit
import security
import search_parser
import skill_extraction
import skill_taxonomy
from connectors import connector_ponisha, connector_karlancer, connector_parscoders
from connectors import contracts, features as connector_features
from connectors import dedup as connector_dedup
from connectors import pipeline as connector_pipeline
from connectors import scheduler as connector_scheduler
import monitoring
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
def startup():
    database.init_db()
    conn = database.get_connection()
    try:
        connector_pipeline.ensure_sources(conn)
    finally:
        conn.close()
class RegisterInput(BaseModel):
    email: EmailStr
    name: str = Field(min_length=2, max_length=80)
    password: str = Field(min_length=10, max_length=128)
    specialty: str = Field(default="برنامه‌نویس وب", max_length=100)
class LoginInput(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)
class GoogleAuthInput(BaseModel):
    credential: str = Field(min_length=1, max_length=8192)
class VerifyEmailInput(BaseModel):
    email: EmailStr
    code: str = Field(min_length=6, max_length=6, pattern=r"^\d{6}$")
    password: str = Field(min_length=10, max_length=128)
class ResendVerificationInput(BaseModel):
    email: EmailStr
class PasswordResetRequestInput(BaseModel):
    email: EmailStr
class PasswordResetConfirmInput(BaseModel):
    email: EmailStr
    code: str = Field(min_length=6, max_length=6, pattern=r"^\d{6}$")
    new_password: str = Field(min_length=10, max_length=128)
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
    keys = row.keys() if hasattr(row, "keys") else ()
    verified = row["email_verified_at"] if "email_verified_at" in keys else None
    return {"id":row["id"],"email":row["email"],"name":row["name"],"role":row["specialty"],"specialty":row["specialty"],"avatar_url":row["avatar_url"],"skills":row["skills"],"keywords":row["keywords"],"account_role":row["account_role"],"has_password":bool(row["password_hash"]),"email_verified":bool(verified),"created_at":row["created_at"]}
def auth_user(request: Request):
    token = security.request_token(request)
    if not token: raise HTTPException(401,"برای ادامه وارد حساب کاربری شو.")
    security.log_auth_source()
    conn=database.get_connection()
    row=conn.execute("SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=? AND s.expires_at>? AND u.email_verified_at IS NOT NULL",(token_hash(token),utc_now_iso())).fetchone()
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
def _contains_term(text, term):
    term = _norm_text(term)
    if not term:
        return False
    # English tokens are bounded to avoid false matches such as "js" inside unrelated words.
    if re.search(r"[a-z0-9]", term):
        escaped = re.escape(term).replace(r"\ ", r"\s+")
        return bool(re.search(r"(?<![a-z0-9])" + escaped + r"(?![a-z0-9])", text))
    return term in text
def _json_list(raw):
    if isinstance(raw, list):
        return raw
    if raw in (None, ""):
        return []
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return []
    return value if isinstance(value, list) else []
def _json_dict(raw):
    if isinstance(raw, dict):
        return raw
    if raw in (None, ""):
        return {}
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}
def _optional_int(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None
def _canonical_price_type(value):
    text = str(value or "").strip()
    return text if text in contracts.PRICE_TYPES else "unknown"
def _canonical_currency(value):
    text = str(value or "").strip().upper()
    return text if text in contracts.CURRENCIES else "IRR"
def _canonical_price_unit(value):
    text = str(value or "").strip().lower()
    return text if text in contracts.PRICE_UNITS else "unknown"
def _canonical_status(value):
    text = str(value or "").strip().lower()
    return text if text in contracts.STATUS_VALUES else "unknown"
_RAW_FEATURE_KEYS = {"raw_value"}
def _strip_raw_values(value):
    """Defensively remove raw-only fields from any public nested value."""
    if isinstance(value, dict):
        return {key: _strip_raw_values(item) for key, item in value.items() if key not in _RAW_FEATURE_KEYS}
    if isinstance(value, list):
        return [_strip_raw_values(item) for item in value]
    return value
_PUBLIC_FEATURE_KEYS = ("name", "type", "source", "value", "extraction_method", "validity")
def _public_features(raw_json):
    parsed = _json_list(raw_json)
    if not parsed:
        return []
    try:
        displayable = connector_features.displayable_features(parsed)
    except Exception:
        return []
    out = []
    for feature in displayable:
        if not isinstance(feature, dict) or feature.get("validity") != "valid":
            continue
        out.append({
            key: _strip_raw_values(feature[key])
            for key in _PUBLIC_FEATURE_KEYS
            if key in feature
        })
    return out
def _public_completeness(raw_json):
    data = _json_dict(raw_json)
    if not isinstance(data.get("fields"), dict) or not data["fields"]:
        return {}
    try:
        canonical = contracts.canonicalize_completeness(data)
    except Exception:
        return {}
    fields = {}
    for field, entry in (canonical.get("fields") or {}).items():
        if not isinstance(entry, dict):
            continue
        status = contracts.canonical_completeness_status(entry.get("status"))
        if not status:
            continue
        public = {"status": status}
        if entry.get("provenance") in contracts.PROVENANCE_VALUES:
            public["provenance"] = entry["provenance"]
        if entry.get("detail"):
            public["detail"] = str(entry["detail"])[:300]
        fields[str(field)] = _strip_raw_values(public)
    if not fields:
        return {}
    counts = {status: 0 for status in contracts.COMPLETENESS_STATUSES}
    for entry in fields.values():
        counts[entry["status"]] += 1
    return {
        "fields": fields,
        "counts": counts,
        "score": round(counts["available"] / max(1, len(fields)), 3),
    }
def _public_provenance(raw_json):
    data = _json_dict(raw_json)
    return {
        str(field): value
        for field, value in data.items()
        if field not in _RAW_FEATURE_KEYS
        and isinstance(value, str)
        and value in contracts.PROVENANCE_VALUES
    }
def _search_terms(text):
    """عبارت آزاد را به ترم‌های نرمال تبدیل می‌کند (منطق AND قابل پیش‌بینی).
    اگر کل عبارت یک نام/alias مهارت باشد (مثل «ری‌اکت»)، به‌جای تقسیم حرف‌به‌حرف
    با واژگان مهارت تطبیق داده می‌شود تا شکل فارسی/انگلیسی و نیم‌فاصله هر دو
    پیدا شوند و React با React Native یا Java با JavaScript قاطی نشود.
    تک‌واژه‌های همان تاکسونومی در عبارت‌های ترکیبی هم به مهارت متعارف نگاشت
    می‌شوند تا aliasهای فارسی/انگلیسی در جست‌وجوی ترکیبی از دست نروند.
    """
    normalized = categories.normalize(text)
    if not normalized:
        return []
    canonical = skill_taxonomy.canonical_name(normalized)
    if canonical:
        return [("skill", canonical)]
    terms = []
    seen = set()
    positioned = []
    # Match whole multi-word aliases first so «پروژه React Native» or
    # «پروژه Tailwind CSS» is not split into a misleading «React»/«CSS» term.
    spans = skill_taxonomy.find_skill_spans(normalized, _normalized=True)
    for start, end, skill in spans:
        positioned.append((start, ("skill", skill)))
    cursor = 0
    for start, end, _skill in [*spans, (len(normalized), len(normalized), None)]:
        for match in re.finditer(
            r"[^\s,;:.!?()\[\]{}\"'`«»]+", normalized[cursor:start]
        ):
            token = match.group(0)
            if len(token) < 2:
                continue
            skill = skill_taxonomy.canonical_name(token)
            term = ("skill", skill) if skill else ("word", token)
            positioned.append((cursor + match.start(), term))
        cursor = end
    for _pos, term in sorted(positioned, key=lambda item: item[0]):
        if term in seen:
            continue
        seen.add(term)
        terms.append(term)
    return terms
def _search_term_matches(text, term, detected=None, inferred=None):
    kind, value = term
    if kind == "skill":
        if search_parser.text_has_skill(text, value, detected):
            return True
        return bool(inferred and value in inferred)
    return _contains_term(text, value)
def _skill_forms(skill):
    return skill_taxonomy.forms(skill)
EVIDENCE_STRENGTH = {"tag": 1.0, "title": 0.9, "description": 0.55, "inferred": 0.3, "category": 0.3}
RELATED_FACTOR = 0.6
EVIDENCE_LABELS = {
    "tag": "تگ رسمی منبع", "title": "عنوان پروژه", "description": "توضیحات پروژه",
    "inferred": "استنتاج قطعی از فناوری مرتبط", "category": "هم‌دسته‌بودن با مهارت",
}
@lru_cache(maxsize=2048)
def _normalized_forms(normalized_skill):
    forms = skill_taxonomy.forms(normalized_skill)
    return tuple(categories.normalize(form) for form in forms if form)
_SOURCE_ORDER = {"tag": 0, "title": 1, "description": 2}
def _canonical_meta_name(meta):
    name = meta.get("canonical_name") or meta.get("name")
    if not name:
        return None
    return skill_taxonomy.canonical_name(name)
def _make_ctx(title, description, tags, meta_json="[]", meta=None):
    """متن‌های نرمال‌شده و شواهد ساختاریافته‌ی یک فرصت (بدون SQL).
    شواهد مستقیم از مهارت‌های متعارف ذخیره‌شده و تشخیص مشترک تاکسونومی می‌آید؛
    استنتاج فقط از پیوندهای قطعی ``parent_technology`` انجام می‌شود.
    """
    if meta is None:
        meta_items = _json_list(meta_json)
    elif isinstance(meta, list):
        meta_items = meta
    else:
        meta_items = []
    if isinstance(tags, str):
        tags = [tags]
    raw_tags = [str(tag).strip() for tag in (tags or []) if str(tag or "").strip()]
    tag_list = [categories.normalize(tag) for tag in raw_tags]
    meta_tags = set()
    meta_levels = {}
    meta_inferred = {}
    for meta_item in meta_items:
        if not isinstance(meta_item, dict):
            continue
        canonical = _canonical_meta_name(meta_item)
        if not canonical:
            continue
        source = str(meta_item.get("source") or "").strip().lower()
        if source == "inferred":
            meta_inferred.setdefault(
                canonical,
                str(meta_item.get("inferred_from") or meta_item.get("source_skill_name") or ""),
            )
            continue
        if source not in _SOURCE_ORDER or meta_item.get("is_known") is False:
            continue
        if source == "tag":
            meta_tags.add(canonical)
        current = meta_levels.get(canonical)
        if current is None or _SOURCE_ORDER[source] < _SOURCE_ORDER[current]:
            meta_levels[canonical] = source
    return {
        "raw_tags": raw_tags,
        "tags": tag_list,
        "tags_text": " ، ".join(tag_list),
        "meta_tags": meta_tags,
        "meta_levels": meta_levels,
        "meta_inferred": meta_inferred,
        "title": categories.normalize(title or ""),
        "desc": categories.normalize((description or "")[:700]),
        "title_det": None, "desc_det": None, "tags_det": None,
        "title_skills": None, "desc_skills": None, "tags_skills": None,
        "inferred_skills": None,
    }
def _ctx_tag_skills(ctx):
    """مهارت‌های متعارفِ موجود در تگ‌های رسمی منبع (شاهد صریح)."""
    if ctx["tags_skills"] is None:
        found = set(ctx["meta_tags"])
        for tag in ctx.get("raw_tags") or []:
            for canonical, _phrase in skill_taxonomy.tag_mentions(tag):
                found.add(canonical)
        for tag in ctx["tags"]:
            for canonical, _phrase in skill_taxonomy.tag_mentions(tag):
                found.add(canonical)
        ctx["tags_skills"] = found
    return ctx["tags_skills"]
def _ctx_skills(ctx, field):
    """مهارت‌های متعارفِ ذکرشده‌ی مثبت و غیرمبهم در عنوان/توضیحات (یک‌بار محاسبه)."""
    key = f"{field}_skills"
    if ctx[key] is None:
        ctx[key] = skill_taxonomy.free_text_skills(ctx[field])
    return ctx[key]
def _ctx_detected(ctx, field):
    key = f"{field}_det"
    if ctx[key] is None:
        ctx[key] = skill_taxonomy.detect_skills(ctx["tags_text" if field == "tags" else field])
    return ctx[key]
def _ctx_direct_skills(ctx):
    direct = set(ctx["meta_levels"])
    direct.update(_ctx_tag_skills(ctx))
    direct.update(_ctx_skills(ctx, "title"))
    direct.update(_ctx_skills(ctx, "desc"))
    return direct
def _ctx_inferred_skills(ctx):
    """نگاشت مهارت‌های استنتاجی (والد قطعی) به فناوری/شاهد مبدأ."""
    if ctx["inferred_skills"] is None:
        direct = _ctx_direct_skills(ctx)
        inferred = {}
        for canonical, source_name in (ctx.get("meta_inferred") or {}).items():
            if canonical not in direct:
                inferred.setdefault(canonical, source_name)
        for parent, source_name in skill_taxonomy.infer_parents(direct).items():
            if parent not in direct:
                inferred.setdefault(parent, source_name)
        ctx["inferred_skills"] = inferred
    return ctx["inferred_skills"]
@lru_cache(maxsize=4096)
def _inferred_text_skills(normalized_text):
    direct = {canonical for canonical, _phrase in skill_taxonomy.free_text_mentions(normalized_text)}
    return skill_taxonomy.infer_parents(direct)
def _skill_level(ctx, skill, exact=False):
    """قوی‌ترین شاهد *مثبت* یک مهارت: tag | title | description | inferred | None.
    - tag: برابری/تشخیص از تگ رسمی منبع (یا مهارت متعارف برگرفته از آن).
    - exact فقط شاهد tag را می‌پذیرد و استنتاج/خانواده را دور می‌زند.
    - ذکر منفی («بدون X») شاهد نیست و نبود اطلاعات هم شاهد منفی نیست.
    """
    normalized = _norm_text(skill)
    forms = _normalized_forms(normalized)
    if not forms:
        return None
    canonical = skill_taxonomy.canonical_name(normalized)
    if any(tag in forms for tag in ctx["tags"]) or (canonical and canonical in ctx["meta_tags"]):
        return "tag"
    if exact:
        return None
    if canonical and ctx["tags_text"] and canonical in _ctx_tag_skills(ctx):
        return "tag"
    if (
        not canonical
        and ctx["tags_text"]
        and search_parser.text_has_skill_positive(
            ctx["tags_text"], normalized, _ctx_detected(ctx, "tags")
        )
    ):
        return "tag"
    if canonical:
        meta_level = ctx["meta_levels"].get(canonical)
        if meta_level in ("tag", "title", "description"):
            return meta_level
        if ctx["title"] and canonical in _ctx_skills(ctx, "title"):
            return "title"
        if ctx["desc"] and canonical in _ctx_skills(ctx, "desc"):
            return "description"
        if canonical in _ctx_inferred_skills(ctx):
            return "inferred"
        return None
    if ctx["title"] and search_parser.text_has_skill_positive(ctx["title"], normalized, _ctx_detected(ctx, "title")):
        return "title"
    if ctx["desc"] and search_parser.text_has_skill_positive(ctx["desc"], normalized, _ctx_detected(ctx, "desc")):
        return "description"
    return None
def _skill_filter_evidence(ctx, skill, exact=False, category="", allow_category=True):
    """بهترین شاهد یک فیلتر مهارت با احتساب خانواده‌ی کنترل‌شده و استنتاج قطعی؛ None اگر شاهدی نیست.
    - exact_skills فقط برابری تگ رسمی را می‌سنجد و توسعه‌ی معنایی/استنتاج را دور می‌زند.
    - در حالت عادی مهارت پایه، فریم‌ورک‌های همان خانواده و والدهای قطعی را هم می‌گیرد
      ولی با ضریب ``RELATED_FACTOR`` یا وزن استنتاج تا شاهد ضعیف‌تر امتیاز کامل نگیرد.
    - برای مهارت‌های حوزه‌ای (مثل طراحی گرافیک) دسته‌بندی محاسبه‌شده شاهد اضافی
      (ضعیف) است؛ برای NOT استفاده نمی‌شود تا «بدون فتوشاپ» همه‌ی طراحی‌ها را حذف نکند.
    """
    candidates = (skill,) if exact else skill_taxonomy.related_skills(skill)
    best = None
    for index, candidate in enumerate(candidates):
        level = _skill_level(ctx, candidate, exact)
        if not level:
            continue
        related = index > 0
        strength = EVIDENCE_STRENGTH[level] * (RELATED_FACTOR if related else 1.0)
        if best is None or strength > best["strength"]:
            best = {"level": level, "strength": strength, "via": candidate, "related": related}
            if level == "inferred":
                canonical_candidate = skill_taxonomy.canonical_name(candidate) or candidate
                source_name = _ctx_inferred_skills(ctx).get(canonical_candidate)
                if source_name:
                    best["inferred_from"] = source_name
    if best is None and not exact and allow_category:
        canonical = skill_taxonomy.canonical_name(skill)
        if canonical and category and category in categories.skill_categories(canonical):
            best = {"level": "category", "strength": EVIDENCE_STRENGTH["category"], "via": canonical, "related": False}
    return best
def _skill_reason(skill, evidence):
    if evidence["level"] == "inferred":
        source_name = evidence.get("inferred_from")
        details = f"استنتاج قطعی از {source_name}" if source_name else "استنتاج قطعی از فناوری مرتبط"
        return {
            "type": "skill", "label": f"مهارت استنتاجی: {skill}", "details": details,
            "strength": round(evidence["strength"] * 100),
        }
    if evidence["related"]:
        label = f"فناوری مرتبط: {evidence['via']} (از خانواده‌ی {skill})"
    else:
        label = f"مهارت اصلی: {skill}"
    return {
        "type": "skill", "label": label,
        "details": EVIDENCE_LABELS[evidence["level"]],
        "strength": round(evidence["strength"] * 100),
    }
def _row_source_tags(row, skill_list, skills_meta):
    """تگ‌های رسمی ردیف: برای ردیف Canonical از source_skills_json، برای Legacy از skills.
    اگر ردیف Canonical فاقد هرگونه فراداده/تگ باشد، فهرست مهارت ذخیره‌شده تنها شاهد موجود است.
    """
    keys = row.keys() if hasattr(row, "keys") else ()
    schema_version = row["normalized_schema_version"] if "normalized_schema_version" in keys else None
    if schema_version:
        raw_tags = [
            str(tag).strip()
            for tag in _json_list(row["source_skills_json"])
            if str(tag or "").strip()
        ]
        if raw_tags or skills_meta:
            return raw_tags
    return skill_list
def _dedupe_results(results):
    """Compatibility wrapper using the shared evidence-based dedup helpers.

    Search itself now groups database rows before filtering so totals, filters
    and facets all reflect the same unique canonical results. This wrapper is
    kept for older callers and uses the same grouping/canonical selection.
    """
    groups = connector_dedup.build_groups([dict(item) for item in results])
    out = []
    for group in groups:
        canonical = connector_dedup.canonical_for_rows(group)
        if canonical is not None:
            out.append(canonical)
    return out


def _row_user_state(row):
    """Read one stored/searched row's user state (default ``new``)."""
    try:
        value = row["user_state"]
    except (KeyError, IndexError, TypeError):
        return "new"
    return str(value or "new")


def _group_user_state(group, canonical):
    """Resolve the legacy single ``user_state`` without losing any member state.

    Every linked row keeps its own state in ``linked_opportunities`` and the
    distinct set is returned as ``user_states``. For the single compatibility
    field: one unique state wins; otherwise a sole explicit non-``new`` state
    wins over implicit/default rows; if multiple explicit states conflict, the
    canonical row's own state is kept (never an invented priority) and
    ``user_state_conflict`` is set.
    """
    distinct = {_row_user_state(row) for row in group}
    if len(distinct) <= 1:
        return next(iter(distinct), "new"), distinct
    explicit = sorted(value for value in distinct if value != "new")
    if len(explicit) == 1:
        return explicit[0], distinct
    return _row_user_state(canonical), distinct


def _dedup_trace_fields(group, canonical, resolved_state=None):
    """Additive, raw-safe traceability for one canonical group."""
    canonical_id = canonical["id"]
    if resolved_state is None:
        resolved_state, _ = _group_user_state(group, canonical)
    linked = []
    for row in sorted(group, key=lambda item: item["id"]):
        linked.append({
            "id": row["id"],
            "source": row["source"],
            "url": row["url"],
            "title": row["title"],
            "status": _canonical_status(row["source_status"]),
            "price_type": _canonical_price_type(row["price_type"]),
            "price_min_irr": _optional_int(row["price_min_irr"]),
            "price_max_irr": _optional_int(row["price_max_irr"]),
            "user_state": _row_user_state(row),
            "is_canonical": row["id"] == canonical_id,
        })
    distinct_states = sorted({_row_user_state(row) for row in group})
    return {
        "canonical_id": canonical_id,
        "linked_sources": sorted({row["source"] for row in group if row["source"]}),
        "linked_opportunities": linked,
        "duplicate_count": max(0, len(group) - 1),
        "conflicts": connector_dedup.compute_group_conflicts(group) if len(group) > 1 else [],
        "user_state": resolved_state,
        "user_states": distinct_states,
        "user_state_conflict": len(distinct_states) > 1,
    }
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
def score_opportunity(item, skills, keywords, specialty="", ctx=None):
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
    if ctx is None:
        tags = item.get("source_tags")
        if tags is None:
            tags = item.get("skills") or []
        ctx = _make_ctx(
            item.get("title"), item.get("description"), tags,
            item.get("skills_meta_json") or "[]",
        )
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
OTP_GENERIC_INVALID = "کد تأیید نامعتبر یا منقضی است."
VERIFY_SENT_MESSAGE = "اگر این ایمیل قابل تأیید باشد، کد تأیید برای آن ارسال می‌شود."
RESET_REQUEST_MESSAGE = "اگر این ایمیل در ProjectX ثبت شده باشد، کد بازیابی رمز برای آن ارسال می‌شود."
SMTP_UNAVAILABLE_MESSAGE = "سرویس ایمیل موقتاً در دسترس نیست؛ کمی بعد دوباره تلاش کن."
UNVERIFIED_LOGIN_MESSAGE = "ایمیل هنوز تأیید نشده است؛ کد تأیید را وارد کن یا رمز را بازیابی کن."
def _otp_secret_or_503():
    if not otp.secret_configured():
        raise HTTPException(503, SMTP_UNAVAILABLE_MESSAGE)
def _email_service_or_503():
    _otp_secret_or_503()
    if not email_service.is_configured():
        raise HTTPException(503, SMTP_UNAVAILABLE_MESSAGE)
def _hit_ip_limiter(limiter, scope, request: Request):
    if not rate_limit.ENABLED:
        return
    key = rate_limit.ip_key(scope, rate_limit.client_ip(request))
    wait = limiter.retry_after(key)
    if wait:
        raise rate_limit.limit_error(wait)
    limiter.hit(key)
def _code_minutes():
    return max(1, (otp.ttl_seconds() + 59) // 60)
@app.post("/api/auth/register")
def register(p:RegisterInput, request: Request, response: Response):
    if rate_limit.ENABLED:
        key = rate_limit.ip_key("register", rate_limit.client_ip(request))
        wait = rate_limit.register_limiter.retry_after(key)
        if wait:
            raise rate_limit.limit_error(wait)
        rate_limit.register_limiter.hit(key)
    _email_service_or_503()
    email=p.email.lower().strip()
    conn=database.get_connection()
    code = otp_id = None
    try:
        row=conn.execute("SELECT * FROM users WHERE lower(email)=?",(email,)).fetchone()
        if row is None:
            cur=conn.execute(
                "INSERT INTO users(email,name,specialty,password_hash) VALUES(?,?,?,?)",
                (email,p.name.strip(),p.specialty.strip(),pw_hash(p.password)),
            )
            conn.commit()
            code, otp_id, _retry = otp.create_otp(conn, cur.lastrowid, email, otp.PURPOSE_EMAIL_VERIFY)
        elif row["email_verified_at"] is None and row["password_hash"] and verify_password(p.password, row["password_hash"]):
            # Only the holder of the already-chosen registration password may
            # trigger a new verification code; password_hash is never changed here.
            code, otp_id, _retry = otp.create_otp(conn, row["id"], email, otp.PURPOSE_EMAIL_VERIFY)
        if code and otp_id:
            try:
                email_service.send_verification_code(email, code, _code_minutes())
            except email_service.EmailServiceError:
                # An undelivered code must never remain usable.
                otp.invalidate_code(conn, otp_id)
                raise HTTPException(503, SMTP_UNAVAILABLE_MESSAGE)
    finally:
        conn.close()
    response.status_code = 202
    return {"status":"verification_required","message":VERIFY_SENT_MESSAGE}
@app.post("/api/auth/verify-email")
def verify_email(p:VerifyEmailInput, request: Request, response: Response):
    _hit_ip_limiter(rate_limit.otp_verify_limiter, "otp_verify", request)
    _otp_secret_or_503()
    email=p.email.lower().strip()
    conn=database.get_connection()
    try:
        row=conn.execute("SELECT * FROM users WHERE lower(email)=?",(email,)).fetchone()
        if (row is None or row["email_verified_at"] is not None
                or not row["password_hash"] or not verify_password(p.password, row["password_hash"])):
            raise HTTPException(400, "کد تأیید یا اطلاعات ثبت‌نام نامعتبر است.")
        otp_id = otp.verify_code(conn, row["id"], otp.PURPOSE_EMAIL_VERIFY, p.code)
        if not otp_id or not otp.consume_code(conn, otp_id, row["id"], otp.PURPOSE_EMAIL_VERIFY):
            raise HTTPException(400, OTP_GENERIC_INVALID)
        now = otp.utc_now_iso()
        conn.execute("UPDATE users SET email_verified_at=? WHERE id=? AND email_verified_at IS NULL", (now, row["id"]))
        conn.commit()
        otp.invalidate_all_codes(conn, row["id"], otp.PURPOSE_EMAIL_VERIFY)
        token=issue_session(conn,row["id"]); expires=session_expires_at(conn,token)
        conn.commit()
        row=conn.execute("SELECT * FROM users WHERE id=?",(row["id"],)).fetchone()
    finally:
        conn.close()
    security.set_session_cookie(response, request, token, expires)
    return {"user":user_public(row)}
@app.post("/api/auth/verify-email/resend")
def resend_verification(p:ResendVerificationInput, request: Request, response: Response):
    _email_service_or_503()
    _hit_ip_limiter(rate_limit.otp_send_limiter, "otp_send", request)
    email=p.email.lower().strip()
    conn=database.get_connection()
    code = otp_id = None
    try:
        row=conn.execute("SELECT * FROM users WHERE lower(email)=?",(email,)).fetchone()
        if row is not None and row["email_verified_at"] is None:
            code, otp_id, _retry = otp.create_otp(conn, row["id"], email, otp.PURPOSE_EMAIL_VERIFY)
            if code and otp_id:
                try:
                    email_service.send_verification_code(email, code, _code_minutes())
                except email_service.EmailServiceError:
                    otp.invalidate_code(conn, otp_id)
    finally:
        conn.close()
    response.status_code = 202
    return {"status":"verification_required","message":VERIFY_SENT_MESSAGE}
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
    if row["email_verified_at"] is None:
        conn.close()
        raise HTTPException(403, UNVERIFIED_LOGIN_MESSAGE)
    if rate_limit.ENABLED:
        limiter.reset(acct_key)
    token=issue_session(conn,row["id"]); expires=session_expires_at(conn,token); conn.execute("UPDATE users SET last_login_at=CURRENT_TIMESTAMP WHERE id=?",(row["id"],)); conn.commit(); row=conn.execute("SELECT * FROM users WHERE id=?",(row["id"],)).fetchone(); conn.close()
    security.set_session_cookie(response, request, token, expires)
    return {"user":user_public(row)}
# ورود گوگل فقط زمانی واقعاً قابل استفاده است که GOOGLE_CLIENT_ID تنظیم شود؛
# در نبود آن verify_google_credential پاسخ کنترل‌شده 503 می‌دهد و هیچ نشستی ساخته نمی‌شود.
GOOGLE_AUTH_ENABLED = True
GOOGLE_ISSUERS = ("accounts.google.com", "https://accounts.google.com")
# اتصال خودکار صرفاً با تطبیق ایمیل، فقط برای دامنه‌های Gmail مجاز است.
GMAIL_DOMAINS = ("gmail.com", "googlemail.com")

def _is_gmail_address(email: str) -> bool:
    return isinstance(email, str) and email.rsplit("@", 1)[-1] in GMAIL_DOMAINS

async def verify_google_credential(credential: str) -> dict:
    """Verify Google ID token signature, exp, aud, iss, sub and email_verified."""
    client_id=os.getenv("GOOGLE_CLIENT_ID","").strip()
    if not client_id: raise HTTPException(503,"ورود گوگل هنوز در تنظیمات سرور فعال نشده است.")
    def _decode():
        return verify_oauth2_token(credential, request=GoogleRequest(), audience=client_id)
    try:
        info=await asyncio.to_thread(_decode)
    except GoogleTransportError:
        raise HTTPException(503,"سرویس ورود گوگل موقتاً در دسترس نیست؛ کمی بعد دوباره تلاش کن.")
    except HTTPException:
        raise
    except Exception:
        # Includes google.auth / PyJWT signature, audience, issuer and exp errors.
        raise HTTPException(401,"اعتبارسنجی هویت گوگل ناموفق بود.")
    if not isinstance(info, dict):
        raise HTTPException(401,"اعتبارسنجی هویت گوگل ناموفق بود.")
    sub = info.get("sub")
    email = info.get("email")
    if (info.get("aud") != client_id
            or info.get("email_verified") not in (True, "true")
            or info.get("iss") not in GOOGLE_ISSUERS
            or not isinstance(sub, str) or not sub.strip()
            or not isinstance(email, str) or "@" not in email):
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
    if not email or not sub or "@" not in email: raise HTTPException(401,"اطلاعات هویت گوگل ناقص است.")
    if info.get("email_verified") not in (True, "true"):
        raise HTTPException(401,"ایمیل گوگل تأیید نشده است.")
    now=otp.utc_now_iso()
    conn=database.get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        # 1) Existing link by immutable Google subject wins (including relogin
        #    after the user's primary Gmail address has changed).
        row=conn.execute("SELECT * FROM users WHERE google_sub=?",(sub,)).fetchone()
        if row:
            if row["email_verified_at"] is None:
                # A matching google_sub alone never upgrades an unverified row
                # (it could be a legacy pre-hijack victim).
                conn.rollback()
                raise HTTPException(403, UNVERIFIED_LOGIN_MESSAGE)
            uid=row["id"]
        else:
            row=conn.execute("SELECT * FROM users WHERE lower(email)=?",(email,)).fetchone()
            if row:
                if row["email_verified_at"] is None:
                    # Never auto-link/claim an account whose email ownership has
                    # not been proven (pre-hijacking defense).
                    conn.rollback()
                    raise HTTPException(403, UNVERIFIED_LOGIN_MESSAGE)
                if row["google_sub"] is not None:
                    conn.rollback()
                    raise HTTPException(409,"این حساب قبلاً به هویت گوگل دیگری متصل شده است.")
                if not _is_gmail_address(email):
                    # Email-only auto-linking is forbidden for non-Gmail domains
                    # even when the ID token is genuine and email_verified.
                    conn.rollback()
                    raise HTTPException(403,"اتصال خودکار با ایمیل فقط برای حساب‌های Gmail مجاز است؛ برای ورود به این حساب از رمز عبور یا کد ایمیل استفاده کن.")
                cur=conn.execute(
                    "UPDATE users SET google_sub=?, avatar_url=? WHERE id=? AND google_sub IS NULL",
                    (sub, row["avatar_url"] or (info.get("picture") or ""), row["id"]),
                )
                if cur.rowcount!=1:
                    conn.rollback()
                    raise HTTPException(409,"اتصال حساب به گوگل انجام نشد؛ دوباره تلاش کن.")
                uid=row["id"]
            else:
                cur=conn.execute(
                    "INSERT INTO users(email,name,avatar_url,google_sub,email_verified_at) VALUES(?,?,?,?,?)",
                    (email, info.get("name") or email.split("@")[0], info.get("picture") or "", sub, now),
                )
                uid=cur.lastrowid
        token=issue_session(conn,uid); expires=session_expires_at(conn,token)
        row=conn.execute("SELECT * FROM users WHERE id=?",(uid,)).fetchone()
        conn.commit()
    except HTTPException:
        raise
    except Exception:
        conn.rollback(); raise
    finally:
        conn.close()
    security.set_session_cookie(response, request, token, expires)
    return {"user":user_public(row)}
@app.post("/api/auth/password-reset/request")
def password_reset_request(p:PasswordResetRequestInput, request: Request, response: Response):
    _hit_ip_limiter(rate_limit.otp_send_limiter, "otp_send", request)
    response.status_code = 202
    payload = {"ok": True, "message": RESET_REQUEST_MESSAGE}
    email=p.email.lower().strip()
    # Uniform response for existing/non-existing emails (and even when the mail
    # service is temporarily down). No session or account state is disclosed.
    if not otp.secret_configured() or not email_service.is_configured():
        return payload
    conn=database.get_connection()
    try:
        row=conn.execute("SELECT * FROM users WHERE lower(email)=?",(email,)).fetchone()
        if row is not None:
            code, otp_id, _retry = otp.create_otp(conn, row["id"], email, otp.PURPOSE_PASSWORD_RESET)
            if code and otp_id:
                try:
                    email_service.send_password_reset_code(email, code, _code_minutes())
                except email_service.EmailServiceError:
                    otp.invalidate_code(conn, otp_id)
    finally:
        conn.close()
    return payload
@app.post("/api/auth/password-reset/confirm")
def password_reset_confirm(p:PasswordResetConfirmInput, request: Request, response: Response):
    _hit_ip_limiter(rate_limit.otp_verify_limiter, "otp_verify", request)
    _otp_secret_or_503()
    email=p.email.lower().strip()
    generic_error = HTTPException(400, OTP_GENERIC_INVALID)
    conn=database.get_connection()
    try:
        row=conn.execute("SELECT * FROM users WHERE lower(email)=?",(email,)).fetchone()
        if row is None:
            raise generic_error
        otp_id=otp.verify_code(conn,row["id"],otp.PURPOSE_PASSWORD_RESET,p.code)
        if not otp_id or not otp.consume_code(conn, otp_id, row["id"], otp.PURPOSE_PASSWORD_RESET):
            raise generic_error
        new_hash=pw_hash(p.new_password)
        now=otp.utc_now_iso()
        conn.execute("UPDATE users SET password_hash=?, email_verified_at=COALESCE(email_verified_at, ?) WHERE id=?",(new_hash, now, row["id"]))
        # Password recovery revokes every existing session; no new session is
        # issued here, so the user must log in again with the new password.
        conn.execute("DELETE FROM sessions WHERE user_id=?",(row["id"],))
        conn.commit()
        otp.invalidate_all_codes(conn, row["id"])
    finally:
        conn.close()
    security.clear_session_cookie(response, request)
    return {"ok":True}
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
    return (bool(info.get("sub")) and info["sub"] == user["google_sub"]
            and info.get("email_verified") in (True, "true"))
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
CONNECTORS = connector_pipeline.CONNECTORS()
def _opt_int(value):
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None
def _store_item(conn, key, item):
    """سازگاری با فراخوانی قدیمی: یک آیتم خام را از خط لوله‌ی مشترک کانکتور عبور می‌دهد.

    خروجی‌ها همان مقادیر قبلی هستند: new | updated | seen | duplicate | skipped.
    منطق نرمال‌سازی، اعتبارسنجی، حذف تکراری و ذخیره‌سازی در
    ``connectors.pipeline`` متمرکز شده است تا همه‌ی کانکتورها یک قرارداد داشته باشند.
    """
    if not isinstance(item, dict):
        return "skipped"
    title = str(item.get("title") or "").strip()
    url = str(item.get("url") or "").strip()
    if not title or not url:
        return "skipped"
    processed = connector_pipeline.process_items(conn, key, [item])
    result = processed["result"]
    stats = processed["stats"]
    if result.get("items_new"):
        return "new"
    if result.get("items_updated"):
        return "updated" if stats.get("updated") else "seen"
    if result.get("items_skipped"):
        return "duplicate"
    return "skipped"
class SourceToggleInput(BaseModel):
    enabled: bool
class ScheduleUpdateInput(BaseModel):
    schedule_enabled: bool | None = None
    enabled: bool | None = None
    interval_seconds: int | None = None
    limit: int | None = None
    max_days: int | None = None
    max_pages: int | None = None
    detail_limit: int | None = None
    jitter_seconds: int | None = None
    backoff_base_seconds: int | None = None
    backoff_max_seconds: int | None = None
    next_run_at: str | None = None
    consecutive_failures: int | None = None
def _model_updates(model):
    if hasattr(model, "model_dump"):
        return model.model_dump(exclude_unset=True)
    return model.dict(exclude_unset=True)
@app.get("/api/agent/sources")
def agent_sources(user=Depends(admin_user)):
    """فهرست منابع کانکتور (پیاده‌سازی‌شده و بررسی‌شده) همراه وضعیت فعال/غیرفعال و آخرین اجرا."""
    conn = database.get_connection()
    try:
        return connector_pipeline.list_sources(conn)
    finally:
        conn.close()
@app.patch("/api/agent/sources/{source}")
def toggle_agent_source(source: str, p: SourceToggleInput, user=Depends(admin_user)):
    """فعال یا غیرفعال کردن یک کانکتور پیاده‌سازی‌شده (بدون حذف داده‌های قبلی)."""
    conn = database.get_connection()
    try:
        if not connector_pipeline.set_enabled(conn, source, bool(p.enabled)):
            raise HTTPException(404, "منبع پیاده‌سازی‌شده یافت نشد.")
        row = next((x for x in connector_pipeline.list_sources(conn) if x["source"] == source), None)
        return {"ok": True, "source": row}
    finally:
        conn.close()
@app.post("/api/agent/run")
async def run_collectors(source:str="all",demo:bool=False,limit:int=250,max_days:int=21,
                         max_pages:int|None=None,detail_limit:int|None=None,
                         user=Depends(admin_user)):
    """اجرای خط لوله‌ی مشترک کانکتورها؛ خطای هر منبع/آیتم/صفحه ایزوله است.

    پارامترهای limit/max_days/max_pages/detail_limit اعتبارسنجی می‌شوند و
    ``run_source`` آن‌ها را به سقف واقعی هر Connector محدود می‌کند.
    """
    try:
        connector_pipeline.validate_parameter_bounds(
            limit=limit, max_days=max_days, max_pages=max_pages,
            detail_limit=detail_limit,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    run_kwargs = {"detail_limit": detail_limit} if detail_limit is not None else {}
    try:
        run = await connector_pipeline.run_collectors(
            source, demo=demo, limit=limit, max_days=max_days,
            max_pages=max_pages, trigger="api", **run_kwargs
        )
    except KeyError:
        raise HTTPException(400, "منبع نامعتبر است.")
    except PermissionError:
        raise HTTPException(400, "این منبع غیرفعال است.")
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    results = run["results"]
    return {"results": results, "items_found": run["items_found"], "items_new": run["items_new"]}
@app.get("/api/admin/monitoring/summary")
def admin_monitoring_summary(admin=Depends(admin_user)):
    """خلاصه‌ی سلامت مشتق‌شده‌ی همه‌ی منابع (فقط ادمین)."""
    conn = database.get_connection()
    try:
        return monitoring.monitoring_summary(conn)
    finally:
        conn.close()
@app.get("/api/admin/monitoring/sources/{source}")
def admin_monitoring_source(source: str, admin=Depends(admin_user)):
    """جزئیات سلامت یک منبع (فقط ادمین)."""
    conn = database.get_connection()
    try:
        item = monitoring.get_source_health(conn, source)
        if item is None:
            raise HTTPException(404, "منبع یافت نشد.")
        return item
    finally:
        conn.close()
@app.get("/api/admin/monitoring/sources/{source}/runs")
def admin_monitoring_source_runs(source: str, page: int = 1, per_page: int = 20,
                                 limit: int | None = None, offset: int | None = None,
                                 status: str | None = None, trigger: str | None = None,
                                 admin=Depends(admin_user)):
    """تاریخچه‌ی اجرای صفحه‌بندی‌شده‌ی یک منبع (فقط ادمین)."""
    conn = database.get_connection()
    try:
        try:
            data = monitoring.source_run_history(
                conn, source, page=page, per_page=per_page, limit=limit,
                offset=offset, status=status, trigger=trigger,
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        if data is None:
            raise HTTPException(404, "منبع یافت نشد.")
        return data
    finally:
        conn.close()
@app.get("/api/admin/scheduler")
def admin_scheduler_status(admin=Depends(admin_user)):
    """وضعیت Scheduler، زمان اجرای بعدی و تنظیمات هر منبع (فقط ادمین)."""
    conn = database.get_connection()
    try:
        return connector_scheduler.scheduler_status(conn)
    finally:
        conn.close()
@app.get("/api/admin/scheduler/schedules")
def admin_scheduler_schedules(admin=Depends(admin_user)):
    conn = database.get_connection()
    try:
        status = connector_scheduler.scheduler_status(conn)
        return {
            "enabled": status["enabled"],
            "server_time": status["server_time"],
            "next_run_at": status["next_run_at"],
            "sources": status["sources"],
        }
    finally:
        conn.close()
@app.get("/api/admin/scheduler/schedules/{source}")
def admin_scheduler_schedule(source: str, admin=Depends(admin_user)):
    conn = database.get_connection()
    try:
        rows = connector_scheduler.list_schedules(conn)
        row = next((item for item in rows if item["source"] == source), None)
        if row is None:
            raise HTTPException(404, "زمان‌بندی منبع یافت نشد.")
        return row
    finally:
        conn.close()
@app.patch("/api/admin/scheduler/schedules/{source}")
def admin_update_schedule(source: str, p: ScheduleUpdateInput,
                          admin=Depends(admin_user)):
    updates = _model_updates(p)
    conn = database.get_connection()
    try:
        try:
            if not updates:
                rows = connector_scheduler.list_schedules(conn)
                row = next((item for item in rows if item["source"] == source), None)
                if row is None:
                    raise HTTPException(404, "زمان‌بندی منبع یافت نشد.")
                return row
            return connector_scheduler.update_schedule(conn, source, **updates)
        except KeyError:
            raise HTTPException(404, "منبع پیاده‌سازی‌شده یافت نشد.")
        except (connector_scheduler.ScheduleValidationError, ValueError) as exc:
            raise HTTPException(400, str(exc))
    finally:
        conn.close()
@app.post("/api/admin/scheduler/schedules/{source}/enable")
def admin_enable_schedule(source: str, admin=Depends(admin_user)):
    conn = database.get_connection()
    try:
        try:
            return connector_scheduler.set_schedule_enabled(conn, source, True)
        except KeyError:
            raise HTTPException(404, "منبع پیاده‌سازی‌شده یافت نشد.")
        except (connector_scheduler.ScheduleValidationError, ValueError) as exc:
            raise HTTPException(400, str(exc))
    finally:
        conn.close()
@app.post("/api/admin/scheduler/schedules/{source}/disable")
def admin_disable_schedule(source: str, admin=Depends(admin_user)):
    conn = database.get_connection()
    try:
        try:
            return connector_scheduler.set_schedule_enabled(conn, source, False)
        except KeyError:
            raise HTTPException(404, "منبع پیاده‌سازی‌شده یافت نشد.")
        except (connector_scheduler.ScheduleValidationError, ValueError) as exc:
            raise HTTPException(400, str(exc))
    finally:
        conn.close()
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
                  skills_excluded: str = "", exact_skills: bool = False, status: str = "",
                  price_type: str = "", user=Depends(auth_user)):
    """
    پارامترهای قدیمی (state, min_score, search, source, limit, offset) بدون تغییر کار می‌کنند.
    پارامترهای اختیاری: sort, category (چندتا با کاما), skill (چندتا با کاما), budget_min/max (تومان),
    min_fit, max_age_days, max_proposals. مقدار relevance مرتب‌سازی بر پایه‌ی قدرت ارتباط با جست‌وجو است.
    فیلترهای جست‌وجوی زبان طبیعی (همه اختیاری):
    skills_all (همه با هم)، skills_any (یکی کافی است)، skills_excluded (هیچ‌کدام نباشند)
    و exact_skills (فقط تگ رسمی). فیلترهای اختیاری status/price_type نیز روی
    ردیف Canonical یک گروه تکراری اعمال می‌شوند.
    همه‌ی ردیف‌ها با SQL پارامتری خوانده می‌شوند، سپس با منطق مشترک dedup
    گروه‌بندی و یک نماینده‌ی Canonical قطعی برای هر گروه انتخاب می‌شود؛
    فیلترها، total، صفحه‌بندی و facets روی همین نتایج یکتا اعمال می‌شوند.
    شفافیت: هر نتیجه ``match_reasons`` (چرا مرتبط است) و ``match_score`` (۰–۱۰۰، قدرت شاهد) دارد.
    فیلتر بودجه/تعداد پیشنهاد روی ردیفی که آن اطلاعات را ندارد قابل ارزیابی نیست؛
    چنین ردیف‌هایی حذف می‌شوند ولی تعدادشان در ``unevaluated`` گزارش می‌شود.
    """
    limit = max(1, min(limit, 50)); offset = max(0, offset)
    skills = [x.strip() for x in (user["skills"] or "").split(",") if x.strip()]
    keywords = [x.strip() for x in (user["keywords"] or "").split(",") if x.strip()]
    sort = sort if sort in SORT_MODES else "priority"
    wanted_categories = {c for c in _csv(category) if c in categories.SLUGS}
    wanted_statuses = {value.lower() for value in _csv(status)}
    wanted_price_types = {value.lower() for value in _csv(price_type)}
    skill_filters = [x for x in _csv(skill)]
    all_skill_filters = _csv(skills_all)
    any_skill_filters = _csv(skills_any)
    excluded_skill_filters = _csv(skills_excluded)
    placeholders = ",".join("?" for _ in NON_PROJECT_TITLES)
    sql = ("SELECT o.*,COALESCE(s.state,'new') AS user_state FROM opportunities o "
           "LEFT JOIN user_opportunity_states s ON s.opportunity_id=o.id AND s.user_id=? "
           f"WHERE NOT (o.source='parscoders' AND o.title IN ({placeholders}))")
    conn = database.get_connection()
    try:
        rows = conn.execute(sql, [user["id"], *NON_PROJECT_TITLES]).fetchall()
        links = conn.execute(
            "SELECT * FROM opportunity_duplicate_links ORDER BY id"
        ).fetchall()
    finally:
        conn.close()
    groups = connector_dedup.build_groups(rows, links, sort_groups=False)
    canonical_rows = []
    for group in groups:
        representative = connector_dedup.canonical_for_rows(group)
        if representative is not None:
            canonical_rows.append((representative, group))
    search_text = search.strip()
    search_terms = _search_terms(search_text)
    has_skill_terms = any(kind == "skill" for kind, _ in search_terms)
    nl_skill_filters = bool(all_skill_filters or any_skill_filters or excluded_skill_filters)
    wants_reasons = bool(nl_skill_filters or search_terms or skill_filters or wanted_categories)
    results = []
    unevaluated = {"proposal_count": 0, "budget": 0}
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    for r, group in canonical_rows:
        group_sources = {row["source"] for row in group if row["source"]}
        group_states = {_row_user_state(row) for row in group}
        group_user_state, _ = _group_user_state(group, r)
        if source not in ("all", "") and source not in group_sources: continue
        if state != "all" and state not in group_states: continue
        stored_skills = _json_list(r["skills"])
        canonical_skills = _json_list(r["canonical_skills_json"])
        skill_list = canonical_skills if canonical_skills else stored_skills
        stored_category = r["canonical_category"] if "canonical_category" in r.keys() else None
        cat = stored_category if stored_category in categories.SLUGS else categories.classify(
            r["title"], r["description"], skill_list)
        if wanted_categories and cat not in wanted_categories: continue
        if wanted_statuses and _canonical_status(r["source_status"]) not in wanted_statuses: continue
        if wanted_price_types and _canonical_price_type(r["price_type"]) not in wanted_price_types: continue
        budget_low, budget_value = _row_budget_range(r)
        if budget_min is not None and budget_value is not None and budget_value < budget_min: continue
        if budget_max is not None and budget_low is not None and budget_low > budget_max: continue
        ts = _effective_ts(r); eff_age = max(0, (now - ts).days)
        if max_age_days is not None and eff_age > max_age_days: continue
        if max_proposals is not None and r["proposal_count"] is not None and r["proposal_count"] > max_proposals: continue
        # اطلاعات ناموجود با «صفر» یکی نیست: ردیف قابل ارزیابی نیست و شمرده می‌شود.
        budget_unknown = (budget_min is not None or budget_max is not None) and budget_value is None
        proposals_unknown = max_proposals is not None and r["proposal_count"] is None
        skills_meta = _json_list(r["skills_meta_json"])
        source_tags = _row_source_tags(r, skill_list, skills_meta)
        ctx = _make_ctx(r["title"], r["description"], source_tags, meta=skills_meta)
        reasons_match, strengths = [], []
        if skill_filters:
            # فیلتر قدیمی skill همچنان OR است، اما تطبیقش از همان تاکسونومی
            # مشترک (aliasها، شاهد مستقیم/استنتاجی) انجام می‌شود.
            matched_skill_filters = []
            for sk in skill_filters:
                evidence = _skill_filter_evidence(ctx, sk, exact_skills, cat, allow_category=False)
                if evidence:
                    matched_skill_filters.append((sk, evidence))
            if not matched_skill_filters: continue
            for sk, evidence in matched_skill_filters:
                reasons_match.append(_skill_reason(sk, evidence))
        if search_terms:
            # واژه‌ها باید در عنوان/توضیحات/تگ‌ها باشند و ترم‌های مهارتی از
            # تاکسونومی مشترک (شامل alias و استنتاج قطعی) تطبیق داده می‌شوند.
            needs_blob = any(kind == "word" for kind, _ in search_terms)
            skill_blob = categories.normalize(" ".join([
                r["title"] or "", (r["description"] or "")[:700],
                " ".join(str(x) for x in skill_list),
                " ".join(str(x) for x in source_tags),
            ])) if needs_blob else ""
            norm_title = categories.normalize(r["title"] or "")
            title_ctx = None
            term_matches = []
            for term in search_terms:
                if term[0] == "skill":
                    if not _skill_filter_evidence(ctx, term[1], False, "", allow_category=False):
                        term_matches = None; break
                    if title_ctx is None:
                        title_ctx = _make_ctx(r["title"], "", [], meta=[])
                    in_title = _skill_filter_evidence(
                        title_ctx, term[1], False, "", allow_category=False) is not None
                else:
                    if not _contains_term(skill_blob, term[1]):
                        term_matches = None; break
                    in_title = _contains_term(norm_title, term[1])
                term_matches.append((term, in_title))
            if term_matches is None: continue
            for term, in_title in term_matches:
                strength = 1.0 if in_title else 0.55
                strengths.append(strength)
                reasons_match.append({
                    "type": "text", "label": f"عبارت «{term[1]}»",
                    "details": "عنوان پروژه" if in_title else "توضیحات یا تگ‌ها", "strength": round(strength * 100),
                })
        if nl_skill_filters:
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
            skills, keywords, user.get("specialty") or user.get("role") or "", ctx=ctx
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
        results.append({
            "id": r["id"], "source": r["source"], "title": r["title"], "description": r["description"],
            "url": r["url"], "skills": _strip_raw_values(skill_list),
            "skills_meta": _strip_raw_values(skills_meta), "budget": r["budget"],
            "budget_min": r["budget_min"], "budget_max": r["budget_max"], "budget_type": r["budget_type"],
            "price_type": _canonical_price_type(r["price_type"]),
            "price_min_irr": _optional_int(r["price_min_irr"]),
            "price_max_irr": _optional_int(r["price_max_irr"]),
            "currency": _canonical_currency(r["currency"]),
            "price_unit": _canonical_price_unit(r["price_unit"]),
            "status": _canonical_status(r["source_status"]),
            "features": _public_features(r["features_json"]),
            "completeness": _public_completeness(r["completeness_json"]),
            "provenance": _public_provenance(r["provenance_json"]),
            "proposal_count": r["proposal_count"], "proposal_known": r["proposal_count"] is not None,
            "age_days": r["age_days"], "source_created_at": r["source_created_at"], "deadline": r["deadline"],
            "project_type": r["project_type"],
            "score": score, "quality_score": score, "fit_score": components["fit_score"],
            "freshness_score": components["freshness_score"],
            "competition_score": components["competition_score"],
            "score_components": components, "score_reasons": reasons,
            "match_score": match_score, "relevance_score": match_score,
            "match_reasons": reasons_match if wants_reasons else [],
            "user_state": group_user_state, "first_seen_at": r["first_seen_at"],
            "last_seen_at": r["last_seen_at"], "updated_at": r["updated_at"],
            "category": cat, "budget_value": budget_value, "effective_age_days": eff_age,
            "_ts": ts, "_title_hit": title_hit,
            **_dedup_trace_fields(group, r, group_user_state),
        })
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
    """شمارش‌های واقعی برای فیلترها و صفحه‌ی دسته‌بندی‌ها روی نتایج Canonical یکتا.

    همان گروه‌بندی و انتخاب نماینده‌ی مشترک Search/Persistence استفاده می‌شود
    تا هر پروژه‌ی تجمیعی فقط یک بار در total و همه‌ی شمارش‌ها بیاید.
    """
    placeholders = ",".join("?" for _ in NON_PROJECT_TITLES)
    conn = database.get_connection()
    try:
        rows = conn.execute(
            "SELECT o.* FROM opportunities o "
            f"WHERE NOT (o.source='parscoders' AND o.title IN ({placeholders}))",
            NON_PROJECT_TITLES,
        ).fetchall()
        links = conn.execute(
            "SELECT * FROM opportunity_duplicate_links ORDER BY id"
        ).fetchall()
    finally:
        conn.close()
    groups = connector_dedup.build_groups(rows, links, sort_groups=False)
    by_cat, by_source = {}, {}
    with_budget = with_proposals = with_age = 0
    total = 0
    for group in groups:
        r = connector_dedup.canonical_for_rows(group)
        if r is None:
            continue
        total += 1
        stored_skills = _json_list(r["skills"])
        canonical_skills = _json_list(r["canonical_skills_json"])
        skill_list = canonical_skills if canonical_skills else stored_skills
        stored_category = r["canonical_category"]
        cat = stored_category if stored_category in categories.SLUGS else categories.classify(
            r["title"], r["description"], skill_list)
        by_cat[cat] = by_cat.get(cat, 0) + 1
        for src in sorted({row["source"] for row in group if row["source"]}):
            by_source[src] = by_source.get(src, 0) + 1
        budget_low, budget_high = _row_budget_range(r)
        with_budget += 1 if budget_low is not None or budget_high is not None else 0
        with_proposals += 1 if r["proposal_count"] is not None else 0
        with_age += 1 if r["age_days"] is not None else 0
    return {"total": total, "categories": by_cat, "sources": by_source,
            "with_budget": with_budget, "with_proposals": with_proposals, "with_age": with_age}
@app.patch("/api/opportunities/{opp_id}/state")
def update_state(opp_id:int,p:StateUpdate,user=Depends(auth_user)):
    if p.user_state not in ("new","saved","completed","rejected"): raise HTTPException(400,"وضعیت نامعتبر است.")
    conn=database.get_connection()
    try:
        # Lock the write transaction while resolving the shared-project group
        # with the same dedup logic used by Search/Persistence, then update
        # every linked row for this user atomically.
        conn.execute("BEGIN IMMEDIATE")
        rows=conn.execute("SELECT * FROM opportunities ORDER BY id").fetchall()
        links=conn.execute("SELECT * FROM opportunity_duplicate_links ORDER BY id").fetchall()
        groups=connector_dedup.build_groups(rows, links, sort_groups=False)
        group=next((members for members in groups
                    if any(row["id"]==opp_id for row in members)), None)
        if group is None:
            raise HTTPException(404,"فرصت مورد نظر پیدا نشد.")
        group_ids=sorted({int(row["id"]) for row in group})
        for opportunity_id in group_ids:
            conn.execute(
                """INSERT INTO user_opportunity_states
                   (user_id,opportunity_id,state,updated_at)
                   VALUES(?,?,?,CURRENT_TIMESTAMP)
                   ON CONFLICT(user_id,opportunity_id) DO UPDATE SET
                   state=excluded.state,updated_at=CURRENT_TIMESTAMP""",
                (user["id"],opportunity_id,p.user_state),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return {"id":opp_id,"user_state":p.user_state}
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