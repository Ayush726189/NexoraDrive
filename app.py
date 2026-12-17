"""NEXORA CENTER - self-hosted personal cloud storage (Flask + SQLite, files on local disk)."""
import os, re, sys, json, hashlib, sqlite3, uuid, secrets, time, shutil, mimetypes, zipfile, tempfile
from datetime import datetime, timedelta
from functools import wraps
from flask import (Flask, g, request, session, redirect, url_for, render_template,
                   flash, abort, send_file, jsonify)
from markupsafe import Markup, escape
from jinja2 import pass_context
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

BASE = os.path.dirname(os.path.abspath(__file__))
STORAGE = os.environ.get("NEXORA_STORAGE", os.path.join(BASE, "storage"))   # private, never served
DB_PATH = os.environ.get("NEXORA_DB", os.path.join(BASE, "data", "nexora.db"))
GB = 1024 ** 3
MAX_UPLOAD = int(os.environ.get("NEXORA_MAX_UPLOAD_MB", "2048")) * 1024 * 1024
TRASH_DAYS = int(os.environ.get("NEXORA_TRASH_DAYS", "30"))
os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
os.makedirs(os.path.join(STORAGE, "users"), exist_ok=True)

app = Flask(__name__)
app.config['JSON_AS_ASCII'] = False
app.config.update(MAX_CONTENT_LENGTH=MAX_UPLOAD, SESSION_COOKIE_HTTPONLY=True,
                  SESSION_COOKIE_SAMESITE="Lax",
                  SESSION_COOKIE_SECURE=os.environ.get("NEXORA_HTTPS", "0") == "1",
                  PERMANENT_SESSION_LIFETIME=timedelta(days=30),  # "Remember me" max; inactivity still enforced below
                  SESSION_REFRESH_EACH_REQUEST=True)
_kf = os.path.join(os.path.dirname(DB_PATH), "secret.key")
if not os.path.exists(_kf):
    open(_kf, "w").write(secrets.token_hex(32)); os.chmod(_kf, 0o600)
app.secret_key = os.environ.get("SECRET_KEY") or open(_kf).read()


# ---------- Currency display (symbol is DISPLAY ONLY; amounts/codes stay unchanged) ----------
CURRENCY_DEFAULTS = {
    "currency_symbol": "â‚¹",
    "currency_code": "INR",
    "currency_position": "before",   # before | after
    "currency_thousands": ",",
    "currency_decimal": ".",
    "currency_decimals": "0",
}

# Common mojibake forms of â‚¹ and other currency symbols that appear when UTF-8
# bytes are mis-decoded as Latin-1/Windows-1252 (and sometimes re-encoded again).
_MOJIBAKE_MAP = (
    ("Ã¢â€šÂ¹", "â‚¹"),
    ("Ã¢\x82Â¹", "â‚¹"),
    ("ÃƒÂ¢Ã¢â‚¬Å¡Ã‚Â¹", "â‚¹"),
    ("ÃƒÂ¢Ã¢â‚¬Å¡Ã‚", "â‚¹"),
    ("Ã¯Â¿Â½", "â‚¹"),
    ("Ã¢â€šÂ¬", "â‚¬"),
    ("Ã‚Â£", "Â£"),
    ("Ã‚Â¥", "Â¥"),
    ("Ã‚$", "$"),
)

def _currency_cfg(site=None):
    """Read currency display settings (live). Safe defaults if missing."""
    try:
        s = site if isinstance(site, dict) else S(True)
    except Exception:
        s = {}
    sym = str(s.get("currency_symbol") or CURRENCY_DEFAULTS["currency_symbol"])[:16]
    code = str(s.get("currency_code") or CURRENCY_DEFAULTS["currency_code"])[:8]
    pos = str(s.get("currency_position") or "before").lower()
    if pos not in ("before", "after"):
        pos = "before"
    thou = str(s.get("currency_thousands") if s.get("currency_thousands") is not None else ",")
    if thou not in (",", ".", " ", "'", ""):
        thou = ","
    dec = str(s.get("currency_decimal") or ".")
    if dec not in (".", ","):
        dec = "."
    try:
        places = int(s.get("currency_decimals") or 0)
    except (TypeError, ValueError):
        places = 0
    places = max(0, min(4, places))
    return {"symbol": sym, "code": code, "position": pos, "thousands": thou, "decimal": dec, "decimals": places}


def _repair_mojibake(s):
    """Fix common UTF-8 / Latin-1 double-encoding artifacts in price text."""
    if not s:
        return s
    for bad, good in _MOJIBAKE_MAP:
        if bad in s:
            s = s.replace(bad, good)
    # Generic Latin-1 reinterpretation when still looking corrupted
    if any(ch in s for ch in ("Ã¢", "Ã‚", "Ãƒ", "Ã¯")):
        try:
            repaired = s.encode("latin-1", errors="ignore").decode("utf-8", errors="ignore")
            if repaired and repaired != s:
                s = repaired
                for bad, good in _MOJIBAKE_MAP:
                    if bad in s:
                        s = s.replace(bad, good)
        except Exception:
            pass
    return s


def _extract_number(text):
    """Pull a float from free-form price text. Returns None if no digits."""
    if text is None:
        return None
    s = _repair_mojibake(str(text).strip())
    if not s:
        return None
    # Normalize European-style 1.000,50 -> 1000.50
    if re.search(r"\d+\.\d{3},\d+", s):
        s = s.replace(".", "").replace(",", ".")
    elif re.search(r"\d+,\d{3}\.\d+", s):
        s = s.replace(",", "")
    elif "," in s and "." not in s and re.search(r",\d{1,2}$", s):
        s = s.replace(",", ".")
    num = re.sub(r"[^\d.]", "", s)
    if not num:
        return None
    try:
        return float(num)
    except ValueError:
        return None


def format_amount(value, site=None):
    """Format a pure number with configured separators and currency symbol.

    Display-only. Does not convert currencies or change stored amounts.
    """
    cfg = _currency_cfg(site)
    try:
        v = float(value)
    except (TypeError, ValueError):
        v = 0.0
    places = cfg["decimals"]
    # When places=0 and value is whole, show no decimals; otherwise respect places
    if places == 0 and abs(v - round(v)) < 1e-9:
        core = f"{int(round(v)):,}"
    else:
        core = f"{v:,.{places}f}"
    # Python uses , and . ; remap to configured separators
    if cfg["thousands"] != "," or cfg["decimal"] != ".":
        core = core.replace(",", "\0").replace(".", cfg["decimal"]).replace("\0", cfg["thousands"])
    sym = cfg["symbol"]
    if not sym:
        return core
    if cfg["position"] == "after":
        # Space before multi-char codes (AED, USD, NEX); tight for single symbols
        gap = " " if len(sym) > 1 else ""
        return f"{core}{gap}{sym}"
    gap = " " if len(sym) > 1 else ""
    return f"{sym}{gap}{core}"


def fmt_price(text, site=None):
    """Central currency formatter used by templates and API responses.

    - Repairs historical mojibake (Ã¢â€šÂ¹, ÃƒÂ¢Ã¢â‚¬Å¡Ã‚Â¹, etc.)
    - Strips any existing currency tokens and re-applies the *current*
      admin-configured display symbol / separators / position
    - Never changes numeric values stored in the database
    """
    if text is None or str(text).strip() == "":
        return format_amount(0, site)
    s = _repair_mojibake(str(text).strip())
    # If it already looks like pure text with no digits, leave it
    v = _extract_number(s)
    if v is None:
        return s
    return format_amount(v, site)


def currency_symbol(site=None):
    """Shortcut for templates that only need the symbol character/string."""
    return _currency_cfg(site)["symbol"]

ALLOWED = {"pdf","doc","docx","xls","xlsx","ppt","pptx","txt","csv","jpg","jpeg","png","gif","mp4","mp3","zip","rar"}
SIGS = {"pdf":[b"%PDF"],"png":[b"\x89PNG"],"gif":[b"GIF8"],"jpg":[b"\xff\xd8\xff"],"jpeg":[b"\xff\xd8\xff"],
        "rar":[b"Rar!"],"zip":[b"PK"],"docx":[b"PK"],"xlsx":[b"PK"],"pptx":[b"PK"],
        "doc":[b"\xd0\xcf\x11\xe0"],"xls":[b"\xd0\xcf\x11\xe0"],"ppt":[b"\xd0\xcf\x11\xe0"],"mp3":[b"ID3",b"\xff\xfb",b"\xff\xf3",b"\xff\xf2"]}

DEFAULTS = {
 "site_name":"NEXORA CENTER", "hero_title":"YOUR DATA. YOUR CLOUD. YOUR CONTROL.",
 "hero_intro":"Welcome to NEXORA CENTER, your personal digital storage platform. Securely store, organize and access your important files, photos, videos and documents from one convenient place.",
 "hero_sub":"Start for free and upgrade whenever you need more space.",
 "cta_free":"CLAIM FREE PLAN","cta_pro":"EXPLORE PRO PLAN",
 "primary":"#2f6bff","secondary":"#8b3dff","bg":"#070b1f","theme":"dark",
 "features":"Secure Personal Storage|Every user gets a private, isolated space.\nFast File Uploads|Upload many files at once.\nEasy File Downloads|Download originals anytime.\nSmart File Organization|Folders, search and favorites.\nPrivate User Accounts|Your files are only yours.\nPowerful File Management|Rename, move, restore, delete.",
 "steps":"Create an account\nChoose a storage plan\nUpload your files\nManage your data anytime",
 "security":"Passwords are hashed, sessions are HTTP-only, files live on private server disk and every download is ownership-checked.",
 "faq":"Is the Free plan really free?|Yes. 20 GB with no payment.\nWhere are my files stored?|On the owner's own server disk, never on third-party clouds.",
 "about":"NEXORA CENTER is an independent, self-hosted storage platform.",
 "contact":"support@example.com", "footer":"Â© NEXORA CENTER. All rights reserved.",
 "maintenance":"0", "registration_open":"1",
 "seo_title":"", "seo_desc":"Self-hosted personal cloud storage.", "seo_keywords":"cloud storage, self-hosted, files",
 "radius":"16", "font":"system", "font_size":"16", "spacing":"40",
 "max_upload_mb":"2048", "allowed_types":",".join(sorted(ALLOWED)), "trash_days":"30", "session_hours":"8", "backup_keep":"5",
 "pw_min":"8", "contact_email":"support@example.com",
 "privacy":"We store only the data needed to run your account. Your files are private to you.",
 "terms":"By using this service you agree to use it lawfully and keep your credentials safe."}

DEFAULTS.update({
 "hero_intro":"Welcome to NEXORA CENTER, your personal digital storage platform. Securely store, organize and access your important documents, photos, videos and files from one beautiful and powerful workspace.",
 "hero_sub":"Start with 20 GB of free storage and upgrade to 100 GB whenever you need more space.",
 "features":"Secure Personal Storage|Every account gets a private, isolated space.|lock\nFast File Uploads|Upload many files at once with live progress.|zap\nSmart File Management|Folders, search, stars, rename and move.|layers\nEasy Downloads|Download originals or bulk ZIPs anytime.|download\nPersonal User Accounts|Your files are tied to your own account.|user\nAdvanced Storage Management|Real-time quota, analytics and a recycle bin.|drive",
 "steps":"Create Account\nClaim Your Plan\nUpload Your Files\nAccess Your Data Anywhere",
 "security":"Private user accounts|Every account is separate from all others.|user\nSecure authentication|Passwords are hashed and logins are rate limited.|lock\nPrivate file access|Every download is ownership-checked.|shield\nPersonal storage|Files live on private server disk.|drive\nSecure sessions|HTTP-only cookies you can revoke anytime.|check",
 "title_features":"Everything you need to manage your data","title_how":"How it works","title_pricing":"Simple, honest pricing","title_security":"Security and privacy","title_faq":"Frequently asked questions",
 "nav_home":"Home","nav_features":"Features","nav_pricing":"Pricing","nav_about":"About","nav_contact":"Contact","header_bg":"","logo_size":"36","btn_radius":"12","anim":"on",
 "cta_free_url":"/register?plan=FREE","cta_pro_url":"#pricing","cta_color":"","logo":"","logo_mobile":"","logo_footer":"","favicon":"","hero_image":"","hero_bg":"",
 "footer_desc":"Your personal, self-hosted digital storage platform.","social":"","footer_links":"Privacy|/page/privacy\nTerms|/page/terms"})
BRAND_DIR = os.path.join(os.path.dirname(DB_PATH), "brand"); AVATAR_DIR = os.path.join(os.path.dirname(DB_PATH), "avatars"); MEDIA_DIR = os.path.join(os.path.dirname(DB_PATH), "media")
PAY_DIR = os.path.join(os.path.dirname(DB_PATH), "payments"); PAY_QR_DIR = os.path.join(PAY_DIR, "qr"); PAY_SHOT_DIR = os.path.join(PAY_DIR, "shots")   # private: never served as static files
for _d in (BRAND_DIR, AVATAR_DIR, PAY_QR_DIR, PAY_SHOT_DIR, MEDIA_DIR, os.path.join(MEDIA_DIR, "videos"), os.path.join(MEDIA_DIR, "posters")): os.makedirs(_d, exist_ok=True)

SECTION_TYPES = ["hero","features","steps","pricing","security","faq","stats","testimonials","about","install","custom"]
DEFAULT_LAYOUT = [{"id":"hero","type":"hero"},{"id":"features","type":"features"},{"id":"how","type":"steps","bg":"surface"},
 {"id":"stats","type":"stats","visible":0,"title":"NEXORA in numbers","body":"20 GB|Free storage\n100 GB|Pro storage\n0|Third-party clouds"},{"id":"pricing","type":"pricing"},{"id":"security","type":"security","bg":"surface"},
 {"id":"testimonials","type":"testimonials","visible":0,"title":"What users say","body":"Priya S.|Fast, private and simple.|Designer\nRahul M.|My files stay on my own server.|Developer"},
 {"id":"install","type":"install"},{"id":"faq","type":"faq"},{"id":"about","type":"about","bg":"surface"}]
