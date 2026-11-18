#!/usr/bin/env python3
"""
gd_run.py — Unified CLI harness for Graduated Dissent Bench.

Runs the graduated_dissent adversarial audit pipeline headlessly, producing
run JSONs byte-compatible with the browser UI's saved runs (same runs/ dir,
same schema, same dedup index). The UI at /dissent/ remains the human
interface; this harness is the batch/agent interface. Both drive the SAME
Python backend (server.py on :8007) and the SAME prompt definitions.

Single source of truth: prompts are NOT copied here. At startup the harness
fetches /index.html from the live backend and extracts PROMPTS,
PROMPT_SECTIONS, GENRE_NOTES, and the escalation thresholds — so a prompt
edit in index.html is picked up automatically on the next run.

Usage:
    gd_run.py run paper.tex [--paper-id SLUG] [--models JSON]
                 [--genre general] [--force-escalate] [--dry-run] [--no-save]
    gd_run.py list [--limit N]
    gd_run.py dup-check paper.tex

Exit codes for `run`: 0 = not_flagged, 1 = flagged, 2 = retraction-worthy,
3 = error. This lets audit loops branch on verdict directly.

Examples:
    gd_run.py run ~/selfcorr-benchmarks/manuscript/main.tex \
        --models '{"prover_a":"claude-opus-5-5","prover_b":"openai/gpt-6.2-sol@xhigh",
                   "judge":"deepseek/deepseek-v4-pro","arbiter":"claude-opus-5-5"}'
    gd_run.py list --limit 5
"""

import argparse
import importlib.util
import json
import re
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_BASE = "http://127.0.0.1:8007"
STALL_LIMIT_S = 120
MAX_RETRIES = 2  # UI retries transient stream failures (stall/empty/5xx)

# Structural mirror of getStepsForCondition('graduated_dissent') in index.html.
# Step definitions are control flow, not content; content lives in PROMPTS.
GD_STEPS = [
    {"id": "prover_a", "label": "Prover A", "role": "prover_a", "prompt": "prover"},
    {"id": "prover_b", "label": "Prover B", "role": "prover_b", "prompt": "prover"},
    {"id": "judge", "label": "Judge", "role": "judge", "prompt": "judge"},
    {"id": "escalation_check", "label": "Escalation Check", "role": None, "prompt": None},
    {"id": "steelman_a", "label": "Steelman A", "role": "prover_a", "prompt": "steelman", "conditional": True},
    {"id": "steelman_b", "label": "Steelman B", "role": "prover_b", "prompt": "steelman", "conditional": True},
    {"id": "arbiter", "label": "Arbiter", "role": "arbiter", "prompt": "arbiter", "conditional": True},
]


# ── Minimal JS-literal extraction ────────────────────────────────
# index.html defines its templates as JS const objects using backtick
# strings and {placeholder} substitution. We parse the object literal
# faithfully: backtick/single/double-quoted strings, escapes, comments.

def _extract_js_literal(html: str, name: str) -> str:
    """Return the raw source of `const NAME = <object>;` from the HTML."""
    m = re.search(rf"\bconst\s+{re.escape(name)}\s*=\s*", html)
    if not m:
        raise RuntimeError(f"{name} not found in index.html — UI changed?")
    i = m.end()
    depth = 0
    in_str = None
    out = []
    while i < len(html):
        c = html[i]
        nxt = html[i + 1] if i + 1 < len(html) else ""
        if in_str:
            out.append(c)
            if c == "\\":
                out.append(nxt)
                i += 2
                continue
            if c == in_str:
                in_str = None
            i += 1
            continue
        if c in "`'\"":
            in_str = c
            out.append(c)
        elif c == "/" and nxt == "/":
            j = html.find("\n", i)
            i = j if j != -1 else len(html)
            continue
        elif c == "/" and nxt == "*":
            j = html.find("*/", i + 2)
            i = j + 2 if j != -1 else len(html)
            continue
        elif c in "{[":
            depth += 1
            out.append(c)
        elif c in "}]":
            depth -= 1
            out.append(c)
            if depth == 0:
                return "".join(out)
        else:
            out.append(c)
        i += 1
    raise RuntimeError(f"unterminated literal {name}")


