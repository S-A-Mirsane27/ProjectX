"""Safely migrate the previous ProjectX SQLite database to the v2 schema.
Run from backend: python migrate_legacy.py path/to/old/projectx.db
Creates a timestamped backup before replacing anything.
"""
import hashlib, json, os, shutil, sqlite3, sys, tempfile
from datetime import datetime
from pathlib import Path

if len(sys.argv)<2:
    raise SystemExit("Usage: python migrate_legacy.py <old_projectx.db>")
old=Path(sys.argv[1]).resolve()
if not old.exists(): raise SystemExit(f"Database not found: {old}")
backup=old.with_name(f"{old.stem}.backup-{datetime.now().strftime('%Y%m%d-%H%M%S')}{old.suffix}")
shutil.copy2(old,backup)
fd,tmpname=tempfile.mkstemp(prefix="projectx-v2-",suffix=".db",dir=str(old.parent)); os.close(fd); tmp=Path(tmpname)
os.environ["PROJECTX_DB_PATH"]=str(tmp)
os.environ.setdefault("PROJECTX_ADMIN_EMAIL","")
sys.path.insert(0,str(Path(__file__).resolve().parent))
import database
database.init_db()
src=sqlite3.connect(old); src.row_factory=sqlite3.Row; dst=database.get_connection()
def tables(c): return {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
def get(row,key,default=None): return row[key] if key in row.keys() and row[key] is not None else default
source_tables=tables(src)
if "opportunities" in source_tables:
    for r in src.execute("SELECT * FROM opportunities"):
        url=get(r,"url",""); source=get(r,"source","ponisha") or "ponisha"; title=get(r,"title","فرصه بدون عنوان")
        if "/demo-" in url or "نمونه آزمایشی" in title: continue
        if not url: url=f"legacy://{source}/{get(r,'id',0)}"
        skills=get(r,"skills","[]") or "[]"
        try: skills=json.dumps(json.loads(skills),ensure_ascii=False)
        except Exception: skills=json.dumps([],ensure_ascii=False)
        proposal=get(r,"proposal_count",None)
        if proposal==0: proposal=None # legacy scraper used zero to mean unknown
        desc=get(r,"description","") or ""; budget=get(r,"budget","نامشخص") or "نامشخص"
        digest=hashlib.sha256(json.dumps({"title":title,"description":desc,"budget":budget,"skills":skills,"proposal_count":proposal},ensure_ascii=False,sort_keys=True).encode()).hexdigest()
        try:
            dst.execute("INSERT INTO opportunities(id,source,source_project_id,title,description,url,skills,budget,proposal_count,content_hash,first_seen_at,last_seen_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",(get(r,"id"),source,url,title,desc,url,skills,budget,proposal,digest,get(r,"first_seen_at") or datetime.now().isoformat(timespec="seconds"),get(r,"last_seen_at") or datetime.now().isoformat(timespec="seconds")))
        except sqlite3.IntegrityError: pass
if "users" in source_tables:
    for r in src.execute("SELECT * FROM users"):
        email=get(r,"email","").lower().strip()
        if not email: continue
        try:
            google_sub=get(r,"google_sub","") or None
            created_at=get(r,"created_at") or datetime.now().isoformat(timespec="seconds")
            dst.execute("INSERT INTO users(id,email,name,specialty,avatar_url,google_sub,password_hash,account_role,skills,keywords,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",(get(r,"id"),email,get(r,"name","کاربر ProjectX"),get(r,"role",get(r,"specialty","برنامه‌نویس وب")),get(r,"avatar_url",""),google_sub,"", "user",get(r,"skills","React,Python,FastAPI,WordPress,JavaScript"),get(r,"keywords","وب,سایت,داشبورد,فروشگاه,API"),created_at))
        except sqlite3.IntegrityError: pass
if "user_opportunity_states" in source_tables:
    valid_opp_ids={x[0] for x in dst.execute("SELECT id FROM opportunities")}
    for r in src.execute("SELECT * FROM user_opportunity_states"):
        if get(r,"opportunity_id") not in valid_opp_ids: continue
        try: dst.execute("INSERT INTO user_opportunity_states(user_id,opportunity_id,state,updated_at) VALUES(?,?,?,?)",(get(r,"user_id"),get(r,"opportunity_id"),get(r,"state","new"),get(r,"updated_at")))
        except sqlite3.IntegrityError: pass
if "agent_runs" in source_tables:
    for r in src.execute("SELECT * FROM agent_runs"):
        dst.execute("INSERT INTO agent_runs(source,status,items_found,items_new,error_message,created_at) VALUES(?,?,?,?,?,?)",(get(r,"source","legacy"),get(r,"status","unknown"),get(r,"items_found",0),get(r,"items_new",0),get(r,"error_message",""),get(r,"created_at","CURRENT_TIMESTAMP")))
dst.commit(); dst.close(); src.close()
# Remove transient SQLite journal files before atomically replacing the DB.
for suffix in ("-wal","-shm"):
    Path(str(tmp)+suffix).unlink(missing_ok=True)
os.replace(old,backup)
os.replace(tmp,old)
print(f"Migration complete. New DB: {old}\nBackup: {backup}\nMigrated users must set a password via future password reset or use Google sign-in.")
