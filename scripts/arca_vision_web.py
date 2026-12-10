#!/usr/bin/env python3
import base64, glob, http.server, io, json, os, socketserver, tempfile, urllib.parse
from pathlib import Path
from PIL import Image
from hekt_nova.agent_runtime import SignedAgentEmitter
from scripts.vision_witness import DEFAULT_SYMBOLS, extract_frames, process_frame

HOST, PORT = "127.0.0.1", 8790
DOWN_DIR = os.path.expanduser("~/Descargas")
UP_DIR = "/tmp/arca_vision_uploads"
os.makedirs(UP_DIR, exist_ok=True)

HTML = """<!DOCTYPE html><html lang="es"><head><meta charset="utf-8">
<title>ARCA Vision Witness — HEKT-NOVA v3.0.7</title>
<style>
body{font-family:system-ui,sans-serif;background:#0b0e14;color:#e6edf3;margin:0;padding:20px}
.wrap{max-width:1080px;margin:0 auto}h1{color:#f0c674;font-size:1.5rem;margin:0 0 6px}
.sub{color:#8b949e;margin-bottom:18px;font-size:.9rem}
.panel{background:#161b22;border:1px solid #30363d;border-radius:10px;padding:16px;margin-bottom:18px}
.row{display:grid;grid-template-columns:2fr 2fr 1fr 1fr 1fr;gap:10px;margin-bottom:10px}
label{display:block;font-weight:600;margin-bottom:5px;font-size:.86rem;color:#c9d1d9}
select,input,textarea{width:100%;box-sizing:border-box;background:#0d1117;color:#e6edf3;border:1px solid #30363d;border-radius:6px;padding:8px}
button{background:#238636;color:#fff;border:0;border-radius:6px;padding:10px 18px;font-weight:600;cursor:pointer;margin-top:8px}
button:disabled{background:#30363d}#st{margin-top:10px;color:#58a6ff;font-size:.92rem}
.card{display:grid;grid-template-columns:230px 1fr;gap:14px;background:#161b22;border:1px solid #30363d;border-radius:10px;padding:12px;margin-bottom:12px}
.card.hit{border-color:#d29922;background:#1a1711}.card img{width:100%;border-radius:6px}
.b{display:inline-block;padding:2px 8px;border-radius:10px;font-size:.75rem;font-weight:700}
.bh{background:#d29922;color:#000}.bc{background:#30363d;color:#8b949e}.bv{background:#1f6feb;color:#fff}
pre{background:#0d1117;padding:8px;border-radius:6px;overflow-x:auto;font-size:.76rem;color:#7ee787;margin:6px 0 0}
</style></head><body><div class="wrap">
<h1>🏛 ARCA Vision Witness — Buscador Simbólico y Crístico (HEKT-NOVA v3.0.7)</h1>
<div class="sub">Doble Canal Local: OCR Determinista (3, 6, 9, 12…) + Visión Hermenéutica (Ollama) + Firma Ed25519</div>
<div class="panel">
<div class="row">
  <div><label>1. Vídeo en ~/Descargas</label><select id="sel"></select></div>
  <div><label>O subir vídeo/imagen local</label><input type="file" id="up" accept="video/*,image/*"></div>
  <div><label>Intervalo (seg)</label><input type="number" id="iv" value="15" min="1" max="300"></div><div><label>Inicio (seg)</label><input type="number" id="st_s" value="0" min="0"></div><div><label>Fin (seg, vacío=todo)</label><input type="number" id="en_s" placeholder="Ej: 120" min="1"></div>
</div>
<div class="row" style="grid-template-columns:1fr 3fr">
  <div><label>Modo</label><select id="md"><option value="dual">Doble Canal (OCR + VLM)</option><option value="ocr">Solo Rápido (3-6-9)</option></select></div>
  <div><label>Arquetipos / Códigos a buscar</label><textarea id="tg" rows="2">""" + DEFAULT_SYMBOLS + """</textarea></div>
</div>
<button id="btn" onclick="run()">▶ Iniciar Búsqueda Auditada</button>
<div id="st">Listo.</div>
</div><div id="res"></div></div>
<script>
fetch('/api/videos').then(r=>r.json()).then(l=>{
  const s=document.getElementById('sel');
  s.innerHTML='<option value="">-- Elige un vídeo de Descargas --</option>';
  l.forEach(v=>{const o=document.createElement('option');o.value=v.path;o.textContent=v.name+' ('+v.mb+' MB)';s.appendChild(o);});
});
async function run(){
  const btn=document.getElementById('btn'),st=document.getElementById('st'),res=document.getElementById('res');
  let vp=document.getElementById('sel').value;
  const f=document.getElementById('up').files[0];
  btn.disabled=true;res.innerHTML='';
  if(f){
    st.textContent='Subiendo archivo...';
    const r=await fetch('/api/upload?name='+encodeURIComponent(f.name),{method:'POST',body:await f.arrayBuffer()});
    vp=(await r.json()).path;
  }
  if(!vp){st.textContent='⚠️ Elige o sube un vídeo.';btn.disabled=false;return;}
  const u='/api/scan?path='+encodeURIComponent(vp)+'&iv='+document.getElementById('iv').value+'&ss='+(document.getElementById('st_s').value||0)+'&es='+(document.getElementById('en_s').value||'')+'&md='+document.getElementById('md').value+'&tg='+encodeURIComponent(document.getElementById('tg').value);
  const es=new EventSource(u);
  es.onmessage=e=>{
    const m=JSON.parse(e.data);
    if(m.t==='info')st.textContent=m.x;
    else if(m.t==='frame'){
      const d=m.d,div=document.createElement('div');
      div.className='card'+(d.hit?' hit':'');
      const nums=(d.numeric.matches||[]).map(x=>x.raw+' (raíz '+x.digital_root+')').join(', ')||'Ninguno';
      const sym=d.symbolic.skipped?'Omitido (Modo rápido)':(d.symbolic.motif+' (conf='+d.symbolic.confidence+') — '+d.symbolic.visual_evidence);
      div.innerHTML='<div><img src="data:image/jpeg;base64,'+m.th+'"></div><div>'
        +(d.hit?'<span class="b bh">✨ HALLAZGO</span> ':'<span class="b bc">SIN CÓDIGO</span> ')
        +'<span class="b bv">HEKT: '+d.hekt_status+'</span> <b>['+d.ts_video+']</b> · SHA-256: <code>'+d.frame_sha256.slice(0,16)+'…</code>'
        +'<p style="margin:6px 0 3px"><b>Números 3-6-9:</b> '+nums+'</p>'
        +'<p style="margin:3px 0 6px"><b>Visión:</b> '+sym+'</p>'
        +'<pre>'+d.hekt_header+'</pre></div>';
      res.prepend(div);
    }else if(m.t==='done'){st.textContent=m.x;es.close();btn.disabled=false;}
  };
  es.onerror=()=>{st.textContent='✅ Finalizado.';es.close();btn.disabled=false;};
}
</script></body></html>"""

