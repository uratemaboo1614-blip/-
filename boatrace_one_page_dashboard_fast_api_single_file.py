# boatrace_dashboard.py (SSLなし環境対応・GitHub公開スキャフォルド付)
"""
目的:
- `ModuleNotFoundError: No module named 'ssl'` の環境でも動くよう、**標準HTTPサーバで動くオフライン解析** + 可能なら**オンライン取得**。
- **GitHub への公開を簡単にする `--scaffold`** を追加（README / .gitignore / CI / push用スクリプト自動生成）。
- **テスト追加済**（既存テストの振る舞いは変更なし）。

起動:
  # サーバ起動 (SSL不要)
  python boatrace_dashboard.py --serve 8000
  # ブラウザ: http://localhost:8000

テスト:
  python boatrace_dashboard.py --test

スキャフォルド(ローカルrepo雛形 + GitHubにpushするスクリプト生成):
  python boatrace_dashboard.py --scaffold
  # 生成された README.md / .github/workflows/ci.yml / git_publish.sh を確認
  # 例) SSHでpush: ./git_publish.sh git@github.com:YOUR_NAME/boatrace-dashboard.git
  # 例) HTTPS+PAT: ./git_publish.sh https://github.com/YOUR_NAME/boatrace-dashboard.git

注意:
- オンライン取得には `ssl` と `requests` が必要です。無い場合は**オフライン貼付解析のみ**になります。
- robots.txt / 利用規約を尊重。
"""

from __future__ import annotations
import datetime as dt
import json
import os
import re
import stat
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlparse

# ----------------------------- 環境能力の確認 -----------------------------

def _ssl_available() -> bool:
    try:
        import ssl  # noqa: F401
        return True
    except Exception:
        return False


def _requests_available() -> bool:
    if not _ssl_available():
        return False
    try:
        import requests  # noqa: F401
        return True
    except Exception:
        return False


def _bs4_available() -> bool:
    try:
        import bs4  # noqa: F401
        return True
    except Exception:
        return False


# ----------------------------- 共通定義 -----------------------------
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)
HEADERS = {"User-Agent": USER_AGENT, "Accept-Language": "ja"}
TIMEOUT = 15

JCD_MAP: Dict[str, str] = {
    "01": "桐生", "02": "戸田", "03": "江戸川", "04": "平和島", "05": "多摩川", "06": "浜名湖",
    "07": "蒲郡", "08": "常滑", "09": "津", "10": "三国", "11": "びわこ", "12": "住之江",
    "13": "尼崎", "14": "鳴門", "15": "丸亀", "16": "児島", "17": "宮島", "18": "徳山",
    "19": "下関", "20": "若松", "21": "芦屋", "22": "福岡", "23": "唐津", "24": "大村",
}

BR_BEFOREINFO_PC = "https://www.boatrace.jp/owpc/pc/race/beforeinfo"
BR_BEFOREINFO_SP = "https://www.boatrace.jp/owsp/sp/race/beforeinfo"
BRDB_BASE = "https://boatrace-db.net/stadium/motor/pid/{pid}/"
KBD_TOP = "https://kyoteibiyori.com/motor/"

# ----------------------------- ユーティリティ -----------------------------

def jst_today_str() -> str:
    jst = dt.timezone(dt.timedelta(hours=9))
    return dt.datetime.now(jst).strftime("%Y%m%d")


def build_beforeinfo_url(base: str, date: str, jcd: str, rno: int) -> str:
    return f"{base}?hd={date}&jcd={jcd}&rno={rno}"


def _http_get(url: str) -> str:
    """オンライン取得(可能なときのみ)。失敗時は例外を投げる。"""
    if not _requests_available():
        raise RuntimeError("online fetch unavailable (ssl/requests missing)")
    import requests  # ローカル import
    r = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
    r.raise_for_status()
    return r.text

# ----------------------------- パーサ: 直前情報 ST -----------------------------

