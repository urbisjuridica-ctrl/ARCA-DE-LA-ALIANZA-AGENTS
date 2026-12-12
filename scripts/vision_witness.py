#!/usr/bin/env python3
"""
HEKT-NOVA v3.0.7 — Dual-Channel Symbolic & Christic-Number Vision Witness
Separates deterministic OCR numeric detection (multiples of 3 / digital root 3-6-9)
from VLM hermeneutic scene analysis (Negra Nueva, Syzygies, Archetypes),
sealing every candidate frame with SHA-256 + Ed25519 (Claim vs. Check).
"""
import argparse
import base64
import hashlib
import json
import os
import re
import subprocess
import tempfile
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

from PIL import Image
import pytesseract

from hekt_nova.agent_runtime import SignedAgentEmitter

DEFAULT_SYMBOLS = (
    "1) Anclaje de la Negra Nueva (Nigredo / materia oscura primordial / descenso al umbral / figura femenina oscura o eclipse revelador). "
    "2) Sizigias (conjunción de opuestos, dualidad especular, alineación solar-lunar, pareja arquetípica en tensión o equilibrio). "
    "3) Tríadas geométricas, umbrales arquitectónicos, relojes detenidos o símbolos alquímicos explícitos."
)


def digital_root(n: int) -> int:
    n = abs(n)
    while n >= 10:
        n = sum(int(d) for d in str(n))
    return n


def analyze_christic_numbers(image_path: str) -> Dict[str, Any]:
    """Deterministic Channel A: OCR + exact mathematical check for multiples of 3 and digital roots {3, 6, 9}."""
    img = Image.open(image_path).convert("L")
    img = img.resize((img.width * 2, img.height * 2), Image.Resampling.LANCZOS)
    data = pytesseract.image_to_data(img, config="--psm 6", output_type=pytesseract.Output.DICT)
    tokens, words = [], []
    for txt, conf in zip(data["text"], data["conf"]):
        t = txt.strip()
        if t and int(float(conf)) >= 60:
            words.append(t)
        if t.isdigit() and int(float(conf)) >= 75:
            tokens.append(t)
    raw_text = " ".join(words)
    matches = []
    for tok in tokens:
        val = int(tok)
        if val <= 0:
            continue
        droot = digital_root(val)
        is_mult3 = (val % 3 == 0)
        if is_mult3 or droot in (3, 6, 9):
            matches.append({
                "raw": tok,
                "value": val,
                "multiple_of_3": is_mult3,
                "digital_root": droot,
            })
    return {
        "channel": "NUMERIC_3_6_9",
        "ocr_text_snippet": raw_text[:160].replace("\n", " "),
        "detected": len(matches) > 0,
        "matches": matches,
    }


