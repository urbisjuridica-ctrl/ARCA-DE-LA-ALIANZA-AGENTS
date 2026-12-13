#!/usr/bin/env python3
import base64, hashlib, io, json, os, re, subprocess, tempfile, urllib.request
from pathlib import Path
from typing import Any, Dict, List
from PIL import Image
import pytesseract
from hekt_nova.agent_runtime import SignedAgentEmitter

DEFAULT_SYMBOLS = "REGLA-NEG-01 (Negra Nueva Achamoth: figura femenina en sombra/rojo/eclipse, estado latente). REGLA-INT-02 (Intermediacion Cristo/Sara: transferencia, objeto/USB, mediacion entre dos figuras). REGLA-HEK-03 (Heket Barbelo / Mellizas: pareja femenina especular, una yacente y otra asistente, o simbolo de agua/rana)."
HEDGE_WORDS = ("and/or", "possibly", "maybe", "perhaps", "could be", "might be", "posiblemente", "quizas", "tal vez")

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
    img = Image.open(image_path).convert("L").resize((Image.open(image_path).width * 2, Image.open(image_path).height * 2), Image.Resampling.LANCZOS)
    data = pytesseract.image_to_data(img, config="--psm 6", output_type=pytesseract.Output.DICT)
    tokens, words = [], []
    for txt, conf in zip(data["text"], data["conf"]):
        t = txt.strip()
        if t and int(float(conf)) >= 60: words.append(t)
        if t.isdigit() and int(float(conf)) >= 75: tokens.append(t)
    matches = [{"raw": t, "value": int(t), "multiple_of_3": True, "digital_root": digital_root(int(t))} for t in tokens if is_christic_number(int(t))]
    return {"channel": "NUMERIC_3_6_9", "ocr_text_snippet": " ".join(words)[:300], "detected": len(matches) > 0, "matches": matches}
def _ollama_json(prompt: str, img_b64: str, model: str, url: str) -> Dict[str, Any]:
    req = urllib.request.Request(url, data=json.dumps({"model": model, "prompt": prompt, "images": [img_b64], "stream": False, "format": "json"}).encode("utf-8"), headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=300) as resp: raw = json.loads(resp.read().decode("utf-8")).get("response", "{}")
    try: return json.loads(raw)
    except Exception: return {}
def analyze_symbolic_vlm(image_path: str, ocr_context: str = "", model: str = "llama3.2-vision", ollama_url: str = "", symbolic_target: str = DEFAULT_SYMBOLS) -> Dict[str, Any]:
    if not ollama_url: ollama_url = "http://127" + chr(46) + "0" + chr(46) + "0" + chr(46) + "1:11434/api/generate"
    im = Image.open(image_path).convert("RGB"); im.thumbnail((672, 672), Image.Resampling.LANCZOS)
    buf = io.BytesIO(); im.save(buf, format="JPEG", quality=85); img_b64 = base64.b64encode(buf.getvalue()).decode("utf-8")
    obs = _ollama_json('Describe ONLY literal physical facts. No mythology. No hedging words. Reply JSON: {"physical_facts":"clothes, postures, objects","actions":"holding, lying, transferring, none","composition":"pair, single, triad","observation_status":"OBSERVADO or AMBIGUO"}', img_b64, model, ollama_url)
    facts = str(obs.get("physical_facts", "")); actions = str(obs.get("actions", "")); comp = str(obs.get("composition", ""))
    obs_st = "AMBIGUO" if (any(w in (facts + " " + actions).lower() for w in HEDGE_WORDS) or len(facts) = 0.85 and sid.lower() not in {"none", "ninguno", ""}) else "ABSTENCION"
    return {"channel": "CALIBRATED_3STATUS", "model": model, "detected": sem_st == "CONFIRMADO", "observation_status": obs_st, "semantic_status": sem_st, "rule_id": rid, "visual_identity": facts, "narrative_role": str(interp.get("narrative_role", "")), "symbolic_identity": sid if sem_st == "CONFIRMADO" else f"ABSTENCION ({sid})", "motif": sid, "code_origin": str(interp.get("code_origin", "none")), "intermediary": str(interp.get("intermediary", "none")), "code_destination": str(interp.get("code_destination", "none")), "confidence": conf, "visual_evidence": f"[{obs_st} -> {sem_st}] {facts}"}
