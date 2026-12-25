"""نسخه ۴۵ سامانه همیار دانش؛ مبر (نسخه ۴۰) با شناسه انتشار مستقل."""
from flask import Flask, request, redirect, url_for, render_template_string, session, abort, Response, send_file
import sqlite3
import csv
import secrets
import jdatetime
import os
import re
import hmac
import shutil
import json
import io
import urllib.request
import urllib.parse
import urllib.error
from pathlib import Path
from datetime import datetime, timedelta
from werkzeug.security import generate_password_hash, check_password_hash
from urllib.parse import urlparse, quote

APP_VERSION = "45"
app = Flask(__name__)
BASE_DIR = Path(__file__).resolve().parent
# داده‌های قابل‌نوشتن APK در فضای خصوصی برنامه نگهداری می‌شوند؛
# فایل‌های ثابت مانند فونت و آیکون همچنان از کنار همین فایل خوانده می‌شوند.
DATA_DIR = Path(os.environ.get("CHAMRAN_DATA_DIR", str(BASE_DIR / "production_data")))
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB = str(DATA_DIR / "school.db")

# کلید پایدار و تصادفی؛ در صورت استفاده از چند سرور، SECRET_KEY یکسان را
# در متغیر محیطی همه سرورها تنظیم کنید.
SECRET_FILE = DATA_DIR / ".flask_secret"

def check_admin_database():
    con = connect()
    try:
        row = con.execute("""
            SELECT username, role, active, length(password_hash)
            FROM users WHERE username = 'zaery'
        """).fetchone()
        return {
            "database": DB,
            "admin": tuple(row) if row else "NOT FOUND"
        }
    finally:
        con.close()


def load_secret_key():
    env_key = os.environ.get("SECRET_KEY")
    if env_key:
        if len(env_key) < 32:
            raise RuntimeError("SECRET_KEY باید حداقل ۳۲ نویسه تصادفی داشته باشد.")
        return env_key

    # خواندن کلید پایدار پیش از ساخت کلید جدید.
    try:
        key = SECRET_FILE.read_text(encoding="utf-8").strip()
        if len(key) >= 32:
            return key
    except FileNotFoundError:
        pass

    # ایجاد اتمیک مانع می‌شود چند worker هم‌زمان کلیدهای متفاوت بسازند؛
    # این وضعیت می‌تواند نشست کاربران را به‌صورت تصادفی نامعتبر کند.
    key = secrets.token_urlsafe(48)
    try:
        fd = os.open(str(SECRET_FILE), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        key = SECRET_FILE.read_text(encoding="utf-8").strip()
        if len(key) < 32:
            raise RuntimeError("کلید نشست سامانه معتبر نیست؛ فایل .flask_secret را بررسی کنید.")
        return key
    with os.fdopen(fd, "w", encoding="utf-8") as secret_handle:
        secret_handle.write(key)
        secret_handle.flush()
        os.fsync(secret_handle.fileno())
    return key

app.secret_key = load_secret_key()

@app.route("/version")
def app_version():
    return {"app": "سامانه همیار دانش", "version": APP_VERSION}, 200
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "0") == "1",
    PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
    SESSION_REFRESH_EACH_REQUEST=True,
    MAX_CONTENT_LENGTH=2 * 1024 * 1024,
)

GRADES = [
    "دهم تجربی", "دهم انسانی ۱", "دهم انسانی ۲",
    "یازدهم انسانی ۱", "یازدهم انسانی ۲",
    "دوازدهم انسانی ۱", "دوازدهم انسانی ۲", "دوازدهم تجربی"
]
POSITIONS = ["مدیر", "معاون آموزشی", "معاون اجرایی", "معاون پرورشی", "دبیر"]


# فهرست دروس متوسطه دوم؛ بر اساس پایه و رشته
SUBJECTS_BY_GRADE = {
    "دهم تجربی": [
        "فارسی ۱", "نگارش ۱", "دین و زندگی ۱", "عربی، زبان قرآن ۱", "زبان انگلیسی ۱",
        "ریاضی ۱", "زیست‌شناسی ۱", "فیزیک ۱", "شیمی ۱", "آزمایشگاه علوم تجربی ۱",
        "جغرافیای ایران", "آمادگی دفاعی", "تفکر و سواد رسانه‌ای", "کارگاه کارآفرینی و تولید",
        "هنر", "تربیت بدنی"
    ],
    "دهم انسانی ۱": [
        "فارسی ۱", "نگارش ۱", "دین و زندگی ۱", "عربی، زبان قرآن ۱", "زبان انگلیسی ۱",
        "ریاضی و آمار ۱", "علوم و فنون ادبی ۱", "منطق", "اقتصاد", "جامعه‌شناسی ۱",
        "تاریخ ۱", "جغرافیای ایران", "آمادگی دفاعی", "تفکر و سواد رسانه‌ای",
        "کارگاه کارآفرینی و تولید", "هنر", "تربیت بدنی"
    ],
    "دهم انسانی ۲": [
        "فارسی ۱", "نگارش ۱", "دین و زندگی ۱", "عربی، زبان قرآن ۱", "زبان انگلیسی ۱",
        "ریاضی و آمار ۱", "علوم و فنون ادبی ۱", "منطق", "اقتصاد", "جامعه‌شناسی ۱",
        "تاریخ ۱", "جغرافیای ایران", "آمادگی دفاعی", "تفکر و سواد رسانه‌ای",
        "کارگاه کارآفرینی و تولید", "هنر", "تربیت بدنی"
    ],
    "یازدهم انسانی ۱": [
        "فارسی ۲", "نگارش ۲", "دین و زندگی ۲", "عربی، زبان قرآن ۲", "زبان انگلیسی ۲",
        "ریاضی و آمار ۲", "علوم و فنون ادبی ۲", "فلسفه ۱", "روان‌شناسی",
        "جامعه‌شناسی ۲", "تاریخ ۲", "جغرافیا ۲", "انسان و محیط زیست",
        "آزمایشگاه علوم تجربی ۲", "تربیت بدنی"
    ],
    "یازدهم انسانی ۲": [
        "فارسی ۲", "نگارش ۲", "دین و زندگی ۲", "عربی، زبان قرآن ۲", "زبان انگلیسی ۲",
        "ریاضی و آمار ۲", "علوم و فنون ادبی ۲", "فلسفه ۱", "روان‌شناسی",
        "جامعه‌شناسی ۲", "تاریخ ۲", "جغرافیا ۲", "انسان و محیط زیست",
        "آزمایشگاه علوم تجربی ۲", "تربیت بدنی"
    ],
    "دوازدهم انسانی ۱": [
        "فارسی ۳", "نگارش ۳", "دین و زندگی ۳", "عربی، زبان قرآن ۳", "زبان انگلیسی ۳",
        "ریاضی و آمار ۳", "علوم و فنون ادبی ۳", "فلسفه ۲", "جامعه‌شناسی ۳",
        "تاریخ ۳", "جغرافیا ۳", "سلامت و بهداشت", "هویت اجتماعی", "تربیت بدنی"
    ],
    "دوازدهم انسانی ۲": [
        "فارسی ۳", "نگارش ۳", "دین و زندگی ۳", "عربی، زبان قرآن ۳", "زبان انگلیسی ۳",
        "ریاضی و آمار ۳", "علوم و فنون ادبی ۳", "فلسفه ۲", "جامعه‌شناسی ۳",
        "تاریخ ۳", "جغرافیا ۳", "سلامت و بهداشت", "هویت اجتماعی", "تربیت بدنی"
    ],
    "دوازدهم تجربی": [
        "فارسی ۳", "نگارش ۳", "دین و زندگی ۳", "عربی، زبان قرآن ۳", "زبان انگلیسی ۳",
        "ریاضی ۳", "زیست‌شناسی ۳", "فیزیک ۳", "شیمی ۳", "سلامت و بهداشت",
        "هویت اجتماعی", "تربیت بدنی"
    ],

    "دهم ریاضی فیزیک": [
        "فارسی ۱", "نگارش ۱", "دین و زندگی ۱", "عربی، زبان قرآن ۱", "زبان انگلیسی ۱",
        "ریاضی ۱", "هندسه ۱", "فیزیک ۱", "شیمی ۱", "آزمایشگاه علوم تجربی ۱",
        "جغرافیای ایران", "آمادگی دفاعی", "تفکر و سواد رسانه‌ای",
        "کارگاه کارآفرینی و تولید", "هنر", "تربیت بدنی"
    ],
    "یازدهم ریاضی فیزیک": [
        "فارسی ۲", "نگارش ۲", "دین و زندگی ۲", "عربی، زبان قرآن ۲", "زبان انگلیسی ۲",
        "حسابان ۱", "هندسه ۲", "آمار و احتمال", "فیزیک ۲", "شیمی ۲",
        "آزمایشگاه علوم تجربی ۲", "انسان و محیط زیست", "تربیت بدنی"
    ],
    "دوازدهم ریاضی فیزیک": [
        "فارسی ۳", "نگارش ۳", "دین و زندگی ۳", "عربی، زبان قرآن ۳", "زبان انگلیسی ۳",
        "حسابان ۲", "هندسه ۳", "ریاضیات گسسته", "فیزیک ۳", "شیمی ۳",
        "سلامت و بهداشت", "هویت اجتماعی", "تربیت بدنی"
    ],

}

STYLE = """
<style>
*{box-sizing:border-box}
body{font-family:Tahoma;background:#eef2f7;margin:0;padding:12px;direction:rtl;color:#263746}
header{background:#193f67;color:white;padding:18px 10px;text-align:center;border-radius:13px}
.card{background:white;padding:16px;margin-top:15px;border-radius:12px;box-shadow:0 3px 12px #ddd}
input,select,textarea{width:100%;padding:11px;margin:7px 0 13px;border:1px solid #ccc;border-radius:8px;font-family:Tahoma;font-size:14px}
textarea{min-height:75px}
button,.btn{background:#194c7c;color:white;border:0;padding:10px 13px;border-radius:8px;text-decoration:none;display:inline-block;margin:3px;font-family:Tahoma;cursor:pointer}
.delete{background:#c62828}.edit{background:#e69500}.green{background:#218838}.gray{background:#607080}
table{width:100%;border-collapse:collapse;min-width:850px}
td,th{border:1px solid #ddd;padding:8px;text-align:center;font-size:13px}
th{background:#193f67;color:white}.tablebox{overflow-x:auto}
label{font-weight:bold}.stats{display:grid;grid-template-columns:repeat(2,1fr);gap:9px}
.stat{background:#eaf2fa;padding:14px 5px;border-radius:10px;text-align:center;border-right:5px solid #194c7c}
.number{font-size:24px;font-weight:bold;color:#193f67;margin-bottom:5px}
.menu{display:grid;grid-template-columns:repeat(2,1fr);gap:8px}.menu a{text-align:center;padding:14px 5px}
a{word-break:break-word}
.linkbox{background:#eaf2fa;padding:12px;border-radius:8px;direction:ltr;text-align:left;overflow-wrap:anywhere}
.notice{padding:12px;background:#fff4df;border-right:4px solid #e69500;border-radius:8px}
@media(max-width:600px){body{padding:7px}.card{padding:12px}.menu{grid-template-columns:1fr}}
</style>
"""

def connect():
    con = sqlite3.connect(DB, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout=30000")
    con.execute("PRAGMA foreign_keys=ON")
    return con

def normalize_digits(value):
    if value is None:
        return ""
    table = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
    return str(value).translate(table).strip()

def persian_digits(value):
    """تبدیل ارقام انگلیسی به فارسی برای نمایش تاریخ در صفحات سامانه."""
    return str(value).translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))


def today_shamsi():
    return persian_digits(jdatetime.date.today().strftime("%Y/%m/%d"))


def shamsi_to_gregorian(raw_date):
    """تبدیل تاریخ ورودی شمسی به قالب میلادی ISO برای ذخیره در دیتابیس."""
    raw = normalize_digits(raw_date).replace("-", "/").replace(".", "/")
    parts = raw.split("/")
    if len(parts) != 3:
        raise ValueError("تاریخ باید به شکل ۱۴۰۵/۰۹/۱۱ وارد شود.")
    year, month, day = map(int, parts)
    if year < 1300 or year > 1600:
        raise ValueError("سال شمسی معتبر نیست.")
    g = jdatetime.date(year, month, day).togregorian()
    return g.strftime("%Y-%m-%d")


def shamsi_month_range(raw_month):
    """شروع و پایان بازه ماه شمسی به شکل تاریخ میلادی ISO."""
    raw = normalize_digits(raw_month).replace("-", "/").replace(".", "/")
    parts = raw.split("/")
    if len(parts) != 2:
        raise ValueError("ماه باید به شکل ۱۴۰۵/۰۹ وارد شود.")
    year, month = map(int, parts)
    if year < 1300 or year > 1600 or not 1 <= month <= 12:
        raise ValueError("ماه شمسی معتبر نیست.")
    start = jdatetime.date(year, month, 1).togregorian()
    if month == 12:
        next_start = jdatetime.date(year + 1, 1, 1).togregorian()
    else:
        next_start = jdatetime.date(year, month + 1, 1).togregorian()
    return start.strftime("%Y-%m-%d"), next_start.strftime("%Y-%m-%d"), f"{year:04d}/{month:02d}"


def to_shamsi(date_text):
    """تبدیل تاریخ ذخیره‌شده یا ورودی به تاریخ شمسی قابل نمایش."""
    if not date_text:
        return ""
    raw = normalize_digits(date_text).strip()
    try:
        # تاریخ دیتابیس به شکل میلادی YYYY-MM-DD ذخیره می‌شود.
        if re.fullmatch(r"\d{4}-\d{1,2}-\d{1,2}", raw):
            y, m, d = map(int, raw.split("-"))
            result = jdatetime.date.fromgregorian(year=y, month=m, day=d)
        else:
            normalized = raw.replace("-", "/").replace(".", "/")
            parts = normalized.split("/")
            if len(parts) != 3:
                return persian_digits(raw)
            y, m, d = map(int, parts)
            if y >= 1700:
                result = jdatetime.date.fromgregorian(year=y, month=m, day=d)
            else:
                result = jdatetime.date(y, m, d)
        return persian_digits(result.strftime("%Y/%m/%d"))
    except (ValueError, TypeError, OverflowError):
        return persian_digits(raw)


def normalize_person_name(value):
    """یکسان‌سازی فاصله و حروف عربی/فارسی برای تطبیق نام دبیر."""
    value = str(value or "").strip()
    value = value.replace("ي", "ی").replace("ك", "ک").replace("‌", " ")
    return " ".join(value.split())


def shamsi_to_gregorian(date_text):
    """پذیرش تاریخ شمسی با ارقام فارسی/انگلیسی و جداکننده‌های رایج.
    اگر سال ورودی میلادی باشد (۱۷۰۰ به بالا)، همان تاریخ میلادی ذخیره می‌شود.
    خروجی همیشه برای دیتابیس به شکل YYYY-MM-DD میلادی است.
    """
    text = normalize_digits(date_text).strip()
    if not text:
        return None
    for separator in ("-", ".", "\\"):
        text = text.replace(separator, "/")
    parts = [part.strip() for part in text.split("/")]
    if len(parts) != 3 or not all(part.isdigit() for part in parts):
        raise ValueError("تاریخ نامعتبر است")
    year, month, day = map(int, parts)
    if year >= 1700:
        return datetime(year, month, day).date().isoformat()
    # اعتبارسنجی تاریخ شمسی و تبدیل قطعی به تاریخ میلادی برای دیتابیس.
    return jdatetime.date(year, month, day).togregorian().isoformat()

def val(name):
    return request.form.get(name, "").strip()

def ensure_columns(con, table, definitions):
    existing = {r["name"] for r in con.execute(f"PRAGMA table_info({table})")}
    for name, definition in definitions.items():
        if name not in existing:
            con.execute(f'ALTER TABLE "{table}" ADD COLUMN "{name}" {definition}')