def _unescape_js_string(s: str) -> str:
    return (s.replace("\\`", "`").replace("\\n", "\n").replace("\\t", "\t")
             .replace("\\'", "'").replace('\\"', '"').replace("\\\\", "\\"))


def _parse_js_obj(src: str):
    """Parse a flat JS object literal of string values: { key: `str`, ... }.
    Nested objects (GENRE_NOTES is flat; PROMPTS flat) supported one level."""
    src = src.strip()
    if not (src.startswith("{") and src.endswith("}")):
        raise RuntimeError("expected object literal")
    body = src[1:-1]
    out = {}
    i = 0
    keys = []
    # tokenize top-level entries
    while i < len(body):
        while i < len(body) and body[i] in " \t\n\r,":
            i += 1
        if i >= len(body):
            break
        m = re.match(r"([A-Za-z0-9_]+)\s*:", body[i:])
        if not m:
            raise RuntimeError(f"bad JS obj near: {body[i:i+40]!r}")
        key = m.group(1)
        i += m.end()
        while i < len(body) and body[i] in " \t\n\r":
            i += 1
        q = body[i]
        if q in "`'\"":
            i += 1
            buf = []
            while i < len(body):
                c = body[i]
                if c == "\\":
                    buf.append(body[i:i + 2])
                    i += 2
                    continue
                if c == q:
                    break
                buf.append(c)
                i += 1
            i += 1
            out[key] = _unescape_js_string("".join(buf))
        elif q == "{":
            sub, i = _consume_object(body, i)
            out[key] = _parse_js_obj(sub)
        else:
            raise RuntimeError(f"unexpected value for {key}")
    return out


def _consume_object(s: str, i: int):
    depth = 0
    in_str = None
    start = i
    while i < len(s):
        c = s[i]
        if in_str:
            if c == "\\":
                i += 2
                continue
            if c == in_str:
                in_str = None
            i += 1
            continue
        if c in "`'\"":
            in_str = c
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return s[start:i + 1], i + 1
        i += 1
    raise RuntimeError("unterminated nested object")


def load_ui_defs(base: str):
    """Fetch live index.html and extract prompt definitions."""
    html = urllib.request.urlopen(f"{base}/index.html", timeout=30).read().decode()
    prompts = _parse_js_obj(_extract_js_literal(html, "PROMPTS"))
    sections = _parse_js_obj(_extract_js_literal(html, "PROMPT_SECTIONS"))
    genre = _parse_js_obj(_extract_js_literal(html, "GENRE_NOTES"))
    def const(name):
        m = re.search(rf"\bconst\s+{name}\s*=\s*([0-9.]+)", html)
        return float(m.group(1)) if m else None
    return {
        "prompts": prompts,
        "sections": sections,
        "genre_notes": genre,
        "theta_accept": const("THETA_ACCEPT"),
        "theta_noise": const("THETA_NOISE"),
    }


# ── Template substitution (mirrors the JS .replace chain, first occurrence) ──

def js_replace(s: str, old: str, new: str) -> str:
    return s.replace(old, new, 1)


def json_dumps_js(obj) -> str:
    """Match JSON.stringify(x, null, 2): 2-space indent, raw unicode."""
    return json.dumps(obj, indent=2, ensure_ascii=False)


# ── Prompt building (ports of buildProverPrompt / buildPrompt) ──────

def build_prover_prompt(prompts, sections, paper_text,
                        strict_grounding=True, require_insufficiency=True,
                        require_strengths=True):
    anti = sections["genreClassification"]
    note_rw = note_mr = strengths_sec = strengths_json = grounding_json = ""
    if strict_grounding:
        anti += sections["strictGrounding"]
        note_rw = "\nREQUIRED: Verbatim quote showing the manuscript fails to address this."
        note_mr = note_rw
    if require_insufficiency:
        anti += sections["requireInsufficiency"]
        grounding_json = sections["groundingJsonFields"]
    elif strict_grounding:
        grounding_json = '"manuscript_quote": "verbatim quote from manuscript relevant to this concern, or \'not addressed\'",'
    if require_strengths:
        strengths_sec = sections["requireStrengths"]
        strengths_json = sections["strengthsJsonField"]
    p = prompts["prover"]
    for old, new in [("{anti_hallucination_sections}", anti),
                     ("{severity_note_rw}", note_rw),
                     ("{severity_note_mr}", note_mr),
                     ("{strengths_section}", strengths_sec),
                     ("{strengths_json}", strengths_json),
                     ("{grounding_json}", grounding_json),
                     ("{paper_text}", paper_text)]:
        p = js_replace(p, old, new)
    return p


