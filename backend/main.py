import hashlib, json, os, re, secrets
from pathlib import Path
from dotenv import load_dotenv
load_dotenv(Path(__file__).resolve().parents[1] / ".env")
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse
import httpx
from fastapi import FastAPI, HTTPException, Depends, Header
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, EmailStr, Field
import database
from connectors import connector_ponisha, connector_karlancer, connector_parscoders

app = FastAPI(title="ProjectX - Freelance Opportunity Radar", version="2.0.0")
allowed_origins = [x.strip() for x in os.getenv("PROJECTX_ALLOWED_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",") if x.strip()]
app.add_middleware(CORSMiddleware, allow_origins=allowed_origins, allow_credentials=True, allow_methods=["GET","POST","PATCH","DELETE"], allow_headers=["Authorization","Content-Type"])

@app.on_event("startup")
def startup(): database.init_db()

class RegisterInput(BaseModel):
    email: EmailStr
    name: str = Field(min_length=2, max_length=80)
    password: str = Field(min_length=10, max_length=128)
    specialty: str = Field(default="برنامه‌نویس وب", max_length=100)
class LoginInput(BaseModel): email: EmailStr; password: str
class GoogleAuthInput(BaseModel): credential: str
class PasswordSetInput(BaseModel): password: str = Field(min_length=10, max_length=128)
class ProfileUpdateInput(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    specialty: str = Field(default="برنامه‌نویس وب", max_length=100)
    skills: str = Field(max_length=2000)
    keywords: str = Field(max_length=2000)
class StateUpdate(BaseModel): user_state: str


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
def issue_session(conn, user_id: int) -> str:
    token = secrets.token_urlsafe(40)
    expires = (datetime.now(timezone.utc) + timedelta(days=14)).isoformat()
    conn.execute("INSERT INTO sessions(token_hash,user_id,expires_at) VALUES(?,?,?)", (token_hash(token), user_id, expires))
    return token
def user_public(row):
    return {"id":row["id"],"email":row["email"],"name":row["name"],"role":row["specialty"],"specialty":row["specialty"],"avatar_url":row["avatar_url"],"skills":row["skills"],"keywords":row["keywords"],"account_role":row["account_role"],"created_at":row["created_at"]}
def auth_user(authorization: str | None = Header(default=None)):
    if not authorization or not authorization.lower().startswith("bearer "): raise HTTPException(401,"برای ادامه وارد حساب کاربری شو.")
    token=authorization.split(" ",1)[1].strip()
    conn=database.get_connection()
    row=conn.execute("SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=? AND s.expires_at>?",(token_hash(token),datetime.now(timezone.utc).isoformat())).fetchone()
    conn.close()
    if not row: raise HTTPException(401,"نشست منقضی یا نامعتبر است؛ دوباره وارد شو.")
    return dict(row)
def admin_user(user=Depends(auth_user)):
    if user.get("account_role") != "admin": raise HTTPException(403,"دسترسی مدیر لازم است.")
    return user

def score_opportunity(item, skills, keywords):
    score=0; reasons=[]
    blob=f"{item.get('title','')} {item.get('description','')} {' '.join(item.get('skills') or [])}".casefold()
    matched=[s for s in skills if s and s.casefold() in blob]
    if matched:
        pts=min(50,len(matched)*15); score+=pts; reasons.append({"points":pts,"label":"تطابق مهارت","details":", ".join(matched)})
    matched_kw=[k for k in keywords if k and k.casefold() in blob]
    if matched_kw:
        pts=min(20,len(matched_kw)*5); score+=pts; reasons.append({"points":pts,"label":"تطابق کلیدواژه","details":", ".join(matched_kw)})
    if item.get("budget") and item["budget"]!="نامشخص": score+=10; reasons.append({"points":10,"label":"بودجه اعلام شده","details":"بودجه در منبع درج شده است"})
    proposals=item.get("proposal_count")
    if proposals is not None:
        if proposals<=5: score+=15; reasons.append({"points":15,"label":"رقابت کم","details":f"{proposals} پیشنهاد"})
        elif proposals<=12: score+=8; reasons.append({"points":8,"label":"رقابت متوسط","details":f"{proposals} پیشنهاد"})
        else: reasons.append({"points":0,"label":"رقابت بالا","details":f"{proposals} پیشنهاد"})
    else: reasons.append({"points":0,"label":"تعداد پیشنهاد نامشخص","details":"در امتیاز رقابت لحاظ نشده است"})
    age=item.get("age_days")
    if age is not None and age<=7: score+=5; reasons.append({"points":5,"label":"فرصت تازه","details":f"{age} روز قبل"})
    return min(100,score), reasons

@app.get("/api/health")
def health():
    try:
        c=database.get_connection(); c.execute("SELECT 1").fetchone(); c.close(); db="connected"
    except Exception: db="error"
    return {"status":"ok" if db=="connected" else "degraded","project":"ProjectX","database":db,"sources":["ponisha","karlancer","parscoders"]}

@app.post("/api/auth/register")
def register(p:RegisterInput):
    email=p.email.lower().strip(); conn=database.get_connection()
    if conn.execute("SELECT 1 FROM users WHERE email=?",(email,)).fetchone(): conn.close(); raise HTTPException(409,"این ایمیل قبلاً ثبت شده است.")
    cur=conn.execute("INSERT INTO users(email,name,specialty,password_hash) VALUES(?,?,?,?)",(email,p.name.strip(),p.specialty.strip(),pw_hash(p.password)))
    uid=cur.lastrowid; admin_email=os.getenv("PROJECTX_ADMIN_EMAIL","").strip().lower();
    if admin_email and email==admin_email: conn.execute("UPDATE users SET account_role='admin' WHERE id=?",(uid,))
    token=issue_session(conn,uid); conn.commit(); row=conn.execute("SELECT * FROM users WHERE id=?",(uid,)).fetchone(); conn.close()
    return {"user":user_public(row),"access_token":token,"token_type":"bearer"}
@app.post("/api/auth/login")
def login(p:LoginInput):
    conn=database.get_connection(); row=conn.execute("SELECT * FROM users WHERE lower(email)=?",(p.email.lower(),)).fetchone()
    if not row or not row["password_hash"] or not verify_password(p.password,row["password_hash"]): conn.close(); raise HTTPException(401,"ایمیل یا رمز عبور اشتباه است.")
    token=issue_session(conn,row["id"]); conn.execute("UPDATE users SET last_login_at=CURRENT_TIMESTAMP WHERE id=?",(row["id"],)); conn.commit(); row=conn.execute("SELECT * FROM users WHERE id=?",(row["id"],)).fetchone(); conn.close()
    return {"user":user_public(row),"access_token":token,"token_type":"bearer"}
@app.post("/api/auth/google")
async def google_auth(p:GoogleAuthInput):
    client_id=os.getenv("GOOGLE_CLIENT_ID","").strip()
    if not client_id: raise HTTPException(503,"ورود گوگل هنوز در تنظیمات سرور فعال نشده است.")
    async with httpx.AsyncClient(timeout=10) as client: resp=await client.get("https://oauth2.googleapis.com/tokeninfo",params={"id_token":p.credential})
    if resp.status_code!=200: raise HTTPException(401,"توکن گوگل معتبر نیست.")
    info=resp.json()
    if info.get("aud")!=client_id or info.get("email_verified") not in (True,"true") or info.get("iss") not in ("accounts.google.com","https://accounts.google.com"):
        raise HTTPException(401,"اعتبارسنجی هویت گوگل ناموفق بود.")
    email=(info.get("email") or "").lower().strip(); sub=info.get("sub")
    if not email or not sub: raise HTTPException(401,"اطلاعات هویت گوگل ناقص است.")
    conn=database.get_connection(); row=conn.execute("SELECT * FROM users WHERE email=? OR google_sub=?",(email,sub)).fetchone()
    if row: conn.execute("UPDATE users SET google_sub=?,avatar_url=? WHERE id=?",(sub,info.get("picture") or row["avatar_url"],row["id"])); uid=row["id"]
    else: uid=conn.execute("INSERT INTO users(email,name,avatar_url,google_sub) VALUES(?,?,?,?)",(email,info.get("name") or email.split("@")[0],info.get("picture") or "",sub)).lastrowid
    token=issue_session(conn,uid); conn.commit(); row=conn.execute("SELECT * FROM users WHERE id=?",(uid,)).fetchone(); conn.close()
    return {"user":user_public(row),"access_token":token,"token_type":"bearer"}
@app.post("/api/auth/logout")
def logout(user=Depends(auth_user), authorization: str=Header(...)):
    token=authorization.split(" ",1)[1]; conn=database.get_connection(); conn.execute("DELETE FROM sessions WHERE token_hash=?",(token_hash(token),)); conn.commit(); conn.close(); return {"ok":True}

@app.post("/api/auth/set-password")
def set_password(p:PasswordSetInput,user=Depends(auth_user)):
    conn=database.get_connection(); conn.execute("UPDATE users SET password_hash=? WHERE id=?",(pw_hash(p.password),user["id"])); conn.commit(); conn.close(); return {"ok":True}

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
            item.setdefault("source",key); item.setdefault("skills",[]); item.setdefault("budget","نامشخص"); item.setdefault("proposal_count",None)
            item.setdefault("source_project_id",item.get("url") or item.get("content_hash"))
            canonical=urlparse(item["url"]); item["url"]=canonical._replace(fragment="").geturl()
            item["content_hash"]=hashlib.sha256(json.dumps({k:item.get(k) for k in ("title","description","budget","skills","proposal_count")},ensure_ascii=False,sort_keys=True).encode()).hexdigest()
            old=conn.execute("SELECT id,content_hash FROM opportunities WHERE source=? AND (source_project_id=? OR url=?)",(key,item["source_project_id"],item["url"])).fetchone()
            values=(item["title"],item.get("description",""),item["url"],json.dumps(item["skills"],ensure_ascii=False),item["budget"],item.get("proposal_count"),item.get("age_days"),item["content_hash"])
            if old:
                if old["content_hash"]!=item["content_hash"]:
                    conn.execute("UPDATE opportunities SET title=?,description=?,url=?,skills=?,budget=?,proposal_count=?,age_days=?,content_hash=?,last_seen_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP WHERE id=?",(*values,old["id"])); updated+=1
                else: conn.execute("UPDATE opportunities SET last_seen_at=CURRENT_TIMESTAMP WHERE id=?",(old["id"],))
            else:
                conn.execute("INSERT INTO opportunities(source,source_project_id,title,description,url,skills,budget,proposal_count,age_days,content_hash) VALUES(?,?,?,?,?,?,?,?,?,?)",(key,item["source_project_id"],*values)); new+=1
        status="success" if not error else "warning"
        conn.execute("INSERT INTO agent_runs(source,status,items_found,items_new,items_updated,error_message) VALUES(?,?,?,?,?,?)",(key,status,len(items),new,updated,error)); conn.commit(); conn.close()
        overall.append({"source":key,"status":status,"items_found":len(items),"items_new":new,"items_updated":updated,"error":error})
    return {"results":overall,"items_found":sum(x["items_found"] for x in overall),"items_new":sum(x["items_new"] for x in overall)}

@app.get("/api/opportunities")
def opportunities(state:str="all",min_score:int=0,search:str="",source:str="all",limit:int=15,offset:int=0,user=Depends(auth_user)):
    limit=max(1,min(limit,50)); offset=max(0,offset); conn=database.get_connection()
    skills=[x.strip() for x in (user["skills"] or "").split(",") if x.strip()]; keywords=[x.strip() for x in (user["keywords"] or "").split(",") if x.strip()]
    sql="SELECT o.*,COALESCE(s.state,'new') AS user_state FROM opportunities o LEFT JOIN user_opportunity_states s ON s.opportunity_id=o.id AND s.user_id=? WHERE 1=1"; args=[user["id"]]
    if source!="all": sql+=" AND o.source=?"; args.append(source)
    if search.strip(): sql+=" AND (o.title LIKE ? OR o.description LIKE ? OR o.skills LIKE ?)"; like=f"%{search.strip()}%"; args.extend([like,like,like])
    rows=conn.execute(sql,args).fetchall(); total=len(rows); results=[]
    for r in rows:
        if state!="all" and r["user_state"]!=state: continue
        skill_list=json.loads(r["skills"] or "[]")
        score,reasons=score_opportunity({"title":r["title"],"description":r["description"],"skills":skill_list,"budget":r["budget"],"proposal_count":r["proposal_count"],"age_days":r["age_days"]},skills,keywords)
        if score<min_score: continue
        results.append({"id":r["id"],"source":r["source"],"title":r["title"],"description":r["description"],"url":r["url"],"skills":skill_list,"budget":r["budget"],"proposal_count":r["proposal_count"],"age_days":r["age_days"],"score":score,"score_reasons":reasons,"user_state":r["user_state"],"first_seen_at":r["first_seen_at"],"last_seen_at":r["last_seen_at"],"updated_at":r["updated_at"]})
    conn.close(); results.sort(key=lambda x:(x["score"],x["id"]),reverse=True)
    return {"items":results[offset:offset+limit],"total":len(results),"limit":limit,"offset":offset,"has_more":offset+limit<len(results)}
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
    counts={"users":conn.execute("SELECT COUNT(*) FROM users").fetchone()[0],"opportunities":conn.execute("SELECT COUNT(*) FROM opportunities").fetchone()[0],"runs":conn.execute("SELECT COUNT(*) FROM agent_runs").fetchone()[0],"saved":conn.execute("SELECT COUNT(*) FROM user_opportunity_states WHERE state='saved'").fetchone()[0]}
    recent=conn.execute("SELECT * FROM agent_runs ORDER BY created_at DESC LIMIT 15").fetchall(); sources=conn.execute("SELECT source,COUNT(*) AS count,MAX(last_seen_at) AS last_seen FROM opportunities GROUP BY source").fetchall(); conn.close()
    return {"counts":counts,"users":[dict(x) for x in users],"recent_runs":[dict(x) for x in recent],"sources":[dict(x) for x in sources]}
@app.get("/api/admin/opportunities")
def admin_opportunities(admin=Depends(admin_user)):
    conn=database.get_connection(); rows=conn.execute("SELECT id,source,title,url,budget,proposal_count,first_seen_at,last_seen_at FROM opportunities ORDER BY last_seen_at DESC LIMIT 300").fetchall(); conn.close(); return [dict(x) for x in rows]
@app.post("/api/admin/audit")
def audit(action:str,target:str="",details:str="",admin=Depends(admin_user)):
    conn=database.get_connection(); conn.execute("INSERT INTO admin_audit(admin_user_id,action,target,details) VALUES(?,?,?,?)",(admin["id"],action[:100],target[:200],details[:1000])); conn.commit(); conn.close(); return {"ok":True}