DEFAULT_FX = {
    "entrance": "fade-up", "smooth": 1, "parallax": 0, "btn_anim": 1, "hover_anim": 1,
    "effects": [{"id": "fx1", "name": "Hero particles", "type": "floating", "enabled": 1, "target": "hero", "size": 3, "color": "#8fb4ff", "opacity": 0.5, "speed": 1, "count": 40, "direction": "any", "shape": "circle", "duration": 4, "delay": 0}],
    "features": {
        "free_effects": True, "pro_effects": True, "pro_themes": True, "pro_avatars": True,
        "pro_folders": True, "pro_upload_queue": True, "pro_dashboard": True, "pro_analytics": True,
        "pro_activity": True, "pro_notifications": True, "pro_badge": True, "pro_glow": True,
        "pro_widgets": True, "pro_retry": True, "pro_priority_dl": True, "ad_free": True,
        "priority_support": True, "early_access": True, "promotional_preview": False,
        "pro_vault": True, "pro_versions": True, "pro_shares_advanced": True,
        "pro_appearance_studio": True, "pro_bg_media": True, "pro_duplicate_finder": True,
        "pro_tags": True, "pro_smart_folders": True, "pro_upload_center": True,
        "pro_profile_cover": True, "pro_browser_notify": True,
        "pro_speed_monitor": True, "pro_speed_test": True, "pro_server_metrics": True,
    },
    "defaults": {"theme": "midnight", "accent": "#2f6bff", "particles": True, "folder_style": "classic"},
    "limits": {
        "free_upload_workers": 3, "pro_upload_workers": 5, "free_download_workers": 2, "pro_download_workers": 4,
        "retry_attempts": 3, "retry_base_ms": 1500, "max_bg_image_mb": 8, "max_bg_video_mb": 40,
        "max_versions_per_file": 5, "vault_idle_minutes": 15,
        "speed_poll_ms": 1000, "speed_history_sec": 60,
    },
}
DEFAULTS.update(CURRENCY_DEFAULTS)
DEFAULTS.update({"layout": json.dumps(DEFAULT_LAYOUT), "fx": json.dumps(DEFAULT_FX), "mobile_nav": "1", "max_file_gb": "20", "upload_retention_hours": "48", "disk_reserve_gb": "1",
 "pwa_enabled": "1", "pwa_name": "", "pwa_short": "NEXORA", "pwa_theme": "#2f6bff", "pwa_bg": "#050a1c", "pwa_display": "standalone", "pwa_icon": "",
 "install_title": "Install NEXORA CENTER", "install_text": "Add NEXORA CENTER to your desktop or phone for a fast, app-like experience in its own window.",
 "smtp_host": "", "smtp_port": "587", "smtp_security": "starttls", "smtp_user": "", "smtp_pass": "", "email_from": "", "public_url": "", "settings_version": "1", "bg_video_enabled": "0", "bg_video_opacity": "0.35", "bg_video_overlay": "#050a1c", "bg_video_overlay_opacity": "0.55", "bg_video_blur": "0", "bg_video_mobile": "0", "bg_video_loop": "1", "bg_video_muted": "1",
 "pay_enabled": "0", "pay_upi_id": "", "pay_receiver": "", "pay_qr": "",
 "pay_instructions": "Pay the exact amount shown using any UPI app, then enter the UTR / transaction ID and upload a screenshot. Your Pro plan is activated only after the administrator verifies the payment in the bank/UPI records."})
# Defaults for new installations only. Existing settings are preserved.
DEFAULTS.update({
    "site_name":"Nexora Drive", "theme":"light", "primary":"#1761ed", "secondary":"#123eb9",
    "hero_title":"All your files. One safe place.",
    "hero_intro":"Store, organize, and share your photos, videos, and documents. Access them from any device.",
    "hero_sub":"No credit card required.", "cta_free":"Get started free", "cta_pro":"View plans",
    "nav_home":"", "title_features":"Everything you need for your files",
    "features":"Private storage|Keep your files in a personal account.|shield\nFast uploads|Resume interrupted transfers.|zap\nEasy sharing|Set link expiry and passwords with Pro.|share\nAccess anywhere|Open your drive on any device.|device",
    "title_how":"From your device to your drive",
    "steps":"Create your account|Choose a username and sign up with your email.\nAdd your files|Drop a folder into your drive or pick files from your phone.\nFind them anywhere|Search by name, filter by type, or open a starred file.",
    "title_pricing":"Choose your space", "title_security":"Stay in control of your files",
    "security":"Account access|Review signed-in devices and sign out other sessions from Settings.|lock\nFile recovery|Restore deleted files from the recycle bin before they expire.|trash\nProtected links|Pro lets you set a password, expiry date and download limit for a shared file.|shield",
    "faq":"Can I start for free?|Yes. Choose Free at signup and upgrade when you need more space.\nWhere are my files stored?|Files are stored on the server hosting this site. Only use a server whose operator you trust.\nCan I recover a deleted file?|Open the recycle bin and select Restore before the retention period ends.\nCan I use my phone?|Yes. Sign in from a mobile browser to upload photos, view files and manage your drive.",
    "about":"Nexora Drive is a self-hosted storage app for your photos, documents, music and videos.",
    "footer":"Â© Nexora Drive", "footer_desc":"Personal storage for your everyday files.",
    "install_title":"Install Nexora Drive", "install_text":"Add a shortcut to your phone or desktop to open your drive in its own window.",
    "contact":"", "contact_email":"", "pwa_theme":"#1761ed", "pwa_bg":"#f6f9fe"
})
SECRET_KEYS = {"smtp_pass"}
UNLIMITED = 1 << 62

# ---------- database ----------
app.jinja_env.filters['fmt_price'] = fmt_price
app.jinja_env.globals['fmt_price'] = fmt_price
app.jinja_env.filters['format_amount'] = format_amount
app.jinja_env.globals['format_amount'] = format_amount
app.jinja_env.globals['currency_symbol'] = currency_symbol

def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH, isolation_level=None, timeout=30)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys=ON")
    return g.db

@app.teardown_appcontext
def _close(e):
    d = g.pop("db", None)
    if d: d.close()

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, uuid TEXT UNIQUE NOT NULL, username TEXT UNIQUE NOT NULL COLLATE NOCASE,
 email TEXT UNIQUE NOT NULL COLLATE NOCASE, full_name TEXT, pw TEXT NOT NULL, role TEXT DEFAULT 'user', status TEXT DEFAULT 'active',
 plan TEXT DEFAULT 'FREE', quota INTEGER NOT NULL, must_change INTEGER DEFAULT 0, created TEXT, last_login TEXT);
CREATE TABLE IF NOT EXISTS folders(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 parent_id INTEGER REFERENCES folders(id) ON DELETE CASCADE, name TEXT NOT NULL, created TEXT);
CREATE TABLE IF NOT EXISTS files(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 folder_id INTEGER REFERENCES folders(id) ON DELETE SET NULL, name TEXT NOT NULL, stored TEXT UNIQUE NOT NULL, size INTEGER NOT NULL,
 ext TEXT, fav INTEGER DEFAULT 0, deleted_at TEXT, created TEXT);
CREATE INDEX IF NOT EXISTS ix_files_user ON files(user_id, deleted_at);
CREATE TABLE IF NOT EXISTS plans(code TEXT PRIMARY KEY, name TEXT, price TEXT, storage_gb INTEGER, billing TEXT, description TEXT,
 features TEXT, button TEXT, available INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, draft TEXT, live TEXT);