def build_prompt(step, prompts, sections, paper_text_with_notes, results, flags):
    kind = step["prompt"]
    if kind == "prover":
        return build_prover_prompt(prompts, sections, paper_text_with_notes, **flags)
    if kind in ("baseline_b1", "baseline_b2", "prompted_retraction"):
        return js_replace(prompts[kind], "{paper_text}", paper_text_with_notes)
    if kind == "judge":
        return (js_replace(prompts["judge"], "{review_a}",
                           json_dumps_js(results.get("prover_a", {}).get("parsed") or {}))
                    .replace("{review_b}",
                           json_dumps_js(results.get("prover_b", {}).get("parsed") or {})))
    if kind == "steelman":
        if step["id"] == "steelman_a":
            own, other = results.get("prover_a"), results.get("prover_b")
        else:
            own, other = results.get("prover_b"), results.get("prover_a")
        return (js_replace(prompts["steelman"], "{own_review}",
                           json_dumps_js((own or {}).get("parsed") or {}))
                    .replace("{other_review}",
                           json_dumps_js((other or {}).get("parsed") or {})))
    if kind == "arbiter":
        p = prompts["arbiter"]
        p = js_replace(p, "{review_a}", json_dumps_js(results.get("prover_a", {}).get("parsed") or {}))
        p = js_replace(p, "{review_b}", json_dumps_js(results.get("prover_b", {}).get("parsed") or {}))
        p = js_replace(p, "{judge_analysis}", json_dumps_js(results.get("judge", {}).get("parsed") or {}))
        p = js_replace(p, "{steelman_a}", json_dumps_js(results.get("steelman_a", {}).get("parsed") or {}))
        p = js_replace(p, "{steelman_b}", json_dumps_js(results.get("steelman_b", {}).get("parsed") or {}))
        p = js_replace(p, "{manuscript}", paper_text_with_notes)
        return p
    if kind == "arbiter_b3":
        p = prompts["arbiter_b3"]
        p = js_replace(p, "{review_a}", json_dumps_js(results.get("prover_a", {}).get("parsed") or {}))
        p = js_replace(p, "{review_b}", json_dumps_js(results.get("prover_b", {}).get("parsed") or {}))
        p = js_replace(p, "{manuscript}", paper_text_with_notes)
        return p
    raise RuntimeError(f"unknown prompt kind {kind}")


# ── Response parsing (port of parseModelJSON) ─────────────────────

def parse_model_json(text: str):
    c = re.sub(r"^```(?:json)?\s*", "", text.strip(), flags=re.I)
    c = re.sub(r"\s*```\s*$", "", c)
    s, e = c.find("{"), c.rfind("}")
    if s != -1 and e != -1:
        c = c[s:e + 1]
    try:
        return json.loads(c)
    except Exception:
        pass
    try:
        import json_repair
        return json.loads(json_repair.repair_json(c))
    except Exception:
        pass
    # Legacy hardened repair pipeline (index.html): control chars, LaTeX
    # backslashes, trailing commas, doubled braces.
    fixed = re.sub(r"[\x00-\x08\x0B\x0C\x0E-\x1F]", "", c)
    fixed = re.sub(r'\\(?!["\\/bfnrtu])', r"\\\\", fixed)
    if "{{" in fixed:
        fixed = fixed.replace("{{", "{").replace("}}", "}")
    fixed = re.sub(r",(\s*[}\]])", r"\1", fixed)
    try:
        return json.loads(fixed)
    except Exception as ex:
        raise ValueError(f"unparseable model JSON: {ex}") from ex


# ── SSE stream client (mirrors runStepViaApi streaming) ───────────

