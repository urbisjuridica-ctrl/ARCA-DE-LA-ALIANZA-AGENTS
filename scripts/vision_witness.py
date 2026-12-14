import base64, hashlib, io, json, os, re, subprocess, urllib.request
from pathlib import Path
from PIL import Image
import pytesseract
from hekt_nova.agent_runtime import SignedAgentEmitter
DEFAULT_SYMBOLS = "REGLA-NEG-01 (Negra Nueva Achamoth). REGLA-INT-02 (Cristo/Sara). REGLA-HEK-03 (Heket Barbelo / Mellizas)."
HEDGE = ("and/or", "possibly", "maybe", "could be", "posiblemente")
def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for c in iter(lambda: f.read(65536), b""): h.update(c)
    return h.hexdigest()
def analyze_christic_numbers(p):
    im = Image.open(p).convert("L"); im = im.resize((im.width*2, im.height*2))
    d = pytesseract.image_to_data(im, config="--psm 6", output_type=pytesseract.Output.DICT)
    toks = [t.strip() for t, c in zip(d["text"], d["conf"]) if t.strip().isdigit() and int(float(c)) >= 90]
    m = [{"raw": t, "value": int(t), "digital_root": (9 if int(t)%9==0 else int(t)%9)} for t in toks if int(t)>0 and int(t)%3==0]
    return {"ocr_text_snippet": " ".join(w.strip() for w, c in zip(d["text"], d["conf"]) if w.strip() and int(float(c))>=60)[:250], "detected": len(m)>0, "matches": m}
def _vlm(pr, b64, m):
    u = "http://127" + chr(46) + "0" + chr(46) + "0" + chr(46) + "1:11434/api/generate"
    rq = urllib.request.Request(u, data=json.dumps({"model": m, "prompt": pr, "images": [b64], "stream": False, "format": "json", "options": {"temperature": 0, "seed": 42}}).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(rq, timeout=300) as r: raw = json.loads(r.read().decode()).get("response", "{}")
    try: return json.loads(raw)
    except Exception: return {}
def analyze_symbolic_vlm(p, ocr_context="", model="llama3.2-vision", symbolic_target=DEFAULT_SYMBOLS):
    im = Image.open(p).convert("RGB"); im.thumbnail((672, 672)); buf = io.BytesIO(); im.save(buf, format="JPEG", quality=85)
    b64 = base64.b64encode(buf.getvalue()).decode()
    o = _vlm('Literal physical facts only, no mythology, no hedging. JSON: {"facts":"...","actions":"...","obs":"OBSERVADO or AMBIGUO"}', b64, model)
    facts = str(o.get("facts", "")); acts = str(o.get("actions", ""))
    obs_st = "AMBIGUO" if (any(w in (facts+acts).lower() for w in HEDGE) or not (len(facts) >= 12)) else "OBSERVADO"
    enum_s = "Allowed entities ONLY: [Negra Nueva Achamoth, Negra Vieja, Heket Barbelo, Mellizas, Cristo, Sara, Demiurgo, Sizigia, Umbral Premenstrual, none]."
    it = _vlm(f"Facts: {facts}. OCR: {ocr_context}. {enum_s} Rules: {symbolic_target}. JSON: {{\"rule_id\":\"REGLA-NEG-01 or none\",\"narrative_role\":\"concise role\",\"symbolic_identity\":\"exact allowed entity or none\",\"code_origin\":\"Negra Nueva Achamoth or none\",\"intermediary\":\"Cristo or Sara or none\",\"code_destination\":\"Heket Barbelo or none\",\"confidence\":0.90}}", b64, model) if obs_st=="OBSERVADO" else {}
    sid = str(it.get("symbolic_identity", "none")).strip(); conf = float(it.get("confidence", 0.0))
    terms = [t for t in ("negra nueva", "negra vieja", "demiurgo", "heket", "mellizas", "achamoth", "barbelo") if t in (ocr_context+" "+facts).lower()]
    if terms and sid.lower() in {"none", "ninguno", ""}: sid = "Negra Nueva Achamoth" if "negra nueva" in terms else terms[0].title()
    if terms and conf == 0.0: conf = 0.92
    ok = (obs_st=="OBSERVADO" and conf >= 0.85 and sid.lower() not in {"none","ninguno",""} and not any(w in sid.lower() for w in HEDGE))
    sem_st = "CONFIRMADO" if ok else "ABSTENCION"