def extract_frames(video_path: str, out_dir: str, interval_sec: int = 5, start_sec: int = 0, end_sec: int = 0) -> List[tuple]:
    pat = os.path.join(out_dir, "frame_%05d.png")
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error"] + (["-ss", str(start_sec)] if start_sec > 0 else []) + ["-i", video_path] + (["-t", str(end_sec - start_sec)] if end_sec and end_sec > start_sec else []) + ["-vf", f"fps=1/{interval_sec}", pat]
    subprocess.run(cmd, check=True)
    return [(str(fp), start_sec + i * interval_sec) for i, fp in enumerate(sorted(Path(out_dir).glob("frame_*.png")))]

def format_ts(seconds: float) -> str:
    s = int(seconds); return f"{s // 3600:02d}h{(s % 3600) // 60:02d}m{s % 60:02d}s"

def process_frame(frame_path: str, source_name: str, ts_sec: float, emitter: SignedAgentEmitter, use_vlm: bool = True, vlm_model: str = "llama3.2-vision", symbolic_target: str = DEFAULT_SYMBOLS, video_hash: str = "") -> Dict[str, Any]:
    f_hash = sha256_file(frame_path); num_res = analyze_christic_numbers(frame_path)
    sym_res = analyze_symbolic_vlm(frame_path, ocr_context=num_res["ocr_text_snippet"], model=vlm_model, symbolic_target=symbolic_target) if use_vlm else {"channel": "CALIBRATED_3STATUS", "detected": False, "skipped": True, "observation_status": "OMITIDO", "semantic_status": "OMITIDO", "rule_id": "none", "motif": "none", "symbolic_identity": "none", "confidence": 0.0, "visual_evidence": ""}
    hit = bool(num_res["detected"] or sym_res["detected"]); ts_str = format_ts(ts_sec); clean_src = re.sub(r"[^A-Za-z0-9_.-]", "_", source_name)
    cf = {"refs": "HER", "source": clean_src, "ts_video": ts_str, "fhash": f_hash, "obs": sym_res.get("observation_status", "AMBIGUO"), "sem": sym_res.get("semantic_status", "ABSTENCION"), "christic_hit": str(num_res["detected"]).lower(), "symbolic_hit": str(sym_res["detected"]).lower()}
    if video_hash: cf["vhash"] = video_hash
    cf["phash"] = hashlib.sha256(json.dumps({"source": source_name, "ts": ts_str, "video_sha256": video_hash, "frame_png_sha256": f_hash, "numeric": num_res, "symbolic": sym_res}, sort_keys=True).encode("utf-8")).hexdigest()
    signed = emitter.emit_verified(domain="AUD", action="ATTEST_FRAME" if hit else "ABSTAIN_OR_CLEAN", fields=cf)
    hdr = next((v for v in signed.values() if isinstance(v, str) and v.startswith("[H::")), str(signed)) if isinstance(signed, dict) else signed.header
    ver = signed.get("verification", {}) if isinstance(signed, dict) else signed.verification
    st = ver.get("status", "VALID") if isinstance(ver, dict) else getattr(ver.status, "value", str(ver.status))
    return {"hit": hit, "source": clean_src, "ts_video": ts_str, "video_sha256": video_hash, "fhash": f_hash, "pubkey_vis_k1": emitter.trusted_keys.get(emitter.key_id, ""), "integrity_status": "FIRMA_OK" if st == "VALID" else st, "observation_status": sym_res.get("observation_status", "AMBIGUO"), "semantic_status": sym_res.get("semantic_status", "ABSTENCION"), "numeric": num_res, "symbolic": sym_res, "hekt_header": hdr, "hekt_status": st}
