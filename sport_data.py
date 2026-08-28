#!/usr/bin/env python3
"""
Sport Data - local server.

Runs entirely on your own computer(s). No internet service, no Google
account needed. The database lives directly inside your shared Dropbox
folder when that folder is available on this computer, so both computers
naturally see the same data; otherwise it automatically falls back to a
file right next to this script. See DROPBOX_DIR below.

How to run (same on Windows and macOS):
    1. Install Python 3 if you don't have it (python.org/downloads).
    2. Open a terminal / command prompt in this folder.
    3. Run:  python3 sport_data.py   (Windows: python sport_data.py)
    4. Your browser opens automatically.
    5. Close the terminal window (or press Ctrl+C in it) when you're done.
    6. From your iPhone or other laptop: open the network address shown
       in the terminal (same Wi-Fi), no Python needed on that device.

No pip installs are required - everything used here is part of Python's
standard library.

IMPORTANT: only run this script on ONE computer at a time. Running it on
two computers at the exact same moment can make Dropbox create a
"conflicted copy" of the database and lose data - always fully close it
on one side before opening it on the other.

---------------------------------------------------------------------------
OPTION 2: Host it online for free, so it's always on - no computer needed
---------------------------------------------------------------------------
Instead of running this on a laptop, you can host this exact file on
PythonAnywhere's free tier. Your files (including the database) persist
there, unlike most other free hosts. Once it's hosted, every device -
Windows, Mac, iPhone, anywhere - just opens the same permanent web
address, no Dropbox syncing needed at all.

    1. Create a free account at https://www.pythonanywhere.com
    2. Go to the "Files" tab, create a new folder (e.g. "sportdata"),
       and upload this exact file into it.
    3. Go to the "Web" tab -> "Add a new web app" -> pick "Manual
       configuration" -> choose the newest Python version offered.
    4. Open the WSGI configuration file it links you to, delete
       everything in it, and replace it with these 3 lines (adjust the
       path/username to match yours):

           import sys
           sys.path.insert(0, '/home/YOUR_USERNAME/sportdata')
           from sport_data import application

    5. Back on the "Web" tab, click the green "Reload" button.
    6. Your app is now live at https://YOUR_USERNAME.pythonanywhere.com -
       open that on your phone, laptop, anywhere.

Note: on PythonAnywhere there is no Dropbox folder, so DB_SOURCE will
simply say "local" - that's fine and expected; "local" here just means
PythonAnywhere's own persistent storage, which every device connects to
over the internet, making it the single shared database for everyone.

---------------------------------------------------------------------------
OPTION 3: Host it on fly.io instead
---------------------------------------------------------------------------
This script needs NOTHING extra to run standalone on your laptop - fly.io
is entirely optional, and if you never touch the two small files below,
nothing about your normal local usage changes at all.

Two small extra files (shipped alongside this one, not required for local
use) tell fly.io how to run this same script in the cloud with persistent
storage on their free allowance:
  - Dockerfile   - just runs `python3 sport_data.py`, nothing else
  - fly.toml     - tells fly.io which port to use and to keep a small
                   persistent disk mounted at /data, so your database
                   survives restarts and redeploys

To deploy (after installing flyctl and running `fly auth login`):
    1. In the folder with all three files, run:  fly launch
       (say NO if it asks to auto-generate a Dockerfile - you already have one;
        pick a region near you; say NO to a Postgres/Redis database)
    2. Create the persistent volume once:
           fly volumes create sportdata_volume --size 1
    3. Edit fly.toml: change "app" at the top to the name fly.io gave you.
    4. Deploy:  fly deploy
    5. Your app is now live at https://YOUR-APP-NAME.fly.dev - open that
       on your phone, laptop, anywhere.

Exactly like the PythonAnywhere option, once hosted this way there is no
Dropbox folder on the server, so DB_SOURCE will say "local" - meaning
fly.io's own persistent volume, which every device reaches over the
internet as the single shared database.
"""

import json
import os
import sqlite3
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_PORT = 8765

# ---------------------------------------------------------------------------
# Database location - Dropbox first, this computer's own folder as fallback
# ---------------------------------------------------------------------------
# On startup the app picks ONE of these two files to actually read and write
# (the "live" database), preferring Dropbox so both computers naturally stay
# in sync:
#   1. It looks for a "Sport Data" folder inside your Dropbox, auto-detected
#      from your home folder - this works the same on Windows and macOS
#      without editing anything, since each OS has its own home folder
#      that this script finds automatically.
#   2. If no Dropbox folder is found on this computer, the live database
#      falls back to a file right next to this script instead, so the app
#      still works.
# After every save, the app ALSO copies the live file over to the OTHER
# location as a mirror - so a copy always exists in both places, and it's
# always the SAME one file getting updated, never a new one. The app shows
# which one it's actually using at the top of the page and in this
# terminal, so you always know what you're looking at.
#
# If your Dropbox folder isn't found automatically (e.g. it's installed in
# a non-default location), set DROPBOX_DIR_OVERRIDE below, for example:
#   DROPBOX_DIR_OVERRIDE = r"D:\Dropbox\Sport Data"          (Windows)
#   DROPBOX_DIR_OVERRIDE = "/Users/YourName/Dropbox/Sport Data"  (macOS)
DROPBOX_DIR_OVERRIDE = None

def find_dropbox_dir():
    """Look for a 'Sport Data' folder inside common Dropbox locations under
    this computer's own home folder - works the same on Windows and macOS
    since os.path.expanduser resolves the correct home folder on each."""
    if DROPBOX_DIR_OVERRIDE:
        return DROPBOX_DIR_OVERRIDE
    home = os.path.expanduser("~")
    candidates = [
        os.path.join(home, "Dropbox", "Sport Data"),
        os.path.join(home, "Dropbox (Personal)", "Sport Data"),
        os.path.join(home, "Dropbox (Business)", "Sport Data"),
    ]
    for c in candidates:
        try:
            if os.path.isdir(c):
                return c
        except Exception:
            pass
    # Not found yet (e.g. very first run before the folder was ever visited) -
    # default to the first candidate; resolve_live_db() below still falls
    # back to the local file if this path truly doesn't exist.
    return candidates[0]

DROPBOX_DIR = find_dropbox_dir()
LOCAL_DIR = os.environ.get("SPORTDATA_DIR", BASE_DIR)  # override lets a persistent volume (e.g. on fly.io) be used instead

DROPBOX_DB_PATH = os.path.join(DROPBOX_DIR, "sportdata.db")
LOCAL_DB_PATH = os.path.join(LOCAL_DIR, "sportdata.db")


def resolve_live_db():
    """Decide once, at startup, which file is the live database."""
    try:
        if os.path.isdir(DROPBOX_DIR):
            return DROPBOX_DB_PATH, "dropbox"
    except Exception:
        pass
    return LOCAL_DB_PATH, "local"


DB_PATH, DB_SOURCE = resolve_live_db()
MIRROR_PATH = LOCAL_DB_PATH if DB_SOURCE == "dropbox" else DROPBOX_DB_PATH

# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------

def get_conn():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 8000")  # wait instead of failing if briefly locked (e.g. antivirus/Dropbox scan)
    return conn