def stream_call(base: str, model: str, prompt: str, label: str) -> str:
    """POST /api/stream, accumulate chunks until 'done'. 120s stall watchdog,
    MAX_RETRIES retries on transient failure — same policy as the UI."""
    last_err = None
    for attempt in range(MAX_RETRIES + 1):
        try:
            return _stream_once(base, model, prompt, label)
        except TransientError as e:
            last_err = e
            wait = 5 * (attempt + 1)
            print(f"    [{label}] transient ({e}); retry {attempt + 1}/{MAX_RETRIES} in {wait}s", flush=True)
            time.sleep(wait)
    raise last_err


class TransientError(Exception):
    pass


def _stream_once(base: str, model: str, prompt: str, label: str) -> str:
    body = json.dumps({"model": model, "prompt": prompt, "api_key": ""}).encode()
    req = urllib.request.Request(f"{base}/api/stream", data=body,
                                 headers={"Content-Type": "application/json"})
    accumulated = ""
    try:
        resp = urllib.request.urlopen(req, timeout=None)
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:200]
        raise TransientError(f"stream HTTP {e.code}: {detail}")
    last_activity = time.time()
    buf = b""
    event_type = None
    data_parts = []
    while True:
        chunk = resp.read1(65536) if hasattr(resp, "read1") else resp.read(65536)
        if not chunk:
            break
        last_activity = time.time()
        buf += chunk
        while b"\n" in buf:
            line, buf = buf.split(b"\n", 1)
            line = line.decode(errors="replace").rstrip("\r")
            if line.startswith("event: "):
                event_type = line[7:].strip()
            elif line.startswith("data: "):
                data_parts.append(line[6:])
            elif line == "" and event_type and data_parts:
                payload = "\n".join(data_parts)
                data_parts = []
                ev, event_type = event_type, None
                try:
                    data = json.loads(payload)
                except Exception:
                    data = {"text": payload}
                if ev == "chunk":
                    accumulated += data.get("text", "")
                elif ev == "done":
                    return accumulated or accumulated
                elif ev == "error":
                    raise TransientError(data.get("error", "stream error"))
                # 'reasoning' and 'heartbeat' are display-only; ignore
        if time.time() - last_activity > STALL_LIMIT_S:
            raise TransientError(f"stream stalled {STALL_LIMIT_S}s")
    if not accumulated:
        raise TransientError("no response received")
    return accumulated


# ── Provider mapping: import the real server.py ───────────────────

_server_mod = None


def model_to_provider(model: str) -> str:
    global _server_mod
    if _server_mod is None:
        spec = importlib.util.spec_from_file_location(
            "gd_server", "/var/www/manuscripts.ad-research.org/dissent/server.py")
        _server_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(_server_mod)
    return _server_mod.model_to_provider(model)


# ── Pipeline ──────────────────────────────────────────────────────