def create_tables():
    con = connect()
    try:
        con.execute("""CREATE TABLE IF NOT EXISTS users(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL,
            display_name TEXT NOT NULL DEFAULT '',
            active INTEGER NOT NULL DEFAULT 1,
            must_change_password INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS teachers(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL, first_name TEXT DEFAULT '', last_name TEXT DEFAULT '',
            personnel_no TEXT DEFAULT '', national_code TEXT, position TEXT,
            field TEXT, experience TEXT, phone TEXT)""")
        con.execute("""CREATE TABLE IF NOT EXISTS school_manager(
            id INTEGER PRIMARY KEY CHECK(id=1),
            name TEXT, national_code TEXT, position TEXT,
            field TEXT, experience TEXT, phone TEXT)""")
        con.execute("""CREATE TABLE IF NOT EXISTS students(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL, national_code TEXT, grade TEXT,
            father_name TEXT, parent_phone TEXT, phone TEXT,
            address TEXT, notes TEXT)""")
        con.execute("""CREATE TABLE IF NOT EXISTS classes(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL DEFAULT '',
            grade TEXT, subject TEXT, teacher TEXT,
            field TEXT DEFAULT '',
            class_date TEXT, class_time TEXT, link TEXT,
            access_code TEXT, meeting_link TEXT)""")
        con.execute("""CREATE TABLE IF NOT EXISTS teacher_subject_assignments(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            teacher_id INTEGER NOT NULL,
            grade TEXT NOT NULL,
            subject TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(teacher_id, grade, subject),
            FOREIGN KEY(teacher_id) REFERENCES teachers(id) ON DELETE CASCADE
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS student_grades(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL,
            subject TEXT NOT NULL,
            term TEXT NOT NULL,
            score REAL NOT NULL CHECK(score >= 0 AND score <= 20),
            description TEXT DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(student_id) REFERENCES students(id) ON DELETE CASCADE
        )""")
        con.execute("CREATE INDEX IF NOT EXISTS idx_student_grades_student ON student_grades(student_id)")
        con.execute("""CREATE TABLE IF NOT EXISTS attendance(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            class_id INTEGER NOT NULL,
            student_id INTEGER NOT NULL,
            attendance_date TEXT NOT NULL,
            status TEXT NOT NULL,
            note TEXT DEFAULT '',
            recorded_by TEXT DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(class_id, student_id, attendance_date),
            FOREIGN KEY(class_id) REFERENCES classes(id) ON DELETE CASCADE,
            FOREIGN KEY(student_id) REFERENCES students(id) ON DELETE CASCADE
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS sms_logs(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER,
            phone TEXT NOT NULL,
            message TEXT NOT NULL,
            status TEXT NOT NULL,
            provider_response TEXT DEFAULT '',
            sent_by TEXT DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
        con.execute("CREATE INDEX IF NOT EXISTS idx_attendance_date_class ON attendance(class_id, attendance_date)")

        # حضور و غیاب روزانه دبیران و کارکنان؛ مستقل از حضور و غیاب دانش‌آموزان
        con.execute("""CREATE TABLE IF NOT EXISTS staff_attendance(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            teacher_id INTEGER NOT NULL,
            attendance_date TEXT NOT NULL,
            status TEXT NOT NULL,
            note TEXT DEFAULT '',
            recorded_by TEXT DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(teacher_id, attendance_date),
            FOREIGN KEY(teacher_id) REFERENCES teachers(id) ON DELETE CASCADE
        )""")
        con.execute("CREATE INDEX IF NOT EXISTS idx_staff_attendance_date ON staff_attendance(attendance_date)")

        ensure_columns(con, "users", {
            "display_name": "TEXT NOT NULL DEFAULT ''",
            "teacher_id": "INTEGER",
            "must_change_password": "INTEGER NOT NULL DEFAULT 0"
        })
        ensure_columns(con, "teachers", {
            "name": "TEXT", "first_name": "TEXT DEFAULT ''", "last_name": "TEXT DEFAULT ''",
            "personnel_no": "TEXT DEFAULT ''", "national_code": "TEXT", "position": "TEXT",
            "field": "TEXT", "experience": "TEXT", "phone": "TEXT"
        })
        # حساب دبیران قدیمی در هر اجرا به‌صورت ایمن همگام می‌شود.
        # رمز حساب موجود هرگز بازنشانی نمی‌شود؛ فقط حسابِ فاقد سابقه ساخته می‌شود.
        con.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_teacher_id ON users(teacher_id) WHERE teacher_id IS NOT NULL")
        old_teachers = con.execute(
            "SELECT id,name,first_name,last_name,personnel_no FROM teachers "
            "WHERE position='دبیر' OR position IS NULL OR TRIM(position)=''"
        ).fetchall()
        for trow in old_teachers:
            personnel_username = normalize_digits(trow["personnel_no"] or "").strip()
            if not personnel_username or not re.fullmatch(r"[A-Za-z0-9_.-]{1,32}", personnel_username):
                continue
            full_name = (trow["name"] or ((trow["first_name"] or "") + " " + (trow["last_name"] or ""))).strip()
            linked = con.execute("SELECT id,username,role FROM users WHERE teacher_id=?", (trow["id"],)).fetchone()
            if linked:
                conflict = con.execute(
                    "SELECT id FROM users WHERE username=? AND id<>?",
                    (personnel_username, linked["id"])
                ).fetchone()
                if not conflict:
                    con.execute(
                        "UPDATE users SET username=?,role='دبیر',display_name=? WHERE id=?",
                        (personnel_username, full_name, linked["id"])
                    )
                else:
                    con.execute("UPDATE users SET display_name=? WHERE id=?", (full_name, linked["id"]))
                continue
            # اگر حسابی با همین شماره پرسنلی از قبل وجود دارد، در صورت دبیر بودن به پرونده متصلش کن.
            existing = con.execute("SELECT id,role,teacher_id FROM users WHERE username=?", (personnel_username,)).fetchone()
            if existing:
                if existing["role"] == "دبیر" and existing["teacher_id"] is None:
                    con.execute("UPDATE users SET teacher_id=?,display_name=? WHERE id=?",
                                (trow["id"], full_name, existing["id"]))
                continue
            con.execute(
                "INSERT INTO users(username,password_hash,role,display_name,teacher_id,active,must_change_password) "
                "VALUES(?,?,?,?,?,1,1)",
                (personnel_username, generate_password_hash("1234"), "دبیر", full_name, trow["id"])
            )

        ensure_columns(con, "school_manager", {
            "name": "TEXT", "national_code": "TEXT", "position": "TEXT",
            "field": "TEXT", "experience": "TEXT", "phone": "TEXT"
        })
        ensure_columns(con, "students", {
            "name": "TEXT", "national_code": "TEXT", "grade": "TEXT",
            "father_name": "TEXT", "parent_phone": "TEXT", "phone": "TEXT",
            "address": "TEXT", "notes": "TEXT"
        })
        ensure_columns(con, "classes", {
            "title": "TEXT", "grade": "TEXT", "subject": "TEXT",
            "teacher": "TEXT", "field": "TEXT DEFAULT ''",
            "class_date": "TEXT", "class_time": "TEXT",
            "link": "TEXT", "access_code": "TEXT", "meeting_link": "TEXT",
            "google_meet_link": "TEXT", "skyroom_link": "TEXT", "teacher_id": "INTEGER",
            "attendance_only": "INTEGER NOT NULL DEFAULT 0"
        })

        # کدهای خالی و تکراری را بدون حذف رکوردها اصلاح می‌کند.
        missing = con.execute("""
            SELECT id FROM classes
            WHERE access_code IS NULL OR TRIM(access_code)=''
        """).fetchall()
        for row in missing:
            con.execute("UPDATE classes SET access_code=? WHERE id=?",
                        (secrets.token_urlsafe(24), row["id"]))

        duplicates = con.execute("""
            SELECT access_code FROM classes
            WHERE access_code IS NOT NULL AND TRIM(access_code)<>''
            GROUP BY access_code HAVING COUNT(*)>1
        """).fetchall()
        for duplicate in duplicates:
            ids = con.execute(
                "SELECT id FROM classes WHERE access_code=? ORDER BY id",
                (duplicate["access_code"],)
            ).fetchall()
            for row in ids[1:]:
                con.execute("UPDATE classes SET access_code=? WHERE id=?",
                            (secrets.token_urlsafe(24), row["id"]))

        # اگر به هر دلیل ایندکس قدیمی با همین نام اما تعریف متفاوت وجود داشته باشد،
        # فقط همان ایندکس حذف و دوباره ساخته می‌شود؛ هیچ رکوردی حذف نمی‌شود.
        con.execute("DROP INDEX IF EXISTS idx_classes_access_code")
        con.execute("""CREATE UNIQUE INDEX idx_classes_access_code
                       ON classes(access_code)""")

        rows = con.execute("""
            SELECT id, access_code FROM classes
            WHERE access_code IS NOT NULL AND TRIM(access_code)<>''
        """).fetchall()
        for row in rows:
            con.execute("UPDATE classes SET link=? WHERE id=?",
                        ("/class/" + row["access_code"], row["id"]))
        con.commit()
    finally:
        con.close()

def backup_database():
    """پشتیبان سازگار با SQLite؛ پیش از اجرای مهاجرت‌های ساختار دیتابیس."""
    db_path = Path(DB)
    if not db_path.exists():
        return None
    backup_dir = DATA_DIR / "backups"
    backup_dir.mkdir(exist_ok=True)
    backup_path = backup_dir / ("school_before_update_" + datetime.now().strftime("%Y%m%d_%H%M%S") + ".db")
    source = sqlite3.connect(str(db_path))
    destination = sqlite3.connect(str(backup_path))
    try:
        source.backup(destination)
    finally:
        destination.close()
        source.close()
    try:
        backup_path.chmod(0o600)
    except OSError:
        pass
    return str(backup_path)

# پشتیبان اولیه از دیتابیس موجود؛ فایل اصلی دست‌نخورده می‌ماند.
backup_database()
create_tables()

def page(title, content, **kwargs):
    html = """<!doctype html><html lang="fa" dir="rtl"><head>
    <meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <title>سامانه همیار دانش</title>
    <meta name="theme-color" content="#193f67">
    <meta name="description" content="سامانه هوشمند مدیریت همیار دانش">
    <link rel="manifest" href="/manifest.webmanifest">
    <link rel="icon" href="/app-icon.svg" type="image/svg+xml">
    <link rel="apple-touch-icon" href="/app-icon.svg">
    """ + STYLE + """</head><body>
    <header><h2>همیار دانش</h2>
    <h3>سامانه هوشمند مدیریت مدرسه</h3><p>سال تحصیلی ۱۴۰۶-۱۴۰۵</p>
    <h3>""" + title + """</h3></header>""" + content + """</body></html>"""
    if session.get("user_id"):
        html = html.replace(
            "</header>",
            '</header><div class="card" style="text-align:center">'
            '<span>کاربر: {{ session.get("username", "") }} | نقش: {{ session.get("role", "") }}</span>'
            '<a class="btn gray" href="/change-password">تغییر رمز عبور</a>'
            '<form method="post" action="/logout" style="display:inline">'
            '<button class="gray">خروج امن</button></form></div>'
        )
    rendered = render_template_string(html, **kwargs)
    token = session.get("_csrf_token", "")
    hidden = '<input type="hidden" name="_csrf_token" value="' + token + '">'
    # افزودن خودکار توکن به همه فرم‌های POST موجود در صفحات برنامه.
    rendered = re.sub(
        r'(<form\b[^>]*method\s*=\s*["\']post["\'][^>]*>)',
        lambda match: match.group(1) + hidden,
        rendered,
        flags=re.IGNORECASE
    )
    rendered += """
    <script>
    if ('serviceWorker' in navigator) {
        window.addEventListener('load', function () {
            navigator.serviceWorker.register('/service-worker.js').catch(function () {});
        });
    }
    (function () {
        const digits = "۰۱۲۳۴۵۶۷۸۹";
        document.querySelectorAll('input[name="class_date"]').forEach(function (field) {
            field.addEventListener("input", function () {
                field.value = field.value.replace(/[0-9]/g, function (d) {
                    return digits[Number(d)];
                }).replace(/[٠-٩]/g, function (d) {
                    return digits["٠١٢٣٤٥٦٧٨٩".indexOf(d)];
                });
            });
        });
    })();
    </script>
    """
    return rendered

def back(url="/"):
    return '<a class="btn gray" href="' + url + '">بازگشت</a>'

def valid_meeting_link(link):
    """فقط نشانی HTTP/HTTPS دارای میزبان معتبر پذیرفته می‌شود."""
    if not link:
        return True
    try:
        parsed = urlparse(link.strip())
        _ = parsed.port  # پورت نامعتبر باعث ValueError می‌شود.
        return (
            parsed.scheme.lower() in ("http", "https")
            and bool(parsed.hostname)
            and parsed.username is None
            and parsed.password is None
            and not any(ch.isspace() for ch in link)
        )
    except ValueError:
        return False

def make_class_url(code):
    return request.url_root.rstrip("/") + url_for("class_entry", code=code)

def make_jitsi_app_link(meeting_link):
    """ساخت پیوند Intent اندروید برای بازکردن جلسه Jitsi در اپ رسمی."""
    if not meeting_link or not valid_meeting_link(meeting_link):
        return None
    parsed = urlparse(meeting_link.strip())
    # فقط دامنه عمومی Jitsi را به اپ Jitsi هدایت می‌کنیم؛
    # لینک Google Meet و سایر سرویس‌ها همچنان در مرورگر باز می‌شوند.
    if (parsed.hostname or "").lower() not in ("meet.jit.si",):
        return None
    fallback = quote(meeting_link.strip(), safe="")
    return (
        f"intent://{parsed.netloc}{parsed.path}"
        f"{'?' + parsed.query if parsed.query else ''}"
        f"#Intent;scheme=https;package=org.jitsi.meet;"
        f"S.browser_fallback_url={fallback};end"
    )


# ---------------- امنیت، ورود و سطح دسترسی ----------------
VALID_ROLES = ["مدیر", "معاون آموزشی", "معاون اجرایی", "معاون پرورشی", "دبیر", "دانش‌آموز", "ولی"]

@app.before_request
def security_gate():
    # توکن CSRF برای هر نشست.
    if "_csrf_token" not in session:
        session["_csrf_token"] = secrets.token_urlsafe(32)

    # ورود خودکار فقط در نسخه اندرویدی و فقط از اتصال محلی
    if (
        os.environ.get("CHAMRAN_AUTO_LOGIN") == "1"
        and request.remote_addr in ("127.0.0.1", "::1")
        and not session.get("user_id")
    ):
        con = connect()
        try:
            admin = con.execute(
                """SELECT id, username, role FROM users
                   WHERE role=? AND active=1 ORDER BY id LIMIT 1""",
                ("مدیر",)
            ).fetchone()
        finally:
            con.close()

        if admin:
            session.permanent = True
            session["user_id"] = admin["id"]
            session["username"] = admin["username"]
            session["role"] = admin["role"]

    if request.method == "POST":
        sent = request.form.get("_csrf_token", "") or request.headers.get("X-CSRF-Token", "")
        expected = session.get("_csrf_token", "")
        if not sent or not expected or not hmac.compare_digest(sent, expected):
            abort(400, description="درخواست نامعتبر است. صفحه را تازه‌سازی و دوباره تلاش کنید.")

    endpoint = request.endpoint
    public_endpoints = {"login", "setup", "class_entry", "class_join", "static"}
    if endpoint in public_endpoints or endpoint is None:
        return

    user_id = session.get("user_id")
    if not user_id:
        return redirect(url_for("login", next=request.path))

    con = connect()
    try:
        user = con.execute(
            "SELECT id, username, role, active, must_change_password FROM users WHERE id=?",
            (user_id,)
        ).fetchone()
    finally:
        con.close()

    if not user or not user["active"]:
        session.clear()
        return redirect(url_for("login"))

    role = (user["role"] or "").strip()
    session["username"] = user["username"]
    session["role"] = role

    if user["must_change_password"] and endpoint not in {"change_password", "logout"}:
        return redirect(url_for("change_password"))

    # اصل حداقل دسترسی: هر نقش فقط به مسیرهای موردنیاز خود دسترسی دارد.
    role_access = {
        "مدیر": None,  # دسترسی کامل
        "معاون آموزشی": None,  # دسترسی کامل آموزشی، بدون مدیریت حساب‌ها
        "معاون اجرایی": {
            "home", "change_password", "teachers", "add_teacher", "edit_teacher", "delete_teacher",
            "students", "add_student", "student_view", "edit_student",
            "delete_student", "student_report", "report", "classes",
            "add_class", "edit_class", "delete_class", "manager", "logout",
            "grades_entry", "add_student_grade", "delete_student_grade", "report_card",
            "manager_staff_attendance", "save_manager_staff_attendance", "manager_staff_attendance_monthly",
            "teacher_attendance", "save_teacher_attendance", "teacher_send_absent_sms",
            "v22_analytics", "v22_alerts", "v22_export_xlsx", "v22_export_pdf",
            "v22_notifications", "v23_accounts", "v23_teacher_report", "v23_inspection_report"
        },
        "معاون پرورشی": {
            "home", "change_password", "students", "student_view", "student_report", "report_card", "logout"
        },
        "دبیر": {"home", "change_password", "classes", "teacher_classes", "teacher_online_classes_alias", "teacher_update_meeting", "teacher_attendance", "save_teacher_attendance", "teacher_send_absent_sms", "teacher_grades", "teacher_grade_class", "teacher_save_grade", "teacher_grade_assignment", "teacher_save_assignment_grade", "teacher_notifications", "teacher_homework", "teacher_delete_homework", "exam_list", "exam_new", "exam_detail", "exam_add_question", "exam_publish", "exam_grade", "exam_pdf", "logout"},
        "دانش‌آموز": {"home", "change_password", "course_selection", "v23_portal", "student_online_classes", "student_homework", "student_exams", "student_exam_detail", "student_exam_start", "student_exam_take", "student_exam_submit", "student_exam_save_answer", "student_exam_pdf", "logout"},
        "ولی": {"home", "change_password", "v23_portal", "logout"}
    }
    allowed = role_access.get(role, set())
    if allowed is not None and endpoint not in allowed:
        abort(403)

    # مدیریت حساب‌های کاربری فقط در اختیار مدیر اصلی سامانه است.
    if endpoint in {"users", "add_user", "toggle_user", "set_teacher_name"} and role != "مدیر":
        abort(403)
    if endpoint in {"teacher_subject_assignments", "save_teacher_subject_assignment", "delete_teacher_subject_assignment"} and role != "مدیر":
        abort(403)


@app.route("/setup", methods=["GET", "POST"])
def setup():
    con = connect()
    try:
        count = con.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    finally:
        con.close()
    if count:
        return redirect(url_for("login"))

    error = ""
    if request.method == "POST":
        username = val("username")
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")
        if not re.fullmatch(r"[A-Za-z0-9_.-]{4,32}", username):
            error = "نام کاربری باید ۴ تا ۳۲ نویسه و شامل حروف انگلیسی، عدد یا . _ - باشد."
        elif len(password) < 12:
            error = "رمز عبور باید حداقل ۱۲ نویسه داشته باشد."
        elif password != confirm:
            error = "تکرار رمز عبور مطابقت ندارد."
        else:
            con = connect()
            try:
                con.execute(
                    "INSERT INTO users(username,password_hash,role) VALUES(?,?,?)",
                    (username, generate_password_hash(password), "مدیر")
                )
                con.commit()
            except sqlite3.IntegrityError:
                error = "این نام کاربری قبلاً ثبت شده است."
            finally:
                con.close()
            if not error:
                return redirect(url_for("login"))
    content = """
    <div class="card"><h3>راه‌اندازی اولیه مدیر سامانه</h3>
    <p class="notice">این صفحه فقط تا زمان ساخت اولین حساب مدیر فعال است.</p>
    {% if error %}<p class="notice">{{ error }}</p>{% endif %}
    <form method="post">
    <label>نام کاربری (حداقل ۴ نویسه انگلیسی)</label>
    <input name="username" required minlength="4" maxlength="32" autocomplete="username">
    <label>رمز عبور (حداقل ۱۲ نویسه)</label>
    <input name="password" type="password" required minlength="12" autocomplete="new-password">
    <label>تکرار رمز عبور</label>
    <input name="confirm_password" type="password" required minlength="12" autocomplete="new-password">
    <button>ساخت حساب مدیر</button></form></div>"""
    return page("راه‌اندازی امن سامانه", content, error=error)


@app.route("/_diagnose_admin")
def diagnose_admin():
    return check_admin_database()

@app.route("/login", methods=["GET", "POST"])
def login():
    con = connect()
    try:
        user_count = con.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    finally:
        con.close()
    if not user_count:
        return redirect(url_for("setup"))

    error = ""
    if request.method == "POST":
        username = normalize_digits(val("username"))
        password = normalize_digits(request.form.get("password", ""))
        con = connect()
        try:
            user = con.execute(
                "SELECT * FROM users WHERE username=? AND active=1",
                (username,)
            ).fetchone()
        finally:
            con.close()
        if user and check_password_hash(user["password_hash"], password):
            session.clear()
            session.permanent = True
            session["user_id"] = user["id"]
            session["username"] = user["username"]
            session["role"] = user["role"]
            session["_csrf_token"] = secrets.token_urlsafe(32)
            if user["role"] == "دبیر" and user["must_change_password"]:
                return redirect(url_for("change_password"))
            target = request.args.get("next", "")
            # فقط مسیر داخلی مجاز است؛ از open redirect جلوگیری می‌شود.
            if not target.startswith("/") or target.startswith("//"):
                target = url_for("home")
            return redirect(target)
        error = "نام کاربری یا رمز عبور نادرست است."
    content = """
    <div class="card"><h3>ورود به سامانه</h3>
    {% if error %}<p class="notice">{{ error }}</p>{% endif %}
    <form method="post">
    <label>نام کاربری</label><input name="username" required autocomplete="username">
    <label>رمز عبور</label><input name="password" type="password" required autocomplete="current-password">
    <button>ورود امن</button></form>
    <p class="notice">نام کاربری دبیران، شماره پرسنلی ثبت‌شده توسط مدیر است. رمز اولیه 1234 است و در اولین ورود باید تغییر داده شود.</p>
    </div>"""
    return page("ورود کاربران", content, error=error)


@app.route("/change-password", methods=["GET", "POST"])
def change_password():
    con = connect()
    try:
        user = con.execute(
            "SELECT id,password_hash FROM users WHERE id=? AND active=1",
            (session.get("user_id"),)
        ).fetchone()
        if not user:
            session.clear()
            return redirect(url_for("login"))
        error = ""
        if request.method == "POST":
            current_password = normalize_digits(request.form.get("current_password", ""))
            new_password = normalize_digits(request.form.get("new_password", ""))
            confirm_password = normalize_digits(request.form.get("confirm_password", ""))
            if not check_password_hash(user["password_hash"], current_password):
                error = "رمز عبور فعلی نادرست است."
            elif len(new_password) < 8:
                error = "رمز جدید باید دست‌کم ۸ نویسه داشته باشد."
            elif new_password == "1234":
                error = "رمز جدید نباید همان رمز موقت ۱۲۳۴ باشد."
            elif new_password != confirm_password:
                error = "تکرار رمز جدید مطابقت ندارد."
            else:
                con.execute(
                    "UPDATE users SET password_hash=?,must_change_password=0 WHERE id=?",
                    (generate_password_hash(new_password), user["id"])
                )
                con.commit()
                return redirect(url_for("home"))
    finally:
        con.close()
    content = """
    <div class="card"><h3>تغییر رمز عبور</h3>
    <p class="notice">برای حفظ امنیت حساب، رمز موقت را با یک رمز شخصی و قوی جایگزین کنید.</p>
    {% if error %}<p class="notice">{{ error }}</p>{% endif %}
    <form method="post">
    <label>رمز عبور فعلی</label>
    <input name="current_password" type="password" required autocomplete="current-password">
    <label>رمز عبور جدید (حداقل ۸ نویسه)</label>
    <input name="new_password" type="password" required minlength="8" autocomplete="new-password">
    <label>تکرار رمز عبور جدید</label>
    <input name="confirm_password" type="password" required minlength="8" autocomplete="new-password">
    <button class="green">ذخیره رمز جدید</button></form></div>"""
    return page("تغییر رمز عبور", content, error=error)


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/users", methods=["GET"])
def users():
    con = connect()
    try:
        data = con.execute(
            "SELECT id,username,role,display_name,active,created_at FROM users ORDER BY id"
        ).fetchall()
        available_teachers = con.execute(
            "SELECT t.id,t.name,t.personnel_no FROM teachers t "
            "LEFT JOIN users u ON u.teacher_id=t.id "
            "WHERE t.position='دبیر' AND u.id IS NULL ORDER BY t.name"
        ).fetchall()
    finally:
        con.close()
    content = """
    <div class="card"><h3>ایجاد حساب کاربری</h3>
    <form method="post" action="/users/add">
    <label for="new-user-role">نقش کاربر</label>
    <select name="role" id="new-user-role" required>
      <option value="دبیر">دبیر</option>
      <option value="معاون آموزشی">معاون آموزشی</option>
      <option value="معاون اجرایی">معاون اجرایی</option>
      <option value="معاون پرورشی">معاون پرورشی</option>
      <option value="دانش‌آموز">دانش‌آموز</option>
      <option value="ولی">ولی</option>
    </select>
    <div id="ordinary-user-fields">
      <label>نام کاربری انگلیسی</label><input name="username" minlength="4" maxlength="32">
      <label>رمز عبور اولیه (حداقل ۱۲ نویسه)</label><input name="password" type="password" minlength="12">
      <label>نام نمایشی</label><input name="display_name" placeholder="نام و نام خانوادگی">
    </div>
    <div id="teacher-user-fields" style="display:none">
      <label>پرونده دبیر</label><select name="teacher_id" id="teacher-account-select">
        <option value="">انتخاب دبیر</option>
        {% for t in available_teachers %}<option value="{{ t['id'] }}">{{ t['name'] }} — شماره پرسنلی: {{ t['personnel_no'] }}</option>{% endfor %}
      </select>
      {% if not available_teachers %}<p class="notice">پرونده دبیرِ بدون حساب کاربری پیدا نشد. ابتدا از بخش «مدیریت دبیران» پرونده دبیر را ثبت یا بررسی کنید.</p>{% endif %}
      <p class="notice">نام کاربری دبیر، شماره پرسنلی و رمز اولیه ۱۲۳۴ خواهد بود؛ دبیر در اولین ورود باید رمز را تغییر دهد.</p>
    </div>
    <button>ایجاد حساب</button></form>
    <script>
    (function(){const role=document.getElementById('new-user-role');const ordinary=document.getElementById('ordinary-user-fields');const teacher=document.getElementById('teacher-user-fields');
    function update(){const isTeacher=role.value==='دبیر';ordinary.style.display=isTeacher?'none':'block';teacher.style.display=isTeacher?'block':'none';ordinary.querySelectorAll('input').forEach(x=>x.required=!isTeacher);teacher.querySelector('select').required=isTeacher;}
    role.addEventListener('change',update);update();})();
    </script></div>
    <div class="card"><h3>کاربران سامانه</h3><div class="tablebox"><table>
    <tr><th>نام کاربری</th><th>نقش</th><th>نام دبیر مرتبط</th><th>وضعیت</th><th>عملیات</th></tr>
    {% for u in data %}<tr><td>{{ u['username'] }}</td><td>{{ u['role'] }}</td>
    <td>{% if u['role']=='دبیر' %}<form method="post" action="/users/teacher-name/{{ u['id'] }}"><input name="display_name" value="{{ u['display_name'] or '' }}" placeholder="نام دقیق دبیر"><button class="green">ذخیره نام</button></form>{% else %}—{% endif %}</td>
    <td>{{ 'فعال' if u['active'] else 'غیرفعال' }}</td><td>
    {% if u['id'] != current_id %}<form method="post" action="/users/toggle/{{ u['id'] }}">
    <button class="edit">{{ 'غیرفعال‌سازی' if u['active'] else 'فعال‌سازی' }}</button></form>{% else %}حساب جاری{% endif %}
    </td></tr>{% endfor %}</table></div></div>""" + back()
    return page("مدیریت کاربران", content, data=data, roles=VALID_ROLES, available_teachers=available_teachers, current_id=session["user_id"])


@app.route("/users/add", methods=["POST"])
def add_user():
    role = val("role")
    con = connect()
    try:
        if role == "دبیر":
            teacher_id = request.form.get("teacher_id", "").strip()
            if not teacher_id.isdigit():
                return "ابتدا پرونده دبیر را انتخاب کنید.", 400
            teacher = con.execute(
                "SELECT id,name,personnel_no FROM teachers WHERE id=? AND position='دبیر'",
                (int(teacher_id),)
            ).fetchone()
            if not teacher:
                return "پرونده دبیر معتبر نیست.", 404
            username = normalize_digits(teacher["personnel_no"] or "").strip()
            if not username or not re.fullmatch(r"[A-Za-z0-9_.-]{1,32}", username):
                return "شماره پرسنلی دبیر معتبر نیست؛ ابتدا پرونده دبیر را اصلاح کنید.", 400
            linked = con.execute("SELECT id FROM users WHERE teacher_id=? OR username=?", (teacher["id"], username)).fetchone()
            if linked:
                return "برای این دبیر قبلاً حساب کاربری ساخته شده است.", 409
            con.execute(
                "INSERT INTO users(username,password_hash,role,display_name,teacher_id,active,must_change_password) "
                "VALUES(?,?,?,?,?,1,1)",
                (username, generate_password_hash("1234"), "دبیر", teacher["name"], teacher["id"])
            )
        else:
            username = val("username")
            password = request.form.get("password", "")
            display_name = val("display_name")
            if role not in VALID_ROLES or role == "مدیر":
                return "نقش انتخاب‌شده معتبر نیست.", 400
            if not re.fullmatch(r"[A-Za-z0-9_.-]{4,32}", username):
                return "نام کاربری نامعتبر است.", 400
            if len(password) < 12:
                return "رمز عبور باید حداقل ۱۲ نویسه داشته باشد.", 400
            con.execute(
                "INSERT INTO users(username,password_hash,role,display_name) VALUES(?,?,?,?)",
                (username, generate_password_hash(password), role, display_name)
            )
        con.commit()
    except sqlite3.IntegrityError:
        con.rollback()
        return "این نام کاربری یا پرونده دبیر قبلاً به حساب دیگری متصل شده است.", 409
    finally:
        con.close()
    return redirect(url_for("users"))


@app.route("/users/teacher-name/<int:id>", methods=["POST"])
def set_teacher_name(id):
    display_name = val("display_name")
    if not display_name:
        return "نام دبیر الزامی است.", 400
    con = connect()
    try:
        cur = con.execute(
            "UPDATE users SET display_name=? WHERE id=? AND role='دبیر'",
            (display_name, id)
        )
        if cur.rowcount != 1:
            con.rollback()
            return "حساب دبیر پیدا نشد.", 404
        con.commit()
    finally:
        con.close()
    return redirect(url_for("users"))


@app.route("/users/toggle/<int:id>", methods=["POST"])
def toggle_user(id):
    con = connect()
    try:
        con.execute(
            "UPDATE users SET active=CASE WHEN active=1 THEN 0 ELSE 1 END WHERE id=?",
            (id,)
        )
        con.commit()
    finally:
        con.close()
    return redirect(url_for("users"))


@app.after_request
def security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; "
        "script-src 'self' 'unsafe-inline'; img-src 'self' data:; "
        "form-action 'self'; frame-ancestors 'none'; base-uri 'self'"
    )
    if app.config["SESSION_COOKIE_SECURE"]:
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response

# ---------------- پایان بخش امنیت ----------------

@app.route("/")
def home():
    con = connect()
    try:
        manager_row = con.execute("SELECT name FROM school_manager WHERE id=1").fetchone()
        tc = con.execute("SELECT COUNT(*) FROM teachers").fetchone()[0]
        sc = con.execute("SELECT COUNT(*) FROM students").fetchone()[0]
        cc = con.execute("SELECT COUNT(*) FROM classes").fetchone()[0]
        counts = {p: con.execute(
            "SELECT COUNT(*) FROM teachers WHERE position=?", (p,)
        ).fetchone()[0] for p in POSITIONS}
        grade_stats = con.execute(
            "SELECT grade,COUNT(*) n FROM students GROUP BY grade ORDER BY grade"
        ).fetchall()
    finally:
        con.close()
    content = """
    <div class="card"><h3>خوش آمدید</h3>
    <p>مدیر مدرسه: {{ manager or 'ثبت نشده' }}</p>
    <p>تاریخ امروز: {{ today }}</p><p>سال تحصیلی: ۱۴۰۶-۱۴۰۵</p></div>
    <div class="card"><h3>آمار نیروی انسانی</h3><div class="stats">
    <div class="stat"><div class="number">{{ tc + (1 if manager else 0) }}</div>کل کارکنان</div>
    <div class="stat"><div class="number">{{ 1 if manager else 0 }}</div>مدیر</div>
    {% for p in positions %}<div class="stat"><div class="number">{{ counts[p] }}</div>{{ p }}</div>{% endfor %}
    <div class="stat"><div class="number">{{ cc }}</div>کلاس آنلاین</div></div></div>
    <div class="card"><h3>آمار دانش‌آموزان</h3><div class="stats">
    <div class="stat"><div class="number">{{ sc }}</div>کل دانش‌آموزان</div>
    {% for g in grades %}<div class="stat"><div class="number">{{ g['n'] }}</div>{{ g['grade'] or 'بدون پایه' }}</div>{% endfor %}
    </div></div>
    <div class="card"><h3>منوی اصلی</h3><div class="menu">
    {% if (session.get("role") or "").strip() == "دبیر" %}
    <a class="btn green" href="/teacher/classes">ورود به کلاس آنلاین و مدیریت لینک جلسات</a>
    <a class="btn" href="/teacher/attendance">ثبت حضور و غیاب و پیامک اولیا</a>
    <a class="btn green" href="/teacher/grades">ثبت نمرات ماهانه دانش‌آموزان</a>
    <a class="btn green" href="/exams">مدیریت آزمون آنلاین</a>
    {% elif session.get("role") == "دانش‌آموز" %}
    <a class="btn" href="/course-selection">انتخاب دروس</a>
      <a class="btn green" href="/student/exams">آزمون‌های آنلاین من</a>
    {% else %}
    <a class="btn" href="/manager">مدیریت مدیر</a>{% if session.get("role") in ["مدیر", "معاون آموزشی", "معاون اجرایی"] %}<a class="btn green" href="/manager/staff-attendance">حضور و غیاب روزانه دبیران</a>{% endif %}<a class="btn" href="/teachers">مدیریت دبیران</a>
    <a class="btn" href="/students">مدیریت دانش‌آموزان</a>
      {% if session.get("role") == "مدیر" %}<a class="btn green" href="/students#bulk-registration-1">ثبت گروهی دانش‌آموزان (فرم اکسل)</a>{% endif %}
    {% if session.get("role") == "مدیر" %}<a class="btn green" href="/manager/students/add">ثبت فردی اطلاعات دانش‌آموز</a>{% endif %}
    <a class="btn" href="/report">گزارش کارکنان</a>
    <a class="btn" href="/students/report">گزارش دانش‌آموزان</a><a class="btn" href="/classes">مدیریت کلاس‌های آنلاین</a>
    {% if session.get("role") in ["مدیر", "معاون آموزشی"] %}<a class="btn green" href="/exams">مدیریت آزمون آنلاین</a>{% endif %}
    {% if session.get("role") == "مدیر" %}<a class="btn green" href="/users">مدیریت کاربران</a>{% endif %}
    {% if session.get("role") == "مدیر" %}<a class="btn green" href="/manager/teacher-subjects">اختصاص درس به دبیران</a>{% endif %}
    {% endif %}
    </div></div>
    <div class="card" style="text-align:center">تهیه و تنظیم: محمد زائری تمبکی
    <p>معاونت آموزشی همیار دانش</p></div>"""
    return page("داشبورد مدیریتی", content,
        manager=manager_row["name"] if manager_row else None,
        tc=tc, sc=sc, cc=cc, counts=counts, positions=POSITIONS,
        grades=grade_stats, today=today_shamsi())

@app.route("/manager", methods=["GET", "POST"])
def manager():
    con = connect()
    try:
        if request.method == "POST":
            if not val("name"):
                return "نام مدیر الزامی است.", 400
            con.execute("""INSERT OR REPLACE INTO school_manager
                (id,name,national_code,position,field,experience,phone)
                VALUES(1,?,?,?,?,?,?)""",
                (val("name"), val("national_code"), "مدیر",
                 val("field"), val("experience"), val("phone")))
            con.commit()
            return redirect(url_for("manager"))
        data = con.execute("SELECT * FROM school_manager WHERE id=1").fetchone()
    finally:
        con.close()
    content = """
    <div class="card"><h3>ثبت و ویرایش مدیر</h3><form method="post">
    <label>نام و نام خانوادگی</label><input name="name" required value="{{ d['name'] if d else '' }}">
    <label>کد ملی</label><input name="national_code" maxlength="10" value="{{ d['national_code'] if d else '' }}">
    <label>رشته تحصیلی</label><input name="field" value="{{ d['field'] if d else '' }}">
    <label>سابقه خدمت</label><input name="experience" type="number" min="0" value="{{ d['experience'] if d else '' }}">
    <label>شماره تماس</label><input name="phone" value="{{ d['phone'] if d else '' }}">
    <button>ذخیره اطلاعات مدیر</button></form></div>""" + back()
    return page("مدیریت مدیر", content, d=data)

@app.route("/teachers")
def teachers():
    search = request.args.get("search", "").strip()
    selected_teacher_id = request.args.get("teacher_id", "").strip()
    if selected_teacher_id and not selected_teacher_id.isdigit():
        selected_teacher_id = ""
    con = connect()
    try:
        # جدول تخصیص‌ها در همین صفحه نیز آماده باشد؛ نیازی به بازکردن صفحه جداگانه نیست.
        con.execute("""CREATE TABLE IF NOT EXISTS teacher_subject_assignments(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            teacher_id INTEGER NOT NULL, grade TEXT NOT NULL, subject TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(teacher_id, grade, subject),
            FOREIGN KEY(teacher_id) REFERENCES teachers(id) ON DELETE CASCADE
        )""")
        assignment_teachers = con.execute(
            "SELECT id,name FROM teachers WHERE position='دبیر' ORDER BY name"
        ).fetchall()
        assignments = con.execute("""SELECT a.id,a.teacher_id,t.name,a.grade,a.subject
            FROM teacher_subject_assignments a JOIN teachers t ON t.id=a.teacher_id
            ORDER BY t.name,a.grade,a.subject""").fetchall()
        # خلاصه تخصیص‌ها مستقیماً در فهرست مدیریت دبیران نمایش داده می‌شود.
        teacher_select = """SELECT t.*,
            (SELECT COUNT(*) FROM teacher_subject_assignments a WHERE a.teacher_id=t.id) AS assignment_count,
            (SELECT GROUP_CONCAT(a.grade || ' — ' || a.subject, ' | ')
             FROM teacher_subject_assignments a WHERE a.teacher_id=t.id) AS assignment_summary
            FROM teachers t"""
        if search:
            w = "%" + search + "%"
            data = con.execute(teacher_select + " WHERE t.name LIKE ? OR t.first_name LIKE ? OR t.last_name LIKE ? OR t.personnel_no LIKE ? OR t.phone LIKE ? ORDER BY t.id DESC",
                (w, w, w, w, w)).fetchall()
        else:
            data = con.execute(teacher_select + " ORDER BY t.id DESC").fetchall()
        total = con.execute("SELECT COUNT(*) FROM teachers").fetchone()[0]
    finally:
        con.close()
    content = """
    <div class="card"><h3>ثبت دبیر یا نیروی جدید</h3><p class="notice">تخصیص درس و کلاس از منوی اختصاصی مدیر انجام می‌شود.</p><form method="post" action="/teachers/add">
    <label>نام</label><input name="first_name" required>
    <label>نام خانوادگی</label><input name="last_name" required>
    <label>شماره پرسنلی</label><input name="personnel_no">
    <label>شماره موبایل</label><input name="phone" inputmode="tel" placeholder="09xxxxxxxxx">
    <label>سمت</label><select name="position">{% for p in positions %}<option>{{ p }}</option>{% endfor %}</select>
    <label>رشته تحصیلی</label><input name="field"><label>سابقه خدمت</label><input name="experience" type="number" min="0">
    <button>ثبت اطلاعات</button></form></div>
    <div class="card"><h3>جستجوی دبیران و کارکنان</h3><form method="get">
    <input name="search" value="{{ search }}" placeholder="نام، نام خانوادگی، پرسنلی یا موبایل">
    <button>جستجو</button><a class="btn" href="/teachers">نمایش همه</a></form></div>
    <div class="card" id="teacher-list"><h3>فهرست دبیران و کارکنان ({{ total }} نفر)</h3><div class="tablebox"><table>
    <tr><th>ردیف</th><th>نام</th><th>نام خانوادگی</th><th>شماره پرسنلی</th><th>شماره موبایل</th><th>سمت</th><th>درس‌ها و پایه‌های اختصاص‌یافته</th><th>عملیات</th></tr>
    {% for t in data %}<tr><td>{{ loop.index }}</td>
    <td>{{ t['first_name'] or (t['name'].split(' ')[0] if t['name'] else '') }}</td>
    <td>{{ t['last_name'] or (' '.join(t['name'].split(' ')[1:]) if t['name'] else '') }}</td>
    <td>{{ t['personnel_no'] or '—' }}</td><td>{{ t['phone'] or '—' }}</td><td>{{ t['position'] or '—' }}</td>
    <td>{% if t['position']=='دبیر' %}{% if t['assignment_summary'] %}<small>{{ t['assignment_summary'] }}</small>{% else %}<span class="notice">هنوز تخصیصی ثبت نشده</span>{% endif %}{% else %}—{% endif %}</td><td>
    {% if t['position']=='دبیر' and session.get('role')=='مدیر' %}<a class="btn green" href="/manager/teacher-subjects?teacher_id={{ t['id'] }}">مدیریت درس و کلاس ({{ t['assignment_count'] }})</a>{% endif %}
    <a class="btn edit" href="/teachers/edit/{{ t['id'] }}">ویرایش</a>
    <form method="post" action="/teachers/delete/{{ t['id'] }}" style="display:inline" onsubmit="return confirm('حذف شود؟')">
    <button class="delete">حذف</button></form></td></tr>
    {% else %}<tr><td colspan="8">اطلاعاتی ثبت نشده است.</td></tr>{% endfor %}
    </table></div></div>""" + back()
    return page("مدیریت دبیران و کارکنان", content, data=data, total=total, search=search, positions=POSITIONS,
                assignment_teachers=assignment_teachers, assignments=assignments,
                selected_teacher_id=selected_teacher_id, grades=list(SUBJECTS_BY_GRADE.keys()),
                subjects=SUBJECTS_BY_GRADE)

@app.route("/teachers/add", methods=["POST"])
def add_teacher():
    first_name, last_name = val("first_name"), val("last_name")
    full_name = (first_name + " " + last_name).strip()
    if not first_name or not last_name or val("position") not in POSITIONS:
        return "نام، نام خانوادگی و سمت معتبر الزامی است.", 400
    personnel_no = normalize_digits(val("personnel_no")).strip()
    if val("position") == "دبیر" and (
        not personnel_no or not re.fullmatch(r"[A-Za-z0-9_.-]{1,32}", personnel_no)
    ):
        return "برای ثبت حساب دبیر، شماره پرسنلی معتبر الزامی است.", 400
    con = connect()
    try:
        cur = con.execute("""INSERT INTO teachers(name,first_name,last_name,personnel_no,position,field,experience,phone)
                       VALUES(?,?,?,?,?,?,?,?)""",
            (full_name, first_name, last_name, personnel_no, val("position"),
             val("field"), val("experience"), val("phone")))
        teacher_id = cur.lastrowid
        if val("position") == "دبیر":
            con.execute(
                "INSERT INTO users(username,password_hash,role,display_name,teacher_id,active,must_change_password) "
                "VALUES(?,?,?,?,?,1,1)",
                (personnel_no, generate_password_hash("1234"), "دبیر", full_name, teacher_id)
            )
        con.commit()
    except sqlite3.IntegrityError:
        con.rollback()
        return "شماره پرسنلی تکراری است یا برای این شماره قبلاً حساب کاربری ساخته شده است.", 409
    finally:
        con.close()
    return redirect(url_for("teachers"))

@app.route("/teachers/edit/<int:id>", methods=["GET", "POST"])
def edit_teacher(id):
    con = connect()
    try:
        t = con.execute("SELECT * FROM teachers WHERE id=?", (id,)).fetchone()
        if not t:
            return "کارمند پیدا نشد.", 404
        if request.method == "POST":
            first_name, last_name = val("first_name"), val("last_name")
            full_name = (first_name + " " + last_name).strip()
            if not first_name or not last_name or val("position") not in POSITIONS:
                return "نام، نام خانوادگی و سمت معتبر الزامی است.", 400
            personnel_no = normalize_digits(val("personnel_no")).strip()
            if val("position") == "دبیر" and (
                not personnel_no or not re.fullmatch(r"[A-Za-z0-9_.-]{1,32}", personnel_no)
            ):
                return "برای حساب دبیر، شماره پرسنلی معتبر الزامی است.", 400
            con.execute("""UPDATE teachers SET name=?,first_name=?,last_name=?,personnel_no=?,
                position=?,field=?,experience=?,phone=? WHERE id=?""",
                (full_name, first_name, last_name, personnel_no, val("position"),
                 val("field"), val("experience"), val("phone"), id))
            if val("position") == "دبیر":
                linked = con.execute("SELECT id FROM users WHERE teacher_id=?", (id,)).fetchone()
                linked_id = linked["id"] if linked else None
                conflict = con.execute(
                    "SELECT id FROM users WHERE username=? AND (? IS NULL OR id<>?)",
                    (personnel_no, linked_id, linked_id)
                ).fetchone()
                if conflict:
                    con.rollback()
                    return "این شماره پرسنلی قبلاً به‌عنوان نام کاربری استفاده شده است.", 409
                if linked:
                    con.execute(
                        "UPDATE users SET username=?,display_name=? WHERE id=?",
                        (personnel_no, full_name, linked_id)
                    )
                else:
                    con.execute(
                        "INSERT INTO users(username,password_hash,role,display_name,teacher_id,active,must_change_password) "
                        "VALUES(?,?,?,?,?,1,1)",
                        (personnel_no, generate_password_hash("1234"), "دبیر", full_name, id)
                    )
            con.commit()
            return redirect(url_for("teachers"))
    finally:
        con.close()
    content = """
    <div class="card"><h3>ویرایش مشخصات دبیر</h3><form method="post">
    <label>نام</label><input name="first_name" value="{{ t['first_name'] or (t['name'].split(' ')[0] if t['name'] else '') }}" required>
    <label>نام خانوادگی</label><input name="last_name" value="{{ t['last_name'] or (' '.join(t['name'].split(' ')[1:]) if t['name'] else '') }}" required>
    <label>شماره پرسنلی</label><input name="personnel_no" value="{{ t['personnel_no'] or '' }}">
    <label>شماره موبایل</label><input name="phone" inputmode="tel" value="{{ t['phone'] or '' }}">
    <label>سمت</label><select name="position">{% for p in positions %}
    <option value="{{ p }}" {% if p==t['position'] %}selected{% endif %}>{{ p }}</option>{% endfor %}</select>
    <label>رشته</label><input name="field" value="{{ t['field'] or '' }}">
    <label>سابقه خدمت</label><input name="experience" value="{{ t['experience'] or '' }}">
    <button>ذخیره تغییرات</button></form></div>""" + back("/teachers")
    return page("ویرایش مشخصات دبیر", content, t=t, positions=POSITIONS)

@app.route("/teachers/delete/<int:id>", methods=["POST"])
def delete_teacher(id):
    con = connect()
    try:
        con.execute("DELETE FROM teachers WHERE id=?", (id,))
        con.commit()
    finally:
        con.close()
    return redirect(url_for("teachers"))

@app.route("/students")
def students():
    search = request.args.get("search", "").strip()
    grade = request.args.get("grade", "").strip()

    try:
        page_num = max(1, int(request.args.get("page", 1)))
    except (ValueError, TypeError):
        page_num = 1

    page_size = 30
    con = connect()
    try:
        where = " WHERE 1=1"
        params = []

        if search:
            w = "%" + search + "%"
            where += " AND (name LIKE ? OR national_code LIKE ? OR father_name LIKE ?)"
            params.extend([w, w, w])

        if grade in GRADES:
            where += " AND grade=?"
            params.append(grade)

        total = con.execute(
            "SELECT COUNT(*) FROM students"
        ).fetchone()[0]

        filtered_total = con.execute(
            "SELECT COUNT(*) FROM students" + where, params
        ).fetchone()[0]

        pages = max(1, (filtered_total + page_size - 1) // page_size)
        page_num = min(page_num, pages)
        offset = (page_num - 1) * page_size

        data = con.execute(
            "SELECT * FROM students" + where +
            " ORDER BY id DESC LIMIT ? OFFSET ?",
            params + [page_size, offset]
        ).fetchall()
    finally:
        con.close()

    content = """
    <style>
    .excel-sheet{width:100%;min-width:0;border-collapse:collapse;table-layout:fixed}
    .excel-sheet th,.excel-sheet td{border:1px solid #b8c7d6;padding:5px}
    .excel-sheet th{background:#e5edf5;color:#193f67}
    .excel-sheet td:first-child,.excel-sheet th:first-child{width:58px}
    .excel-sheet input{margin:0;padding:9px;border:1px solid #cbd5df;border-radius:4px;width:100%;min-width:0}
    .excel-sheet-wrap{overflow-x:auto}
    .excel-sheet tr:nth-child(even){background:#f8fafc}
    .excel-actions{display:flex;flex-wrap:wrap;gap:5px;margin-top:10px}
    </style>
    {% if session.get("role") == "مدیر" %}
    {% for g in grades %}
    <div class="card bulk-student-card" id="bulk-registration-{{ loop.index }}">
      <h3>فرم اکسل ثبت گروهی دانش‌آموزان — {{ g }}</h3>
      <p>اطلاعات را مستقیماً در خانه‌های جدول وارد کنید. برای هر دانش‌آموز یک ردیف در نظر گرفته شده است.</p>
      <form method="post" action="/students/import-bulk" class="excel-import-form" data-grade="{{ g }}">
        <input type="hidden" name="grade" value="{{ g }}">
        <input type="hidden" name="rows" value="">
        <div class="excel-sheet-wrap">
          <table class="excel-sheet">
            <thead><tr><th>ردیف</th><th>نام و نام خانوادگی</th><th>نام پدر</th></tr></thead>
            <tbody class="excel-body">
              {% for n in range(1, 11) %}
              <tr>
                <td class="excel-number">{{ n }}</td>
                <td><input type="text" class="excel-student-name" aria-label="نام و نام خانوادگی ردیف {{ n }}" placeholder="نام و نام خانوادگی" autocomplete="off"></td>
                <td><input type="text" class="excel-father-name" aria-label="نام پدر ردیف {{ n }}" placeholder="نام پدر" autocomplete="off"></td>
              </tr>
              {% endfor %}
            </tbody>
          </table>
        </div>
        <div class="excel-actions">
          <button type="button" class="btn gray" onclick="addExcelRows(this,10)">افزودن ۱۰ ردیف</button>
          <button type="button" class="btn gray" onclick="clearExcelRows(this)">پاک‌کردن فرم</button>
          <button type="submit" class="green">ثبت دانش‌آموزان این کلاس</button>
        </div>
        <p class="notice" style="margin-top:10px">اطلاعات فقط در کلاس {{ g }} ثبت می‌شود. ردیف‌های خالی نادیده گرفته می‌شوند و موارد تکراری ثبت نخواهند شد.</p>
      </form>
    </div>
    {% endfor %}
    {% endif %}

    <script>
    function renumberExcelRows(body) {
      body.querySelectorAll('tr').forEach((row, index) => {
        row.querySelector('.excel-number').textContent = index + 1;
      });
    }
    function addExcelRows(button, count) {
      const body = button.closest('form').querySelector('.excel-body');
      for (let i = 0; i < count; i++) {
        const row = document.createElement('tr');
        row.innerHTML = '<td class="excel-number"></td>' +
          '<td><input type="text" class="excel-student-name" placeholder="نام و نام خانوادگی" autocomplete="off"></td>' +
          '<td><input type="text" class="excel-father-name" placeholder="نام پدر" autocomplete="off"></td>';
        body.appendChild(row);
      }
      renumberExcelRows(body);
    }
    function clearExcelRows(button) {
      const body = button.closest('form').querySelector('.excel-body');
      body.querySelectorAll('input').forEach(input => input.value = '');
      body.querySelectorAll('tr').forEach((row, index) => {
        if (index >= 10) row.remove();
      });
      renumberExcelRows(body);
    }
    // امکان چسباندن مستقیم محدوده دو ستونه از Excel یا Google Sheets
    // از خانه انتخاب‌شده؛ ردیف‌های لازم به‌صورت خودکار ساخته می‌شوند.
    document.querySelectorAll('.excel-body').forEach(body => {
      body.addEventListener('paste', function(event) {
        const target = event.target;
        if (!target.matches('.excel-student-name, .excel-father-name')) return;
        const pasted = (event.clipboardData || window.clipboardData).getData('text');
        if (!pasted || !/[\t\n\r]/.test(pasted)) return;
        event.preventDefault();
        const startRow = target.closest('tr').rowIndex - 1;
        const startCol = target.classList.contains('excel-father-name') ? 1 : 0;
        const matrix = pasted.replace(/\r/g, '').split('\n').filter((line, i, arr) => !(i === arr.length - 1 && line === '')).map(line => line.split('\t'));
        const needed = startRow + matrix.length;
        while (body.querySelectorAll('tr').length < needed) {
          const form = body.closest('form');
          const button = form.querySelector('button[onclick^="addExcelRows"]');
          addExcelRows(button, Math.max(10, needed - body.querySelectorAll('tr').length));
        }
        matrix.forEach((cols, r) => {
          const row = body.querySelectorAll('tr')[startRow + r];
          cols.forEach((value, c) => {
            const col = startCol + c;
            if (col > 1) return;
            const input = row.querySelector(col === 0 ? '.excel-student-name' : '.excel-father-name');
            if (input) input.value = value.trim();
          });
        });
      });
    });
    document.querySelectorAll('.excel-import-form').forEach(form => {
      form.addEventListener('submit', function(event) {
        const lines = [];
        form.querySelectorAll('.excel-body tr').forEach(row => {
          const name = row.querySelector('.excel-student-name').value.trim();
          const father = row.querySelector('.excel-father-name').value.trim();
          if (name) lines.push(name + '\t' + father);
        });
        if (!lines.length) {
          event.preventDefault();
          alert('لطفاً دست‌کم نام یک دانش‌آموز را وارد کنید.');
          return;
        }
        form.querySelector('input[name="rows"]').value = lines.join('\n');
        if (!confirm('تعداد ' + lines.length + ' ردیف برای کلاس «' + form.dataset.grade + '» ثبت شود؟')) {
          event.preventDefault();
        }
      });
    });
    </script>

    <div class="card"><h3>جستجو و فیلتر</h3><form method="get">
    <label>نام، کد ملی یا نام پدر</label><input name="search" value="{{ search }}">
    <label>پایه و کلاس</label><select name="grade">
    <option value="">همه کلاس‌ها</option>
    {% for g in grades %}<option value="{{ g }}" {% if grade==g %}selected{% endif %}>{{ g }}</option>{% endfor %}
    </select>
    <button>جستجو</button><a class="btn" href="/students">نمایش همه</a></form></div>

    <div class="card">
    <h3>فهرست دانش‌آموزان</h3>
    <p>کل دانش‌آموزان: {{ total }} | تعداد این کلاس/جستجو: {{ filtered_total }}</p>
    <p>صفحه {{ page_num }} از {{ pages }} | نمایش حداکثر ۳۰ دانش‌آموز</p>

    <button type="button" class="green" onclick="copyStudentList()">کپی همه اسامی و نام پدرهای این صفحه</button>

    <div class="tablebox"><table>
    <tr><th>ردیف</th><th>نام و نام خانوادگی</th><th>نام پدر</th><th>پایه</th><th>کپی</th><th>عملیات</th></tr>

    {% for s in data %}
    <tr>
    <td>{{ loop.index + (page_num-1)*30 }}</td>
    <td>{{ s['name'] }}</td>
    <td>{{ s['father_name'] or '' }}</td>
    <td>{{ s['grade'] }}</td>
    <td>
    <button type="button" class="btn gray"
    onclick='copyText({{ (s["name"] ~ "\t" ~ (s["father_name"] or ""))|tojson }})'>کپی ردیف</button>
    </td>
    <td>
    <a class="btn green" href="/students/view/{{ s['id'] }}">پرونده</a>
    <a class="btn edit" href="/students/edit/{{ s['id'] }}">ویرایش</a>
    <a class="btn" href="/students/grades/{{ s['id'] }}">نمرات</a>
    <a class="btn gray" href="/students/report-card/{{ s['id'] }}">مشاهده کارنامه</a>
    <form method="post" action="/students/delete/{{ s['id'] }}" style="display:inline"
    onsubmit="return confirm('از حذف دانش‌آموز مطمئن هستید؟')">
    <button class="delete">حذف</button></form>
    </td>
    </tr>
    {% else %}
    <tr><td colspan="6">دانش‌آموزی در این کلاس ثبت نشده است.</td></tr>
    {% endfor %}
    </table></div>

    <div style="margin-top:15px;text-align:center">
    {% if page_num > 1 %}
    <a class="btn" href="{{ url_for('students', search=search, grade=grade, page=page_num-1) }}">صفحه قبل</a>
    {% endif %}
    {% if page_num < pages %}
    <a class="btn" href="{{ url_for('students', search=search, grade=grade, page=page_num+1) }}">صفحه بعد</a>
    {% endif %}
    </div>
    </div>

    <script>
    async function copyText(text) {
        try {
            if (navigator.clipboard && window.isSecureContext) {
                await navigator.clipboard.writeText(text);
            } else {
                const area = document.createElement('textarea');
                area.value = text;
                area.style.position = 'fixed';
                area.style.opacity = '0';
                document.body.appendChild(area);
                area.select();
                const ok = document.execCommand('copy');
                area.remove();
                if (!ok) throw new Error('copy failed');
            }
            alert('متن با موفقیت کپی شد.');
        } catch (e) {
            alert('کپی انجام نشد. دوباره تلاش کنید.');
        }
    }

    function copyStudentList() {
        const rows = [
            ['نام و نام خانوادگی', 'نام پدر'],
            {% for s in data %}
            [{{ s['name']|tojson }}, {{ (s['father_name'] or '')|tojson }}],
            {% endfor %}
        ];
        const text = rows.map(row => row.join('\t')).join('\n');
        copyText(text);
    }
    </script>
    """ + back()

    return page(
        "مدیریت دانش‌آموزان", content,
        data=data, total=total, filtered_total=filtered_total,
        grades=GRADES, search=search, grade=grade,
        page_num=page_num, pages=pages
    )

@app.route("/manager/students/add", methods=["GET", "POST"])
def manager_add_student():
    if session.get("role") != "مدیر":
        abort(403)
    if request.method == "POST":
        if not val("name") or val("grade") not in GRADES:
            return "نام و پایه معتبر الزامی است.", 400
        con = connect()
        try:
            con.execute("""INSERT INTO students(name,national_code,grade,father_name,parent_phone,phone,address,notes)
                           VALUES(?,?,?,?,?,?,?,?)""",
                (val("name"), val("national_code"), val("grade"), val("father_name"),
                 val("parent_phone"), val("phone"), val("address"), val("notes")))
            con.commit()
        finally:
            con.close()
        return redirect(url_for("students", grade=val("grade")))
    content = """
    <div class="card"><h3>ثبت فردی اطلاعات دانش‌آموز</h3>
    <form method="post" action="/manager/students/add">
    <label>نام و نام خانوادگی</label><input name="name" required autocomplete="name">
    <label>کد ملی</label><input name="national_code" maxlength="10" inputmode="numeric">
    <label>پایه و کلاس</label><select name="grade" required>{% for g in grades %}<option value="{{ g }}">{{ g }}</option>{% endfor %}</select>
    <label>نام پدر</label><input name="father_name">
    <label>شماره تماس ولی</label><input name="parent_phone" inputmode="tel">
    <label>شماره تماس دانش‌آموز</label><input name="phone" inputmode="tel">
    <label>نشانی محل سکونت</label><textarea name="address"></textarea>
    <label>توضیحات</label><textarea name="notes"></textarea>
    <button class="green" type="submit">ثبت اطلاعات دانش‌آموز</button>
    <a class="btn gray" href="/">بازگشت به منوی مدیر</a>
    </form></div>"""
    return page("ثبت فردی دانش‌آموز", content, grades=GRADES)

@app.route("/students/add", methods=["POST"])
def add_student():
    if session.get("role") != "مدیر":
        abort(403)
    if not val("name") or val("grade") not in GRADES:
        return "نام و پایه معتبر الزامی است.", 400
    con = connect()
    try:
        con.execute("""INSERT INTO students(name,national_code,grade,father_name,parent_phone,phone,address,notes)
                       VALUES(?,?,?,?,?,?,?,?)""",
            (val("name"), val("national_code"), val("grade"), val("father_name"),
             val("parent_phone"), val("phone"), val("address"), val("notes")))
        con.commit()
    finally:
        con.close()
    return redirect(url_for("students"))

@app.route("/students/import-bulk", methods=["POST"])
def import_students_bulk():
    if session.get("role") != "مدیر":
        abort(403)
    grade = request.form.get("grade", "").strip()
    raw = request.form.get("rows", "")

    if len(raw) > 500_000:
        return "حجم اطلاعات واردشده بیش از حد مجاز است.", 413

    if grade not in GRADES:
        return "لطفاً کلاس مقصد معتبر انتخاب کنید.", 400
    if not raw.strip():
        return "فهرست دانش‌آموزان خالی است.", 400

    parsed = []
    invalid = 0
    first_data_row = True

    for line in raw.lstrip("\ufeff").splitlines():
        line = line.strip()
        if not line:
            continue

        # داده‌های کپی‌شده از Excel معمولاً Tab دارند؛ CSV و جداکننده
        # نقطه‌ویرگول/کاما نیز پشتیبانی می‌شوند.
        if "\t" in line:
            delimiter = "\t"
        elif ";" in line:
            delimiter = ";"
        elif "," in line:
            delimiter = ","
        else:
            delimiter = None

        if delimiter is None:
            cols = [line]
        else:
            try:
                cols = next(csv.reader([line], delimiter=delimiter))
            except (csv.Error, StopIteration):
                invalid += 1
                continue

        cols = [str(c).replace("\ufeff", "").replace("\u00a0", " ").strip() for c in cols]
        if first_data_row:
            first_data_row = False
            if len(cols) >= 2 and "نام" in cols[0] and "پدر" in cols[1]:
                continue

        if len(cols) < 2 or not cols[0]:
            invalid += 1
            continue

        name = " ".join(cols[0].split())
        father = " ".join(cols[1].split())
        if not name:
            invalid += 1
            continue
        parsed.append((name, father))

    if not parsed:
        return "هیچ ردیف معتبر پیدا نشد. دو ستون نام دانش‌آموز و نام پدر را از Excel کپی کنید.", 400

    inserted = 0
    duplicates = 0
    seen = set()

    con = connect()
    try:
        for name, father in parsed:
            key = (name.casefold(), father.casefold(), grade)
            if key in seen:
                duplicates += 1
                continue
            seen.add(key)

            exists = con.execute(
                "SELECT id FROM students WHERE name=? AND COALESCE(father_name, '')=? AND grade=? LIMIT 1",
                (name, father, grade)
            ).fetchone()

            if exists:
                duplicates += 1
                continue

            con.execute(
                """INSERT INTO students (name, father_name, grade)
                   VALUES (?, ?, ?)""",
                (name, father, grade)
            )
            inserted += 1

        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()

    content = """
    <div class="card">
    <h3>نتیجه ورود گروهی</h3>
    <p>کلاس مقصد: {{ grade }}</p>
    <p>تعداد ثبت‌شده: {{ inserted }}</p>
    <p>تعداد تکراری و ثبت‌نشده: {{ duplicates }}</p>
    <p>تعداد ردیف ناقص: {{ invalid }}</p>
    <a class="btn green" href="/students?grade={{ grade }}">مشاهده فهرست این کلاس</a>
    <a class="btn" href="/students">بازگشت به مدیریت دانش‌آموزان</a>
    </div>
    """
    return page(
        "نتیجه ورود گروهی", content,
        grade=grade, inserted=inserted,
        duplicates=duplicates, invalid=invalid
    )

@app.route("/students/view/<int:id>")
def student_view(id):
    con = connect()
    try:
        s = con.execute("SELECT * FROM students WHERE id=?", (id,)).fetchone()
    finally:
        con.close()
    if not s:
        return "دانش‌آموز پیدا نشد.", 404
    content = """
    <div class="card"><h3>پرونده دانش‌آموز</h3>
    <p><b>نام:</b> {{ s['name'] }}</p><p><b>کد ملی:</b> {{ s['national_code'] }}</p><p><b>پایه:</b> {{ s['grade'] }}</p>
    <p><b>نام پدر:</b> {{ s['father_name'] }}</p><p><b>تماس ولی:</b> {{ s['parent_phone'] }}</p>
    <p><b>تماس دانش‌آموز:</b> {{ s['phone'] }}</p><p><b>نشانی:</b> {{ s['address'] }}</p><p><b>توضیحات:</b> {{ s['notes'] }}</p>
    <a class="btn edit" href="/students/edit/{{ s['id'] }}">ویرایش پرونده</a>
    <a class="btn" href="/students/grades/{{ s['id'] }}">ثبت و لیست نمرات</a>
    <a class="btn green" href="/students/report-card/{{ s['id'] }}">مشاهده کارنامه</a>
    <a class="btn gray" href="/students">بازگشت به فهرست</a></div>"""
    return page("پرونده دانش‌آموز", content, s=s)

@app.route("/students/edit/<int:id>", methods=["GET", "POST"])
def edit_student(id):
    con = connect()
    try:
        s = con.execute("SELECT * FROM students WHERE id=?", (id,)).fetchone()
        if not s:
            return "دانش‌آموز پیدا نشد.", 404
        if request.method == "POST":
            if not val("name") or val("grade") not in GRADES:
                return "نام و پایه معتبر الزامی است.", 400
            con.execute("""UPDATE students SET name=?,national_code=?,grade=?,father_name=?,parent_phone=?,phone=?,address=?,notes=? WHERE id=?""",
                (val("name"), val("national_code"), val("grade"), val("father_name"),
                 val("parent_phone"), val("phone"), val("address"), val("notes"), id))
            con.commit()
            return redirect(url_for("student_view", id=id))
    finally:
        con.close()
    content = """
    <div class="card"><h3>ویرایش پرونده دانش‌آموز</h3><form method="post">
    <label>نام و نام خانوادگی</label><input name="name" value="{{ s['name'] }}" required><label>کد ملی</label><input name="national_code" value="{{ s['national_code'] }}">
    <label>پایه</label><select name="grade">{% for g in grades %}<option value="{{ g }}" {% if g==s['grade'] %}selected{% endif %}>{{ g }}</option>{% endfor %}</select>
    <label>نام پدر</label><input name="father_name" value="{{ s['father_name'] }}"><label>شماره تماس ولی</label><input name="parent_phone" value="{{ s['parent_phone'] }}">
    <label>شماره تماس دانش‌آموز</label><input name="phone" value="{{ s['phone'] }}"><label>نشانی</label><textarea name="address">{{ s['address'] }}</textarea>
    <label>توضیحات</label><textarea name="notes">{{ s['notes'] }}</textarea><button>ذخیره تغییرات</button></form></div>""" + back("/students")
    return page("ویرایش دانش‌آموز", content, s=s, grades=GRADES)

@app.route("/students/delete/<int:id>", methods=["POST"])
def delete_student(id):
    con = connect()
    try:
        con.execute("DELETE FROM students WHERE id=?", (id,))
        con.commit()
    finally:
        con.close()
    return redirect(url_for("students"))

MONTHS = ["مهر", "آبان", "آذر", "دی", "بهمن", "اسفند", "فروردین", "اردیبهشت", "خرداد"]

@app.route("/students/grades/<int:id>")
def grades_entry(id):
    con = connect()
    try:
        student = con.execute("SELECT * FROM students WHERE id=?", (id,)).fetchone()
        if not student:
            return "دانش‌آموز پیدا نشد.", 404
        grades = con.execute("""SELECT * FROM student_grades
            WHERE student_id=? AND term IN (""" + ",".join("?" for _ in MONTHS) + ") "
            "ORDER BY subject, CASE term " + " ".join(f"WHEN '{m}' THEN {i}" for i, m in enumerate(MONTHS)) + " END",
            (id, *MONTHS)).fetchall()
    finally:
        con.close()
    content = """
    <div class="card"><h3>ثبت نمره ماهانه دانش‌آموز</h3>
    <p><b>نام:</b> {{ student['name'] }} | <b>پایه:</b> {{ student['grade'] }}</p>
    <p class="notice">برای هر درس در هر ماه فقط یک نمره از ۲۰ ثبت می‌شود. اگر همان ماه و درس را دوباره ثبت کنید، نمره قبلی به‌روزرسانی می‌شود.</p>
    <form method="post" action="/students/grades/{{ student['id'] }}/add">
    <label>نام درس</label><input name="subject" required maxlength="100" placeholder="مثلاً فلسفه و منطق">
    <label>ماه</label><select name="term" required>{% for m in months %}<option value="{{ m }}">{{ m }}</option>{% endfor %}</select>
    <label>نمره (۰ تا ۲۰)</label><input type="number" name="score" min="0" max="20" step="0.25" required>
    <label>توضیحات (اختیاری)</label><input name="description" maxlength="250">
    <button>ذخیره نمره ماهانه</button></form></div>
    <div class="card"><h3>لیست نمرات ثبت‌شده</h3><div class="tablebox"><table>
    <tr><th>ردیف</th><th>درس</th><th>ماه</th><th>نمره</th><th>توضیحات</th><th>عملیات</th></tr>
    {% for g in grades %}<tr><td>{{ loop.index }}</td><td>{{ g['subject'] }}</td><td>{{ g['term'] }}</td>
    <td>{{ '%.2f'|format(g['score']) }}</td><td>{{ g['description'] or '-' }}</td><td>
    <form method="post" action="/students/grades/delete/{{ g['id'] }}" onsubmit="return confirm('این نمره حذف شود؟')"><button class="delete">حذف</button></form></td></tr>
    {% else %}<tr><td colspan="6">هنوز نمره ماهانه‌ای ثبت نشده است.</td></tr>{% endfor %}
    </table></div><a class="btn green" href="/students/report-card/{{ student['id'] }}">مشاهده کارنامه</a>
    <a class="btn gray" href="/students">بازگشت به فهرست دانش‌آموزان</a></div>"""
    return page("ثبت و لیست نمرات ماهانه", content, student=student, grades=grades, months=MONTHS)

@app.route("/students/grades/<int:id>/add", methods=["POST"])
def add_student_grade(id):
    subject = val("subject")
    term = val("term")
    try:
        score = float(normalize_digits(val("score")).replace("٫", ".").replace(",", "."))
    except (TypeError, ValueError):
        return "نمره واردشده معتبر نیست.", 400
    if not subject or term not in MONTHS or not 0 <= score <= 20:
        return "اطلاعات نمره معتبر نیست؛ ماه باید از مهر تا خرداد و نمره بین صفر تا ۲۰ باشد.", 400
    con = connect()
    try:
        exists = con.execute("SELECT id FROM students WHERE id=?", (id,)).fetchone()
        if not exists:
            return "دانش‌آموز پیدا نشد.", 404
        old = con.execute("""SELECT id FROM student_grades
            WHERE student_id=? AND subject=? AND term=? ORDER BY id DESC LIMIT 1""",
            (id, subject, term)).fetchone()
        if old:
            con.execute("UPDATE student_grades SET score=?,description=? WHERE id=?",
                         (score, val("description"), old["id"]))
        else:
            con.execute("""INSERT INTO student_grades(student_id,subject,term,score,description)
                VALUES(?,?,?,?,?)""", (id, subject, term, score, val("description")))
        con.commit()
    finally:
        con.close()
    return redirect(url_for("grades_entry", id=id))

@app.route("/students/grades/delete/<int:grade_id>", methods=["POST"])
def delete_student_grade(grade_id):
    con = connect()
    try:
        row = con.execute("SELECT student_id FROM student_grades WHERE id=?", (grade_id,)).fetchone()
        if not row:
            return "نمره پیدا نشد.", 404
        student_id = row["student_id"]
        con.execute("DELETE FROM student_grades WHERE id=?", (grade_id,))
        con.commit()
    finally:
        con.close()
    return redirect(url_for("grades_entry", id=student_id))

@app.route("/students/report-card/<int:id>")
def report_card(id):
    con = connect()
    try:
        student = con.execute("SELECT * FROM students WHERE id=?", (id,)).fetchone()
        if not student:
            return "دانش‌آموز پیدا نشد.", 404
        month_cols = ",\n".join(
            f"MAX(CASE WHEN term='{month}' THEN score END) AS m{i}"
            for i, month in enumerate(MONTHS)
        )
        rows = con.execute(f"""SELECT subject, {month_cols}, AVG(score) AS average
            FROM student_grades WHERE student_id=? AND term IN ({','.join('?' for _ in MONTHS)})
            GROUP BY subject ORDER BY subject""", (id, *MONTHS)).fetchall()
        overall = con.execute("SELECT AVG(score) FROM student_grades WHERE student_id=? AND term IN (" + ",".join("?" for _ in MONTHS) + ")", (id, *MONTHS)).fetchone()[0]
        count = con.execute("SELECT COUNT(*) FROM student_grades WHERE student_id=? AND term IN (" + ",".join("?" for _ in MONTHS) + ")", (id, *MONTHS)).fetchone()[0]
    finally:
        con.close()
    content = """
    <style>@media print{body{background:white;padding:0}.no-print{display:none!important}.card{box-shadow:none;border:1px solid #aaa;break-inside:avoid}header{background:white!important;color:black!important;border:1px solid #333}}</style>
    <div class="card"><h3 style="text-align:center">کارنامه ماهانه دانش‌آموز</h3>
    <p><b>نام و نام خانوادگی:</b> {{ student['name'] }}　 <b>کد ملی:</b> {{ student['national_code'] or '-' }}</p>
    <p><b>پایه و کلاس:</b> {{ student['grade'] }}　 <b>سال تحصیلی:</b> ۱۴۰۶-۱۴۰۵</p>
    <div class="tablebox"><table><tr><th>ردیف</th><th>نام درس</th>{% for m in months %}<th>{{ m }}</th>{% endfor %}<th>میانگین درس</th><th>وضعیت</th></tr>
    {% for g in rows %}<tr><td>{{ loop.index }}</td><td>{{ g['subject'] }}</td>
    {% for i in range(9) %}<td>{{ '%.2f'|format(g['m' ~ i]) if g['m' ~ i] is not none else '-' }}</td>{% endfor %}
    <td>{{ '%.2f'|format(g['average']) }}</td><td>{{ 'قبول' if g['average']>=10 else 'نیازمند بررسی' }}</td></tr>
    {% else %}<tr><td colspan="13">برای این دانش‌آموز هنوز نمره ماهانه‌ای ثبت نشده است.</td></tr>{% endfor %}</table></div>
    <p><b>معدل کل نمرات ماهانه:</b> {{ '%.2f'|format(overall) if overall is not none else '-' }}　 <b>تعداد نمرات ثبت‌شده:</b> {{ count }} از مجموع ۹ نمره برای هر درس</p>
    <p class="notice">معدل هر درس از نمرات ماهانه ثبت‌شده همان درس محاسبه می‌شود؛ ماه‌های بدون نمره در معدل لحاظ نمی‌شوند.</p>
    <div class="no-print"><button onclick="window.print()">چاپ کارنامه</button>
    <a class="btn" href="/students/grades/{{ student['id'] }}">مدیریت نمرات</a>
    <a class="btn gray" href="/students">بازگشت به دانش‌آموزان</a></div></div>"""
    return page("مشاهده کارنامه ماهانه", content, student=student, rows=rows, overall=overall, count=count, months=MONTHS)

@app.route("/students/report")
def student_report():
    con = connect()
    try:
        total = con.execute("SELECT COUNT(*) FROM students").fetchone()[0]
        stats = con.execute("SELECT grade,COUNT(*) n FROM students GROUP BY grade ORDER BY grade").fetchall()
    finally:
        con.close()
    content = """
    <div class="card"><h3>گزارش آماری دانش‌آموزان</h3><div class="stat"><div class="number">{{ total }}</div>کل دانش‌آموزان مدرسه</div>
    <div class="tablebox"><table><tr><th>ردیف</th><th>پایه و کلاس</th><th>تعداد</th></tr>
    {% for x in stats %}<tr><td>{{ loop.index }}</td><td>{{ x['grade'] or 'بدون پایه' }}</td><td>{{ x['n'] }}</td></tr>
    {% else %}<tr><td colspan="3">اطلاعاتی ثبت نشده است.</td></tr>{% endfor %}</table></div></div>""" + back()
    return page("گزارش دانش‌آموزان", content, total=total, stats=stats)

@app.route("/report")
def report():
    con = connect()
    try:
        manager_row = con.execute("SELECT * FROM school_manager WHERE id=1").fetchone()
        data = con.execute("SELECT * FROM teachers ORDER BY position,name").fetchall()
        stats = [(p, con.execute("SELECT COUNT(*) FROM teachers WHERE position=?", (p,)).fetchone()[0]) for p in POSITIONS]
    finally:
        con.close()
    content = """
    <div class="card"><h3>گزارش نیروی انسانی</h3><p>مدیر مدرسه: {{ manager['name'] if manager else 'ثبت نشده' }}</p>
    <div class="tablebox"><table><tr><th>سمت</th><th>تعداد</th></tr>{% for p,n in stats %}<tr><td>{{ p }}</td><td>{{ n }}</td></tr>{% endfor %}</table></div></div>
    <div class="card"><h3>فهرست کارکنان</h3><div class="tablebox"><table><tr><th>ردیف</th><th>نام</th><th>سمت</th><th>رشته</th><th>سابقه</th><th>تماس</th></tr>
    {% for t in data %}<tr><td>{{ loop.index }}</td><td>{{ t['name'] }}</td><td>{{ t['position'] }}</td><td>{{ t['field'] }}</td><td>{{ t['experience'] }}</td><td>{{ t['phone'] }}</td></tr>
    {% else %}<tr><td colspan="6">اطلاعاتی نیست.</td></tr>{% endfor %}</table></div></div>""" + back()
    return page("گزارش کارکنان", content, manager=manager_row, data=data, stats=stats)

def get_teacher_assignments(con):
    con.execute("""CREATE TABLE IF NOT EXISTS teacher_subject_assignments(
        id INTEGER PRIMARY KEY AUTOINCREMENT, teacher_id INTEGER NOT NULL,
        grade TEXT NOT NULL, subject TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(teacher_id,grade,subject),
        FOREIGN KEY(teacher_id) REFERENCES teachers(id) ON DELETE CASCADE)""")
    return con.execute("""SELECT a.id,a.teacher_id,a.grade,a.subject,t.name
        FROM teacher_subject_assignments a JOIN teachers t ON t.id=a.teacher_id
        WHERE t.position='دبیر' ORDER BY t.name,a.grade,a.subject""").fetchall()

def resolve_teacher_for_user(con, user_id):
    """Resolve a teacher from the explicit account link first, then exact identity codes."""
    user = con.execute(
        "SELECT id,username,role,active,teacher_id,display_name FROM users WHERE id=?",
        (user_id,)
    ).fetchone()
    if not user or (user["role"] or "").strip() != "دبیر" or not user["active"]:
        return None

    teacher = None

    # The manager-created teacher link is the strongest and most reliable key.
    if user["teacher_id"]:
        teacher = con.execute(
            "SELECT id,name,personnel_no,national_code,position FROM teachers "
            "WHERE id=? AND (position='دبیر' OR position IS NULL OR TRIM(position)='')",
            (user["teacher_id"],)
        ).fetchone()

    # Legacy accounts without a valid teacher_id are matched by exact personnel
    # or national code. Ambiguous matches are deliberately rejected.
    if not teacher:
        username = normalize_digits(user["username"] or "").strip()
        candidates = []
        for candidate in con.execute(
            "SELECT id,name,personnel_no,national_code,position FROM teachers "
            "WHERE position='دبیر' OR position IS NULL OR TRIM(position)=''"
        ).fetchall():
            codes = {
                normalize_digits(candidate["personnel_no"] or "").strip(),
                normalize_digits(candidate["national_code"] or "").strip(),
            }
            codes.discard("")
            if username and username in codes:
                candidates.append(candidate)
        if len(candidates) == 1:
            candidate = candidates[0]
            occupied = con.execute(
                "SELECT id FROM users WHERE teacher_id=? AND id<>?",
                (candidate["id"], user["id"])
            ).fetchone()
            if not occupied:
                teacher = candidate

    if not teacher:
        return None

    con.execute(
        "UPDATE users SET teacher_id=?,"
        "display_name=CASE WHEN TRIM(COALESCE(display_name,''))='' THEN ? ELSE display_name END "
        "WHERE id=?",
        (teacher["id"], teacher["name"] or "", user["id"])
    )
    con.commit()
    return teacher


def assigned_class_for_user(con, class_id, user_id):
    teacher = resolve_teacher_for_user(con, user_id)
    if not teacher:
        return None
    return con.execute("""SELECT c.id,c.title,c.grade,c.subject,c.teacher,c.teacher_id
        FROM classes c JOIN teacher_subject_assignments a
          ON a.teacher_id=? AND a.grade=c.grade AND a.subject=c.subject
        WHERE c.id=? AND (
            c.teacher_id=? OR
            (c.teacher_id IS NULL AND TRIM(COALESCE(c.teacher,''))=TRIM(?))
        )""",
        (teacher["id"], class_id, teacher["id"], teacher["name"] or "")).fetchone()

@app.route("/classes")
def classes():
    # اگر دبیر از نشانی قدیمی /classes وارد شد، او را به پنل محدود خودش هدایت کن.
    if (session.get("role") or "").strip() == "دبیر":
        return redirect(url_for("teacher_classes"))
    con = connect()
    try:
        rows = con.execute("SELECT * FROM classes WHERE COALESCE(attendance_only,0)=0 ORDER BY id DESC").fetchall()
        assignments = get_teacher_assignments(con)
        data = []
        for row in rows:
            item = dict(row)
            code = item.get("access_code")
            item["public_url"] = make_class_url(code) if code else ""
            data.append(item)
    finally:
        con.close()
    content = """
    <div class="card"><h3>ثبت کلاس آنلاین</h3><form method="post" action="/classes/add">
    <label>عنوان کلاس</label><input name="title" required placeholder="مثلاً کلاس فلسفه دوازدهم">
    <label>تخصیص دبیر و درس</label><select name="assignment_id" required><option value="">انتخاب دبیر، پایه و درس</option>{% for a in assignments %}<option value="{{ a['id'] }}">{{ a['name'] }} — {{ a['grade'] }} — {{ a['subject'] }}</option>{% endfor %}</select>
    <p class="notice">ابتدا باید از منوی «اختصاص درس به دبیران» مسئولیت تدریس را ثبت کنید.</p>
    <label>تاریخ کلاس (شمسی)</label><input name="class_date" type="text" inputmode="numeric" placeholder="۱۴۰۵/۰۹/۰۸" autocomplete="off"><small>تاریخ را به صورت سال/ماه/روز شمسی وارد کنید؛ ارقام فارسی و انگلیسی پذیرفته می‌شود.</small>
    <label>ساعت</label><input type="time" name="class_time">
    <label>لینک Jitsi Meet (اختیاری)</label><input name="meeting_link" type="url" placeholder="https://meet.jit.si/...">
    <label>لینک Google Meet (اختیاری)</label><input name="google_meet_link" type="url" placeholder="https://meet.google.com/...">
    <label>لینک اسکای‌روم (اختیاری)</label><input name="skyroom_link" type="url" placeholder="https://www.skyroom.online/...">
    <button>ثبت کلاس و تولید لینک اختصاصی</button></form></div>
    <div class="card"><h3>فهرست کلاس‌های آنلاین</h3><div class="tablebox"><table>
    <tr><th>ردیف</th><th>عنوان</th><th>پایه</th><th>درس</th><th>دبیر</th><th>تاریخ شمسی</th><th>ساعت</th><th>لینک اختصاصی</th><th>عملیات</th></tr>
    {% for c in data %}<tr><td>{{ loop.index }}</td><td>{{ c['title'] }}</td><td>{{ c['grade'] }}</td><td>{{ c['subject'] }}</td><td>{{ c['teacher'] }}</td>
    <td>{{ to_shamsi(c['class_date']) }}</td><td>{{ c['class_time'] }}</td><td>
    {% if c['public_url'] %}<a class="btn green" href="{{ c['public_url'] }}" target="_blank" rel="noopener">باز کردن لینک</a>
    <button type="button" class="copy-link" data-copy="{{ c['public_url'] }}">کپی لینک</button>
    <div class="linkbox">{{ c['public_url'] }}</div>
    {% else %}کد لینک موجود نیست{% endif %}</td><td><a class="btn edit" href="/classes/edit/{{ c['id'] }}">ویرایش</a>
    <form method="post" action="/classes/delete/{{ c['id'] }}" style="display:inline" onsubmit="return confirm('کلاس حذف شود؟')"><button class="delete">حذف</button></form>
    </td></tr>{% else %}<tr><td colspan="9">هنوز کلاسی ثبت نشده است.</td></tr>{% endfor %}</table></div></div>""" + back()
    content += """
    <script>
    document.addEventListener("click", async function (event) {
        const button = event.target.closest(".copy-link");
        if (!button) return;
        const value = button.getAttribute("data-copy") || "";
        try {
            if (navigator.clipboard && window.isSecureContext) {
                await navigator.clipboard.writeText(value);
            } else {
                const field = document.createElement("textarea");
                field.value = value;
                field.setAttribute("readonly", "");
                field.style.position = "fixed";
                field.style.opacity = "0";
                document.body.appendChild(field);
                field.select();
                const copied = document.execCommand("copy");
                field.remove();
                if (!copied) throw new Error("copy unavailable");
            }
            const oldText = button.textContent;
            button.textContent = "کپی شد";
            setTimeout(() => button.textContent = oldText, 1600);
        } catch (error) {
            window.prompt("لینک کلاس را کپی کنید:", value);
        }
    });
    </script>"""
    return page("مدیریت کلاس‌های آنلاین", content, data=data, grades=GRADES, assignments=assignments, to_shamsi=to_shamsi)

def new_unique_code(con):
    for _ in range(50):
        code = secrets.token_urlsafe(24)
        if not con.execute("SELECT 1 FROM classes WHERE access_code=?", (code,)).fetchone():
            return code
    raise RuntimeError("ساخت کد اختصاصی یکتا ناموفق بود.")

@app.route("/classes/add", methods=["POST"])
def add_class():
    title = val("title")
    meeting_link = val("meeting_link")
    google_meet_link = val("google_meet_link")
    skyroom_link = val("skyroom_link")
    if not title:
        return "عنوان کلاس الزامی است.", 400
    if val("grade") and val("grade") not in GRADES:
        return "پایه انتخاب‌شده معتبر نیست.", 400
    if not all(valid_meeting_link(x) for x in (meeting_link, google_meet_link, skyroom_link)):
        return "همه لینک‌ها باید نشانی معتبر با http:// یا https:// باشند.", 400
    try:
        class_date = shamsi_to_gregorian(val("class_date"))
    except Exception:
        return "تاریخ را به شکل سال/ماه/روز شمسی مانند ۱۴۰۵/۰۹/۰۸ وارد کنید.", 400

    con = connect()
    try:
        assignment_id = request.form.get("assignment_id", "").strip()
        if not assignment_id.isdigit():
            return "ابتدا یک تخصیص معتبر دبیر و درس انتخاب کنید.", 400
        assignment = con.execute("""SELECT a.teacher_id,a.grade,a.subject,t.name
            FROM teacher_subject_assignments a JOIN teachers t ON t.id=a.teacher_id
            WHERE a.id=? AND t.position='دبیر'""", (int(assignment_id),)).fetchone()
        if not assignment:
            return "تخصیص انتخاب‌شده معتبر نیست؛ ابتدا تخصیص درس را ثبت کنید.", 400
        code = new_unique_code(con)
        values = {
            "title": title, "grade": assignment["grade"], "subject": assignment["subject"],
            "teacher": assignment["name"], "teacher_id": assignment["teacher_id"], "field": "",
            "class_date": class_date, "class_time": val("class_time"),
            "link": "/class/" + code, "access_code": code,
            "meeting_link": meeting_link,
            "google_meet_link": google_meet_link,
            "skyroom_link": skyroom_link
        }
        # ستون‌های اجباری احتمالی در دیتابیس‌های قدیمی نیز مقدار می‌گیرند.
        info = con.execute("PRAGMA table_info(classes)").fetchall()
        columns, params = [], []
        for col in info:
            name = col["name"]
            if name == "id":
                continue
            if name in values:
                columns.append('"' + name + '"')
                params.append(values[name])
            elif col["notnull"] and col["dflt_value"] is None:
                columns.append('"' + name + '"')
                params.append("")
        placeholders = ",".join(["?"] * len(params))
        sql = "INSERT INTO classes (" + ",".join(columns) + ") VALUES (" + placeholders + ")"
        cur = con.execute(sql, params)
        con.commit()
        saved = con.execute("SELECT id,access_code FROM classes WHERE id=?", (cur.lastrowid,)).fetchone()
        if not saved or saved["access_code"] != code:
            raise RuntimeError("ثبت کلاس در پایگاه داده تأیید نشد.")
    except sqlite3.IntegrityError:
        con.rollback()
        app.logger.exception("خطای محدودیت دیتابیس هنگام ثبت کلاس")
        return "ثبت کلاس به دلیل محدودیت دیتابیس انجام نشد. جزئیات خطا را در ترمینال ببینید.", 409
    except Exception:
        con.rollback()
        app.logger.exception("خطا هنگام ایجاد کلاس")
        return "خطا هنگام ثبت کلاس. جزئیات خطا در ترمینال پایتون ثبت شده است.", 500
    finally:
        con.close()
    return redirect(url_for("classes"))


@app.route("/teacher/classes")
def teacher_classes():
    """پنل دبیر؛ فقط کلاس‌هایی که نام دبیرشان با حساب کاربری تطبیق دارد."""
    con = connect()
    try:
        con.execute("""CREATE TABLE IF NOT EXISTS teacher_subject_assignments(
            id INTEGER PRIMARY KEY AUTOINCREMENT, teacher_id INTEGER NOT NULL,
            grade TEXT NOT NULL, subject TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(teacher_id,grade,subject),
            FOREIGN KEY(teacher_id) REFERENCES teachers(id) ON DELETE CASCADE
        )""")
        teacher = resolve_teacher_for_user(con, session.get("user_id"))
        teacher_name = teacher["name"] if teacher else ""
        assigned_subjects = con.execute(
            "SELECT grade,subject FROM teacher_subject_assignments WHERE teacher_id=? ORDER BY grade,subject",
            (teacher["id"],)
        ).fetchall() if teacher else []
        if not teacher:
            return page("پنل دبیر", '<div class="card notice">حساب دبیر به پرونده پرسنلی متصل نیست. نام کاربری باید با شماره پرسنلی یا کد ملی ثبت‌شده در پرونده دبیر یکسان باشد، یا مدیر اتصال حساب را بررسی کند.</div>' + back()), 400
        rows = con.execute("""SELECT DISTINCT c.id,c.title,c.grade,c.subject,c.teacher,c.class_date,c.class_time,
            c.meeting_link,c.google_meet_link,c.skyroom_link,c.access_code
            FROM classes c JOIN teacher_subject_assignments a
              ON a.teacher_id=? AND a.grade=c.grade AND a.subject=c.subject
            WHERE COALESCE(c.attendance_only,0)=0 AND
              (c.teacher_id=? OR (c.teacher_id IS NULL AND TRIM(COALESCE(c.teacher,''))=TRIM(?)))
            ORDER BY c.id DESC""", (teacher["id"],teacher["id"],teacher["name"] or "")).fetchall()
    finally:
        con.close()

    content = """
    <div class="card"><h3>کلاس‌های اختصاص‌یافته به شما</h3><p><a class="btn green" href="/teacher/attendance">رفتن به حضور و غیاب و پیامک اولیا</a></p>
    <p>نام دبیر: {{ teacher_name }}</p>
    <h3>درس‌های اختصاص‌یافته به شما</h3>
    <div class="tablebox"><table><tr><th>پایه</th><th>درس</th></tr>
    {% for a in assigned_subjects %}<tr><td>{{a['grade']}}</td><td>{{a['subject']}}</td></tr>
    {% else %}<tr><td colspan="2">هنوز درسی از طرف مدیر به حساب شما اختصاص داده نشده است.</td></tr>{% endfor %}</table></div>
    <p class="notice">ورود به کلاس فقط از طریق صفحه اختصاصی سامانه همیار دانش انجام می‌شود. ابتدا دکمه «ورود به صفحه اختصاصی کلاس» را بزنید؛ سپس در صفحه کلاس، دکمه ورود به جلسه آنلاین را انتخاب کنید.</p>
    <div class="tablebox"><table>
    <tr><th>عنوان کلاس</th><th>پایه</th><th>درس</th><th>تاریخ</th><th>ساعت</th><th>صفحه اختصاصی کلاس در سامانه</th><th>ثبت یا ویرایش لینک جلسه</th></tr>
    {% for c in rows %}<tr><td>{{ c['title'] }}</td><td>{{ c['grade'] or '—' }}</td>
    <td>{{ c['subject'] or '—' }}</td><td>{{ to_shamsi(c['class_date']) or '—' }}</td>
    <td>{{ c['class_time'] or '—' }}</td>
    <td>{% if c['access_code'] %}<a class="btn" href="{{ url_for('class_entry', code=c['access_code']) }}" rel="noopener">ورود به صفحه اختصاصی کلاس</a>{% else %}لینک اختصاصی ندارد{% endif %}</td>
    <td><form method="post" action="/teacher/classes/{{ c['id'] }}/meeting">
    <input name="meeting_link" type="url" placeholder="لینک Jitsi" value="{{ c['meeting_link'] or '' }}">
    <input name="google_meet_link" type="url" placeholder="لینک Google Meet" value="{{ c['google_meet_link'] or '' }}">
    <input name="skyroom_link" type="url" placeholder="لینک اسکای‌روم" value="{{ c['skyroom_link'] or '' }}">
    <button class="green">ذخیره لینک‌ها</button></form></td></tr>
    {% else %}<tr><td colspan="7">برای درس‌ها و پایه‌های اختصاص‌یافته هنوز کلاس آن دبیر ثبت نشده است. مدیر باید ابتدا در «مدیریت کلاس‌های آنلاین» برای همین تخصیص، کلاس ایجاد کند.</td></tr>{% endfor %}
    </table></div></div>""" + back()
    return page("پنل ثبت لینک جلسه دبیر", content, rows=rows,
                teacher_name=teacher_name, assigned_subjects=assigned_subjects, to_shamsi=to_shamsi)

@app.route("/teacher/grades", methods=["GET"])
def teacher_grades():
    """فهرست ثبت نمره بر اساس درس‌های اختصاص‌یافته؛ وابسته به ساخت کلاس آنلاین نیست."""
    con = connect()
    try:
        teacher = resolve_teacher_for_user(con, session.get("user_id"))
        if not teacher:
            return page(
                "ثبت نمرات دبیر",
                '<div class="card notice">حساب کاربری به پرونده دبیر متصل نیست. مدیر باید حساب را بررسی کند.</div>' + back()
            ), 400
        assignments = con.execute("""
            SELECT id,grade,subject
            FROM teacher_subject_assignments
            WHERE teacher_id=?
            ORDER BY grade,subject
        """, (teacher["id"],)).fetchall()
    finally:
        con.close()

    content = """<div class="card"><h3>ثبت نمرات مستمر ماهانه</h3>
    <p>دبیر: {{ teacher_name }}</p>
    <p class="notice">برای ثبت نمره، پایه و درس اختصاص‌یافته را انتخاب کنید. ثبت نمره به ایجاد کلاس آنلاین وابسته نیست.</p>
    <div class="tablebox"><table>
    <tr><th>ردیف</th><th>پایه</th><th>درس</th><th>عملیات</th></tr>
    {% for a in assignments %}
    <tr><td>{{ loop.index }}</td><td>{{ a['grade'] }}</td><td>{{ a['subject'] }}</td>
    <td><a class="btn green" href="{{ url_for('teacher_grade_assignment', assignment_id=a['id']) }}">ورود به فهرست دانش‌آموزان و ثبت نمره</a></td></tr>
    {% else %}<tr><td colspan="4">هنوز هیچ درس و پایه‌ای از طرف مدیر به این دبیر اختصاص داده نشده است.</td></tr>{% endfor %}
    </table></div></div>""" + back('/')

    return page(
        "ثبت نمرات مستمر دبیر", content,
        assignments=assignments,
        teacher_name=teacher["name"] or ""
    )


@app.route("/teacher/grades/<int:class_id>", methods=["GET"])
def teacher_grade_class(class_id):
    con = connect()
    try:
        class_row = assigned_class_for_user(con, class_id, session.get("user_id"))
        if not class_row:
            abort(403)
        month = request.args.get("month", MONTHS[0])
        if month not in MONTHS: month = MONTHS[0]
        students_rows = con.execute("""SELECT s.id,s.name,
            (SELECT sg.score FROM student_grades sg WHERE sg.student_id=s.id AND sg.subject=? AND sg.term=? ORDER BY sg.id DESC LIMIT 1) AS score
            FROM students s WHERE s.grade=? ORDER BY s.name""",
            (class_row["subject"], month, class_row["grade"])).fetchall()
    finally: con.close()
    content = """<div class="card"><h3>ثبت نمرات کلاس</h3>
    <p><b>کلاس:</b> {{ class_row['title'] }} | <b>پایه:</b> {{ class_row['grade'] }} | <b>درس:</b> {{ class_row['subject'] }}</p>
    <form method="get"><label>ماه تحصیلی</label><select name="month">{% for m in months %}<option value="{{m}}" {% if m==month %}selected{% endif %}>{{m}}</option>{% endfor %}</select><button>نمایش</button></form>
    <div class="tablebox"><table><tr><th>ردیف</th><th>دانش‌آموز</th><th>نمره فعلی</th><th>ثبت نمره</th></tr>
    {% for st in students_rows %}<tr><td>{{loop.index}}</td><td>{{st['name']}}</td><td>{{st['score'] if st['score'] is not none else 'ثبت نشده'}}</td><td>
    <form method="post" action="{{url_for('teacher_save_grade',class_id=class_row['id'])}}"><input type="hidden" name="student_id" value="{{st['id']}}"><input type="hidden" name="term" value="{{month}}"><input type="number" name="score" min="0" max="20" step="0.25" required><input name="description" maxlength="250" placeholder="توضیحات"><button class="green">ذخیره</button></form></td></tr>
    {% else %}<tr><td colspan="4">دانش‌آموزی در این پایه ثبت نشده است.</td></tr>{% endfor %}</table></div></div>""" + back('/teacher/grades')
    return page("ثبت نمرات کلاس", content, class_row=class_row, students_rows=students_rows, months=MONTHS, month=month)

@app.route("/teacher/grades/<int:class_id>/save", methods=["POST"])
def teacher_save_grade(class_id):
    student_id=request.form.get("student_id",type=int); term=val("term")
    try: score=float(normalize_digits(val("score")).replace("٫",".").replace(",","."))
    except (TypeError,ValueError): return "نمره واردشده معتبر نیست.",400
    if term not in MONTHS or not 0<=score<=20 or not student_id: return "اطلاعات نمره معتبر نیست.",400
    con=connect()
    try:
        class_row=assigned_class_for_user(con,class_id,session.get("user_id"))
        if not class_row: abort(403)
        student=con.execute("SELECT id FROM students WHERE id=? AND grade=?",(student_id,class_row["grade"])).fetchone()
        if not student: abort(403)
        subject=class_row["subject"]
        old=con.execute("SELECT id FROM student_grades WHERE student_id=? AND subject=? AND term=? ORDER BY id DESC LIMIT 1",(student_id,subject,term)).fetchone()
        if old: con.execute("UPDATE student_grades SET score=?,description=? WHERE id=?",(score,val("description"),old["id"]))
        else: con.execute("INSERT INTO student_grades(student_id,subject,term,score,description) VALUES(?,?,?,?,?)",(student_id,subject,term,score,val("description")))
        con.commit()
    finally: con.close()
    return redirect(url_for("teacher_grade_class",class_id=class_id,month=term))


@app.route("/teacher/grades/assignment/<int:assignment_id>", methods=["GET"])
def teacher_grade_assignment(assignment_id):
    """نمایش دانش‌آموزان پایه مربوط به یک درس اختصاص‌یافته به دبیر."""
    con = connect()
    try:
        teacher = resolve_teacher_for_user(con, session.get("user_id"))
        if not teacher:
            abort(403)

        assignment = con.execute("""
            SELECT id,grade,subject FROM teacher_subject_assignments
            WHERE id=? AND teacher_id=?
        """, (assignment_id, teacher["id"])).fetchone()
        if not assignment:
            abort(403)

        month = request.args.get("month", MONTHS[0])
        if month not in MONTHS:
            month = MONTHS[0]

        students_rows = con.execute("""
            SELECT s.id,s.name,s.father_name,
                (SELECT sg.score FROM student_grades sg
                 WHERE sg.student_id=s.id AND sg.subject=? AND sg.term=?
                 ORDER BY sg.id DESC LIMIT 1) AS score,
                (SELECT sg.description FROM student_grades sg
                 WHERE sg.student_id=s.id AND sg.subject=? AND sg.term=?
                 ORDER BY sg.id DESC LIMIT 1) AS description
            FROM students s
            WHERE s.grade=?
            ORDER BY s.name
        """, (
            assignment["subject"], month,
            assignment["subject"], month,
            assignment["grade"]
        )).fetchall()
    finally:
        con.close()

    content = """<div class="card">
    <h3>ثبت نمرات مستمر ماهانه دانش‌آموزان</h3>
    <p><b>پایه:</b> {{ assignment['grade'] }} | <b>درس:</b> {{ assignment['subject'] }} | <b>تعداد دانش‌آموزان:</b> {{ students_rows|length }}</p>
    <form method="get" style="display:flex;gap:8px;align-items:end;flex-wrap:wrap">
      <div><label>ماه تحصیلی</label>
      <select name="month">{% for m in months %}
        <option value="{{ m }}" {% if m==month %}selected{% endif %}>{{ m }}</option>
      {% endfor %}</select></div>
      <button>نمایش فهرست ماه</button>
    </form>
    <p class="notice">برای ثبت سریع، ستون نمرات را از Excel کپی کنید و روی خانه نمره دانش‌آموز اول کلیک کرده و Paste بزنید. نمرات به‌ترتیب ردیف‌ها پخش می‌شوند. می‌توانید ستون توضیحات را هم جداگانه کپی کنید. سپس فقط یک‌بار «ذخیره همه نمرات» را بزنید.</p>
    <form method="post" action="{{ url_for('teacher_save_assignment_grade', assignment_id=assignment['id']) }}" id="bulk-grade-form">
      <input type="hidden" name="term" value="{{ month }}">
      <div class="tablebox"><table id="bulk-grade-table">
      <tr><th>ردیف</th><th>نام و نام خانوادگی</th><th>نام پدر</th><th>نمره قبلی</th><th>نمره مستمر</th><th>توضیحات</th></tr>
      {% for st in students_rows %}
        <tr>
          <td>{{ loop.index }}</td><td>{{ st['name'] }}<input type="hidden" name="student_id" value="{{ st['id'] }}"></td><td>{{ st['father_name'] or '—' }}</td>
          <td>{{ st['score'] if st['score'] is not none else 'ثبت نشده' }}</td>
          <td><input class="bulk-grade-score" data-row="{{ loop.index0 }}" name="score_{{ st['id'] }}" type="text" inputmode="decimal" value="{{ st['score'] if st['score'] is not none else '' }}" placeholder="۰ تا ۲۰" style="max-width:105px;margin:0"></td>
          <td><input class="bulk-grade-description" data-row="{{ loop.index0 }}" name="description_{{ st['id'] }}" maxlength="250" value="{{ st['description'] or '' }}" placeholder="توضیحات اختیاری" style="max-width:180px;margin:0"></td>
        </tr>
      {% else %}<tr><td colspan="6">دانش‌آموزی در این پایه ثبت نشده است.</td></tr>{% endfor %}
      </table></div>
      <p class="notice bulk-paste-status" aria-live="polite">برای چسباندن، روی خانه نمره ردیف اول کلیک کنید و Paste بزنید.</p>
      <button class="green" type="submit">ذخیره همه نمرات</button>
    </form>
    <script>
    (function(){
      const table=document.getElementById('bulk-grade-table');
      if(!table)return;
      table.addEventListener('paste',function(event){
        const target=event.target;
        if(!target || !target.matches('.bulk-grade-score,.bulk-grade-description'))return;
        // در بعضی نسخه‌های WebView مقدار clipboardData ممکن است موجود نباشد.
        const clipboard=event.clipboardData;
        if(!clipboard || typeof clipboard.getData!=='function')return;
        let clip='';
        try { clip=clipboard.getData('text/plain') || clipboard.getData('text') || ''; }
        catch(error) { return; }
        if(!clip || !/[\r\n\t]/.test(clip))return;
        event.preventDefault();
        const isDescription=target.classList.contains('bulk-grade-description');
        const lines=clip.replace(/\r\n/g,'\n').replace(/\r/g,'\n').split('\n');
        while(lines.length && lines[lines.length-1].trim()==='')lines.pop();
        const start=Math.max(0,parseInt(target.dataset.row||'0',10)||0);
        const selector=isDescription?'.bulk-grade-description':'.bulk-grade-score';
        const inputs=table.querySelectorAll(selector);
        let pasted=0;
        lines.forEach(function(line,index){
          const input=inputs[start+index];
          if(!input)return;
          // اگر محدوده چندستونه باشد، فقط ستون نخست در ستون انتخاب‌شده درج می‌شود.
          const value=line.split('\t')[0].trim();
          input.value=value;
          input.dispatchEvent(new Event('input',{bubbles:true}));
          input.dispatchEvent(new Event('change',{bubbles:true}));
          pasted++;
        });
        const notice=table.closest('form').querySelector('.bulk-paste-status');
        if(notice)notice.textContent=pasted+' ردیف از کلیپ‌بورد دریافت شد.';
      });
    })();
    </script>
    <p class="notice">نمره‌های قبلی با ثبت گروهی ویرایش می‌شوند؛ خانه‌های خالی بدون تغییر باقی می‌مانند. بازه مجاز نمره صفر تا ۲۰ است.</p>
    </div>""" + back('/teacher/grades')

    return page(
        "فهرست نمرات دانش‌آموزان",
        content,
        assignment=assignment,
        students_rows=students_rows,
        months=MONTHS,
        month=month
    )


@app.route("/teacher/grades/assignment/<int:assignment_id>/save", methods=["POST"])
def teacher_save_assignment_grade(assignment_id):
    """ذخیره یک‌جای نمرات؛ فقط دانش‌آموزان پایه و درس تخصیص‌یافته به دبیر مجازند."""
    term = val("term")
    if term not in MONTHS:
        return "ماه تحصیلی معتبر نیست.", 400

    con = connect()
    saved = 0
    try:
        teacher = resolve_teacher_for_user(con, session.get("user_id"))
        if not teacher:
            abort(403)
        assignment = con.execute("""
            SELECT grade,subject FROM teacher_subject_assignments
            WHERE id=? AND teacher_id=?
        """, (assignment_id, teacher["id"])).fetchone()
        if not assignment:
            abort(403)

        student_ids = request.form.getlist("student_id")
        if not student_ids:
            # سازگاری با فرم تکی نسخه‌های قبلی
            one_id = request.form.get("student_id", type=int)
            if one_id:
                student_ids = [str(one_id)]
        if not student_ids:
            return "هیچ دانش‌آموزی برای ثبت نمره ارسال نشده است.", 400

        con.execute("BEGIN")
        for raw_id in student_ids:
            if not str(raw_id).isdigit():
                return "شناسه دانش‌آموز نامعتبر است.", 400
            student_id = int(raw_id)
            student = con.execute(
                "SELECT id FROM students WHERE id=? AND grade=?",
                (student_id, assignment["grade"])
            ).fetchone()
            if not student:
                abort(403)

            # فرم جدید گروهی، نام فیلد را با شناسه دانش‌آموز ارسال می‌کند.
            score_raw = request.form.get("score_" + str(student_id))
            description = request.form.get("description_" + str(student_id), "")[:250]
            if score_raw is None:
                # پشتیبانی از فرم تکی قدیمی
                score_raw = request.form.get("score", "")
                description = request.form.get("description", "")[:250]
            score_raw = normalize_digits(score_raw).replace("٫", ".").replace(",", ".").strip()
            if not score_raw:
                continue
            try:
                score = float(score_raw)
            except (TypeError, ValueError):
                con.rollback()
                return "نمره واردشده برای یکی از دانش‌آموزان معتبر نیست؛ فقط عدد صفر تا ۲۰ وارد کنید.", 400
            if not 0 <= score <= 20:
                con.rollback()
                return "یکی از نمرات خارج از بازه صفر تا ۲۰ است.", 400

            old = con.execute("""
                SELECT id FROM student_grades
                WHERE student_id=? AND subject=? AND term=?
                ORDER BY id DESC LIMIT 1
            """, (student_id, assignment["subject"], term)).fetchone()
            if old:
                con.execute(
                    "UPDATE student_grades SET score=?,description=? WHERE id=?",
                    (score, description, old["id"])
                )
            else:
                con.execute("""
                    INSERT INTO student_grades(student_id,subject,term,score,description)
                    VALUES(?,?,?,?,?)
                """, (student_id, assignment["subject"], term, score, description))
            saved += 1
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()

    return redirect(url_for(
        "teacher_grade_assignment",
        assignment_id=assignment_id,
        month=term,
        saved=saved
    ))


def _teacher_attendance_classes(con, user_id):
    """Return one stable attendance target for each assigned grade/subject."""
    teacher = resolve_teacher_for_user(con, user_id)
    if not teacher:
        return None, []

    ensure_columns(con, "classes", {
        "attendance_only": "INTEGER NOT NULL DEFAULT 0",
        "teacher_id": "INTEGER",
        "grade": "TEXT",
        "subject": "TEXT",
        "teacher": "TEXT"
    })

    assignments = con.execute(
        "SELECT id,grade,subject FROM teacher_subject_assignments "
        "WHERE teacher_id=? ORDER BY grade,subject",
        (teacher["id"],)
    ).fetchall()

    for assignment in assignments:
        grade = (assignment["grade"] or "").strip()
        subject = (assignment["subject"] or "").strip()
        if not grade or not subject:
            continue

        # Do not let an unrelated/old online-class record suppress attendance.
        internal = con.execute("""
            SELECT id FROM classes
            WHERE attendance_only=1 AND teacher_id=? AND grade=? AND subject=?
            ORDER BY id DESC LIMIT 1
        """, (teacher["id"], grade, subject)).fetchone()

        if not internal:
            code = new_unique_code(con)
            title = "حضور و غیاب - " + grade + " - " + subject
            values = {
                "title": title, "grade": grade, "subject": subject,
                "teacher": teacher["name"] or "", "teacher_id": teacher["id"],
                "field": "", "class_date": None, "class_time": "",
                "link": "/class/" + code, "access_code": code,
                "meeting_link": "", "google_meet_link": "",
                "skyroom_link": "", "attendance_only": 1
            }
            info = con.execute("PRAGMA table_info(classes)").fetchall()
            columns, params = [], []
            for col in info:
                name = col["name"]
                if name == "id":
                    continue
                if name in values:
                    columns.append('"' + name + '"')
                    params.append(values[name])
                elif col["notnull"] and col["dflt_value"] is None:
                    columns.append('"' + name + '"')
                    params.append("")
            placeholders = ",".join(["?"] * len(params))
            con.execute(
                "INSERT INTO classes (" + ",".join(columns) + ") VALUES (" + placeholders + ")",
                params
            )

    con.commit()

    # The dropdown uses only these internal targets, so it cannot disappear
    # because an online class has a missing or mismatched teacher name/ID.
    rows = con.execute("""
        SELECT c.id,c.title,c.grade,c.subject,c.teacher,c.teacher_id,c.attendance_only
        FROM classes c
        JOIN teacher_subject_assignments a
          ON a.teacher_id=c.teacher_id
         AND a.grade=c.grade
         AND a.subject=c.subject
        WHERE c.teacher_id=? AND c.attendance_only=1
        ORDER BY c.grade,c.subject,c.id DESC
    """, (teacher["id"],)).fetchall()

    # Keep one newest row per assigned grade/subject if an earlier version
    # created duplicate internal groups.
    unique_rows = []
    seen = set()
    for row in rows:
        key = (row["grade"], row["subject"])
        if key not in seen:
            unique_rows.append(row)
            seen.add(key)
    return teacher, unique_rows


def _teacher_can_take_attendance(con, user_id, class_id):
    teacher, assigned_classes = _teacher_attendance_classes(con, user_id)
    if not teacher:
        return None, None
    class_row = next((c for c in assigned_classes if c["id"] == class_id), None)
    return teacher, class_row


@app.route("/teacher/attendance", methods=["GET"])
def teacher_attendance():
    # فهرست کلاس‌های دبیر و ثبت حضور و غیاب روزانه.
    con = connect()
    try:
        teacher, rows = _teacher_attendance_classes(con, session.get("user_id"))
        teacher_name = teacher["name"] if teacher else ""
        if not teacher:
            return page("حضور و غیاب", '<div class="card notice">حساب کاربری به پرونده دبیر متصل نیست. مدیر باید شماره پرسنلی یا کد ملی حساب را با پرونده دبیر تطبیق دهد.</div>' + back()), 400
        selected = request.args.get("class_id", type=int)
        class_row = next((c for c in rows if c["id"] == selected), None)
        attendance_date = request.args.get("date", "").strip() or datetime.now().strftime("%Y-%m-%d")
        students_rows = []
        if class_row:
            students_rows = con.execute('''SELECT s.id,s.name,s.parent_phone,a.status,a.note
                FROM students s LEFT JOIN attendance a ON a.student_id=s.id AND a.class_id=? AND a.attendance_date=?
                WHERE s.grade=? ORDER BY s.name''', (class_row["id"], attendance_date, class_row["grade"])).fetchall()
        logs = con.execute("SELECT phone,status,created_at FROM sms_logs ORDER BY id DESC LIMIT 20").fetchall()
        sms_ready = bool(os.environ.get("KAVENEGAR_API_KEY") and os.environ.get("KAVENEGAR_SENDER"))
    finally:
        con.close()
    content = '''
    <div class="card"><h3>انتخاب کلاس و تاریخ</h3><form method="get">
    <label><strong>انتخاب پایه و درس اختصاص‌یافته از فهرست کشویی</strong></label>
    <select name="class_id" required onchange="this.form.submit()">
    <option value="">— ابتدا پایه و درس را انتخاب کنید —</option>
    {% for c in rows %}<option value="{{ c['id'] }}" {% if class_row and class_row['id']==c['id'] %}selected{% endif %}>{{ c['title'] }} | {{ c['grade'] }} | {{ c['subject'] }}</option>{% endfor %}
    </select>
    <label>تاریخ</label><input type="date" name="date" value="{{ attendance_date }}" required>
    <button>نمایش فهرست دانش‌آموزان</button></form>
    {% if not rows %}<p class="notice">کلاسی برای درس‌ها و پایه‌های اختصاص‌یافته به شما پیدا نشد. ابتدا مدیر باید درس و کلاس را به حساب شما اختصاص دهد.</p>{% endif %}
    </div>
    {% if class_row %}<div class="card"><h3>ثبت حضور و غیاب: {{ class_row['title'] }}</h3>
    <form method="post" action="/teacher/attendance/save"><input type="hidden" name="class_id" value="{{ class_row['id'] }}"><input type="hidden" name="date" value="{{ attendance_date }}">
    <div class="tablebox"><table><tr><th>ردیف</th><th>نام دانش‌آموز</th><th>شماره ولی</th><th>وضعیت</th><th>توضیحات</th></tr>
    {% for st in students_rows %}<tr><td>{{ loop.index }}</td><td>{{ st['name'] }}</td><td>{{ st['parent_phone'] or 'ثبت نشده' }}</td><td><select name="status_{{ st['id'] }}"><option value="حاضر" {% if st['status']=='حاضر' %}selected{% endif %}>حاضر</option><option value="غایب" {% if st['status']=='غایب' %}selected{% endif %}>غایب</option><option value="تأخیر" {% if st['status']=='تأخیر' %}selected{% endif %}>تأخیر</option><option value="غیبت موجه" {% if st['status']=='غیبت موجه' %}selected{% endif %}>غیبت موجه</option></select></td><td><input name="note_{{ st['id'] }}" value="{{ st['note'] or '' }}" placeholder="توضیح اختیاری"></td></tr>
    {% else %}<tr><td colspan="5">دانش‌آموزی برای این پایه ثبت نشده است.</td></tr>{% endfor %}</table></div><button class="green">ذخیره حضور و غیاب</button></form>
    <form method="post" action="/teacher/attendance/send-absent-sms" onsubmit="return confirm('برای غایبان این کلاس پیامک ارسال شود؟')"><input type="hidden" name="class_id" value="{{ class_row['id'] }}"><input type="hidden" name="date" value="{{ attendance_date }}"><label>متن پیامک</label><textarea name="message" required>ولی محترم، غیبت دانش‌آموز شما در کلاس امروز ثبت شده است. لطفاً موضوع را پیگیری فرمایید. همیار دانش</textarea><button class="green" {% if not sms_ready %}disabled{% endif %}>ارسال پیامک به اولیای غایبان</button></form>
    {% if not sms_ready %}<p class="notice">ارسال واقعی پیامک هنوز فعال نیست. برای فعال‌سازی، مدیر باید متغیرهای KAVENEGAR_API_KEY و KAVENEGAR_SENDER را در تنظیمات میزبان وارد کند.</p>{% endif %}</div>{% endif %}
    <div class="card"><h3>آخرین پیامک‌ها</h3><div class="tablebox"><table><tr><th>شماره</th><th>وضعیت</th><th>زمان</th></tr>{% for l in logs %}<tr><td>{{ l['phone'] }}</td><td>{{ l['status'] }}</td><td>{{ l['created_at'] }}</td></tr>{% else %}<tr><td colspan="3">هنوز پیامکی ثبت نشده است.</td></tr>{% endfor %}</table></div></div>''' + back()
    return page("حضور و غیاب و پیامک اولیا", content, rows=rows, class_row=class_row,
                attendance_date=attendance_date, students_rows=students_rows, logs=logs, sms_ready=sms_ready)


@app.route("/teacher/attendance/save", methods=["POST"])
def save_teacher_attendance():
    class_id = request.form.get("class_id", type=int)
    attendance_date = request.form.get("date", "").strip()
    try:
        datetime.strptime(attendance_date, "%Y-%m-%d")
    except ValueError:
        return "تاریخ نامعتبر است.", 400
    con = connect()
    try:
        teacher, cls = _teacher_can_take_attendance(con, session.get("user_id"), class_id)
        teacher_name = teacher["name"] if teacher else ""
        if not cls:
            abort(403)
        cls = con.execute("SELECT * FROM classes WHERE id=?", (class_id,)).fetchone()
        students_rows = con.execute("SELECT id FROM students WHERE grade=?", (cls["grade"],)).fetchall()
        allowed = {"حاضر", "غایب", "تأخیر", "غیبت موجه"}
        for st in students_rows:
            sid = st["id"]
            status = request.form.get(f"status_{sid}", "حاضر")
            if status not in allowed:
                continue
            note = request.form.get(f"note_{sid}", "").strip()[:500]
            con.execute('''INSERT INTO attendance(class_id,student_id,attendance_date,status,note,recorded_by)
                VALUES(?,?,?,?,?,?) ON CONFLICT(class_id,student_id,attendance_date)
                DO UPDATE SET status=excluded.status,note=excluded.note,recorded_by=excluded.recorded_by''',
                (class_id, sid, attendance_date, status, note, teacher_name))
        con.commit()
    finally:
        con.close()
    return redirect(url_for("teacher_attendance", class_id=class_id, date=attendance_date))


def send_kavenegar_sms(phone, message):
    # ارسال از طریق Kavenegar؛ کلید فقط از متغیر محیطی خوانده می‌شود.
    api_key = os.environ.get("KAVENEGAR_API_KEY", "").strip()
    sender = os.environ.get("KAVENEGAR_SENDER", "").strip()
    if not api_key or not sender:
        return False, "تنظیمات پنل پیامکی کامل نیست."
    payload = urllib.parse.urlencode({"receptor": phone, "sender": sender, "message": message}).encode("utf-8")
    url = f"https://api.kavenegar.com/v1/{urllib.parse.quote(api_key, safe='')}/sms/send.json"
    req = urllib.request.Request(url, data=payload, headers={"User-Agent": "ShahidChamranSchool/19"})
    try:
        with urllib.request.urlopen(req, timeout=15) as response:
            result = json.loads(response.read().decode("utf-8"))
        entries = result.get("entries") or []
        ok = bool(entries and int(entries[0].get("status", 0)) in (1, 2, 4, 5))
        return ok, json.dumps(result, ensure_ascii=False)[:1500]
    except Exception as exc:
        return False, str(exc)[:500]


@app.route("/teacher/attendance/send-absent-sms", methods=["POST"])
def teacher_send_absent_sms():
    class_id = request.form.get("class_id", type=int)
    attendance_date = request.form.get("date", "").strip()
    message = request.form.get("message", "").strip()[:900]
    try:
        datetime.strptime(attendance_date, "%Y-%m-%d")
    except ValueError:
        return "تاریخ نامعتبر است.", 400
    if not message:
        return "متن پیامک را وارد کنید.", 400
    con = connect()
    try:
        teacher, cls = _teacher_can_take_attendance(con, session.get("user_id"), class_id)
        teacher_name = teacher["name"] if teacher else ""
        if not cls:
            abort(403)
        cls = con.execute("SELECT * FROM classes WHERE id=?", (class_id,)).fetchone()
        absent = con.execute('''SELECT s.id,s.parent_phone FROM students s JOIN attendance a ON a.student_id=s.id
            WHERE a.class_id=? AND a.attendance_date=? AND a.status='غایب' ''', (class_id, attendance_date)).fetchall()
        con.close()
        con = None
        sent = failed = 0
        for st in absent:
            phone = normalize_digits(st["parent_phone"])
            if not re.fullmatch(r"09\d{9}", phone):
                ok, detail = False, "شماره همراه ولی ثبت نشده یا نامعتبر است."
            else:
                ok, detail = send_kavenegar_sms(phone, message)
            status = "ارسال شد" if ok else "ناموفق"
            con2 = connect()
            try:
                con2.execute("INSERT INTO sms_logs(student_id,phone,message,status,provider_response,sent_by) VALUES(?,?,?,?,?,?)",
                    (st["id"], phone or "نامشخص", message, status, detail, teacher_name))
                con2.commit()
            finally:
                con2.close()
            if ok: sent += 1
            else: failed += 1
    finally:
        if con is not None:
            con.close()
    return page("نتیجه ارسال پیامک", f'<div class="card"><h3>نتیجه ارسال</h3><p>ارسال موفق: {sent}</p><p>ناموفق: {failed}</p><p>تعداد غایبان: {len(absent)}</p></div><a class="btn" href="{url_for("teacher_attendance", class_id=class_id, date=attendance_date)}">بازگشت به حضور و غیاب</a>')


@app.route("/teacher/online-classes")
def teacher_online_classes_alias():
    """نشانی جایگزین برای دکمه ورود به کلاس‌های آنلاین دبیر."""
    return redirect(url_for("teacher_classes"))


@app.route("/teacher/classes/<int:id>/meeting", methods=["POST"])
def teacher_update_meeting(id):
    con = connect()
    try:
        teacher = resolve_teacher_for_user(con, session.get("user_id"))
        if not teacher:
            return "حساب دبیر به پرونده پرسنلی متصل نیست.", 400
        meeting_link = val("meeting_link")
        google_meet_link = val("google_meet_link")
        skyroom_link = val("skyroom_link")
        if not all(valid_meeting_link(x) for x in (meeting_link, google_meet_link, skyroom_link)):
            return "همه لینک‌ها باید نشانی معتبر با http:// یا https:// باشند.", 400
        owned = assigned_class_for_user(con, id, session.get("user_id"))
        if not owned:
            con.rollback()
            abort(403)
        con.execute(
            "UPDATE classes SET meeting_link=?,google_meet_link=?,skyroom_link=? WHERE id=?",
            (meeting_link, google_meet_link, skyroom_link, id)
        )
        con.commit()
    finally:
        con.close()
    return redirect(url_for("teacher_classes"))


@app.route("/class/<code>/join", methods=["GET"])
def class_join(code):
    """ورود واقعی به جلسه؛ نشانی بیرونی فقط پس از بررسی کد کلاس هدایت می‌شود."""
    con = connect()
    try:
        c = con.execute(
            "SELECT meeting_link FROM classes WHERE access_code=?",
            (code,)
        ).fetchone()
    finally:
        con.close()

    if not c:
        return page(
            "کلاس پیدا نشد",
            '<div class="card"><p class="notice">لینک کلاس معتبر نیست یا کلاس حذف شده است.</p></div>' + back()
        ), 404

    meeting_link = (c["meeting_link"] or "").strip()
    if not meeting_link or not valid_meeting_link(meeting_link):
        return page(
            "لینک جلسه ثبت نشده",
            '<div class="card"><p class="notice">دبیر هنوز لینک معتبر جلسه آنلاین را ثبت نکرده است.</p></div>' +
            back(url_for("class_entry", code=code))
        ), 400

    # مسیر سازگار قدیمی: هدایت HTTP واقعی به جلسه بیرونی.
    response = redirect(meeting_link, code=302)
    response.headers["Cache-Control"] = "no-store, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.route("/class/<code>")
def class_entry(code):
    con = connect()
    try:
        c = con.execute("SELECT * FROM classes WHERE access_code=?", (code,)).fetchone()
    finally:
        con.close()
    if not c:
        return page("کلاس پیدا نشد", '<div class="card"><p>این لینک معتبر نیست یا کلاس حذف شده است.</p></div>' + back()), 404
    content = """
    <div class="card"><p class="notice">صفحه اختصاصی کلاس در سامانه مدیریت همیار دانش</p><h2>{{ c['title'] }}</h2><p><b>پایه:</b> {{ c['grade'] or 'ثبت نشده' }}</p>
    <p><b>درس:</b> {{ c['subject'] or 'ثبت نشده' }}</p><p><b>دبیر:</b> {{ c['teacher'] or 'ثبت نشده' }}</p>
    <p><b>تاریخ:</b> {{ date or 'ثبت نشده' }}</p><p><b>ساعت:</b> {{ c['class_time'] or 'ثبت نشده' }}</p>
    {% if c['meeting_link'] or c['google_meet_link'] or c['skyroom_link'] %}
    <p class="notice">روش ورود به کلاس را انتخاب کنید:</p>
    {% if c['meeting_link'] %}
    <a class="btn green" href="{{ c['meeting_link'] }}" target="_blank" rel="noopener noreferrer">ورود اینترنتی به Jitsi</a>
    {% if jitsi_app_link %}<a class="btn" href="{{ jitsi_app_link }}" rel="noopener noreferrer">بازکردن در برنامه Jitsi Meet</a>{% endif %}
    <div class="linkbox"><a href="{{ c['meeting_link'] }}" target="_blank" rel="noopener noreferrer">{{ c['meeting_link'] }}</a></div>
    {% endif %}
    {% if c['google_meet_link'] %}
    <a class="btn" href="{{ c['google_meet_link'] }}" target="_blank" rel="noopener noreferrer">ورود به Google Meet</a>
    <div class="linkbox"><a href="{{ c['google_meet_link'] }}" target="_blank" rel="noopener noreferrer">{{ c['google_meet_link'] }}</a></div>
    {% endif %}
    {% if c['skyroom_link'] %}
    <a class="btn" href="{{ c['skyroom_link'] }}" target="_blank" rel="noopener noreferrer">ورود به اسکای‌روم</a>
    <div class="linkbox"><a href="{{ c['skyroom_link'] }}" target="_blank" rel="noopener noreferrer">{{ c['skyroom_link'] }}</a></div>
    {% endif %}
    {% else %}<p class="notice">هنوز لینک جلسه آنلاین ثبت نشده است. لطفاً با دبیر کلاس تماس بگیرید.</p>{% endif %}</div>"""
    return page(
        "ورود به کلاس آنلاین", content, c=c,
        date=to_shamsi(c["class_date"]),
        jitsi_app_link=make_jitsi_app_link(c["meeting_link"])
    )

@app.route("/classes/edit/<int:id>", methods=["GET", "POST"])
def edit_class(id):
    con=connect()
    try:
        c=con.execute("SELECT * FROM classes WHERE id=?",(id,)).fetchone()
        if not c: return "کلاس پیدا نشد.",404
        assignments=get_teacher_assignments(con)
        if request.method=="POST":
            title=val("title"); aid=request.form.get("assignment_id","").strip()
            if not title: return "عنوان کلاس الزامی است.",400
            if not aid.isdigit(): return "تخصیص دبیر و درس را انتخاب کنید.",400
            a=con.execute("""SELECT a.teacher_id,a.grade,a.subject,t.name FROM teacher_subject_assignments a
                JOIN teachers t ON t.id=a.teacher_id WHERE a.id=? AND t.position='دبیر'""",(int(aid),)).fetchone()
            if not a: return "تخصیص انتخاب‌شده معتبر نیست.",400
            meeting_link=val("meeting_link"); google_meet_link=val("google_meet_link"); skyroom_link=val("skyroom_link")
            if not all(valid_meeting_link(x) for x in (meeting_link,google_meet_link,skyroom_link)):
                return "همه لینک‌ها باید نشانی معتبر با http:// یا https:// باشند.",400
            try: class_date=shamsi_to_gregorian(val("class_date"))
            except Exception: return "تاریخ را به شکل سال/ماه/روز شمسی وارد کنید.",400
            con.execute("""UPDATE classes SET title=?,grade=?,subject=?,teacher=?,teacher_id=?,class_date=?,class_time=?,meeting_link=?,google_meet_link=?,skyroom_link=? WHERE id=?""",
                (title,a["grade"],a["subject"],a["name"],a["teacher_id"],class_date,val("class_time"),meeting_link,google_meet_link,skyroom_link,id))
            con.commit(); return redirect(url_for("classes"))
    except Exception:
        con.rollback(); app.logger.exception("خطا هنگام ویرایش کلاس")
        return "خطا هنگام ویرایش کلاس. جزئیات در ترمینال ثبت شده است.",500
    finally: con.close()
    content="""<div class="card"><h3>ویرایش کلاس آنلاین</h3><form method="post">
    <label>عنوان</label><input name="title" value="{{c['title']}}" required>
    <label>دبیر، پایه و درس</label><select name="assignment_id" required><option value="">انتخاب تخصیص</option>
    {% for a in assignments %}<option value="{{a['id']}}" {% if a['teacher_id']==c['teacher_id'] and a['grade']==c['grade'] and a['subject']==c['subject'] %}selected{% endif %}>{{a['name']}} — {{a['grade']}} — {{a['subject']}}</option>{% endfor %}</select>
    <label>تاریخ کلاس (شمسی)</label><input name="class_date" type="text" inputmode="numeric" value="{{date}}" placeholder="۱۴۰۵/۰۹/۰۸">
    <label>ساعت</label><input type="time" name="class_time" value="{{c['class_time'] or ''}}">
    <label>لینک Jitsi</label><input name="meeting_link" type="url" value="{{c['meeting_link'] or ''}}">
    <label>لینک Google Meet</label><input name="google_meet_link" type="url" value="{{c['google_meet_link'] or ''}}">
    <label>لینک اسکای‌روم</label><input name="skyroom_link" type="url" value="{{c['skyroom_link'] or ''}}">
    <button>ذخیره تغییرات</button></form></div>"""+back("/classes")
    return page("ویرایش کلاس",content,c=c,assignments=assignments,date=to_shamsi(c["class_date"]))


@app.route("/classes/delete/<int:id>", methods=["POST"])
def delete_class(id):
    con = connect()
    try:
        con.execute("DELETE FROM classes WHERE id=?", (id,))
        con.commit()
    finally:
        con.close()
    return redirect(url_for("classes"))


# ==================== امکانات افزوده نسخه ۲۲ ====================
# این بخش فقط جدول‌های جدید می‌سازد و به داده‌های نسخه قبلی دست نمی‌زند.
def init_v22_tables():
    con = connect()
    try:
        con.execute("""CREATE TABLE IF NOT EXISTS audit_logs(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER, username TEXT DEFAULT '', role TEXT DEFAULT '',
            action TEXT NOT NULL, endpoint TEXT DEFAULT '', method TEXT DEFAULT '',
            ip_address TEXT DEFAULT '', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
        con.execute("CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_logs(created_at)")
        con.execute("""CREATE TABLE IF NOT EXISTS school_notifications(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL, body TEXT NOT NULL, audience TEXT DEFAULT 'همه',
            created_by TEXT DEFAULT '', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
        con.commit()
    finally:
        con.close()

init_v22_tables()


def v22_audit(action, endpoint=""):
    """ثبت رویداد بدون ذخیره رمز عبور یا محتوای فرم."""
    if not session.get("user_id"):
        return
    con = connect()
    try:
        con.execute("""INSERT INTO audit_logs
            (user_id,username,role,action,endpoint,method,ip_address)
            VALUES(?,?,?,?,?,?,?)""",
            (session.get("user_id"), session.get("username", ""),
             session.get("role", ""), str(action)[:180],
             str(endpoint or request.endpoint or "")[:100],
             request.method, request.remote_addr or ""))
        con.commit()
    finally:
        con.close()


@app.after_request
def v22_audit_successful_posts(response):
    # فقط عملیات POST موفق؛ اطلاعات حساس فرم ثبت نمی‌شود.
    if (request.method == "POST" and response.status_code < 400
            and request.endpoint not in {"login", "logout"}):
        try:
            v22_audit("عملیات ثبت/ویرایش", request.endpoint or "")
        except Exception:
            app.logger.exception("ثبت رویداد مدیریتی ناموفق بود")
    return response


def v22_monthly_rows(month=None):
    con = connect()
    try:
        params = []
        where = ""
        if month and month in MONTHS:
            where = "WHERE sg.term=?"
            params.append(month)
        return con.execute(f"""
            SELECT s.id student_id,s.name,s.grade,sg.subject,sg.term,
                   AVG(sg.score) score,COUNT(sg.id) entries
            FROM students s JOIN student_grades sg ON sg.student_id=s.id
            {where}
            GROUP BY s.id,s.name,s.grade,sg.subject,sg.term
            ORDER BY s.grade,s.name,sg.subject
        """, params).fetchall()
    finally:
        con.close()


@app.route("/manager/analytics")
def v22_analytics():
    con = connect()
    try:
        students = con.execute("""
            SELECT s.id,s.name,s.grade,AVG(g.score) average,COUNT(g.id) n
            FROM students s LEFT JOIN student_grades g ON g.student_id=s.id
            GROUP BY s.id ORDER BY s.grade,s.name
        """).fetchall()
        attendance = con.execute("""
            SELECT s.id,s.name,COUNT(a.id) total,
                   SUM(CASE WHEN a.status='غایب' THEN 1 ELSE 0 END) absent
            FROM students s LEFT JOIN attendance a ON a.student_id=s.id
            GROUP BY s.id ORDER BY absent DESC,s.name
        """).fetchall()
        low = [r for r in students if r["average"] is not None and r["average"] < 10]
        missing = [r for r in attendance if (r["absent"] or 0) >= 3]
        count_graded = sum(1 for r in students if r["average"] is not None)
    finally:
        con.close()
    content = """
    <div class="card"><h3>خلاصه وضعیت آموزشی</h3>
    <div class="stats">
      <div class="stat"><div class="number">{{ total }}</div>کل دانش‌آموزان</div>
      <div class="stat"><div class="number">{{ graded }}</div>دارای نمره ثبت‌شده</div>
      <div class="stat"><div class="number">{{ low|length }}</div>میانگین کمتر از ۱۰</div>
      <div class="stat"><div class="number">{{ missing|length }}</div>دارای حداقل ۳ غیبت ثبت‌شده</div>
    </div></div>
    <div class="card"><h3>دانش‌آموزان نیازمند پیگیری تحصیلی</h3>
    <div class="tablebox"><table><tr><th>نام</th><th>پایه</th><th>میانگین کل</th><th>تعداد نمره</th><th>پرونده</th></tr>
    {% for s in low %}<tr><td>{{ s['name'] }}</td><td>{{ s['grade'] or '—' }}</td>
    <td>{{ '%.2f'|format(s['average']) }}</td><td>{{ s['n'] }}</td>
    <td><a class="btn" href="/students/view/{{ s['id'] }}">مشاهده</a></td></tr>
    {% else %}<tr><td colspan="5">موردی با میانگین کمتر از ۱۰ ثبت نشده است.</td></tr>{% endfor %}
    </table></div></div>
    <div class="card"><h3>هشدار غیبت</h3><p class="notice">این فهرست بر اساس رکوردهای ثبت‌شده در سامانه است و جایگزین بررسی دفتر حضور و غیاب نیست.</p>
    <div class="tablebox"><table><tr><th>نام</th><th>تعداد غیبت ثبت‌شده</th><th>کل رکوردها</th><th>پرونده</th></tr>
    {% for s in missing %}<tr><td>{{ s['name'] }}</td><td>{{ s['absent'] or 0 }}</td><td>{{ s['total'] }}</td>
    <td><a class="btn" href="/students/view/{{ s['id'] }}">مشاهده</a></td></tr>
    {% else %}<tr><td colspan="4">دانش‌آموزی با سه غیبت یا بیشتر ثبت نشده است.</td></tr>{% endfor %}
    </table></div></div>
    <div class="card"><h3>گزارش ماهانه</h3><form method="get" action="/manager/export.xlsx">
    <label>انتخاب ماه برای خروجی Excel</label><select name="month"><option value="">همه ماه‌ها</option>
    {% for m in months %}<option value="{{ m }}">{{ m }}</option>{% endfor %}</select>
    <button class="green">دریافت گزارش Excel</button></form>
    <form method="get" action="/manager/export.pdf"><label>ماه گزارش PDF</label>
    <select name="month"><option value="">همه ماه‌ها</option>{% for m in months %}<option value="{{ m }}">{{ m }}</option>{% endfor %}</select>
    <button>دریافت گزارش PDF</button></form>
    <a class="btn" href="/manager/alerts">فهرست هشدارها</a></div>""" + back()
    return page("تحلیل و پایش تحصیلی", content, total=len(students),
                graded=count_graded, low=low, missing=missing, months=MONTHS)


@app.route("/manager/alerts")
def v22_alerts():
    con = connect()
    try:
        grades = con.execute("""
            SELECT s.id,s.name,s.grade,g.term,AVG(g.score) average
            FROM students s JOIN student_grades g ON g.student_id=s.id
            GROUP BY s.id,g.term ORDER BY s.name
        """).fetchall()
        attendance = con.execute("""
            SELECT s.id,s.name,s.grade,
              SUM(CASE WHEN a.status='غایب' THEN 1 ELSE 0 END) absent
            FROM students s LEFT JOIN attendance a ON a.student_id=s.id
            GROUP BY s.id HAVING absent>=3 ORDER BY absent DESC
        """).fetchall()
    finally:
        con.close()
    order = {m:i for i,m in enumerate(MONTHS)}
    by_student = {}
    for row in grades:
        by_student.setdefault(row["id"], []).append(row)
    falling = []
    for sid, rows in by_student.items():
        rows = sorted(rows, key=lambda x: order.get(x["term"], -1))
        if len(rows) >= 2:
            previous, latest = rows[-2], rows[-1]
            if previous["average"] is not None and latest["average"] is not None:
                delta = float(previous["average"]) - float(latest["average"])
                if delta >= 2:
                    falling.append({"name": latest["name"], "grade": latest["grade"],
                                    "previous": previous["average"], "latest": latest["average"],
                                    "delta": delta})
    content = """
    <div class="card"><h3>هشدار افت نمره</h3>
    <p>افت دو نمره یا بیشتر نسبت به ماه قبلیِ دارای نمره ثبت‌شده، به‌عنوان هشدار اولیه نمایش داده می‌شود.</p>
    <div class="tablebox"><table><tr><th>دانش‌آموز</th><th>پایه</th><th>میانگین ماه قبل</th><th>میانگین ماه اخیر</th><th>میزان افت</th></tr>
    {% for r in falling %}<tr><td>{{ r.name }}</td><td>{{ r.grade or '—' }}</td>
    <td>{{ '%.2f'|format(r.previous) }}</td><td>{{ '%.2f'|format(r.latest) }}</td>
    <td>{{ '%.2f'|format(r.delta) }}</td></tr>{% else %}<tr><td colspan="5">هشدار افت نمره‌ای بر اساس داده‌های فعلی یافت نشد.</td></tr>{% endfor %}
    </table></div></div>
    <div class="card"><h3>هشدار غیبت‌های تکراری</h3>
    <div class="tablebox"><table><tr><th>دانش‌آموز</th><th>پایه</th><th>تعداد غیبت</th></tr>
    {% for r in absences %}<tr><td>{{ r['name'] }}</td><td>{{ r['grade'] or '—' }}</td><td>{{ r['absent'] }}</td></tr>
    {% else %}<tr><td colspan="3">موردی ثبت نشده است.</td></tr>{% endfor %}</table></div></div>""" + back("/manager/analytics")
    return page("هشدارهای آموزشی", content, falling=falling, absences=attendance)


@app.route("/manager/export.xlsx")
def v22_export_xlsx():
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    from openpyxl.utils import get_column_letter
    rows = v22_monthly_rows(request.args.get("month", ""))
    wb = Workbook()
    ws = wb.active
    ws.title = "گزارش نمرات"
    ws.sheet_view.rightToLeft = True
    ws.append(["نام دانش‌آموز", "پایه", "درس", "ماه", "میانگین نمره", "تعداد ثبت"])
    for row in rows:
        ws.append([row["name"], row["grade"] or "", row["subject"], row["term"],
                   round(float(row["score"]), 2), row["entries"]])
    for cell in ws[1]:
        cell.font = Font(name="Tahoma", bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="193F67")
        cell.alignment = Alignment(horizontal="center")
    for col in ws.columns:
        letter = get_column_letter(col[0].column)
        ws.column_dimensions[letter].width = min(max(max(len(str(c.value or "")) for c in col)+3, 14), 34)
        for cell in col:
            cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    v22_audit("دریافت خروجی Excel", "v22_export_xlsx")
    return send_file(output, as_attachment=True,
                     download_name="گزارش_نمرات_شهید_چمران.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.route("/manager/export.pdf")
def v22_export_pdf():
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    rows = v22_monthly_rows(request.args.get("month", ""))
    output = io.BytesIO()
    doc = SimpleDocTemplate(output, pagesize=landscape(A4),
                            rightMargin=24, leftMargin=24, topMargin=24, bottomMargin=24)
    font_name = "Helvetica"
    font_candidates = [
        "/system/fonts/NotoNaskhArabic-Regular.ttf",
        "/system/fonts/NotoNaskhArabicUI-Regular.ttf",
        "/system/fonts/NotoSansArabic-Regular.ttf",
        "/system/fonts/NotoSansArabicUI-Regular.ttf",
        "/system/fonts/DroidNaskh-Regular.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        str(BASE_DIR / "static" / "Vazirmatn-Regular.ttf")
    ]
    # در صورت تفاوت مسیر فونت در نسخه‌های اندروید/لینوکس، فونت‌های عربی را هم جست‌وجو کن.
    try:
        import glob
        font_candidates += glob.glob("/system/fonts/*Arabic*.ttf")
        font_candidates += glob.glob("/usr/share/fonts/**/*Arabic*.ttf", recursive=True)
    except Exception:
        pass
    for candidate in font_candidates:
        if os.path.exists(candidate):
            try:
                pdfmetrics.registerFont(TTFont("SchoolPersian", candidate))
                font_name = "SchoolPersian"
                break
            except Exception:
                pass
    if font_name == "Helvetica":
        return ("برای ساخت PDF فارسی، فونت فارسی/عربی TTF پیدا نشد. "
                "یک فونت مانند NotoNaskhArabic-Regular.ttf یا Vazirmatn-Regular.ttf "
                "در پوشه static برنامه قرار دهید و دوباره تلاش کنید."), 503
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle("SchoolTitle", parent=styles["Title"],
                                 fontName=font_name, fontSize=15, alignment=1)
    normal_style = ParagraphStyle("SchoolNormal", parent=styles["Normal"],
                                  fontName=font_name, fontSize=8, alignment=1)
    story = [Paragraph("گزارش نمرات همیار دانش", title_style),
             Paragraph("تاریخ تهیه: " + today_shamsi(), normal_style), Spacer(1, 12)]
    data = [["دانش‌آموز", "پایه", "درس", "ماه", "میانگین", "تعداد"]]
    for r in rows:
        data.append([str(r["name"]), str(r["grade"] or ""), str(r["subject"]),
                     str(r["term"]), f'{float(r["score"]):.2f}', str(r["entries"])])
    if len(data) == 1:
        data.append(["داده‌ای ثبت نشده است", "", "", "", "", ""])
    table = Table(data, repeatRows=1, colWidths=[145, 90, 150, 70, 70, 55])
    table.setStyle(TableStyle([
        ("BACKGROUND", (0,0), (-1,0), colors.HexColor("#193f67")),
        ("TEXTCOLOR", (0,0), (-1,0), colors.white),
        ("GRID", (0,0), (-1,-1), .4, colors.grey),
        ("ALIGN", (0,0), (-1,-1), "CENTER"),
        ("FONTNAME", (0,0), (-1,-1), font_name),
        ("FONTSIZE", (0,0), (-1,-1), 8),
        ("ROWBACKGROUNDS", (0,1), (-1,-1), [colors.white, colors.HexColor("#eef2f7")])
    ]))
    story.append(table)
    doc.build(story)
    output.seek(0)
    v22_audit("دریافت خروجی PDF", "v22_export_pdf")
    return send_file(output, as_attachment=True,
                     download_name="گزارش_نمرات_شهید_چمران.pdf",
                     mimetype="application/pdf")


@app.route("/manager/audit")
def v22_audit_page():
    if session.get("role") != "مدیر":
        abort(403)
    con = connect()
    try:
        logs = con.execute("""
            SELECT username,role,action,endpoint,method,ip_address,created_at
            FROM audit_logs ORDER BY id DESC LIMIT 300
        """).fetchall()
    finally:
        con.close()
    content = """
    <div class="card"><h3>آخرین رویدادهای مدیریتی (حداکثر ۳۰۰ مورد)</h3>
    <div class="tablebox"><table><tr><th>کاربر</th><th>نقش</th><th>عملیات</th><th>مسیر</th><th>روش</th><th>IP</th><th>زمان</th></tr>
    {% for r in logs %}<tr><td>{{ r['username'] }}</td><td>{{ r['role'] }}</td><td>{{ r['action'] }}</td>
    <td>{{ r['endpoint'] }}</td><td>{{ r['method'] }}</td><td>{{ r['ip_address'] }}</td><td>{{ r['created_at'] }}</td></tr>
    {% else %}<tr><td colspan="7">رویدادی ثبت نشده است.</td></tr>{% endfor %}
    </table></div></div>""" + back()
    return page("گزارش رویدادهای مدیریتی", content, logs=logs)


@app.route("/manager/backup", methods=["GET", "POST"])
def v22_backup_page():
    if session.get("role") != "مدیر":
        abort(403)
    if request.method == "POST":
        backup_path = backup_database()
        if not backup_path:
            return "پایگاه داده‌ای برای پشتیبان‌گیری پیدا نشد.", 404
        v22_audit("تهیه نسخه پشتیبان", "v22_backup_page")
        return send_file(backup_path, as_attachment=True,
                         download_name=Path(backup_path).name,
                         mimetype="application/octet-stream")
    backup_dir = DATA_DIR / "backups"
    backup_dir.mkdir(exist_ok=True)
    files = sorted(backup_dir.glob("*.db"), key=lambda x: x.stat().st_mtime, reverse=True)
    content = """
    <div class="card"><h3>پشتیبان‌گیری امن</h3>
    <p class="notice">پیش از به‌روزرسانی و همچنین هنگام درخواست، از پایگاه داده نسخه پشتیبان تهیه می‌شود. فایل پشتیبان را در محل امن دیگری نیز نگهداری کنید.</p>
    <form method="post"><button class="green">تهیه و دریافت نسخه پشتیبان</button></form></div>
    <div class="card"><h3>نسخه‌های پشتیبان موجود</h3><ul>{% for f in files %}<li>{{ f.name }} — {{ f.stat().st_size }} بایت</li>{% else %}<li>هنوز نسخه‌ای وجود ندارد.</li>{% endfor %}</ul></div>""" + back()
    return page("پشتیبان‌گیری و بازیابی", content, files=files)


@app.route("/manager/notifications", methods=["GET", "POST"])
def v22_notifications():
    if request.method == "POST":
        title, body = val("title"), val("body")
        audience = val("audience") or "همه"
        if not title or not body:
            return "عنوان و متن اعلان الزامی است.", 400
        con = connect()
        try:
            con.execute("""INSERT INTO school_notifications(title,body,audience,created_by)
                           VALUES(?,?,?,?)""",
                        (title, body, audience, session.get("username", "")))
            con.commit()
        finally:
            con.close()
        return redirect(url_for("v22_notifications"))
    con = connect()
    try:
        notices = con.execute("SELECT * FROM school_notifications ORDER BY id DESC LIMIT 100").fetchall()
    finally:
        con.close()
    content = """
    <div class="card"><h3>ثبت اطلاعیه داخلی</h3><form method="post">
    <label>عنوان</label><input name="title" required maxlength="160">
    <label>متن اطلاعیه</label><textarea name="body" required></textarea>
    <label>مخاطب</label><select name="audience"><option>همه</option><option>دبیران</option><option>دانش‌آموزان</option><option>اولیا</option></select>
    <button>ثبت اطلاعیه</button></form></div>
    <div class="card"><h3>اطلاعیه‌های ثبت‌شده</h3>
    {% for n in notices %}<div class="notice"><b>{{ n['title'] }}</b><p>{{ n['body'] }}</p>
    <small>مخاطب: {{ n['audience'] }} | ثبت‌کننده: {{ n['created_by'] }} | {{ n['created_at'] }}</small></div><br>
    {% else %}اطلاعیه‌ای ثبت نشده است.{% endfor %}</div>""" + back()
    return page("اطلاع‌رسانی داخلی", content, notices=notices)


# افزودن مسیرهای نسخه ۲۲ به منوی داشبورد موجود، بدون تغییر سایر گزینه‌ها.
_original_home = home
@app.route("/v22-menu-fragment")
def v22_menu_fragment():
    abort(404)

# جایگزینی کنترل‌شده تابع داشبورد با همان محتوای اصلی و لینک‌های افزوده
def home():
    con = connect()
    try:
        manager_row = con.execute("SELECT name FROM school_manager WHERE id=1").fetchone()
        tc = con.execute("SELECT COUNT(*) FROM teachers").fetchone()[0]
        sc = con.execute("SELECT COUNT(*) FROM students").fetchone()[0]
        cc = con.execute("SELECT COUNT(*) FROM classes").fetchone()[0]
        counts = {p: con.execute("SELECT COUNT(*) FROM teachers WHERE position=?", (p,)).fetchone()[0] for p in POSITIONS}
        grade_stats = con.execute("SELECT grade,COUNT(*) n FROM students GROUP BY grade ORDER BY grade").fetchall()
    finally:
        con.close()
    content = """
    <div class="card"><h3>خوش آمدید</h3><p>مدیر مدرسه: {{ manager or 'ثبت نشده' }}</p>
    <p>تاریخ امروز: {{ today }}</p><p>سال تحصیلی: ۱۴۰۶-۱۴۰۵</p></div>
    <div class="card"><h3>آمار مدرسه</h3><div class="stats">
    <div class="stat"><div class="number">{{ tc }}</div>کارکنان</div>
    <div class="stat"><div class="number">{{ sc }}</div>دانش‌آموزان</div>
    <div class="stat"><div class="number">{{ cc }}</div>کلاس‌ها</div></div></div>
    <div class="card"><h3>منوی اصلی</h3><div class="menu">
    {% if session.get("role") == "دبیر" %}
      <a class="btn green" href="/teacher/classes">کلاس‌های آنلاین</a>
      <a class="btn" href="/teacher/attendance">حضور و غیاب</a>
      <a class="btn green" href="/teacher/grades">ثبت نمرات ماهانه</a>
      <a class="btn green" href="/exams">مدیریت آزمون آنلاین</a>
    {% elif session.get("role") == "دانش‌آموز" %}
      <a class="btn green" href="/student/exams">آزمون‌های آنلاین من</a>
    {% else %}
      <a class="btn" href="/manager">مدیریت مدیر</a>
      <a class="btn" href="/teachers">مدیریت دبیران</a>
      {% if session.get("role") == "مدیر" %}
        <a class="btn green" href="/manager/teacher-subjects">اختصاص درس و کلاس به دبیران</a>
      {% endif %}
      <a class="btn" href="/students">مدیریت دانش‌آموزان</a>
      <a class="btn" href="/classes">مدیریت کلاس‌ها</a>
      {% if session.get("role") in ["مدیر", "معاون آموزشی"] %}
        <a class="btn green" href="/exams">مدیریت آزمون آنلاین</a>
      {% endif %}
      <a class="btn" href="/report">گزارش کارکنان</a>
      <a class="btn" href="/students/report">گزارش دانش‌آموزان</a>
      <a class="btn green" href="/manager/analytics">تحلیل و پایش تحصیلی</a>
      <a class="btn green" href="/manager/alerts">هشدار افت و غیبت</a>
      <a class="btn" href="/manager/export.xlsx">خروجی Excel</a>
      <a class="btn" href="/manager/export.pdf">خروجی PDF</a>
      <a class="btn" href="/manager/notifications">اطلاعیه‌های داخلی</a>
      <a class="btn green" href="/v23/accounts">اتصال حساب دانش‌آموز و ولی</a>
      <a class="btn" href="/v23/teacher-report">گزارش عملکرد دبیران</a>
      <a class="btn" href="/v23/inspection-report">گزارش رسمی بازرسی</a>
      {% if session.get("role") == "مدیر" %}
        <a class="btn" href="/users">مدیریت کاربران</a>
        <a class="btn" href="/manager/audit">رویدادهای مدیریتی</a>
        <a class="btn" href="/manager/backup">پشتیبان‌گیری</a>
      {% endif %}
    {% endif %}</div></div>
    <div class="card" style="text-align:center">تهیه و تنظیم: محمد زائری تمبکی
    <p>معاونت آموزشی همیار دانش</p></div>"""
    return page("داشبورد مدیریتی نسخه ۴۵", content, manager=manager_row["name"] if manager_row else None,
                tc=tc, sc=sc, cc=cc, counts=counts, positions=POSITIONS,
                grades=grade_stats, today=today_shamsi())

# تابع جدید داشبورد را به endpoint ثبت‌شده Flask متصل می‌کنیم.
app.view_functions["home"] = home

# ================== پایان امکانات افزوده نسخه ۲۲ ==================


@app.errorhandler(500)
def internal_error(error):
    app.logger.error("خطای داخلی سامانه: %s", error)
    return page("خطای داخلی",
        '<div class="card"><p>خطای داخلی رخ داد. سرور را در ترمینال بررسی کنید تا متن دقیق خطا مشخص شود.</p>' + back() + '</div>'), 500


@app.route("/manifest.webmanifest")
def pwa_manifest():
    manifest = {
        "id": "/", "name": "سامانه همیار دانش",
        "short_name": "همیار دانش", "lang": "fa", "dir": "rtl",
        "start_url": "/", "scope": "/", "display": "standalone",
        "background_color": "#eef2f7", "theme_color": "#193f67",
        "description": "سامانه مدیریت آموزشی همیار دانش",
        "icons": [
            {"src": "/app-icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any maskable"},
            {"src": "/app-icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"}
        ]
    }
    from flask import jsonify
    return jsonify(manifest)


@app.route("/app-icon-192.png")
def pwa_icon_192():
    return send_file(BASE_DIR / "static" / "app-icon-192.png", mimetype="image/png")


@app.route("/app-icon-512.png")
def pwa_icon_512():
    return send_file(BASE_DIR / "static" / "app-icon-512.png", mimetype="image/png")


@app.route("/app-icon.svg")
def pwa_icon():
    svg = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512"><rect width="512" height="512" rx="100" fill="#193f67"/><path d="M95 170 256 85l161 85-161 85z" fill="#fff"/><path d="M145 225v105c65 50 157 50 222 0V225l-111 59z" fill="#f2c94c"/><path d="M417 180v135" stroke="#fff" stroke-width="15" stroke-linecap="round"/><circle cx="417" cy="335" r="17" fill="#f2c94c"/></svg>"""
    return Response(svg, mimetype="image/svg+xml")


@app.route("/service-worker.js")
def pwa_service_worker():
    # صفحات ورود، نمرات، کارنامه و اطلاعات دانش‌آموزان هرگز در حافظه آفلاین ذخیره نمی‌شوند.
    worker = """const CACHE_NAME = 'shahid-chamran-shell-v1';
self.addEventListener('install', event => {
  event.waitUntil(caches.open(CACHE_NAME).then(cache => cache.add('/offline')));
  self.skipWaiting();
});
self.addEventListener('activate', event => {
  event.waitUntil(caches.keys().then(keys => Promise.all(keys.filter(k => k !== CACHE_NAME).map(k => caches.delete(k)))));
  self.clients.claim();
});
self.addEventListener('fetch', event => {
  if (event.request.method !== 'GET' || new URL(event.request.url).origin !== self.location.origin) return;
  if (event.request.mode === 'navigate') {
    event.respondWith(fetch(event.request).catch(() => caches.match('/offline')));
  }
});"""
    return Response(worker, mimetype="application/javascript", headers={"Cache-Control": "no-cache"})


@app.route("/offline")
def offline_page():
    return page("عدم اتصال به اینترنت", '<div class="card"><h3>اتصال اینترنت برقرار نیست</h3><p>برای مشاهده اطلاعات و ورود به سامانه، اینترنت را وصل و صفحه را دوباره بارگذاری کنید.</p><a class="btn" href="/">تلاش دوباره</a></div>')



# ==================== امکانات تکمیلی نسخه ۲۳ ====================
# این افزونه ساختار نسخه ۲۲ را حفظ می‌کند و فقط جدول‌های جدید می‌افزاید.
def init_v23_tables():
    con = connect()
    try:
        con.execute("""CREATE TABLE IF NOT EXISTS user_student_links(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL UNIQUE,
            student_id INTEGER NOT NULL,
            relation TEXT NOT NULL DEFAULT 'ولی',
            created_by TEXT DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY(student_id) REFERENCES students(id) ON DELETE CASCADE
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS notification_reads(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            notification_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            read_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(notification_id,user_id),
            FOREIGN KEY(notification_id) REFERENCES school_notifications(id) ON DELETE CASCADE,
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS grade_change_log(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            grade_id INTEGER,
            student_id INTEGER,
            subject TEXT,
            term TEXT,
            old_score REAL,
            new_score REAL,
            changed_by TEXT DEFAULT '',
            changed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS backup_runs(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            file_name TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            size_bytes INTEGER DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'موفق'
        )""")
        con.execute("CREATE INDEX IF NOT EXISTS idx_v23_links_student ON user_student_links(student_id)")
        con.commit()
    finally:
        con.close()

init_v23_tables()


def v23_daily_backup():
    """یک پشتیبان روزانه با نگهداری ۳۰ نسخه اخیر؛ اجرا در اولین درخواست هر روز."""
    backup_dir = DATA_DIR / "backups"
    backup_dir.mkdir(exist_ok=True)
    today_key = datetime.now().strftime("%Y%m%d")
    existing = list(backup_dir.glob(f"school_daily_{today_key}_*.db"))
    if existing:
        return
    try:
        backup_path = backup_database()
        if not backup_path:
            return
        target = backup_dir / f"school_daily_{today_key}_{datetime.now().strftime('%H%M%S')}.db"
        shutil.copy2(backup_path, target)
        try:
            target.chmod(0o600)
        except OSError:
            pass
        con = connect()
        try:
            con.execute("INSERT INTO backup_runs(file_name,size_bytes,status) VALUES(?,?,?)",
                        (target.name, target.stat().st_size, "موفق"))
            con.commit()
        finally:
            con.close()
        daily = sorted(backup_dir.glob("school_daily_*.db"),
                       key=lambda p: p.stat().st_mtime, reverse=True)
        for old in daily[30:]:
            try:
                old.unlink()
            except OSError:
                app.logger.warning("حذف نسخه پشتیبان قدیمی ناموفق بود: %s", old.name)
    except Exception:
        app.logger.exception("تهیه پشتیبان روزانه نسخه ۲۳ ناموفق بود")


@app.before_request
def v23_backup_scheduler():
    if request.endpoint not in {"static", "pwa_manifest", "pwa_icon", "pwa_icon_192", "pwa_icon_512", "pwa_service_worker", "offline_page"}:
        # پشتیبان فقط پس از ایجاد جداول و حداکثر یک بار در روز ساخته می‌شود.
        v23_daily_backup()


@app.route("/v23/accounts", methods=["GET", "POST"])
def v23_accounts():
    if session.get("role") not in {"مدیر", "معاون آموزشی"}:
        abort(403)
    con = connect()
    try:
        if request.method == "POST":
            user_id = normalize_digits(val("user_id"))
            student_id = normalize_digits(val("student_id"))
            relation = val("relation") or "ولی"
            if relation not in {"ولی", "دانش‌آموز"}:
                return "نوع ارتباط معتبر نیست.", 400
            user = con.execute("SELECT id,role FROM users WHERE id=?", (user_id,)).fetchone()
            student = con.execute("SELECT id FROM students WHERE id=?", (student_id,)).fetchone()
            if not user or not student:
                return "حساب کاربری یا دانش‌آموز انتخاب‌شده پیدا نشد.", 404
            expected_role = "ولی" if relation == "ولی" else "دانش‌آموز"
            if user["role"] != expected_role:
                return "نقش حساب کاربری با نوع ارتباط انتخابی یکسان نیست.", 400
            con.execute("""INSERT INTO user_student_links(user_id,student_id,relation,created_by)
                VALUES(?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET
                student_id=excluded.student_id,relation=excluded.relation,created_by=excluded.created_by""",
                (user_id, student_id, relation, session.get("username", "")))
            con.commit()
            return redirect(url_for("v23_accounts"))
        users = con.execute("""SELECT id,username,display_name,role FROM users
            WHERE role IN ('ولی','دانش‌آموز') AND active=1 ORDER BY role,username""").fetchall()
        students = con.execute("SELECT id,name,grade,parent_phone FROM students ORDER BY name").fetchall()
        links = con.execute("""SELECT l.id,u.username,u.role,s.name student_name,s.grade,l.relation
            FROM user_student_links l JOIN users u ON u.id=l.user_id
            JOIN students s ON s.id=l.student_id ORDER BY s.name""").fetchall()
    finally:
        con.close()
    content = """
    <div class="card"><h3>اتصال حساب به پرونده دانش‌آموز</h3>
    <p class="notice">ابتدا از بخش «مدیریت کاربران» یک حساب با نقش «ولی» یا «دانش‌آموز» بسازید؛ سپس آن را از این قسمت به پرونده درست متصل کنید. دسترسی به اطلاعات فقط پس از این اتصال برقرار می‌شود.</p>
    <form method="post">
    <label>حساب کاربری</label><select name="user_id" required>
    {% for u in users %}<option value="{{u['id']}}">{{u['username']}} — {{u['role']}}</option>{% endfor %}
    </select>
    <label>پرونده دانش‌آموز</label><select name="student_id" required>
    {% for s in students %}<option value="{{s['id']}}">{{s['name']}} — {{s['grade']}}</option>{% endfor %}
    </select>
    <label>نوع دسترسی</label><select name="relation"><option value="ولی">ولی / سرپرست</option><option value="دانش‌آموز">خود دانش‌آموز</option></select>
    <button class="green">ذخیره اتصال</button></form></div>
    <div class="card"><h3>اتصال‌های ثبت‌شده</h3><div class="tablebox"><table>
    <tr><th>حساب</th><th>نقش</th><th>دانش‌آموز</th><th>پایه</th><th>نوع ارتباط</th></tr>
    {% for l in links %}<tr><td>{{l['username']}}</td><td>{{l['role']}}</td>
    <td>{{l['student_name']}}</td><td>{{l['grade']}}</td><td>{{l['relation']}}</td></tr>
    {% else %}<tr><td colspan="5">هنوز اتصالی ثبت نشده است.</td></tr>{% endfor %}
    </table></div></div>""" + back("/")
    return page("مدیریت اتصال حساب اولیا و دانش‌آموزان", content, users=users, students=students, links=links)


@app.route("/v23/portal")
def v23_portal():
    role = session.get("role")
    if role not in {"ولی", "دانش‌آموز"}:
        abort(403)
    con = connect()
    try:
        link = con.execute("""SELECT s.* FROM user_student_links l
            JOIN students s ON s.id=l.student_id WHERE l.user_id=?""",
            (session.get("user_id"),)).fetchone()
        if not link:
            return page("پنل دانش‌آموز و اولیا",
                '<div class="card"><p class="notice">حساب شما هنوز به پرونده دانش‌آموز متصل نشده است. برای فعال‌سازی، با مدیر مدرسه تماس بگیرید.</p></div>' + back("/"))
        grades = con.execute("""SELECT subject,term,AVG(score) score,COUNT(*) count
            FROM student_grades WHERE student_id=? GROUP BY subject,term
            ORDER BY term,subject""", (link["id"],)).fetchall()
        attendance = con.execute("""SELECT a.attendance_date,a.status,a.note,c.subject,c.grade
            FROM attendance a JOIN classes c ON c.id=a.class_id
            WHERE a.student_id=? ORDER BY a.attendance_date DESC LIMIT 100""",
            (link["id"],)).fetchall()
        notices = con.execute("""SELECT n.*,r.read_at FROM school_notifications n
            LEFT JOIN notification_reads r ON r.notification_id=n.id AND r.user_id=?
            WHERE n.audience IN ('همه',?) ORDER BY n.id DESC LIMIT 50""",
            (session.get("user_id"), "اولیا" if role == "ولی" else "دانش‌آموزان")).fetchall()
        unread_ids = [n["id"] for n in notices if not n["read_at"]]
        for notice_id in unread_ids:
            con.execute("INSERT OR IGNORE INTO notification_reads(notification_id,user_id) VALUES(?,?)",
                        (notice_id, session.get("user_id")))
        con.commit()
    finally:
        con.close()
    content = """
    {% if session.get("role") == "دانش‌آموز" %}
    <div class="card">
      <a class="btn green" href="/student/online-classes">کلاس‌های آنلاین من</a>
      <a class="btn" href="/course-selection">انتخاب دروس</a>
      <a class="btn" href="/student/exams">آزمون‌های آنلاین من</a>
    </div>
    {% endif %}
    <div class="card"><h3>پرونده آموزشی: {{student['name']}}</h3>
    <p>پایه: {{student['grade'] or '—'}} | نام پدر/سرپرست: {{student['father_name'] or '—'}}</p></div>
    <div class="card"><h3>نمرات ماهانه</h3><div class="tablebox"><table>
    <tr><th>درس</th><th>ماه</th><th>میانگین نمره</th><th>تعداد ثبت</th></tr>
    {% for g in grades %}<tr><td>{{g['subject']}}</td><td>{{g['term']}}</td>
    <td>{{'%.2f'|format(g['score'] or 0)}}</td><td>{{g['count']}}</td></tr>
    {% else %}<tr><td colspan="4">هنوز نمره‌ای ثبت نشده است.</td></tr>{% endfor %}
    </table></div></div>
    <div class="card"><h3>حضور و غیاب اخیر</h3><div class="tablebox"><table>
    <tr><th>تاریخ</th><th>درس</th><th>وضعیت</th><th>توضیحات</th></tr>
    {% for a in attendance %}<tr><td>{{to_shamsi(a['attendance_date'])}}</td>
    <td>{{a['subject'] or '—'}}</td><td>{{a['status']}}</td><td>{{a['note'] or '—'}}</td></tr>
    {% else %}<tr><td colspan="4">رکوردی ثبت نشده است.</td></tr>{% endfor %}
    </table></div></div>
    <div class="card"><h3>اطلاعیه‌های مدرسه</h3>
    {% for n in notices %}<div class="notice"><b>{{n['title']}}</b><p>{{n['body']}}</p>
    <small>{{n['created_at']}} {% if n['read_at'] %} | خوانده‌شده{% endif %}</small></div><br>
    {% else %}اطلاعیه‌ای وجود ندارد.{% endfor %}</div>
    {% if session.get("role") == "دانش‌آموز" %}
    <div class="card"><h3>آزمون‌های آنلاین</h3>
    <p>برای مشاهده آزمون‌های منتشرشده پایه خود و ثبت پاسخ‌نامه وارد بخش آزمون شوید.</p>
    <a class="btn green" href="/student/exams">ورود به آزمون‌های آنلاین من</a></div>
    {% endif %}""" + back("/")
    return page("پنل دانش‌آموز و اولیا", content, student=link, grades=grades,
                attendance=attendance, notices=notices, to_shamsi=to_shamsi)


@app.route("/v23/teacher-report")
def v23_teacher_report():
    if session.get("role") not in {"مدیر", "معاون آموزشی", "معاون اجرایی"}:
        abort(403)
    con = connect()
    try:
        rows = con.execute("""SELECT c.teacher,c.subject,c.grade,
            COUNT(DISTINCT a.student_id) attendance_students,
            SUM(CASE WHEN a.status='غایب' THEN 1 ELSE 0 END) absences,
            COUNT(DISTINCT sg.id) grade_entries,AVG(sg.score) average_score
            FROM classes c
            LEFT JOIN attendance a ON a.class_id=c.id
            LEFT JOIN students s ON s.id=a.student_id
            LEFT JOIN student_grades sg ON sg.student_id=s.id AND sg.subject=c.subject
            GROUP BY c.teacher,c.subject,c.grade ORDER BY c.teacher,c.grade,c.subject""").fetchall()
    finally:
        con.close()
    content = """
    <div class="card"><h3>گزارش تجمیعی عملکرد آموزشی دبیران</h3>
    <p class="notice">این گزارش بر اساس داده‌های ثبت‌شده در سامانه محاسبه می‌شود و جایگزین ارزیابی حضوری یا ارزشیابی رسمی نیست.</p>
    <div class="tablebox"><table><tr><th>دبیر</th><th>درس</th><th>کلاس</th><th>تعداد دانش‌آموزان دارای حضورغیاب</th><th>غیبت ثبت‌شده</th><th>تعداد نمره‌ها</th><th>میانگین نمرات</th></tr>
    {% for r in rows %}<tr><td>{{r['teacher'] or '—'}}</td><td>{{r['subject'] or '—'}}</td><td>{{r['grade'] or '—'}}</td>
    <td>{{r['attendance_students'] or 0}}</td><td>{{r['absences'] or 0}}</td><td>{{r['grade_entries'] or 0}}</td>
    <td>{{'%.2f'|format(r['average_score'] or 0)}}</td></tr>
    {% else %}<tr><td colspan="7">داده کافی برای گزارش وجود ندارد.</td></tr>{% endfor %}</table></div></div>""" + back("/")
    return page("گزارش عملکرد دبیران", content, rows=rows)


@app.route("/v23/inspection-report")
def v23_inspection_report():
    if session.get("role") not in {"مدیر", "معاون آموزشی"}:
        abort(403)
    con = connect()
    try:
        counts = {
            "students": con.execute("SELECT COUNT(*) FROM students").fetchone()[0],
            "teachers": con.execute("SELECT COUNT(*) FROM teachers").fetchone()[0],
            "classes": con.execute("SELECT COUNT(*) FROM classes").fetchone()[0],
            "grades": con.execute("SELECT COUNT(*) FROM student_grades").fetchone()[0],
            "attendance": con.execute("SELECT COUNT(*) FROM attendance").fetchone()[0],
            "staff_attendance": con.execute("SELECT COUNT(*) FROM staff_attendance").fetchone()[0],
            "notifications": con.execute("SELECT COUNT(*) FROM school_notifications").fetchone()[0],
        }
        low = con.execute("""SELECT s.name,s.grade,AVG(g.score) avg_score
            FROM students s JOIN student_grades g ON g.student_id=s.id
            GROUP BY s.id HAVING AVG(g.score)<10 ORDER BY avg_score""").fetchall()
        absences = con.execute("""SELECT s.name,s.grade,COUNT(*) n FROM attendance a
            JOIN students s ON s.id=a.student_id WHERE a.status='غایب'
            GROUP BY s.id ORDER BY n DESC LIMIT 20""").fetchall()
    finally:
        con.close()
    content = """
    <div class="card"><h3>گزارش اجمالی آمادگی بازدید و بازرسی</h3>
    <p>مدرسه: همیار دانش</p><p>سال تحصیلی: ۱۴۰۶-۱۴۰۵</p>
    <p>تاریخ تهیه: {{today}}</p><div class="stats">
    <div class="stat"><div class="number">{{counts.students}}</div>دانش‌آموز</div>
    <div class="stat"><div class="number">{{counts.teachers}}</div>کارکنان ثبت‌شده</div>
    <div class="stat"><div class="number">{{counts.classes}}</div>کلاس</div>
    <div class="stat"><div class="number">{{counts.grades}}</div>رکورد نمره</div>
    <div class="stat"><div class="number">{{counts.attendance}}</div>رکورد حضورغیاب</div>
    <div class="stat"><div class="number">{{counts.staff_attendance}}</div>رکورد حضور کارکنان</div>
    <div class="stat"><div class="number">{{counts.notifications}}</div>اطلاعیه</div></div></div>
    <div class="card"><h3>دانش‌آموزان با میانگین کمتر از ۱۰</h3><div class="tablebox"><table>
    <tr><th>نام</th><th>پایه</th><th>میانگین</th></tr>
    {% for r in low %}<tr><td>{{r['name']}}</td><td>{{r['grade']}}</td><td>{{'%.2f'|format(r['avg_score'])}}</td></tr>
    {% else %}<tr><td colspan="3">موردی ثبت نشده است.</td></tr>{% endfor %}</table></div></div>
    <div class="card"><h3>بیشترین غیبت‌های ثبت‌شده</h3><div class="tablebox"><table>
    <tr><th>نام</th><th>پایه</th><th>تعداد غیبت</th></tr>
    {% for r in absences %}<tr><td>{{r['name']}}</td><td>{{r['grade']}}</td><td>{{r['n']}}</td></tr>
    {% else %}<tr><td colspan="3">موردی ثبت نشده است.</td></tr>{% endfor %}</table></div>
    <p>این گزارش خودکار و آماری است؛ مدارک فیزیکی و مستندات رسمی باید جداگانه بررسی و ضمیمه شوند.</p>
    <button onclick="window.print()">چاپ گزارش</button></div>""" + back("/")
    return page("گزارش بازرسی آموزشی", content, counts=counts, low=low,
                absences=absences, today=today_shamsi())


@app.route("/v23/grade-history")
def v23_grade_history():
    if session.get("role") not in {"مدیر", "معاون آموزشی"}:
        abort(403)
    con = connect()
    try:
        rows = con.execute("SELECT * FROM grade_change_log ORDER BY id DESC LIMIT 300").fetchall()
    finally:
        con.close()
    content = """
    <div class="card"><h3>سوابق اصلاح نمرات</h3><div class="tablebox"><table>
    <tr><th>دانش‌آموز</th><th>درس</th><th>ماه</th><th>نمره قبلی</th><th>نمره جدید</th><th>ثبت‌کننده</th><th>زمان</th></tr>
    {% for r in rows %}<tr><td>{{r['student_id']}}</td><td>{{r['subject']}}</td><td>{{r['term']}}</td>
    <td>{{r['old_score']}}</td><td>{{r['new_score']}}</td><td>{{r['changed_by']}}</td><td>{{r['changed_at']}}</td></tr>
    {% else %}<tr><td colspan="7">سابقه‌ای ثبت نشده است.</td></tr>{% endfor %}</table></div></div>""" + back("/")
    return page("تاریخچه اصلاح نمرات", content, rows=rows)


# منوی حساب‌های دانش‌آموز و ولی به داشبورد اختصاصی افزوده می‌شود.
_original_v23_home = app.view_functions["home"]
def v23_home():
    if session.get("role") in {"ولی", "دانش‌آموز"}:
        return page(
            "داشبورد دانش‌آموز و اولیا",
            '<div class="card"><h3>پنل اختصاصی</h3>'
            '<p>از این بخش می‌توانید نمرات ماهانه، وضعیت حضور و غیاب و اطلاعیه‌های مدرسه را مشاهده کنید.</p>'
            '<a class="btn green" href="/v23/portal">ورود به پنل آموزشی</a></div>'
            + back("/")
        )
    return _original_v23_home()
app.view_functions["home"] = v23_home

# ================== پایان امکانات نسخه ۲۳ ==================


# ====================== تخصیص درس به دبیر توسط مدیر ======================
@app.route("/manager/teacher-subjects")
def teacher_subject_assignments():
    """صفحه مستقل مدیر برای تعریف درس و کلاس هر دبیر."""
    selected_teacher_id = request.args.get("teacher_id", "").strip()
    if not selected_teacher_id.isdigit():
        selected_teacher_id = ""
    con = connect()
    try:
        con.execute("""CREATE TABLE IF NOT EXISTS teacher_subject_assignments(
            id INTEGER PRIMARY KEY AUTOINCREMENT, teacher_id INTEGER NOT NULL,
            grade TEXT NOT NULL, subject TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(teacher_id,grade,subject),
            FOREIGN KEY(teacher_id) REFERENCES teachers(id) ON DELETE CASCADE)""")
        assignment_teachers = con.execute(
            "SELECT id,name FROM teachers WHERE position='دبیر' ORDER BY name"
        ).fetchall()
        assignments = con.execute("""SELECT a.id,a.teacher_id,t.name,a.grade,a.subject
            FROM teacher_subject_assignments a JOIN teachers t ON t.id=a.teacher_id
            ORDER BY t.name,a.grade,a.subject""").fetchall()
    finally:
        con.close()
    content = """
    <div class="card"><h3>تخصیص درس و کلاس به دبیر</h3>
      <p class="notice">این بخش فقط در اختیار مدیر است. دبیران امکان انتخاب، افزودن یا تغییر درس‌های خود را ندارند؛ مدیر باید تمام تخصیص‌ها را ثبت کند.</p>
      {% if not assignment_teachers %}<p class="notice">هنوز دبیر ثبت نشده است. ابتدا در بخش مدیریت دبیران، نیرویی با سمت «دبیر» ثبت کنید.</p>{% endif %}
      {% if request.args.get('assign_saved') == '1' %}<p class="notice">تخصیص با موفقیت ثبت شد.</p>{% endif %}
      <form method="post" action="/manager/teacher-subjects/add">
        <label>نام دبیر</label><select name="teacher_id" required>
          <option value="">انتخاب دبیر</option>
          {% for t in assignment_teachers %}<option value="{{t['id']}}" {% if selected_teacher_id and selected_teacher_id|int == t['id'] %}selected{% endif %}>{{t['name']}}</option>{% endfor %}
        </select>
        <label>پایه و رشته / کلاس</label><select name="grade" id="assign-grade" required>
          {% for g in grades %}<option value="{{g}}">{{g}}</option>{% endfor %}
        </select>
        <label>درس</label><select name="subject" id="assign-subject" required>
          {% for subject in subjects[grades[0]] %}<option value="{{subject}}">{{subject}}</option>{% endfor %}
        </select>
        <button class="green">ثبت تخصیص برای دبیر</button>
      </form>
    </div>
    <div class="card"><h3>فهرست تخصیص‌های ثبت‌شده</h3><div class="tablebox"><table>
      <tr><th>دبیر</th><th>پایه و کلاس</th><th>درس</th><th>عملیات</th></tr>
      {% for a in assignments %}<tr><td>{{a['name']}}</td><td>{{a['grade']}}</td><td>{{a['subject']}}</td><td>
        <form method="post" action="/manager/teacher-subjects/delete/{{a['id']}}" onsubmit="return confirm('این تخصیص حذف شود؟')">
          <input type="hidden" name="teacher_id" value="{{a['teacher_id']}}"><button class="danger">حذف</button>
        </form></td></tr>
      {% else %}<tr><td colspan="4">هنوز تخصیصی ثبت نشده است.</td></tr>{% endfor %}
    </table></div></div>
    <script>
      const subjectMap = {{ subjects|tojson }};
      const gradeSelect=document.getElementById('assign-grade');
      const subjectSelect=document.getElementById('assign-subject');
      gradeSelect.addEventListener('change',()=>{subjectSelect.innerHTML='';(subjectMap[gradeSelect.value]||[]).forEach(s=>{const o=document.createElement('option');o.value=s;o.textContent=s;subjectSelect.appendChild(o);});});
    </script>
    <p><a class="btn" href="/teachers">بازگشت به مدیریت دبیران</a> <a class="btn" href="/">بازگشت به داشبورد مدیر</a></p>
    """
    return page("تخصیص درس و کلاس به دبیران", content,
                assignment_teachers=assignment_teachers, assignments=assignments,
                grades=list(SUBJECTS_BY_GRADE.keys()), subjects=SUBJECTS_BY_GRADE,
                selected_teacher_id=selected_teacher_id)


@app.route("/manager/teacher-subjects/add", methods=["POST"])
def save_teacher_subject_assignment():
    teacher_id=val("teacher_id"); grade=val("grade"); subject=val("subject")
    if not teacher_id.isdigit() or grade not in SUBJECTS_BY_GRADE or subject not in SUBJECTS_BY_GRADE[grade]:
        return "اطلاعات دبیر، پایه یا درس معتبر نیست.", 400
    con=connect()
    try:
        exists=con.execute("SELECT id FROM teachers WHERE id=? AND position='دبیر'",(int(teacher_id),)).fetchone()
        if not exists: return "پرونده دبیر پیدا نشد.",404
        con.execute("""CREATE TABLE IF NOT EXISTS teacher_subject_assignments(
            id INTEGER PRIMARY KEY AUTOINCREMENT, teacher_id INTEGER NOT NULL, grade TEXT NOT NULL, subject TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, UNIQUE(teacher_id,grade,subject),
            FOREIGN KEY(teacher_id) REFERENCES teachers(id) ON DELETE CASCADE)""")
        con.execute("INSERT OR IGNORE INTO teacher_subject_assignments(teacher_id,grade,subject) VALUES(?,?,?)",(int(teacher_id),grade,subject))
        con.commit()
    finally: con.close()
    return redirect(url_for("teacher_subject_assignments", teacher_id=teacher_id, assign_saved=1))

@app.route("/manager/teacher-subjects/delete/<int:id>", methods=["POST"])
def delete_teacher_subject_assignment(id):
    con=connect()
    teacher_id = request.form.get("teacher_id", "").strip()
    try:
        con.execute("DELETE FROM teacher_subject_assignments WHERE id=?",(id,)); con.commit()
    finally: con.close()
    return redirect(url_for("teacher_subject_assignments", teacher_id=teacher_id if teacher_id.isdigit() else ""))

# ==================== پایان تخصیص درس به دبیر ====================

# ====================== انتخاب دروس دانش‌آموز و دبیر ======================
@app.route("/course-selection", methods=["GET", "POST"])
def course_selection():
    role = (session.get("role") or "").strip()
    if role != "دانش‌آموز":
        abort(403)

    con = connect()
    try:
        con.execute("""CREATE TABLE IF NOT EXISTS user_subject_selections(
            user_id INTEGER NOT NULL,
            grade TEXT NOT NULL,
            subject TEXT NOT NULL,
            selected_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY(user_id, grade, subject),
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        )""")
        student_grade = None
        if role == "دانش‌آموز":
            linked = con.execute("""SELECT s.grade FROM user_student_links l
                JOIN students s ON s.id=l.student_id WHERE l.user_id=? LIMIT 1""",
                (session.get("user_id"),)).fetchone()
            if not linked:
                return page("انتخاب دروس",
                    '<div class="card notice">حساب دانش‌آموز هنوز به پرونده تحصیلی متصل نشده است. ابتدا مدیر مدرسه باید حساب را به پرونده دانش‌آموز متصل کند.</div>' + back("/"))
            student_grade = linked["grade"]
            if student_grade not in SUBJECTS_BY_GRADE:
                return page("انتخاب دروس",
                    '<div class="card notice">برای پایه شما هنوز فهرست دروس تعریف نشده است.</div>' + back("/"))

        requested_grade = request.values.get("grade", "").strip()
        grade = student_grade
        allowed_subjects = SUBJECTS_BY_GRADE.get(grade, [])

        if request.method == "POST":
            chosen = request.form.getlist("subjects")
            chosen = list(dict.fromkeys(s for s in chosen if s in allowed_subjects))
            con.execute(
                "DELETE FROM user_subject_selections WHERE user_id=? AND grade=?",
                (session.get("user_id"), grade)
            )
            for subject in chosen:
                con.execute("""INSERT OR IGNORE INTO user_subject_selections
                    (user_id,grade,subject) VALUES(?,?,?)""",
                    (session.get("user_id"), grade, subject)
                )
            con.commit()
            saved_message = "انتخاب درس‌ها با موفقیت ذخیره شد."
        else:
            saved_message = ""

        selected_rows = con.execute(
            "SELECT subject FROM user_subject_selections WHERE user_id=? AND grade=?",
            (session.get("user_id"), grade)
        ).fetchall()
        selected = {r["subject"] for r in selected_rows}
    finally:
        con.close()

    grade_options = [student_grade]
    content = """
    <div class="card">
      <h3>انتخاب دروس</h3>
      <p>نقش کاربری: {{ role }} | درس‌های موردنظر را انتخاب و ذخیره کنید.</p>
      {% if saved_message %}<p class="notice">{{ saved_message }}</p>{% endif %}
      {% if role == "دبیر" %}
      <form method="get">
        <label>پایه و رشته</label>
        <select name="grade" onchange="this.form.submit()">
          {% for g in grade_options %}<option value="{{g}}" {% if g==grade %}selected{% endif %}>{{g}}</option>{% endfor %}
        </select>
      </form>
      {% else %}
      <p><b>پایه شما:</b> {{ grade }}</p>
      {% endif %}
      <form method="post">
        <input type="hidden" name="grade" value="{{grade}}">
        <div class="card">
          <label><input type="checkbox" id="select-all" style="width:auto" onclick="document.querySelectorAll('.subject-check').forEach(x=>x.checked=this.checked)"> انتخاب همه دروس این پایه</label>
          <div class="stats" style="grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:8px">
          {% for subject in subjects %}
            <label style="display:flex;align-items:center;gap:8px;border:1px solid #d5dee8;border-radius:8px;padding:9px;font-weight:normal">
              <input class="subject-check" type="checkbox" name="subjects" value="{{subject}}" {% if subject in selected %}checked{% endif %} style="width:auto;margin:0">
              {{subject}}
            </label>
          {% endfor %}
          </div>
        </div>
        <button class="green" type="submit">ذخیره درس‌های انتخاب‌شده</button>
      </form>
      <p class="notice">انتخاب‌ها برای حساب کاربری شما ذخیره می‌شود و در مراجعه بعدی باقی می‌ماند.</p>
    </div>
    """ + back("/")
    return page("انتخاب دروس", content, role=role, grade=grade,
                grade_options=grade_options, subjects=allowed_subjects,
                selected=selected, saved_message=saved_message)

# ==================== پایان انتخاب دروس دانش‌آموز و دبیر ====================

# ====================== افزونه آزمون آنلاین نسخه وب ======================
# ساختار افزایشی؛ هیچ جدول یا رکورد قبلی مدرسه تغییر/حذف نمی‌شود.
def init_online_exam_tables():
    con = connect()
    try:
        con.execute("""CREATE TABLE IF NOT EXISTS online_exams(
            id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, subject TEXT NOT NULL,
            grade TEXT NOT NULL, class_id INTEGER, teacher_user_id INTEGER NOT NULL,
            description TEXT DEFAULT '', duration_minutes INTEGER NOT NULL DEFAULT 60,
            status TEXT NOT NULL DEFAULT 'پیش‌نویس', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            published_at TEXT DEFAULT '', FOREIGN KEY(class_id) REFERENCES classes(id) ON DELETE SET NULL,
            FOREIGN KEY(teacher_user_id) REFERENCES users(id) ON DELETE RESTRICT)""")
        con.execute("""CREATE TABLE IF NOT EXISTS online_exam_questions(
            id INTEGER PRIMARY KEY AUTOINCREMENT, exam_id INTEGER NOT NULL,
            question_type TEXT NOT NULL CHECK(question_type IN ('mcq','essay')),
            prompt TEXT NOT NULL, option_a TEXT DEFAULT '', option_b TEXT DEFAULT '',
            option_c TEXT DEFAULT '', option_d TEXT DEFAULT '', correct_option TEXT DEFAULT '',
            points REAL NOT NULL DEFAULT 1 CHECK(points>0 AND points<=20), sort_order INTEGER DEFAULT 0,
            FOREIGN KEY(exam_id) REFERENCES online_exams(id) ON DELETE CASCADE)""")
        con.execute("""CREATE TABLE IF NOT EXISTS online_exam_attempts(
            id INTEGER PRIMARY KEY AUTOINCREMENT, exam_id INTEGER NOT NULL, user_id INTEGER NOT NULL,
            student_id INTEGER NOT NULL, started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            submitted_at TEXT DEFAULT '', auto_score REAL DEFAULT 0, essay_score REAL DEFAULT 0,
            final_score REAL DEFAULT 0, status TEXT NOT NULL DEFAULT 'در حال پاسخ‌گویی',
            UNIQUE(exam_id,user_id), FOREIGN KEY(exam_id) REFERENCES online_exams(id) ON DELETE CASCADE,
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY(student_id) REFERENCES students(id) ON DELETE CASCADE)""")
        con.execute("""CREATE TABLE IF NOT EXISTS online_exam_answers(
            id INTEGER PRIMARY KEY AUTOINCREMENT, attempt_id INTEGER NOT NULL, question_id INTEGER NOT NULL,
            answer_text TEXT DEFAULT '', is_correct INTEGER, awarded_points REAL DEFAULT 0,
            teacher_feedback TEXT DEFAULT '', graded_by INTEGER, graded_at TEXT DEFAULT '',
            UNIQUE(attempt_id,question_id), FOREIGN KEY(attempt_id) REFERENCES online_exam_attempts(id) ON DELETE CASCADE,
            FOREIGN KEY(question_id) REFERENCES online_exam_questions(id) ON DELETE CASCADE,
            FOREIGN KEY(graded_by) REFERENCES users(id) ON DELETE SET NULL)""")
        con.execute("CREATE INDEX IF NOT EXISTS idx_online_exams_status_grade ON online_exams(status,grade)")
        con.commit()
    finally: con.close()

init_online_exam_tables()


def _exam_teacher_name(con):
    r=con.execute("SELECT display_name FROM users WHERE id=? AND active=1",(session.get('user_id'),)).fetchone()
    return (r['display_name'] or '') if r else ''

def _exam_manage_allowed(con, exam):
    if session.get('role') in {'مدیر','معاون آموزشی'}: return True
    if session.get('role')!='دبیر' or not exam or exam['teacher_user_id']!=session.get('user_id'): return False
    return True

def _exam_student(con):
    return con.execute("SELECT s.id,s.name,s.grade FROM user_student_links l JOIN students s ON s.id=l.student_id WHERE l.user_id=? LIMIT 1",(session.get('user_id'),)).fetchone()

def _exam_back(url='/'): return '<a class="btn gray" href="'+url+'">بازگشت</a>'

@app.route('/exams')
def exam_list():
    if session.get('role') not in {'مدیر','معاون آموزشی','دبیر'}: abort(403)
    con=connect()
    try:
        if session['role']=='دبیر':
            exams=con.execute("SELECT e.*,(SELECT COUNT(*) FROM online_exam_questions q WHERE q.exam_id=e.id) nq FROM online_exams e WHERE teacher_user_id=? ORDER BY id DESC",(session['user_id'],)).fetchall()
        else:
            exams=con.execute("SELECT e.*,(SELECT COUNT(*) FROM online_exam_questions q WHERE q.exam_id=e.id) nq FROM online_exams e ORDER BY id DESC").fetchall()
    finally: con.close()
    content="""<div class="card"><p>بانک سؤال فعلاً در این نسخه وجود ندارد؛ سؤال‌ها مستقیماً برای هر آزمون تعریف می‌شوند.</p><a class="btn green" href="/exams/new">ایجاد آزمون</a></div><div class="card"><div class="tablebox"><table><tr><th>عنوان</th><th>درس</th><th>پایه</th><th>سؤال</th><th>وضعیت</th><th>عملیات</th></tr>{% for e in exams %}<tr><td>{{e['title']}}</td><td>{{e['subject']}}</td><td>{{e['grade']}}</td><td>{{e['nq']}}</td><td>{{e['status']}}</td><td><a class="btn" href="/exams/{{e['id']}}">مدیریت</a> <a class="btn gray" href="/exams/{{e['id']}}/pdf">PDF</a></td></tr>{% else %}<tr><td colspan="6">آزمونی ثبت نشده است.</td></tr>{% endfor %}</table></div></div>"""+_exam_back()
    return page('آزمون آنلاین',content,exams=exams)

@app.route('/exams/new',methods=['GET','POST'])
def exam_new():
    role=(session.get('role') or '').strip()
    if role not in {'مدیر','معاون آموزشی','دبیر'}: abort(403)
    con=connect()
    try:
        # Ensure the assignment table exists on older school databases too.
        con.execute("""CREATE TABLE IF NOT EXISTS teacher_subject_assignments(
            id INTEGER PRIMARY KEY AUTOINCREMENT, teacher_id INTEGER NOT NULL,
            grade TEXT NOT NULL, subject TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(teacher_id,grade,subject),
            FOREIGN KEY(teacher_id) REFERENCES teachers(id) ON DELETE CASCADE)""")
        pairs=set()
        teacher=None
        if role=='دبیر':
            # First use the canonical account-to-personnel resolver.
            try:
                teacher=resolve_teacher_for_user(con,session.get('user_id'))
            except Exception:
                teacher=None
            teacher_ids=[]
            if teacher:
                teacher_ids.append(int(teacher['id']))
            # Compatibility: older teacher accounts may have a missing teacher_id.
            user=con.execute("SELECT username,display_name,teacher_id FROM users WHERE id=? AND active=1",
                             (session.get('user_id'),)).fetchone()
            if user:
                if user['teacher_id']:
                    teacher_ids.append(int(user['teacher_id']))
                uname=normalize_digits(user['username'] or '').strip()
                dname=(user['display_name'] or '').strip()
                candidates=[]
                for t in con.execute("SELECT id,name,personnel_no,national_code FROM teachers WHERE position='دبیر' OR position IS NULL OR TRIM(position)='' ").fetchall():
                    codes={normalize_digits(t['personnel_no'] or '').strip(),normalize_digits(t['national_code'] or '').strip()}
                    if (uname and uname in codes) or (dname and dname==str(t['name'] or '').strip()):
                        candidates.append(t)
                if len(candidates)==1:
                    teacher_ids.append(int(candidates[0]['id']))
                    teacher=candidates[0]
            teacher_ids=sorted(set(teacher_ids))
            for tid in teacher_ids:
                rows=con.execute("SELECT grade,subject FROM teacher_subject_assignments WHERE teacher_id=?",(tid,)).fetchall()
                for r in rows:
                    g=str(r['grade'] or '').strip(); sub=str(r['subject'] or '').strip()
                    if g and sub: pairs.add((g,sub))
            # Legacy class records are also supported.
            teacher_names=[]
            if teacher and teacher['name']:
                teacher_names.append(str(teacher['name']).strip())
            if user and user['display_name']:
                teacher_names.append(str(user['display_name']).strip())
            for nm in sorted(set(x for x in teacher_names if x)):
                rows=con.execute("SELECT DISTINCT grade,subject FROM classes WHERE TRIM(COALESCE(teacher,''))=?",(nm,)).fetchall()
                for r in rows:
                    g=str(r['grade'] or '').strip(); sub=str(r['subject'] or '').strip()
                    if g and sub: pairs.add((g,sub))
        else:
            # Managers see the full subject catalogue as well as actual assignments
            # and legacy class records. This prevents a blank selector when the
            # school has configured subjects but has not migrated older rows.
            for grade, subs in SUBJECTS_BY_GRADE.items():
                for sub in subs:
                    if str(grade).strip() and str(sub).strip(): pairs.add((str(grade).strip(),str(sub).strip()))
            for table_query in (
                "SELECT DISTINCT grade,subject FROM teacher_subject_assignments",
                "SELECT DISTINCT grade,subject FROM classes"):
                for r in con.execute(table_query).fetchall():
                    g=str(r['grade'] or '').strip(); sub=str(r['subject'] or '').strip()
                    if g and sub: pairs.add((g,sub))
        pairs=sorted(pairs,key=lambda x:(x[0],x[1]))
        subjects=sorted({sub for _,sub in pairs})
        grades_by_subject={sub:sorted({g for g,su in pairs if su==sub}) for sub in subjects}
        if request.method=='POST':
            title=val('title')[:160]
            subject=val('subject')[:100]
            grade=val('grade')[:100]
            desc=val('description')[:2000]
            raw=normalize_digits(val('duration_minutes'))
            try: duration=int(raw)
            except (TypeError,ValueError): duration=0
            if not title or (grade,subject) not in pairs or not 1<=duration<=300:
                return 'عنوان، درس، پایه یا مدت آزمون معتبر نیست. درس و پایه را از فهرست انتخاب کنید.',400
            cur=con.execute(
                "INSERT INTO online_exams(title,subject,grade,class_id,teacher_user_id,description,duration_minutes) VALUES(?,?,?,?,?,?,?)",
                (title,subject,grade,None,session['user_id'],desc,duration))
            con.commit()
            return redirect(url_for('exam_detail',exam_id=cur.lastrowid))
    finally:
        con.close()
    content="""<div class="card"><form method="post">
      <label>عنوان آزمون</label><input name="title" required>
      {% if pairs %}
      <label>درس</label><select name="subject" id="exam-subject" required>
        <option value="">انتخاب درس</option>
        {% for subject in subjects %}<option value="{{subject}}">{{subject}}</option>{% endfor %}
      </select>
      <label>پایه / کلاس</label><select name="grade" id="exam-grade" required><option value="">ابتدا درس را انتخاب کنید</option></select>
      <p class="notice">فهرست درس‌ها از تخصیص‌های ثبت‌شده، کلاس‌های موجود و فهرست دروس مدرسه بارگذاری شده است.</p>
      {% else %}
      <p class="notice">برای حساب دبیر، تخصیص درس و پایه پیدا نشد. در پنل مدیر، بخش «تخصیص درس به دبیر» را بررسی کنید.</p>
      {% endif %}
      <label>مدت آزمون (دقیقه)</label><input type="number" name="duration_minutes" min="1" max="300" value="60" required>
      <label>دستورالعمل</label><textarea name="description"></textarea>
      <button class="green" {% if not pairs %}disabled{% endif %}>ایجاد آزمون</button>
    </form></div>
    {% if pairs %}<script>
      (function(){
        const gradeMap={{grades_by_subject|tojson}};
        const subjectSelect=document.getElementById('exam-subject');
        const gradeSelect=document.getElementById('exam-grade');
        function refreshExamGrades(){
          gradeSelect.innerHTML='';
          const first=document.createElement('option');first.value='';first.textContent='انتخاب پایه / کلاس';gradeSelect.appendChild(first);
          (gradeMap[subjectSelect.value]||[]).forEach(function(g){
            const o=document.createElement('option');o.value=g;o.textContent=g;gradeSelect.appendChild(o);
          });
        }
        subjectSelect.addEventListener('change',refreshExamGrades);
        refreshExamGrades();
      })();
    </script>{% endif %}"""+_exam_back('/exams')
    return page('ایجاد آزمون',content,subjects=subjects,grades_by_subject=grades_by_subject,pairs=pairs)

@app.route('/exams/<int:exam_id>')
def exam_detail(exam_id):
    con=connect()
    try:
        exam=con.execute("SELECT * FROM online_exams WHERE id=?",(exam_id,)).fetchone()
        if not exam or not _exam_manage_allowed(con,exam): abort(403)
        qs=con.execute("SELECT * FROM online_exam_questions WHERE exam_id=? ORDER BY sort_order,id",(exam_id,)).fetchall()
        attempts=con.execute("SELECT a.*,s.name student_name FROM online_exam_attempts a JOIN students s ON s.id=a.student_id WHERE a.exam_id=? ORDER BY a.id DESC",(exam_id,)).fetchall()
    finally: con.close()
    total=sum(float(q['points']) for q in qs)
    content="""<div class="card"><h3>{{exam['title']}}</h3><p>{{exam['subject']}} | {{exam['grade']}} | {{exam['duration_minutes']}} دقیقه | {{exam['status']}}</p><p>{{exam['description']}}</p>{% if exam['status']=='پیش‌نویس' %}<form method="post" action="/exams/{{exam['id']}}/publish"><button class="green">انتشار آزمون</button></form>{% endif %}</div>
    {% if exam['status']=='پیش‌نویس' %}<div class="card"><h3>افزودن سؤال</h3><form method="post" action="/exams/{{exam['id']}}/questions/add"><label>نوع</label><select name="question_type" onchange="document.getElementById('mcqopts').style.display=this.value==='mcq'?'block':'none'"><option value="mcq">چهارگزینه‌ای — تصحیح خودکار</option><option value="essay">تشریحی — تصحیح دبیر</option></select><label>متن سؤال</label><textarea name="prompt" required></textarea><label>بارم</label><input name="points" type="number" min="0.25" max="20" step="0.25" value="1" required><div id="mcqopts"><label>گزینه الف</label><input name="option_a"><label>گزینه ب</label><input name="option_b"><label>گزینه ج</label><input name="option_c"><label>گزینه د</label><input name="option_d"><label>گزینه صحیح</label><select name="correct_option"><option value="A">الف</option><option value="B">ب</option><option value="C">ج</option><option value="D">د</option></select></div><button class="green">ثبت سؤال</button></form></div>{% endif %}
    <div class="card"><h3>سؤال‌ها — مجموع بارم {{total}}</h3><ol>{% for q in qs %}<li>{{q['prompt']}} — {{'تستی' if q['question_type']=='mcq' else 'تشریحی'}} — {{q['points']}}</li>{% else %}<p>سؤالی ثبت نشده است.</p>{% endfor %}</ol></div>
    <div class="card"><h3>پاسخ‌نامه‌ها و نمرات</h3><div class="tablebox"><table><tr><th>دانش‌آموز</th><th>تستی</th><th>تشریحی</th><th>نهایی</th><th>وضعیت</th><th>عملیات</th></tr>{% for a in attempts %}<tr><td>{{a['student_name']}}</td><td>{{a['auto_score']}}</td><td>{{a['essay_score']}}</td><td>{{a['final_score']}}</td><td>{{a['status']}}</td><td><a class="btn" href="/exams/{{exam['id']}}/grade?attempt={{a['id']}}">تصحیح</a></td></tr>{% else %}<tr><td colspan="6">پاسخی ثبت نشده است.</td></tr>{% endfor %}</table></div><a class="btn gray" href="/exams/{{exam['id']}}/pdf">PDF پاسخ‌نامه و نمرات</a> <a class="btn green" href="/exams/{{exam['id']}}/docx">Word پاسخ‌نامه و نمرات</a></div>"""+_exam_back('/exams')
    return page('مدیریت آزمون',content,exam=exam,qs=qs,attempts=attempts,total=total)

@app.route('/exams/<int:exam_id>/questions/add',methods=['POST'])
def exam_add_question(exam_id):
    con=connect()
    try:
        e=con.execute("SELECT * FROM online_exams WHERE id=?",(exam_id,)).fetchone()
        if not e or not _exam_manage_allowed(con,e) or e['status']!='پیش‌نویس': abort(403)
        typ=val('question_type'); prompt=val('prompt')[:3000]
        try: points=float(normalize_digits(val('points')))
        except ValueError: points=0
        opts=[val('option_a')[:1000],val('option_b')[:1000],val('option_c')[:1000],val('option_d')[:1000]]; correct=val('correct_option')
        if typ not in {'mcq','essay'} or not prompt or not 0<points<=20: return 'اطلاعات سؤال معتبر نیست.',400
        if typ=='mcq' and (not all(opts) or correct not in {'A','B','C','D'}): return 'چهار گزینه و پاسخ صحیح را کامل کنید.',400
        order=con.execute("SELECT COALESCE(MAX(sort_order),0)+1 FROM online_exam_questions WHERE exam_id=?",(exam_id,)).fetchone()[0]
        con.execute("INSERT INTO online_exam_questions(exam_id,question_type,prompt,option_a,option_b,option_c,option_d,correct_option,points,sort_order) VALUES(?,?,?,?,?,?,?,?,?,?)",(exam_id,typ,prompt,*opts,correct if typ=='mcq' else '',points,order)); con.commit()
    finally: con.close()
    return redirect(url_for('exam_detail',exam_id=exam_id))

@app.route('/exams/<int:exam_id>/publish',methods=['POST'])
def exam_publish(exam_id):
    con=connect()
    try:
        e=con.execute("SELECT * FROM online_exams WHERE id=?",(exam_id,)).fetchone()
        if not e or not _exam_manage_allowed(con,e) or e['status']!='پیش‌نویس': abort(403)
        if not con.execute("SELECT 1 FROM online_exam_questions WHERE exam_id=?",(exam_id,)).fetchone(): return 'برای انتشار حداقل یک سؤال لازم است.',400
        con.execute("UPDATE online_exams SET status='منتشرشده',published_at=CURRENT_TIMESTAMP WHERE id=?",(exam_id,)); con.commit()
    finally: con.close()
    return redirect(url_for('exam_detail',exam_id=exam_id))

@app.route('/student/exams')
def student_exams():
    if session.get('role')!='دانش‌آموز': abort(403)
    con=connect()
    try:
        st=_exam_student(con)
        if not st: return page('آزمون‌های من','<div class="notice">حساب شما هنوز به پرونده دانش‌آموزی متصل نشده است.</div>'+_exam_back())
        exams=con.execute("SELECT e.*,a.status attempt_status,a.final_score FROM online_exams e LEFT JOIN online_exam_attempts a ON a.exam_id=e.id AND a.user_id=? WHERE e.status='منتشرشده' AND e.grade=? ORDER BY e.id DESC",(session['user_id'],st['grade'])).fetchall()
    finally: con.close()
    content="""<div class="card"><div class="tablebox"><table><tr><th>آزمون</th><th>درس</th><th>مدت</th><th>وضعیت</th><th>عملیات</th></tr>{% for e in exams %}<tr><td>{{e['title']}}</td><td>{{e['subject']}}</td><td>{{e['duration_minutes']}}</td><td>{{e['attempt_status'] or 'شرکت نکرده'}}</td><td><a class="btn green" href="/student/exams/{{e['id']}}">مشاهده</a></td></tr>{% else %}<tr><td colspan="5">آزمونی برای پایه شما منتشر نشده است.</td></tr>{% endfor %}</table></div></div>"""+_exam_back()
    return page('آزمون‌های من',content,exams=exams)

@app.route('/student/exams/<int:exam_id>')
def student_exam_detail(exam_id):
    if session.get('role')!='دانش‌آموز': abort(403)
    con=connect()
    try:
        st=_exam_student(con); e=con.execute("SELECT * FROM online_exams WHERE id=? AND status='منتشرشده'",(exam_id,)).fetchone()
        if not st or not e or st['grade']!=e['grade']: abort(404)
        a=con.execute("SELECT * FROM online_exam_attempts WHERE exam_id=? AND user_id=?",(exam_id,session['user_id'])).fetchone()
    finally: con.close()
    content="""<div class="card"><h3>{{e['title']}}</h3><p>{{e['subject']}} — {{e['grade']}} — {{e['duration_minutes']}} دقیقه</p><p>{{e['description']}}</p>{% if a and a['status']=='در حال پاسخ‌گویی' %}<p class="notice">آزمون شما هنوز ارسال نهایی نشده است.</p><a class="btn green" href="/student/exams/{{e['id']}}/take">ادامه آزمون</a>{% elif a %}<p class="notice">{{a['status']}} | نمره فعلی: {{a['final_score']}}</p><a class="btn gray" href="/student/exams/{{e['id']}}/pdf">PDF پاسخ‌نامه</a> <a class="btn green" href="/student/exams/{{e['id']}}/docx">Word پاسخ‌نامه</a>{% else %}<form method="post" action="/student/exams/{{e['id']}}/start"><button class="green">شروع آزمون</button></form>{% endif %}</div>"""+_exam_back('/student/exams')
    return page('جزئیات آزمون',content,e=e,a=a)

@app.route('/student/exams/<int:exam_id>/start',methods=['POST'])
def student_exam_start(exam_id):
    if session.get('role')!='دانش‌آموز': abort(403)
    con=connect()
    try:
        st=_exam_student(con); e=con.execute("SELECT * FROM online_exams WHERE id=? AND status='منتشرشده'",(exam_id,)).fetchone()
        if not st or not e or st['grade']!=e['grade']: abort(403)
        con.execute("INSERT OR IGNORE INTO online_exam_attempts(exam_id,user_id,student_id) VALUES(?,?,?)",(exam_id,session['user_id'],st['id'])); con.commit()
    finally: con.close()
    return redirect(url_for('student_exam_take',exam_id=exam_id))

def _exam_finalize_attempt(con, exam, attempt, submitted_answers=None, timed_out=False):
    """ذخیره نهایی پاسخ‌ها و محاسبه نمره؛ داده‌های قبلی مدرسه دست‌نخورده می‌مانند."""
    qs = con.execute(
        "SELECT * FROM online_exam_questions WHERE exam_id=? ORDER BY sort_order,id",
        (exam['id'],)
    ).fetchall()
    auto = 0.0
    essay_total = 0.0
    has_essay = False
    for q in qs:
        existing = con.execute(
            "SELECT * FROM online_exam_answers WHERE attempt_id=? AND question_id=?",
            (attempt['id'], q['id'])
        ).fetchone()
        if submitted_answers is not None:
            answer = str(submitted_answers.get('q_' + str(q['id']), '') or '').strip()[:5000]
        else:
            answer = (existing['answer_text'] or '') if existing else ''
        if q['question_type'] == 'mcq':
            correct = int(answer.upper() == q['correct_option'])
            awarded = float(q['points']) if correct else 0.0
            auto += awarded
        else:
            has_essay = True
            correct = None
            awarded = float(existing['awarded_points'] or 0) if existing else 0.0
            essay_total += awarded
        con.execute(
            """INSERT INTO online_exam_answers(attempt_id,question_id,answer_text,is_correct,awarded_points)
               VALUES(?,?,?,?,?)
               ON CONFLICT(attempt_id,question_id) DO UPDATE SET
                 answer_text=excluded.answer_text,is_correct=excluded.is_correct,
                 awarded_points=excluded.awarded_points""",
            (attempt['id'], q['id'], answer, correct, awarded)
        )
    max_total = sum(float(q['points']) for q in qs)
    final = round(((auto + essay_total) / max_total) * 20, 2) if max_total else 0.0
    if timed_out:
        status = 'اتمام زمان - در انتظار تصحیح تشریحی' if has_essay else 'اتمام زمان - تصحیح‌شده'
    else:
        status = 'در انتظار تصحیح تشریحی' if has_essay else 'تصحیح‌شده'
    con.execute(
        "UPDATE online_exam_attempts SET submitted_at=CURRENT_TIMESTAMP,auto_score=?,essay_score=?,final_score=?,status=? WHERE id=?",
        (auto, essay_total, final, status, attempt['id'])
    )


@app.route('/student/exams/<int:exam_id>/take')
def student_exam_take(exam_id):
    if session.get('role')!='دانش‌آموز': abort(403)
    con=connect()
    try:
        st=_exam_student(con)
        e=con.execute("SELECT * FROM online_exams WHERE id=? AND status='منتشرشده'",(exam_id,)).fetchone()
        a=con.execute("SELECT * FROM online_exam_attempts WHERE exam_id=? AND user_id=?",(exam_id,session['user_id'])).fetchone()
        if not st or not e or st['grade']!=e['grade'] or not a: abort(403)
        if a['status']!='در حال پاسخ‌گویی': return redirect(url_for('student_exam_detail',exam_id=exam_id))
        started=datetime.fromisoformat(a['started_at'])
        elapsed=datetime.utcnow()-started
        if elapsed > timedelta(minutes=e['duration_minutes']):
            _exam_finalize_attempt(con,e,a,timed_out=True)
            con.commit()
            return redirect(url_for('student_exam_detail',exam_id=exam_id))
        qs=con.execute("SELECT * FROM online_exam_questions WHERE exam_id=? ORDER BY sort_order,id",(exam_id,)).fetchall()
        saved={r['question_id']:r['answer_text'] for r in con.execute(
            "SELECT question_id,answer_text FROM online_exam_answers WHERE attempt_id=?",(a['id'],)
        ).fetchall()}
        remaining=max(0,int(e['duration_minutes']*60-elapsed.total_seconds()))
    finally: con.close()
    content="""<div class="card"><h3>{{e['title']}}</h3>
    <p class="notice">زمان باقی‌مانده: <b id="exam-clock">--:--</b> — پاسخ‌ها هنگام تغییر ذخیره می‌شوند. پس از پایان زمان، آزمون خودکار ارسال می‌شود.</p>
    <p id="exam-save-status" class="notice" role="status">وضعیت ذخیره پاسخ‌ها: آماده</p>
    <p>پس از ارسال نهایی، پاسخ‌ها قابل ویرایش نیستند.</p>
    <form id="exam-form" method="post" action="/student/exams/{{e['id']}}/submit">
    {% for q in qs %}<div class="card"><b>{{loop.index}}. {{q['prompt']}}</b> ({{q['points']}} نمره)
    {% if q['question_type']=='mcq' %}{% for k,v in [('A',q['option_a']),('B',q['option_b']),('C',q['option_c']),('D',q['option_d'])] %}
    <label style="display:block;font-weight:normal"><input type="radio" style="width:auto" name="q_{{q['id']}}" value="{{k}}" {% if saved.get(q['id'])==k %}checked{% endif %}> {{k}}) {{v}}</label>
    {% endfor %}{% else %}<textarea name="q_{{q['id']}}" maxlength="5000">{{saved.get(q['id'],'')}}</textarea>{% endif %}</div>{% endfor %}
    <button class="green" id="exam-submit">ارسال نهایی پاسخ‌نامه</button></form></div>
    <script>
    (function(){
      const form=document.getElementById('exam-form');
      const clock=document.getElementById('exam-clock');
      const token=form.querySelector('input[name="_csrf_token"]');
      const status=document.getElementById('exam-save-status');
      let left={{remaining}}, sending=false, automatic=false;
      const pendingSaves=new Map();
      function showSaveError(message){if(status){status.textContent=message;status.style.color='#a33';}}
      function showSaveOk(){if(status){status.textContent='وضعیت ذخیره پاسخ‌ها: ذخیره شد';status.style.color='';}}
      function save(field){
        const name=field.name; if(!name || !name.startsWith('q_')) return;
        let value=field.value;
        if(field.type==='radio' && !field.checked) return;
        if(!token || !token.value){showSaveError('توکن امنیتی صفحه پیدا نشد؛ صفحه را تازه‌سازی کنید.');return Promise.reject(new Error('csrf token missing'));}
        const data=new URLSearchParams(); data.set('question',name.slice(2)); data.set('answer',value);
        const task=fetch('/student/exams/{{e["id"]}}/save-answer',{
          method:'POST',
          headers:{'Content-Type':'application/x-www-form-urlencoded','X-CSRF-Token':token.value},
          body:data.toString(),credentials:'same-origin'
        }).then(function(response){
          if(!response.ok) throw new Error('save failed: '+response.status);
          showSaveOk();
        }).catch(function(){
          showSaveError('ذخیره خودکار موقتاً انجام نشد؛ اتصال اینترنت را بررسی کنید. پاسخ‌ها هنگام ارسال نهایی نیز فرستاده می‌شوند.');
        }).finally(function(){pendingSaves.delete(name);});
        pendingSaves.set(name,task);
        return task;
      }
      form.querySelectorAll('input,textarea').forEach(function(field){
        field.addEventListener('change',function(){save(field)});
        if(field.tagName==='TEXTAREA') field.addEventListener('input',function(){clearTimeout(field._saveTimer);field._saveTimer=setTimeout(function(){save(field)},450)});
      });
      function tick(){
        const m=Math.floor(left/60),s=left%60; clock.textContent=String(m).padStart(2,'0')+':'+String(s).padStart(2,'0');
        if(left<=0){if(!sending){automatic=true;form.requestSubmit();}return;}
        left--;setTimeout(tick,1000);
      }
      form.addEventListener('submit',function(ev){
        if(sending && automatic) return;
        ev.preventDefault();
        if(!automatic && !confirm('پاسخ‌نامه نهایی ارسال شود؟')){sending=false;return;}
        if(sending) return;
        sending=true;
        const latest=[];
        form.querySelectorAll('input,textarea').forEach(function(field){
          if(field.name && field.name.startsWith('q_') && (field.type!=='radio' || field.checked)){
            latest.push(save(field));
          }
        });
        Promise.all(latest).finally(function(){
          HTMLFormElement.prototype.submit.call(form);
        });
      });
      tick();
    })();
    </script>"""+_exam_back('/student/exams')
    return page('پاسخ‌گویی آزمون',content,e=e,qs=qs,saved=saved,remaining=remaining)


@app.route('/student/exams/<int:exam_id>/save-answer',methods=['POST'])
def student_exam_save_answer(exam_id):
    if session.get('role')!='دانش‌آموز': abort(403)
    con=connect()
    try:
        st=_exam_student(con)
        e=con.execute("SELECT * FROM online_exams WHERE id=? AND status='منتشرشده'",(exam_id,)).fetchone()
        a=con.execute("SELECT * FROM online_exam_attempts WHERE exam_id=? AND user_id=?",(exam_id,session['user_id'])).fetchone()
        if not st or not e or st['grade']!=e['grade'] or not a or a['status']!='در حال پاسخ‌گویی': abort(403)
        started=datetime.fromisoformat(a['started_at'])
        if datetime.utcnow()-started>timedelta(minutes=e['duration_minutes']):
            _exam_finalize_attempt(con,e,a,timed_out=True); con.commit()
            return Response('{"ok":false,"expired":true}',status=409,mimetype='application/json')
        qid=request.form.get('question',type=int)
        answer=request.form.get('answer','').strip()[:5000]
        q=con.execute("SELECT * FROM online_exam_questions WHERE id=? AND exam_id=?",(qid,exam_id)).fetchone()
        if not q: abort(404)
        if q['question_type']=='mcq' and answer not in {'A','B','C','D'}: abort(400)
        con.execute(
            """INSERT INTO online_exam_answers(attempt_id,question_id,answer_text)
               VALUES(?,?,?) ON CONFLICT(attempt_id,question_id)
               DO UPDATE SET answer_text=excluded.answer_text""",
            (a['id'],qid,answer)
        )
        con.commit()
    finally: con.close()
    return Response('{"ok":true}',mimetype='application/json')


@app.route('/student/exams/<int:exam_id>/submit',methods=['POST'])
def student_exam_submit(exam_id):
    if session.get('role')!='دانش‌آموز': abort(403)
    con=connect()
    try:
        st=_exam_student(con)
        e=con.execute("SELECT * FROM online_exams WHERE id=? AND status='منتشرشده'",(exam_id,)).fetchone()
        a=con.execute("SELECT * FROM online_exam_attempts WHERE exam_id=? AND user_id=?",(exam_id,session['user_id'])).fetchone()
        if not st or not e or st['grade']!=e['grade'] or not a or a['status']!='در حال پاسخ‌گویی': abort(403)
        started=datetime.fromisoformat(a['started_at'])
        timed_out=datetime.utcnow()-started>timedelta(minutes=e['duration_minutes'])
        answers={}
        for key in request.form:
            if key.startswith('q_'):
                answers[key]=request.form.get(key,'')
        _exam_finalize_attempt(con,e,a,submitted_answers=answers,timed_out=timed_out)
        con.commit()
    finally: con.close()
    return redirect(url_for('student_exam_detail',exam_id=exam_id))

@app.route('/exams/<int:exam_id>/grade',methods=['GET','POST'])
def exam_grade(exam_id):
    con=connect()
    try:
        e=con.execute("SELECT * FROM online_exams WHERE id=?",(exam_id,)).fetchone()
        if not e or not _exam_manage_allowed(con,e): abort(403)
        aid=request.args.get('attempt',type=int) or request.form.get('attempt_id',type=int)
        a=con.execute("SELECT a.*,s.name student_name FROM online_exam_attempts a JOIN students s ON s.id=a.student_id WHERE a.id=? AND a.exam_id=?",(aid,exam_id)).fetchone() if aid else None
        if not a: abort(404)
        if a['status']=='در حال پاسخ‌گویی': abort(403)
        qs=con.execute("SELECT q.*,x.answer_text,x.awarded_points,x.teacher_feedback,x.is_correct FROM online_exam_questions q LEFT JOIN online_exam_answers x ON x.question_id=q.id AND x.attempt_id=? WHERE q.exam_id=? ORDER BY q.sort_order,q.id",(aid,exam_id)).fetchall()
        if request.method=='POST':
            essay=0.0
            for q in qs:
                if q['question_type']!='essay': continue
                try: score=float(normalize_digits(request.form.get('score_'+str(q['id']),'0')))
                except ValueError: return 'نمره نامعتبر است.',400
                if not 0<=score<=float(q['points']): return 'نمره خارج از بارم سؤال است.',400
                feedback=request.form.get('feedback_'+str(q['id']),'')[:1000]; essay+=score
                con.execute("UPDATE online_exam_answers SET awarded_points=?,teacher_feedback=?,graded_by=?,graded_at=CURRENT_TIMESTAMP WHERE attempt_id=? AND question_id=?",(score,feedback,session['user_id'],aid,q['id']))
            raw_total=float(a['auto_score'])+essay
            max_total=con.execute("SELECT COALESCE(SUM(points),0) FROM online_exam_questions WHERE exam_id=?",(exam_id,)).fetchone()[0]
            total=round((raw_total/float(max_total))*20,2) if max_total else 0.0
            con.execute("UPDATE online_exam_attempts SET essay_score=?,final_score=?,status='تصحیح‌شده' WHERE id=?",(essay,total,aid)); con.commit()
            return redirect(url_for('exam_detail',exam_id=exam_id))
    finally: con.close()
    content="""<div class="card"><h3>تصحیح پاسخ‌نامه {{a['student_name']}}</h3><p>نمره تستی خودکار: {{a['auto_score']}}</p><form method="post"><input type="hidden" name="attempt_id" value="{{a['id']}}">{% for q in qs %}<div class="card"><b>{{q['prompt']}}</b><p>پاسخ: {{q['answer_text'] or 'بدون پاسخ'}}</p>{% if q['question_type']=='essay' %}<label>نمره از {{q['points']}}</label><input name="score_{{q['id']}}" type="number" min="0" max="{{q['points']}}" step="0.25" value="{{q['awarded_points'] or 0}}"><label>بازخورد</label><textarea name="feedback_{{q['id']}}">{{q['teacher_feedback'] or ''}}</textarea>{% else %}<p>{{'درست' if q['is_correct'] else 'نادرست'}}</p>{% endif %}</div>{% endfor %}<button class="green">ثبت تصحیح و نمره نهایی</button></form></div>"""+_exam_back(url_for('exam_detail',exam_id=exam_id))
    return page('تصحیح آزمون',content,a=a,qs=qs)


def _exam_pdf(exam_id, aid=None):
    """ساخت پاسخ‌نامه PDF خوانا، راست‌چین و مناسب سؤال‌های تشریحی و تستی."""
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.platypus import SimpleDocTemplate, Table, LongTable, TableStyle, Paragraph, Spacer, KeepTogether
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from xml.sax.saxutils import escape

    con = connect()
    try:
        e = con.execute("SELECT * FROM online_exams WHERE id=?", (exam_id,)).fetchone()
        if not e:
            abort(404)
        if session.get('role') == 'دانش‌آموز':
            st = _exam_student(con)
            a = con.execute(
                "SELECT * FROM online_exam_attempts WHERE exam_id=? AND user_id=?",
                (exam_id, session['user_id'])
            ).fetchone()
            if not st or not a or a['student_id'] != st['id'] or a['status'] == 'در حال پاسخ‌گویی':
                abort(403)
            aid = a['id']
        elif not _exam_manage_allowed(con, e):
            abort(403)

        if aid:
            attempts = con.execute(
                "SELECT a.*,s.name student_name FROM online_exam_attempts a "
                "JOIN students s ON s.id=a.student_id "
                "WHERE a.id=? AND a.exam_id=? AND a.status<>'در حال پاسخ‌گویی'",
                (aid, exam_id)
            ).fetchall()
        else:
            attempts = con.execute(
                "SELECT a.*,s.name student_name FROM online_exam_attempts a "
                "JOIN students s ON s.id=a.student_id "
                "WHERE a.exam_id=? AND a.status<>'در حال پاسخ‌گویی' ORDER BY s.name",
                (exam_id,)
            ).fetchall()
        answers = {
            a['id']: con.execute(
                "SELECT q.prompt,q.question_type,q.points,x.answer_text,x.is_correct,"
                "x.awarded_points,x.teacher_feedback FROM online_exam_answers x "
                "JOIN online_exam_questions q ON q.id=x.question_id "
                "WHERE x.attempt_id=? ORDER BY q.sort_order,q.id",
                (a['id'],)
            ).fetchall() for a in attempts
        }
    finally:
        con.close()

    # برای نمایش صحیح فارسی، شکل‌دهی حروف و الگوریتم دوجهته الزامی است.
    # عمداً به متن خام برنمی‌گردیم؛ چون PDF با حروف جدا و ترتیب نادرست تولید می‌شود.
    try:
        import arabic_reshaper
        from bidi.algorithm import get_display
    except ImportError:
        return (
            'برای ساخت PDF فارسی، روی سرور این دو بسته را نصب کنید: '
            'pip install arabic-reshaper python-bidi. '
            'تا آن زمان از خروجی Word استفاده کنید: ' +
            url_for('exam_docx', exam_id=exam_id),
            503
        )

    def rtl(value):
        value = str(value if value not in (None, '') else '—')
        return get_display(arabic_reshaper.reshape(value))

    font = None
    candidates = [
        str(BASE_DIR / 'static' / 'Vazirmatn-Regular.ttf'),
        str(BASE_DIR / 'static' / 'NotoNaskhArabic-Regular.ttf'),
        '/system/fonts/NotoNaskhArabic-Regular.ttf',
        '/system/fonts/NotoSansArabic-Regular.ttf',
        '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',
    ]
    try:
        import glob
        candidates += glob.glob('/system/fonts/*Arabic*.ttf')
        candidates += glob.glob('/usr/share/fonts/**/*Arabic*.ttf', recursive=True)
    except Exception:
        pass
    for path in candidates:
        if os.path.isfile(path):
            try:
                pdfmetrics.registerFont(TTFont('ExamFa', path))
                font = 'ExamFa'
                break
            except Exception:
                continue
    if not font:
        return ('فونت فارسی برای ساخت PDF پیدا نشد. فایل Vazirmatn-Regular.ttf را در پوشه static قرار دهید.', 503)

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        'ExamTitleFa', parent=styles['Title'], fontName=font,
        fontSize=15, leading=23, alignment=1, spaceAfter=8
    )
    meta_style = ParagraphStyle(
        'ExamMetaFa', parent=styles['Normal'], fontName=font,
        fontSize=9, leading=15, alignment=2, spaceAfter=4
    )
    cell_style = ParagraphStyle(
        'ExamCellFa', parent=styles['Normal'], fontName=font,
        fontSize=8.5, leading=14, alignment=2, wordWrap='RTL'
    )
    head_style = ParagraphStyle(
        'ExamHeadFa', parent=cell_style, textColor=colors.white,
        fontSize=8.5, leading=13, alignment=1
    )
    student_style = ParagraphStyle(
        'ExamStudentFa', parent=meta_style, fontSize=10,
        leading=18, spaceBefore=8, spaceAfter=7
    )

    def para(value, style=cell_style):
        # Escape HTML before Paragraph parsing; keep line breaks from essay answers.
        safe = escape(rtl(value)).replace('\n', '<br/>')
        return Paragraph(safe, style)

    output = io.BytesIO()
    doc = SimpleDocTemplate(
        output, pagesize=landscape(A4),
        rightMargin=28, leftMargin=28, topMargin=30, bottomMargin=30,
        title=rtl('پاسخ‌نامه آزمون'), author=rtl('همیار دانش')
    )
    story = [
        Paragraph(rtl('همیار دانش — پاسخ‌نامه آزمون'), title_style),
        para('عنوان آزمون: ' + str(e['title']), meta_style),
        para('درس: ' + str(e['subject'] or '—') + '    |    پایه: ' + str(e['grade'] or '—'), meta_style),
        Spacer(1, 8)
    ]

    if not attempts:
        story.append(para('هنوز هیچ پاسخ نهایی‌شده‌ای برای این آزمون ثبت نشده است.', meta_style))
    for attempt in attempts:
        student_line = (
            'دانش‌آموز: ' + str(attempt['student_name']) +
            '    |    نمره تستی: ' + str(attempt['auto_score'] or 0) +
            '    |    نمره تشریحی: ' + str(attempt['essay_score'] or 0) +
            '    |    نمره نهایی: ' + str(attempt['final_score'] or 0) +
            '    |    وضعیت: ' + str(attempt['status'])
        )
        story.append(para(student_line, student_style))
        # ترتیب ستون‌ها از چپ به راست معکوس شده تا در خواندن راست‌به‌چپ،
        # ستون «شماره» در سمت راست و ستون «نمره» در سمت چپ قرار بگیرد.
        data = [[
            para('نمره', head_style), para('بازخورد دبیر', head_style),
            para('پاسخ دانش‌آموز', head_style), para('صورت سؤال', head_style),
            para('شماره', head_style)
        ]]
        for index, answer in enumerate(answers.get(attempt['id'], []), 1):
            if answer['question_type'] == 'mcq':
                score_text = 'درست' if answer['is_correct'] == 1 else 'نادرست'
            else:
                score_text = str(answer['awarded_points'] if answer['awarded_points'] is not None else 'تصحیح‌نشده')
                if answer['points'] is not None:
                    score_text += ' / ' + str(answer['points'])
            data.append([
                para(score_text), para(answer['teacher_feedback']),
                para(answer['answer_text']), para(answer['prompt']),
                para(str(index))
            ])
        if len(data) == 1:
            data.append([para('—'), para('—'), para('—'), para('سؤالی برای این پاسخ‌نامه ثبت نشده است.'), para('—')])

        table = LongTable(
            data, colWidths=[55, 190, 245, 250, 42],
            repeatRows=1, hAlign='RIGHT', splitByRow=1
        )
        table.setStyle(TableStyle([
            ('FONTNAME', (0, 0), (-1, -1), font),
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#193f67')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('GRID', (0, 0), (-1, -1), 0.45, colors.HexColor('#9aa8b5')),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
            ('LEFTPADDING', (0, 0), (-1, -1), 6),
            ('RIGHTPADDING', (0, 0), (-1, -1), 6),
            ('TOPPADDING', (0, 0), (-1, -1), 7),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 7),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f3f6f9')]),
        ]))
        story.extend([table, Spacer(1, 16)])

    doc.build(story)
    output.seek(0)
    return send_file(
        output, as_attachment=True,
        download_name=f'online_exam_{exam_id}_answers.pdf',
        mimetype='application/pdf'
    )

@app.route('/exams/<int:exam_id>/pdf')
def exam_pdf(exam_id): return _exam_pdf(exam_id)
@app.route('/student/exams/<int:exam_id>/pdf')
def student_exam_pdf(exam_id): return _exam_pdf(exam_id)

@app.route('/exams/<int:exam_id>/docx')
@app.route('/student/exams/<int:exam_id>/docx')
def exam_docx(exam_id):
    """خروجی Word راست‌چین پاسخ‌نامه و نمرات آزمون؛ مستقل از فونت‌سازی PDF."""
    try:
        from docx import Document
        from docx.shared import Inches, Pt, RGBColor
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.enum.section import WD_ORIENT
        from docx.enum.table import WD_TABLE_ALIGNMENT, WD_CELL_VERTICAL_ALIGNMENT
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn
    except ImportError:
        return ('کتابخانه python-docx روی سرور نصب نیست. دستور pip install python-docx را اجرا کنید.', 503)

    con = connect()
    try:
        exam = con.execute("SELECT * FROM online_exams WHERE id=?", (exam_id,)).fetchone()
        if not exam:
            abort(404)
        if session.get('role') == 'دانش‌آموز':
            student = _exam_student(con)
            attempt = con.execute(
                "SELECT * FROM online_exam_attempts WHERE exam_id=? AND user_id=?",
                (exam_id, session['user_id'])
            ).fetchone()
            if not student or not attempt or attempt['student_id'] != student['id'] or attempt['status'] == 'در حال پاسخ‌گویی':
                abort(403)
            attempts = con.execute(
                "SELECT a.*,s.name student_name FROM online_exam_attempts a JOIN students s ON s.id=a.student_id "
                "WHERE a.id=? AND a.exam_id=? AND a.status<>'در حال پاسخ‌گویی'", (attempt['id'], exam_id)
            ).fetchall()
        elif not _exam_manage_allowed(con, exam):
            abort(403)
        elif request.args.get('attempt', '').isdigit():
            attempts = con.execute(
                "SELECT a.*,s.name student_name FROM online_exam_attempts a JOIN students s ON s.id=a.student_id "
                "WHERE a.id=? AND a.exam_id=? AND a.status<>'در حال پاسخ‌گویی'",
                (int(request.args['attempt']), exam_id)
            ).fetchall()
        else:
            attempts = con.execute(
                "SELECT a.*,s.name student_name FROM online_exam_attempts a JOIN students s ON s.id=a.student_id "
                "WHERE a.exam_id=? AND a.status<>'در حال پاسخ‌گویی' ORDER BY s.name", (exam_id,)
            ).fetchall()
        answer_map = {
            a['id']: con.execute(
                "SELECT q.prompt,q.question_type,q.points,x.answer_text,x.is_correct,x.awarded_points,x.teacher_feedback "
                "FROM online_exam_answers x JOIN online_exam_questions q ON q.id=x.question_id "
                "WHERE x.attempt_id=? ORDER BY q.sort_order,q.id", (a['id'],)
            ).fetchall() for a in attempts
        }
    finally:
        con.close()

    doc = Document()
    section = doc.sections[0]
    section.orientation = WD_ORIENT.LANDSCAPE
    section.page_width, section.page_height = section.page_height, section.page_width
    section.left_margin = Inches(0.55)
    section.right_margin = Inches(0.55)
    section.top_margin = Inches(0.55)
    section.bottom_margin = Inches(0.55)

    def set_rtl_paragraph(paragraph, alignment=WD_ALIGN_PARAGRAPH.RIGHT):
        paragraph.alignment = alignment
        pPr = paragraph._p.get_or_add_pPr()
        bidi = OxmlElement('w:bidi')
        pPr.append(bidi)
        return paragraph

    def set_run_font(run, size=10, bold=False):
        run.font.name = 'Arial'
        run.font.size = Pt(size)
        run.bold = bold
        rPr = run._element.get_or_add_rPr()
        rtl = OxmlElement('w:rtl')
        rPr.append(rtl)
        rFonts = rPr.rFonts
        if rFonts is not None:
            rFonts.set(qn('w:cs'), 'Arial')
            rFonts.set(qn('w:eastAsia'), 'Arial')

    def add_text(paragraph, text, size=10, bold=False):
        run = paragraph.add_run(str(text if text not in (None, '') else '—'))
        set_run_font(run, size, bold)
        return run

    title = set_rtl_paragraph(doc.add_paragraph(), WD_ALIGN_PARAGRAPH.CENTER)
    add_text(title, 'همیار دانش — پاسخ‌نامه آزمون', 16, True)
    p = set_rtl_paragraph(doc.add_paragraph())
    add_text(p, 'عنوان آزمون: ' + str(exam['title']), 12, True)
    p = set_rtl_paragraph(doc.add_paragraph())
    add_text(p, 'درس: ' + str(exam['subject'] or '—') + '    |    پایه: ' + str(exam['grade'] or '—'), 10)

    if not attempts:
        p = set_rtl_paragraph(doc.add_paragraph())
        add_text(p, 'هنوز هیچ پاسخ نهایی‌شده‌ای برای این آزمون ثبت نشده است.', 11)

    headers = ['نمره', 'بازخورد دبیر', 'پاسخ دانش‌آموز', 'صورت سؤال', 'شماره']
    for attempt in attempts:
        doc.add_paragraph()
        p = set_rtl_paragraph(doc.add_paragraph())
        line = ('دانش‌آموز: ' + str(attempt['student_name']) +
                '    |    نمره تستی: ' + str(attempt['auto_score'] or 0) +
                '    |    نمره تشریحی: ' + str(attempt['essay_score'] or 0) +
                '    |    نمره نهایی: ' + str(attempt['final_score'] or 0) +
                '    |    وضعیت: ' + str(attempt['status']))
        add_text(p, line, 11, True)
        table = doc.add_table(rows=1, cols=5)
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        table.style = 'Table Grid'
        tblPr = table._tbl.tblPr
        bidi_visual = OxmlElement('w:bidiVisual')
        tblPr.append(bidi_visual)
        for cell, label in zip(table.rows[0].cells, headers):
            cell.text = ''
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            pcell = set_rtl_paragraph(cell.paragraphs[0], WD_ALIGN_PARAGRAPH.CENTER)
            add_text(pcell, label, 9, True)
            shd = OxmlElement('w:shd')
            shd.set(qn('w:fill'), 'DCE6F1')
            cell._tc.get_or_add_tcPr().append(shd)
        rows = answer_map.get(attempt['id'], [])
        if not rows:
            rows = [None]
        for index, answer in enumerate(rows, 1):
            cells = table.add_row().cells
            if answer is None:
                values = ['—', '—', '—', 'سؤالی برای این پاسخ‌نامه ثبت نشده است.', '—']
            else:
                if answer['question_type'] == 'mcq':
                    score_text = 'درست' if answer['is_correct'] == 1 else 'نادرست'
                else:
                    score_text = str(answer['awarded_points'] if answer['awarded_points'] is not None else 'تصحیح‌نشده')
                    if answer['points'] is not None:
                        score_text += ' / ' + str(answer['points'])
                values = [score_text, answer['teacher_feedback'], answer['answer_text'], answer['prompt'], str(index)]
            for cell, value in zip(cells, values):
                cell.text = ''
                cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
                pcell = set_rtl_paragraph(cell.paragraphs[0])
                add_text(pcell, value, 9)
        doc.add_paragraph()

    output = io.BytesIO()
    doc.save(output)
    output.seek(0)
    return send_file(output, as_attachment=True,
                     download_name=f'online_exam_{exam_id}_answers.docx',
                     mimetype='application/vnd.openxmlformats-officedocument.wordprocessingml.document')

# ====================== پایان افزونه آزمون آنلاین ======================

if __name__ == "__main__":
    print("نسخه ۴۵ سامانه همیار دانش آماده اجراست.")
    print("اگر اولین بار است، ابتدا آدرس /setup را باز کنید و حساب مدیر بسازید.")
    print("برای انتشار عمومی از سرور WSGI و HTTPS استفاده کنید؛ سرور توسعه Flask مناسب انتشار عمومی نیست.")
    print("در میزبانی HTTPS حتماً متغیر محیطی COOKIE_SECURE=1 را تنظیم کنید.")
    app.run(host="0.0.0.0", port=int(os.environ.get("CHAMRAN_PORT", "5001")), debug=False)


# ====================== اصلاحات نسخه ۳۱ و ۳۲ ======================
@app.route("/student/online-classes")
def student_online_classes():
    """نمایش کلاس‌های آنلاین پایه دانش‌آموزِ واردشده، بدون افشای کلاس‌های پایه‌های دیگر."""
    if (session.get("role") or "").strip() != "دانش‌آموز":
        abort(403)

    con = connect()
    try:
        linked = con.execute(
            """SELECT s.id, s.name, s.grade
               FROM user_student_links l
               JOIN students s ON s.id=l.student_id
               WHERE l.user_id=? LIMIT 1""",
            (session.get("user_id"),)
        ).fetchone()

        if not linked:
            return page(
                "کلاس‌های آنلاین من",
                '<div class="card"><p class="notice">حساب دانش‌آموز هنوز به پرونده تحصیلی متصل نشده است. '
                'ابتدا مدیر مدرسه باید حساب را به پرونده صحیح متصل کند.</p></div>' + back("/v23/portal")
            )

        if not linked["grade"]:
            return page(
                "کلاس‌های آنلاین من",
                '<div class="card"><p class="notice">پایه تحصیلی در پرونده شما ثبت نشده است. '
                'لطفاً از مدیر مدرسه بخواهید اطلاعات پایه را تکمیل کند.</p></div>' + back("/v23/portal")
            )

        rows = con.execute(
            """SELECT id,title,grade,subject,teacher,class_date,class_time,access_code,
                      meeting_link,google_meet_link,skyroom_link
               FROM classes
               WHERE grade=? AND COALESCE(attendance_only,0)=0
               ORDER BY
                 CASE WHEN class_date IS NULL OR class_date='' THEN 1 ELSE 0 END,
                 class_date DESC, class_time DESC, id DESC""",
            (linked["grade"],)
        ).fetchall()
    finally:
        con.close()

    content = """
    <div class="card">
      <h3>کلاس‌های آنلاین پایه {{ student_grade }}</h3>
      <p>دانش‌آموز: {{ student_name }}</p>
      <p class="notice">فقط کلاس‌های ثبت‌شده برای پایه تحصیلی شما نمایش داده می‌شود.
      برای ورود، دکمه صفحه اختصاصی همان کلاس را انتخاب کنید.</p>
      <div class="tablebox"><table>
        <tr><th>عنوان کلاس</th><th>درس</th><th>دبیر</th><th>تاریخ</th><th>ساعت</th><th>ورود</th></tr>
        {% for c in rows %}
        <tr>
          <td>{{ c['title'] or 'کلاس آنلاین' }}</td>
          <td>{{ c['subject'] or '—' }}</td>
          <td>{{ c['teacher'] or '—' }}</td>
          <td>{{ to_shamsi(c['class_date']) or '—' }}</td>
          <td>{{ c['class_time'] or '—' }}</td>
          <td>
            {% if c['access_code'] %}
              <a class="btn green" href="{{ url_for('class_entry', code=c['access_code']) }}">ورود به کلاس</a>
            {% else %}
              <span class="notice">لینک کلاس ثبت نشده</span>
            {% endif %}
          </td>
        </tr>
        {% else %}
        <tr><td colspan="6">هنوز کلاسی برای پایه شما ثبت نشده است. پس از ثبت کلاس توسط مدیر، این فهرست به‌روزرسانی می‌شود.</td></tr>
        {% endfor %}
      </table></div>
    </div>
    """ + back("/v23/portal")
    return page(
        "کلاس‌های آنلاین من", content,
        rows=rows, student_grade=linked["grade"],
        student_name=linked["name"], to_shamsi=to_shamsi
    )




@app.route("/teacher/notifications", methods=["GET"])
def teacher_notifications():
    """نمایش اطلاعیه‌های مدرسه برای دبیر؛ بدون دسترسی به مدیریت/ویرایش اطلاعیه‌ها."""
    if (session.get("role") or "").strip() != "دبیر":
        abort(403)

    user_id = session.get("user_id")
    con = connect()
    try:
        notices = con.execute("""
            SELECT n.*, r.read_at
            FROM school_notifications n
            LEFT JOIN notification_reads r
              ON r.notification_id=n.id AND r.user_id=?
            WHERE n.audience IN ('همه','دبیران')
            ORDER BY n.id DESC
            LIMIT 100
        """, (user_id,)).fetchall()

        unread_ids = [n["id"] for n in notices if not n["read_at"]]
        for notice_id in unread_ids:
            con.execute("""
                INSERT OR IGNORE INTO notification_reads(notification_id,user_id)
                VALUES(?,?)
            """, (notice_id, user_id))
        if unread_ids:
            con.commit()
    finally:
        con.close()

    content = """
    <div class="card">
      <h3>اطلاعیه‌های مدرسه</h3>
      <p class="notice">در این بخش اطلاعیه‌های عمومی مدرسه و اطلاعیه‌های ویژه دبیران نمایش داده می‌شود.</p>
      {% for n in notices %}
        <div class="notice">
          <b>{{ n['title'] }}</b>
          <p>{{ n['body'] }}</p>
          <small>مخاطب: {{ n['audience'] }} | ثبت‌کننده: {{ n['created_by'] or 'مدیریت مدرسه' }} | {{ n['created_at'] }}</small>
        </div><br>
      {% else %}
        <p>در حال حاضر اطلاعیه‌ای برای دبیران ثبت نشده است.</p>
      {% endfor %}
    </div>
    """ + back("/")
    return page("اطلاعیه‌های مدرسه", content, notices=notices)


# نسخه ۳۰ در بازنویسی داشبورد، پیوند تخصیص درس را از منوی اصلی حذف کرده بود.
# این wrapper هم پیوند را در داشبورد مدیر برمی‌گرداند و هم برای دانش‌آموز منوی کامل می‌سازد.
_v30_home_for_v31 = app.view_functions["home"]

def v31_home():
    role = (session.get("role") or "").strip()
    if role == "دانش‌آموز":
        content = (
            '<div class="card"><h3>پنل اختصاصی دانش‌آموز</h3>'
            '<p>از این بخش به کلاس‌های آنلاین، آزمون‌ها و پرونده آموزشی خود دسترسی دارید.</p>'
            '<a class="btn green" href="/student/online-classes">کلاس‌های آنلاین من</a>'
            '<a class="btn green" href="/student/exams">آزمون‌های آنلاین من</a>'
            '<a class="btn" href="/v23/portal">پرونده آموزشی و نمرات</a>'
            '<a class="btn" href="/course-selection">انتخاب دروس</a></div>'
        )
        return page("داشبورد دانش‌آموز", content)
    result = _v30_home_for_v31()
    if role == "دبیر":
        marker = '<a class="btn" href="/teacher/attendance">حضور و غیاب</a>'
        if marker not in result and "/teacher/attendance" not in result:
            result = result.replace(
                '</div>',
                '<a class="btn green" href="/teacher/attendance">حضور و غیاب و انتخاب کلاس</a></div>',
                1
            )
        if marker in result and "/teacher/notifications" not in result:
            result = result.replace(
                marker,
                marker + '<a class="btn green" href="/teacher/notifications">دریافت اطلاعیه‌های مدرسه</a>',
                1
            )
    if role == "مدیر":
        marker = '<a class="btn" href="/teachers">مدیریت دبیران</a>'
        shortcut = (
            marker +
            '<a class="btn green" href="/manager/teacher-subjects">'
            'اختصاص درس و کلاس به دبیران</a>'
        )
        if marker in result and "/manager/teacher-subjects" not in result:
            result = result.replace(marker, shortcut, 1)
    return result

app.view_functions["home"] = v31_home


# در فهرست مدیریت دبیران نیز پیوند مستقیم و آشکار به فرم تخصیص قرار می‌گیرد.
_v30_teachers_for_v31 = app.view_functions["teachers"]

def v31_teachers():
    result = _v30_teachers_for_v31()
    marker = '<div class="card"><h3>ثبت دبیر یا نیروی جدید</h3>'
    shortcut = (
        '<div class="card"><h3>تخصیص درس و کلاس به دبیران</h3>'
        '<p>مدیر می‌تواند برای هر دبیر، پایه، کلاس و درس مربوط را تعیین کند.</p>'
        '<a class="btn green" href="/manager/teacher-subjects">'
        'ورود به بخش اختصاص درس و کلاس</a></div>' + marker
    )
    if marker in result and "ورود به بخش اختصاص درس و کلاس" not in result:
        result = result.replace(marker, shortcut, 1)
    return result

app.view_functions["teachers"] = v31_teachers

# ==================== پایان اصلاحات نسخه ۳۴ ====================


# نسخه ۳۷: حضور و غیاب دبیر با فهرست کشویی کلاس‌های تخصیص‌یافته و کنترل دسترسی یکسان در ذخیره و پیامک.


# نسخه ۳۷: اصلاح نمایش کلاس‌های حضور و غیاب با اولویت teacher_id و پشتیبانی امن از رکوردهای قدیمی بر اساس نام دبیر و تخصیص درس/پایه.


# نسخه ۳۷: حضور و غیاب مستقیماً از تخصیص پایه/درس دبیر ساخته می‌شود؛ ساخت کلاس آنلاین دیگر پیش‌نیاز نیست. گروه‌های داخلی از فهرست کلاس‌های آنلاین مخفی هستند.


# نسخه ۴۰: اصلاح رویداد Paste در فرم ثبت گروهی نمرات و حفظ سازگاری با نسخه ۳۸.


# ====================== امکانات نسخه ۴۵: تکالیف و ثبت انفرادی ======================

def ensure_homework_table(con):
    """ساخت جدول تکالیف بدون تغییر یا حذف داده‌های موجود مدرسه."""
    con.execute("""CREATE TABLE IF NOT EXISTS teacher_homework(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        teacher_id INTEGER NOT NULL,
        teacher_user_id INTEGER NOT NULL,
        grade TEXT NOT NULL,
        subject TEXT NOT NULL,
        title TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        due_date TEXT DEFAULT '',
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(teacher_id) REFERENCES teachers(id) ON DELETE CASCADE,
        FOREIGN KEY(teacher_user_id) REFERENCES users(id) ON DELETE CASCADE
    )""")
    con.execute("CREATE INDEX IF NOT EXISTS idx_teacher_homework_grade ON teacher_homework(grade, subject, id)")


@app.route("/teacher/homework", methods=["GET", "POST"])
def teacher_homework():
    """ثبت و مدیریت تکالیف فقط برای درس‌ها و پایه‌های اختصاص‌یافته به دبیر جاری."""
    if (session.get("role") or "").strip() != "دبیر":
        abort(403)
    con = connect()
    try:
        ensure_homework_table(con)
        teacher = resolve_teacher_for_user(con, session.get("user_id"))
        if not teacher:
            return page("مدیریت تکالیف دبیر", '<div class="card notice">حساب دبیر به پرونده پرسنلی متصل نیست. مدیر باید اتصال حساب و پرونده دبیر را بررسی کند.</div>' + back("/")), 400
        assignments = con.execute(
            "SELECT grade,subject FROM teacher_subject_assignments WHERE teacher_id=? ORDER BY grade,subject",
            (teacher["id"],)
        ).fetchall()
        error = ""
        if request.method == "POST":
            grade = val("grade")
            subject = val("subject")
            title = val("title")[:160]
            description = val("description")[:4000]
            due_date_raw = val("due_date")
            assigned = any(a["grade"] == grade and a["subject"] == subject for a in assignments)
            if not assigned:
                error = "پایه و درس انتخاب‌شده در فهرست تخصیص‌های شما نیست."
            elif not title:
                error = "عنوان تکلیف الزامی است."
            else:
                due_date = ""
                if due_date_raw:
                    try:
                        due_date = shamsi_to_gregorian(due_date_raw)
                    except (ValueError, TypeError, OverflowError):
                        error = "تاریخ تحویل معتبر نیست؛ نمونه: ۱۴۰۵/۰۹/۲۵"
                if not error:
                    con.execute("""INSERT INTO teacher_homework
                        (teacher_id,teacher_user_id,grade,subject,title,description,due_date)
                        VALUES(?,?,?,?,?,?,?)""",
                        (teacher["id"], session["user_id"], grade, subject, title, description, due_date))
                    con.commit()
                    return redirect(url_for("teacher_homework"))
        rows = con.execute("""SELECT id,grade,subject,title,description,due_date,created_at
            FROM teacher_homework WHERE teacher_id=? AND teacher_user_id=? ORDER BY id DESC LIMIT 200""",
            (teacher["id"], session["user_id"])).fetchall()
    finally:
        con.close()

    content = """
    <div class="card"><h3>ثبت تکلیف جدید</h3>
      <p>دبیر: {{ teacher_name }}</p>
      <p class="notice">تکلیف فقط برای دانش‌آموزان پایه انتخاب‌شده نمایش داده می‌شود. انتخاب درس محدود به تخصیص‌های مدیر است.</p>
      {% if error %}<p class="notice">{{ error }}</p>{% endif %}
      <form method="post">
        <label>پایه</label><select name="grade" required>
          <option value="">انتخاب پایه</option>
          {% for a in assignments %}<option value="{{ a['grade'] }}">{{ a['grade'] }} — {{ a['subject'] }}</option>{% endfor %}
        </select>
        <label>درس</label><select name="subject" required>
          <option value="">انتخاب درس</option>
          {% for a in assignments %}<option value="{{ a['subject'] }}" data-grade="{{ a['grade'] }}">{{ a['subject'] }} ({{ a['grade'] }})</option>{% endfor %}
        </select>
        <label>عنوان تکلیف</label><input name="title" maxlength="160" required>
        <label>شرح و دستورالعمل تکلیف</label><textarea name="description" maxlength="4000" placeholder="شرح تکلیف، صفحات کتاب یا تمرین‌ها"></textarea>
        <label>تاریخ تحویل (شمسی)</label><input name="due_date" placeholder="۱۴۰۵/۰۹/۲۵" inputmode="numeric">
        <button class="green" type="submit">ثبت و انتشار تکلیف</button>
      </form>
    </div>
    <script>
    (function(){
      const grade=document.querySelector('select[name="grade"]');
      const subject=document.querySelector('select[name="subject"]');
      function sync(){const g=grade.value;Array.from(subject.options).forEach(o=>{if(!o.value)return;o.hidden=!!g&&o.dataset.grade!==g;});if(subject.selectedOptions.length&&subject.selectedOptions[0].hidden)subject.value='';}
      grade.addEventListener('change',sync);sync();
    })();
    </script>
    <div class="card"><h3>تکالیف ثبت‌شده</h3><div class="tablebox"><table>
      <tr><th>پایه</th><th>درس</th><th>عنوان</th><th>شرح</th><th>تاریخ تحویل</th><th>عملیات</th></tr>
      {% for h in rows %}<tr><td>{{ h['grade'] }}</td><td>{{ h['subject'] }}</td><td>{{ h['title'] }}</td><td>{{ h['description'] or '—' }}</td><td>{{ to_shamsi(h['due_date']) or '—' }}</td>
      <td><form method="post" action="{{ url_for('teacher_delete_homework', homework_id=h['id']) }}" onsubmit="return confirm('این تکلیف حذف شود؟')"><button class="delete">حذف</button></form></td></tr>
      {% else %}<tr><td colspan="6">هنوز تکلیفی ثبت نکرده‌اید.</td></tr>{% endfor %}
    </table></div></div>""" + back("/")
    return page("مدیریت تکالیف دبیر", content, assignments=assignments, rows=rows,
                teacher_name=teacher["name"] or "", error=error, to_shamsi=to_shamsi)


@app.route("/teacher/homework/<int:homework_id>/delete", methods=["POST"])
def teacher_delete_homework(homework_id):
    if (session.get("role") or "").strip() != "دبیر":
        abort(403)
    con = connect()
    try:
        teacher = resolve_teacher_for_user(con, session.get("user_id"))
        if not teacher:
            abort(403)
        con.execute("DELETE FROM teacher_homework WHERE id=? AND teacher_id=? AND teacher_user_id=?",
                    (homework_id, teacher["id"], session["user_id"]))
        con.commit()
    finally:
        con.close()
    return redirect(url_for("teacher_homework"))


@app.route("/student/homework", methods=["GET"])
def student_homework():
    if (session.get("role") or "").strip() != "دانش‌آموز":
        abort(403)
    con = connect()
    try:
        ensure_homework_table(con)
        student = con.execute("""SELECT s.id,s.name,s.grade FROM user_student_links l
            JOIN students s ON s.id=l.student_id WHERE l.user_id=? LIMIT 1""",
            (session.get("user_id"),)).fetchone()
        rows = []
        if student and student["grade"]:
            rows = con.execute("""SELECT h.title,h.subject,h.grade,h.description,h.due_date,h.created_at,t.name teacher_name
                FROM teacher_homework h LEFT JOIN teachers t ON t.id=h.teacher_id
                WHERE h.grade=? ORDER BY h.id DESC LIMIT 200""", (student["grade"],)).fetchall()
    finally:
        con.close()
    if not student:
        return page("تکالیف من", '<div class="card notice">حساب کاربری شما هنوز به پرونده دانش‌آموزی متصل نشده است. لطفاً با مدیر مدرسه تماس بگیرید.</div>' + back("/"))
    content = """
    <div class="card"><h3>تکالیف پایه {{ student['grade'] or 'ثبت‌نشده' }}</h3><p>دانش‌آموز: {{ student['name'] }}</p>
    {% for h in rows %}<div class="card"><h3>{{ h['title'] }}</h3><p><b>درس:</b> {{ h['subject'] }} | <b>دبیر:</b> {{ h['teacher_name'] or '—' }}</p>
      <p>{{ h['description'] or 'شرحی ثبت نشده است.' }}</p><p><b>مهلت تحویل:</b> {{ to_shamsi(h['due_date']) or 'اعلام نشده' }}</p></div>
    {% else %}<p>هنوز تکلیفی برای پایه شما ثبت نشده است.</p>{% endfor %}</div>""" + back("/")
    return page("تکالیف من", content, student=student, rows=rows, to_shamsi=to_shamsi)


# اصلاح قطعی میان‌برهای داشبورد؛ این wrapper پس از تمام بازنویسی‌های قبلی home اجرا می‌شود.
_v44_previous_home = app.view_functions["home"]
def v44_home_menu():
    result = _v44_previous_home()
    role = (session.get("role") or "").strip()
    if role == "دبیر" and "/teacher/homework" not in result:
        anchor = '<a class="btn green" href="/teacher/grades">ثبت نمرات ماهانه دانش‌آموزان</a>'
        link = '<a class="btn green" href="/teacher/homework">مدیریت و ثبت تکالیف</a>'
        if anchor in result:
            result = result.replace(anchor, anchor + link, 1)
        else:
            result = result.replace('<div class="card"><h3>منوی اصلی</h3><div class="menu">',
                                    '<div class="card"><h3>منوی اصلی</h3><div class="menu">' + link, 1)
    elif role == "مدیر" and "/manager/students/add" not in result:
        anchor = '<a class="btn" href="/students">مدیریت دانش‌آموزان</a>'
        link = '<a class="btn green" href="/manager/students/add">ثبت انفرادی دانش‌آموز</a>'
        if anchor in result:
            result = result.replace(anchor, anchor + link, 1)
    elif role == "دانش‌آموز" and "/student/homework" not in result:
        anchor = '<a class="btn green" href="/student/online-classes">کلاس‌های آنلاین من</a>'
        link = '<a class="btn green" href="/student/homework">تکالیف من</a>'
        if anchor in result:
            result = result.replace(anchor, anchor + link, 1)
        else:
            result = result.replace('<div class="card"><h3>پنل اختصاصی',
                                    '<div class="card"><h3>پنل اختصاصی' + link, 1)
    return result
app.view_functions["home"] = v44_home_menu

# میان‌بر ثبت فردی در صفحه مدیریت دانش‌آموزان نیز در دسترس مدیر قرار می‌گیرد.
_v44_previous_students = app.view_functions["students"]
def v44_students_menu():
    result = _v44_previous_students()
    if (session.get("role") or "").strip() == "مدیر" and "/manager/students/add" not in result:
        result = result.replace('<div class="card"><h3>جستجو و فیلتر</h3>',
            '<div class="card"><h3>ثبت انفرادی دانش‌آموز</h3><a class="btn green" href="/manager/students/add">ورود به فرم ثبت انفرادی دانش‌آموز</a></div><div class="card"><h3>جستجو و فیلتر</h3>', 1)
    return result
app.view_functions["students"] = v44_students_menu

# ====================== پایان امکانات نسخه ۴۵ ======================

# میان‌بر ثبت انفرادی در صفحه «مدیریت مدیر» نیز نمایش داده می‌شود.
_v44_previous_manager = app.view_functions["manager"]
def v44_manager_menu():
    result = _v44_previous_manager()
    if (session.get("role") or "").strip() == "مدیر" and "ثبت انفرادی دانش‌آموز" not in result:
        marker = '<div class="card"><h3>ثبت و ویرایش مدیر</h3>'
        shortcut = ('<div class="card"><h3>ثبت انفرادی دانش‌آموز</h3>'
                    '<p>برای افزودن یک دانش‌آموز به‌صورت جداگانه از فرم زیر استفاده کنید.</p>'
                    '<a class="btn green" href="/manager/students/add">ورود به فرم ثبت انفرادی دانش‌آموز</a></div>')
        if marker in result:
            result = result.replace(marker, shortcut + marker, 1)
        else:
            result = shortcut + result
    return result
app.view_functions["manager"] = v44_manager_menu