def init_db():
    conn = get_conn()
    try:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS profiles (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                created_at TEXT
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS workouts (
                id TEXT PRIMARY KEY,
                profile_id TEXT NOT NULL,
                sport TEXT NOT NULL,
                jy INTEGER, jm INTEGER, jd INTEGER, day_num INTEGER,
                location TEXT, origin TEXT, destination TEXT,
                distance REAL, elevation REAL,
                duration_sec INTEGER, rest_sec INTEGER,
                calories REAL,
                notes TEXT,
                created_at TEXT,
                FOREIGN KEY(profile_id) REFERENCES profiles(id) ON DELETE CASCADE
            )
        """)
        conn.commit()
        # Migration: older databases created before the Notes feature won't
        # have this column yet - add it in place without touching any data.
        existing_cols = [r["name"] for r in conn.execute("PRAGMA table_info(workouts)").fetchall()]
        if "notes" not in existing_cols:
            conn.execute("ALTER TABLE workouts ADD COLUMN notes TEXT")
            conn.commit()
    finally:
        conn.close()


# Run once at import time (not only inside main()) so the tables exist
# whether this file is run directly (python3 sport_data.py) OR imported as
# a WSGI module by a host like PythonAnywhere, which never calls main().
init_db()


def row_to_profile(row):
    return {"id": row["id"], "name": row["name"], "createdAt": row["created_at"]}


def row_to_workout(row):
    d = {
        "id": row["id"], "profileId": row["profile_id"], "sport": row["sport"],
        "jy": row["jy"], "jm": row["jm"], "jd": row["jd"], "dayNum": row["day_num"],
        "durationSec": row["duration_sec"], "calories": row["calories"],
        "createdAt": row["created_at"],
    }
    if row["location"] is not None:
        d["location"] = row["location"]
    if row["origin"] is not None:
        d["origin"] = row["origin"]
    if row["destination"] is not None:
        d["destination"] = row["destination"]
    if row["distance"] is not None:
        d["distance"] = row["distance"]
    if row["elevation"] is not None:
        d["elevation"] = row["elevation"]
    if row["rest_sec"] is not None:
        d["restSec"] = row["rest_sec"]
    if row["notes"]:
        d["notes"] = row["notes"]
    return d


def list_profiles():
    conn = get_conn()
    try:
        rows = conn.execute("SELECT * FROM profiles ORDER BY created_at").fetchall()
        return [row_to_profile(r) for r in rows]
    finally:
        conn.close()


def upsert_profile(p):
    conn = get_conn()
    try:
        conn.execute(
            "INSERT INTO profiles (id, name, created_at) VALUES (?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET name=excluded.name",
            (p["id"], p["name"], p.get("createdAt"))
        )
        conn.commit()
    finally:
        conn.close()


def delete_profile(profile_id):
    conn = get_conn()
    try:
        conn.execute("DELETE FROM workouts WHERE profile_id = ?", (profile_id,))
        conn.execute("DELETE FROM profiles WHERE id = ?", (profile_id,))
        conn.commit()
    finally:
        conn.close()


def list_workouts():
    conn = get_conn()
    try:
        rows = conn.execute("SELECT * FROM workouts").fetchall()
        return [row_to_workout(r) for r in rows]
    finally:
        conn.close()


def upsert_workout(w):
    conn = get_conn()
    try:
        conn.execute("""
            INSERT INTO workouts
                (id, profile_id, sport, jy, jm, jd, day_num, location, origin,
                 destination, distance, elevation, duration_sec, rest_sec, calories, notes, created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET
                sport=excluded.sport, jy=excluded.jy, jm=excluded.jm, jd=excluded.jd,
                day_num=excluded.day_num, location=excluded.location, origin=excluded.origin,
                destination=excluded.destination, distance=excluded.distance,
                elevation=excluded.elevation, duration_sec=excluded.duration_sec,
                rest_sec=excluded.rest_sec, calories=excluded.calories, notes=excluded.notes
        """, (
            w["id"], w["profileId"], w["sport"], w.get("jy"), w.get("jm"), w.get("jd"),
            w.get("dayNum"), w.get("location"), w.get("origin"), w.get("destination"),
            w.get("distance"), w.get("elevation"), w.get("durationSec"), w.get("restSec"),
            w.get("calories"), w.get("notes"), w.get("createdAt"),
        ))
        conn.commit()
    finally:
        conn.close()


def delete_workout(workout_id):
    conn = get_conn()
    try:
        conn.execute("DELETE FROM workouts WHERE id = ?", (workout_id,))
        conn.commit()
    finally:
        conn.close()


def build_xlsx_bytes(headers, rows):
    """Build a minimal but valid single-sheet .xlsx file, using only the
    Python standard library (zipfile + hand-written OOXML/XML). No pip
    installs required."""
    import io
    import zipfile
    from xml.sax.saxutils import escape

    def col_letter(idx):
        idx += 1
        letters = ""
        while idx > 0:
            idx, rem = divmod(idx - 1, 26)
            letters = chr(65 + rem) + letters
        return letters

    def cell_xml(col_idx, row_idx, value):
        ref = col_letter(col_idx) + str(row_idx)
        if isinstance(value, bool):
            text = escape(str(value))
            return '<c r="%s" t="inlineStr"><is><t xml:space="preserve">%s</t></is></c>' % (ref, text)
        if isinstance(value, (int, float)):
            return '<c r="%s"><v>%s</v></c>' % (ref, value)
        text = escape("" if value is None else str(value))
        return '<c r="%s" t="inlineStr"><is><t xml:space="preserve">%s</t></is></c>' % (ref, text)

    sheet_rows = []
    header_cells = "".join(cell_xml(i, 1, h) for i, h in enumerate(headers))
    sheet_rows.append('<row r="1">%s</row>' % header_cells)
    for r_i, row in enumerate(rows, start=2):
        cells = "".join(cell_xml(i, r_i, row.get(h, "")) for i, h in enumerate(headers))
        sheet_rows.append('<row r="%d">%s</row>' % (r_i, cells))

    dim_end = col_letter(max(0, len(headers) - 1)) + str(max(1, len(rows) + 1))
    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<dimension ref="A1:%s"/>'
        '<sheetData>%s</sheetData>'
        '</worksheet>'
    ) % (dim_end, "".join(sheet_rows))

    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        '</Types>'
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        '</Relationships>'
    )
    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="Sport Data" sheetId="1" r:id="rId1"/></sheets>'
        '</workbook>'
    )
    workbook_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        '</Relationships>'
    )
    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<fonts count="1"><font><sz val="11"/><name val="Calibri"/></font></fonts>'
        '<fills count="1"><fill><patternFill patternType="none"/></fill></fills>'
        '<borders count="1"><border/></borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/></cellXfs>'
        '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
        '</styleSheet>'
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", content_types)
        z.writestr("_rels/.rels", root_rels)
        z.writestr("xl/workbook.xml", workbook_xml)
        z.writestr("xl/_rels/workbook.xml.rels", workbook_rels)
        z.writestr("xl/styles.xml", styles_xml)
        z.writestr("xl/worksheets/sheet1.xml", sheet_xml)
    return buf.getvalue()


def bulk_import(profiles, workouts):
    for p in profiles:
        upsert_profile(p)
    for w in workouts:
        upsert_workout(w)


def run_backup():
    """Mirror the live DB to the OTHER location (Dropbox<->local), best
    effort. A mirror failure (e.g. Dropbox folder briefly unavailable)
    must never break the request that triggered it."""
    if not MIRROR_PATH:
        return
    try:
        import shutil
        os.makedirs(os.path.dirname(MIRROR_PATH), exist_ok=True)
        shutil.copy2(DB_PATH, MIRROR_PATH)
    except Exception as e:
        print("Mirror copy skipped (non-fatal):", e)


def _replace_with_retry(src, dst, attempts=5, delay=0.3):
    """os.replace can transiently fail on Windows if another handle briefly
    has the destination open (e.g. antivirus, Dropbox). Retry a few times
    instead of failing the whole upload."""
    last_err = None
    for _ in range(attempts):
        try:
            os.replace(src, dst)
            return
        except OSError as e:
            last_err = e
            time.sleep(delay)
    raise last_err


# ---------------------------------------------------------------------------
# HTTP server
# ---------------------------------------------------------------------------

INDEX_HTML = """<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1">
<title>Sport Data</title>
<style>
  :root{
    --bg:#0E1512; --surface:#161F1B; --surface-2:#1D2822; --surface-3:#243128; --line:#2A362F;
    --text:#EDEAE2; --text-dim:#93A199; --text-dim2:#6B786F;
    --run:#C9F31D; --walk:#7FD858; --hike:#E8A33D; --gym:#E85D4E; --swim:#35C2C1;
    --run-bg: rgba(201,243,29,0.10); --walk-bg: rgba(127,216,88,0.10); --hike-bg: rgba(232,163,61,0.10);
    --gym-bg: rgba(232,93,78,0.10); --swim-bg: rgba(53,194,193,0.10);
  }
  *{box-sizing:border-box;}
  html,body{margin:0;padding:0;background:var(--bg);}
  body{
    direction:ltr;text-align:left;color:var(--text);
    font-family:-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;
    font-size:15px;line-height:1.45;
    -webkit-font-smoothing:antialiased;
  }
  .wt-mono{font-family:'SFMono-Regular',Consolas,'Liberation Mono',Menlo,monospace;}
  .wt-wrap{max-width:1800px;margin:0 auto;padding:22px 28px 60px;}

  .wt-header-row{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:14px;flex-wrap:wrap;}
  .wt-title{font-weight:900;font-size:28px;letter-spacing:-0.03em;display:flex;align-items:center;gap:11px;}
  .wt-header-row{padding-bottom:14px;border-bottom:2px solid transparent;border-image:linear-gradient(90deg,var(--run),var(--swim),var(--hike),var(--gym)) 1;}
  .wt-title .dot{width:10px;height:10px;border-radius:50%;box-shadow:0 0 12px currentColor;}
  .wt-title .dot.on{background:var(--run);color:var(--run);}
  .wt-title .dot.off{background:var(--gym);color:var(--gym);}
  .wt-conn-label{font-size:11px;font-weight:700;color:var(--text-dim);}
  .wt-backup-row{display:flex;gap:8px;flex-wrap:wrap;}
  .wt-btn-refresh{border-color:var(--run);color:var(--run);font-weight:700;}
  .wt-btn-refresh:hover{background:var(--run-bg);}
  .wt-btn-refresh:disabled{opacity:0.6;cursor:default;}

  .wt-period-row{display:flex;align-items:center;gap:8px;margin-bottom:12px;flex-wrap:wrap;}
  .wt-period-label{font-size:12px;color:var(--text-dim);font-weight:700;margin-right:4px;}
  .wt-p-chip{padding:6px 14px;border-radius:100px;border:1px solid var(--line);background:var(--surface);font-size:12.5px;font-weight:700;color:var(--text-dim);cursor:pointer;}
  .wt-p-chip.active{background:var(--text);color:#0E1512;border-color:transparent;}
  .wt-custom-range{display:none;align-items:center;gap:10px;background:var(--surface);border:1px solid var(--line);border-radius:12px;padding:10px 12px;margin-bottom:12px;flex-wrap:wrap;}
  .wt-custom-range.open{display:flex;}

  .wt-widgets{display:grid;grid-template-columns:repeat(5,1fr);gap:10px;margin-bottom:22px;}
  @media (max-width:1100px){.wt-widgets{grid-template-columns:repeat(2,1fr);}}
  @media (max-width:560px){.wt-widgets{grid-template-columns:1fr;}}
  .wt-widget{background:var(--surface);border:1px solid var(--line);border-radius:18px;padding:16px;border-top:4px solid var(--line);box-shadow:0 4px 14px rgba(0,0,0,0.18);transition:transform .15s ease,box-shadow .15s ease;}
  .wt-widget:hover{transform:translateY(-2px);box-shadow:0 10px 24px rgba(0,0,0,0.28);}
  .wt-widget.running{border-top-color:var(--run);} .wt-widget.walking{border-top-color:var(--walk);}
  .wt-widget.hiking{border-top-color:var(--hike);} .wt-widget.gym{border-top-color:var(--gym);} .wt-widget.swimming{border-top-color:var(--swim);}
  .wt-widget-head{display:flex;align-items:center;gap:8px;font-weight:800;font-size:15.5px;margin-bottom:12px;}
  .wt-widget.running .wt-widget-head{color:var(--run);} .wt-widget.walking .wt-widget-head{color:var(--walk);}
  .wt-widget.hiking .wt-widget-head{color:var(--hike);} .wt-widget.gym .wt-widget-head{color:var(--gym);} .wt-widget.swimming .wt-widget-head{color:var(--swim);}
  .wt-wrow{display:flex;justify-content:space-between;align-items:baseline;padding:5px 0;font-size:13.5px;color:var(--text-dim);}
  .wt-wrow b{font-weight:800;font-size:16px;color:var(--text);}
  .wt-widget-chart-wrap{margin-top:10px;padding-top:8px;border-top:1px solid var(--line);}
  .wt-widget-chart{width:100%;display:block;}
  .wt-chart-labels{display:flex;justify-content:space-between;margin-top:2px;}
  .wt-chart-caption{font-size:10px;color:var(--text-dim2);text-align:center;margin-top:4px;text-transform:uppercase;letter-spacing:0.03em;}
  .wt-chart-labels span{font-size:9px;color:var(--text-dim2);text-transform:uppercase;letter-spacing:0.03em;}

  .wt-controls{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:12px;background:var(--surface);border:1px solid var(--line);border-radius:14px;padding:12px;}
  .wt-select, .wt-input, .wt-btn{background:var(--surface-2);border:1px solid var(--line);color:var(--text);border-radius:11px;padding:0 12px;height:40px;box-sizing:border-box;font-family:inherit;font-size:14.5px;outline:none;line-height:38px;transition:border-color .12s ease;}
  .wt-select{-webkit-appearance:menulist;appearance:menulist;}
  .wt-select{cursor:pointer;}
  .wt-select:focus, .wt-input:focus{border-color:var(--run);}
  .wt-btn{cursor:pointer;font-weight:700;background:var(--surface-3);display:inline-flex;align-items:center;justify-content:center;gap:4px;line-height:1;white-space:nowrap;}
  .wt-btn:hover{border-color:var(--text-dim);}
  .wt-btn-sm{padding:7px 11px;font-size:12px;border-radius:9px;}
  .wt-btn-primary{background:var(--run);color:#0E1512;border:none;font-weight:800;padding:0 20px;box-shadow:0 4px 14px rgba(201,243,29,0.25);}
  .wt-btn-primary:hover{filter:brightness(1.08);transform:translateY(-1px);}
  .wt-btn-primary:active{transform:translateY(0);}
  .wt-btn-danger{background:var(--gym-bg);border:1px solid var(--gym);color:var(--gym);font-weight:700;}
  .wt-btn-danger:hover{filter:brightness(1.15);}
  .wt-inline-add{display:none;align-items:center;gap:6px;}
  .wt-inline-add.open{display:flex;}
  .wt-spacer{flex:1;}

  .wt-fields{background:var(--surface);border:1px solid var(--line);border-radius:14px;padding:16px;margin-bottom:22px;}
  .wt-fields-title{font-size:13px;font-weight:800;margin-bottom:12px;display:flex;align-items:center;gap:8px;justify-content:space-between;}
  .wt-edit-badge{background:var(--hike-bg);color:var(--hike);font-size:11px;font-weight:800;padding:3px 10px;border-radius:100px;}
  /* Each field is a genuinely independent flex column that wraps onto a
     new line whenever the row runs out of width - unlike a CSS-grid with
     shared row-tracks, this can NEVER force content to overflow past the
     card's edge (which is exactly what happened before with sport forms
     that have many fields, like Hiking). Every field still reserves the
     same sub-label slot height (real Year/Month/Day or Hour/Min/Sec, or
     an empty spacer) so fields that share a line still line up cleanly. */
  .wt-fields-grid{display:flex;flex-wrap:wrap;gap:14px 20px;align-items:flex-start;}
  .wt-fgi{display:flex;flex-direction:column;gap:6px;flex:0 1 150px;min-width:150px;}
  .wt-fgi.wide{flex-basis:320px;min-width:320px;}
  .wt-fg-r1{font-size:11px;color:var(--text-dim);font-weight:600;text-transform:uppercase;letter-spacing:0.03em;}
  .wt-fg-r2{min-height:14px;}
  .wt-fg-r3 > input, .wt-fg-r3 > .wt-pace-preview{width:100%;}
  .wt-subrow{display:flex;gap:6px;}
  .wt-subrow span{font-size:9.5px;line-height:14px;color:var(--text-dim2);text-transform:uppercase;letter-spacing:0.04em;display:block;}
  .wt-subrow.duration-row span{text-align:center;}
  .wt-subrow.date-row > *:nth-child(1){width:88px;}
  .wt-subrow.date-row > *:nth-child(2){width:144px;}
  .wt-subrow.date-row > *:nth-child(3){width:70px;}
  .wt-subrow.duration-row > *{width:74px;}
  @media (max-width:640px){
    .wt-fgi, .wt-fgi.wide{min-width:100%;}
  }
  .wt-weekday-tag{font-size:11px;color:var(--run);font-weight:700;margin-top:4px;}
  .wt-dup-row{display:flex;flex-wrap:wrap;gap:14px;padding-top:4px;}
  .wt-dup-check{display:flex;align-items:center;gap:6px;font-size:13px;color:var(--text);cursor:pointer;}
  .wt-dup-check input{width:16px;height:16px;accent-color:var(--run);cursor:pointer;}
  .wt-fg{display:flex;flex-direction:column;gap:6px;min-width:120px;}
  .wt-fg label{font-size:11px;color:var(--text-dim);font-weight:600;text-transform:uppercase;letter-spacing:0.03em;}
  .wt-date-selects{display:flex;gap:6px;}
  .wt-date-col{display:flex;flex-direction:column;gap:4px;}
  .wt-date-col span{font-size:9.5px;color:var(--text-dim2);text-transform:uppercase;letter-spacing:0.04em;}
  .wt-date-col select{width:100%;}
  .wt-date-col.year select{width:88px;}
  .wt-date-col.month select{width:144px;}
  .wt-date-col.day select{width:70px;}
  .wt-weekday-tag{font-size:11px;color:var(--run);font-weight:700;margin-top:4px;}
  .wt-duration-selects{display:flex;gap:6px;}
  .wt-duration-col{display:flex;flex-direction:column;gap:4px;}
  .wt-duration-col span{font-size:9.5px;color:var(--text-dim2);text-transform:uppercase;letter-spacing:0.04em;text-align:center;}
  .wt-duration-col select{width:74px;text-align:center;}
  .wt-pace-preview{font-size:13px;color:var(--run);margin-top:4px;}
  .wt-fg input{min-width:140px;}

  .wt-section-label{font-size:13px;color:var(--text-dim);font-weight:800;margin:18px 0 10px;text-transform:uppercase;letter-spacing:0.05em;}
  .wt-table-controls{display:flex;align-items:center;gap:8px;margin-bottom:10px;flex-wrap:wrap;}
  .wt-table-controls .wt-input{min-width:260px;}
  .wt-table-wrap{background:var(--surface);border:1px solid var(--line);border-radius:14px;overflow-x:auto;}
  table.wt-table{width:100%;border-collapse:collapse;min-width:1080px;}
  table.wt-table th{position:sticky;top:0;background:var(--surface-3);color:var(--text-dim);font-size:11.5px;font-weight:800;padding:11px 9px;text-align:left;cursor:pointer;white-space:nowrap;user-select:none;border-bottom:1px solid var(--line);text-transform:uppercase;letter-spacing:0.04em;}
  table.wt-table th:hover{color:var(--text);}
  table.wt-table th .arrow{font-size:9px;margin-left:3px;color:var(--run);}
  table.wt-table td{padding:11px 9px;font-size:13.5px;border-bottom:1px solid var(--line);white-space:nowrap;}
  table.wt-table tr:last-child td{border-bottom:none;}
  table.wt-table tr:hover td{background:var(--surface-2);}
  table.wt-table tr.selected td{background:rgba(201,243,29,0.05);}
  .wt-sport-tag{display:inline-flex;align-items:center;gap:5px;font-weight:700;font-size:11px;padding:3px 9px;border-radius:100px;}
  .wt-sport-tag.running{background:var(--run-bg);color:var(--run);} .wt-sport-tag.walking{background:var(--walk-bg);color:var(--walk);}
  .wt-sport-tag.hiking{background:var(--hike-bg);color:var(--hike);} .wt-sport-tag.gym{background:var(--gym-bg);color:var(--gym);} .wt-sport-tag.swimming{background:var(--swim-bg);color:var(--swim);}
  .wt-icon-btn{background:none;border:1px solid var(--line);color:var(--text-dim);cursor:pointer;font-size:12px;padding:4px 8px;border-radius:7px;margin-left:4px;}
  .wt-icon-btn:hover{color:var(--text);border-color:var(--text-dim);}
  .wt-icon-btn.del:hover{color:var(--gym);border-color:var(--gym);}
  .wt-icon-btn.edit:hover{color:var(--hike);border-color:var(--hike);}
  .wt-profile-group{display:flex;align-items:center;gap:6px;}
  .wt-profile-del{height:38px;width:38px;padding:0;font-size:15px;display:flex;align-items:center;justify-content:center;margin-left:0;}
  .wt-empty-row td{text-align:center;padding:40px;color:var(--text-dim);}

  .wt-loading{text-align:center;padding:80px 20px;color:var(--text-dim);font-size:13px;}
  .wt-no-profile{text-align:center;padding:60px 20px;color:var(--text-dim);}
  .wt-no-profile .big{font-size:34px;margin-bottom:10px;}
  .wt-shared-note{font-size:11px;color:var(--text-dim2);margin-bottom:14px;background:var(--surface-2);border:1px solid var(--line);border-radius:10px;padding:8px 12px;}

  .wt-toast{position:fixed;bottom:18px;left:50%;transform:translateX(-50%);background:#3A1F1C;border:1px solid var(--gym);color:#FFD9D2;padding:12px 18px;border-radius:12px;font-size:13px;max-width:90vw;box-shadow:0 8px 24px rgba(0,0,0,0.4);z-index:999;}

  .wt-modal-overlay{position:fixed;inset:0;background:rgba(6,10,8,0.72);display:flex;align-items:center;justify-content:center;z-index:1000;padding:20px;}
  .wt-modal{background:var(--surface);border:1px solid var(--line);border-radius:16px;padding:20px;max-width:520px;width:100%;max-height:80vh;display:flex;flex-direction:column;gap:12px;box-shadow:0 20px 60px rgba(0,0,0,0.5);}
  .wt-modal-title{font-size:16px;font-weight:800;display:flex;justify-content:space-between;align-items:center;}
  .wt-modal-close{background:none;border:none;color:var(--text-dim);font-size:18px;cursor:pointer;line-height:1;}
  .wt-modal-close:hover{color:var(--text);}
  .wt-modal textarea{width:100%;min-height:160px;background:var(--surface-2);border:1px solid var(--line);color:var(--text);border-radius:10px;padding:12px;font-family:inherit;font-size:14px;line-height:1.6;resize:vertical;outline:none;}
  .wt-modal textarea:focus{border-color:var(--run);}
  .wt-modal-view-text{white-space:pre-wrap;word-break:break-word;font-size:14px;line-height:1.7;color:var(--text);max-height:50vh;overflow-y:auto;padding-right:4px;}
  .wt-modal-actions{display:flex;justify-content:flex-end;gap:8px;}
  .wt-notes-icon-btn{background:none;border:1px solid var(--line);color:var(--hike);cursor:pointer;font-size:14px;padding:4px 9px;border-radius:7px;}
  .wt-notes-icon-btn:hover{border-color:var(--hike);}
  .wt-notes-icon-btn.empty{color:var(--text-dim2);}
  .wt-notes-cell{cursor:pointer;color:var(--text);display:inline-block;max-width:220px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;vertical-align:middle;border-bottom:1px dashed var(--text-dim2);}
  .wt-notes-cell:hover{color:var(--run);border-bottom-color:var(--run);}
  .wt-toast.info{background:#1C2E26;border-color:var(--run);color:#E4FFB0;}
</style>
</head>
<body>
<div class="wt-wrap" id="wt-app"><div class="wt-loading">Loading...</div></div>

<script>
(function(){
  /* ================= Jalali calendar (jalaali algorithm) ================= */
  function div(a,b){ return ~~(a/b); }
  function mod(a,b){ return a - ~~(a/b)*b; }
  function jalCal(jy){
    var breaks=[-61,9,38,199,426,686,756,818,1111,1181,1210,1635,2060,2097,2192,2262,2324,2394,2456,3178];
    var bl=breaks.length, gy=jy+621, leapJ=-14, jp=breaks[0], jm,jump,leap,n,i;
    for(i=1;i<bl;i+=1){ jm=breaks[i]; jump=jm-jp; if(jy<jm) break; leapJ=leapJ+div(jump,33)*8+div(mod(jump,33),4); jp=jm; }
    n=jy-jp;
    leapJ=leapJ+div(n,33)*8+div(mod(n,33)+3,4);
    if(mod(jump,33)===4 && jump-n===4) leapJ+=1;
    var leapG=div(gy,4)-div((div(gy,100)+1)*3,4)-150;
    var march=20+leapJ-leapG;
    if(jump-n<6) n=n-jump+div(jump,33)*33;
    leap=mod(mod(n+1,33)-1,4);
    if(leap===-1) leap=4;
    return {leap:leap, gy:gy, march:march};
  }
  function g2d(gy,gm,gd){
    var d=div((gy+div(gm-8,6)+100100)*1461,4)+div(153*mod(gm+9,12)+2,5)+gd-34840408;
    d=d-div(div(gy+100100+div(gm-8,6),100)*3,4)+752;
    return d;
  }
  function d2g(jdn){
    var j,i,gd,gm,gy;
    j=4*jdn+139361631;
    j=j+div(div(4*jdn+183187720,146097)*3,4)*4-3908;
    i=div(mod(j,1461),4)*5+308;
    gd=div(mod(i,153),5)+1; gm=mod(div(i,153),12)+1; gy=div(j,1461)-100100+div(8-gm,6);
    return {gy:gy,gm:gm,gd:gd};
  }
  function j2d(jy,jm,jd){ var r=jalCal(jy); return g2d(r.gy,3,r.march)+(jm-1)*31-div(jm,7)*(jm-7)+jd-1; }
  function d2j(jdn){
    var gy=d2g(jdn).gy, jy=gy-621, r=jalCal(jy), jdn1f=g2d(gy,3,r.march), jd,jm,k;
    k=jdn-jdn1f;
    if(k>=0){ if(k<=185){ jm=1+div(k,31); jd=mod(k,31)+1; return {jy:jy,jm:jm,jd:jd}; } else k-=186; }
    else { jy-=1; k+=179; if(r.leap===1) k+=1; }
    jm=7+div(k,30); jd=mod(k,30)+1;
    return {jy:jy,jm:jm,jd:jd};
  }
  function toJalaali(gy,gm,gd){ return d2j(g2d(gy,gm,gd)); }
  function toGregorian(jy,jm,jd){ return d2g(j2d(jy,jm,jd)); }
  function isLeapJalaaliYear(jy){ return jalCal(jy).leap===0; }
  function daysInJalaliMonth(jy,jm){ if(jm<=6) return 31; if(jm<=11) return 30; return isLeapJalaaliYear(jy) ? 30 : 29; }
  var MONTH_NAMES=['Farvardin','Ordibehesht','Khordad','Tir','Mordad','Shahrivar','Mehr','Aban','Azar','Dey','Bahman','Esfand'];
  var WEEKDAY_BY_GETDAY=['Sunday','Monday','Tuesday','Wednesday','Thursday','Friday','Saturday'];
  function weekdayNameForJalali(jy,jm,jd){ var g=toGregorian(jy,jm,jd); var d=new Date(g.gy, g.gm-1, g.gd); return WEEKDAY_BY_GETDAY[d.getDay()]; }
  function todayJalali(){ var t=new Date(); return toJalaali(t.getFullYear(), t.getMonth()+1, t.getDate()); }

  /* ================= Sports config ================= */
  var SPORTS = {
    running:  {label:'Running',  icon:'🏃', color:'running',  hasLocation:true,  hasOD:false, hasDistance:'km', hasElevation:false, hasRest:false, hasPace:true},
    walking:  {label:'Walking',  icon:'🚶', color:'walking',  hasLocation:true,  hasOD:false, hasDistance:'km', hasElevation:false, hasRest:false, hasPace:true},
    hiking:   {label:'Hiking',   icon:'⛰️', color:'hiking',   hasLocation:false, hasOD:true,  hasDistance:'km', hasElevation:true,  hasRest:true,  hasPace:false},
    gym:      {label:'Gym',      icon:'🏋️', color:'gym',      hasLocation:false, hasOD:false, hasDistance:false,hasElevation:false, hasRest:false, hasPace:false},
    swimming: {label:'Swimming', icon:'🏊', color:'swimming', hasLocation:false, hasOD:false, hasDistance:'m',  hasElevation:false, hasRest:false, hasPace:false}
  };
  var SPORT_ORDER = ['running','walking','hiking','gym','swimming'];

  /* ================= State ================= */
  var profiles = [];
  var workouts = [];
  var currentProfileId = null;
  var currentPeriod = 'weekly'; // daily weekly monthly seasonal yearly custom
  var customFrom = null, customTo = null; // {jy,jm,jd} when period==='custom'
  var chartGranularity = 'week'; // day | week | month - independent of currentPeriod
  var chartMetric = 'sessions'; // sessions | duration | distance | elevation
  var formSport = 'running';
  var editingId = null;
  var pendingNoteText = '';
  var globalFilterText = '';
  var sortState = {key:'dayNum', dir:'desc'};
  var selectedIds = {};
  var loaded = false;
  var connected = false;
  var pollTimer = null;
  var dbStatus = null; // {source:'dropbox'|'local', path, mirrorPath}

  var app = document.getElementById('wt-app');
  function uid(){ return Date.now().toString(36)+Math.random().toString(36).slice(2,7); }
  function escapeHtml(s){ var d=document.createElement('div'); d.textContent=s||''; return d.innerHTML; }
  function pad2(n){ n=parseInt(n||0,10); return (n<10?'0':'')+n; }
  function fmtNum(n, decimals){
    n = Number(n)||0;
    if(decimals !== undefined){
      return n.toLocaleString('en-US', {minimumFractionDigits:decimals, maximumFractionDigits:decimals});
    }
    return n.toLocaleString('en-US');
  }

  /* ================= Toast / error surface ================= */
  function showToast(msg, kind){
    var toast = document.createElement('div');
    toast.className = 'wt-toast' + (kind==='info' ? ' info' : '');
    toast.textContent = msg;
    document.body.appendChild(toast);
    setTimeout(function(){ if(toast.parentNode) toast.parentNode.removeChild(toast); }, 4500);
  }

  /* ================= Generic modal (popup) ================= */
  function closeModal(){
    var ov = document.getElementById('wt-modal-overlay');
    if(ov && ov.parentNode) ov.parentNode.removeChild(ov);
  }
  function openNoteEditorModal(){
    closeModal();
    var ov = document.createElement('div');
    ov.className = 'wt-modal-overlay';
    ov.id = 'wt-modal-overlay';
    ov.innerHTML =
      '<div class="wt-modal">' +
        '<div class="wt-modal-title">📝 Notes<button class="wt-modal-close" id="wt-modal-close">✕</button></div>' +
        '<textarea id="wt-modal-textarea" placeholder="Anything you want to remember about this session...">'+escapeHtml(pendingNoteText)+'</textarea>' +
        '<div class="wt-modal-actions">' +
          '<button class="wt-btn wt-btn-sm" id="wt-modal-cancel">Cancel</button>' +
          '<button class="wt-btn-primary wt-btn-sm" id="wt-modal-save">Save Note</button>' +
        '</div>' +
      '</div>';
    document.body.appendChild(ov);
    ov.onclick = safe(function(e){ if(e.target === ov) closeModal(); });
    document.getElementById('wt-modal-close').onclick = safe(closeModal);
    document.getElementById('wt-modal-cancel').onclick = safe(closeModal);
    document.getElementById('wt-modal-save').onclick = safe(function(){
      pendingNoteText = document.getElementById('wt-modal-textarea').value;
      closeModal();
      updateNotesButtonLabel();
    });
    document.getElementById('wt-modal-textarea').focus();
  }
  function openNoteViewModal(text){
    closeModal();
    var ov = document.createElement('div');
    ov.className = 'wt-modal-overlay';
    ov.id = 'wt-modal-overlay';
    ov.innerHTML =
      '<div class="wt-modal">' +
        '<div class="wt-modal-title">📝 Notes<button class="wt-modal-close" id="wt-modal-close">✕</button></div>' +
        '<div class="wt-modal-view-text">'+escapeHtml(text)+'</div>' +
        '<div class="wt-modal-actions"><button class="wt-btn wt-btn-sm" id="wt-modal-ok">Close</button></div>' +
      '</div>';
    document.body.appendChild(ov);
    ov.onclick = safe(function(e){ if(e.target === ov) closeModal(); });
    document.getElementById('wt-modal-close').onclick = safe(closeModal);
    document.getElementById('wt-modal-ok').onclick = safe(closeModal);
  }
  function updateNotesButtonLabel(){
    var btn = document.getElementById('wt-notes-btn');
    if(!btn) return;
    if(pendingNoteText.trim()){
      var preview = pendingNoteText.length > 28 ? pendingNoteText.slice(0,28)+'…' : pendingNoteText;
      btn.textContent = '📝 ' + preview;
      btn.classList.remove('empty');
    } else {
      btn.textContent = '📝 Add Note';
      btn.classList.add('empty');
    }
  }
  function showError(err){
    var msg = (err && err.message) ? err.message : String(err);
    console.error(err);
    showToast('Something went wrong: ' + msg, 'error');
  }
  function safe(fn){
    return function(){
      var args = arguments, self = this;
      try{
        var result = fn.apply(self, args);
        if(result && typeof result.catch === 'function'){ result.catch(function(e){ showError(e); }); }
        return result;
      }catch(e){ showError(e); }
    };
  }

  /* ================= API (local Python server) ================= */
  async function apiGet(path){
    var res = await fetch(path);
    if(!res.ok) throw new Error('Server error ('+res.status+') on '+path);
    return res.json();
  }
  async function apiPost(path, body){
    var res = await fetch(path, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)});
    if(!res.ok) throw new Error('Server error ('+res.status+') on '+path);
    return res.json();
  }
  async function apiDelete(path){
    var res = await fetch(path, {method:'DELETE'});
    if(!res.ok) throw new Error('Server error ('+res.status+') on '+path);
    return res.json();
  }

  async function refreshAll(){
    var p = await apiGet('/api/profiles');
    var w = await apiGet('/api/workouts');
    profiles = p; workouts = w; loaded = true; connected = true;
    if(!dbStatus){
      try{ dbStatus = await apiGet('/api/status'); }catch(e){ /* non-critical */ }
    }
    render();
  }
  function isFormFocused(){
    // Broad, bulletproof rule: if the user is actively focused on ANY
    // input/select/textarea anywhere on the page (main form, custom range,
    // table filter, new-user box, notes popup, edit dialogs - all of it),
    // the auto-refresh must never rebuild the page underneath them. An
    // allowlist of specific containers previously missed some of these.
    var el = document.activeElement;
    if(!el || !el.tagName) return false;
    var tag = el.tagName.toLowerCase();
    return tag === 'input' || tag === 'select' || tag === 'textarea';
  }
  function startPolling(){
    if(pollTimer) clearInterval(pollTimer);
    pollTimer = setInterval(async function(){
      // Never rebuild the page while the user is actively typing/selecting
      // anywhere - that would wipe out whatever they're entering.
      if(isFormFocused()) return;
      try{
        var p = await apiGet('/api/profiles');
        var w = await apiGet('/api/workouts');
        profiles = p; workouts = w; connected = true;
        render();
      }catch(e){ connected = false; render(); }
    }, 60000);
  }

  async function dbAddOrUpdateProfile(p){ await apiPost('/api/profiles', p); await refreshAll(); }
  async function dbDeleteProfile(id){ await apiDelete('/api/profiles/'+encodeURIComponent(id)); await refreshAll(); }
  async function dbAddOrUpdateWorkout(w){ await apiPost('/api/workouts', w); await refreshAll(); }
  async function dbDeleteWorkout(id){ await apiDelete('/api/workouts/'+encodeURIComponent(id)); await refreshAll(); }
  async function dbBatchImport(newProfiles, newWorkouts){ await apiPost('/api/import', {profiles:newProfiles, workouts:newWorkouts}); await refreshAll(); }

  /* ================= Backup: JSON export/import + CSV export ================= */
  function downloadBlob(filename, content, mime){
    var blob = new Blob([content], {type:mime});
    var url = URL.createObjectURL(blob);
    var a = document.createElement('a');
    a.href = url; a.download = filename;
    document.body.appendChild(a); a.click();
    setTimeout(function(){ document.body.removeChild(a); URL.revokeObjectURL(url); }, 200);
  }
  function todayStamp(){ var d=new Date(); return d.getFullYear()+'-'+pad2(d.getMonth()+1)+'-'+pad2(d.getDate()); }
  function exportJsonBackup(){
    var payload = {exportedAt:new Date().toISOString(), profiles:profiles, workouts:workouts};
    downloadBlob('sport-data-backup-'+todayStamp()+'.json', JSON.stringify(payload,null,2), 'application/json');
    showToast('Backup file downloaded.', 'info');
  }
  async function importJsonBackup(file){
    var text = await file.text();
    var data = JSON.parse(text);
    if(!data || !Array.isArray(data.profiles) || !Array.isArray(data.workouts)){
      throw new Error('This file is not a valid Sport Data backup.');
    }
    await dbBatchImport(data.profiles, data.workouts);
    showToast('Backup restored into the database.', 'info');
  }
  function csvEscape(v){
    v = (v===undefined || v===null) ? '' : String(v);
    if(/[",\\n]/.test(v)) return '"'+v.replace(/"/g,'""')+'"';
    return v;
  }
  function buildExportRows(){
    var headers = ['Profile','Sport','Date','Day','Location','Distance','Distance Unit','Elevation Gain (m)','Duration','Rest','Calories','Pace (sec/km)','Notes'];
    var rows = enrichedWorkouts().map(function(w){
      var sp = SPORTS[w.sport];
      return {
        'Profile': (profiles.find(function(p){return p.id===w.profileId;})||{}).name || '',
        'Sport': sp.label, 'Date': w.dateText, 'Day': w.weekday, 'Location': w.locationText,
        'Distance': sp.hasDistance ? (parseFloat(w.distance)||0) : '',
        'Distance Unit': sp.hasDistance || '',
        'Elevation Gain (m)': sp.hasElevation ? (w.elevation||0) : '',
        'Duration': secToHMS(w.durationSec||0),
        'Rest': sp.hasRest ? secToHMS(w.restSec||0) : '',
        'Calories': w.calories||0,
        'Pace (sec/km)': sp.hasPace ? Math.round(w.paceVal||0) : '',
        'Notes': w.notes || ''
      };
    });
    return {headers:headers, rows:rows};
  }
  function exportCsv(){
    var data = buildExportRows();
    var lines = [data.headers.join(',')];
    data.rows.forEach(function(r){
      lines.push(data.headers.map(function(h){ return csvEscape(r[h]); }).join(','));
    });
    downloadBlob('sport-data-'+todayStamp()+'.csv', lines.join('\\r\\n'), 'text/csv');
    showToast('CSV downloaded (opens directly in Excel).', 'info');
  }
  async function exportXlsx(){
    var data = buildExportRows();
    var filename = 'sport-data-'+todayStamp()+'.xlsx';
    var res = await fetch('/api/export/xlsx', {
      method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({headers:data.headers, rows:data.rows, filename:filename})
    });
    if(!res.ok) throw new Error('Export failed (server returned '+res.status+')');
    var blob = await res.blob();
    var url = URL.createObjectURL(blob);
    var a = document.createElement('a');
    a.href = url; a.download = filename;
    document.body.appendChild(a); a.click();
    setTimeout(function(){ document.body.removeChild(a); URL.revokeObjectURL(url); }, 200);
    showToast('Excel (.xlsx) file downloaded.', 'info');
  }

  /* ================= Duration helpers ================= */
  function durToSec(h,m,s){ return (parseInt(h||0,10)*3600)+(parseInt(m||0,10)*60)+parseInt(s||0,10); }
  function secToHMS(sec){ sec = Math.round(sec||0); var h=Math.floor(sec/3600), m=Math.floor((sec%3600)/60), s=sec%60; return pad2(h)+':'+pad2(m)+':'+pad2(s); }
  function paceSecPerKm(durSec, distKm){ if(!distKm || distKm<=0) return 0; return durSec/distKm; }
  function paceFmt(secPerKm){ if(!secPerKm) return '-'; var m=Math.floor(secPerKm/60), s=Math.round(secPerKm%60); if(s===60){m+=1;s=0;} return m+':'+pad2(s)+'/km'; }

  /* ================= Period range (in dayNum = j2d) ================= */
  function periodRange(period){
    var t = todayJalali();
    var todayNum = j2d(t.jy,t.jm,t.jd);
    if(period==='custom'){
      if(customFrom && customTo){
        var a = j2d(customFrom.jy,customFrom.jm,customFrom.jd), b = j2d(customTo.jy,customTo.jm,customTo.jd);
        return [Math.min(a,b), Math.max(a,b)];
      }
      return [todayNum, todayNum];
    }
    if(period==='daily'){ return [todayNum, todayNum]; }
    if(period==='weekly'){
      var gToday = new Date(); var dow = gToday.getDay(); var sinceSat = (dow+1)%7;
      var start = todayNum - sinceSat; return [start, start+6];
    }
    if(period==='monthly'){
      var start = j2d(t.jy, t.jm, 1);
      var end = (t.jm<12) ? j2d(t.jy, t.jm+1, 1)-1 : j2d(t.jy+1,1,1)-1;
      return [start,end];
    }
    if(period==='seasonal'){
      var season = Math.ceil(t.jm/3); var sm = (season-1)*3+1, em = season*3;
      var start = j2d(t.jy, sm, 1);
      var end = (em<12) ? j2d(t.jy, em+1, 1)-1 : j2d(t.jy+1,1,1)-1;
      return [start,end];
    }
    var start = j2d(t.jy,1,1); var end = j2d(t.jy+1,1,1)-1;
    return [start,end];
  }
  var PERIOD_LABELS = {daily:'Daily', weekly:'Weekly', monthly:'Monthly', seasonal:'Seasonal', yearly:'Yearly', custom:'Custom Range'};

  function computeWidgetData(sport, period){
    var range = periodRange(period);
    var mine = workouts.filter(function(w){ return w.profileId===currentProfileId && w.sport===sport && w.dayNum>=range[0] && w.dayNum<=range[1]; });
    var totalDist=0, totalCal=0, totalDur=0, totalRest=0, totalElev=0, count=mine.length;
    mine.forEach(function(w){
      totalDist += parseFloat(w.distance)||0; totalCal += parseFloat(w.calories)||0;
      totalDur += parseInt(w.durationSec)||0; totalRest += parseInt(w.restSec)||0; totalElev += parseFloat(w.elevation)||0;
    });
    var avgPace = (sport==='running'||sport==='walking') ? paceSecPerKm(totalDur, totalDist) : 0;
    return {count:count, totalDist:totalDist, totalCal:totalCal, totalDur:totalDur, totalRest:totalRest, totalElev:totalElev, avgPace:avgPace};
  }

  /* ================= Render: root ================= */
  function render(){
    if(!loaded) return;
    if(!profiles.length){ renderNoProfile(); return; }
    if(!currentProfileId || !profiles.find(function(p){return p.id===currentProfileId;})){ currentProfileId = profiles[0].id; }

    var html = '';
    html += '<div class="wt-header-row">' +
      '<div class="wt-title"><span class="dot '+(connected?'on':'off')+'"></span> Sport Data <span class="wt-conn-label">'+(connected?'Local · connected':'Reconnecting...')+'</span></div>' +
      '<div class="wt-backup-row">' +
        '<button class="wt-btn wt-btn-sm wt-btn-refresh" id="wt-refresh-now">🔄 Refresh</button>' +
        '<button class="wt-btn wt-btn-sm" id="wt-export-json">⬇ Backup (JSON)</button>' +
        '<button class="wt-btn wt-btn-sm" id="wt-import-json-btn">⬆ Restore Backup</button>' +
        '<input type="file" accept="application/json" id="wt-import-json-file" style="display:none;">' +
        '<button class="wt-btn wt-btn-sm" id="wt-export-xlsx">⬇ Export to Excel (.xlsx)</button>' +
        '<button class="wt-btn wt-btn-sm" id="wt-export-csv">⬇ Export CSV</button>' +
        '<button class="wt-btn wt-btn-sm" id="wt-db-download">⬇ Download Database (.db)</button>' +
        '<button class="wt-btn wt-btn-sm" id="wt-db-upload-btn">⬆ Restore Database (.db)</button>' +
        '<input type="file" accept=".db" id="wt-db-upload-file" style="display:none;">' +
      '</div>' +
    '</div>';
    html += '<div class="wt-shared-note">'+dbStatusNote()+'</div>';
    html += renderPeriodRow();
    html += renderChartControls();
    html += '<div class="wt-widgets">' + SPORT_ORDER.map(renderWidget).join('') + '</div>';
    html += renderControlsRow();
    html += renderFieldsSection();
    html += renderTableSection();

    app.innerHTML = html;
    bindEvents();
    drawAllCharts();
  }

  function renderNoProfile(){
    app.innerHTML =
      '<div class="wt-title"><span class="dot '+(connected?'on':'off')+'"></span> Sport Data</div>' +
      '<div class="wt-no-profile"><div class="big">👋</div>Create a user to get started</div>' +
      '<div class="wt-controls">' +
        '<input class="wt-input" id="wt-first-name" placeholder="User name...">' +
        '<button class="wt-btn-primary" id="wt-first-add">Create User</button>' +
      '</div>';
    document.getElementById('wt-first-add').onclick = safe(async function(){
      var input = document.getElementById('wt-first-name');
      var name = input.value.trim();
      if(!name){ showToast('Type a name first.', 'info'); return; }
      var p={id:uid(), name:name, createdAt:new Date().toISOString()};
      await dbAddOrUpdateProfile(p);
      currentProfileId = p.id;
      render();
    });
  }

  function dbStatusNote(){
    if(!dbStatus){ return '💾 Connecting to the database...'; }
    if(dbStatus.source === 'dropbox'){
      return '📦 Reading/writing from <b>Dropbox</b> (<span class="wt-mono">'+escapeHtml(dbStatus.path)+'</span>) — also mirrored to a local copy on this computer.';
    }
    return '💻 Dropbox folder not found on this computer — using the <b>local copy</b> instead (<span class="wt-mono">'+escapeHtml(dbStatus.path)+'</span>). It will mirror to Dropbox automatically once that folder is available.';
  }

  function renderPeriodRow(){
    var order=['daily','weekly','monthly','seasonal','yearly','custom'];
    var chips = '<div class="wt-period-row"><span class="wt-period-label">Widget period:</span>' +
      order.map(function(p){ return '<div class="wt-p-chip '+(currentPeriod===p?'active':'')+'" data-period="'+p+'">'+PERIOD_LABELS[p]+'</div>'; }).join('') + '</div>';

    var t = todayJalali();
    var f = customFrom || t, to = customTo || t;
    var range = '<div class="wt-custom-range '+(currentPeriod==='custom'?'open':'')+'" id="wt-custom-range">' +
      '<div class="wt-fg"><label>From</label><div class="wt-date-selects">' +
        '<div class="wt-date-col year"><span>Year</span><select class="wt-select" id="cr-from-jy">'+yearOptions(f.jy)+'</select></div>' +
        '<div class="wt-date-col month"><span>Month</span><select class="wt-select" id="cr-from-jm">'+monthOptions(f.jm)+'</select></div>' +
        '<div class="wt-date-col day"><span>Day</span><select class="wt-select" id="cr-from-jd">'+dayOptions(f.jy,f.jm,f.jd)+'</select></div>' +
      '</div></div>' +
      '<div class="wt-fg"><label>To</label><div class="wt-date-selects">' +
        '<div class="wt-date-col year"><span>Year</span><select class="wt-select" id="cr-to-jy">'+yearOptions(to.jy)+'</select></div>' +
        '<div class="wt-date-col month"><span>Month</span><select class="wt-select" id="cr-to-jm">'+monthOptions(to.jm)+'</select></div>' +
        '<div class="wt-date-col day"><span>Day</span><select class="wt-select" id="cr-to-jd">'+dayOptions(to.jy,to.jm,to.jd)+'</select></div>' +
      '</div></div>' +
      '<button class="wt-btn wt-btn-sm" id="cr-apply">Apply</button>' +
      '</div>';
    return chips + range;
  }

  function renderChartControls(){
    var gran = [['day','Day'],['week','Week'],['month','Month']];
    var metrics = [['sessions','Sessions'],['duration','Duration'],['distance','Distance'],['elevation','Elevation']];
    var g = gran.map(function(x){ return '<div class="wt-p-chip '+(chartGranularity===x[0]?'active':'')+'" data-chart-gran="'+x[0]+'">'+x[1]+'</div>'; }).join('');
    var m = metrics.map(function(x){ return '<div class="wt-p-chip '+(chartMetric===x[0]?'active':'')+'" data-chart-metric="'+x[0]+'">'+x[1]+'</div>'; }).join('');
    return '<div class="wt-period-row">' +
      '<span class="wt-period-label">Chart shows:</span>'+g+
      '<span class="wt-period-label" style="margin-left:10px;">by</span>'+m+
      '</div>';
  }

  function renderWidget(sport){
    var sp = SPORTS[sport];
    var d = computeWidgetData(sport, currentPeriod);
    var rows = '';
    if(sport==='running' || sport==='walking'){
      rows += wrow('Sessions', d.count);
      rows += wrow('Total Distance', fmtNum(d.totalDist,2)+' km');
      rows += wrow('Total Calories', fmtNum(d.totalCal,0)+' cal');
      rows += wrow('Total Duration', secToHMS(d.totalDur));
      rows += wrow('Avg Pace', paceFmt(d.avgPace));
    } else if(sport==='hiking'){
      rows += wrow('Sessions', d.count);
      rows += wrow('Distance', fmtNum(d.totalDist,2)+' km');
      rows += wrow('Calories', fmtNum(d.totalCal,0)+' cal');
      rows += wrow('Trek Duration', secToHMS(d.totalDur));
      rows += wrow('Rest Duration', secToHMS(d.totalRest));
      rows += wrow('Elevation Gain', fmtNum(d.totalElev,0)+' m');
    } else {
      rows += wrow('Sessions', d.count);
      rows += wrow('Calories', fmtNum(d.totalCal,0)+' cal');
      rows += wrow('Duration', secToHMS(d.totalDur));
    }
    var chart = '<div class="wt-widget-chart-wrap">' +
      '<canvas class="wt-widget-chart" id="chart-'+sport+'" height="64"></canvas>' +
      '<div class="wt-chart-labels" id="chart-labels-'+sport+'"></div>' +
      '<div class="wt-chart-caption" id="chart-caption-'+sport+'"></div>' +
      '</div>';
    return '<div class="wt-widget '+sp.color+'"><div class="wt-widget-head">'+sp.icon+' '+sp.label+'</div>'+rows+chart+'</div>';
  }
  function wrow(label,val){ return '<div class="wt-wrow"><span>'+label+'</span><b>'+val+'</b></div>'; }

  /* ================= Trend bar charts (Strava-style, canvas, no library) ================= */
  function bucketsForGranularity(granularity){
    var range = periodRange(currentPeriod);
    var lo = range[0], hi = range[1];
    var buckets = [];
    if(granularity === 'day'){
      for(var d=lo; d<=hi; d++){
        var jd1 = d2j(d);
        var g = d2g(d); var gd = new Date(g.gy,g.gm-1,g.gd);
        var lbl = (hi-lo <= 9) ? WEEKDAY_BY_GETDAY[gd.getDay()].slice(0,3) : String(jd1.jd);
        buckets.push({label: lbl, start:d, end:d});
      }
      return buckets;
    }
    if(granularity === 'week'){
      for(var d2=lo; d2<=hi; d2+=7){
        var segEnd = Math.min(d2+6, hi);
        var startJ = d2j(d2);
        buckets.push({label: MONTH_NAMES[startJ.jm-1].slice(0,3)+' '+startJ.jd, start:d2, end:segEnd});
      }
      return buckets;
    }
    // month
    var startJ2 = d2j(lo);
    var jy = startJ2.jy, jm = startJ2.jm, cursor = lo, guard = 0;
    while(cursor <= hi && guard < 60){
      guard++;
      var monthStart = j2d(jy,jm,1);
      var monthEnd = (jm<12) ? j2d(jy,jm+1,1)-1 : j2d(jy+1,1,1)-1;
      var segStart = Math.max(cursor, monthStart);
      var segEnd2 = Math.min(hi, monthEnd);
      buckets.push({label: MONTH_NAMES[jm-1].slice(0,3), start:segStart, end:segEnd2});
      cursor = segEnd2+1;
      jm++; if(jm>12){ jm=1; jy++; }
    }
    return buckets;
  }
  var CHART_METRIC_LABELS = {sessions:'Sessions', duration:'Duration (min)', distance:'Distance', elevation:'Elevation Gain (m)'};
  function metricCaptionForSport(sport, metric){
    var sp = SPORTS[sport];
    if(metric==='distance'){
      if(!sp.hasDistance) return 'Distance — not tracked for '+sp.label;
      return 'Distance ('+sp.hasDistance+')';
    }
    if(metric==='elevation'){
      if(!sp.hasElevation) return 'Elevation — not tracked for '+sp.label;
      return 'Elevation Gain (m)';
    }
    return CHART_METRIC_LABELS[metric] || '';
  }
  function metricSeriesForSport(sport, buckets, metric){
    return buckets.map(function(b){
      var mine = workouts.filter(function(w){
        return w.profileId===currentProfileId && w.sport===sport && w.dayNum>=b.start && w.dayNum<=b.end;
      });
      if(metric==='sessions') return mine.length;
      if(metric==='duration') return mine.reduce(function(s,w){ return s+(parseInt(w.durationSec)||0); },0)/60;
      if(metric==='distance') return mine.reduce(function(s,w){ return s+(parseFloat(w.distance)||0); },0);
      if(metric==='elevation') return mine.reduce(function(s,w){ return s+(parseFloat(w.elevation)||0); },0);
      return 0;
    });
  }
  function drawBarChart(canvas, values, color, valueFormatter){
    if(!canvas || !canvas.getContext) return;
    var cssW = canvas.clientWidth || 240, cssH = 64;
    var dpr = window.devicePixelRatio || 1;
    canvas.width = Math.max(1, Math.round(cssW*dpr));
    canvas.height = Math.round(cssH*dpr);
    canvas.style.height = cssH+'px';
    var ctx = canvas.getContext('2d');
    ctx.setTransform(dpr,0,0,dpr,0,0);
    ctx.clearRect(0,0,cssW,cssH);
    var n = values.length;
    if(!n) return;
    var max = Math.max.apply(null, values.concat([0.0001]));
    var gap = n>20 ? 1 : 3;
    var barW = Math.max(1, (cssW - gap*(n-1)) / n);
    var showLabels = n<=15;
    var labelSpace = showLabels ? 12 : 0;
    ctx.font = '9px -apple-system, BlinkMacSystemFont, sans-serif';
    ctx.textAlign = 'center';
    for(var i=0;i<n;i++){
      var h = max>0 ? (values[i]/max) * (cssH-6-labelSpace) : 0;
      var x = i*(barW+gap);
      var y = cssH - h - 2;
      ctx.fillStyle = values[i]>0 ? color : 'rgba(255,255,255,0.07)';
      ctx.fillRect(x, y, barW, Math.max(1,h));
      if(showLabels && values[i]>0){
        ctx.fillStyle = color;
        var txt = valueFormatter ? valueFormatter(values[i]) : String(Math.round(values[i]));
        ctx.fillText(txt, x+barW/2, Math.max(9,y-3));
      }
    }
    ctx.strokeStyle = 'rgba(255,255,255,0.10)';
    ctx.beginPath(); ctx.moveTo(0,cssH-2); ctx.lineTo(cssW,cssH-2); ctx.stroke();
  }
  var SPORT_CHART_COLOR = {running:'#C9F31D', walking:'#7FD858', hiking:'#E8A33D', gym:'#E85D4E', swimming:'#35C2C1'};
  function chartValueFormatter(metric){
    if(metric==='distance') return function(v){ return v.toFixed(1); };
    return function(v){ return String(Math.round(v)); };
  }
  function drawAllCharts(){
    var buckets = bucketsForGranularity(chartGranularity);
    var fmt = chartValueFormatter(chartMetric);
    SPORT_ORDER.forEach(function(sport){
      var canvas = document.getElementById('chart-'+sport);
      if(!canvas) return;
      var values = metricSeriesForSport(sport, buckets, chartMetric);
      drawBarChart(canvas, values, SPORT_CHART_COLOR[sport], fmt);
      var labelsHost = document.getElementById('chart-labels-'+sport);
      if(labelsHost){
        var showLabels = buckets.length<=12 && buckets.some(function(b){return b.label;});
        labelsHost.innerHTML = showLabels
          ? buckets.map(function(b){ return '<span>'+escapeHtml(b.label)+'</span>'; }).join('')
          : '';
      }
      var captionHost = document.getElementById('chart-caption-'+sport);
      if(captionHost){ captionHost.textContent = metricCaptionForSport(sport, chartMetric); }
    });
  }

  function renderControlsRow(){
    var profileOpts = profiles.map(function(p){ return '<option value="'+p.id+'" '+(p.id===currentProfileId?'selected':'')+'>'+escapeHtml(p.name)+'</option>'; }).join('');
    var sportOpts = SPORT_ORDER.map(function(k){ return '<option value="'+k+'" '+(k===formSport?'selected':'')+'>'+SPORTS[k].icon+' '+SPORTS[k].label+'</option>'; }).join('');
    return '<div class="wt-controls">' +
      '<div class="wt-profile-group">' +
        '<select class="wt-select" id="wt-profile-select">'+profileOpts+'</select>' +
        '<button class="wt-icon-btn del wt-profile-del" id="wt-delete-profile" title="Delete this user">🗑</button>' +
      '</div>' +
      '<button class="wt-btn" id="wt-toggle-add-profile">+ New User</button>' +
      '<div class="wt-inline-add" id="wt-inline-add-profile">' +
        '<input class="wt-input" id="wt-new-profile-name" placeholder="New user name">' +
        '<button class="wt-btn" id="wt-confirm-add-profile">Add</button>' +
      '</div>' +
      '<div class="wt-spacer"></div>' +
      '<select class="wt-select" id="wt-sport-select" '+(editingId?'disabled':'')+'>'+sportOpts+'</select>' +
      '<button class="wt-btn-primary" id="wt-submit-workout">'+(editingId?'💾 Update Workout':'+ Add Workout')+'</button>' +
      (editingId ? '<button class="wt-btn" id="wt-cancel-edit">Cancel</button>' : '') +
      '</div>';
  }

  function yearOptions(selected){ var t = todayJalali(); var out=''; for(var y=t.jy-6; y<=t.jy+1; y++){ out += '<option value="'+y+'" '+(y===selected?'selected':'')+'>'+y+'</option>'; } return out; }
  function monthOptions(selected){ return MONTH_NAMES.map(function(m,i){ var v=i+1; return '<option value="'+v+'" '+(v===selected?'selected':'')+'>'+m+'</option>'; }).join(''); }
  function dayOptions(jy,jm,selected){ var n = daysInJalaliMonth(jy,jm); var out=''; for(var d=1; d<=n; d++){ out += '<option value="'+d+'" '+(d===selected?'selected':'')+'>'+d+'</option>'; } return out; }
  function hourOptions(sel){ var o=''; for(var i=0;i<=23;i++){ o+='<option value="'+i+'" '+(i===sel?'selected':'')+'>'+pad2(i)+'</option>'; } return o; }
  function minSecOptions(sel){ var o=''; for(var i=0;i<=59;i++){ o+='<option value="'+i+'" '+(i===sel?'selected':'')+'>'+pad2(i)+'</option>'; } return o; }
  function editingWorkout(){ return editingId ? workouts.find(function(w){ return w.id===editingId; }) : null; }

  function renderFieldsSection(){
    var sp = SPORTS[formSport];
    var ew = editingWorkout();
    var t = ew ? {jy:ew.jy, jm:ew.jm, jd:ew.jd} : todayJalali();
    var wd = weekdayNameForJalali(t.jy,t.jm,t.jd);

    var fields = '';
    fields += '<div class="wt-fgi wide">' +
      '<div class="wt-fg-r1">Date</div>' +
      '<div class="wt-fg-r2 wt-subrow date-row"><span>Year</span><span>Month</span><span>Day</span></div>' +
      '<div class="wt-fg-r3 wt-subrow date-row">' +
        '<select class="wt-select" id="f-jy">'+yearOptions(t.jy)+'</select>' +
        '<select class="wt-select" id="f-jm">'+monthOptions(t.jm)+'</select>' +
        '<select class="wt-select" id="f-jd">'+dayOptions(t.jy,t.jm,t.jd)+'</select>' +
      '</div>' +
      '<div class="wt-fg-r4 wt-weekday-tag" id="f-weekday">Day: '+wd+'</div>' +
    '</div>';

    if(sp.hasLocation){ fields += fg('Location', '<input class="wt-input" id="f-location" placeholder="e.g. City Park" value="'+escapeHtml(ew?ew.location:'')+'">'); }
    if(sp.hasOD){
      fields += fg('Origin', '<input class="wt-input" id="f-origin" placeholder="Start point" value="'+escapeHtml(ew?ew.origin:'')+'">');
      fields += fg('Destination', '<input class="wt-input" id="f-destination" placeholder="End point" value="'+escapeHtml(ew?ew.destination:'')+'">');
    }
    if(sp.hasDistance==='km'){ fields += fg('Distance (km)', '<input class="wt-input wt-mono" type="number" step="0.01" id="f-distance" placeholder="5.00" value="'+(ew&&ew.distance!==undefined?ew.distance:'')+'">'); }
    else if(sp.hasDistance==='m'){ fields += fg('Distance (m)', '<input class="wt-input wt-mono" type="number" step="1" id="f-distance" placeholder="1000" value="'+(ew&&ew.distance!==undefined?ew.distance:'')+'">'); }
    if(sp.hasElevation){ fields += fg('Elevation Gain (m)', '<input class="wt-input wt-mono" type="number" step="1" id="f-elevation" placeholder="800" value="'+(ew&&ew.elevation!==undefined?ew.elevation:'')+'">'); }

    var durLabel = sp.color==='hiking' ? 'Trek Duration' : 'Duration';
    fields += durationField(durLabel, 'dur', ew?ew.durationSec:0);
    if(sp.hasRest){
      var totalPreset = ew ? (parseInt(ew.durationSec)||0) + (parseInt(ew.restSec)||0) : 0;
      fields += durationField('Total Duration', 'total', totalPreset);
      fields += '<div class="wt-fgi"><div class="wt-fg-r1">Rest (auto)</div><div class="wt-fg-r2"></div><div class="wt-fg-r3"><div class="wt-pace-preview" id="wt-rest-preview">-</div></div></div>';
    }
    fields += fg('Calories', '<input class="wt-input wt-mono" type="number" step="1" id="f-calories" placeholder="300" value="'+(ew&&ew.calories!==undefined?ew.calories:'')+'">');
    if(sp.hasPace){ fields += fg('Pace (auto)', '<div class="wt-pace-preview" id="wt-pace-preview">-</div>'); }

    var otherProfiles = profiles.filter(function(p){ return p.id !== currentProfileId; });
    if(otherProfiles.length){
      var dupBoxes = otherProfiles.map(function(p){
        return '<label class="wt-dup-check"><input type="checkbox" data-dup-profile="'+p.id+'"> '+escapeHtml(p.name)+'</label>';
      }).join('');
      fields += '<div class="wt-fgi wide">' +
        '<div class="wt-fg-r1">'+(editingId?'Also copy this edit for':'Also add this for')+'</div>' +
        '<div class="wt-fg-r2"></div>' +
        '<div class="wt-fg-r3 wt-dup-row">'+dupBoxes+'</div>' +
        '</div>';
    }

    var notesBtnClass = pendingNoteText.trim() ? 'wt-notes-icon-btn' : 'wt-notes-icon-btn empty';
    var notesBtnLabel = pendingNoteText.trim()
      ? '📝 ' + (pendingNoteText.length > 28 ? pendingNoteText.slice(0,28)+'…' : pendingNoteText)
      : '📝 Add Note';
    fields += '<div class="wt-fgi wide">' +
      '<div class="wt-fg-r1">Notes</div>' +
      '<div class="wt-fg-r2"></div>' +
      '<div class="wt-fg-r3"><button type="button" class="'+notesBtnClass+'" id="wt-notes-btn">'+notesBtnLabel+'</button></div>' +
      '</div>';

    return '<div class="wt-fields" id="wt-fields-live">' +
      '<div class="wt-fields-title"><span>'+sp.icon+' '+sp.label+' Details</span>'+(editingId?'<span class="wt-edit-badge">EDITING</span>':'')+'</div>' +
      '<div class="wt-fields-grid">'+fields+'</div>' +
      '</div>';
  }
  // Every field renders the SAME three grid rows (label / sub-row-or-empty /
  // control), so the browser's own grid row-sizing keeps every column's
  // actual input aligned on one line, regardless of which fields have an
  // extra sub-label (Year/Month/Day, Hour/Min/Sec) and which don't.
  function fg(label, controlHtml){
    return '<div class="wt-fgi">' +
      '<div class="wt-fg-r1">'+label+'</div>' +
      '<div class="wt-fg-r2"></div>' +
      '<div class="wt-fg-r3">'+controlHtml+'</div>' +
      '</div>';
  }
  function durationField(label, prefix, presetSec){
    var h=0,m=0,s=0;
    if(presetSec){ h=Math.floor(presetSec/3600); m=Math.floor((presetSec%3600)/60); s=presetSec%60; }
    return '<div class="wt-fgi wide">' +
      '<div class="wt-fg-r1">'+label+'</div>' +
      '<div class="wt-fg-r2 wt-subrow duration-row"><span>Hour</span><span>Min</span><span>Sec</span></div>' +
      '<div class="wt-fg-r3 wt-subrow duration-row">' +
        '<select class="wt-select" id="f-'+prefix+'-h">'+hourOptions(h)+'</select>' +
        '<select class="wt-select" id="f-'+prefix+'-m">'+minSecOptions(m)+'</select>' +
        '<select class="wt-select" id="f-'+prefix+'-s">'+minSecOptions(s)+'</select>' +
      '</div>' +
      '</div>';
  }

  var COLUMNS = [
    {key:'sport', label:'Sport'}, {key:'dayNum', label:'Date'}, {key:'weekday', label:'Day'},
    {key:'locationText', label:'Location'}, {key:'distance', label:'Distance'}, {key:'elevation', label:'Elevation'},
    {key:'durationSec', label:'Duration'}, {key:'restSec', label:'Rest'}, {key:'calories', label:'Calories'}, {key:'paceVal', label:'Pace'}
  ];

  function enrichedWorkouts(){
    return workouts.filter(function(w){ return w.profileId===currentProfileId; }).map(function(w){
      var loc = '-';
      if(w.sport==='running'||w.sport==='walking') loc = w.location||'-';
      else if(w.sport==='hiking') loc = (w.origin||'') + ' -> ' + (w.destination||'');
      var pace = (w.sport==='running'||w.sport==='walking') ? paceSecPerKm(w.durationSec, parseFloat(w.distance)||0) : 0;
      var dateText = w.jy+'-'+pad2(w.jm)+'-'+pad2(w.jd);
      return Object.assign({}, w, {locationText: loc, weekday: weekdayNameForJalali(w.jy,w.jm,w.jd), paceVal: pace, dateText: dateText});
    });
  }

  function displayTextFor(w, key){
    var sp = SPORTS[w.sport];
    switch(key){
      case 'sport': return sp.label;
      case 'dayNum': return w.dateText;
      case 'weekday': return w.weekday;
      case 'locationText': return w.locationText;
      case 'distance': return sp.hasDistance ? (fmtNum(parseFloat(w.distance)||0, sp.hasDistance==='km'?2:0)+' '+sp.hasDistance) : '-';
      case 'elevation': return sp.hasElevation ? (fmtNum(w.elevation||0,0)+' m') : '-';
      case 'durationSec': return secToHMS(w.durationSec||0);
      case 'restSec': return sp.hasRest ? secToHMS(w.restSec||0) : '-';
      case 'calories': return fmtNum(w.calories||0,0);
      case 'paceVal': return sp.hasPace ? paceFmt(w.paceVal) : '-';
      default: return '';
    }
  }

  function buildTableWrapHtml(){
    var list = enrichedWorkouts();
    var q = globalFilterText.trim().toLowerCase();
    if(q){
      list = list.filter(function(w){
        if((w.notes||'').toLowerCase().indexOf(q) !== -1) return true;
        return COLUMNS.some(function(c){ return displayTextFor(w,c.key).toLowerCase().indexOf(q) !== -1; });
      });
    }
    list.sort(function(a,b){
      var k=sortState.key, dir=sortState.dir==='asc'?1:-1;
      var av=a[k], bv=b[k];
      if(k==='sport'){ av=SPORTS[a.sport].label; bv=SPORTS[b.sport].label; }
      if(k==='locationText' || k==='weekday'){ av=(av||'').toString(); bv=(bv||'').toString(); return av.localeCompare(bv)*dir; }
      av = parseFloat(av); if(isNaN(av)) av = 0;
      bv = parseFloat(bv); if(isNaN(bv)) bv = 0;
      if(av<bv) return -1*dir; if(av>bv) return 1*dir; return 0;
    });

    var rows = list.map(function(w){
      var sp = SPORTS[w.sport];
      var checked = selectedIds[w.id] ? 'checked' : '';
      return '<tr class="'+(selectedIds[w.id]?'selected':'')+'">' +
        '<td><input type="checkbox" data-select="'+w.id+'" '+checked+'></td>' +
        '<td><span class="wt-sport-tag '+sp.color+'">'+sp.icon+' '+sp.label+'</span></td>' +
        '<td class="wt-mono">'+w.dateText+'</td>' +
        '<td>'+w.weekday+'</td>' +
        '<td>'+escapeHtml(w.locationText)+'</td>' +
        '<td class="wt-mono">'+displayTextFor(w,'distance')+'</td>' +
        '<td class="wt-mono">'+displayTextFor(w,'elevation')+'</td>' +
        '<td class="wt-mono">'+secToHMS(w.durationSec||0)+'</td>' +
        '<td class="wt-mono">'+displayTextFor(w,'restSec')+'</td>' +
        '<td class="wt-mono">'+fmtNum(w.calories||0,0)+'</td>' +
        '<td class="wt-mono">'+displayTextFor(w,'paceVal')+'</td>' +
        '<td>'+(w.notes ? '<span class="wt-notes-cell" data-view-note="'+w.id+'" title="Click to view full note">'+escapeHtml(w.notes)+'</span>' : '<span class="wt-dim">-</span>')+'</td>' +
        '<td><button class="wt-icon-btn edit" data-edit="'+w.id+'">✎ Edit</button><button class="wt-icon-btn del" data-del="'+w.id+'">✕</button></td>' +
        '</tr>';
    }).join('');
    if(!list.length){ rows = '<tr class="wt-empty-row"><td colspan="13">No records yet, or nothing matches your filter.</td></tr>'; }

    var headCells = '<th></th>' + COLUMNS.map(function(c){
      var arrow = sortState.key===c.key ? '<span class="arrow">'+(sortState.dir==='asc'?'▲':'▼')+'</span>' : '';
      return '<th data-sort="'+c.key+'">'+arrow+c.label+'</th>';
    }).join('') + '<th>Notes</th><th>Actions</th>';

    return '<div class="wt-table-wrap"><table class="wt-table"><thead><tr>'+headCells+'</tr></thead><tbody>'+rows+'</tbody></table></div>';
  }

  function renderTableSection(){
    var selCount = Object.keys(selectedIds).filter(function(k){return selectedIds[k];}).length;
    return '<div id="wt-activity-log">' +
      '<div class="wt-section-label">Activity Log</div>' +
      '<div class="wt-table-controls">' +
        '<input class="wt-input" id="wt-global-filter" placeholder="🔍 Filter across all columns (sport, date, location, calories...)" value="'+escapeHtml(globalFilterText)+'">' +
        (selCount ? '<button class="wt-btn wt-btn-sm wt-btn-danger" id="wt-delete-selected">Delete Selected ('+selCount+')</button>' : '') +
      '</div>' +
      '<div id="wt-table-region">'+buildTableWrapHtml()+'</div>' +
      '</div>';
  }

  /* ================= Events ================= */
  function bindEvents(){
    document.querySelectorAll('.wt-p-chip').forEach(function(el){
      el.onclick = safe(function(){
        if(el.dataset.period){
          currentPeriod = el.dataset.period;
          if(currentPeriod==='custom' && !customFrom){ var t=todayJalali(); customFrom=t; customTo=t; }
        } else if(el.dataset.chartGran){
          chartGranularity = el.dataset.chartGran;
        } else if(el.dataset.chartMetric){
          chartMetric = el.dataset.chartMetric;
        }
        render();
      });
    });
    var crApply = document.getElementById('cr-apply');
    if(crApply) crApply.onclick = safe(function(){
      customFrom = {jy:parseInt(getVal('cr-from-jy'),10), jm:parseInt(getVal('cr-from-jm'),10), jd:parseInt(getVal('cr-from-jd'),10)};
      customTo = {jy:parseInt(getVal('cr-to-jy'),10), jm:parseInt(getVal('cr-to-jm'),10), jd:parseInt(getVal('cr-to-jd'),10)};
      render();
    });
    ['cr-from-jm','cr-from-jy'].forEach(function(id){
      var el = document.getElementById(id);
      if(el) el.onchange = safe(function(){
        var jySel=document.getElementById('cr-from-jy'), jmSel=document.getElementById('cr-from-jm'), jdSel=document.getElementById('cr-from-jd');
        var jy=parseInt(jySel.value,10), jm=parseInt(jmSel.value,10), curDay=parseInt(jdSel.value,10);
        jdSel.innerHTML = dayOptions(jy,jm, Math.min(curDay, daysInJalaliMonth(jy,jm)));
      });
    });
    ['cr-to-jm','cr-to-jy'].forEach(function(id){
      var el = document.getElementById(id);
      if(el) el.onchange = safe(function(){
        var jySel=document.getElementById('cr-to-jy'), jmSel=document.getElementById('cr-to-jm'), jdSel=document.getElementById('cr-to-jd');
        var jy=parseInt(jySel.value,10), jm=parseInt(jmSel.value,10), curDay=parseInt(jdSel.value,10);
        jdSel.innerHTML = dayOptions(jy,jm, Math.min(curDay, daysInJalaliMonth(jy,jm)));
      });
    });

    var profileSelect = document.getElementById('wt-profile-select');
    if(profileSelect) profileSelect.onchange = safe(function(){ currentProfileId = profileSelect.value; render(); });

    var deleteProfileBtn = document.getElementById('wt-delete-profile');
    if(deleteProfileBtn) deleteProfileBtn.onclick = safe(async function(){
      var p = profiles.find(function(x){return x.id===currentProfileId;});
      if(!p) return;
      if(!confirm('Delete user "'+p.name+'" and ALL their workout data? This cannot be undone.')) return;
      await dbDeleteProfile(p.id);
      currentProfileId = null;
    });

    var toggleAdd = document.getElementById('wt-toggle-add-profile');
    var inlineAdd = document.getElementById('wt-inline-add-profile');
    if(toggleAdd) toggleAdd.onclick = safe(function(){ inlineAdd.classList.toggle('open'); });
    var confirmAdd = document.getElementById('wt-confirm-add-profile');
    if(confirmAdd) confirmAdd.onclick = safe(async function(){
      var input = document.getElementById('wt-new-profile-name');
      var name = input.value.trim();
      if(!name){ showToast('Type the new user name first.', 'info'); return; }
      var p={id:uid(), name:name, createdAt:new Date().toISOString()};
      await dbAddOrUpdateProfile(p);
      currentProfileId = p.id;
      render();
    });

    var sportSelect = document.getElementById('wt-sport-select');
    if(sportSelect) sportSelect.onchange = safe(function(){ formSport = sportSelect.value; render(); });

    var submitBtn = document.getElementById('wt-submit-workout');
    if(submitBtn) submitBtn.onclick = safe(submitWorkout);

    var cancelEdit = document.getElementById('wt-cancel-edit');
    if(cancelEdit) cancelEdit.onclick = safe(function(){ editingId = null; pendingNoteText = ''; render(); });

    var notesBtn = document.getElementById('wt-notes-btn');
    if(notesBtn) notesBtn.onclick = safe(openNoteEditorModal);

    var refreshBtn = document.getElementById('wt-refresh-now');
    if(refreshBtn) refreshBtn.onclick = safe(async function(){
      refreshBtn.disabled = true;
      var oldText = refreshBtn.textContent;
      refreshBtn.textContent = '🔄 Refreshing...';
      try{
        await refreshAll();
        showToast('Up to date.', 'info');
      } finally {
        var again = document.getElementById('wt-refresh-now');
        if(again){ again.disabled = false; again.textContent = oldText; }
      }
    });
    var exportJsonBtn = document.getElementById('wt-export-json');
    if(exportJsonBtn) exportJsonBtn.onclick = safe(exportJsonBackup);
    var exportCsvBtn = document.getElementById('wt-export-csv');
    if(exportCsvBtn) exportCsvBtn.onclick = safe(exportCsv);
    var exportXlsxBtn = document.getElementById('wt-export-xlsx');
    if(exportXlsxBtn) exportXlsxBtn.onclick = safe(exportXlsx);
    var importBtn = document.getElementById('wt-import-json-btn');
    var importFile = document.getElementById('wt-import-json-file');
    if(importBtn && importFile){
      importBtn.onclick = safe(function(){ importFile.click(); });
      importFile.onchange = safe(async function(){ if(importFile.files && importFile.files[0]){ await importJsonBackup(importFile.files[0]); } });
    }

    var dbDownloadBtn = document.getElementById('wt-db-download');
    if(dbDownloadBtn) dbDownloadBtn.onclick = safe(function(){
      var a = document.createElement('a');
      a.href = '/api/db/download'; a.download = 'sportdata.db';
      document.body.appendChild(a); a.click();
      setTimeout(function(){ document.body.removeChild(a); }, 200);
    });
    var dbUploadBtn = document.getElementById('wt-db-upload-btn');
    var dbUploadFile = document.getElementById('wt-db-upload-file');
    if(dbUploadBtn && dbUploadFile){
      dbUploadBtn.onclick = safe(function(){
        if(!confirm('This REPLACES all current data with the uploaded .db file. A safety copy of the current database is kept, but continue?')) return;
        dbUploadFile.click();
      });
      dbUploadFile.onchange = safe(async function(){
        var f = dbUploadFile.files && dbUploadFile.files[0];
        if(!f) return;
        var buf = await f.arrayBuffer();
        var res = await fetch('/api/db/upload', {method:'POST', headers:{'Content-Type':'application/octet-stream'}, body: buf});
        var body = await res.json();
        if(!res.ok){ throw new Error(body.error || ('Server error ('+res.status+')')); }
        showToast('Database restored from file.', 'info');
        dbUploadFile.value = '';
        await refreshAll();
      });
    }

    bindDateSelects();
    bindPacePreview();
    bindRestPreview();
    bindTableRegionEvents();

    var globalFilter = document.getElementById('wt-global-filter');
    if(globalFilter){
      globalFilter.oninput = safe(function(){
        globalFilterText = globalFilter.value;
        var pos = globalFilter.selectionStart;
        refreshTableRegion();
        var again = document.getElementById('wt-global-filter');
        if(again){ again.focus(); try{ again.setSelectionRange(pos,pos); }catch(e){} }
      });
    }

    var deleteSelectedBtn = document.getElementById('wt-delete-selected');
    if(deleteSelectedBtn) deleteSelectedBtn.onclick = safe(async function(){
      var ids = Object.keys(selectedIds).filter(function(k){return selectedIds[k];});
      selectedIds = {};
      for(var i=0;i<ids.length;i++){ await apiDelete('/api/workouts/'+encodeURIComponent(ids[i])); }
      await refreshAll();
    });
  }

  function bindTableRegionEvents(){
    document.querySelectorAll('table.wt-table th[data-sort]').forEach(function(th){
      th.onclick = safe(function(){
        var key = th.dataset.sort;
        if(sortState.key===key){ sortState.dir = sortState.dir==='asc'?'desc':'asc'; } else { sortState = {key:key, dir:'desc'}; }
        refreshTableRegion();
      });
    });
    document.querySelectorAll('[data-del]').forEach(function(btn){
      btn.onclick = safe(async function(){ delete selectedIds[btn.dataset.del]; await dbDeleteWorkout(btn.dataset.del); });
    });
    document.querySelectorAll('[data-edit]').forEach(function(btn){
      btn.onclick = safe(function(){
        var w = workouts.find(function(x){ return x.id === btn.dataset.edit; });
        if(!w){ showToast('This record no longer exists.', 'error'); return; }
        editingId = w.id; formSport = w.sport; pendingNoteText = w.notes || ''; render();
      });
    });
    document.querySelectorAll('[data-select]').forEach(function(cb){
      cb.onchange = safe(function(){
        if(cb.checked){ selectedIds[cb.dataset.select] = true; } else { delete selectedIds[cb.dataset.select]; }
        render();
      });
    });
    document.querySelectorAll('[data-view-note]').forEach(function(btn){
      btn.onclick = safe(function(){
        var w = workouts.find(function(x){ return x.id === btn.dataset.viewNote; });
        if(!w || !w.notes){ return; }
        openNoteViewModal(w.notes);
      });
    });
  }

  function refreshTableRegion(){
    var region = document.getElementById('wt-table-region');
    if(!region) return;
    region.innerHTML = buildTableWrapHtml();
    bindTableRegionEvents();
  }

  function bindDateSelects(){
    var jySel=document.getElementById('f-jy'), jmSel=document.getElementById('f-jm'), jdSel=document.getElementById('f-jd');
    if(!jySel) return;
    function refreshDays(){
      var jy=parseInt(jySel.value,10), jm=parseInt(jmSel.value,10), curDay=parseInt(jdSel.value,10);
      jdSel.innerHTML = dayOptions(jy,jm, Math.min(curDay, daysInJalaliMonth(jy,jm)));
      updateWeekdayTag();
    }
    function updateWeekdayTag(){
      var jy=parseInt(jySel.value,10), jm=parseInt(jmSel.value,10), jd=parseInt(jdSel.value,10);
      var tag=document.getElementById('f-weekday');
      if(tag) tag.textContent = 'Day: '+weekdayNameForJalali(jy,jm,jd);
    }
    jySel.onchange = safe(refreshDays); jmSel.onchange = safe(refreshDays); jdSel.onchange = safe(updateWeekdayTag);
  }

  function bindPacePreview(){
    var distEl = document.getElementById('f-distance');
    var preview = document.getElementById('wt-pace-preview');
    if(!preview) return;
    function update(){
      var dist = parseFloat((distEl && distEl.value) || 0);
      var h = document.getElementById('f-dur-h'), m = document.getElementById('f-dur-m'), s = document.getElementById('f-dur-s');
      var durSec = durToSec(h?h.value:0, m?m.value:0, s?s.value:0);
      preview.textContent = (dist>0 && durSec>0) ? paceFmt(paceSecPerKm(durSec,dist)) : '-';
    }
    if(distEl) distEl.oninput = safe(update);
    ['f-dur-h','f-dur-m','f-dur-s'].forEach(function(id){ var el=document.getElementById(id); if(el) el.onchange = safe(update); });
    update();
  }

  function bindRestPreview(){
    var preview = document.getElementById('wt-rest-preview');
    if(!preview) return;
    function update(){
      var dh=document.getElementById('f-dur-h'), dm=document.getElementById('f-dur-m'), ds=document.getElementById('f-dur-s');
      var th=document.getElementById('f-total-h'), tm=document.getElementById('f-total-m'), ts=document.getElementById('f-total-s');
      var trekSec = durToSec(dh?dh.value:0, dm?dm.value:0, ds?ds.value:0);
      var totalSec = durToSec(th?th.value:0, tm?tm.value:0, ts?ts.value:0);
      var restSec = totalSec - trekSec;
      preview.textContent = restSec >= 0 ? secToHMS(restSec) : 'Total is less than Trek!';
      preview.style.color = restSec >= 0 ? 'var(--run)' : 'var(--gym)';
    }
    ['f-dur-h','f-dur-m','f-dur-s','f-total-h','f-total-m','f-total-s'].forEach(function(id){
      var el = document.getElementById(id);
      if(el) el.onchange = safe(update);
    });
    update();
  }

  async function submitWorkout(){
    var sp = SPORTS[formSport];
    if(!sp){ showToast('Invalid activity type, pick it again from the list.', 'error'); return; }
    if(!currentProfileId){ showToast('Select a user first.', 'info'); return; }
    var jy=parseInt(getVal('f-jy'),10), jm=parseInt(getVal('f-jm'),10), jd=parseInt(getVal('f-jd'),10);
    if(!jy || !jm || !jd){ showToast('Pick a full date.', 'info'); return; }

    var durH=getVal('f-dur-h'), durM=getVal('f-dur-m'), durS=getVal('f-dur-s');
    var durationSec = durToSec(durH,durM,durS);
    var calories = parseFloat(getVal('f-calories'))||0;
    var isEdit = !!editingId;
    var base = isEdit ? workouts.find(function(x){ return x.id===editingId; }) : null;
    if(isEdit && !base){ showToast('This record no longer exists.', 'error'); editingId=null; render(); return; }

    var w = Object.assign({}, base || {id: uid(), profileId: currentProfileId, createdAt: new Date().toISOString()});
    w.sport = formSport; w.jy=jy; w.jm=jm; w.jd=jd; w.dayNum = j2d(jy,jm,jd);
    w.durationSec = durationSec; w.calories = calories;

    if(sp.hasLocation){ w.location = getVal('f-location'); } else { delete w.location; }
    if(sp.hasOD){ w.origin = getVal('f-origin'); w.destination = getVal('f-destination'); } else { delete w.origin; delete w.destination; }
    if(sp.hasDistance){ w.distance = parseFloat(getVal('f-distance'))||0; } else { delete w.distance; }
    if(sp.hasElevation){ w.elevation = parseFloat(getVal('f-elevation'))||0; } else { delete w.elevation; }
    if(sp.hasRest){
      var totalSec = durToSec(getVal('f-total-h'),getVal('f-total-m'),getVal('f-total-s'));
      w.restSec = Math.max(0, totalSec - durationSec);
    } else { delete w.restSec; }
    if(pendingNoteText.trim()){ w.notes = pendingNoteText.trim(); } else { delete w.notes; }

    sortState = {key:'dayNum', dir:'desc'};
    editingId = null;
    pendingNoteText = '';

    var dupProfileIds = [];
    document.querySelectorAll('[data-dup-profile]').forEach(function(cb){
      if(cb.checked) dupProfileIds.push(cb.dataset.dupProfile);
    });

    await dbAddOrUpdateWorkout(w);
    for(var i=0;i<dupProfileIds.length;i++){
      var copy = Object.assign({}, w, {id: uid(), profileId: dupProfileIds[i]});
      try{ await apiPost('/api/workouts', copy); }
      catch(e){ showError(e); }
    }
    await refreshAll();

    var extra = dupProfileIds.length ? (' (+ copied to '+dupProfileIds.length+' other user'+(dupProfileIds.length>1?'s':'')+')') : '';
    showToast(sp.icon+' '+sp.label+' '+(isEdit?'updated.':'added.')+extra, 'info');
  }
  function getVal(id){ var el=document.getElementById(id); return el? el.value : ''; }

  /* ================= Boot ================= */
  var resizeTimer = null;
  window.addEventListener('resize', function(){
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(drawAllCharts, 150);
  });
  refreshAll().then(startPolling).catch(function(e){ showError(e); });
})();
</script>
</body>
</html>
"""

_HTTP_STATUS_TEXT = {200: "OK", 400: "Bad Request", 404: "Not Found", 405: "Method Not Allowed", 500: "Internal Server Error"}


def route_get(path):
    """Shared GET router. Returns (status_code, content_type, body_bytes, extra_headers).
    Used by both the local BaseHTTPRequestHandler AND the WSGI `application`
    below, so local runs and cloud hosting always behave identically."""
    if path == "/" or path == "/index.html":
        body = INDEX_HTML.encode("utf-8")
        return 200, "text/html; charset=utf-8", body, [
            ("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0"),
            ("Pragma", "no-cache"),
        ]
    if path == "/api/profiles":
        return 200, "application/json; charset=utf-8", json.dumps(list_profiles()).encode("utf-8"), [("Cache-Control", "no-store")]
    if path == "/api/workouts":
        return 200, "application/json; charset=utf-8", json.dumps(list_workouts()).encode("utf-8"), [("Cache-Control", "no-store")]
    if path == "/api/ping":
        return 200, "application/json; charset=utf-8", json.dumps({"ok": True}).encode("utf-8"), []
    if path == "/api/status":
        payload = {"source": DB_SOURCE, "path": DB_PATH, "mirrorPath": MIRROR_PATH}
        return 200, "application/json; charset=utf-8", json.dumps(payload).encode("utf-8"), []
    if path == "/api/db/download":
        with open(DB_PATH, "rb") as f:
            body = f.read()
        return 200, "application/x-sqlite3", body, [("Content-Disposition", 'attachment; filename="sportdata.db"')]
    return 404, "application/json; charset=utf-8", json.dumps({"error": "not found"}).encode("utf-8"), []


def route_post(path, raw_body):
    """Shared POST router. Same (status, content_type, body, headers) contract as route_get."""
    if path == "/api/export/xlsx":
        data = json.loads(raw_body.decode("utf-8") or "{}")
        xlsx_bytes = build_xlsx_bytes(data.get("headers", []), data.get("rows", []))
        fname = data.get("filename", "sport-data.xlsx")
        return (200, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", xlsx_bytes,
                [("Content-Disposition", 'attachment; filename="%s"' % fname)])
    if path == "/api/db/upload":
        if raw_body[:16] != b"SQLite format 3\x00":
            msg = {"error": "That file doesn't look like a Sport Data database (.db)."}
            return 400, "application/json; charset=utf-8", json.dumps(msg).encode("utf-8"), []
        import shutil
        safety_copy = DB_PATH + ".before-upload"
        try:
            shutil.copy2(DB_PATH, safety_copy)
        except Exception:
            pass  # nothing to copy yet on a brand-new install, that's fine
        tmp_path = DB_PATH + ".uploading"
        with open(tmp_path, "wb") as f:
            f.write(raw_body)
        _replace_with_retry(tmp_path, DB_PATH)
        run_backup()
        return 200, "application/json; charset=utf-8", json.dumps({"ok": True}).encode("utf-8"), []
    data = json.loads(raw_body.decode("utf-8") or "{}")
    if path == "/api/profiles":
        upsert_profile(data)
        run_backup()
        return 200, "application/json; charset=utf-8", json.dumps({"ok": True}).encode("utf-8"), []
    if path == "/api/workouts":
        upsert_workout(data)
        run_backup()
        return 200, "application/json; charset=utf-8", json.dumps({"ok": True}).encode("utf-8"), []
    if path == "/api/import":
        bulk_import(data.get("profiles", []), data.get("workouts", []))
        run_backup()
        return 200, "application/json; charset=utf-8", json.dumps({"ok": True}).encode("utf-8"), []
    return 404, "application/json; charset=utf-8", json.dumps({"error": "not found"}).encode("utf-8"), []


def route_delete(path):
    """Shared DELETE router. Same (status, content_type, body, headers) contract."""
    if path.startswith("/api/profiles/"):
        delete_profile(path[len("/api/profiles/"):])
        run_backup()
        return 200, "application/json; charset=utf-8", json.dumps({"ok": True}).encode("utf-8"), []
    if path.startswith("/api/workouts/"):
        delete_workout(path[len("/api/workouts/"):])
        run_backup()
        return 200, "application/json; charset=utf-8", json.dumps({"ok": True}).encode("utf-8"), []
    return 404, "application/json; charset=utf-8", json.dumps({"error": "not found"}).encode("utf-8"), []


def _error_tuple(e):
    return 500, "application/json; charset=utf-8", json.dumps({"error": str(e)}).encode("utf-8"), []


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass  # keep the terminal quiet; errors are still surfaced via responses

    def _write_response(self, status, content_type, body, extra_headers):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for k, v in extra_headers:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urlparse(self.path).path
        try:
            result = route_get(path)
        except Exception as e:
            result = _error_tuple(e)
        self._write_response(*result)

    def do_POST(self):
        path = urlparse(self.path).path
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length) if length else b""
        try:
            result = route_post(path, raw)
        except Exception as e:
            result = _error_tuple(e)
        self._write_response(*result)

    def do_DELETE(self):
        path = urlparse(self.path).path
        try:
            result = route_delete(path)
        except Exception as e:
            result = _error_tuple(e)
        self._write_response(*result)


# ---------------------------------------------------------------------------
# WSGI entry point - for hosting on a service like PythonAnywhere, instead of
# running this file directly. Same routes, same database logic, just a
# different way of plugging into the web server. See the deployment notes
# near the top of this file.
# ---------------------------------------------------------------------------

def application(environ, start_response):
    method = environ.get("REQUEST_METHOD", "GET")
    path = environ.get("PATH_INFO", "/") or "/"
    try:
        if method == "GET":
            result = route_get(path)
        elif method == "POST":
            try:
                length = int(environ.get("CONTENT_LENGTH") or 0)
            except (TypeError, ValueError):
                length = 0
            raw = environ["wsgi.input"].read(length) if length else b""
            result = route_post(path, raw)
        elif method == "DELETE":
            result = route_delete(path)
        else:
            result = (405, "text/plain; charset=utf-8", b"Method Not Allowed", [])
    except Exception as e:
        result = _error_tuple(e)
    status, content_type, body, extra_headers = result
    status_line = "%d %s" % (status, _HTTP_STATUS_TEXT.get(status, "OK"))
    headers = [("Content-Type", content_type), ("Content-Length", str(len(body)))] + list(extra_headers)
    start_response(status_line, headers)
    return [body]


def get_local_ip():
    import socket
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def find_free_port(start_port, host):
    import socket
    port = start_port
    for _ in range(50):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((host, port))
                return port
            except OSError:
                port += 1
    raise RuntimeError("Could not find a free port")


def main():
    host = "0.0.0.0"  # listen on the network, not just this machine, so the other laptop can connect

    # Cloud mode: platforms like fly.io assign the port via $PORT and have
    # no browser or LAN of their own to talk about - keep it simple there.
    env_port = os.environ.get("PORT")
    if env_port:
        port = int(env_port)
        server = ThreadingHTTPServer((host, port), Handler)
        print("=" * 64)
        print(f" Sport Data is running in cloud mode on port {port}.")
        if DB_SOURCE == "dropbox":
            print(f" Reading/writing from: {DB_PATH}")
        else:
            print(f" Reading/writing from: {DB_PATH}")
        print("=" * 64)
        server.serve_forever()
        return

    # Local mode: exactly as before - this is what you use on your laptop,
    # completely independent of any hosting service.
    port = find_free_port(DEFAULT_PORT, host)
    server = ThreadingHTTPServer((host, port), Handler)
    local_url = f"http://127.0.0.1:{port}"
    lan_ip = get_local_ip()
    lan_url = f"http://{lan_ip}:{port}"
    print("=" * 64)
    print(" Sport Data is running.")
    print(f" On THIS computer, open:   {local_url}")
    print(f" On your OTHER laptop (same Wi-Fi/network), open:")
    print(f"   {lan_url}")
    print(f" Same address works from your iPhone too (Safari, same Wi-Fi).")
    print(" (Different locations? Use Tailscale and open that IP instead.)")
    if DB_SOURCE == "dropbox":
        print(f" Reading/writing from DROPBOX: {DB_PATH}")
        print(f" Mirrored to this computer's own folder: {MIRROR_PATH}")
    else:
        print(f" Dropbox folder not found here - using this computer's own copy: {DB_PATH}")
        print(f" (Will mirror to Dropbox when available: {MIRROR_PATH})")
    print(" Press Ctrl+C in this window to stop.")
    print("=" * 64)
    threading.Timer(0.6, lambda: webbrowser.open(local_url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.")
        server.shutdown()


if __name__ == "__main__":
    main()