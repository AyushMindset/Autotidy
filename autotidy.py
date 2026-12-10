#!/usr/bin/env python3
"""AutoTidy - keeps Downloads and Desktop tidy. Runs locally, never deletes.

Commands:
  run [--all] [--dry-run]   sort files (default: only files newer than install)
  undo                      put back the files from the last tidy-up
  summary                   rebuild the summary page and open it
  refresh                   rebuild the summary and widget without opening anything
  pause / resume            stop or restart the automatic tidy-up
  init                      first-time setup (used by install.sh)
"""
import hashlib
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
    recent = [{"name": Path(e["dst"]).name, "cat": e["cat"], "path": e["dst"],
               "when": datetime.fromtimestamp(e["ts"]).strftime("%d %b, %H:%M")}
              for e in log[-8:][::-1]]
    stats = {
        "total": len(log), "week": len(week),
        "bytes_week": human(sum(e.get("size", 0) for e in week)),
        "bytes_total": human(sum(e.get("size", 0) for e in log)),
        "by_cat": by_cat, "by_cat_week": by_cat_week,
        "days": days, "recent": recent, "colors": COLORS,
        "updated": now.strftime("%d %b %Y, %H:%M"),
        "paused": bool(load_json(STATE, {}).get("paused")),
    }
    return stats


PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>AutoTidy</title><style>
*{box-sizing:border-box;margin:0}
body{background:#07070d;color:#e7e9f5;font:14px/1.5 -apple-system,BlinkMacSystemFont,"SF Pro Text",sans-serif;
 min-height:100vh;padding:28px 24px 40px;background-image:radial-gradient(600px 300px at 15% 0%,#22d3ee22,transparent),
 radial-gradient(600px 300px at 90% 10%,#e879f922,transparent);background-attachment:fixed}
main{max-width:940px;margin:0 auto}
header{display:flex;align-items:flex-end;justify-content:space-between;gap:16px;flex-wrap:wrap}
h1{font-size:30px;letter-spacing:-.02em;background:linear-gradient(90deg,#22d3ee,#e879f9);
 -webkit-background-clip:text;background-clip:text;color:transparent;display:inline-block}
.sub{color:#8b8fa8;font-size:13px}
.actions{display:none;gap:8px;flex-wrap:wrap}.native .actions{display:flex}
button{font:inherit;font-size:13px;color:#e7e9f5;background:#141523;border:1px solid #2a2c45;border-radius:10px;
 padding:7px 12px;cursor:pointer;white-space:nowrap;flex:none}
button:hover{border-color:#22d3ee;box-shadow:0 0 12px #22d3ee33}
button.primary{background:linear-gradient(90deg,#0e7490,#7e22ce);border-color:transparent}
button.danger{color:#fda4af;border-color:#4c1d2a;background:transparent}
button.danger:hover{background:#f43f5e;border-color:#f43f5e;color:#fff;box-shadow:none}
button.small{font-size:12px;padding:3px 8px;border-radius:8px}
.tabs{display:flex;gap:6px;margin:20px 0 16px;border-bottom:1px solid #1c1d2e}
.tab{background:transparent;border:0;border-bottom:2px solid transparent;border-radius:0;padding:9px 14px;color:#8b8fa8;font-size:14px}
.tab:hover{box-shadow:none;color:#e7e9f5}.tab.on{color:#fff;border-bottom-color:#22d3ee}
.badge{display:inline-block;margin-left:6px;padding:0 7px;border-radius:9px;background:#1c1d2e;color:#cfd3ea;font-size:11px}
.badge.hot{background:#7e22ce;color:#fff}
section{display:none}section.on{display:block}
.grid{display:grid;grid-template-columns:repeat(4,1fr);gap:12px}
.card{background:#10101a;border:1px solid #23243a;border-radius:16px;padding:18px;box-shadow:0 0 24px #22d3ee0d}
.num{font-size:32px;font-weight:700;letter-spacing:-.03em;color:#fff;text-shadow:0 0 18px #22d3ee88}
.lbl{color:#8b8fa8;font-size:11px;text-transform:uppercase;letter-spacing:.1em}
h2{font-size:12px;text-transform:uppercase;letter-spacing:.12em;color:#8b8fa8;margin-bottom:12px}
.wide{margin-top:12px}.two{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-top:12px}
.bars{display:flex;align-items:flex-end;gap:10px;height:120px}
.bars div{flex:1;display:flex;flex-direction:column;justify-content:flex-end;align-items:center;height:100%;gap:6px}
.bars i{display:block;width:100%;border-radius:6px 6px 2px 2px;min-height:3px;background:linear-gradient(180deg,#22d3ee,#6366f1);box-shadow:0 0 14px #22d3ee66}
.bars span{font-size:11px;color:#8b8fa8}.bars b{font-size:11px;color:#cfd3ea;font-weight:600}
.row{display:flex;align-items:center;gap:10px;margin:8px 0;cursor:pointer}
.row .name{width:96px}.row .track{flex:1;height:8px;background:#1a1b2b;border-radius:9px;overflow:hidden}
.row .fill{display:block;height:100%;border-radius:9px}.row .n{width:118px;text-align:right;color:#cfd3ea;font-size:12px}
.dot{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:8px;flex:none}
.toolbar{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-bottom:10px}
input[type=search],select{font:inherit;color:#e7e9f5;background:#0b0b13;border:1px solid #23243a;border-radius:10px;padding:8px 12px;outline:none}
input[type=search]{flex:1;min-width:200px}input[type=search]:focus,select:focus{border-color:#22d3ee;box-shadow:0 0 12px #22d3ee44}
.chips{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:10px}
.chip{font-size:12px;padding:4px 10px;border-radius:99px}.chip.on{border-color:#22d3ee;color:#fff;background:#0e3a4a}
.check{color:#8b8fa8;font-size:12px;display:flex;align-items:center;gap:6px}
.bulk{display:none;align-items:center;gap:10px;padding:8px 12px;margin-bottom:10px;border:1px solid #4c1d2a;border-radius:10px;background:#1a0f16}
.bulk.on{display:flex}
.list{max-height:560px;overflow:auto}
.f{display:grid;grid-template-columns:minmax(0,2.2fr) 88px minmax(0,1.3fr) 72px 104px;gap:10px;align-items:center;
 padding:7px 2px;border-bottom:1px solid #1a1b2b;font-size:13px}
.native .f{grid-template-columns:18px minmax(0,2.2fr) 88px minmax(0,1.2fr) 72px 104px 118px}
.f .sel,.f .acts{display:none}.native .f .sel{display:block}.native .f .acts{display:flex;gap:6px;justify-content:flex-end}
.f a{color:#e7e9f5;text-decoration:none;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;cursor:pointer;display:flex;align-items:center}
.f a:hover{color:#22d3ee}.f span{color:#8b8fa8;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.f .r{text-align:right;font-size:12px}
.f.gone a{color:#5d6079;text-decoration:line-through;cursor:default}.f.gone span{color:#5d6079}
.f.head{font-size:11px;text-transform:uppercase;letter-spacing:.08em;border-bottom:1px solid #23243a}
.f.head span{color:#6d7190}
.empty{color:#8b8fa8;padding:10px 0}
.group{margin-top:12px}.ghead{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;margin-bottom:8px}
.ghead h3{font-size:15px;color:#fff}.ghead p{color:#8b8fa8;font-size:13px}
.free{font-size:22px;font-weight:700;color:#fff;text-shadow:0 0 16px #e879f988}
.paused{display:inline-block;margin-left:10px;padding:1px 9px;border-radius:99px;background:#78350f;color:#fde68a;font-size:11px;vertical-align:middle}
footer{color:#5d6079;font-size:12px;margin-top:22px}
@media(max-width:720px){.grid{grid-template-columns:1fr 1fr}.two{grid-template-columns:1fr}}
</style></head><body><main>
<header><div><h1>AutoTidy</h1><span class="paused" id="paused" style="display:none">Paused</span>
<p class="sub" id="updated"></p></div>
<div class="actions">
<button class="primary" id="a-tidy" title="Sort anything waiting in Downloads and on the Desktop right now">Tidy now</button>
<button id="a-undo" title="Put the files from the last tidy-up back where they were">Undo last tidy-up</button>
<button id="a-folder" title="Open the Downloads folder in Finder">Open Downloads</button>
<button id="a-pause"></button>
</div></header>
<div class="tabs">
<button class="tab" data-tab="overview">Overview</button>
<button class="tab" data-tab="files">Files<span class="badge" id="b-files"></span></button>
<button class="tab" data-tab="clean">Clean up<span class="badge" id="b-clean"></span></button>
</div>
<section id="overview">
<div class="grid">
<div class="card"><div class="num" id="n-week"></div><div class="lbl">files cleaned this week</div></div>
<div class="card"><div class="num" id="n-bytes"></div><div class="lbl">sorted this week</div></div>
<div class="card"><div class="num" id="n-total"></div><div class="lbl">files cleaned all time</div></div>
<div class="card"><div class="num" id="n-kept"></div><div class="lbl">kept in tidy folders</div></div>
</div>
<div class="card wide"><h2>Last 7 days</h2><div class="bars" id="bars"></div></div>
<div class="two">
<div class="card"><h2>By type (click to see the files)</h2><div id="cats"></div></div>
<div class="card"><h2>Recently tidied</h2><div id="recent"></div></div>
</div></section>
<section id="files"><div class="card">
<div class="toolbar"><input id="q" type="search" placeholder="Search by name, type or folder..." autocomplete="off">
<select id="sort"><option value="new">Newest first</option><option value="old">Oldest first</option>
<option value="big">Largest first</option><option value="name">Name A to Z</option></select>
<label class="check"><input type="checkbox" id="gone"> Show removed</label></div>
<div class="chips" id="chips"></div>
<div class="bulk" id="bulk"><span id="bulk-n"></span><button class="danger small" id="bulk-del">Move selected to Trash</button>
<button class="small" id="bulk-clear">Clear selection</button></div>
<div class="f head"><span class="sel"></span><span>Name</span><span>Type</span><span>Folder</span><span class="r">Size</span><span class="r">Tidied</span><span class="acts"></span></div>
<div class="list" id="list"></div>
</div></section>
<section id="clean"><div class="card">
<div class="ghead"><div><h2>Clean-up suggestions</h2><p class="sub">Files AutoTidy sorted that you may no longer need. Nothing is removed unless you click, and everything goes to the Trash, where it can be put back.</p></div>
<div style="text-align:right;flex:none"><div class="free" id="free"></div><div class="lbl">could be freed</div></div></div>
</div><div id="groups"></div></section>
<footer>Everything runs on this Mac. AutoTidy never deletes anything by itself.</footer>
</main>
<script>var DATA=__DATA__;</script>
<script>
(function(){
var D=DATA,F=D.files,byI={};F.forEach(function(f){byI[f.i]=f;});
var bridge=window.webkit&&window.webkit.messageHandlers&&window.webkit.messageHandlers.autotidy;
if(bridge)document.body.className+=' native';
var S={tab:'overview',q:'',cat:'All',sort:'new',gone:false,y:0},picked={};
/* Remember the tab, search and scroll position across reloads (window.name survives a reload). */
try{var saved=JSON.parse(window.name||'null');if(saved&&saved.autotidy)for(var k in saved.autotidy)S[k]=saved.autotidy[k];}catch(e){}
function save(){S.y=window.scrollY;try{window.name=JSON.stringify({autotidy:S});}catch(e){}}
function send(m){if(bridge){save();bridge.postMessage(m);}}
function $(id){return document.getElementById(id);}
function el(tag,cls,text){var e=document.createElement(tag);if(cls)e.className=cls;if(text!=null)e.textContent=text;return e;}
function size(n){var u=['B','KB','MB','GB'],i=0;while(n>=1024&&i<3){n/=1024;i++;}return (i?n.toFixed(1):Math.round(n))+' '+u[i];}
function day(ts){return new Date(ts*1000).toLocaleDateString([], {day:'numeric',month:'short',year:'numeric'});}
function ago(ts){var d=Math.floor((Date.now()/1000-ts)/86400);return d<1?'today':d===1?'1 day old':d+' days old';}
function color(c){return D.colors[c]||'#22d3ee';}
function dot(c){var s=el('span','dot');s.style.background=color(c);return s;}
function trash(list,label){send({action:'trash',paths:list.map(function(f){return f.path;}),label:label||''});}
function nameLink(f){var a=el('a');a.appendChild(dot(f.cat));a.appendChild(document.createTextNode(f.name));
 if(f.present){a.title='Click to open'+(f.was&&f.was!==f.name?'. Was: '+f.was:'');
  if(bridge)a.addEventListener('click',function(){send({action:'open',path:f.path});});else a.href=f.uri;}
 return a;}
function actions(f){var w=el('span','acts');if(!f.present)return w;
 var s=el('button','small','Show');s.title='Show in Finder';s.addEventListener('click',function(){send({action:'reveal',path:f.path});});
 var d=el('button','small danger','Delete');d.title='Move to Trash';d.addEventListener('click',function(){trash([f]);});
 w.appendChild(s);w.appendChild(d);return w;}

/* header */
$('updated').textContent='Your Mac, quietly organised. Updated '+D.updated;
if(D.paused)$('paused').style.display='';
$('a-pause').textContent=D.paused?'Resume auto-tidy':'Pause auto-tidy';
$('a-pause').addEventListener('click',function(){send({action:'command',command:D.paused?'resume':'pause'});});
$('a-tidy').addEventListener('click',function(){send({action:'command',command:'tidy'});});
$('a-folder').addEventListener('click',function(){send({action:'folder'});});
if(!D.last_batch)$('a-undo').disabled=true,$('a-undo').style.opacity=.4;
$('a-undo').addEventListener('click',function(){if(D.last_batch)send({action:'command',command:'undo',
 confirm:'Put back the '+D.last_batch+' file'+(D.last_batch===1?'':'s')+' from the last tidy-up?'});});

/* tabs */
var tabs=[].slice.call(document.querySelectorAll('.tab'));
function show(t){S.tab=t;tabs.forEach(function(b){b.className='tab'+(b.getAttribute('data-tab')===t?' on':'');});
 ['overview','files','clean'].forEach(function(id){$(id).className=id===t?'on':'';});save();}
tabs.forEach(function(b){b.addEventListener('click',function(){show(b.getAttribute('data-tab'));window.scrollTo(0,0);});});

/* overview */
var present=F.filter(function(f){return f.present;});
$('n-week').textContent=D.stats.week;$('n-bytes').textContent=D.stats.bytes_week;$('n-total').textContent=D.stats.total;
$('n-kept').textContent=size(present.reduce(function(s,f){return s+f.size;},0));
var mx=Math.max.apply(null,D.stats.days.map(function(d){return d.n;}).concat([1]));
D.stats.days.forEach(function(d){var c=el('div');c.appendChild(el('b','',d.n||''));var i=el('i');i.style.height=Math.round(80*d.n/mx)+'%';
 c.appendChild(i);c.appendChild(el('span','',d.label));$('bars').appendChild(c);});
var cats={};present.forEach(function(f){var c=cats[f.cat]||(cats[f.cat]={n:0,size:0});c.n++;c.size+=f.size;});
var catNames=Object.keys(cats).sort(function(a,b){return cats[b].size-cats[a].size;});
var cmx=Math.max.apply(null,catNames.map(function(c){return cats[c].size;}).concat([1]));
catNames.forEach(function(c){var r=el('div','row');r.title='Show '+c+' files';r.appendChild(el('span','name',c));
 var t=el('span','track'),fl=el('span','fill');fl.style.width=Math.max(2,Math.round(100*cats[c].size/cmx))+'%';fl.style.background=color(c);
 t.appendChild(fl);r.appendChild(t);r.appendChild(el('span','n',cats[c].n+' · '+size(cats[c].size)));
 r.addEventListener('click',function(){S.cat=c;S.q='';$('q').value='';show('files');renderFiles();window.scrollTo(0,0);});$('cats').appendChild(r);});
if(!catNames.length)$('cats').appendChild(el('p','empty','Nothing sorted yet.'));
F.slice().sort(function(a,b){return b.ts-a.ts;}).slice(0,8).forEach(function(f){var r=el('div','f');r.style.gridTemplateColumns='minmax(0,1fr) 96px';
 if(!f.present)r.className+=' gone';r.appendChild(nameLink(f));r.appendChild(el('span','r',day(f.ts)));$('recent').appendChild(r);});
if(!F.length)$('recent').appendChild(el('p','empty','New downloads will show up here.'));

/* files */
$('b-files').textContent=present.length;
var chipNames=['All'].concat(Object.keys(cats).sort());
function renderChips(){$('chips').innerHTML='';chipNames.forEach(function(c){var b=el('button','chip'+(S.cat===c?' on':''),c);
 b.addEventListener('click',function(){S.cat=c;renderFiles();});$('chips').appendChild(b);});}
function renderBulk(){var n=Object.keys(picked).length;$('bulk').className='bulk'+(n?' on':'');
 $('bulk-n').textContent=n+' selected';}
function renderFiles(){renderChips();var q=S.q.toLowerCase();
 var rows=F.filter(function(f){return (S.gone||f.present)&&(S.cat==='All'||f.cat===S.cat)&&
  (!q||(f.name+' '+f.cat+' '+f.folder).toLowerCase().indexOf(q)>-1);});
 rows.sort(S.sort==='old'?function(a,b){return a.ts-b.ts;}:S.sort==='big'?function(a,b){return b.size-a.size;}:
  S.sort==='name'?function(a,b){return a.name.toLowerCase()<b.name.toLowerCase()?-1:1;}:function(a,b){return b.ts-a.ts;});
 var L=$('list');L.innerHTML='';
 rows.forEach(function(f){var r=el('div','f'+(f.present?'':' gone'));
  var c=el('span','sel');if(f.present){var cb=el('input');cb.type='checkbox';cb.checked=!!picked[f.i];
   cb.addEventListener('change',function(){if(cb.checked)picked[f.i]=1;else delete picked[f.i];renderBulk();});c.appendChild(cb);}
  r.appendChild(c);r.appendChild(nameLink(f));r.appendChild(el('span','',f.cat));var fo=el('span','',f.folder);fo.title=f.folder;r.appendChild(fo);
  r.appendChild(el('span','r',f.present?size(f.size):'removed'));r.appendChild(el('span','r',day(f.ts)));r.appendChild(actions(f));L.appendChild(r);});
 if(!rows.length)L.appendChild(el('p','empty','No matching files.'));
 renderBulk();save();}
$('q').value=S.q;$('sort').value=S.sort;$('gone').checked=S.gone;
$('q').addEventListener('input',function(){S.q=$('q').value;renderFiles();});
$('sort').addEventListener('change',function(){S.sort=$('sort').value;renderFiles();});
$('gone').addEventListener('change',function(){S.gone=$('gone').checked;renderFiles();});
$('bulk-clear').addEventListener('click',function(){picked={};renderFiles();});
$('bulk-del').addEventListener('click',function(){trash(Object.keys(picked).map(function(i){return byI[i];}));});

/* clean up */
var C=D.cleanup,total=0,count=0,seen={};
function group(title,why,items,note){if(!items.length)return;var sz=0;items.forEach(function(f){sz+=f.size;if(!seen[f.i]){seen[f.i]=1;total+=f.size;count++;}});
 var g=el('div','card group'),h=el('div','ghead'),l=el('div');l.appendChild(el('h3','',title+' ('+items.length+')'));l.appendChild(el('p','',why));
 var b=el('button','danger','Move all '+items.length+' to Trash · '+size(sz));b.style.display=bridge?'':'none';
 b.addEventListener('click',function(){trash(items,title);});h.appendChild(l);h.appendChild(b);g.appendChild(h);
 items.forEach(function(f){var r=el('div','f');r.style.gridTemplateColumns=bridge?'minmax(0,2fr) minmax(0,1.5fr) 72px 118px':'minmax(0,2fr) minmax(0,1.5fr) 72px';
  r.appendChild(nameLink(f));r.appendChild(el('span','',note?note(f):f.folder));r.appendChild(el('span','r',size(f.size)));
  var a=actions(f);a.style.display=bridge?'flex':'none';a.style.gap='6px';a.style.justifyContent='flex-end';r.appendChild(a);g.appendChild(r);});
 $('groups').appendChild(g);}
function pick(list){return list.map(function(i){return byI[i];}).filter(function(f){return f&&f.present;});}
var extras=[],copyOf={};C.dups.forEach(function(g){g.slice(1).forEach(function(i){copyOf[i]=byI[g[0]];extras.push(i);});});
group('Duplicate files','Exact copies of a file you already have. The oldest copy of each is kept.',pick(extras),
 function(f){return 'copy of '+copyOf[f.i].name;});
group('Old installers','Installer files (.dmg, .pkg) more than '+C.days.installers+' days old. Once an app is installed, these are no longer needed.',pick(C.installers),function(f){return ago(f.mtime);});
group('Large files','Files of '+C.big_mb+' MB or more. Worth a look when space runs low.',pick(C.big),function(f){return f.folder;});
group('Old archives','Zip and other archive files more than '+C.days.archives+' days old. If you already unpacked them, the archive is a second copy.',pick(C.archives),function(f){return ago(f.mtime);});
group('Old screenshots','Screenshots more than '+C.days.shots+' days old.',pick(C.shots),function(f){return ago(f.mtime);});
$('free').textContent=size(total);$('b-clean').textContent=count;if(count)$('b-clean').className='badge hot';
if(!count)$('groups').appendChild(el('p','empty','Nothing to clean up right now.'));

show(S.tab);renderFiles();window.scrollTo(0,S.y||0);
})();
</script></body></html>"""

BIG_MB = 50
OLD_DAYS = {"installers": 7, "archives": 30, "shots": 30}
HASHES = APP / "hashes.json"


def file_sha(path):
    digest = hashlib.sha256()
    with open(str(path), "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def collect_files(log):
    """One entry per sorted file (latest move wins), with what is on disk now."""
    files, seen = [], set()
    for index in range(len(log) - 1, -1, -1):
        e = log[index]
        if e["dst"] in seen:
            continue
        seen.add(e["dst"])
        dst = Path(e["dst"])
        present, size, mtime = True, e.get("size", 0), e["ts"]
        try:
            st = dst.stat()
            size, mtime = st.st_size, st.st_mtime
        except (FileNotFoundError, NotADirectoryError):
            present = False
        except OSError:
            pass
        try:
            folder = str(dst.parent.relative_to(HOME))
        except ValueError:
            folder = str(dst.parent)
        files.append({"i": index, "name": dst.name, "path": str(dst), "uri": dst.as_uri(),
                      "cat": e["cat"], "folder": folder, "ts": e["ts"], "size": size,
                      "mtime": mtime, "present": present, "was": Path(e["src"]).name})
    return files


def find_cleanup(files):
    """Suggestions only. Nothing here removes anything."""
    now = time.time()
    live = [f for f in files if f["present"]]

    def older(f, key):
        return now - f["mtime"] > OLD_DAYS[key] * 86400

    # Duplicates: only files that share a size are hashed, and hashes are cached.
    by_size = {}
    for f in live:
        if f["size"] > 0:
            by_size.setdefault(f["size"], []).append(f)
    cache, new_cache, by_hash = load_json(HASHES, {}), {}, {}
    for group in by_size.values():
        if len(group) < 2:
            continue
        for f in group:
            known = cache.get(f["path"])
            if known and known[0] == f["size"] and known[1] == f["mtime"]:
                sha = known[2]
            else:
                try:
                    sha = file_sha(f["path"])
                except OSError:
                    continue
            new_cache[f["path"]] = [f["size"], f["mtime"], sha]
            by_hash.setdefault(sha, []).append(f)
    try:
        save_json(HASHES, new_cache)
    except OSError:
        pass
    dups = [[f["i"] for f in sorted(group, key=lambda f: f["mtime"])]
            for group in by_hash.values() if len(group) > 1]

    return {
        "dups": dups,
        "big": [f["i"] for f in sorted(live, key=lambda f: -f["size"]) if f["size"] >= BIG_MB * 1024 * 1024][:25],
        "installers": [f["i"] for f in live if f["cat"] == "Installers" and older(f, "installers")],
        "archives": [f["i"] for f in live if f["cat"] == "Archives" and older(f, "archives")],
        "shots": [f["i"] for f in live if f["cat"] == "Screenshots" and older(f, "shots")],
        "big_mb": BIG_MB, "days": OLD_DAYS,
    }


def write_summary(stats, log):
    files = collect_files(log)
    last_batch = sum(1 for e in log if e["batch"] == log[-1]["batch"]) if log else 0
    data = {"files": files, "stats": stats, "colors": COLORS, "cleanup": find_cleanup(files),
            "paused": bool(stats.get("paused")), "last_batch": last_batch, "updated": stats["updated"]}
    page = PAGE.replace("__DATA__", json.dumps(data).replace("</", "<\\/"))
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
<div class="foot">__BYTES__ this week &middot; __TOTAL__ files all time__PAUSED__</div>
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
            .replace("__TOTAL__", str(stats["total"]))
            .replace("__PAUSED__", " &middot; paused" if stats.get("paused") else ""))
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


def cmd_run(sort_all=False, dry=False, once=False):
    APP.mkdir(exist_ok=True)
    state = load_json(STATE, {})
    if state.get("paused") and not (sort_all or dry or once):
        refresh(force=False)
        return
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
        if not waiting or once:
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
        cmd_run(sort_all="--all" in argv, dry="--dry-run" in argv, once="--once" in argv)
    elif cmd == "undo":
        cmd_undo()
    elif cmd == "init":
        cmd_init()
    elif cmd in ("pause", "resume"):
        APP.mkdir(exist_ok=True)
        state = load_json(STATE, {})
        state["paused"] = cmd == "pause"
        save_json(STATE, state)
        refresh()
        print("Auto-tidy paused." if cmd == "pause" else "Auto-tidy resumed.")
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