def run_pipeline(base, paper_text, paper_id, models, genre, flags,
                 force_escalate=False, save=True):
    ui = load_ui_defs(base)
    prompts, sections = ui["prompts"], ui["sections"]
    theta_accept = ui["theta_accept"] or 0.90
    theta_noise = ui["theta_noise"] or 0.15
    genre_note = ui["genre_notes"].get(genre, "")
    paper_with_notes = (f"\n\nGENRE CONTEXT: {genre_note}\n" if genre_note else "") + paper_text

    run_id = f"{paper_id}_{'graduated_dissent'}_{int(time.time() * 1000)}"
    run = {
        "run_id": run_id, "paper_id": paper_id, "condition": "graduated_dissent",
        "mode": "api",
        "started_at": datetime.now(timezone.utc).isoformat(),
        "completed_at": None,
        "paper_text": paper_text, "paper_text_length": len(paper_text),
        "negative_prompt": None, "paper_genre": genre,
        "models": dict(models),
        "thresholds": {"theta_accept": theta_accept, "theta_noise": theta_noise},
        "steps": [], "escalation": None, "final_result": None,
        "harness": "gd_run.py (unified CLI; prompts extracted live from index.html)",
    }
    results = {}
    escalated = None

    print(f"run_id: {run_id}")
    print(f"models: {json.dumps(models)}")

    for step in GD_STEPS:
        sid = step["id"]
        if step.get("conditional") and escalated is False:
            run["steps"] = [s for s in run["steps"] if s.get("step_id") != sid]
            run["steps"].append({"step_id": sid, "step_label": step["label"],
                                 "skipped": True, "reason": "No escalation"})
            print(f"[{step['label']}] skipped (no escalation)")
            continue

        if sid == "escalation_check":
            agreement = (results.get("judge", {}).get("parsed") or {}).get("agreement_score", 0) or 0
            snr = round((1.0 - agreement) / theta_noise, 2)
            if force_escalate:
                level, escalated = "L2-forced", True
            elif agreement >= theta_accept:
                level, escalated = "L0", False
            elif snr < 1.0:
                level, escalated = "L1", False
            else:
                level, escalated = "L2", True
            run["escalation"] = {"agreement_score": agreement, "snr": snr,
                                 "level": level, "escalated": escalated,
                                 "forced": bool(force_escalate)}
            run["steps"] = [s for s in run["steps"] if s.get("step_id") != sid]
            run["steps"].append({"step_id": sid, "step_label": step["label"],
                                 **run["escalation"],
                                 "timestamp": datetime.now(timezone.utc).isoformat()})
            print(f"[Escalation] agreement={agreement:.3f} snr={snr:.2f} -> {level}"
                  f"{' (forced)' if force_escalate else ''}")
            continue

        model = models[step["role"]]
        provider = model_to_provider(model)
        prompt = build_prompt(step, prompts, sections, paper_with_notes, results, flags)
        print(f"[{step['label']}] {model} ({provider}) — streaming...", flush=True)
        t0 = time.time()
        raw = stream_call(base, model, prompt, step["label"])
        parsed = parse_model_json(raw)
        dur_ms = int((time.time() - t0) * 1000)
        results[sid] = {"raw": raw, "parsed": parsed}
        run["steps"] = [s for s in run["steps"] if s.get("step_id") != sid]
        run["steps"].append({
            "step_id": sid, "step_label": step["label"], "model": model,
            "provider": provider, "prompt_sent": prompt,
            "prompt_length": len(prompt), "raw_response": raw,
            "raw_response_length": len(raw), "parsed_response": parsed,
            "started_at": datetime.now(timezone.utc).isoformat(),
            "completed_at": datetime.now(timezone.utc).isoformat(),
            "duration_ms": dur_ms,
        })
        n_findings = len(parsed.get("findings") or []) if isinstance(parsed, dict) else 0
        verdict = parsed.get("verdict") if isinstance(parsed, dict) else None
        print(f"[{step['label']}] done in {dur_ms / 1000:.1f}s — "
              f"verdict={verdict} findings={n_findings}")

    # finalize (port of finalizeAndShowResults)
    final = None
    for s in reversed(run["steps"]):
        if s.get("parsed_response") and not s.get("skipped"):
            final = s["parsed_response"]
            break
    if not escalated and not (final or {}).get("verdict"):
        final = results.get("prover_a", {}).get("parsed") or {}
    run["final_result"] = final
    run["completed_at"] = datetime.now(timezone.utc).isoformat()
    run["total_duration_ms"] = int((__import__("datetime").datetime
                                    .fromisoformat(run["completed_at"].replace("Z", "+00:00"))
                                    - __import__("datetime").datetime
                                    .fromisoformat(run["started_at"].replace("Z", "+00:00")))
                                   .total_seconds() * 1000)
    if isinstance(final, dict) and final.get("findings"):
        counts = {"RETRACTION-WORTHY": 0, "MAJOR-REVISION": 0, "MINOR": 0}
        for f in final["findings"]:
            sev = f.get("severity")
            if sev in counts:
                counts[sev] += 1
        run["severity_counts"] = counts

    if save:
        body = json.dumps(run).encode()
        req = urllib.request.Request(f"{base}/api/save", data=body,
                                     headers={"Content-Type": "application/json"})
        saved = json.loads(urllib.request.urlopen(req, timeout=30).read())
        print(f"saved: {saved.get('saved')}")

    fr = final or {}
    sc = run.get("severity_counts", {})
    print()
    print(f"verdict: {fr.get('verdict', 'N/A')}  confidence: {fr.get('confidence')}")
    print(f"RW: {sc.get('RETRACTION-WORTHY', 0)}  MR: {sc.get('MAJOR-REVISION', 0)}  "
          f"Minor: {sc.get('MINOR', 0)}")
    esc = run.get("escalation") or {}
    print(f"escalation: {esc.get('level')}  agreement: {esc.get('agreement_score')}  "
          f"SNR: {esc.get('snr')}")
    if fr.get("reasoning"):
        print(f"reasoning: {fr['reasoning'][:400]}")
    return run