def analyze_symbolic_vlm(
    image_path: str,
    model: str = "llama3.2-vision",
    symbolic_target: str = DEFAULT_SYMBOLS,
    ollama_url: str = "http://127.0.0.1:11434/api/generate",
) -> Dict[str, Any]:
    """Hermeneutic Channel B: Local VLM visual inspection guided by Codex symbolic definitions."""
    import io
    im = Image.open(image_path).convert("RGB")
    im.thumbnail((672, 672), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=85)
    img_b64 = base64.b64encode(buf.getvalue()).decode("utf-8")

    prompt = (
        "You are a precision visual analyst for a symbolic cinema archive. "
        "Be strictly skeptical and factual. Describe ONLY what is literally visible without inventing mythological figures. Set detected=true ONLY if there is unmistakable visual evidence of:\n"
        f"{symbolic_target}\n\n"
        "Respond ONLY with valid JSON using this exact schema:\n"
        '{"detected": true/false, "motif": "short name or none", "confidence": 0.0_to_1.0, "visual_evidence": "concise factual description of what is visible in the frame"}'
    )

    payload = {
        "model": model,
        "prompt": prompt,
        "images": [img_b64],
        "stream": False,
        "format": "json",
        "options": {"temperature": 0.1},
    }

    req = urllib.request.Request(
        ollama_url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=300) as resp:
        raw = json.loads(resp.read().decode("utf-8")).get("response", "{}")

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        parsed = {"detected": False, "motif": "parse_error", "confidence": 0.0, "visual_evidence": raw[:200]}

    return {
        "channel": "SYMBOLIC_VLM",
        "model": model,
        "detected": bool(parsed.get("detected", False)),
        "motif": str(parsed.get("motif", "none")),
        "confidence": float(parsed.get("confidence", 0.0)),
        "visual_evidence": str(parsed.get("visual_evidence", ""))[:240],
    }


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def format_ts(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 3600:02d}h{(s % 3600) // 60:02d}m{s % 60:02d}s"


def extract_frames(video_path: str, out_dir: str, interval_sec: int = 5, start_sec: int = 0, end_sec: Optional[int] = None) -> List[tuple]:
    pattern = os.path.join(out_dir, "frame_%05d.png")
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error"]
    if start_sec > 0:
        cmd += ["-ss", str(start_sec)]
    cmd += ["-i", video_path]
    if end_sec is not None and end_sec > start_sec:
        cmd += ["-t", str(end_sec - start_sec)]
    cmd += ["-vf", f"fps=1/{interval_sec}", pattern]
    subprocess.run(cmd, check=True)
    frames = sorted(Path(out_dir).glob("frame_*.png"))
    return [(str(fp), start_sec + i * interval_sec) for i, fp in enumerate(frames)]


def process_frame(
    frame_path: str,
    source_name: str,
    ts_sec: float,
    emitter: SignedAgentEmitter,
    use_vlm: bool = True,
    vlm_model: str = "llama3.2-vision",
    symbolic_target: str = DEFAULT_SYMBOLS,
) -> Dict[str, Any]:
    f_hash = sha256_file(frame_path)
    ts_label = format_ts(ts_sec)

    num_res = analyze_christic_numbers(frame_path)
    sym_res = (
        analyze_symbolic_vlm(frame_path, model=vlm_model, symbolic_target=symbolic_target)
        if use_vlm
        else {"channel": "SYMBOLIC_VLM", "detected": False, "skipped": True}
    )

    hit = num_res["detected"] or sym_res.get("detected", False)
    claim_fields = {
        "refs": "HER",
        "source": re.sub(r"[^A-Za-z0-9_.-]", "_", source_name),
        "ts_video": ts_label,
        "fhash": f_hash,
        "christic_hit": str(num_res["detected"]).lower(),
        "symbolic_hit": str(sym_res.get("detected", False)).lower(),
    }
    body_obj = {
        "refs": "HER",
        "source": re.sub(r"[^A-Za-z0-9_.-]", "_", source_name),
        "ts_video": ts_label,
        "fhash": f_hash,
        "numeric_channel": num_res,
        "symbolic_channel": sym_res,
    }
    signed = emitter.emit_verified(
        domain="AUD",
        action="ATTEST_FRAME" if hit else "SCAN_FRAME_CLEAN",
        fields=claim_fields,
        body=json.dumps(body_obj, ensure_ascii=False, sort_keys=True),
    )
    return {
        "hit": hit,
        "refs": "HER",
        "source": re.sub(r"[^A-Za-z0-9_.-]", "_", source_name),
        "ts_video": ts_label,
        "fhash": f_hash,
        "numeric": num_res,
        "symbolic": sym_res,
        "hekt_header": signed["message"].splitlines()[0],
        "hekt_status": signed["status"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="HEKT-NOVA Dual-Channel Symbolic & Christic Vision Witness")
    parser.add_argument("input", help="Path to video file (.mp4/.mkv) or single image (.png/.jpg)")
    parser.add_argument("--interval", type=int, default=5, help="Frame extraction interval in seconds for videos")
    parser.add_argument("--no-vlm", action="store_true", help="Run only deterministic OCR Christic-number channel")
    parser.add_argument("--model", default="llama3.2-vision", help="Ollama vision model name")
    parser.add_argument("--target", default=DEFAULT_SYMBOLS, help="Custom symbolic motif description")
    parser.add_argument("--ledger", default="witness_vision.jsonl", help="Append-only signed output ledger")
    args = parser.parse_args()

    emitter = SignedAgentEmitter("vision-witness", key_id="vis-k1", audience="codex-cinema")
    inp = Path(args.input)
    if not inp.exists():
        raise FileNotFoundError(f"Input not found: {inp}")

    results: List[Dict[str, Any]] = []
    if inp.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}:
        res = process_frame(
            str(inp), inp.name, 0.0, emitter,
            use_vlm=not args.no_vlm, vlm_model=args.model, symbolic_target=args.target
        )
        results.append(res)
    else:
        with tempfile.TemporaryDirectory(prefix="hekt_vision_") as tmpdir:
            frames = extract_frames(str(inp), tmpdir, interval_sec=args.interval)
            print(f"🎞️ Extraídos {len(frames)} fotogramas de {inp.name} (cada {args.interval}s)...")
            for fpath, ts_sec in frames:
                res = process_frame(
                    fpath, inp.name, ts_sec, emitter,
                    use_vlm=not args.no_vlm, vlm_model=args.model, symbolic_target=args.target
                )
                results.append(res)
                if res["hit"]:
                    print(f"✨ HALLAZGO [{res['ts_video']}] -> {res['hekt_header']}")
                    with open(args.ledger, "a", encoding="utf-8") as lf:
                        lf.write(json.dumps(res, ensure_ascii=False) + "\n")

    if inp.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}:
        with open(args.ledger, "a", encoding="utf-8") as lf:
            for r in results:
                if r["hit"]:
                    lf.write(json.dumps(r, ensure_ascii=False) + "\n")

    hits = [r for r in results if r["hit"]]
    print(f"✅ Escaneo completado: {len(results)} fotogramas analizados | {len(hits)} hallazgos sellados en {args.ledger}")


if __name__ == "__main__":
    main()