class Server(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True

class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        if u.path == "/":
            self.send_response(200); self.send_header("Content-Type","text/html; charset=utf-8"); self.end_headers()
            self.wfile.write(HTML.encode("utf-8"))
        elif u.path == "/api/videos":
            out = []
            for ext in ("*.mp4","*.mkv","*.avi","*.webm","*.png","*.jpg"):
                for fp in sorted(glob.glob(os.path.join(DOWN_DIR, ext)), reverse=True):
                    out.append({"name": os.path.basename(fp), "path": fp, "mb": round(os.stat(fp).st_size/1048576, 2)})
            self.send_response(200); self.send_header("Content-Type","application/json"); self.end_headers()
            self.wfile.write(json.dumps(out).encode("utf-8"))
        elif u.path == "/api/scan":
            q = urllib.parse.parse_qs(u.query)
            vp = q.get("path",[""])[0]
            iv = max(1, int(q.get("iv",["15"])[0])); ss = max(0, int(q.get("ss",["0"])[0] or 0)); es_raw = q.get("es",[""])[0]; es_v = int(es_raw) if es_raw.isdigit() else None
            md = q.get("md",["dual"])[0]
            tg = q.get("tg",[DEFAULT_SYMBOLS])[0]
            self.send_response(200); self.send_header("Content-Type","text/event-stream"); self.send_header("Cache-Control","no-cache"); self.end_headers()
            def emit(o):
                self.wfile.write(("data: " + json.dumps(o, ensure_ascii=False) + chr(10)*2).encode("utf-8")); self.wfile.flush()
            inp = Path(vp)
            if not inp.exists():
                emit({"t":"done","x":"⚠️ Archivo no encontrado."}); return
            em = SignedAgentEmitter("vision-web", key_id="vis-k1", audience="codex-cinema")
            with tempfile.TemporaryDirectory(prefix="arca_web_") as td:
                frames = [(str(inp), 0.0)] if inp.suffix.lower() in {".png",".jpg",".jpeg",".webp"} else extract_frames(str(inp), td, interval_sec=iv, start_sec=ss, end_sec=es_v)
                emit({"t":"info","x":f"🎞️ Analizando {len(frames)} fotogramas de {inp.name}..."})
                hits = 0
                for i, (fp, ts) in enumerate(frames, 1):
                    emit({"t":"info","x":f"🔍 Fotograma {i}/{len(frames)} ({inp.name})..."})
                    r = process_frame(fp, inp.name, ts, em, use_vlm=(md=="dual"), symbolic_target=tg)
                    im = Image.open(fp).convert("RGB"); im.thumbnail((340, 200), Image.Resampling.LANCZOS)
                    buf = io.BytesIO(); im.save(buf, format="JPEG", quality=80)
                    if r["hit"]:
                        hits += 1
                        with open("witness_vision.jsonl", "a", encoding="utf-8") as lf:
                            lf.write(json.dumps(r, ensure_ascii=False) + chr(10))
                    emit({"t":"frame","d":r,"th":base64.b64encode(buf.getvalue()).decode("utf-8")})
                emit({"t":"done","x":f"✅ Completado: {len(frames)} fotogramas | {hits} hallazgos sellados."})
    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        if u.path == "/api/upload":
            q = urllib.parse.parse_qs(u.query)
            name = os.path.basename(q.get("name",["upload.mp4"])[0])
            length = int(self.headers.get("Content-Length", "0"))
            dest = os.path.join(UP_DIR, name)
            with open(dest, "wb") as f:
                f.write(self.rfile.read(length))
            self.send_response(200); self.send_header("Content-Type","application/json"); self.end_headers()
            self.wfile.write(json.dumps({"path": dest}).encode("utf-8"))

if __name__ == "__main__":
    print(f"🌐 ARCA Vision Web listo en http://{HOST}:{PORT}", flush=True)
    with Server((HOST, PORT), Handler) as srv:
        srv.serve_forever()