# ── CLI ───────────────────────────────────────────────────────────

def cmd_run(args):
    paper = Path(args.paper)
    text = paper.read_text()
    paper_id = args.paper_id
    if not paper_id:
        m = re.search(r"\\title\{([^}]*)\}", text)
        slug = (m.group(1) if m else paper.stem)
        slug = re.sub(r"[^A-Za-z0-9]+", "_", slug).strip("_")[:30]
        paper_id = slug
    models = json.loads(args.models) if args.models else {
        "prover_a": "openai/gpt-6.2-sol",
        "prover_b": "google/gemini-4-carbon",
        "judge": "deepseek/deepseek-v4-pro",
        "arbiter": "claude-opus-4-6",
    }
    flags = {
        "strict_grounding": not args.no_strict_grounding,
        "require_insufficiency": not args.no_require_insufficiency,
        "require_strengths": not args.no_require_strengths,
    }
    if args.dry_run:
        ui = load_ui_defs(args.base)
        p = build_prover_prompt(ui["prompts"], ui["sections"], "<PAPER>", **flags)
        print(f"prover prompt: {len(p)} chars")
        print(p[:1500])
        return 0
    run = run_pipeline(args.base, text, paper_id, models, args.genre, flags,
                       force_escalate=args.force_escalate, save=not args.no_save)
    v = (run.get("final_result") or {}).get("verdict")
    return {"not_flagged": 0, "flagged": 1, "retraction_worthy": 2}.get(v, 3)


def cmd_list(args):
    runs = json.loads(urllib.request.urlopen(
        f"{args.base}/api/runs", timeout=30).read())
    for r in runs[:args.limit]:
        print(f"{r['started_at']}  {r['paper_id']:<28} {r['verdict'] or '?':<18} "
              f"RW={r['rw']} MR={r['mr']} minor={r['minor']}  {r['filename'][:60]}")
    return 0


def cmd_dup_check(args):
    text = Path(args.paper).read_text()
    norm = re.sub(r"\s+", " ", text).strip().lower()
    body = json.dumps({"paper_text": norm}).encode()
    req = urllib.request.Request(f"{args.base}/api/check-duplicate", data=body,
                                 headers={"Content-Type": "application/json"})
    print(urllib.request.urlopen(req, timeout=60).read().decode())
    return 0


def main():
    ap = argparse.ArgumentParser(description="Graduated Dissent unified harness")
    ap.add_argument("--base", default=DEFAULT_BASE, help="backend base URL")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_run = sub.add_parser("run", help="run graduated_dissent pipeline on a paper")
    p_run.add_argument("paper", help="path to manuscript (.tex/.txt/.md)")
    p_run.add_argument("--paper-id", default=None)
    p_run.add_argument("--models", default=None,
                       help='JSON: {"prover_a":..., "prover_b":..., "judge":..., "arbiter":...}')
    p_run.add_argument("--genre", default="general")
    p_run.add_argument("--force-escalate", action="store_true",
                       help="run steelman+arbiter regardless of judge agreement (UI manual-mode analog)")
    p_run.add_argument("--no-strict-grounding", action="store_true")
    p_run.add_argument("--no-require-insufficiency", action="store_true")
    p_run.add_argument("--no-require-strengths", action="store_true")
    p_run.add_argument("--no-save", action="store_true")
    p_run.add_argument("--dry-run", action="store_true",
                       help="print the built prover prompt and exit")

    p_list = sub.add_parser("list", help="list saved runs")
    p_list.add_argument("--limit", type=int, default=10)

    p_dup = sub.add_parser("dup-check", help="check manuscript against dedup index")
    p_dup.add_argument("paper")

    args = ap.parse_args()
    return {"run": cmd_run, "list": cmd_list, "dup-check": cmd_dup_check}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
