import hashlib, json, os, re, secrets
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
from connectors import connector_ponisha, connector_karlancer, connector_parscoders

app = FastAPI(title="ProjectX - Freelance Opportunity Radar", version="2.0.0")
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


def _skill_forms(skill):
    normalized = _norm_text(skill)
    return _SKILL_ALIASES.get(normalized, (normalized,))


def _skill_matches(blob, tags, skill, exact=False, detected=None):
    """تطبیق یک مهارت با متن فرصت یا تگ‌های مهارت آن (بدون SQL).

    فقط فیلترهای زبان طبیعی از واژگان گسترده‌ی parser استفاده می‌کنند تا
    امتیازدهی قبلی پروفایل و فیلتر قدیمی ``skill`` بدون تغییر بمانند.
    """
    normalized = _norm_text(skill)
    forms = search_parser.skill_forms(normalized) or _SKILL_ALIASES.get(normalized, (normalized,))
    forms = [categories.normalize(form) for form in forms if form]
    if not forms:
        return False
    if exact:
        return any(tag in forms for tag in tags)
    if any(tag in forms for tag in tags):
        return True
    return search_parser.text_has_skill(blob, normalized, detected)


def score_opportunity(item, skills, keywords, specialty=""):
    """
    Fit score measures project relevance (0-100), not the number of profile skills
    mentioned. Priority then combines fit (75%), freshness (15%), and competition (10%).
    """
    title = _norm_text(item.get("title"))
    description = _norm_text(item.get("description"))
    source_skills = [_norm_text(x) for x in (item.get("skills") or []) if _norm_text(x)]
    full_text = _norm_text(" ".join([title, description, " ".join(source_skills)]))
    profile_skills = [_norm_text(x) for x in skills if _norm_text(x)]
    profile_keywords = [_norm_text(x) for x in keywords if _norm_text(x)]

    matched_skills = []
    skill_weight = 0.0
    for skill in profile_skills:
        forms = _skill_forms(skill)
        tag_match = any(
            _contains_term(tag, form) or _norm_text(tag) in forms
            for tag in source_skills for form in forms
        )
        text_match = any(_contains_term(full_text, form) for form in forms)
        if tag_match or text_match:
            matched_skills.append(skill)
            # Skill tags from the source are stronger evidence than a mention in prose.
            skill_weight += 1.0 if tag_match else 0.8

    # One relevant skill can represent a good match; do not divide by every
    # unrelated skill in the user's profile. Two matches reach the skill cap.
    skill_component = min(65, round(65 * skill_weight / max(1, min(2, len(profile_skills)))))

    matched_keywords = [kw for kw in profile_keywords if _contains_term(full_text, kw)]
    keyword_denominator = max(1, min(3, len(profile_keywords)))
    keyword_component = min(20, round(20 * len(matched_keywords) / keyword_denominator))

    specialty = _norm_text(specialty)
    role_component = 0
    if specialty and specialty not in ("برنامه نویس وب", "برنامه‌نویس وب"):
        role_terms = [x for x in re.split(r"[,،\s]+", specialty) if len(x) >= 2]
        if any(_contains_term(title, x) or _contains_term(description, x) for x in role_terms):
            role_component = 15
    else:
        web_terms = ("react", "javascript", "python", "fastapi", "wordpress", "وردپرس",
                     "وب", "سایت", "برنامه نویس", "برنامه‌نویس", "فروشگاه")
        if any(_contains_term(title, x) for x in web_terms):
            role_component = 15

    fit_score = max(0, min(100, skill_component + keyword_component + role_component))

    age = item.get("age_days")
    if age is None:
        freshness_component = 50
        freshness_detail = "زمان انتشار مشخص نبود؛ امتیاز خنثی."
    elif age <= 1:
        freshness_component, freshness_detail = 100, f"{age} روز"
    elif age <= 3:
        freshness_component, freshness_detail = 90, f"{age} روز"
    elif age <= 7:
        freshness_component, freshness_detail = 75, f"{age} روز"
    elif age <= 14:
        freshness_component, freshness_detail = 50, f"{age} روز"
    elif age <= 21:
        freshness_component, freshness_detail = 25, f"{age} روز"
    else:
        freshness_component, freshness_detail = 0, f"{age} روز"

    proposals = item.get("proposal_count")
    if proposals is None:
        competition_component = 50
        competition_detail = "تعداد پیشنهاد مشخص نبود؛ امتیاز خنثی."
    elif proposals <= 5:
        competition_component, competition_detail = 100, f"{proposals} پیشنهاد؛ رقابت کم"
    elif proposals <= 10:
        competition_component, competition_detail = 80, f"{proposals} پیشنهاد؛ رقابت نسبتاً کم"
    elif proposals <= 20:
        competition_component, competition_detail = 60, f"{proposals} پیشنهاد؛ رقابت متوسط"
    elif proposals <= 40:
        competition_component, competition_detail = 35, f"{proposals} پیشنهاد؛ رقابت بالا"
    else:
        competition_component, competition_detail = 15, f"{proposals} پیشنهاد؛ رقابت بسیار بالا"

    priority_score = round(fit_score * 0.75 + freshness_component * 0.15 + competition_component * 0.10)
    reasons = [
        {"points": skill_component, "label": "تطابق مهارت‌ها (تناسب)", "details": ", ".join(matched_skills) or "مهارتی از پروفایل تطبیق نیافت"},
        {"points": keyword_component, "label": "تطابق کلیدواژه‌ها (تناسب)", "details": ", ".join(matched_keywords) or "کلیدواژه‌ای تطبیق نیافت"},
        {"points": role_component, "label": "تناسب تخصص/عنوان", "details": specialty or "برنامه‌نویسی وب"},
        {"points": freshness_component, "label": "تازگی (اولویت)", "details": freshness_detail},
        {"points": competition_component, "label": "رقابت (اولویت)", "details": competition_detail},
        {"points": 0, "label": "بودجه", "details": item.get("budget") or "بودجه نامشخص؛ در تناسب مهارتی دخالت ندارد"},
    ]
    components = {
        "fit_score": fit_score, "skill_score": skill_component,
        "keyword_score": keyword_component, "role_score": role_component,
        "freshness_score": freshness_component, "competition_score": competition_component,
        "priority_score": priority_score,
        "weights": {"fit": 75, "freshness": 15, "competition": 10},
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

CONNECTORS={"ponisha":connector_ponisha.fetch_projects,"karlancer":connector_karlancer.fetch_projects,"parscoders":connector_parscoders.fetch_projects}
@app.post("/api/agent/run")
async def run_collectors(source:str="all",demo:bool=False,user=Depends(admin_user)):
    selected=list(CONNECTORS) if source=="all" else [source]
    if any(s not in CONNECTORS for s in selected): raise HTTPException(400,"منبع نامعتبر است.")
    overall=[]
    for key in selected:
        if demo and key=="ponisha": items=connector_ponisha.get_demo_projects(); error=""
        else: items,error=await CONNECTORS[key](limit=250,max_days=21)
        conn=database.get_connection(); new=updated=0
        for item in items:
            item.setdefault("source", key)
            item.setdefault("skills", [])
            item.setdefault("budget", "نامشخص")
            item.setdefault("proposal_count", None)
            item.setdefault("age_days", None)
            item.setdefault("source_project_id", item.get("url") or item.get("content_hash"))
            canonical = urlparse(item.get("url") or "")
            item["url"] = canonical._replace(fragment="").geturl()
            if not item.get("title") or not item.get("url"):
                continue

            fingerprint_fields = {
                "title": item.get("title"),
                "description": item.get("description", ""),
                "budget": item.get("budget"),
                "skills": item.get("skills") or [],
                "proposal_count": item.get("proposal_count"),
            }
            item["content_hash"] = hashlib.sha256(
                json.dumps(fingerprint_fields, ensure_ascii=False, sort_keys=True).encode("utf-8")
            ).hexdigest()
            raw_data = item.get("raw_data") or {}
            source_fields = item.get("source_fields") or {}
            raw_json = json.dumps(raw_data, ensure_ascii=False, sort_keys=True)
            fields_json = json.dumps(source_fields, ensure_ascii=False, sort_keys=True)
            old = conn.execute(
                "SELECT id,content_hash FROM opportunities WHERE source=? AND (source_project_id=? OR url=?)",
                (key, item["source_project_id"], item["url"])
            ).fetchone()
            values = (
                item["title"], item.get("description", ""), item["url"],
                json.dumps(item["skills"], ensure_ascii=False), item["budget"],
                item.get("proposal_count"), item.get("age_days"), item["content_hash"],
                raw_json, fields_json, item.get("published_text", ""), item.get("source_updated_at", "")
            )
            if old:
                if old["content_hash"] != item["content_hash"]:
                    conn.execute(
                        """UPDATE opportunities SET title=?,description=?,url=?,skills=?,budget=?,
                        proposal_count=?,age_days=?,content_hash=?,raw_data_json=?,source_fields_json=?,
                        source_last_published_text=?,source_updated_at=?,last_seen_at=CURRENT_TIMESTAMP,
                        updated_at=CURRENT_TIMESTAMP WHERE id=?""",
                        (*values, old["id"])
                    )
                    updated += 1
                else:
                    conn.execute(
                        """UPDATE opportunities SET age_days=?,raw_data_json=?,source_fields_json=?,
                        source_last_published_text=?,source_updated_at=?,last_seen_at=CURRENT_TIMESTAMP
                        WHERE id=?""",
                        (item.get("age_days"), raw_json, fields_json, item.get("published_text", ""),
                         item.get("source_updated_at", ""), old["id"])
                    )
            else:
                conn.execute(
                    """INSERT INTO opportunities(source,source_project_id,title,description,url,skills,
                    budget,proposal_count,age_days,content_hash,raw_data_json,source_fields_json,
                    source_last_published_text,source_updated_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (key, item["source_project_id"], *values)
                )
                new += 1
        status="success" if not error else "warning"
        conn.execute("INSERT INTO agent_runs(source,status,items_found,items_new,items_updated,error_message) VALUES(?,?,?,?,?,?)",(key,status,len(items),new,updated,error)); conn.commit(); conn.close()
        overall.append({"source":key,"status":status,"items_found":len(items),"items_new":new,"items_updated":updated,"error":error})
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


@app.get("/api/opportunities")
def opportunities(state: str = "all", min_score: int = 0, search: str = "", source: str = "all", limit: int = 15, offset: int = 0,
                  sort: str = "priority", category: str = "", skill: str = "", budget_min: int | None = None,
                  budget_max: int | None = None, min_fit: int = 0, max_age_days: int | None = None,
                  max_proposals: int | None = None, skills_all: str = "", skills_any: str = "",
                  skills_excluded: str = "", exact_skills: bool = False, user=Depends(auth_user)):
    """
    پارامترهای قدیمی (state, min_score, search, source, limit, offset) بدون تغییر کار می‌کنند.
    پارامترهای اختیاری جدید: sort, category (چندتا با کاما), skill (چندتا با کاما), budget_min/max (تومان),
    min_fit, max_age_days, max_proposals. بدون این پارامترها رفتار همان رفتار قبلی است (پیش‌فرض sort=priority). مقدار relevance برای جست‌وجو با اولویت عنوان است.

    فیلترهای جست‌وجوی زبان طبیعی (همه اختیاری و سازگار با رفتار قبلی):
    skills_all (همه با هم)، skills_any (یکی کافی است)، skills_excluded (هیچ‌کدام نباشند)
    و exact_skills (تطبیق دقیق نام مهارت به‌جای تطبیق متنی). این‌ها فقط روی همان
    ردیف‌های واکشی‌شده با SQL پارامتری و در پایتون اعمال می‌شوند.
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
    sql = ("SELECT o.*,COALESCE(s.state,'new') AS user_state FROM opportunities o "
           "LEFT JOIN user_opportunity_states s ON s.opportunity_id=o.id AND s.user_id=? WHERE 1=1")
    args = [user["id"]]
    if source != "all": sql += " AND o.source=?"; args.append(source)
    search_text = search.strip()
    if search_text:
        sql += " AND (o.title LIKE ? OR o.description LIKE ? OR o.skills LIKE ?)"
        like = f"%{search_text}%"; args.extend([like, like, like])
    rows = conn.execute(sql, args).fetchall(); results = []
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    norm_search = categories.normalize(search_text)
    for r in rows:
        if state != "all" and r["user_state"] != state: continue
        skill_list = json.loads(r["skills"] or "[]")
        cat = categories.classify(r["title"], r["description"], skill_list)
        if wanted_categories and cat not in wanted_categories: continue
        budget_value = _budget_value(r["budget"])
        if budget_min is not None and (budget_value is None or budget_value < budget_min): continue
        if budget_max is not None and (budget_value is None or budget_value > budget_max): continue
        ts = _effective_ts(r); eff_age = max(0, (now - ts).days)
        if max_age_days is not None and eff_age > max_age_days: continue
        if max_proposals is not None and (r["proposal_count"] is None or r["proposal_count"] > max_proposals): continue
        if skill_filters:
            blob = categories.normalize(" ".join([r["title"] or "", (r["description"] or "")[:700], " ".join(skill_list)]))
            if not any(_contains_term(blob, form) for sk in skill_filters for form in _skill_forms(sk)): continue
        if all_skill_filters or any_skill_filters or excluded_skill_filters:
            skill_blob = categories.normalize(" ".join([r["title"] or "", (r["description"] or "")[:700], " ".join(skill_list)]))
            skill_tags = [categories.normalize(tag) for tag in skill_list if tag]
            detected_skills = search_parser.detect_skills(skill_blob)
            if all_skill_filters and not all(_skill_matches(skill_blob, skill_tags, sk, exact_skills, detected_skills) for sk in all_skill_filters): continue
            if any_skill_filters and not any(_skill_matches(skill_blob, skill_tags, sk, exact_skills, detected_skills) for sk in any_skill_filters): continue
            if excluded_skill_filters and any(_skill_matches(skill_blob, skill_tags, sk, exact_skills, detected_skills) for sk in excluded_skill_filters): continue
        score, reasons, components = score_opportunity(
            {"title": r["title"], "description": r["description"], "skills": skill_list,
             "budget": r["budget"], "proposal_count": r["proposal_count"], "age_days": r["age_days"]},
            skills, keywords, user.get("specialty") or user.get("role") or ""
        )
        if score < min_score or components["fit_score"] < min_fit: continue
        results.append({
            "id": r["id"], "source": r["source"], "title": r["title"], "description": r["description"],
            "url": r["url"], "skills": skill_list, "budget": r["budget"],
            "proposal_count": r["proposal_count"], "age_days": r["age_days"],
            "score": score, "fit_score": components["fit_score"],
            "freshness_score": components["freshness_score"],
            "competition_score": components["competition_score"],
            "score_components": components, "score_reasons": reasons,
            "user_state": r["user_state"], "first_seen_at": r["first_seen_at"],
            "last_seen_at": r["last_seen_at"], "updated_at": r["updated_at"],
            "category": cat, "budget_value": budget_value, "effective_age_days": eff_age,
            "_ts": ts, "_title_hit": bool(norm_search and norm_search in categories.normalize(r["title"])),
        })
    conn.close()
    if sort == "fit":
        results.sort(key=lambda x: (x["fit_score"], x["score"], x["id"]), reverse=True)
    elif sort == "priority":
        results.sort(key=lambda x: (x["score"], x["id"]), reverse=True)
    elif sort == "newest":
        results.sort(key=lambda x: (x["_ts"], x["id"]), reverse=True)
    elif sort == "competition":
        # فقط فرصت‌هایی که تعداد پیشنهاد معتبر دارند مقایسه می‌شوند؛ نامشخص‌ها به انتها می‌روند
        results.sort(key=lambda x: (x["proposal_count"] is None, x["proposal_count"] if x["proposal_count"] is not None else 0, -x["score"], -x["id"]))
    else:  # relevance: بدون جست‌وجو همان امتیاز اولویت؛ با جست‌وجو، تطبیق در عنوان جلوتر است
        results.sort(key=lambda x: (x["_title_hit"], x["score"], x["id"]), reverse=True)
    for item in results:
        item.pop("_ts", None); item.pop("_title_hit", None)
    return {"items": results[offset:offset + limit], "total": len(results), "limit": limit, "offset": offset, "has_more": offset + limit < len(results)}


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
