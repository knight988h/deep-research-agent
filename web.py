"""网页界面：移动端对话风格（类似豆包）。

设计取舍：
- 过程不展示细节，只留一行状态（"正在检索…"）——用户要的是答案，不是 agent 的思考日记；
- 答案逐段淡入，而不是等全部生成完一次性出现（感知延迟比真实延迟更重要）；
- 来源折叠在答案下方，需要核实再点开，不干扰阅读；
- 零依赖：标准库 http.server + SSE，不引框架。

启动：python web.py   →  http://127.0.0.1:8765
"""

from __future__ import annotations

import collections
import json
import os
import queue
import socket
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from src.budget_guard import DailyLimitExceeded, check_limit, today_runs
from src.config import MOCK, Budget
from src.graph import run_research

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

# 默认只听本机；要给别人用就把 HOST 设成 0.0.0.0
HOST = os.getenv("HOST", "127.0.0.1").strip()
PORT = int(os.getenv("PORT", "8765"))
# 访问码：留空则不需要。设了之后链接要带 ?code=xxx
ACCESS_CODE = os.getenv("ACCESS_CODE", "").strip()
# 只要不是只听本机，就自动生成访问码——避免"一开共享就裸奔"
if HOST not in ("127.0.0.1", "localhost", "::1") and not ACCESS_CODE:
    import secrets

    ACCESS_CODE = secrets.token_urlsafe(4)
# 每个 IP 每分钟最多几次提问（0 = 不限）
RATE_LIMIT = int(os.getenv("RATE_LIMIT", "6"))

_hits: dict[str, collections.deque] = {}
_hits_lock = threading.Lock()


def _rate_ok(ip: str) -> bool:
    if RATE_LIMIT <= 0:
        return True
    now = time.time()
    with _hits_lock:
        dq = _hits.setdefault(ip, collections.deque())
        while dq and now - dq[0] > 60:
            dq.popleft()
        if len(dq) >= RATE_LIMIT:
            return False
        dq.append(now)
        return True


def _lan_ip() -> str:
    """拿本机内网 IP，用来拼分享链接。拿不到就退回 127.0.0.1。"""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))  # 不会真的发包，只是让系统选一张网卡
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


class QueueTrace:
    """把 trace.step 变成队列事件，供 SSE 推送。"""

    def __init__(self, q: "queue.Queue[dict]"):
        self.q = q
        self.t0 = time.time()
        self.log_dir = None
        self.path = None

    def step(self, name: str, msg: str, **extra) -> None:
        self.q.put({"type": "step", "t": round(time.time() - self.t0, 1), "step": name, "msg": msg})

    def done(self, budget) -> dict:
        return {
            "elapsed_s": round(time.time() - self.t0, 1),
            "llm_calls": budget.llm_calls,
            "tokens": budget.tokens_used,
            "cost_cny": round(budget.cost, 3),
        }


