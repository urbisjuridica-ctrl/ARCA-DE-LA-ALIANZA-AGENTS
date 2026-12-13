    raw_bytes = json.dumps({"source": source_name, "ts": ts_str, "video_sha256": video_hash, "frame_png_sha256": f_hash, "numeric": num_res, "symbolic": sym_res}, sort_keys=True).encode("utf-8")
    p_hash = hashlib.sha256(raw_bytes).hexdigest()
    cf["phash"] = p_hash
    signed = emitter.emit_verified(domain="AUD", action="ATTEST_FRAME" if hit else "SCAN_FRAME_CLEAN", fields=cf)#!/usr/bin/env python3
import base64, hashlib, io, json, os, re, subprocess, tempfile, urllib.request
from pathlib import Path
from typing import Any, Dict, List
from PIL import Image
import pytesseract
from hekt_nova.agent_runtime import SignedAgentEmitter

DEFAULT_SYMBOLS = "1) Negra Nueva Achamoth (origen del Codigo Arcontico, Nigredo, sombra femenina). 2) Intermediacion Cristo o Sara (dormicion/latencia, mediacion). 3) Heket Barbelo (destino del Codigo, mellizas). 4) Numeros 3-6-9."
def digital_root(n: int) -> int:
    n = abs(int(n))
    return 0 if n == 0 else (9 if n % 9 == 0 else n % 9)
def is_christic_number(n: int) -> bool: return n > 0 and (n % 3 == 0)
def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for ch in iter(lambda: f.read(65536), b""): h.update(ch)
    return h.hexdigest()
def analyze_christic_numbers(image_path: str) -> Dict[str, Any]:
    img = Image.open(image_path).convert("L")
    img = img.resize((img.width * 2, img.height * 2), Image.Resampling.LANCZOS)
    data = pytesseract.image_to_data(img, config="--psm 6", output_type=pytesseract.Output.DICT)
    tokens, words = [], []
    for txt, conf in zip(data["text"], data["conf"]):
        t = txt.strip()
        if t and int(float(conf)) >= 60: words.append(t)
        if t.isdigit() and int(float(conf)) >= 75: tokens.append(t)
    matches = [{"raw": t, "value": int(t), "multiple_of_3": True, "digital_root": digital_root(int(t))} for t in tokens if is_christic_number(int(t))]
    return {"channel": "NUMERIC_3_6_9", "ocr_text_snippet": " ".join(words)[:300], "detected": len(matches) > 0, "matches": matches}
def analyze_symbolic_vlm(image_path: str, ocr_context: str = "", model: str = "llama3.2-vision", ollama_url: str = "http://127.0.0.1:11434/api/generate", symbolic_target: str = DEFAULT_SYMBOLS) -> Dict[str, Any]:
    im = Image.open(image_path).convert("RGB"); im.thumbnail((672, 672), Image.Resampling.LANCZOS)
    buf = io.BytesIO(); im.save(buf, format="JPEG", quality=85)
    img_b64 = base64.b64encode(buf.getvalue()).decode("utf-8")
    prompt = (
        "Strict rule: SYMBOLIC IDENTITY != VISUAL APPEARANCE. Separate analysis into 3 layers grounded in narrative function and on-screen OCR text.\n"
        f"OCR text: {ocr_context or '(none)'}\nTarget ontology: {symbolic_target}\n"
        'Reply ONLY valid JSON: {"visual_identity":"literal visual description","narrative_role":"action or state (dormition/latency, transfer, mediation)","symbolic_identity":"ARCA entity ONLY if justified, else none","code_origin":"Negra Nueva Achamoth or none","intermediary":"Cristo, Sara, or none","code_destination":"Heket Barbelo or none","detected":true/false,"confidence":0.0}'
    )
    req = urllib.request.Request(ollama_url, data=json.dumps({"model": model, "prompt": prompt, "images": [img_b64], "stream": False, "format": "json"}).encode("utf-8"), headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=300) as resp: raw = json.loads(resp.read().decode("utf-8")).get("response", "{}")
    try: p = json.loads(raw)
    except Exception: p = {"detected": False, "symbolic_identity": "none", "confidence": 0.0, "visual_identity": raw[:180], "narrative_role": ""}
    sid = str(p.get("symbolic_identity", "none"))
    det = bool(p.get("detected", False)) and sid.lower() not in {"none", "ninguno", ""}
    return {"channel": "HERMENEUTIC_3LAYER", "model": model, "detected": det, "visual_identity": str(p.get("visual_identity", "")), "narrative_role": str(p.get("narrative_role", "")), "symbolic_identity": sid, "motif": sid, "code_origin": str(p.get("code_origin", "none")), "intermediary": str(p.get("intermediary", "none")), "code_destination": str(p.get("code_destination", "none")), "confidence": float(p.get("confidence", 0.0)), "visual_evidence": f"[Visual] {p.get('visual_identity','')} | [Narrativa] {p.get('narrative_role','')} | [Flujo] {p.get('code_origin','none')} -> {p.get('intermediary','none')} -> {p.get('code_destination','none')}"}