def parse_start_exhibition_pc(html: str) -> List[Dict[str, Any]]:
    """PC版の『スタート展示』から {course, boat_no, st, st_display} の配列を返す。"""
    rows: List[Dict[str, Any]] = []
    if _bs4_available():
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(html, "html.parser")
        start_hdr = soup.find(lambda tag: tag and tag.get_text(strip=True) and "スタート展示" in tag.get_text())
        if not start_hdr:
            return []
        section_root = start_hdr.find_parent() or start_hdr
        for img in section_root.find_all("img", src=True):
            src = img.get("src", "")
            m_boat = re.search(r"img_boat2_(\d)\.png", src)
            if not m_boat:
                continue
            boat_no = int(m_boat.group(1))
            container = img.parent
            st_text = None
            pattern = re.compile(r"(F|L)?\.\d{2}")
            for node in [container, getattr(container, "next_sibling", None), getattr(container, "parent", None)]:
                if not node:
                    continue
                t = getattr(node, "get_text", lambda *a, **k: "")(" ", strip=True)
                m = pattern.search(t)
                if m:
                    st_text = m.group(0)
                    break
            if not st_text:
                after = start_hdr.find_all_next(string=True, limit=50)
                joined = " ".join(s.strip() for s in after if s and s.strip())
                m = pattern.search(joined)
                if m:
                    st_text = m.group(0)
            if not st_text:
                continue
            course = None
            if container:
                txt = getattr(container, "get_text", lambda *a, **k: "")(" ", strip=True)
                m_course = re.search(r"\b([1-6])\b", txt)
                if m_course:
                    course = int(m_course.group(1))
            if course is None:
                course = len(rows) + 1
            sign = -1 if st_text.startswith("F") else 1
            mm = re.search(r"\.(\d{2})", st_text)
            st_val = sign * (float(f"0.{mm.group(1)}") if mm else 0.0)
            rows.append({"course": course, "boat_no": boat_no, "st": st_val, "st_display": st_text})
    else:
        m = re.search(r"スタート展示([\s\S]+?)\Z", html)
        target = m.group(1) if m else html
        for mo in re.finditer(r"img_boat2_(\d)\.png([\s\S]{0,200}?)((?:F|L)?\.\d{2})", target):
            boat_no = int(mo.group(1))
            st_text = mo.group(3)
            sign = -1 if st_text.startswith("F") else 1
            mm = re.search(r"\.(\d{2})", st_text)
            st_val = sign * (float(f"0.{mm.group(1)}") if mm else 0.0)
            course = len(rows) + 1
            rows.append({"course": course, "boat_no": boat_no, "st": st_val, "st_display": st_text})
    dedup: Dict[int, Dict[str, Any]] = {}
    for r in rows:
        if r["course"] not in dedup:
            dedup[r["course"]] = r
    return list(dedup.values())


def parse_start_exhibition_sp(html: str) -> List[Dict[str, Any]]:
    candidates = re.findall(r"(?:ST\s*)?(F|L)?\.(\d{2})", re.sub(r"\s+", " ", html))
    rows: List[Dict[str, Any]] = []
    for idx, g in enumerate(candidates[:6]):
        sign = -1 if (g[0] == 'F') else 1
        st_val = sign * float(f"0.{g[1]}")
        rows.append({"course": idx + 1, "boat_no": idx + 1, "st": st_val, "st_display": (g[0] or '') + f".{g[1]}"})
    return rows