PAGE = r"""<!doctype html>
<html lang="zh-CN"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#f7f8fa">
<title>研究助手</title>
<style>
  :root{
    --bg:#f7f8fa; --card:#ffffff; --line:#e9ebf0; --fg:#1a1d24; --sub:#8b909c;
    --blue:#2f6bff; --blue-soft:#eaf0ff; --bubble:#ffffff; --user:#2f6bff;
  }
  *{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
  html,body{height:100%}
  body{
    margin:0;background:var(--bg);color:var(--fg);
    font:15px/1.75 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;
    display:flex;justify-content:center;
  }
  .app{width:100%;max-width:560px;height:100dvh;display:flex;flex-direction:column;
       background:var(--bg);position:relative}
  @media(min-width:600px){
    body{background:#eef0f4;padding:16px}
    .app{height:calc(100dvh - 32px);border-radius:22px;box-shadow:0 8px 40px rgba(20,30,60,.10);
         overflow:hidden;background:var(--bg)}
  }

  header{flex:0 0 auto;padding:14px 18px 10px;text-align:center;position:relative}
  header h1{font-size:15px;margin:0;font-weight:600;letter-spacing:.2px}
  header .dot{display:inline-block;width:6px;height:6px;border-radius:50%;
    background:#22c55e;margin-right:5px;vertical-align:1px}
  header .sub{font-size:11px;color:var(--sub);margin-top:2px}

  #list{flex:1 1 auto;overflow-y:auto;padding:6px 14px 12px;scroll-behavior:smooth}
  #list::-webkit-scrollbar{width:0}

  .row{display:flex;margin:14px 0;align-items:flex-start;gap:8px}
  .row.me{justify-content:flex-end}
  .avatar{flex:0 0 28px;width:28px;height:28px;border-radius:50%;
    background:linear-gradient(135deg,#5b8cff,#2f6bff);color:#fff;font-size:13px;
    display:flex;align-items:center;justify-content:center;margin-top:2px}
  .bubble{max-width:82%;padding:10px 14px;border-radius:16px;word-break:break-word;
    background:var(--bubble);box-shadow:0 1px 2px rgba(16,24,40,.06)}
  .row.me .bubble{background:var(--user);color:#fff;border-bottom-right-radius:6px}
  .row.ai .bubble{border-bottom-left-radius:6px}

  .bubble h2{font-size:15px;margin:10px 0 4px;font-weight:600}
  .bubble h2:first-child{margin-top:2px}
  .bubble p{margin:6px 0}
  .bubble strong{font-weight:600}
  .cite{color:var(--blue);font-size:10px;vertical-align:super;font-weight:600;
        margin-left:1px;cursor:pointer}
  .row.me .cite{color:#cfe0ff}
  .bubble .line{animation:up .28s ease both}
  @keyframes up{from{opacity:0;transform:translateY(4px)}to{opacity:1;transform:none}}

  .status{display:flex;align-items:center;gap:7px;color:var(--sub);font-size:12.5px}
  .dots{display:inline-flex;gap:3px}
  .dots i{width:4px;height:4px;border-radius:50%;background:#b9bfcc;animation:b 1.2s infinite}
  .dots i:nth-child(2){animation-delay:.15s}
  .dots i:nth-child(3){animation-delay:.3s}
  @keyframes b{0%,60%,100%{opacity:.35;transform:translateY(0)}30%{opacity:1;transform:translateY(-3px)}}

  .meta{font-size:11px;color:#a6abb8;margin-top:8px}
  details{margin-top:8px;font-size:12.5px;color:var(--sub)}
  details summary{cursor:pointer;color:var(--blue);list-style:none;font-size:12.5px}
  details summary::-webkit-details-marker{display:none}
  details .src{padding:6px 0 0;font-size:12px;line-height:1.9}
  details .src a{color:#4b5563;text-decoration:none;display:block;
    overflow:hidden;text-overflow:ellipsis;white-space:nowrap}

  .empty{text-align:center;color:var(--sub);padding:48px 20px 10px}
  .empty .logo{width:54px;height:54px;border-radius:16px;margin:0 auto 14px;
    background:linear-gradient(135deg,#6f9bff,#2f6bff);box-shadow:0 8px 20px rgba(47,107,255,.25)}
  .empty h2{font-size:17px;color:var(--fg);margin:0 0 6px;font-weight:600}
  .empty p{margin:0;font-size:13px}
  .chips{display:flex;flex-wrap:wrap;gap:8px;justify-content:center;margin-top:20px}
  .chip{background:#fff;border:1px solid var(--line);color:#4b5563;font-size:12.5px;
    padding:8px 13px;border-radius:16px;cursor:pointer;transition:.15s}
  .chip:active{background:var(--blue-soft);border-color:#c9d8ff;color:var(--blue)}

  footer{flex:0 0 auto;padding:8px 12px calc(10px + env(safe-area-inset-bottom));
         background:linear-gradient(to top,var(--bg) 60%,rgba(247,248,250,.6))}
  .bar{display:flex;align-items:flex-end;gap:8px;background:#fff;border:1px solid var(--line);
       border-radius:22px;padding:6px 6px 6px 14px;box-shadow:0 2px 12px rgba(16,24,40,.05)}
  .bar textarea{flex:1;border:0;outline:0;resize:none;background:transparent;color:var(--fg);
    font:15px/1.5 inherit;max-height:110px;padding:7px 0}
  .bar textarea::placeholder{color:#b3b8c4}
  .send{flex:0 0 34px;width:34px;height:34px;border-radius:50%;border:0;cursor:pointer;
    background:var(--blue);color:#fff;font-size:16px;display:flex;align-items:center;
    justify-content:center;transition:.15s}
  .send:disabled{background:#d5dae4;cursor:default}
  .hint{text-align:center;font-size:10.5px;color:#b3b8c4;padding:7px 0 0}
  .usage{text-align:center;font-size:10.5px;color:#c2c7d2;padding:2px 0 0}
  .usage.warn{color:#e08a00}
</style></head>
<body>
<div class="app">
  <header>
    <h1><span class="dot"></span>研究助手</h1>
    <div class="sub">联网检索 · 逐条取证 · 每句带出处</div>
  </header>

  <div id="list">
    <div class="empty" id="empty">
      <div class="logo"></div>
      <h2>有什么想了解的？</h2>
      <p>我会帮你查资料、交叉核对，给出带出处的答案</p>
      <div class="chips">
        <div class="chip">RAG 和长上下文哪个更适合企业知识库</div>
        <div class="chip">AI Agent 在生产环境最常见的失败模式</div>
        <div class="chip">多智能体协作真的比单智能体好吗</div>
      </div>
    </div>
  </div>

  <footer>
    <div class="bar">
      <textarea id="q" rows="1" placeholder="问点什么…"></textarea>
      <button class="send" id="send" disabled>↑</button>
    </div>
    <div class="hint">答案由 AI 检索生成，重要信息请点开来源核实</div>
    <div class="usage" id="usage"></div>
  </footer>
</div>

<script>
const list=document.getElementById('list'), box=document.getElementById('q'),
      btn=document.getElementById('send'), empty=document.getElementById('empty');
const CODE=new URLSearchParams(location.search).get('code')||'';
const QS=u=>CODE?u+(u.includes('?')?'&':'?')+'code='+encodeURIComponent(CODE):u;
let es=null;

const STATUS={planner:'正在拆解问题',search:'正在检索资料',fetch:'正在阅读原文',
              extract:'正在整理证据',reflect:'正在交叉核对',write:'正在撰写答案',
              verify:'正在校对引用',error:'正在重试'};
const SEEN=new Set();

function esc(s){return s.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');}

function scrollDown(){list.scrollTop=list.scrollHeight;}

function addUser(text){
  const row=document.createElement('div');row.className='row me';
  row.innerHTML='<div class="bubble"></div>';
  row.querySelector('.bubble').textContent=text;
  list.appendChild(row);scrollDown();
}

function addAI(){
  const row=document.createElement('div');row.className='row ai';
  row.innerHTML='<div class="avatar">研</div><div class="bubble"><div class="status">'+
    '<span class="dots"><i></i><i></i><i></i></span><span class="stext">正在思考</span></div></div>';
  list.appendChild(row);scrollDown();
  return {row,bubble:row.querySelector('.bubble'),stext:row.querySelector('.stext')};
}

function md2lines(md){
  const out=[];
  for(let raw of md.split('\n')){
    let l=raw.trim();
    if(!l) continue;
    l=esc(l).replace(/\[(e\d+)\]/g,'<span class="cite">$1</span>')
           .replace(/\*\*(.+?)\*\*/g,'<strong>$1</strong>');
    if(l.startsWith('## ')) out.push(`<h2>${l.slice(3)}</h2>`);
    else if(l.startsWith('### ')) out.push(`<p><strong>${l.slice(4)}</strong></p>`);
    else if(l.startsWith('- ')) out.push(`<p>• ${l.slice(2)}</p>`);
    else out.push(`<p>${l}</p>`);
  }
  return out;
}

function typeIn(container, lines, done){
  let i=0;
  (function step(){
    if(i>=lines.length){ done&&done(); return; }
    const d=document.createElement('div');
    d.className='line'; d.innerHTML=lines[i++];
    container.appendChild(d); scrollDown();
    setTimeout(step, lines.length>18?36:60);
  })();
}

function sourcesBlock(evidence, stats){
  const uniq=[], seen=new Set();
  for(const e of evidence||[]){
    const k=e.url;
    if(seen.has(k)) continue;
    seen.add(k); uniq.push(e);
  }
  const meta=document.createElement('div');
  meta.className='meta';
  meta.textContent=`${stats.sources} 个来源 · ${stats.evidence_count} 条证据 · 用时 ${stats.elapsed_s}s`;
  const d=document.createElement('details');
  d.innerHTML=`<summary>查看 ${uniq.length} 个来源</summary><div class="src"></div>`;
  const box2=d.querySelector('.src');
  uniq.slice(0,10).forEach(e=>{
    const a=document.createElement('a');
    a.href=e.url; a.target='_blank'; a.textContent='· '+e.title;
    box2.appendChild(a);
  });
  return [meta,d];
}

function send(q){
  if(!q||es) return;
  empty&&empty.remove();
  addUser(q);
  const ai=addAI();
  btn.disabled=true; box.value=''; box.style.height='auto';
  SEEN.clear();

  let pending=null, stats=null, typed=false, finished=false, errMsg=null;

  function finish(){
    if(finished||!typed||!stats) return;
    finished=true;
    if(pending){
      const [meta,det]=sourcesBlock(pending.evidence,stats);
      ai.bubble.appendChild(meta); ai.bubble.appendChild(det);
    }
    scrollDown();
  }

  es=new EventSource(QS('/api/run?q='+encodeURIComponent(q)));
  let got=false;

  es.onmessage=ev=>{
    const d=JSON.parse(ev.data);
    if(d.type==='step'){
      const label=STATUS[d.step]||'正在处理';
      SEEN.add(label);
      ai.stext.textContent=label;
      scrollDown();
    }else if(d.type==='result'){
      got=true; pending=d;
      const statusEl=ai.bubble.querySelector('.status');
      statusEl&&statusEl.remove();
      const body=document.createElement('div');
      ai.bubble.appendChild(body);
      let md=d.report;
      const cut=md.indexOf('## 参考来源');
      if(cut>0) md=md.slice(0,cut);
      const lines=md2lines(md);
      typeIn(body, lines, ()=>{ typed=true; finish(); });
    }else if(d.type==='error'){
      errMsg=d.message;
      const st=ai.bubble.querySelector('.status'); st&&st.remove();
      ai.bubble.innerHTML='<p style="color:#c2410c">'+esc(d.message)+'</p>';
      scrollDown();
    }else if(d.type==='end'){
      stats=d.stats;
      if(errMsg){ /* 上面已经显示过错误，这里不再覆盖 */ }
      else if(!got){ ai.bubble.innerHTML='<p>没能得到结果，请换个问法再试。</p>'; }
      else{ finish(); }
      es.close(); es=null; btn.disabled=!box.value.trim();
      refreshUsage();
    }
  };
  es.onerror=()=>{
    if(es){es.close();es=null}
    if(!got){ ai.bubble.innerHTML='<p>连接中断，请重试。</p>'; }
    btn.disabled=!box.value.trim();
  };
}

box.addEventListener('input',()=>{
  box.style.height='auto'; box.style.height=Math.min(box.scrollHeight,110)+'px';
  btn.disabled=!box.value.trim()||!!es;
});
box.addEventListener('keydown',e=>{
  if(e.key==='Enter'&&!e.shiftKey){ e.preventDefault(); send(box.value.trim()); }
});
btn.onclick=()=>send(box.value.trim());
document.querySelectorAll('.chip').forEach(c=>c.onclick=()=>send(c.textContent.trim()));

async function refreshUsage(){
  try{
    const r=await fetch(QS('/api/usage'),{cache:'no-store'});
    const d=await r.json();
    const el=document.getElementById('usage');
    if(d.limit>0){
      el.textContent=`今日已用 ¥${d.spent.toFixed(2)} / ¥${d.limit.toFixed(2)}`;
      el.className='usage'+(d.spent>=d.limit*0.8?' warn':'');
    }else{
      el.textContent=`今日已用 ¥${d.spent.toFixed(2)}`;
      el.className='usage';
    }
  }catch(e){}
}
refreshUsage();
</script>
</body></html>
"""