CREATE TABLE IF NOT EXISTS payments(id INTEGER PRIMARY KEY, user_id INTEGER, plan TEXT, amount TEXT, status TEXT, created TEXT);
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, actor TEXT, action TEXT, detail TEXT, ts TEXT);
CREATE TABLE IF NOT EXISTS sessions(sid TEXT PRIMARY KEY, user_id INTEGER, is_admin INTEGER, ip TEXT, ua TEXT, created TEXT, last_seen TEXT, revoked INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS security_events(id INTEGER PRIMARY KEY, kind TEXT, actor TEXT, ip TEXT, detail TEXT, ts TEXT);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, kind TEXT, user_id INTEGER, ts TEXT);
CREATE TABLE IF NOT EXISTS versions(id INTEGER PRIMARY KEY, ts TEXT, actor TEXT, note TEXT, data TEXT);
CREATE TABLE IF NOT EXISTS notifications(id INTEGER PRIMARY KEY, batch TEXT, user_id INTEGER, title TEXT, body TEXT, created TEXT, read_at TEXT);
CREATE TABLE IF NOT EXISTS subscriptions(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, plan TEXT, payment_id INTEGER, status TEXT, started TEXT, activated_by TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS user_preferences(user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE, data TEXT NOT NULL DEFAULT '{}', updated TEXT);
CREATE TABLE IF NOT EXISTS grants(id INTEGER PRIMARY KEY, user_id INTEGER, plan TEXT, reason TEXT, admin TEXT, ts TEXT);
CREATE TABLE IF NOT EXISTS backups(id INTEGER PRIMARY KEY, kind TEXT, path TEXT, size INTEGER, sha256 TEXT, status TEXT, created TEXT, verified TEXT);
CREATE TABLE IF NOT EXISTS upload_sessions(id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, name TEXT, size INTEGER, chunk_size INTEGER, total INTEGER, folder_id INTEGER, relpath TEXT DEFAULT '', fingerprint TEXT, status TEXT DEFAULT 'active', received INTEGER DEFAULT 0, bytes INTEGER DEFAULT 0, created TEXT, updated TEXT);
CREATE INDEX IF NOT EXISTS ix_upl_user ON upload_sessions(user_id, status);
CREATE TABLE IF NOT EXISTS upload_chunks(sid TEXT NOT NULL, idx INTEGER NOT NULL, size INTEGER, sha256 TEXT, PRIMARY KEY(sid, idx));
CREATE TABLE IF NOT EXISTS quota_history(id INTEGER PRIMARY KEY, user_id INTEGER, admin TEXT, old TEXT, new TEXT, note TEXT, ts TEXT);
CREATE TABLE IF NOT EXISTS usage_history(user_id INTEGER, day TEXT, bytes INTEGER, PRIMARY KEY(user_id, day));
CREATE TABLE IF NOT EXISTS password_resets(id INTEGER PRIMARY KEY, user_id INTEGER, token_hash TEXT UNIQUE, expires TEXT, used INTEGER DEFAULT 0, created TEXT);
CREATE TABLE IF NOT EXISTS share_links(
  id INTEGER PRIMARY KEY,
  token TEXT UNIQUE NOT NULL,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  file_id INTEGER REFERENCES files(id) ON DELETE CASCADE,
  folder_id INTEGER REFERENCES folders(id) ON DELETE CASCADE,
  password_hash TEXT,
  expires_at TEXT,
  max_downloads INTEGER,
  download_count INTEGER DEFAULT 0,
  allow_download INTEGER DEFAULT 1,
  allow_preview INTEGER DEFAULT 1,
  note TEXT,
  created TEXT,
  revoked_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_share_token ON share_links(token);
CREATE TABLE IF NOT EXISTS file_versions(
  id INTEGER PRIMARY KEY,
  file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL,
  version INTEGER NOT NULL,
  stored TEXT NOT NULL,
  size INTEGER NOT NULL,
  sha256 TEXT,
  created TEXT,
  UNIQUE(file_id, version)
);
CREATE INDEX IF NOT EXISTS ix_fver_file ON file_versions(file_id);
CREATE TABLE IF NOT EXISTS ads(
  id INTEGER PRIMARY KEY,
  title TEXT NOT NULL,
  ad_type TEXT NOT NULL DEFAULT 'banner',
  placement TEXT NOT NULL DEFAULT 'below_hero',
  status TEXT NOT NULL DEFAULT 'draft',
  body TEXT,
  cta_text TEXT,
  cta_url TEXT,
  media_path TEXT,
  poster_path TEXT,
  file_path TEXT,
  file_name TEXT,
  sort_order INTEGER DEFAULT 0,
  start_at TEXT,
  end_at TEXT,
  desktop INTEGER DEFAULT 1,
  mobile INTEGER DEFAULT 1,
  impressions INTEGER DEFAULT 0,
  clicks INTEGER DEFAULT 0,
  downloads INTEGER DEFAULT 0,
  created TEXT,
  updated TEXT
);
CREATE INDEX IF NOT EXISTS ix_ads_status ON ads(status, placement, sort_order);
CREATE TABLE IF NOT EXISTS site_media(
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL DEFAULT 'bg_video',
  title TEXT,
  description TEXT,
  media_path TEXT NOT NULL,
  poster_path TEXT,
  mime TEXT,
  size INTEGER,
  duration_s REAL,
  width INTEGER,
  height INTEGER,
  status TEXT DEFAULT 'draft',
  is_active INTEGER DEFAULT 0,
  desktop INTEGER DEFAULT 1,
  mobile INTEGER DEFAULT 0,
  sort_order INTEGER DEFAULT 0,
  created TEXT,
  updated TEXT
);
CREATE INDEX IF NOT EXISTS ix_site_media_kind ON site_media(kind, status, is_active);
CREATE TABLE IF NOT EXISTS ad_events(
  id INTEGER PRIMARY KEY,
  ad_id INTEGER NOT NULL REFERENCES ads(id) ON DELETE CASCADE,
  kind TEXT NOT NULL,
  ip TEXT,
  ts TEXT
);
CREATE TRIGGER IF NOT EXISTS audit_nu BEFORE UPDATE ON audit BEGIN SELECT RAISE(ABORT,'audit log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_nd BEFORE DELETE ON audit BEGIN SELECT RAISE(ABORT,'audit log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS sec_nu BEFORE UPDATE ON security_events BEGIN SELECT RAISE(ABORT,'append-only'); END;
CREATE TRIGGER IF NOT EXISTS sec_nd BEFORE DELETE ON security_events BEGIN SELECT RAISE(ABORT,'append-only'); END;
"""
FMT = "%Y-%m-%d %H:%M:%S"
def now(): return datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")

def init_db():
    c = sqlite3.connect(DB_PATH, isolation_level=None, timeout=30); c.executescript(SCHEMA)
    c.execute("BEGIN IMMEDIATE")
    for col in ("ip","ok","reason","target"):
        try: c.execute(f"ALTER TABLE audit ADD COLUMN {col} TEXT")
        except sqlite3.OperationalError: pass
    for tbl, col, decl in (("users","avatar","TEXT"),("users","notify","INTEGER DEFAULT 1"),("files","modified","TEXT"),("users","custom_quota","INTEGER"),("users","quota_note","TEXT"),("users","admin_role","TEXT DEFAULT 'super'"),("files","sha256","TEXT"),("payments","request_id","TEXT"),("payments","utr","TEXT"),("payments","screenshot","TEXT"),("payments","reason","TEXT"),("payments","reviewed_by","TEXT"),("payments","reviewed_at","TEXT"),("payments","method","TEXT"),("payments","ip","TEXT"),
                          ("plans","slug","TEXT"),("plans","badge","TEXT"),("plans","color","TEXT"),("plans","icon","TEXT"),("plans","sort_order","INTEGER DEFAULT 0"),("plans","featured","INTEGER DEFAULT 0"),("plans","status","TEXT DEFAULT 'published'"),("plans","max_file_mb","INTEGER"),("plans","upload_workers","INTEGER"),("plans","download_workers","INTEGER"),("plans","feature_flags","TEXT"),("plans","trial_days","INTEGER DEFAULT 0"),("plans","original_price","TEXT"),("plans","updated","TEXT"),("plans","billing_period","TEXT"),("plans","duration_days","INTEGER"),("plans","currency_code","TEXT"),("subscriptions","expires_at","TEXT"),("subscriptions","amount","TEXT"),("subscriptions","currency","TEXT"),("subscriptions","billing_period","TEXT"),("subscriptions","plan_name","TEXT"),("subscriptions","price_snapshot","TEXT"),
                          ("folders","pinned","INTEGER NOT NULL DEFAULT 0"),("folders","is_locked","INTEGER DEFAULT 0"),("folders","pin_hash","TEXT"),("folders","color","TEXT"),("folders","icon","TEXT"),
                          ("users","customer_id","TEXT"),("users","phone","TEXT"),("users","admin_notes","TEXT"),("users","last_active","TEXT")):
        try: c.execute(f"ALTER TABLE {tbl} ADD COLUMN {col} {decl}")
        except sqlite3.OperationalError: pass
    # Unique index for customer_id (safe if already exists)
    try: c.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_users_customer_id ON users(customer_id) WHERE customer_id IS NOT NULL")
    except sqlite3.OperationalError: pass
    # Backfill customer_id for existing users that lack one
    if not c.execute("SELECT 1 FROM settings WHERE key='migr_customer_id'").fetchone():
        for row in c.execute("SELECT id FROM users WHERE customer_id IS NULL OR customer_id=''").fetchall():
            cid = "NEX-" + secrets.token_hex(4).upper()
            # ensure uniqueness
            while c.execute("SELECT 1 FROM users WHERE customer_id=?", (cid,)).fetchone():
                cid = "NEX-" + secrets.token_hex(4).upper()
            c.execute("UPDATE users SET customer_id=? WHERE id=?", (cid, row[0]))
        c.execute("INSERT INTO settings VALUES('migr_customer_id','1','1')")

    # One-time repair of â‚¹ (and related) mojibake in stored price/amount text.
    # Does NOT change numeric values â€” only repairs corrupted character sequences.
    if not c.execute("SELECT 1 FROM settings WHERE key='migr_rupee_fix2'").fetchone():
        def _fix_rupee(val):
            if not val: return val
            return _repair_mojibake(str(val))
        for row in c.execute("SELECT code, price, original_price FROM plans").fetchall():
            np = _fix_rupee(row[1]); nop = _fix_rupee(row[2]) if len(row) > 2 else None
            if np != row[1] or (nop is not None and nop != row[2]):
                c.execute("UPDATE plans SET price=?, original_price=COALESCE(?, original_price) WHERE code=?", (np, nop, row[0]))
        for row in c.execute("SELECT id, amount FROM payments").fetchall():
            na = _fix_rupee(row[1])
            if na != row[1]:
                c.execute("UPDATE payments SET amount=? WHERE id=?", (na, row[0]))
        c.execute("INSERT INTO settings VALUES('migr_rupee_fix2','1','1')")
        # Keep legacy flag so older reports stay accurate
        c.execute("INSERT OR IGNORE INTO settings VALUES('migr_rupee_fix','1','1')")

    for k, v in DEFAULTS.items():
        c.execute("INSERT OR IGNORE INTO settings VALUES(?,?,?)", (k, v, v))
    if not c.execute("SELECT 1 FROM plans").fetchone():   # EXACTLY two plans, forever
        # Prices stored as neutral numeric text; display symbol comes from currency settings
        c.execute("INSERT INTO plans(code,name,price,storage_gb,billing,description,features,button,available) VALUES('FREE','NEXORA FREE','0',20,'','Free personal cloud storage.',?,'Get started free',1)",
                  ("File previews and search\nFolders and starred files\nResumable uploads\nRecycle bin",))
        c.execute("INSERT INTO plans(code,name,price,storage_gb,billing,description,features,button,available) VALUES('PRO','NEXORA PRO','1,000',100,'','Premium storage for power users.',?,'Choose Pro',1)",
                  ("Everything in Free\nProtected sharing links\nFile versions and private folders\nStorage analytics and duplicate finder",))
    for ix in ("CREATE UNIQUE INDEX IF NOT EXISTS ux_pay_req ON payments(request_id) WHERE request_id IS NOT NULL",
               "CREATE UNIQUE INDEX IF NOT EXISTS ux_pay_utr ON payments(utr) WHERE utr IS NOT NULL AND status!='rejected'",       # one live request per transaction id
               "CREATE UNIQUE INDEX IF NOT EXISTS ux_pay_pending_user ON payments(user_id) WHERE status='pending'"):                # one pending request per user
        try: c.execute(ix)
        except sqlite3.OperationalError: pass
    if not c.execute("SELECT 1 FROM settings WHERE key='migr_quota'").fetchone():   # one-time, additive migration: keep every existing per-user quota as a custom override
        if os.path.exists(DB_PATH) and c.execute("SELECT COUNT(*) FROM users").fetchone()[0]:
            shutil.copy(DB_PATH, DB_PATH + ".pre-migration-" + datetime.utcnow().strftime("%Y%m%d%H%M%S"))
        for u in c.execute("SELECT id,plan,quota FROM users WHERE role='user' AND custom_quota IS NULL").fetchall():
            p = c.execute("SELECT storage_gb FROM plans WHERE code=?", (u[1],)).fetchone()
            if p and u[2] != p[0] * GB: c.execute("UPDATE users SET custom_quota=? WHERE id=?", (u[2], u[0]))
        c.execute("INSERT INTO settings VALUES('migr_quota','1','1')")

    if not c.execute("SELECT 1 FROM settings WHERE key='migr_plans_meta'").fetchone():
        try:
            c.execute("UPDATE plans SET status='published', sort_order=0, featured=0, slug=lower(code) WHERE status IS NULL OR status=''")
            c.execute("UPDATE plans SET featured=1, badge='Premium', color='#7c5cff', sort_order=10 WHERE code='PRO'")
            c.execute("UPDATE plans SET badge='Free', color='#2f6bff', sort_order=0 WHERE code='FREE'")
        except Exception:
            pass
        c.execute("INSERT INTO settings VALUES('migr_plans_meta','1','1')")

    if not c.execute("SELECT 1 FROM settings WHERE key='migr_plan_billing'").fetchone():
        # FREE = lifetime; PRO = monthly (30 days); prices neutral (display uses currency settings)
        try:
            c.execute("UPDATE plans SET billing_period=COALESCE(NULLIF(billing_period,''),'lifetime'), duration_days=COALESCE(duration_days,0), currency_code=COALESCE(NULLIF(currency_code,''),'INR'), billing=CASE WHEN code='FREE' THEN 'Lifetime' ELSE COALESCE(NULLIF(billing,''),'Monthly') END WHERE code='FREE'")
            c.execute("UPDATE plans SET billing_period=COALESCE(NULLIF(billing_period,''),'monthly'), duration_days=COALESCE(duration_days,30), currency_code=COALESCE(NULLIF(currency_code,''),'INR'), billing=COALESCE(NULLIF(billing,''),'Monthly') WHERE code='PRO'")
            c.execute("UPDATE plans SET billing_period=COALESCE(NULLIF(billing_period,''),'custom'), duration_days=COALESCE(duration_days,30), currency_code=COALESCE(NULLIF(currency_code,''),'INR') WHERE code NOT IN ('FREE','PRO')")
            # Do not invent expiry for existing active PRO subs without one â€” treat as legacy open until renewal
        except Exception:
            pass
        c.execute("INSERT INTO settings VALUES('migr_plan_billing','1','1')")

    if not c.execute("SELECT 1 FROM users WHERE role='admin'").fetchone():   # seed only if no admin exists
        u = os.environ.get("NEXORA_ADMIN_USER", "admin"); p = os.environ.get("NEXORA_ADMIN_PASS") or secrets.token_urlsafe(18)
        if not os.environ.get("NEXORA_ADMIN_PASS"):
            if sys.stdin and sys.stdin.isatty():
                print("First login at /admin/login  |  Username:", u, " |  Temporary password:", p)
            else:
                print("Admin created. Use python app.py reset-admin in a private console to get the initial password.")
        c.execute("INSERT INTO users(uuid,username,email,full_name,pw,role,quota,must_change,created) VALUES(?,?,?,?,?,?,?,1,?)",
                  (str(uuid.uuid4()), u, u + "@localhost", "Administrator", generate_password_hash(p), "admin", 0, now()))
    c.commit()
    c.close()

def S(live=True):
    col = "live" if live else "draft"
    return {r["key"]: r[col] for r in db().execute(f"SELECT key,{col} AS {col} FROM settings") if r["key"] not in SECRET_KEYS}

def secret(key): return (db().execute("SELECT live FROM settings WHERE key=?", (key,)).fetchone() or [""])[0]

def get_layout(site):
    try: raw = json.loads(site.get("layout") or "[]")
    except ValueError: raw = DEFAULT_LAYOUT
    out = []
    for x in raw if isinstance(raw, list) else []:
        if not isinstance(x, dict) or x.get("type") not in SECTION_TYPES: continue
        pad = x.get("pad", "")
        out.append(dict(id=re.sub(r"[^a-z0-9_]", "", str(x.get("id", ""))[:20]) or "s" + secrets.token_hex(3), type=x["type"], visible=bool(x.get("visible", 1)), title=str(x.get("title", ""))[:200],
                        body=str(x.get("body", ""))[:4000], image=str(x.get("image", "")), bg=str(x.get("bg", "")), align="center" if x.get("align") == "center" else "left",
                        pad=min(240, max(0, int(pad))) if str(pad).isdigit() else None))
    return out or [dict(id=d["id"], type=d["type"], visible=True, title=d.get("title", ""), body=d.get("body", ""), image="", bg=d.get("bg", ""), align="left", pad=None) for d in DEFAULT_LAYOUT]

def get_fx(site):
    try: f = json.loads(site.get("fx") or "{}")
    except ValueError: f = {}
    f = f if isinstance(f, dict) else {}
    base = dict(DEFAULT_FX); base.update({k: f[k] for k in ("entrance", "smooth", "parallax", "btn_anim", "hover_anim") if k in f}); base["effects"] = [e for e in f.get("effects", base["effects"]) if isinstance(e, dict)][:12]
    for key in ("features", "defaults", "limits"):
        if isinstance(f.get(key), dict):
            if key not in base: base[key] = {}
            base[key].update(f[key])
    return base

def user_is_pro(u):
    """Trust the server-side entitlement, not a browser-supplied plan flag.
    Active subscription must not be past expires_at (NULL expires_at = legacy/open).
    Grants without expiry remain valid until revoked by admin process.
    """
    if not u or u["role"] != "user" or u["status"] != "active":
        return False
    if u["plan"] != "PRO":
        return False
    c = db()
    # Expire overdue subscriptions (idempotent)
    c.execute(
        "UPDATE subscriptions SET status='expired' WHERE user_id=? AND plan='PRO' AND status='active' "
        "AND expires_at IS NOT NULL AND expires_at<>'' AND expires_at<?",
        (u["id"], now()),
    )
    sub = c.execute(
        "SELECT 1 FROM subscriptions WHERE user_id=? AND plan='PRO' AND status='active' "
        "AND (expires_at IS NULL OR expires_at='' OR expires_at>=?) LIMIT 1",
        (u["id"], now()),
    ).fetchone()
    if sub:
        return True
    return bool(c.execute(
        "SELECT 1 FROM grants WHERE user_id=? AND plan='PRO' ORDER BY id DESC LIMIT 1",
        (u["id"],),
    ).fetchone())

def plan_duration_days(pl):
    """Resolve subscription length in days from plan row."""
    if not pl:
        return 30
    try:
        d = pl["duration_days"] if "duration_days" in pl.keys() else None
    except Exception:
        d = None
    if d is not None:
        try:
            d = int(d)
            if d >= 0:
                return d
        except (TypeError, ValueError):
            pass
    period = (pl["billing_period"] if "billing_period" in pl.keys() else None) or ""
    period = str(period).lower()
    return {"lifetime": 0, "monthly": 30, "quarterly": 90, "half_yearly": 182, "half-yearly": 182, "yearly": 365, "custom": 30}.get(period, 30)

def subscription_end_from(start_ts, days):
    """Return expires_at string or None for lifetime (days<=0)."""
    if not days or int(days) <= 0:
        return None
    try:
        base = datetime.strptime(start_ts[:19], "%Y-%m-%d %H:%M:%S")
    except Exception:
        base = datetime.utcnow()
    return (base + timedelta(days=int(days))).strftime("%Y-%m-%d %H:%M:%S")


def feature_policy():
    """Central feature switches from admin FX settings (draft/live)."""
    try:
        return get_fx(S()).get("features", {}) or {}
    except Exception:
        return {}

def feature_limits():
    try:
        return get_fx(S()).get("limits", {}) or {}
    except Exception:
        return {}

def can_use(u, feature):
    """Backend gate: Pro-only features require active Pro + admin switch ON.
    Essential features always return True for active users.
    feature keys match FX features.* flags (pro_themes, pro_analytics, ...).
    """
    if not u or u.get("role") != "user" or u.get("status") != "active":
        return False
    essential = {"basic_upload", "basic_download", "basic_files", "basic_folders", "basic_search", "basic_dashboard", "basic_notifications", "basic_security"}
    if feature in essential:
        return True
    policy = feature_policy()
    # Map short names to policy keys
    key = feature if feature.startswith("pro_") or feature in ("ad_free", "priority_support", "early_access", "promotional_preview") else "pro_" + feature
    if not policy.get(key, True):
        return False  # admin disabled globally for Pro
    return user_is_pro(u)


def folder_unlocked(u, folder_id):
    """Session-based unlock for password-protected folders. Expires after inactivity window."""
    if not folder_id: return True
    if request.blueprint == "desktop": return False
    key = f"unlock_{folder_id}"
    until = session.get(key)
    if not until: return False
    try:
        from datetime import datetime
        if datetime.utcnow() > datetime.strptime(until, "%Y-%m-%d %H:%M:%S"):
            session.pop(key, None)
            return False
        return True
    except Exception:
        session.pop(key, None)
        return False

def closed_folders(u):
    """Exclude protected folders and their descendants from web listings."""
    if not hasattr(g, "blocked"):
        children, todo, blocked = {}, [], set()
        for fid, parent, locked in db().execute(
                "SELECT id,parent_id,is_locked FROM folders WHERE user_id=?", (u["id"],)):
            children.setdefault(parent, []).append(fid)
            if locked and not folder_unlocked(u, fid):
                todo.append(fid)
        while todo:
            fid = todo.pop()
            if fid not in blocked:
                blocked.add(fid)
                todo.extend(children.get(fid, []))
        g.blocked = blocked
    return g.blocked


def visible_files(u):
    blocked = closed_folders(u)
    if not blocked:
        return "1", []
    return "(folder_id IS NULL OR folder_id NOT IN (SELECT value FROM json_each(?)))", [json.dumps(list(blocked))]


def require_folder_access(u, folder_id):
    if not folder_id:
        return
    if folder_id not in closed_folders(u):
        if not db().execute("SELECT 1 FROM folders WHERE user_id=? AND id=?", (u["id"], folder_id)).fetchone():
            abort(404)
        return
    if request.accept_mimetypes.accept_html and not request.is_json and request.method == "GET":
        parent = next(d["parent_id"] for d in crumbs_of(folder_id, u["id"]) if d["id"] in closed_folders(u))
        flash("Unlock the protected folder to continue.", "error")
        return redirect(url_for("files", folder=parent))
    abort(403)


def live_ads(placement=None):
    """Return published ads that are within schedule for public display."""
    c = db()
    q = "SELECT * FROM ads WHERE status='published'"
    args = []
    if placement:
        q += " AND placement=?"; args.append(placement)
    q += " ORDER BY sort_order, id DESC"
    rows = c.execute(q, args).fetchall()
    out = []
    n = now()
    for r in rows:
        if r["start_at"] and r["start_at"] > n:
            continue
        if r["end_at"] and r["end_at"] < n:
            continue
        out.append(r)
    return out

def track_ad(ad_id, kind):
    if kind not in ("impression", "click", "download", "play"):
        return
    c = db()
    try:
        if kind == "impression":
            c.execute("UPDATE ads SET impressions=impressions+1 WHERE id=?", (ad_id,))
        elif kind == "click" or kind == "play":
            c.execute("UPDATE ads SET clicks=clicks+1 WHERE id=?", (ad_id,))
        elif kind == "download":
            c.execute("UPDATE ads SET downloads=downloads+1 WHERE id=?", (ad_id,))
        c.execute("INSERT INTO ad_events(ad_id,kind,ip,ts) VALUES(?,?,?,?)",
                  (ad_id, kind, (request.headers.get("X-Forwarded-For") or request.remote_addr or "")[:80], now()))
    except Exception:
        pass

def upload_worker_count(u):
    lim = feature_limits()
    if user_is_pro(u) and feature_policy().get("pro_upload_queue", True):
        return max(1, min(8, int(lim.get("pro_upload_workers", 4))))
    return max(1, min(4, int(lim.get("free_upload_workers", 3))))

DEFAULT_USER_PREFS = {
    "theme": "midnight",
    "accent": "#2f6bff",
    "background": "default",
    "particles": True,
    "particle_color": "#8fb4ff",
    "particle_type": "floating",
    "particle_density": "medium",
    "particle_speed": "1",
    "folder_style": "classic",
    "folder_color": "#8fb4ff",
    "folder_icon": "folder",
    "avatar_effect": "none",
    "cursor": "default",
    "widgets": ["storage", "recent", "activity", "quick", "upload"],
    "quick_actions": ["upload", "newfolder", "search", "favorites", "shared", "vault"],
    "status_message": "",
    "glass_cards": True,
    "smooth_transitions": True,
    "glow_borders": False,
    "bg_brightness": "100",
    "bg_blur": "0",
    "bg_opacity": "100",
    "overlay_color": "#050814",
    "overlay_opacity": "40",
    "primary_color": "#2f6bff",
    "secondary_color": "#8b3dff",
    "sidebar_color": "",
    "header_color": "",
    "card_color": "",
    "text_color": "",
    "border_color": "",
    "progress_color": "",
    "upload_dest": "",
    "notify_upload": True,
    "notify_download": True,
    "notify_security": True,
    "notify_storage": True,
    "notify_subscription": True,
    "notify_share": True,
    "browser_notify": False,
}
PRO_THEMES = (
    "midnight", "obsidian", "royal", "aurora", "neon", "ocean",
    "emerald", "silver", "arctic", "cosmic", "sunset", "minimal",
)
PRO_PARTICLE_TYPES = (
    "floating", "starfield", "fireflies", "snowfall", "bubbles",
    "cosmic", "network", "geometric", "dust", "sparkles", "glow", "aurora",
)

def get_user_prefs(uid):
    defaults = dict(DEFAULT_USER_PREFS)
    try:
        d = get_fx(S()).get("defaults", {})
        defaults.update(theme=d.get("theme", defaults["theme"]), accent=d.get("accent", defaults["accent"]), particles=bool(d.get("particles", defaults["particles"])), folder_style=d.get("folder_style", defaults["folder_style"]))
    except Exception: pass
    r = db().execute("SELECT data FROM user_preferences WHERE user_id=?", (uid,)).fetchone()
    try: data = json.loads(r[0]) if r else {}
    except (ValueError, TypeError): data = {}
    out = dict(defaults)
    for k, v in data.items():
        if k in defaults:
            out[k] = v
        elif k in ("bg_image", "bg_video", "cover_image", "custom_presets", "dashboard_layout"):
            out[k] = v  # Pro media / layout extras allowed beyond defaults keys
    # Normalize lists
    if not isinstance(out.get("widgets"), list):
        out["widgets"] = list(DEFAULT_USER_PREFS["widgets"])
    if not isinstance(out.get("quick_actions"), list):
        out["quick_actions"] = list(DEFAULT_USER_PREFS["quick_actions"])
    return out


def save_user_prefs(uid, data):
    """Merge and persist user preference JSON. Returns the saved dict."""
    cur = get_user_prefs(uid)
    cur.update(data or {})
    payload = json.dumps(cur)
    db().execute(
        "INSERT INTO user_preferences(user_id,data,updated) VALUES(?,?,?) "
        "ON CONFLICT(user_id) DO UPDATE SET data=excluded.data, updated=excluded.updated",
        (uid, payload, now()),
    )
    return cur

def eq_sql(a="users"):
    return f"COALESCE(CASE WHEN {a}.custom_quota<0 THEN {UNLIMITED} ELSE {a}.custom_quota END,(SELECT storage_gb*{GB} FROM plans WHERE code={a}.plan),(SELECT storage_gb*{GB} FROM plans WHERE code='FREE'))"

def quota_of(u):
    """Priority: individual custom quota -> active plan quota -> default FREE plan quota. One function used everywhere."""
    cq = u["custom_quota"]
    if cq is not None: return UNLIMITED if cq < 0 else cq
    p = db().execute("SELECT storage_gb FROM plans WHERE code=?", (u["plan"],)).fetchone() or db().execute("SELECT storage_gb FROM plans WHERE code='FREE'").fetchone()
    return (p[0] if p else 20) * GB

def snap_usage(uid):
    db().execute("INSERT OR REPLACE INTO usage_history VALUES(?,?,?)", (uid, now()[:10], used(uid)))

def audit(action, detail="", target="", ok=1, reason="", actor=None):
    db().execute("INSERT INTO audit(actor,action,detail,ts,ip,ok,reason,target) VALUES(?,?,?,?,?,?,?,?)",
                 (actor or session.get("uname", "-"), action, detail, now(), request.remote_addr, ok, reason, target))

def sec(kind, actor="", detail=""):
    db().execute("INSERT INTO security_events(kind,actor,ip,detail,ts) VALUES(?,?,?,?,?)", (kind, actor, request.remote_addr, detail, now()))

def new_session(uid, admin=0):
    sid = secrets.token_hex(24); session["sid"] = sid
    db().execute("INSERT INTO sessions VALUES(?,?,?,?,?,?,?,0)", (sid, uid, admin, request.remote_addr, (request.user_agent.string or "")[:200], now(), now()))

# ---------- helpers ----------
def cur_user():
    if "u" not in g:
        g.u = None
        if session.get("uid"):
            row = db().execute("SELECT * FROM users WHERE id=?", (session["uid"],)).fetchone()
            if row and row["status"] == "active":
                g.u = dict(row); g.u["quota"] = quota_of(row)
                g.u["quota_source"] = "unlimited" if (row["custom_quota"] is not None and row["custom_quota"] < 0) else "custom" if row["custom_quota"] is not None else "plan"
            elif row: session.clear()
    return g.u

def used(uid):  # real usage from DB metadata (includes Recycle Bin)
    return db().execute("SELECT COALESCE(SUM(size),0) FROM files WHERE user_id=?", (uid,)).fetchone()[0]

def fmt(n):
    if n >= UNLIMITED // 2: return "Unlimited"
    n = float(n)
    for u in ("B","KB","MB","GB","TB"):
        if n < 1024 or u == "TB": return f"{n:.0f} {u}" if u == "B" else f"{n:.2f} {u}"
        n /= 1024

def login_required(f):
    @wraps(f)
    def w(*a, **k):
        u = cur_user()
        if not u: return redirect(url_for("login"))
        if u["must_change"] and request.endpoint not in ("profile", "logout"):
            flash("Please change your password first."); return redirect(url_for("profile"))
        return f(*a, **k)
    return w

def admin_required(f):
    @wraps(f)
    @login_required
    def w(*a, **k):
        if cur_user()["role"] != "admin": abort(403)
        return f(*a, **k)
    return w

@app.context_processor
def ctx():
    if "csrf" not in session: session["csrf"] = secrets.token_hex(16)
    site = getattr(g, "site", DEFAULTS); u = cur_user(); extra = {}
    if u:
        us = used(u["id"])
        extra = dict(store=dict(used=us, pct=pct_of(us, u["quota"]), free=max(u["quota"] - us, 0)),
                     unread=db().execute("SELECT * FROM notifications WHERE user_id=? AND read_at IS NULL ORDER BY id DESC LIMIT 10", (u["id"],)).fetchall() if u["notify"] != 0 else [])
    fx = get_fx(site); prefs = get_user_prefs(u["id"]) if u and u["role"] == "user" else DEFAULT_USER_PREFS
    pro = user_is_pro(u) if u and u["role"] == "user" else False
    policy = fx.get("features", {})
    if u and u["role"] == "user":
        if pro and policy.get("pro_effects", True) and prefs.get("particles", True):
            for effect in fx["effects"]:
                if effect.get("enabled"): effect["color"] = prefs.get("particle_color", effect.get("color", "#8fb4ff"))
        if pro and (not policy.get("pro_effects", True) or not prefs.get("particles", True)): fx["effects"] = []
        elif not pro: fx["effects"] = [e for e in fx["effects"] if not e.get("pro_only")] if policy.get("free_effects", True) else []
    elif not policy.get("free_effects", True): fx["effects"] = []
    upload_workers = upload_worker_count(u) if u and u["role"] == "user" else 3
    return dict(S=site, user=u, fx_json=Markup(json.dumps(fx).replace("<", "\\u003c")), fx_cfg=fx, user_prefs=prefs, user_is_pro=pro, upload_workers=upload_workers, can_use=(lambda feat: can_use(u, feat) if u else False), feature_policy=policy, csrf=session["csrf"], fmt=fmt, GB=GB, fontcss=FONTCSS.get(site.get("font"), FONTCSS["system"]),
                fmt_price=fmt_price, format_amount=format_amount, currency_symbol=currency_symbol,
                pg_url=lambda n: url_for(request.endpoint, **{**request.args.to_dict(), "page": n}), **extra)

@app.before_request
def guard():
    if request.endpoint == "static": return
    if request.endpoint != "static":
        g.site = S()
    sid = session.get("sid")
    if sid and request.endpoint != "static":
        r = db().execute("SELECT * FROM sessions WHERE sid=?", (sid,)).fetchone()
        hrs = float(g.site.get("session_hours") or 8)
        expired = False
        if not r or r["revoked"]:
            expired = True
        else:
            try:
                created = datetime.strptime(r["created"], FMT)
                last = datetime.strptime(r["last_seen"] or r["created"], FMT)
            except (ValueError, TypeError):
                expired = True
            else:
                # Admins: hard max lifetime from creation. Users: inactivity window from last_seen.
                # "Remember me" only affects the browser cookie lifetime (PERMANENT_SESSION_LIFETIME).
                if r["is_admin"] and datetime.utcnow() - created > timedelta(hours=hrs):
                    expired = True
                elif (not r["is_admin"]) and datetime.utcnow() - last > timedelta(hours=hrs):
                    expired = True
        if expired:
            if r and not r["revoked"]:
                try: db().execute("UPDATE sessions SET revoked=1 WHERE sid=?", (sid,))
                except Exception: pass
            session.clear()
        else:
            db().execute("UPDATE sessions SET last_seen=? WHERE sid=?", (now(), sid))
    if request.args.get("preview") and session.get("aid") and request.endpoint != "static": g.site = S(live=False)   # admin live preview of the draft
    # Native requests use device/bearer tokens instead of cookie authentication.
    native = request.blueprint == "desktop" and not request.cookies and (
        request.is_json or request.headers.get("Authorization", "").lower().startswith("bearer "))
    if request.blueprint == "up" and not request.cookies and request.headers.get("Authorization", "").lower().startswith("bearer "):
        from desktop_api import desktop_user_from_bearer
        native = desktop_user_from_bearer() is not None
    if request.method == "POST" and not native:
        sent = request.headers.get("X-CSRF-Token") or request.form.get("csrf", "")
        if "csrf" not in session or not secrets.compare_digest(sent, session["csrf"]):
            if request.path.startswith("/upload/"): return jsonify(error="Session expired. Reload the page."), 400
            abort(400)
    if g.site.get("maintenance") == "1" and request.endpoint not in ("login", "logout", "static", "offline", "manifest", "service_worker", "pwa_icon", "brand_file") and request.blueprint != "admin":
        if True: return render_template("error.html", code=503, msg="We are under maintenance. Please come back soon."), 503

@app.after_request
def hdr(r):
    if r.mimetype == "text/html":
        r.headers["Cache-Control"] = "no-cache"
        ct = r.headers.get("Content-Type", "text/html")
        if "charset" not in ct.lower():
            r.headers["Content-Type"] = "text/html; charset=utf-8"
    elif r.mimetype == "application/json":
        ct = r.headers.get("Content-Type", "application/json")
        if "charset" not in ct.lower():
            r.headers["Content-Type"] = "application/json; charset=utf-8"
    if request.endpoint != "static" and (session.get("uid") or session.get("aid") or request.blueprint == "desktop" or request.endpoint == "share_public"):
        r.headers["Cache-Control"] = "private, no-store"
    r.headers["Referrer-Policy"] = "same-origin"
    r.headers["X-Content-Type-Options"] = "nosniff"; r.headers["X-Frame-Options"] = "SAMEORIGIN"
    r.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com data:; img-src 'self' data:; media-src 'self'; frame-src 'self'; frame-ancestors 'self'; object-src 'none'; base-uri 'self'"
    return r

for c, m in ((403, "You are not authorized to view this page."), (404, "Page not found."), (400, "Bad request."), (413, "File too large."), (500, "Server error.")):
    app.register_error_handler(c, lambda e, c=c, m=m: (render_template("error.html", code=c, msg=m), c))

# ---------- public ----------
@app.route("/")
def home():
    # Public pricing: only published + available plans, ordered by sort_order then name
    plans = db().execute("SELECT * FROM plans WHERE COALESCE(status,'published')='published' AND available=1 ORDER BY COALESCE(sort_order,0), name").fetchall()
    ads_by = {}
    for a in live_ads():
        ads_by.setdefault(a["placement"], []).append(a)
    bg_video = None
    if str(g.site.get("bg_video_enabled") or "0") == "1":
        bg_video = db().execute(
            "SELECT * FROM site_media WHERE kind='bg_video' AND is_active=1 AND status='published' ORDER BY id DESC LIMIT 1"
        ).fetchone()
    return render_template("home.html", plans=plans, free_plan=next((p for p in plans if p["code"] == "FREE"), None), layout=get_layout(g.site), ads_by=ads_by, bg_video=bg_video)

_tries = {}

@app.route("/media/bg/<path:name>")
def public_bg_video(name):
    """Serve active homepage background video only (private media dir)."""
    name = os.path.basename(name)
    # Only serve if this file is the active published bg video
    row = db().execute(
        "SELECT * FROM site_media WHERE kind='bg_video' AND is_active=1 AND status='published' AND media_path=?",
        (name,)
    ).fetchone()
    if not row:
        abort(404)
    path = os.path.join(MEDIA_DIR, "videos", name)
    if not os.path.isfile(path):
        abort(404)
    return send_file(path, conditional=True)

@app.route("/media/poster/<path:name>")
def public_bg_poster(name):
    name = os.path.basename(name)
    path = os.path.join(MEDIA_DIR, "posters", name)
    if not os.path.isfile(path):
        abort(404)
    return send_file(path, conditional=True)

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        ident = request.form["ident"].strip(); key = (request.remote_addr, ident.lower())
        _tries[key] = [t for t in _tries.get(key, []) if t > time.time() - 300]
        if len(_tries[key]) >= 5:
            flash("Too many attempts. Try again in 5 minutes."); return render_template("login.html")
        u = db().execute("SELECT * FROM users WHERE username=? OR email=?", (ident, ident)).fetchone()
        if u and u["role"] == "user" and check_password_hash(u["pw"], request.form["password"]):
            if u["status"] != "active": sec("login_blocked", ident, u["status"]); flash("Account suspended or locked."); return render_template("login.html")
            session.clear(); session.update(uid=u["id"], uname=u["username"], csrf=secrets.token_hex(16)); new_session(u["id"]); _tries.pop(key, None); sec("login", u["username"])
            session.permanent = bool(request.form.get("remember")); nxt = request.values.get("next", "")
            db().execute("UPDATE users SET last_login=?, last_active=? WHERE id=?", (now(), now(), u["id"]))
            return redirect(nxt if re.fullmatch(r"/[A-Za-z0-9/_?=&.-]*", nxt) and not nxt.startswith("//") else url_for("dashboard"))
        _tries[key].append(time.time()); sec("login_failed", ident); flash("Invalid credentials.")
    return render_template("login.html")

@app.route("/register", methods=["GET", "POST"])
def register():
    plans = {p["code"]: p for p in db().execute("SELECT * FROM plans WHERE COALESCE(status,'published')='published' ORDER BY COALESCE(sort_order,0), name")}
    sel = request.values.get("plan", "FREE").upper()
    if request.method == "POST":
        f = request.form; err = None
        if S()["registration_open"] != "1": err = "Registration is closed."
        elif not f.get("full_name", "").strip(): err = "Please enter your name."
        elif sel not in plans or not plans[sel]["available"] or plans[sel]["status"] != "published": err = "This plan is currently unavailable."
        elif not re.fullmatch(r"[A-Za-z0-9_]{3,20}", f["username"]): err = "Username: 3-20 letters, digits or _."
        elif not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", f["email"]): err = "Invalid email."
        elif len(f["password"]) < int(S()["pw_min"]) or not re.search(r"\d", f["password"]) or not re.search(r"[A-Za-z]", f["password"]): err = f"Use at least {S()['pw_min']} characters with letters and digits."
        elif f["password"] != f["confirm"]: err = "Passwords do not match."
        elif not f.get("terms"): err = "Accept the Terms and Conditions."
        elif db().execute("SELECT 1 FROM users WHERE username=? OR email=?", (f["username"], f["email"])).fetchone(): err = "Username or email already taken."
        if err: flash(err); return render_template("register.html", plans=plans, sel=sel)
        uid = str(uuid.uuid4())
        # Generate unique human-readable customer ID (NEX-XXXXXXXX)
        cid = "NEX-" + secrets.token_hex(4).upper()
        while db().execute("SELECT 1 FROM users WHERE customer_id=?", (cid,)).fetchone():
            cid = "NEX-" + secrets.token_hex(4).upper()
        phone = (f.get("phone") or "").strip()[:24] or None
        db().execute(
            "INSERT INTO users(uuid,username,email,full_name,pw,quota,created,customer_id,phone,last_active) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (uid, f["username"], f["email"], f["full_name"][:80], generate_password_hash(f["password"]),
             plans["FREE"]["storage_gb"] * GB, now(), cid, phone, now())
        )
        os.makedirs(os.path.join(STORAGE, "users", uid, "files"), exist_ok=True)
        os.makedirs(os.path.join(STORAGE, "users", uid, "temporary"), exist_ok=True)
        flash("Account created with the FREE plan. Please log in." + (" Log in to continue with the Pro payment." if f.get("plan") == "PRO" else ""))
        return redirect(url_for("login", next="/pay") if f.get("plan") == "PRO" else url_for("login"))
    return render_template("register.html", plans=plans, sel=sel)

@app.route("/logout", methods=["POST"])
def logout():
    if session.get("sid"): db().execute("UPDATE sessions SET revoked=1 WHERE sid=?", (session["sid"],))
    session.clear(); return redirect(url_for("home"))

# ---------- user area ----------
def purge_old():
    old = (datetime.utcnow() - timedelta(days=int(S()['trash_days']))).strftime("%Y-%m-%d %H:%M:%S")
    for r in db().execute("SELECT f.*,u.uuid AS uu FROM files f JOIN users u ON u.id=f.user_id WHERE deleted_at<?", (old,)).fetchall():
        kill_file(r, r["uu"])

def fpath(uuid_, stored): return os.path.join(STORAGE, "users", uuid_, "files", stored)

def kill_file(r, uuid_):
    try: os.remove(fpath(uuid_, r["stored"]))
    except FileNotFoundError: pass
    db().execute("DELETE FROM files WHERE id=?", (r["id"],)); snap_usage(r["user_id"])

def own_file(fid):
    r = db().execute("SELECT * FROM files WHERE id=? AND user_id=?", (fid, cur_user()["id"])).fetchone()
    if not r: abort(404)
    if r["folder_id"] in closed_folders(cur_user()): abort(403)
    return r

CATS = {"image": {"jpg","jpeg","png","gif"}, "doc": {"pdf","doc","docx","xls","xlsx","ppt","pptx","txt","csv"}, "video": {"mp4"}, "audio": {"mp3"}, "archive": {"zip","rar"}}
CAT_META = {"image": ("Images","image"), "doc": ("Documents","file"), "video": ("Video","video"), "audio": ("Audio","music"), "archive": ("Archives","archive")}
PER = 48
def pct_of(us, q): return min(100, us * 100 // q) if q else 100
def ftype(ext):
    for k, v in CATS.items():
        if ext in v: return (CAT_META[k][1], (ext or "file").upper())
    return ("file", (ext or "file").upper())

def crumbs_of(fid, uid):
    out = []
    while fid:
        r = db().execute("SELECT * FROM folders WHERE id=? AND user_id=?", (fid, uid)).fetchone()
        if not r: abort(404)
        out.insert(0, r); fid = r["parent_id"]
    return out

@app.route("/dashboard")
@login_required
def dashboard():
    u = cur_user(); c = db(); uid = u["id"]; pro = user_is_pro(u)
    st = c.execute("SELECT (SELECT COUNT(*) FROM files WHERE user_id=? AND deleted_at IS NULL) f,(SELECT COUNT(*) FROM folders WHERE user_id=?) d,(SELECT COUNT(*) FROM files WHERE user_id=? AND deleted_at IS NOT NULL) t", (uid, uid, uid)).fetchone()
    visible, args = visible_files(u)
    recent = c.execute(f"SELECT * FROM files WHERE user_id=? AND deleted_at IS NULL AND {visible} ORDER BY id DESC LIMIT 7", [uid]+args).fetchall()
    blocked = closed_folders(u)
    pinned = [r for r in c.execute("SELECT id,name,color FROM folders WHERE user_id=? AND pinned=1 ORDER BY name COLLATE NOCASE",(uid,)) if r["id"] not in blocked]
    totals = {k: dict(n=0, size=0) for k in CATS}
    for ext, count, size in c.execute(f"SELECT ext,count(*),sum(size) FROM files WHERE user_id=? AND deleted_at IS NULL AND {visible} GROUP BY ext", [uid]+args):
        for key, group in CATS.items():
            if ext in group:
                totals[key]["n"] += count
                totals[key]["size"] += size
                break
    acts = c.execute("SELECT kind,ts FROM events WHERE user_id=? ORDER BY id DESC LIMIT ?", (uid, 20 if pro and can_use(u, "activity") else 6)).fetchall()
    # Pro analytics (real DB data only)
    daily = weekly = monthly = type_dist = growth = []
    if pro and can_use(u, "analytics"):
        daily = c.execute("SELECT day, bytes FROM usage_history WHERE user_id=? ORDER BY day DESC LIMIT 14", (uid,)).fetchall()
        weekly = c.execute("SELECT substr(day,1,7) m, SUM(bytes) s FROM usage_history WHERE user_id=? GROUP BY 1 ORDER BY 1 DESC LIMIT 8", (uid,)).fetchall()
        monthly = c.execute("SELECT substr(day,1,7) m, MAX(bytes) s FROM usage_history WHERE user_id=? GROUP BY 1 ORDER BY 1 DESC LIMIT 12", (uid,)).fetchall()
        type_dist = c.execute("SELECT COALESCE(ext,'') ext, COUNT(*) n, SUM(size) s FROM files WHERE user_id=? AND deleted_at IS NULL GROUP BY ext ORDER BY s DESC LIMIT 12", (uid,)).fetchall()
        growth = list(reversed(daily[:14])) if daily else []
    sub = c.execute("SELECT * FROM subscriptions WHERE user_id=? AND plan='PRO' ORDER BY id DESC LIMIT 1", (uid,)).fetchone()
    ctx = dict(st=st, recent=recent, acts=acts, sets=studio.sets_for(u)[:5], pro=pro, categories=totals, pinned=pinned,
        daily=daily, weekly=weekly, monthly=monthly, type_dist=type_dist, growth=growth,
        sub=sub, can_analytics=pro and can_use(u, "analytics"), can_badge=pro and can_use(u, "badge"),
        can_widgets=pro and can_use(u, "widgets"))
    # Exclusive Pro dashboard for active Pro subscribers
    if pro and feature_policy().get("pro_dashboard", True):
        return render_template("pro_dashboard.html", **ctx)
    return render_template("dashboard.html", **ctx)

def _hex_ok(v, fallback):
    return v if isinstance(v, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", v) else fallback

@app.route("/appearance", methods=["GET", "POST"])
@login_required
def appearance():
    """Premium Appearance Studio â€” Pro only for save; Free can preview upgrade CTA."""
    u = cur_user(); pro = user_is_pro(u); prefs = get_user_prefs(u["id"])
    fx = get_fx(S()); policy = fx.get("features", {})
    if request.method == "POST":
        f = request.form
        if not pro or not policy.get("pro_appearance_studio", policy.get("pro_themes", True)):
            flash("NEXORA PRO is required to save Premium Appearance Studio settings.", "error")
            return redirect(url_for("appearance"))
        action = f.get("action") or "save"
        if action == "reset":
            save_user_prefs(u["id"], dict(DEFAULT_USER_PREFS))
            audit("appearance.reset", "Appearance reset to defaults", actor=u["username"])
            flash("Appearance reset to defaults.")
            return redirect(url_for("appearance"))
        accent = _hex_ok(f.get("accent"), prefs.get("accent", "#2f6bff"))
        pcolor = _hex_ok(f.get("particle_color"), prefs.get("particle_color", "#8fb4ff"))
        theme = f.get("theme", prefs.get("theme", "midnight"))
        if theme not in PRO_THEMES:
            theme = prefs.get("theme", "midnight")
        background = f.get("background", prefs.get("background", "default"))
        if background not in ("default", "gradient", "aurora", "image", "video", "cosmic"):
            background = "default"
        folder_style = f.get("folder_style", "classic")
        if folder_style not in ("classic", "glass", "glow"):
            folder_style = "classic"
        avatar_effect = f.get("avatar_effect", "none")
        if avatar_effect not in ("none", "ring", "pulse", "sparkle"):
            avatar_effect = "none"
        cursor = f.get("cursor", "default")
        if cursor not in ("default", "glow"):
            cursor = "default"
        ptype = f.get("particle_type", "floating")
        if ptype not in PRO_PARTICLE_TYPES:
            ptype = "floating"
        density = f.get("particle_density", "medium")
        if density not in ("low", "medium", "high"):
            density = "medium"
        try:
            pspeed = str(max(0.3, min(3.0, float(f.get("particle_speed") or 1))))
        except (TypeError, ValueError):
            pspeed = "1"
        folder_color = _hex_ok(f.get("folder_color"), prefs.get("folder_color", "#8fb4ff"))
        folder_icon = f.get("folder_icon", "folder")
        if folder_icon not in ("folder", "folder-open"):
            folder_icon = "folder"
        def _pct(name, default):
            try:
                return str(max(0, min(100, int(f.get(name) or default))))
            except (TypeError, ValueError):
                return str(default)
        new = dict(prefs)
        new.update(
            theme=theme if policy.get("pro_themes", True) else DEFAULT_USER_PREFS["theme"],
            background=background if policy.get("pro_themes", True) else "default",
            accent=accent if policy.get("pro_themes", True) else DEFAULT_USER_PREFS["accent"],
            primary_color=_hex_ok(f.get("primary_color"), accent),
            secondary_color=_hex_ok(f.get("secondary_color"), prefs.get("secondary_color", "#8b3dff")),
            progress_color=_hex_ok(f.get("progress_color"), prefs.get("progress_color", accent)),
            overlay_color=_hex_ok(f.get("overlay_color"), prefs.get("overlay_color", "#050814")),
            folder_style=folder_style if policy.get("pro_folders", True) else "classic",
            folder_color=folder_color if policy.get("pro_folders", True) else "#8fb4ff",
            folder_icon=folder_icon if policy.get("pro_folders", True) else "folder",
            avatar_effect=avatar_effect if policy.get("pro_avatars", True) else "none",
            cursor=cursor,
            particles=bool(f.get("particles")) if policy.get("pro_effects", True) else False,
            particle_color=pcolor,
            particle_type=ptype if policy.get("pro_effects", True) else "floating",
            particle_density=density,
            particle_speed=pspeed,
            glass_cards=bool(f.get("glass_cards")),
            smooth_transitions=bool(f.get("smooth_transitions")),
            glow_borders=bool(f.get("glow_borders")),
            bg_brightness=_pct("bg_brightness", 100),
            bg_blur=_pct("bg_blur", 0),
            bg_opacity=_pct("bg_opacity", 100),
            overlay_opacity=_pct("overlay_opacity", 40),
            status_message=(f.get("status_message") or "")[:80],
        )
        # Optional background media (Pro + pro_bg_media)
        if policy.get("pro_bg_media", True):
            lim = feature_limits()
            max_img = int(lim.get("max_bg_image_mb", 8)) * 1024 * 1024
            max_vid = int(lim.get("max_bg_video_mb", 40)) * 1024 * 1024
            media_dir = os.path.join(STORAGE, "users", u["uuid"], "media")
            os.makedirs(media_dir, exist_ok=True)
            img = request.files.get("bg_image")
            if img and img.filename:
                data = img.read(max_img + 1)
                if len(data) <= max_img and (data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n" or data[:6] in (b"GIF87a", b"GIF89a")):
                    ext = "jpg" if data[:3] == b"\xff\xd8\xff" else ("png" if data[:8].startswith(b"\x89PNG") else "gif")
                    name = secrets.token_hex(12) + "." + ext
                    open(os.path.join(media_dir, name), "wb").write(data)
                    old = prefs.get("bg_image")
                    if old:
                        try: os.remove(os.path.join(media_dir, old))
                        except OSError: pass
                    new["bg_image"] = name
                    new["background"] = "image"
            if f.get("clear_bg_image"):
                old = prefs.get("bg_image")
                if old:
                    try: os.remove(os.path.join(media_dir, old))
                    except OSError: pass
                new["bg_image"] = ""
        save_user_prefs(u["id"], new)
        audit("appearance.update", "Appearance Studio saved", actor=u["username"])
        flash("Appearance Studio settings saved.")
        return redirect(url_for("appearance"))
    return render_template(
        "appearance.html",
        prefs=prefs, is_pro=pro, policy=policy,
        themes=PRO_THEMES, particle_types=PRO_PARTICLE_TYPES,
        promo_preview=bool(policy.get("promotional_preview", False)),
    )


@app.route("/media/user-bg/<name>")
@login_required
def user_bg_media(name):
    """Serve Pro user's private background image (owner only)."""
    u = cur_user()
    name = secure_filename(name)
    if not name or ".." in name:
        abort(404)
    prefs = get_user_prefs(u["id"])
    if prefs.get("bg_image") != name:
        abort(404)
    path = os.path.join(STORAGE, "users", u["uuid"], "media", name)
    if not os.path.isfile(path):
        abort(404)
    return send_file(path)


@app.route("/vault", methods=["GET", "POST"])
@login_required
def vault():
    """Premium Secure Vault â€” Pro-only locked space with session unlock."""
    u = cur_user()
    if not user_is_pro(u) or not can_use(u, "vault"):
        flash("Secure Vault is a NEXORA PRO feature.", "error")
        return redirect(url_for("plan"))
    c = db()
    # Ensure a root vault folder exists
    vault_row = c.execute(
        "SELECT * FROM folders WHERE user_id=? AND is_locked=1 AND parent_id IS NULL AND name='Secure Vault' ORDER BY id LIMIT 1",
        (u["id"],),
    ).fetchone()
    if request.method == "POST":
        act = request.form.get("action")
        if act == "create":
            pin = request.form.get("pin") or ""
            if len(pin) < 4 or len(pin) > 64:
                flash("Vault PIN must be 4â€“64 characters.", "error")
                return redirect(url_for("vault"))
            if vault_row:
                flash("Vault already exists.")
                return redirect(url_for("vault"))
            c.execute(
                "INSERT INTO folders(user_id,parent_id,name,created,is_locked,pin_hash) VALUES(?,?,?,?,1,?)",
                (u["id"], None, "Secure Vault", now(), generate_password_hash(pin)),
            )
            audit("vault.create", "Secure Vault created", actor=u["username"])
            flash("Secure Vault created. Remember your PIN â€” it cannot be recovered by support.")
            return redirect(url_for("vault"))
        if act == "unlock" and vault_row:
            pin = request.form.get("pin") or ""
            if check_password_hash(vault_row["pin_hash"] or "", pin):
                idle = int(feature_limits().get("vault_idle_minutes", 15))
                until = (datetime.utcnow() + timedelta(minutes=idle)).strftime("%Y-%m-%d %H:%M:%S")
                session[f"unlock_{vault_row['id']}"] = until
                audit("vault.unlock", "Vault unlocked", actor=u["username"])
                flash("Vault unlocked for this session.")
            else:
                sec("vault_unlock_failed", u["username"], "bad pin")
                flash("Incorrect PIN.", "error")
            return redirect(url_for("vault"))
        if act == "lock" and vault_row:
            session.pop(f"unlock_{vault_row['id']}", None)
            flash("Vault locked.")
            return redirect(url_for("vault"))
        if act == "change_pin" and vault_row:
            old = request.form.get("old_pin") or ""
            newp = request.form.get("new_pin") or ""
            if not check_password_hash(vault_row["pin_hash"] or "", old):
                flash("Current PIN is incorrect.", "error")
                return redirect(url_for("vault"))
            if len(newp) < 4 or len(newp) > 64:
                flash("New PIN must be 4â€“64 characters.", "error")
                return redirect(url_for("vault"))
            c.execute("UPDATE folders SET pin_hash=? WHERE id=? AND user_id=?", (generate_password_hash(newp), vault_row["id"], u["id"]))
            session.pop(f"unlock_{vault_row['id']}", None)
            audit("vault.pin_change", "Vault PIN changed", actor=u["username"])
            flash("PIN updated. Vault is locked â€” unlock with the new PIN.")
            return redirect(url_for("vault"))
    unlocked = bool(vault_row and folder_unlocked(u, vault_row["id"]))
    files_list, folders_list = [], []
    if vault_row and unlocked:
        files_list = c.execute(
            "SELECT * FROM files WHERE user_id=? AND folder_id=? AND deleted_at IS NULL ORDER BY uploaded DESC LIMIT 200",
            (u["id"], vault_row["id"]),
        ).fetchall()
        folders_list = c.execute(
            "SELECT * FROM folders WHERE user_id=? AND parent_id=? ORDER BY name",
            (u["id"], vault_row["id"]),
        ).fetchall()
    return render_template(
        "vault.html",
        vault=vault_row, unlocked=unlocked, files=files_list, folders=folders_list,
        idle_minutes=int(feature_limits().get("vault_idle_minutes", 15)),
    )


@app.route("/tools/duplicates")
@login_required
def duplicates():
    """Duplicate file finder (Pro) â€” groups by sha256 when available, else size+name."""
    u = cur_user()
    if not user_is_pro(u) or not can_use(u, "duplicate_finder"):
        flash("Duplicate finder is a NEXORA PRO feature.", "error")
        return redirect(url_for("plan"))
    rows = db().execute(
        "SELECT id, name, size, sha256, folder_id, created AS uploaded FROM files "
        "WHERE user_id=? AND deleted_at IS NULL AND size>0 ORDER BY size DESC LIMIT 5000",
        (u["id"],),
    ).fetchall()
    groups = {}
    for r in rows:
        if r["folder_id"] in closed_folders(u): continue
        key = (r["sha256"] if r["sha256"] else f"sz:{r['size']}|{r['name'].lower()}")
        groups.setdefault(key, []).append(r)
    dups = [g for g in groups.values() if len(g) > 1]
    dups.sort(key=lambda g: -g[0]["size"])
    return render_template("duplicates.html", groups=dups[:100])

@app.route("/files")
@login_required
def files():
    purge_old(); u = cur_user(); a = request.args
    view = a.get("view", "all"); q = a.get("q", "").strip(); fid = a.get("folder", type=int); sort = a.get("sort", "new"); typ = a.get("type", ""); page = max(1, a.get("page", 1, type=int))
    collection = None
    cid = a.get("collection", type=int)
    focus = a.get("focus", type=int)
    if cid:
        collection = studio.collection_for(cid)
    if cid or focus: view="files"
    if view not in ("all", "files", "recent", "fav", "trash"): view = "all"
    if q and view == "all": view = "files"
    if view!="all": fid=None
    if fid and view == "all":
        r = require_folder_access(u, fid)
        if r is not None: return r
    crumbs = crumbs_of(fid, u["id"]) if view == "all" else []
    w, p = ["user_id=?", "deleted_at IS NOT NULL" if view == "trash" else "deleted_at IS NULL"], [u["id"]]
    visible, args = visible_files(u)
    w.append(visible)
    p.extend(args)
    if view == "fav": w.append("fav=1")
    if view == "all": w.append("folder_id IS ?"); p.append(fid)
    if q:
        w.append("(instr(lower(name), lower(?)) OR EXISTS (SELECT 1 FROM file_notes n WHERE n.file_id=files.id AND instr(lower(n.note), lower(?))))")
        p.extend([q[:255],q[:255]])
    if cid:
        w.append("id IN (SELECT file_id FROM collection_files WHERE collection_id=?)")
        p.append(cid)
    if focus:
        w.append("id=?")
        p.append(focus)
    if typ in CATS: w.append("ext IN (%s)" % ",".join("?" * len(CATS[typ]))); p += sorted(CATS[typ])
    # Pro advanced filters
    if user_is_pro(u):
        min_mb = a.get("min_mb", type=float)
        max_mb = a.get("max_mb", type=float)
        after = (a.get("after") or "").strip()
        before = (a.get("before") or "").strip()
        if min_mb is not None and 0 < min_mb < 2**42:
            w.append("size >= ?"); p.append(int(min_mb * 1024 * 1024))
        if max_mb is not None and 0 < max_mb < 2**42:
            w.append("size <= ?"); p.append(int(max_mb * 1024 * 1024))
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", after):
            w.append("created >= ?"); p.append(after + " 00:00:00")
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", before):
            w.append("created <= ?"); p.append(before + " 23:59:59")
    order = "id DESC" if view == "recent" else {"new": "id DESC", "old": "id ASC", "name": "name COLLATE NOCASE", "size": "size DESC"}.get(sort, "id DESC")
    where = " AND ".join(w); total = db().execute(f"SELECT COUNT(*) FROM files WHERE {where}", p).fetchone()[0]
    if view == "recent": total = min(total, PER)
    pages = max(1, -(-total // PER)); page = min(page, pages)
    rows = db().execute(f"SELECT * FROM files WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?", p + [PER, (page - 1) * PER]).fetchall()
    folders = db().execute("SELECT d.*,(SELECT COUNT(*) FROM files WHERE folder_id=d.id AND deleted_at IS NULL) n FROM folders d WHERE user_id=? AND parent_id IS ? ORDER BY name COLLATE NOCASE", (u["id"], fid)).fetchall() if view == "all" and not typ else []
    unlocked_ids = {fd["id"] for fd in (folders or []) if fd["is_locked"] and folder_unlocked(u, fd["id"])}
    if fid and folder_unlocked(u, fid):
        unlocked_ids.add(fid)
    current_folder = db().execute("SELECT * FROM folders WHERE id=? AND user_id=?", (fid, u["id"])).fetchone() if fid else None
    return render_template("files.html", files=rows, folders=folders, unlocked_ids=unlocked_ids, current_folder=current_folder, collection=collection, focus=focus, total=total,
                           allf=[d for d in db().execute("SELECT * FROM folders WHERE user_id=? ORDER BY name", (u["id"],)) if d['id'] not in closed_folders(u)],
                           crumbs=crumbs, view=view, q=q, sort=sort, typ=typ, page=page, pages=pages, folder_id=fid)

@app.route("/files/bulk", methods=["POST"])
@login_required
def files_bulk():
    u = cur_user(); ids = request.form.getlist("ids", type=int); op = request.form.get("op"); c = db(); back = redirect(request.referrer if (request.referrer or "").startswith(request.host_url) else url_for("files"))
    if not ids: flash("Nothing selected."); return back
    rows = c.execute(f"SELECT * FROM files WHERE user_id=? AND id IN ({','.join('?' * len(ids))})", [u["id"]] + ids).fetchall()
    if any(row["folder_id"] in closed_folders(u) for row in rows):
        abort(403)
    if op == "download":
        tmp = tempfile.TemporaryFile(); names = set(); n = 0
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as z:
            for r in rows:
                if r["deleted_at"] or not os.path.isfile(fpath(u["uuid"], r["stored"])): continue
                nm = r["name"]; base, ext = os.path.splitext(nm); i = 1
                while nm in names: nm = f"{base} ({i}){ext}"; i += 1
                names.add(nm); z.write(fpath(u["uuid"], r["stored"]), nm); n += 1
        if not n: flash("No downloadable files selected."); return back
        tmp.seek(0); c.execute("INSERT INTO events(kind,user_id,ts) VALUES('download',?,?)", (u["id"], now()))
        return send_file(tmp, as_attachment=True, download_name="nexora-files.zip", mimetype="application/zip")
    if op == "move":
        t = request.form.get("folder", type=int) or None
        if t: require_folder_access(u, t)
        for r in rows: c.execute("UPDATE files SET folder_id=?, modified=? WHERE id=?", (t, now(), r["id"]))
        flash(f"Moved {len(rows)} file(s).")
    elif op == "delete":
        for r in rows: c.execute("UPDATE files SET deleted_at=? WHERE id=?", (now(), r["id"]))
        flash(f"Moved {len(rows)} file(s) to the Recycle Bin.")
    elif op == "restore":
        for r in rows: c.execute("UPDATE files SET deleted_at=NULL WHERE id=?", (r["id"],))
        flash(f"Restored {len(rows)} file(s).")
    elif op == "purge":
        for r in rows: kill_file(r, u["uuid"])
        flash(f"Permanently deleted {len(rows)} file(s).")
    elif op == "fav":
        for r in rows: c.execute("UPDATE files SET fav=1 WHERE id=?", (r["id"],))
        flash(f"Starred {len(rows)} file(s).")
    else: abort(400)
    return back

@app.route("/folder/<int:fid>/organize", methods=["POST"])
@login_required
def organize_folder(fid):
    u = cur_user()
    c = db()
    require_folder_access(u, fid)
    if request.form.get("action") == "pin":
        c.execute("UPDATE folders SET pinned=1-pinned WHERE id=? AND user_id=?", (fid,u["id"]))
        flash("Dashboard shortcuts updated.")
    elif request.form.get("action") == "edit":
        name = request.form.get("name","").strip()
        color = request.form.get("color","")
        if not name or len(name)>80 or name in (".","..") or any(x in name for x in "/\\") or not re.fullmatch("#[0-9A-Fa-f]{6}", color):
            abort(400)
        c.execute("UPDATE folders SET name=?,color=? WHERE id=? AND user_id=?", (name,color,fid,u["id"]))
        flash("Folder updated.")
    else:
        abort(400)
    return redirect(url_for("folders_page"))


@app.route("/folders")
@login_required
def folders_page():
    user = cur_user()
    q = request.args.get("q", "").strip()[:100]
    hidden = closed_folders(user)
    import json
    keys = (user["id"],q,json.dumps(list(hidden)))
    clause = """ FROM folders d WHERE d.user_id=? AND instr(lower(d.name),lower(?))>0
               AND (d.parent_id IS NULL OR d.parent_id NOT IN (SELECT value FROM json_each(?)))"""
    total=db().execute("SELECT COUNT(*)"+clause,keys).fetchone()[0]
    pages=max(1,(total+35)//36)
    page=max(1,min(request.args.get("page",1,type=int),pages))
    rows=db().execute("""SELECT d.*,
        (SELECT COUNT(*) FROM files WHERE folder_id=d.id AND deleted_at IS NULL) n,
        (SELECT COALESCE(SUM(size),0) FROM files WHERE folder_id=d.id AND deleted_at IS NULL) s"""
        +clause+" ORDER BY pinned DESC,name COLLATE NOCASE,d.id LIMIT 36 OFFSET ?", (*keys,(page-1)*36)).fetchall()

    return render_template("folders.html", rows=rows,hidden=hidden,q=q,page=page,pages=pages,total=total)

@app.route("/storage")
@login_required
def storage():
    u = cur_user(); c = db(); pro = user_is_pro(u); uid = u["id"]
    CAT_META = {"image": ("Images", "image"), "doc": ("Documents", "file"), "video": ("Videos", "video"), "audio": ("Audio", "file"), "archive": ("Archives", "file"), "other": ("Other", "file")}
    agg = {k: {"s": 0, "n": 0} for k in list(CATS) + ["other"]}
    for r in c.execute("SELECT ext,SUM(size) s,COUNT(*) n FROM files WHERE user_id=? AND deleted_at IS NULL GROUP BY ext", (uid,)):
        k = next((k for k, v in CATS.items() if r["ext"] in v), "other"); agg[k]["s"] += r["s"]; agg[k]["n"] += r["n"]
    cats = [(agg[k], *CAT_META[k]) for k in list(CATS) + ["other"] if agg[k]["n"] or k != "other"]
    daily = []; top_accessed = []
    if pro and can_use(u, "analytics"):
        daily = list(reversed(c.execute("SELECT day, bytes FROM usage_history WHERE user_id=? ORDER BY day DESC LIMIT 30", (uid,)).fetchall()))
        # most recently touched files as "frequently accessed" proxy (real data)
        top_accessed = c.execute("SELECT * FROM files WHERE user_id=? AND deleted_at IS NULL ORDER BY COALESCE(modified, created) DESC LIMIT 8", (uid,)).fetchall()
    visible, params = visible_files(u)
    return render_template("storage.html", cats=cats, total=sum(a["s"] for a in agg.values()),
        big=c.execute(f"SELECT * FROM files WHERE user_id=? AND deleted_at IS NULL AND {visible} ORDER BY size DESC LIMIT ?", [uid]+params+[10 if pro else 5]).fetchall(),
        trash=c.execute("SELECT COALESCE(SUM(size),0) FROM files WHERE user_id=? AND deleted_at IS NOT NULL", (uid,)).fetchone()[0],
        pro=pro, can_analytics=pro and can_use(u, "analytics"), daily=daily, top_accessed=[r for r in top_accessed if r["folder_id"] not in closed_folders(u)])


@app.route("/trash/empty", methods=["POST"])
@login_required
def trash_empty():
    u = cur_user(); rows = db().execute("SELECT * FROM files WHERE user_id=? AND deleted_at IS NOT NULL", (u["id"],)).fetchall()
    for r in rows: kill_file(r, u["uuid"])
    flash(f"Recycle Bin emptied ({len(rows)} file(s))."); return redirect(url_for("storage"))

@app.route("/upload", methods=["POST"])
@login_required
def upload():
    u = cur_user(); fid = request.form.get("folder", type=int)
    if fid: require_folder_access(u, fid)
    tdir = os.path.join(STORAGE, "users", u["uuid"], "temporary"); os.makedirs(tdir, exist_ok=True)
    os.makedirs(os.path.join(STORAGE, "users", u["uuid"], "files"), exist_ok=True)
    ok = 0; errs = []; xhr = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    note = (lambda m: errs.append(m)) if xhr else flash
    for f in request.files.getlist("files"):
        name = studio.display_name(f.filename or "") or "file"; ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
        if ext not in ALLOWED or ext not in S()["allowed_types"].split(","): note(f"{f.filename}: file type not allowed."); continue
        tmp = os.path.join(tdir, uuid.uuid4().hex); f.save(tmp); size = os.path.getsize(tmp)
        if size > int(S()["max_upload_mb"]) * 1024 * 1024: os.remove(tmp); note(f"{name}: exceeds the upload size limit."); continue
        with open(tmp, "rb") as fh: head = fh.read(16)
        sigs = SIGS.get(ext)
        bad = (sigs and not any(head.startswith(s) for s in sigs)) or (ext == "mp4" and head[4:8] != b"ftyp") or (ext in ("txt","csv") and b"\x00" in head)
        if bad: os.remove(tmp); note(f"{name}: content does not match its extension."); continue
        stored = uuid.uuid4().hex; c = db()
        c.execute("BEGIN IMMEDIATE")           # atomic quota check + metadata insert
        try:
            if used(u["id"]) + size > u["quota"]:
                c.execute("ROLLBACK"); os.remove(tmp); note(f"{name}: not enough storage space."); continue
            shutil.move(tmp, fpath(u["uuid"], stored))
            c.execute("INSERT INTO files(user_id,folder_id,name,stored,size,ext,created) VALUES(?,?,?,?,?,?,?)", (u["id"], fid, name, stored, size, ext, now()))
            c.execute("COMMIT"); ok += 1; c.execute("INSERT INTO events(kind,user_id,ts) VALUES('upload',?,?)", (u["id"], now())); snap_usage(u["id"])
        except Exception:
            c.execute("ROLLBACK"); 
            for p in (tmp, fpath(u["uuid"], stored)):
                if os.path.exists(p): os.remove(p)
            raise
    if xhr: return jsonify(ok=ok, errors=errs)
    if ok: flash(f"{ok} file(s) uploaded.")
    return redirect(url_for("files", folder=fid) if fid else url_for("files"))


@app.route("/folder/<int:fid>/lock", methods=["POST"])
@login_required
def folder_lock(fid):
    u = cur_user()
    if not can_use(u, "folders") and not user_is_pro(u):
        flash("Password-protected folders require NEXORA PRO.", "error")
        return redirect(request.referrer if (request.referrer or "").startswith(request.host_url) else url_for("files"))
    row = db().execute("SELECT * FROM folders WHERE id=? AND user_id=?", (fid, u["id"])).fetchone()
    if not row: abort(404)
    require_folder_access(u, fid)
    pin = (request.form.get("pin") or "").strip()
    if len(pin) < 4 or len(pin) > 32:
        flash("PIN must be 4â€“32 characters.", "error")
        return redirect(request.referrer if (request.referrer or "").startswith(request.host_url) else url_for("files"))
    db().execute("UPDATE folders SET is_locked=1, pin_hash=? WHERE id=? AND user_id=?",
                 (generate_password_hash(pin), fid, u["id"]))
    session.pop(f"unlock_{fid}", None)
    audit("folder.lock", f"Locked folder {fid}", actor=u["username"], target=str(fid))
    flash("Folder is now password-protected.")
    return redirect(request.referrer if (request.referrer or "").startswith(request.host_url) else url_for("files"))

@app.route("/folder/<int:fid>/unlock", methods=["POST"])
@login_required
def folder_unlock(fid):
    u = cur_user()
    row = db().execute("SELECT * FROM folders WHERE id=? AND user_id=?", (fid, u["id"])).fetchone()
    if not row: abort(404)
    if not row["is_locked"]:
        flash("Folder is not locked.")
        return redirect(request.referrer if (request.referrer or "").startswith(request.host_url) else url_for("files"))
    pin = (request.form.get("pin") or "").strip()
    if not pin or not check_password_hash(row["pin_hash"] or "", pin):
        sec("folder_unlock_fail", u["username"], f"folder={fid}")
        flash("Incorrect PIN.", "error")
        return redirect(request.referrer if (request.referrer or "").startswith(request.host_url) else url_for("files"))
    # Unlock for 30 minutes of inactivity (or until logout)
    from datetime import datetime, timedelta
    until = (datetime.utcnow() + timedelta(minutes=30)).strftime("%Y-%m-%d %H:%M:%S")
    session[f"unlock_{fid}"] = until
    audit("folder.unlock", f"Unlocked folder {fid}", actor=u["username"], target=str(fid))
    flash("Folder unlocked for this session.")
    return redirect(url_for("files", folder=fid))

@app.route("/folder/<int:fid>/relock", methods=["POST"])
@login_required
def folder_relock(fid):
    u = cur_user()
    row = db().execute("SELECT * FROM folders WHERE id=? AND user_id=?", (fid, u["id"])).fetchone()
    if not row: abort(404)
    session.pop(f"unlock_{fid}", None)
    flash("Folder locked again.")
    return redirect(request.referrer if (request.referrer or "").startswith(request.host_url) else url_for("files"))

@app.route("/folder/<int:fid>/unlock-remove", methods=["POST"])
@login_required
def folder_remove_lock(fid):
    u = cur_user()
    row = db().execute("SELECT * FROM folders WHERE id=? AND user_id=?", (fid, u["id"])).fetchone()
    if not row: abort(404)
    pin = (request.form.get("pin") or "").strip()
    if row["is_locked"] and (not pin or not check_password_hash(row["pin_hash"] or "", pin)):
        flash("Correct PIN required to remove protection.", "error")
        return redirect(request.referrer if (request.referrer or "").startswith(request.host_url) else url_for("files"))
    db().execute("UPDATE folders SET is_locked=0, pin_hash=NULL WHERE id=? AND user_id=?", (fid, u["id"]))
    session.pop(f"unlock_{fid}", None)
    audit("folder.unlock_remove", f"Removed lock from folder {fid}", actor=u["username"], target=str(fid))
    flash("Password protection removed.")
    return redirect(request.referrer if (request.referrer or "").startswith(request.host_url) else url_for("files"))


# ========== PRO: Secure share links ==========
@app.route("/share/create", methods=["POST"])
@login_required
def share_create():
    u = cur_user()
    if not can_use(u,"shares_advanced"):
        flash("Secure sharing is a Pro feature.", "error")
        return redirect(request.referrer if (request.referrer or "").startswith(request.host_url) else url_for("files"))
    f = request.form
    file_id = f.get("file_id", type=int)
    folder_id = f.get("folder_id", type=int)
    if not file_id and not folder_id:
        flash("Select a file or folder to share.", "error")
        return redirect(request.referrer if (request.referrer or "").startswith(request.host_url) else url_for("files"))
    if file_id:
        row = own_file(file_id)
        if not row: abort(404)
    if folder_id:
        if not db().execute("SELECT 1 FROM folders WHERE id=? AND user_id=?", (folder_id, u["id"])).fetchone():
            abort(404)
        # Do not allow sharing locked folders without unlock
        require_folder_access(u, folder_id)
    pw = (f.get("password") or "").strip()
    password_hash = generate_password_hash(pw) if pw else None
    expires_days = f.get("expires_days", type=int)
    expires_at = None
    if expires_days and 1 <= expires_days <= 365:
        from datetime import datetime, timedelta
        expires_at = (datetime.utcnow() + timedelta(days=expires_days)).strftime("%Y-%m-%d %H:%M:%S")
    max_dl = f.get("max_downloads", type=int)
    if max_dl is not None and max_dl < 1:
        max_dl = None
    allow_download = int(f.get("allow_download") in ("1","on"))
    allow_preview = int(f.get("allow_preview") in ("1","on"))
    if not allow_download and (not allow_preview or not file_id or row["ext"] not in ("png","jpg","jpeg","gif","pdf","txt","csv","mp4","mp3")):
        flash("Enable downloads or choose a file that supports preview.", "error")
        return redirect(url_for("files"))
    token = secrets.token_urlsafe(24)
    db().execute(
        "INSERT INTO share_links(token,user_id,file_id,folder_id,password_hash,expires_at,max_downloads,allow_download,allow_preview,note,created) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (token, u["id"], file_id, folder_id, password_hash, expires_at, max_dl, allow_download, allow_preview, (f.get("note") or "")[:120], now())
    )
    audit("share.create", f"token={token[:8]}â€¦ file={file_id} folder={folder_id}", actor=u["username"])
    flash(f"Share link created. Copy it from the Shares page.")
    return redirect(url_for("shares_page"))

@app.route("/shares")
@login_required
def shares_page():
    u = cur_user()
    if not user_is_pro(u):
        flash("Secure sharing is a Pro feature.", "error")
        return redirect(url_for("dashboard"))
    rows = db().execute(
        "SELECT s.*, f.name AS file_name, d.name AS folder_name FROM share_links s "
        "LEFT JOIN files f ON f.id=s.file_id LEFT JOIN folders d ON d.id=s.folder_id "
        "WHERE s.user_id=? AND s.revoked_at IS NULL ORDER BY s.id DESC", (u["id"],)
    ).fetchall()
    return render_template("shares.html", shares=rows)

@app.route("/share/<int:sid>/revoke", methods=["POST"])
@login_required
def share_revoke(sid):
    u = cur_user()
    row = db().execute("SELECT * FROM share_links WHERE id=? AND user_id=?", (sid, u["id"])).fetchone()
    if not row: abort(404)
    db().execute("UPDATE share_links SET revoked_at=? WHERE id=?", (now(), sid))
    audit("share.revoke", f"id={sid}", actor=u["username"])
    flash("Share link revoked.")
    return redirect(url_for("shares_page"))

@app.route("/s/<token>", methods=["GET", "POST"])
def share_public(token):
    """Public share access â€” no login required, full backend enforcement."""
    row = db().execute("SELECT * FROM share_links WHERE token=? AND revoked_at IS NULL", (token,)).fetchone()
    if not row:
        return render_template("error.html", code=404, msg="This share link is invalid or has been revoked."), 404
    # Expiry
    if row["expires_at"] and row["expires_at"] < now():
        return render_template("error.html", code=410, msg="This share link has expired."), 410
    # Download limit
    if row["max_downloads"] is not None and row["download_count"] >= row["max_downloads"]:
        return render_template("error.html", code=410, msg="Download limit reached for this share link."), 410
    # Password
    if row["password_hash"]:
        if request.method == "POST":
            pw = (request.form.get("password") or "").strip()
            if not check_password_hash(row["password_hash"], pw):
                flash("Incorrect password.", "error")
                return render_template("share_gate.html", token=token, needs_password=True)
            session[f"share_ok_{token}"] = now()
        elif not session.get(f"share_ok_{token}"):
            return render_template("share_gate.html", token=token, needs_password=True)
    # Resolve target
    file_row = folder_row = None
    if row["file_id"]:
        file_row = db().execute("SELECT * FROM files WHERE id=? AND deleted_at IS NULL AND user_id=?", (row["file_id"],row["user_id"])).fetchone()
        if not file_row:
            return render_template("error.html", code=404, msg="The shared file is no longer available."), 404
        owner = db().execute("SELECT uuid FROM users WHERE id=?", (row["user_id"],)).fetchone()
    if row["folder_id"]:
        folder_row = db().execute("SELECT * FROM folders WHERE id=? AND user_id=?", (row["folder_id"],row["user_id"])).fetchone()
        if not folder_row:
            return render_template("error.html", code=404, msg="The shared folder is no longer available."), 404
    action = request.args.get("action") or request.form.get("action")
    if action == "download" and file_row:
        inline = request.args.get("inline") == "1"
        if inline and (not row["allow_preview"] or file_row["ext"] not in ("png","jpg","jpeg","gif","pdf","txt","csv","mp4","mp3")): abort(403)
        if not inline and not row["allow_download"]: abort(403)
        owner = db().execute("SELECT uuid FROM users WHERE id=?", (row["user_id"],)).fetchone()
        p = fpath(owner["uuid"], file_row["stored"])
        if not os.path.isfile(p):
            abort(404)
        if not inline and request.method != "HEAD":
            changed = db().execute("UPDATE share_links SET download_count=download_count+1 WHERE id=? AND revoked_at IS NULL AND (max_downloads IS NULL OR download_count<max_downloads)", (row["id"],))
            if not changed.rowcount: abort(403)
        mime = "text/plain" if inline and file_row["ext"] in ("csv","txt") else None
        return send_file(p, as_attachment=not inline, download_name=file_row["name"],mimetype=mime)
    return render_template("share_view.html", share=row, file=file_row, folder=folder_row, token=token)

# ========== PRO: File version history ==========
def save_file_version(u, file_row, max_versions=5):
    """Copy current stored file to versions/ before overwrite. Returns True if saved."""
    if not user_is_pro(u):
        return False
    try:
        src = fpath(u["uuid"], file_row["stored"])
        if not os.path.isfile(src):
            return False
        ver_dir = os.path.join(STORAGE, "users", u["uuid"], "versions")
        os.makedirs(ver_dir, exist_ok=True)
        next_ver = (db().execute("SELECT COALESCE(MAX(version),0)+1 FROM file_versions WHERE file_id=?", (file_row["id"],)).fetchone()[0] or 1)
        stored_name = f"{file_row['id']}_v{next_ver}_{secrets.token_hex(4)}"
        dest = os.path.join(ver_dir, stored_name)
        shutil.copy2(src, dest)
        size = os.path.getsize(dest)
        db().execute(
            "INSERT INTO file_versions(file_id,user_id,version,stored,size,created) VALUES(?,?,?,?,?,?)",
            (file_row["id"], u["id"], next_ver, stored_name, size, now())
        )
        # Prune old versions beyond max
        old = db().execute(
            "SELECT id, stored FROM file_versions WHERE file_id=? ORDER BY version DESC LIMIT -1 OFFSET ?",
            (file_row["id"], max_versions)
        ).fetchall()
        for o in old:
            try:
                op = os.path.join(ver_dir, o["stored"])
                if os.path.isfile(op):
                    os.remove(op)
            except OSError:
                pass
            db().execute("DELETE FROM file_versions WHERE id=?", (o["id"],))
        return True
    except Exception:
        return False

@app.route("/file/<int:fid>/versions")
@login_required
def file_versions(fid):
    u = cur_user()
    if not user_is_pro(u):
        flash("File version history is a Pro feature.", "error")
        return redirect(url_for("files"))
    r = own_file(fid)
    rows = db().execute(
        "SELECT * FROM file_versions WHERE file_id=? AND user_id=? ORDER BY version DESC",
        (fid, u["id"])
    ).fetchall()
    return render_template("file_versions.html", file=r, versions=rows)

@app.route("/file/<int:fid>/version/<int:vid>/download")
@login_required
def file_version_download(fid, vid):
    u = cur_user()
    if not user_is_pro(u):
        abort(403)
    own_file(fid)
    v = db().execute("SELECT * FROM file_versions WHERE id=? AND file_id=? AND user_id=?", (vid, fid, u["id"])).fetchone()
    if not v: abort(404)
    p = os.path.join(STORAGE, "users", u["uuid"], "versions", v["stored"])
    if not os.path.isfile(p): abort(404)
    name = f"v{v['version']}_{own_file(fid)['name']}"
    return send_file(p, as_attachment=True, download_name=name)

@app.route("/file/<int:fid>/version/<int:vid>/restore", methods=["POST"])
@login_required
def file_version_restore(fid, vid):
    u = cur_user()
    if not user_is_pro(u):
        flash("Version restore is a Pro feature.", "error")
        return redirect(url_for("files"))
    r = own_file(fid)
    v = db().execute("SELECT * FROM file_versions WHERE id=? AND file_id=? AND user_id=?", (vid, fid, u["id"])).fetchone()
    if not v: abort(404)
    src = os.path.join(STORAGE, "users", u["uuid"], "versions", v["stored"])
    if not os.path.isfile(src):
        flash("Version file missing on disk.", "error")
        return redirect(url_for("file_versions", fid=fid))
    # Save current as a new version first
    save_file_version(u, r, max_versions=10)
    dest = fpath(u["uuid"], r["stored"])
    shutil.copy2(src, dest)
    size = os.path.getsize(dest)
    db().execute("UPDATE files SET size=?, modified=?, sha256=NULL WHERE id=?", (size, now(), fid))
    audit("file.version_restore", f"file={fid} version={v['version']}", actor=u["username"])
    flash(f"Restored version {v['version']}.")
    return redirect(url_for("file_versions", fid=fid))

# ========== PRO: Tools (duplicates, large files) ==========
@app.route("/tools")
@login_required
def pro_tools():
    u = cur_user()
    if not user_is_pro(u):
        flash("Pro Tools require an active Pro subscription.", "error")
        return redirect(url_for("dashboard"))
    c = db()
    # Largest files
    largest = c.execute(
        "SELECT id, name, size, ext, created FROM files WHERE user_id=? AND deleted_at IS NULL ORDER BY size DESC LIMIT 30",
        (u["id"],)
    ).fetchall()
    # Potential duplicates by name+size
    dups = c.execute(
        "SELECT name, size, COUNT(*) n, GROUP_CONCAT(id) ids FROM files "
        "WHERE user_id=? AND deleted_at IS NULL GROUP BY name, size HAVING n>1 ORDER BY size DESC LIMIT 40",
        (u["id"],)
    ).fetchall()
    # Type breakdown
    types = c.execute(
        "SELECT COALESCE(ext,'') ext, COUNT(*) n, SUM(size) s FROM files WHERE user_id=? AND deleted_at IS NULL GROUP BY ext ORDER BY s DESC LIMIT 20",
        (u["id"],)
    ).fetchall()
    return render_template("pro_tools.html", largest=largest, dups=dups, types=types)

@app.route("/folder/new", methods=["POST"])
@login_required
def folder_new():
    u = cur_user(); pid = request.form.get("parent", type=int); name = request.form["name"].strip()[:80]
    if pid: require_folder_access(u, pid)
    if not studio.clean_name(name,80): flash("Enter a valid folder name without slashes.", "error")
    else: db().execute("INSERT INTO folders(user_id,parent_id,name,created) VALUES(?,?,?,?)", (u["id"], pid, name, now()))
    return redirect(request.referrer if (request.referrer or "").startswith(request.host_url) else url_for("files"))

@app.route("/file/<int:fid>/<act>", methods=["GET", "POST"])
@login_required
def file_act(fid, act):
    u = cur_user(); r = own_file(fid); c = db()
    if act == "download":
        p = fpath(u["uuid"], r["stored"]); 
        if not os.path.isfile(p): abort(404)
        inline = request.args.get("inline") and r["ext"] in ("png","jpg","jpeg","gif","pdf","txt","csv","mp4","mp3")
        if not inline and request.method != "HEAD":
            c.execute("INSERT INTO events(kind,user_id,ts) VALUES('download',?,?)", (u["id"], now()))
            try:
                import monitor as mon
                mon.record_download_bytes(u["id"], int(r["size"] or os.path.getsize(p)))
            except Exception:
                pass
        mt = "text/plain; charset=utf-8" if inline and r["ext"] in ("txt", "csv") else (mimetypes.guess_type(r["name"])[0] or "application/octet-stream")
        return send_file(p, as_attachment=not inline, download_name=r["name"], mimetype=mt)
    if request.method != "POST": abort(405)
    if act == "rename":
        n = studio.display_name(request.form["name"]) 
        if "." in n and n.rsplit(".", 1)[-1].lower() == r["ext"]: c.execute("UPDATE files SET name=?, modified=? WHERE id=?", (n, now(), fid))
        else: flash("Invalid name (keep the same extension).")
    elif act == "delete": c.execute("UPDATE files SET deleted_at=? WHERE id=?", (now(), fid))
    elif act == "restore": c.execute("UPDATE files SET deleted_at=NULL WHERE id=?", (fid,))
    elif act == "purge": kill_file(r, u["uuid"])
    elif act == "fav": c.execute("UPDATE files SET fav=1-fav WHERE id=?", (fid,))
    elif act == "move":
        t = request.form.get("folder", type=int) or None
        if t: require_folder_access(u, t)
        c.execute("UPDATE files SET folder_id=?, modified=? WHERE id=?", (t, now(), fid))
    else: abort(404)
    return redirect(request.referrer if (request.referrer or "").startswith(request.host_url) else url_for("files"))

@app.route("/plan")
@login_required
def plan():
    u = cur_user(); plans = db().execute("SELECT * FROM plans WHERE COALESCE(status,'published')='published' AND available=1 ORDER BY COALESCE(sort_order,0), name").fetchall()
    return render_template("plan.html", plans=plans, used=used(u["id"]),
        stats=db().execute("SELECT (SELECT COUNT(*) FROM files WHERE user_id=? AND deleted_at IS NULL) f,(SELECT COUNT(*) FROM folders WHERE user_id=?) d", (u["id"], u["id"])).fetchone(), pays=db().execute("SELECT * FROM payments WHERE user_id=? ORDER BY id DESC", (u["id"],)).fetchall())

@app.route("/plan/pro", methods=["POST"])
@login_required
def buy_pro():   # kept for old links: the real flow is /pay (manual UPI verification)
    return redirect(url_for("pay"))

IMG_SIGS = {b"\x89PNG": "png", b"\xff\xd8\xff": "jpg", b"GIF8": "gif"}
def save_image(f, folder, limit=2 * 1024 * 1024):
    """Validate by magic bytes (PNG/JPG/GIF/WebP only, never SVG) and store under a random name. Returns (filename, error)."""
    if not f or not f.filename: return None, None
    data = f.read(limit + 1)
    if len(data) > limit: return None, f"Image is larger than {limit // 1048576} MB."
    ext = next((e for sg, e in IMG_SIGS.items() if data.startswith(sg)), "webp" if data[:4] == b"RIFF" and data[8:12] == b"WEBP" else None)
    if not ext: return None, "Only PNG, JPG, GIF or WebP images are allowed."
    name = secrets.token_hex(16) + "." + ext
    with open(os.path.join(folder, name), "wb") as fh: fh.write(data)
    return name, None

@app.route("/profile", methods=["GET", "POST"])
@app.route("/settings", methods=["GET", "POST"])
@login_required
def profile():
    u = cur_user(); c = db()
    if request.method == "POST":
        op = request.form.get("op", "password"); f = request.form
        if op == "password":
            n = f["new"]
            if not check_password_hash(u["pw"], f["old"]): flash("Current password is wrong.")
            elif len(n) < int(S()["pw_min"]) or not re.search(r"\d", n) or not re.search(r"[A-Za-z]", n) or n == f["old"]: flash("New password: letters and digits, long enough, different from the old one.")
            else:
                c.execute("UPDATE users SET pw=?, must_change=0 WHERE id=?", (generate_password_hash(n), u["id"])); flash("Password changed."); return redirect(url_for("dashboard"))
        elif op == "profile":
            em = f["email"].strip()
            if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", em): flash("Invalid email.")
            elif c.execute("SELECT 1 FROM users WHERE email=? AND id!=?", (em, u["id"])).fetchone(): flash("That email is already in use.")
            else: c.execute("UPDATE users SET full_name=?, email=? WHERE id=?", (f["full_name"].strip()[:80], em, u["id"])); flash("Profile updated.")
        elif op == "avatar":
            name, err = save_image(request.files.get("avatar"), AVATAR_DIR)
            if err or not name: flash(err or "Choose an image.")
            else:
                if u["avatar"]:
                    try: os.remove(os.path.join(AVATAR_DIR, u["avatar"]))
                    except OSError: pass
                c.execute("UPDATE users SET avatar=? WHERE id=?", (name, u["id"])); flash("Profile picture updated.")
        elif op == "notify": c.execute("UPDATE users SET notify=? WHERE id=?", (1 if f.get("notify") else 0, u["id"])); flash("Preferences saved.")
        elif op == "others": c.execute("UPDATE sessions SET revoked=1 WHERE user_id=? AND is_admin=0 AND sid!=?", (u["id"], session.get("sid"))); flash("Other devices were logged out.")
        return redirect(url_for("profile"))
    return render_template("settings.html", sess=c.execute("SELECT rowid rid,* FROM sessions WHERE user_id=? AND is_admin=0 AND revoked=0 ORDER BY last_seen DESC", (u["id"],)).fetchall(), cur_sid=session.get("sid"))

@app.route("/settings/session/<int:rid>", methods=["POST"])
@login_required
def session_revoke(rid):
    u = cur_user(); db().execute("UPDATE sessions SET revoked=1 WHERE rowid=? AND user_id=? AND is_admin=0", (rid, u["id"])); flash("Session revoked."); return redirect(url_for("profile"))

@app.route("/avatar")
@login_required
def avatar():
    f = cur_user()["avatar"]
    if not f or not re.fullmatch(r"[0-9a-f]{32}\.(png|jpg|gif|webp)", f) or not os.path.isfile(os.path.join(AVATAR_DIR, f)): abort(404)
    return send_file(os.path.join(AVATAR_DIR, f))

@app.route("/brand/<name>")
def brand_file(name):
    p = os.path.join(BRAND_DIR, name)
    if not re.fullmatch(r"[0-9a-f]{32}\.(png|jpg|gif|webp)", name) or not os.path.isfile(p): abort(404)
    return send_file(p, max_age=3600)

@app.route("/notifications/read", methods=["POST"])
@login_required
def notes_read():
    db().execute("UPDATE notifications SET read_at=? WHERE user_id=? AND read_at IS NULL", (now(), cur_user()["id"])); return redirect(request.referrer if (request.referrer or "").startswith(request.host_url) else url_for("files"))

@app.route("/page/<name>")
def page(name):
    if name not in ("privacy", "terms"): abort(404)
    return render_template("page.html", title=name.title(), body=S()[name])

def disk():
    t, us, fr = shutil.disk_usage(STORAGE); return t, us, fr

FONTCSS = {"system": Markup("DM Sans,system-ui,Segoe UI,sans-serif"), "serif": Markup("Georgia,serif"), "mono": Markup("ui-monospace,Consolas,monospace")}
ICONS = ["share","device","trash","lock","zap","layers","download","user","drive","shield","cloud","folder","star","chart","check","image","video","file","mail","globe"]
def safe_url(u):
    u = (u or "").strip()
    return u if re.match(r"^(/|#|https://|http://|mailto:)", u) and not u.startswith("//") else "#"
def cards(text, default="layers"):
    out = []
    for line in (text or "").splitlines():
        p = [x.strip() for x in line.split("|")]
        if not p[0] or (len(p) > 3 and p[3].lower() == "hidden"): continue
        out.append(dict(title=p[0], desc=p[1] if len(p) > 1 else "", icon=p[2] if len(p) > 2 and p[2] in ICONS else default))
    return out
def links(text): return [(c["title"], safe_url(c["desc"])) for c in cards(text) if safe_url(c["desc"]) != "#"]
def ua_name(ua):
    ua = ua or ""; b = next((n for k, n in (("Edg/", "Edge"), ("Firefox", "Firefox"), ("Chrome", "Chrome"), ("Safari", "Safari")) if k in ua), "Browser")
    o = next((n for k, n in (("Windows", "Windows"), ("Android", "Android"), ("iPhone", "iOS"), ("Mac OS", "macOS"), ("Linux", "Linux")) if k in ua), "device")
    return f"{b} on {o}"
@pass_context
def brand(c, kind="header"):
    S_ = c.get("S") or DEFAULTS; sz = int(S_.get("logo_size") or 36); nm = escape(S_.get("site_name", ""))
    main = S_.get("logo") or ""; alt = S_.get("logo_footer") if kind == "footer" else S_.get("logo_mobile")
    def img(f, cls): return Markup(f'<img class="{cls}" src="/brand/{escape(f)}" alt="{nm}" style="height:{sz}px;width:auto">')
    if kind == "footer": return img(alt or main, "") if (alt or main) else DEFAULT_LOGO(sz)
    if not main: return DEFAULT_LOGO(sz)
    return img(main, "logo-desk" + (" has-mob" if alt else "")) + (img(alt, "logo-mob") if alt else Markup(""))
def DEFAULT_LOGO(sz):
    return Markup(f'<img src="/static/mark.svg" width="{sz}" height="{sz}" alt="">')
app.jinja_env.globals.update(ic=lambda n, c="": Markup(f'<svg class="ic {escape(c)}" aria-hidden="true"><use href="#i-{escape(n)}"/></svg>'), brand=brand, cards=cards, links=links, safe_url=safe_url, ftype=ftype, ua_name=ua_name)

init_db()
sys.modules.setdefault("app", sys.modules[__name__])
import admin  # noqa: E402  (separate Super Admin Control Center blueprint)
import admin2, uploads, extras, payments  # noqa: E402,F401
import desktop_api  # noqa: E402  â€” NEXORA Drive for Desktop API (additive)


@app.route("/monitor")
@login_required
def transfer_monitor():
    """Pro Live Transfer & Speed Monitor page."""
    u = cur_user()
    if not user_is_pro(u) or not can_use(u, "speed_monitor"):
        flash("Live Speed Monitor is a NEXORA PRO feature.", "error")
        return redirect(url_for("plan"))
    return render_template("monitor.html")

app.register_blueprint(admin.bp)
app.register_blueprint(uploads.bp)
import monitor
app.register_blueprint(monitor.bp)
app.register_blueprint(desktop_api.bp)
import studio
studio.install(app)


@app.route("/ad/media/<path:name>")
def ad_media_public(name):
    name = os.path.basename(name)
    path = os.path.join(STORAGE, "ads", name)
    if not os.path.isfile(path):
        abort(404)
    return send_file(path)

@app.route("/ad/<int:aid>/click")
def ad_click(aid):
    row = db().execute("SELECT * FROM ads WHERE id=? AND status='published'", (aid,)).fetchone()
    if not row:
        abort(404)
    track_ad(aid, "click")
    url = row["cta_url"] or "/"
    if url.startswith("javascript:") or url.startswith("data:"):
        url = "/"
    return redirect(url)

@app.route("/ad/<int:aid>/download")
def ad_download(aid):
    row = db().execute("SELECT * FROM ads WHERE id=? AND status='published'", (aid,)).fetchone()
    if not row or not row["file_path"]:
        abort(404)
    track_ad(aid, "download")
    path = os.path.join(STORAGE, "ads", row["file_path"])
    if not os.path.isfile(path):
        abort(404)
    return send_file(path, as_attachment=True, download_name=row["file_name"] or row["file_path"])

@app.route("/ad/<int:aid>/ping", methods=["POST"])
def ad_ping(aid):
    kind = (request.json or {}).get("kind") or request.form.get("kind") or "impression"
    if db().execute("SELECT 1 FROM ads WHERE id=? AND status='published'", (aid,)).fetchone():
        track_ad(aid, kind if kind in ("impression", "play") else "impression")
    return jsonify(ok=True)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "reset-admin":   # admin recovery from the server console
        with app.app_context():
            tmp = secrets.token_urlsafe(9) + "1a"
            db().execute("UPDATE users SET pw=?, must_change=1, status='active' WHERE role='admin' AND id=(SELECT MIN(id) FROM users WHERE role='admin')", (generate_password_hash(tmp),))
            print("Admin password reset. Temporary password:", tmp)
        sys.exit()
    app.run(host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "5000")))

