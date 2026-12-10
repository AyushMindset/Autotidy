#!/usr/bin/env python3
"""AutoTidy - keeps Downloads and Desktop tidy. Runs locally, never deletes.

Commands:
  run [--all] [--dry-run]   sort files (default: only files newer than install)
  undo                      put back the files from the last tidy-up
  summary                   rebuild the summary page and open it
  refresh                   rebuild the summary and widget without opening anything
  init                      first-time setup (used by install.sh)
"""
import html
import json
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

HOME = Path.home()
APP = HOME / ".autotidy"
LOG = APP / "moves.jsonl"
STATE = APP / "state.json"
STATS = APP / "stats.json"
DOWNLOADS = HOME / "Downloads"
DESKTOP = HOME / "Desktop"
SUMMARY = DESKTOP / "AutoTidy Summary.html"

NOTIFY_EACH_TIDY = True      # small notification whenever files are sorted
SETTLE_SECONDS = 15          # leave files alone until they stop changing

CATEGORIES = {
    "Documents": "pdf doc docx pages txt md rtf odt epub ppt pptx key xls xlsx "
                 "numbers csv tsv ics",
    "Images": "jpg jpeg png gif heic webp svg bmp tiff tif raw psd ai",
    "Videos": "mp4 mov mkv avi webm m4v",
    "Audio": "mp3 wav m4a aac flac ogg aiff",
    "Archives": "zip rar 7z tar gz tgz bz2 xz",
    "Installers": "dmg pkg",
    "Code": "py ipynb html css js ts json xml yaml yml c cpp h java dart "
            "swift sh sql",
}
EXT = {e: cat for cat, exts in CATEGORIES.items() for e in exts.split()}
PARTIAL = {"crdownload", "download", "part", "partial", "tmp", "opdownload"}
SHOT = re.compile(
    r"^(Screenshot|Screen Recording)\s+(\d{4}-\d{2}-\d{2})\s+at\s+"
    r"(\d{1,2})\.(\d{2})\.(\d{2})(?:\s*([AP]M))?(.*)\.(png|jpg|jpeg|heic|mov|mp4)$",
    re.I,
)
COLORS = {"Documents": "#22d3ee", "Images": "#f472b6", "Videos": "#a78bfa",
          "Audio": "#34d399", "Archives": "#fbbf24", "Installers": "#fb923c",
          "Code": "#60a5fa", "Screenshots": "#e879f9"}


def load_json(path, default):
    try:
        return json.loads(path.read_text())
    except Exception:
        return default


def save_json(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1))
    tmp.replace(path)


def created(st):
    return getattr(st, "st_birthtime", st.st_mtime)


def unique(dst):
    if not dst.exists():
        return dst
    n = 2
    while True:
        cand = dst.with_name("%s (%d)%s" % (dst.stem, n, dst.suffix))
        if not cand.exists():
            return cand
        n += 1


def screenshot_name(m):
    kind, date, hh, mm, ss, ampm, extra, ext = m.groups()
    hh = int(hh)
    if ampm:
        ampm = ampm.upper()
        if ampm == "PM" and hh != 12:
            hh += 12
        if ampm == "AM" and hh == 12:
            hh = 0
    kind = "Screenshot" if kind.lower() == "screenshot" else "Screen Recording"
    return "%s %s %02d.%s.%s%s.%s" % (kind, date, hh, mm, ss, extra.rstrip(), ext.lower())


def plan(since, now):
    """Return (moves, waiting). moves = [(src, dst, category)]."""
    moves, waiting = [], False

    def candidates(folder):
        try:
            entries = sorted(folder.iterdir())
        except OSError:
            return
        for p in entries:
            if p.name.startswith(".") or p.is_symlink() or not p.is_file():
                continue
            if p == SUMMARY:
                continue
            ext = p.suffix.lower().lstrip(".")
            if ext in PARTIAL:
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            if created(st) < since:
                continue
            yield p, ext, st

    for p, ext, st in candidates(DOWNLOADS):
        cat = EXT.get(ext)
        if not cat:
            continue
        if now - st.st_mtime < SETTLE_SECONDS:
            waiting = True
            continue
        month = datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m")
        moves.append((p, DOWNLOADS / cat / month / p.name, cat))

    for p, ext, st in candidates(DESKTOP):
        m = SHOT.match(p.name)
        if not m:
            continue
        if now - st.st_mtime < SETTLE_SECONDS:
            waiting = True
            continue
        moves.append((p, DESKTOP / "Screenshots" / m.group(2)[:7] / screenshot_name(m),
                      "Screenshots"))
    return moves, waiting