LOGIN_PAGE = r"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>需要访问码</title>
<style>
body{margin:0;height:100dvh;display:flex;align-items:center;justify-content:center;
     background:#f7f8fa;font:15px/1.6 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif;color:#1a1d24}
.box{background:#fff;border-radius:18px;padding:28px 26px;width:min(88vw,340px);
     box-shadow:0 8px 40px rgba(20,30,60,.10);text-align:center}
h1{font-size:16px;margin:0 0 6px;font-weight:600}
p{font-size:12.5px;color:#8b909c;margin:0 0 18px}
input{width:100%;padding:11px 13px;border:1px solid #e9ebf0;border-radius:10px;
      font-size:14px;outline:none;box-sizing:border-box}
input:focus{border-color:#2f6bff}
button{margin-top:12px;width:100%;padding:11px;border:0;border-radius:10px;
       background:#2f6bff;color:#fff;font-size:14px;cursor:pointer}
</style></head><body>
<div class="box">
  <h1>需要访问码</h1>
  <p>向分享者索取，然后填入这里</p>
  <form method="get">
    <input name="code" placeholder="访问码" autocomplete="off" autofocus>
    <button type="submit">进入</button>
  </form>
</div></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass

    # ---- 小工具 ----
    def _json(self, obj: dict, status: int = 200) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _login_page(self) -> None:
        body = LOGIN_PAGE.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _code_of(self, qs: dict) -> str:
        """访问码来源：URL 参数优先，其次 cookie。

        cookie 是为了解决一个具体麻烦——隧道服务的警告页跳转时会丢掉
        ?code=xxx，导致每次都要重新输入。输一次记 30 天，之后免输。
        """
        c = qs.get("code", [""])[0].strip()
        if c:
            return c
        for part in self.headers.get("Cookie", "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "ra_code":
                return v.strip()
        return ""

    def do_GET(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        qs = urllib.parse.parse_qs(parsed.query)
        given = self._code_of(qs)

        # 访问码：设了就必须带对，否则连页面都看不到
        if ACCESS_CODE and given != ACCESS_CODE:
            if parsed.path.startswith("/api/"):
                self._json({"error": "需要访问码"}, 403)
            else:
                self._login_page()
            return

        if parsed.path == "/":
            body = PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            if ACCESS_CODE and qs.get("code", [""])[0] == ACCESS_CODE:
                # 首次带码进入：种一个 cookie，之后这条隧道换了地址也不用再输
                self.send_header(
                    "Set-Cookie", f"ra_code={ACCESS_CODE}; Path=/; Max-Age=2592000; SameSite=Lax"
                )
            self.end_headers()
            self.wfile.write(body)
            return

        if parsed.path == "/api/usage":
            _, spent, limit = check_limit()
            self._json({"spent": round(spent, 3), "limit": limit, "runs": today_runs()})
            return

        if parsed.path == "/api/run":
            if not _rate_ok(self.client_address[0]):
                self._json({"error": f"太快了，每分钟最多 {RATE_LIMIT} 次"}, 429)
                return
            q = qs.get("q", [""])[0].strip()
            self._stream(q or "（空问题）")
            return

        self.send_error(404)

    def _stream(self, question: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        q: "queue.Queue[dict]" = queue.Queue()
        trace = QueueTrace(q)

        def worker() -> None:
            try:
                res = run_research(
                    question, budget=Budget.fast(), log_dir=False, verbose=False, trace=trace
                )
                q.put({"type": "result", "report": res["report"], "evidence": res["evidence"]})
                q.put({"type": "end", "stats": res["stats"]})
            except DailyLimitExceeded as e:
                q.put({"type": "error", "message": str(e)})
                q.put({"type": "end", "stats": {"rounds": 0, "evidence_count": 0, "sources": 0,
                                                "llm_calls": 0, "tokens": 0, "cost_cny": 0,
                                                "elapsed_s": 0}})
            except Exception as e:  # noqa: BLE001
                q.put({"type": "error", "message": f"出错了：{e}"})
                q.put({"type": "end", "stats": {"rounds": 0, "evidence_count": 0, "sources": 0,
                                                "llm_calls": 0, "tokens": 0, "cost_cny": 0,
                                                "elapsed_s": 0}})

        threading.Thread(target=worker, daemon=True).start()

        try:
            while True:
                ev = q.get(timeout=300)
                self.wfile.write(f"data: {json.dumps(ev, ensure_ascii=False)}\n\n".encode("utf-8"))
                self.wfile.flush()
                if ev["type"] == "end":
                    break
        except (BrokenPipeError, ConnectionResetError, queue.Empty):
            pass


def main() -> int:
    banner = "MOCK 模式（未配置大模型 Key，内容是假的）" if MOCK else "LIVE 模式"
    print(f"研究助手 · {banner}")

    suffix = f"/?code={ACCESS_CODE}" if ACCESS_CODE else "/"
    url = f"http://127.0.0.1:{PORT}{suffix}"
    print(f"本机访问：{url}")
    if HOST not in ("127.0.0.1", "localhost"):
        print(f"局域网访问：http://{_lan_ip()}:{PORT}{suffix}   ← 发这个给别人")
        print("   （首次需要放行防火墙 8765 端口，见 README）")
    print(f"限流：每个 IP 每分钟 {RATE_LIMIT} 次" if RATE_LIMIT > 0 else "限流：关闭")
    print("按 Ctrl+C 停止")

    # 自动开浏览器放在 Python 这边：批处理里做嵌套引号太容易出错。
    # 想关掉就设环境变量 OPEN_BROWSER=0（比如在服务器上跑）。
    if os.getenv("OPEN_BROWSER", "1") != "0":

        def _open() -> None:
            time.sleep(1.2)  # 等端口真正开始 listen
            try:
                import webbrowser

                webbrowser.open(url)
            except Exception:  # noqa: BLE001  无图形环境时静默跳过
                pass

        threading.Thread(target=_open, daemon=True).start()

    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\n已停止")
