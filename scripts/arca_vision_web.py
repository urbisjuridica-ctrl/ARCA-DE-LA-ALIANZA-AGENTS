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
HTML = Path("scripts/arca_vision_ui.html").read_text(encoding="utf-8")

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
            out = [{"name":os.path.basename(fp),"path":fp,"mb":round(os.stat(fp).st_size/1048576,2)} for ext in ("*.mp4","*.mkv","*.avi","*.webm","*.png","*.jpg") for fp in sorted(glob.glob(os.path.join(DOWN_DIR,ext)),reverse=True)]
            self.send_response(200); self.send_header("Content-Type","application/json"); self.end_headers()
            self.wfile.write(json.dumps(out).encode("utf-8"))
        elif u.path == "/api/media":
            vp = urllib.parse.parse_qs(u.query).get("path",[""])[0]
            if os.path.exists(vp) and (vp.startswith(DOWN_DIR) or vp.startswith(UP_DIR)):
                                sz=os.path.getsize(vp); rng=self.headers.get("Range","")
                a,b=0,sz-1
                if rng.startswith("bytes="):
                    pts=rng[6:].split("-"); a=int(pts[0]) if pts[0] else 0; b=int(pts[1]) if len(pts)>1 and pts[1] else sz-1
                    self.send_response(206); self.send_header("Content-Range",f"bytes {a}-{b}/{sz}")
                else: self.send_response(200)
                self.send_header("Content-Type","video/mp4"); self.send_header("Accept-Ranges","bytes"); self.send_header("Content-Length",str(b-a+1)); self.end_headers()
                with open(vp,"rb") as f:
                    f.seek(a); rem=b-a+1
                    while rem>0:
                        ch=f.read(min(262144,rem))
                        if not ch: break
                        self.wfile.write(ch); rem-=len(ch)
        elif u.path == "/api/scan":
            q = urllib.parse.parse_qs(u.query); vp = q.get("path",[""])[0]; iv = max(1,int(q.get("iv",["15"])[0]))
            ss = max(0,int(q.get("ss",["0"])[0] or 0)); er = q.get("es",[""])[0]; ev = int(er) if er.isdigit() else 0
            md = q.get("md",["dual"])[0]; tg = q.get("tg",[DEFAULT_SYMBOLS])[0]
            self.send_response(200); self.send_header("Content-Type","text/event-stream"); self.send_header("Cache-Control","no-cache"); self.end_headers()
            def emit(o): self.wfile.write(("data: "+json.dumps(o,ensure_ascii=False)+"\n\n").encode("utf-8")); self.wfile.flush()
            inp = Path(vp)
            if not inp.exists(): emit({"t":"done","x":"⚠️ Archivo no encontrado."}); return
            em = SignedAgentEmitter("vision-web", key_id="vis-k1", audience="codex-cinema")
            with tempfile.TemporaryDirectory(prefix="arca_web_") as td:
                frames = [(str(inp),0.0)] if inp.suffix.lower() in {".png",".jpg",".jpeg",".webp"} else extract_frames(str(inp),td,interval_sec=iv,start_sec=ss,end_sec=ev)
                tot = max(1,len(frames)); emit({"t":"info","x":f"🎞️ Analizando {len(frames)} fotogramas...","pct":5}); hits = 0
                for i,(fp,ts) in enumerate(frames,1):
                    emit({"t":"info","x":f"🔍 Fotograma {i}/{len(frames)}...","pct":int((i-1)*100/tot)})
                    r = process_frame(fp,inp.name,ts,em,use_vlm=(md=="dual"),symbolic_target=tg)
                    im = Image.open(fp).convert("RGB"); im.thumbnail((340,200),Image.Resampling.LANCZOS); buf = io.BytesIO(); im.save(buf,format="JPEG",quality=80)
                    if r["hit"]:
                        hits += 1
                        with open("witness_vision.jsonl","a",encoding="utf-8") as lf: lf.write(json.dumps(r,ensure_ascii=False)+"\n")
                    emit({"t":"frame","d":r,"sec":ts,"th":base64.b64encode(buf.getvalue()).decode("utf-8")})
                emit({"t":"done","x":f"✅ Completado: {len(frames)} fotogramas | {hits} hallazgos sellados."})
    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        if u.path == "/api/upload":
            name = os.path.basename(urllib.parse.parse_qs(u.query).get("name",["upload.mp4"])[0])
            dest = os.path.join(UP_DIR,name)
            with open(dest,"wb") as f: f.write(self.rfile.read(int(self.headers.get("Content-Length","0"))))
            self.send_response(200); self.send_header("Content-Type","application/json"); self.end_headers()
            self.wfile.write(json.dumps({"path":dest}).encode("utf-8"))

if __name__ == "__main__":
    print(f"🌐 ARCA Vision Studio listo en http://{HOST}:{PORT}", flush=True)
    with Server((HOST, PORT), Handler) as srv: srv.serve_forever()