def read_log():
    out = []
    if LOG.exists():
        for line in LOG.read_text().splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
    return out


def notify(title, text):
    if not shutil.which("osascript"):
        return
    script = "display notification %s with title %s" % (json.dumps(text), json.dumps(title))
    try:
        subprocess.run(["osascript", "-e", script], timeout=10,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass


def human(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return ("%d %s" % (n, unit)) if unit == "B" else ("%.1f %s" % (n, unit))
        n /= 1024.0


def build_stats(log):
    now = datetime.now()
    week_ago = (now - timedelta(days=7)).timestamp()
    week = [e for e in log if e["ts"] >= week_ago]
    by_cat, by_cat_week = {}, {}
    for e in log:
        by_cat[e["cat"]] = by_cat.get(e["cat"], 0) + 1
    for e in week:
        by_cat_week[e["cat"]] = by_cat_week.get(e["cat"], 0) + 1
    days = []
    for i in range(6, -1, -1):
        d = (now - timedelta(days=i)).date()
        n = sum(1 for e in week if datetime.fromtimestamp(e["ts"]).date() == d)
        days.append({"label": d.strftime("%a"), "n": n})
    recent = [{"name": Path(e["dst"]).name, "cat": e["cat"],
               "when": datetime.fromtimestamp(e["ts"]).strftime("%d %b, %H:%M")}
              for e in log[-8:][::-1]]
    stats = {
        "total": len(log), "week": len(week),
        "bytes_week": human(sum(e.get("size", 0) for e in week)),
        "bytes_total": human(sum(e.get("size", 0) for e in log)),
        "by_cat": by_cat, "by_cat_week": by_cat_week,
        "days": days, "recent": recent, "colors": COLORS,
        "updated": now.strftime("%d %b %Y, %H:%M"),
    }
    return stats


PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>AutoTidy Summary</title><style>
*{box-sizing:border-box;margin:0}
body{background:#07070d;color:#e7e9f5;font:15px/1.5 -apple-system,BlinkMacSystemFont,"SF Pro Text",sans-serif;
 min-height:100vh;padding:48px 24px;background-image:radial-gradient(600px 300px at 15% 0%,#22d3ee22,transparent),
 radial-gradient(600px 300px at 90% 10%,#e879f922,transparent)}
main{max-width:860px;margin:0 auto}
h1{font-size:34px;letter-spacing:-.02em;background:linear-gradient(90deg,#22d3ee,#e879f9);
 -webkit-background-clip:text;background-clip:text;color:transparent;display:inline-block}
.sub{color:#8b8fa8;margin:4px 0 28px}
.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:14px}
.card{background:#10101a;border:1px solid #23243a;border-radius:16px;padding:20px;
 box-shadow:0 0 24px #22d3ee0d}
.num{font-size:40px;font-weight:700;letter-spacing:-.03em;color:#fff;text-shadow:0 0 18px #22d3ee88}
.lbl{color:#8b8fa8;font-size:12px;text-transform:uppercase;letter-spacing:.1em}
h2{font-size:12px;text-transform:uppercase;letter-spacing:.12em;color:#8b8fa8;margin-bottom:14px}
.wide{margin-top:14px}
.bars{display:flex;align-items:flex-end;gap:10px;height:130px}
.bars div{flex:1;display:flex;flex-direction:column;justify-content:flex-end;align-items:center;height:100%;gap:6px}
.bars i{display:block;width:100%;border-radius:6px 6px 2px 2px;min-height:3px;
 background:linear-gradient(180deg,#22d3ee,#6366f1);box-shadow:0 0 14px #22d3ee66}
.bars span{font-size:11px;color:#8b8fa8}.bars b{font-size:11px;color:#cfd3ea;font-weight:600}
.row{display:flex;align-items:center;gap:10px;margin:9px 0}
.row .name{width:110px}.row .track{flex:1;height:8px;background:#1a1b2b;border-radius:9px;overflow:hidden}
.row .fill{height:100%;border-radius:9px}.row .n{width:36px;text-align:right;color:#cfd3ea}
.two{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-top:14px}
.file{display:flex;justify-content:space-between;gap:12px;padding:7px 0;border-bottom:1px solid #1a1b2b}
.file:last-child{border:0}.file .fn{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.file .when{color:#8b8fa8;font-size:12px;white-space:nowrap}
.dot{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:8px}
.empty{color:#8b8fa8}
#q{width:100%;padding:10px 14px;border-radius:10px;border:1px solid #23243a;background:#0b0b13;color:#e7e9f5;
 font:inherit;outline:none;margin-bottom:10px}#q:focus{border-color:#22d3ee;box-shadow:0 0 12px #22d3ee44}
.hist{max-height:520px;overflow:auto}
.h{display:grid;grid-template-columns:minmax(0,2fr) 100px minmax(0,1.4fr) 110px;gap:12px;align-items:center;
 padding:7px 0;border-bottom:1px solid #1a1b2b;font-size:13px}
.h a{color:#e7e9f5;text-decoration:none;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.h a:hover{color:#22d3ee}.h .gone{color:#5d6079}
.h span{color:#8b8fa8;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.h .when{text-align:right;font-size:12px}
.del{display:none}
.native .h{grid-template-columns:minmax(0,2fr) 100px minmax(0,1.4fr) 110px 62px}
.native .del{display:block}
button.del{font:inherit;font-size:12px;color:#fda4af;background:transparent;border:1px solid #4c1d2a;border-radius:8px;
 padding:3px 8px;cursor:pointer}button.del:hover{background:#f43f5e;border-color:#f43f5e;color:#fff}
.h.gone a{color:#5d6079;text-decoration:line-through}.h.gone span{color:#5d6079}
footer{color:#5d6079;font-size:12px;margin-top:24px}
@media(max-width:640px){.grid,.two{grid-template-columns:1fr}}
</style></head><body><main>
<h1>AutoTidy</h1><p class="sub">Your Mac, quietly organised. Updated __UPDATED__</p>
<div class="grid">
<div class="card"><div class="num">__WEEK__</div><div class="lbl">files cleaned this week</div></div>
<div class="card"><div class="num">__BYTES__</div><div class="lbl">sorted this week</div></div>
<div class="card"><div class="num">__TOTAL__</div><div class="lbl">files cleaned all time</div></div>
</div>
<div class="card wide"><h2>Last 7 days</h2><div class="bars">__BARS__</div></div>
<div class="two">
<div class="card"><h2>By type, all time</h2>__CATS__</div>
<div class="card"><h2>Recently tidied</h2>__RECENT__</div>
</div>
<div class="card wide"><h2>All tidied files (__COUNT__)</h2>
<input id="q" type="search" placeholder="Search by name, type or folder..." autocomplete="off">
<div class="hist" id="hist">__HISTORY__</div><p class="empty" id="none" style="display:none">No matching files.</p></div>
<script>
var q=document.getElementById('q'),rows=[].slice.call(document.querySelectorAll('#hist .h'));
q.addEventListener('input',function(){var t=q.value.toLowerCase(),n=0;
rows.forEach(function(r){var ok=r.getAttribute('data-s').indexOf(t)>-1;r.style.display=ok?'':'none';if(ok)n++;});
document.getElementById('none').style.display=n?'none':'';});
var bridge=window.webkit&&window.webkit.messageHandlers&&window.webkit.messageHandlers.autotidy;
if(bridge){document.body.className+=' native';
document.getElementById('hist').addEventListener('click',function(ev){var b=ev.target.closest('button.del');if(!b)return;
var r=b.closest('.h');bridge.postMessage({id:r.id,path:r.getAttribute('data-path')});});}
function markGone(id){var r=document.getElementById(id);if(!r)return;r.className+=' gone';
var b=r.querySelector('button.del');if(b){var sp=document.createElement('span');sp.className='del';b.parentNode.replaceChild(sp,b);}
var a=r.querySelector('a');if(a){a.removeAttribute('href');a.removeAttribute('title');}}
</script>
<footer>Everything runs on this Mac. AutoTidy never deletes anything by itself. To put the last batch back: python3 ~/.autotidy/autotidy.py undo</footer>
</main></body></html>"""


def write_summary(stats, log):
    mx = max([d["n"] for d in stats["days"]] + [1])
    bars = "".join(
        '<div><b>%s</b><i style="height:%d%%"></i><span>%s</span></div>'
        % (d["n"] or "", round(100 * d["n"] / mx * 0.8), d["label"]) for d in stats["days"])
    cats = sorted(stats["by_cat"].items(), key=lambda kv: -kv[1])
    cmx = max([n for _, n in cats] + [1])
    cat_html = "".join(
        '<div class="row"><span class="name">%s</span><span class="track">'
        '<span class="fill" style="display:block;width:%d%%;background:%s;box-shadow:0 0 10px %s"></span>'
        '</span><span class="n">%d</span></div>'
        % (c, round(100 * n / cmx), COLORS.get(c, "#22d3ee"), COLORS.get(c, "#22d3ee"), n)
        for c, n in cats) or '<p class="empty">Nothing sorted yet.</p>'
    recent = "".join(
        '<div class="file"><span class="fn"><span class="dot" style="background:%s"></span>%s</span>'
        '<span class="when">%s</span></div>'
        % (COLORS.get(r["cat"], "#22d3ee"), html.escape(r["name"]), r["when"])
        for r in stats["recent"]) or '<p class="empty">New downloads will show up here.</p>'
    rows = []
    for index in range(len(log) - 1, -1, -1):
        e = log[index]
        dst = Path(e["dst"])
        try:
            folder = str(dst.parent.relative_to(HOME))
        except ValueError:
            folder = str(dst.parent)
        try:
            present = dst.exists()
        except OSError:
            present = True
        name = html.escape(dst.name)
        color = COLORS.get(e["cat"], "#22d3ee")
        when = datetime.fromtimestamp(e["ts"]).strftime("%d %b %Y, %H:%M")
        search = html.escape(("%s %s %s" % (dst.name, e["cat"], folder)).lower(), quote=True)
        dot = '<span class="dot" style="background:%s"></span>' % color
        if present:
            link = '<a href="%s" title="Was: %s">%s%s</a>' % (
                html.escape(dst.as_uri(), quote=True), html.escape(Path(e["src"]).name, quote=True), dot, name)
            button = '<button class="del" title="Move to Trash">Delete</button>'
            cls = "h"
        else:
            link = '<a>%s%s</a>' % (dot, name)
            button = '<span class="del"></span>'
            cls = "h gone"
        rows.append(
            '<div class="%s" id="r%d" data-s="%s" data-path="%s">%s<span>%s</span><span>%s</span>'
            '<span class="when">%s</span>%s</div>'
            % (cls, index, search, html.escape(str(dst), quote=True), link, e["cat"],
               html.escape(folder), when, button))
    history = "".join(rows) or '<p class="empty">Nothing sorted yet.</p>'
    page = (PAGE.replace("__UPDATED__", stats["updated"])
            .replace("__COUNT__", str(len(log))).replace("__HISTORY__", history)
            .replace("__WEEK__", str(stats["week"]))
            .replace("__BYTES__", stats["bytes_week"])
            .replace("__TOTAL__", str(stats["total"]))
            .replace("__BARS__", bars).replace("__CATS__", cat_html)
            .replace("__RECENT__", recent))
    # Copy shown inside the AutoTidy window (opened by clicking the widget).
    tmp = APP / "summary.tmp"
    tmp.write_text(page, encoding="utf-8")
    tmp.replace(APP / "summary.html")
    # Copy on the Desktop, for opening in a browser.
    try:
        SUMMARY.write_text(page, encoding="utf-8")
        return True
    except OSError:
        return False

WIDGET = """<!doctype html><html><head><meta charset="utf-8"><style>
*{box-sizing:border-box;margin:0}
html,body{background:transparent;overflow:hidden;-webkit-user-select:none;cursor:default}
body{font:12px/1.4 -apple-system,BlinkMacSystemFont,sans-serif;color:#e7e9f5;padding:12px}
.card{width:276px;padding:18px 20px;border-radius:20px;background:rgba(9,9,16,.78);
 border:1px solid rgba(34,211,238,.35);box-shadow:0 0 12px rgba(34,211,238,.25)}
.time{font-size:54px;font-weight:700;letter-spacing:-.03em;line-height:1;color:#fff;
 text-shadow:0 0 20px rgba(34,211,238,.7)}
.date{color:#9aa0bd;margin:6px 0 14px;font-size:13px}
.hr{height:1px;background:linear-gradient(90deg,#22d3ee,#e879f9,transparent);opacity:.6;margin-bottom:12px}
.title{font-size:10px;letter-spacing:.16em;text-transform:uppercase;color:#22d3ee}
.line{display:flex;align-items:baseline;gap:8px;margin:2px 0 10px}
.big{font-size:30px;font-weight:700;color:#fff}
.sub{color:#9aa0bd}
.bars{display:flex;align-items:flex-end;gap:6px;height:44px}
.col{flex:1;display:flex;flex-direction:column;justify-content:flex-end;align-items:center;height:100%}
.bar{width:100%;min-height:2px;border-radius:4px 4px 1px 1px;background:linear-gradient(180deg,#22d3ee,#e879f9)}
.day{font-size:9px;color:#9aa0bd;margin-top:3px}
.recent{margin-top:12px;border-top:1px solid rgba(255,255,255,.08);padding-top:8px}
.file{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;padding:2px 0;color:#cfd3ea}
.dot{display:inline-block;width:6px;height:6px;border-radius:50%;margin-right:7px}
.foot{margin-top:8px;font-size:10px;color:#6d7190}
</style></head><body><div class="card">
<div class="time" id="t">--:--</div><div class="date" id="d"></div><div class="hr"></div>
<div class="title">AutoTidy</div>
<div class="line"><span class="big">__WEEK__</span><span class="sub">files cleaned this week</span></div>
<div class="bars">__BARS__</div>
<div class="recent">__RECENT__</div>
<div class="foot">__BYTES__ this week &middot; __TOTAL__ files all time</div>
</div><script>
function tick(){var n=new Date();
document.getElementById('t').textContent=n.toLocaleTimeString([], {hour:'2-digit',minute:'2-digit',hour12:false});
document.getElementById('d').textContent=n.toLocaleDateString([], {weekday:'long',day:'numeric',month:'long'});}
tick();setInterval(tick,1000);
</script></body></html>"""


def write_widget(stats):
    mx = max([d["n"] for d in stats["days"]] + [1])
    bars = "".join('<div class="col"><div class="bar" style="height:%dpx"></div>'
                   '<div class="day">%s</div></div>' % (round(32.0 * d["n"] / mx), d["label"])
                   for d in stats["days"])
    recent = "".join('<div class="file"><span class="dot" style="background:%s"></span>%s</div>'
                     % (COLORS.get(r["cat"], "#22d3ee"), html.escape(r["name"]))
                     for r in stats["recent"][:3]) or '<div class="file">New downloads will show up here.</div>'
    page = (WIDGET.replace("__WEEK__", str(stats["week"])).replace("__BYTES__", stats["bytes_week"])
            .replace("__BARS__", bars).replace("__RECENT__", recent)
            .replace("__TOTAL__", str(stats["total"])))
    target = APP / "widget.html"
    try:
        if target.read_text(encoding="utf-8") == page:
            return
    except OSError:
        pass
    tmp = APP / "widget.tmp"
    tmp.write_text(page, encoding="utf-8")
    tmp.replace(target)


def refresh(force=True):
    """Rebuild stats, widget and summary. With force=False, only when something changed."""
    skip = ("updated", "summary_ok")
    old = load_json(STATS, {})
    log = read_log()
    stats = build_stats(log)
    same = ({k: v for k, v in old.items() if k not in skip}
            == {k: v for k, v in stats.items() if k not in skip})
    if same and not force and old.get("summary_ok") and (APP / "widget.html").exists():
        return old
    write_widget(stats)
    stats["summary_ok"] = write_summary(stats, log)
    save_json(STATS, stats)
    return stats


def cmd_run(sort_all=False, dry=False):
    APP.mkdir(exist_ok=True)
    state = load_json(STATE, {})
    since = 0 if sort_all else state.get("since", 0)
    batch = int(time.time())
    moved = 0
    for _ in range(12):
        moves, waiting = plan(since, time.time())
        if dry:
            for src, dst, cat in moves:
                print("%-11s %s  ->  %s" % (cat, src.name, dst.relative_to(HOME)))
            print("%d file(s) would be moved." % len(moves))
            return
        for src, dst, cat in moves:
            try:
                size = src.stat().st_size
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst = unique(dst)
                shutil.move(str(src), str(dst))
            except OSError as e:
                print("Skipped %s: %s" % (src.name, e))
                continue
            with LOG.open("a") as f:
                f.write(json.dumps({"ts": time.time(), "batch": batch, "src": str(src),
                                    "dst": str(dst), "cat": cat, "size": size}) + "\n")
            moved += 1
        if not waiting:
            break
        time.sleep(10)
    stats = refresh(force=bool(moved))
    if moved:
        print("Tidied %d file(s)." % moved)
        if NOTIFY_EACH_TIDY:
            notify("AutoTidy", "Tidied %d file%s" % (moved, "" if moved == 1 else "s"))
    if time.time() - state.get("last_weekly", 0) >= 7 * 86400:
        if state.get("last_weekly"):
            notify("AutoTidy weekly summary", "Cleaned %d files (%s) this week. "
                   "Full summary is on your Desktop." % (stats["week"], stats["bytes_week"]))
        state["last_weekly"] = time.time()
        save_json(STATE, state)


def cmd_undo():
    log = read_log()
    if not log:
        print("Nothing to undo.")
        return
    batch = log[-1]["batch"]
    keep, back = [e for e in log if e["batch"] != batch], 0
    for e in [e for e in log if e["batch"] == batch]:
        src, dst = Path(e["src"]), Path(e["dst"])
        try:
            if dst.exists():
                shutil.move(str(dst), str(unique(src)))
                back += 1
        except OSError as err:
            print("Could not restore %s: %s" % (dst.name, err))
            keep.append(e)
    LOG.write_text("".join(json.dumps(e) + "\n" for e in keep))
    refresh()
    print("Put back %d file(s)." % back)


def cmd_init():
    APP.mkdir(exist_ok=True)
    state = load_json(STATE, {})
    state.setdefault("since", time.time())
    state.setdefault("last_weekly", time.time())
    save_json(STATE, state)
    refresh()


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "run"
    if cmd == "run":
        cmd_run(sort_all="--all" in argv, dry="--dry-run" in argv)
    elif cmd == "undo":
        cmd_undo()
    elif cmd == "init":
        cmd_init()
    elif cmd == "refresh":
        APP.mkdir(exist_ok=True)
        refresh()
    elif cmd == "summary":
        APP.mkdir(exist_ok=True)
        refresh()
        if shutil.which("open"):
            subprocess.run(["open", str(SUMMARY)])
    else:
        print(__doc__)


if __name__ == "__main__":
    main(sys.argv)