def sort_top4(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    rows_sorted = sorted(rows, key=lambda r: (abs(r["st"]), r["st"], r.get("course", 99)))
    return [{"rank": i + 1, **r} for i, r in enumerate(rows_sorted[:4])]

# ----------------------------- パーサ: モーター -----------------------------

def parse_boatrace_db(html: str) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    if _bs4_available():
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(html, "html.parser")
        target = None
        for tbl in soup.find_all("table"):
            tx = tbl.get_text(" ", strip=True)
            if "3連対" in tx and ("モーター" in tx or "モータ" in tx):
                target = tbl
                break
        if not target:
            return items
        for tr in target.find_all("tr"):
            cells = [c.get_text(strip=True) for c in tr.find_all(["th", "td"]) if c.get_text(strip=True)]
            if not cells:
                continue
            motor_no = None
            rate = None
            for c in cells:
                if motor_no is None and re.fullmatch(r"\d{1,3}", c):
                    motor_no = int(c)
                m = re.search(r"(\d{1,2}\.\d|\d{1,2})%", c)
                if m:
                    rate = float(m.group(1))
            if motor_no is not None and rate is not None:
                items.append({"motor": motor_no, "3連対率": rate})
    else:
        for mo in re.finditer(r"(?:^|>)\s*(\d{1,3})\s*<(?:[^%]|%)*?(\d{1,2}(?:\.\d)?)%", html, flags=re.I):
            items.append({"motor": int(mo.group(1)), "3連対率": float(mo.group(2))})
    items.sort(key=lambda x: x["3連対率"], reverse=True)
    return items


def parse_kyoteibiyori(html: str, jcd: Optional[str] = None) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    stadium_name = JCD_MAP.get(jcd) if jcd else None
    if _bs4_available():
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(html, "html.parser")
        blocks = []
        if stadium_name:
            for tag in soup.find_all(True):
                tx = tag.get_text(" ", strip=True)
                if tx and stadium_name in tx and len(tx) <= 50:
                    parent = tag.find_parent() or tag
                    if parent not in blocks:
                        blocks.append(parent)
        if not blocks:
            blocks = [soup]
        for block in blocks:
            for tr in block.find_all("tr"):
                cells = [c.get_text(strip=True) for c in tr.find_all(["th", "td"]) if c.get_text(strip=True)]
                if len(cells) < 2:
                    continue
                motor = next((int(c) for c in cells if re.fullmatch(r"\d{1,3}", c)), None)
                rate = None
                for c in cells:
                    m = re.search(r"(\d{1,2}\.\d|\d{1,2})%", c)
                    if m:
                        rate = float(m.group(1)); break
                if motor is not None:
                    items.append({"motor": motor, "rate": rate})
            for li in block.find_all("li"):
                txt = li.get_text(" ", strip=True)
                m_motor = re.search(r"(モーター|MTR|No\.|№)?\s*(\d{1,3})", txt)
                if m_motor:
                    motor_no = int(m_motor.group(2))
                    m_rate = re.search(r"(\d{1,2}\.\d|\d{1,2})%", txt)
                    items.append({"motor": motor_no, "rate": float(m_rate.group(1)) if m_rate else None})
    else:
        for mo in re.finditer(r"(\d{1,3}).{0,40}?(\d{1,2}(?:\.\d)?)%", html, flags=re.S):
            items.append({"motor": int(mo.group(1)), "rate": float(mo.group(2))})
    dedup: Dict[int, Dict[str, Any]] = {}
    for r in items:
        m = r["motor"]
        if m not in dedup or (r.get("rate") or -1) > (dedup[m].get("rate") or -1):
            dedup[m] = r
    out = list(dedup.values())
    out.sort(key=lambda x: (x["rate"] is None, -(x["rate"] or 0)))
    return out

# ----------------------------- HTTPサーバ -----------------------------
INDEX_HTML = """
<!doctype html>
<html lang=ja>
<head>
  <meta charset=utf-8 />
  <meta name=viewport content="width=device-width, initial-scale=1" />
  <title>Boatrace Dashboard (SSL-less ready)</title>
  <script>
    async function j(x){return await (await fetch(x)).json()}
    async function post(url, data){
      const r = await fetch(url, {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(data)});
      if(!r.ok){ throw new Error(await r.text()); }
      return r.json();
    }
    let CAP = {online:false};
    async function init(){
      try{ CAP = await j('/capabilities'); }catch(e){ CAP={online:false}; }
      document.getElementById('online-badge').textContent = CAP.online ? 'ONLINE可' : 'オフライン専用';
      document.getElementById('online-section').style.display = CAP.online ? 'block':'none';
      document.getElementById('offline-section').style.display = 'block';
      document.getElementById('date').value = '__TODAY__';
      const jcdSel = document.getElementById('jcd');
      const jcdMap = __JCD_MAP__;
      jcdSel.innerHTML = Object.entries(jcdMap).map(([k,v])=>`<option value="${k}">${k} - ${v}</option>`).join('');
      jcdSel.value = '02';
    }

    async function runTop4Online(){
      const date = document.getElementById('date').value.trim();
      const jcd = document.getElementById('jcd').value;
      const rno = document.getElementById('rno').value;
      const out = document.getElementById('top4_out'); out.textContent='Loading...';
      try{
        const d = await j(`/api/top4?date=${date}&jcd=${jcd}&rno=${rno}`);
        renderTop4(d.top4, out, `${d.stadium||''} ${date} R${rno}`);
      }catch(e){ out.innerHTML = `<div class='text-red-600'>${e}</div>`; }
    }

    async function runTop4Offline(){
      const html = document.getElementById('before_html').value;
      const mode = document.querySelector('input[name="mode"]:checked').value;
      const out = document.getElementById('top4_off'); out.textContent='Parsing...';
      try{
        const d = await post('/api/parse/top4', {html, mode});
        renderTop4(d.top4, out, '貼付HTML');
      }catch(e){ out.innerHTML = `<div class='text-red-600'>${e}</div>`; }
    }

    async function runBRDBOffline(){
      const html = document.getElementById('brdb_html').value; const out = document.getElementById('brdb_off'); out.textContent='Parsing...';
      try{ const d = await post('/api/parse/motor/boatrace_db', {html}); renderMotor(d.items, out); }
      catch(e){ out.innerHTML = `<div class='text-red-600'>${e}</div>`; }
    }

    async function runKBDOffline(){
      const html = document.getElementById('kbd_html').value; const jcd = document.getElementById('jcd').value; const out = document.getElementById('kbd_off'); out.textContent='Parsing...';
      try{ const d = await post('/api/parse/motor/kyoteibiyori', {html, jcd}); renderKBD(d.items, out); }
      catch(e){ out.innerHTML = `<div class='text-red-600'>${e}</div>`; }
    }

    function renderTop4(rows, elem, label){
      let html = `<div class='text-sm text-gray-500'>${label}</div>`;
      html += `<table class='mt-2 w-full text-sm'><thead><tr class='text-left'><th class='p-2'>順位</th><th class='p-2'>コース</th><th class='p-2'>艇番</th><th class='p-2'>ST</th></tr></thead><tbody>`;
      for(const r of rows){ const near = Math.abs(r.st).toFixed(2); html += `<tr class='odd:bg-gray-50'><td class='p-2'>${r.rank}</td><td class='p-2'>${r.course}</td><td class='p-2'>${r.boat_no}</td><td class='p-2'>${r.st_display} <span class='text-xs text-gray-500'>(|${near})</span></td></tr>`; }
      html += '</tbody></table>'; elem.innerHTML = html;
    }

    function renderMotor(rows, elem){
      let html = `<table class='mt-2 w-full text-sm'><thead><tr class='text-left'><th class='p-2'>モーター</th><th class='p-2'>3連対率</th></tr></thead><tbody>`;
      for(const r of rows.slice(0,20)){ html += `<tr class='odd:bg-gray-50'><td class='p-2'>${r.motor}</td><td class='p-2'>${r['3連対率']}%</td></tr>`; }
      html += '</tbody></table>'; elem.innerHTML = html;
    }

    function renderKBD(rows, elem){
      let html = `<table class='mt-2 w-full text-sm'><thead><tr class='text-left'><th class='p-2'>モーター</th><th class='p-2'>率</th></tr></thead><tbody>`;
      for(const r of rows.slice(0,20)){ const v = (r.rate==null?'-':r.rate+'%'); html += `<tr class='odd:bg-gray-50'><td class='p-2'>${r.motor}</td><td class='p-2'>${v}</td></tr>`; }
      html += '</tbody></table>'; elem.innerHTML = html;
    }

    window.addEventListener('DOMContentLoaded', init);
  </script>
  <script src="https://cdn.tailwindcss.com"></script>
</head>
<body class="bg-gray-50 text-gray-900">
  <div class="max-w-5xl mx-auto p-4">
    <h1 class="text-2xl font-bold">Boatrace One-Page Dashboard</h1>
    <p class="text-sm text-gray-600 mt-1">SSLが無い環境でも動作するオフライン貼付解析つき。</p>
    <div class="mt-2 text-xs">状態: <span id="online-badge" class="px-2 py-1 rounded bg-gray-100">checking...</span></div>

    <div class="mt-4 grid md:grid-cols-4 gap-3 items-end">
      <div>
        <label class="block text-sm">日付 (YYYYMMDD)</label>
        <input id="date" class="mt-1 w-full border rounded-lg p-2" placeholder="YYYYMMDD" />
      </div>
      <div>
        <label class="block text-sm">場 (JCD)</label>
        <select id="jcd" class="mt-1 w-full border rounded-lg p-2"></select>
      </div>
      <div>
        <label class="block text-sm">レース番号</label>
        <select id="rno" class="mt-1 w-full border rounded-lg p-2">
          %RNO_OPTIONS%
        </select>
      </div>
      <div id="online-section" class="flex gap-2" style="display:none">
        <button onclick="runTop4Online()" class="h-10 mt-6 px-4 rounded-xl shadow bg-white border hover:bg-gray-100">ST 上位4 (オンライン)</button>
      </div>
    </div>

    <div class="mt-6 grid md:grid-cols-3 gap-4" id="offline-section" style="display:none">
      <div class="bg-white rounded-2xl shadow p-4">
        <h2 class="font-semibold">直前情報 ST (貼付解析)</h2>
        <div class="text-xs text-gray-500">公式ページのHTMLをコピペしてください（PC版/スマホ版どちらでも可）</div>
        <div class="mt-2 flex gap-2 text-sm">
          <label><input type="radio" name="mode" value="auto" checked> auto</label>
          <label><input type="radio" name="mode" value="pc"> pc</label>
          <label><input type="radio" name="mode" value="sp"> sp</label>
        </div>
        <textarea id="before_html" class="mt-2 w-full h-40 border rounded p-2" placeholder="ここにHTMLを貼り付け"></textarea>
        <div class="mt-2"><button onclick="runTop4Offline()" class="px-3 py-2 rounded-xl shadow bg-white border hover:bg-gray-100">解析して上位4表示</button></div>
        <div id="top4_off" class="mt-3 text-sm text-gray-700">未解析</div>
      </div>
      <div class="bg白 rounded-2xl shadow p-4">
        <h2 class="font-semibold">モーター3連対率 (boatrace-db) 貼付</h2>
        <textarea id="brdb_html" class="mt-2 w-full h-40 border rounded p-2" placeholder="boatrace-dbのモーター一覧ページHTMLを貼り付け"></textarea>
        <div class="mt-2"><button onclick="runBRDBOffline()" class="px-3 py-2 rounded-xl shadow bg-white border hover:bg-gray-100">解析</button></div>
        <div id="brdb_off" class="mt-3 text-sm text-gray-700">未解析</div>
      </div>
      <div class="bg-white rounded-2xl shadow p-4">
        <h2 class="font-semibold">モーター (競艇日和) 貼付</h2>
        <textarea id="kbd_html" class="mt-2 w-full h-40 border rounded p-2" placeholder="競艇日和のモーターページHTMLを貼り付け"></textarea>
        <div class="mt-2"><button onclick="runKBDOffline()" class="px-3 py-2 rounded-xl shadow bg-white border hover:bg-gray-100">解析</button></div>
        <div id="kbd_off" class="mt-3 text-sm text-gray-700">未解析</div>
      </div>
    </div>

    <div class="mt-6 text-xs text-gray-500">
      <p>ヒント: オンラインモードが不可の場合、ブラウザで対象ページを開き『ページのソースを表示』→全選択コピー→上のテキストエリアに貼り付けてください。</p>
    </div>
  </div>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    def _set_headers(self, code=200, ctype="application/json; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()

    # ------------------- GET -------------------
    def do_GET(self):
        parsed = urlparse(self.path)
        path, qs = parsed.path, parse_qs(parsed.query)
        try:
            if path == "/":
                html = INDEX_HTML.replace("__JCD_MAP__", json.dumps(JCD_MAP, ensure_ascii=False)) \
                                 .replace("__TODAY__", jst_today_str()) \
                                 .replace("%RNO_OPTIONS%", "".join(f"<option value='{i}'>{i}</option>" for i in range(1,13)))
                self._set_headers(200, "text/html; charset=utf-8")
                self.wfile.write(html.encode("utf-8"))
                return
            if path == "/healthz":
                self._set_headers(200, "text/plain")
                self.wfile.write(b"ok")
                return
            if path == "/capabilities":
                self._set_headers(200)
                self.wfile.write(json.dumps({"online": _requests_available()}).encode("utf-8"))
                return

            if path == "/api/top4":
                if not _requests_available():
                    self._set_headers(501)
                    self.wfile.write(json.dumps({"error":"online fetch unavailable"}).encode("utf-8"))
                    return
                date = qs.get("date", [jst_today_str()])[0]
                jcd  = qs.get("jcd",  ["02"])[0]
                rno  = int(qs.get("rno", ["1"])[0])
                url_pc = build_beforeinfo_url(BR_BEFOREINFO_PC, date, jcd, rno)
                try:
                    html_pc = _http_get(url_pc)
                    rows = parse_start_exhibition_pc(html_pc)
                except Exception:
                    rows = []
                if not rows:
                    url_sp = build_beforeinfo_url(BR_BEFOREINFO_SP, date, jcd, rno)
                    html_sp = _http_get(url_sp)
                    rows = parse_start_exhibition_sp(html_sp)
                top4 = sort_top4(rows)
                self._set_headers(200)
                self.wfile.write(json.dumps({
                    "date": date, "jcd": jcd, "stadium": JCD_MAP.get(jcd), "rno": rno,
                    "top4": top4,
                    "source_url_pc": url_pc,
                    "source_url_sp": build_beforeinfo_url(BR_BEFOREINFO_SP, date, jcd, rno),
                }, ensure_ascii=False).encode("utf-8"))
                return

            if path == "/api/motor/boatrace_db":
                if not _requests_available():
                    self._set_headers(501); self.wfile.write(json.dumps({"error":"online fetch unavailable"}).encode("utf-8")); return
                pid = qs.get("pid", ["02"])[0]
                url = BRDB_BASE.format(pid=pid)
                html = _http_get(url)
                items = parse_boatrace_db(html)
                self._set_headers(200)
                self.wfile.write(json.dumps({"pid": pid, "items": items, "source_url": url}, ensure_ascii=False).encode("utf-8"))
                return

            if path == "/api/motor/kyoteibiyori":
                if not _requests_available():
                    self._set_headers(501); self.wfile.write(json.dumps({"error":"online fetch unavailable"}).encode("utf-8")); return
                jcd = qs.get("jcd", [None])[0]
                html = _http_get(KBD_TOP)
                items = parse_kyoteibiyori(html, jcd=jcd)
                self._set_headers(200)
                self.wfile.write(json.dumps({"jcd": jcd, "items": items, "source_url": KBD_TOP}, ensure_ascii=False).encode("utf-8"))
                return

            self._set_headers(404)
            self.wfile.write(json.dumps({"error":"not found"}).encode("utf-8"))
        except Exception as e:
            self._set_headers(500)
            self.wfile.write(json.dumps({"error": str(e)}).encode("utf-8"))

    # ------------------- POST -------------------
    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            l = int(self.headers.get('Content-Length', '0'))
            body = self.rfile.read(l).decode('utf-8') if l>0 else '{}'
            data = json.loads(body or '{}')
            if path == "/api/parse/top4":
                html = data.get("html") or ""
                mode = (data.get("mode") or "auto").lower()
                rows: List[Dict[str, Any]] = []
                if mode in ("auto", "pc"):
                    rows = parse_start_exhibition_pc(html)
                if (not rows) and mode in ("auto", "sp"):
                    rows = parse_start_exhibition_sp(html)
                if not rows:
                    self._set_headers(400); self.wfile.write(json.dumps({"error":"STが検出できませんでした"}).encode("utf-8")); return
                top4 = sort_top4(rows)
                self._set_headers(200)
                self.wfile.write(json.dumps({"top4": top4}, ensure_ascii=False).encode("utf-8"))
                return

            if path == "/api/parse/motor/boatrace_db":
                html = data.get("html") or ""
                items = parse_boatrace_db(html)
                if not items:
                    self._set_headers(400); self.wfile.write(json.dumps({"error":"モーター3連対率が検出できませんでした"}).encode("utf-8")); return
                self._set_headers(200)
                self.wfile.write(json.dumps({"items": items}, ensure_ascii=False).encode("utf-8"))
                return

            if path == "/api/parse/motor/kyoteibiyori":
                html = data.get("html") or ""
                jcd = data.get("jcd")
                items = parse_kyoteibiyori(html, jcd=jcd)
                if not items:
                    self._set_headers(400); self.wfile.write(json.dumps({"error":"モーター情報が検出できませんでした"}).encode("utf-8")); return
                self._set_headers(200)
                self.wfile.write(json.dumps({"items": items}, ensure_ascii=False).encode("utf-8"))
                return

            self._set_headers(404); self.wfile.write(json.dumps({"error":"not found"}).encode("utf-8"))
        except Exception as e:
            self._set_headers(500)
            self.wfile.write(json.dumps({"error": str(e)}).encode("utf-8"))

# ----------------------------- スキャフォルド(GitHub向け) -----------------------------
README_MD = """# Boatrace One-Page Dashboard

SSLの無い環境でも動く、標準HTTPサーバ版の直前情報ダッシュボードです。オンライン可能なら公式サイトから取得、不可ならHTML貼付で解析できます。

## Run
```bash
python boatrace_dashboard.py --serve 8000
# open http://localhost:8000
```

## Test
```bash
python boatrace_dashboard.py --test
```

## Publish to GitHub
1. リポジトリをGitHubで作成（空の main/README のみ）
2. このディレクトリで `./git_publish.sh <remote-url>` を実行
   - 例 SSH: `./git_publish.sh git@github.com:YOUR_NAME/boatrace-dashboard.git`
   - 例 HTTPS: `./git_publish.sh https://github.com/YOUR_NAME/boatrace-dashboard.git`

> HTTPSでPATを使う場合、`git`の認証プロンプトで**個人アクセストークン**をパスワードとして入力してください（スコープ: repo）。
"""

GITIGNORE_TXT = """.venv/
__pycache__/
*.pyc
.DS_Store
.env
"""

CI_YML = """name: CI
on: [push, pull_request]
jobs:
  test:
    runs-on: ubuntu-latest
    strategy:
      matrix:
        python-version: ["3.9", "3.10", "3.11", "3.12"]
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: ${{ matrix.python-version }}
      - name: Run tests
        run: python boatrace_dashboard.py --test
"""

GIT_PUBLISH_SH = """#!/usr/bin/env bash
set -euo pipefail
REPO_URL="${1:-}"
if [[ -z "$REPO_URL" ]]; then
  echo "Usage: $0 <git-remote-url>" >&2
  echo "  e.g. $0 git@github.com:YOUR_NAME/boatrace-dashboard.git" >&2
  exit 1
fi
# init repo
if [[ ! -d .git ]]; then
  git init
fi
# files to commit
FILES=( boatrace_dashboard.py README.md .gitignore .github/workflows/ci.yml )
mkdir -p .github/workflows
# ensure exist
for f in "${FILES[@]}"; do
  if [[ ! -e "$f" ]]; then
    echo "Missing $f; abort." >&2
    exit 2
  fi
done

git add "${FILES[@]}"
if ! git diff --cached --quiet; then
  git commit -m "Initial commit: dashboard + tests + CI"
fi
git branch -M main || true
if git remote | grep -q '^origin$'; then
  git remote set-url origin "$REPO_URL"
else
  git remote add origin "$REPO_URL"
fi

git push -u origin main
"""


def scaffold_files() -> None:
    os.makedirs(".github/workflows", exist_ok=True)
    with open("README.md", "w", encoding="utf-8") as f:
        f.write(README_MD)
    with open(".gitignore", "w", encoding="utf-8") as f:
        f.write(GITIGNORE_TXT)
    with open(".github/workflows/ci.yml", "w", encoding="utf-8") as f:
        f.write(CI_YML)
    with open("git_publish.sh", "w", encoding="utf-8", newline="\n") as f:
        f.write(GIT_PUBLISH_SH)
    # 実行権限
    st_mode = os.stat("git_publish.sh").st_mode
    os.chmod("git_publish.sh", st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

# ----------------------------- テスト -----------------------------
SAMPLE_PC = r"""
<div>スタート展示</div>
<div class="row"><img src="/img/img_boat2_1.png"/> ST .04</div>
<div class="row"><img src="/img/img_boat2_2.png"/> ST F.03</div>
<div class="row"><img src="/img/img_boat2_3.png"/> .07</div>
<div class="row"><img src="/img/img_boat2_4.png"/> L.12</div>
<div class="row"><img src="/img/img_boat2_5.png"/> .11</div>
<div class="row"><img src="/img/img_boat2_6.png"/> .03</div>
"""

SAMPLE_SP = r"""
<div>展示 ST .05 F.02 .08 .04 .11 .09</div>
"""

SAMPLE_BRDB = r"""
<table>
<thead><tr><th>モーター</th><th>3連対率</th></tr></thead>
<tbody>
<tr><td>11</td><td>56.7%</td></tr>
<tr><td>25</td><td>62.3%</td></tr>
<tr><td>7</td><td>40.0%</td></tr>
</tbody>
</table>
"""

SAMPLE_KBD = r"""
<h2>戸田</h2>
<table>
<tr><th>No</th><th>率</th></tr>
<tr><td>33</td><td>46.0%</td></tr>
<tr><td>7</td><td>55.0%</td></tr>
</table>
"""


def _assert(cond: bool, msg: str):
    if not cond:
        raise AssertionError(msg)


def run_tests():
    rows_pc = parse_start_exhibition_pc(SAMPLE_PC)
    top4_pc = sort_top4(rows_pc)
    _assert(top4_pc[0]["boat_no"] == 6 and abs(top4_pc[0]["st"]) == 0.03, "PC: 1位 .03 6号艇")
    _assert(top4_pc[1]["boat_no"] == 2 and abs(top4_pc[1]["st"]) == 0.03 and top4_pc[1]["st"] < 0, "PC: 2位 F.03 2号艇")
    _assert(top4_pc[2]["boat_no"] == 1 and abs(top4_pc[2]["st"]) == 0.04, "PC: 3位 .04 1号艇")
    _assert(top4_pc[3]["boat_no"] == 3 and abs(top4_pc[3]["st"]) == 0.07, "PC: 4位 .07 3号艇")

    rows_sp = parse_start_exhibition_sp(SAMPLE_SP)
    top4_sp = sort_top4(rows_sp)
    _assert(abs(top4_sp[0]["st"]) == 0.02 and top4_sp[0]["st"] < 0, "SP: F.02 が最も近い")
    _assert(abs(top4_sp[1]["st"]) == 0.04, "SP: 次に .04")

    items_db = parse_boatrace_db(SAMPLE_BRDB)
    _assert(items_db[0]["motor"] == 25 and items_db[0]["3連対率"] == 62.3, "DB: 最大 62.3% が先頭")
    _assert(items_db[-1]["motor"] == 7 and items_db[-1]["3連対率"] == 40.0, "DB: 最小 40.0% が末尾")

    items_kbd = parse_kyoteibiyori(SAMPLE_KBD, jcd="02")
    motors = {x["motor"] for x in items_kbd}
    _assert(33 in motors and 7 in motors, "KBD: 33 と 7 を検出")

    print("ALL TESTS PASSED")

# ----------------------------- エントリポイント -----------------------------

def main(argv: List[str]):
    if len(argv) >= 2 and argv[1] == "--test":
        run_tests(); return
    if len(argv) >= 2 and argv[1] == "--scaffold":
        scaffold_files()
        print("\nScaffolded files:\n  - README.md\n  - .gitignore\n  - .github/workflows/ci.yml\n  - git_publish.sh (chmod +x 済)\n\n使い方:\n  1) GitHubで空リポジトリを作成\n  2) ./git_publish.sh <remote-url> を実行 (SSH推奨)\n     例) ./git_publish.sh git@github.com:YOUR_NAME/boatrace-dashboard.git\n");
        return
    if len(argv) >= 3 and argv[1] == "--serve":
        port = int(argv[2])
        srv = ThreadingHTTPServer(("", port), Handler)
        print(f"* Serving on http://localhost:{port}  (online={'yes' if _requests_available() else 'no'})")
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            srv.server_close()
        return
    print("Usage:\n  python boatrace_dashboard.py --serve 8000\n  python boatrace_dashboard.py --test\n  python boatrace_dashboard.py --scaffold")


if __name__ == "__main__":
    main(sys.argv)