def extract_frames(video_path: str, out_dir: str, interval_sec: int = 5, start_sec: int = 0, end_sec: int = 0) -> List[tuple]:
    pat = os.path.join(out_dir, "frame_%05d.png")
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error"] + (["-ss", str(start_sec)] if start_sec > 0 else []) + ["-i", video_path] + (["-t", str(end_sec - start_sec)] if end_sec and end_sec > start_sec else []) + ["-vf", f"fps=1/{interval_sec}", pat]
    subprocess.run(cmd, check=True)
    return [(str(fp), start_sec + i * interval_sec) for i, fp in enumerate(sorted(Path(out_dir).glob("frame_*.png")))]

def format_ts(seconds: float) -> str:
    s = int(seconds); return f"{s // 3600:02d}h{(s % 3600) // 60:02d}m{s % 60:02d}s"

def process_frame(frame_path: str, source_name: str, ts_sec: float, emitter: SignedAgentEmitter, use_vlm: bool = True, vlm_model: str = "llama3.2-vision", symbolic_target: str = DEFAULT_SYMBOLS, video_hash: str = "") -> Dict[str, Any]:
    f_hash = sha256_file(frame_path); num_res = analyze_christic_numbers(frame_path)
    sym_res = analyze_symbolic_vlm(frame_path, ocr_context=num_res["ocr_text_snippet"], model=vlm_model, symbolic_target=symbolic_target) if use_vlm else {"channel": "HERMENEUTIC_3LAYER", "detected": False, "skipped": True, "motif": "none", "symbolic_identity": "none", "confidence": 0.0, "visual_evidence": ""}
    hit = bool(num_res["detected"] or sym_res["detected"]); ts_str = format_ts(ts_sec); clean_src = re.sub(r"[^A-Za-z0-9_.-]", "_", source_name)
    cf = {"refs": "HER", "source": clean_src, "ts_video": ts_str, "fhash": f_hash, "christic_hit": str(num_res["detected"]).lower(), "symbolic_hit": str(sym_res["detected"]).lower()}
    if video_hash: cf["vhash"] = video_hash
    signed = emitter.emit_verified(domain="AUD", action="ATTEST_FRAME" if hit else "SCAN_FRAME_CLEAN", fields=cf, payload_bytes=json.dumps({"source":source_name,"ts":ts_str,"video_sha256":video_hash,"frame_png_sha256":f_hash,"numeric":num_res,"symbolic":sym_res},sort_keys=True).encode("utf-8"))
    return {"hit": hit, "source": clean_src, "ts_video": ts_str, "video_sha256": video_hash, "fhash": f_hash, "pubkey_vis_k1": emitter.trusted_keys.get(emitter.key_id, ""), "numeric": num_res, "symbolic": sym_res, "hekt_header": signed.header, "hekt_status": signed.verification.status.value}
