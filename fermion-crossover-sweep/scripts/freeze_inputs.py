#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
freeze_inputs.py -- STEP 0 input freeze for the geometric-mean crossover sweep.

Fetches the PDG Live 2026 listings fresh (no local copies trusted), parses every
input with its exact source line, drift-checks against the task-pinned values
(ABORT on drift), and writes pdg_2026_frozen_sweep.yaml. Everything downstream
(sweep.py) reads ONLY the frozen YAML.
"""
import hashlib
import math
import os
import re
import subprocess
import sys
import tempfile
import urllib.request
from datetime import datetime, timezone

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PDFDIR = os.path.join(ROOT, "pdfs")
OUT_YAML = os.path.join(ROOT, "pdg_2026_frozen_sweep.yaml")

PDG_BASE = "https://pdg.lbl.gov/2026/"
PDG_FILES = {
    "light-q": "listings/rpp2026-list-light-quarks.pdf",
    "c-q":     "listings/rpp2026-list-c-quark.pdf",
    "b-q":     "listings/rpp2026-list-b-quark.pdf",
    "t-q":     "listings/rpp2026-list-t-quark.pdf",
    "qcd":     "reviews/rpp2026-rev-qcd.pdf",
    # auxiliary PDG Live 2026 tables (lepton pole masses; M_Z for the STEP 1
    # validation checks -- M_Z is not part of the pinned drift list):
    "leptons": "tables/rpp2026-sum-leptons.pdf",
    "gauge":   "tables/rpp2026-sum-gauge-higgs-bosons.pdf",
}

PINNED = {
    # name: (value, err)  -- errors None where the task pins central only
    "m_u":        (2.16,   0.07),      # MeV, MSbar(2 GeV)
    "m_d":        (4.70,   0.07),      # MeV, MSbar(2 GeV)
    "m_s":        (92.9,   0.7),       # MeV, MSbar(2 GeV)
    "m_c":        (1.2729, 0.0045),    # GeV, MSbar(m_c)
    "m_b":        (4.186,  0.006),     # GeV, MSbar(m_b)
    "m_t_direct": (172.60, 0.27),      # GeV, direct (pole-interpreted) average
    "m_t_ms":     (162.5,  None),      # GeV, MSbar(m_t), asymmetric +2.1/-1.5
    "alpha_s":    (0.1180, 0.0009),    # at M_Z
    "m_e":        (0.51099895069, 1.6e-10),   # MeV, pole
    "m_mu":       (105.6583755,   2.3e-6),    # MeV, pole
    "m_tau":      (1776.930,      0.090),     # MeV, pole
}
PINNED_ASYM = {"m_t_ms": (2.1, 1.5)}   # + / -
PINNED_DERIVED = {"mustar_MeV": 1883.099374, "G_GeV": 2.306316}

INPUTS = {}


def fetch(key):
    url = PDG_BASE + PDG_FILES[key]
    req = urllib.request.Request(url, headers={"User-Agent": "fermion-crossover-sweep/1.0"})
    with urllib.request.urlopen(req, timeout=180) as r:
        data = r.read()
    assert data[:4] == b"%PDF", f"not a PDF: {url}"
    path = os.path.join(PDFDIR, os.path.basename(PDG_FILES[key]))
    with open(path, "wb") as f:
        f.write(data)
    out = subprocess.run(["pdftotext", "-layout", path, "-"],
                         capture_output=True, check=True)
    return out.stdout.decode("utf-8", "replace"), data


def reg(name, val, err, key, line, err_plus=None, err_minus=None, **extra):
    d = dict(value=val, error=err, err_plus=err_plus, err_minus=err_minus,
             src_url=PDG_BASE + PDG_FILES[key], src_line=" ".join(line.split()))
    d.update(extra)
    INPUTS[name] = d


def parse_all():
    meta = {}

    txt, data = fetch("light-q")
    vals = []
    for ln in txt.splitlines():
        if "OUR EVALUATION" in ln and "CL" in ln:
            m = re.search(r"^\s*(\d+\.\d+)\s*±\s*(\d+\.\d+)", ln)
            if m:
                vals.append((float(m.group(1)), float(m.group(2)), ln))

    def pick(lo, hi, what):
        cand = [v for v in vals if lo <= v[0] <= hi]
        assert len(cand) == 1, f"{what}: expected 1 OUR EVALUATION candidate, got {cand}"
        return cand[0]

    v, e, s = pick(1.5, 3.0, "m_u")
    reg("m_u", v, e, "light-q", s, scheme="MSbar", scale_GeV=2.0, units="MeV")
    v, e, s = pick(3.5, 6.5, "m_d")
    reg("m_d", v, e, "light-q", s, scheme="MSbar", scale_GeV=2.0, units="MeV")
    v, e, s = pick(50, 150, "m_s")
    reg("m_s", v, e, "light-q", s, scheme="MSbar", scale_GeV=2.0, units="MeV")

    for key, name, lo, hi in [("c-q", "m_c", 1.0, 2.0), ("b-q", "m_b", 3.0, 6.0)]:
        txt, data = fetch(key)
        for ln in txt.splitlines():
            if "OUR EVALUATION" in ln:
                m = re.search(r"^\s*(\d\.\d+)\s*±\s*(\d\.\d+)", ln)
                if m and lo <= float(m.group(1)) <= hi:
                    reg(name, float(m.group(1)), float(m.group(2)), key, ln,
                        scheme="MSbar", scale="m_q", units="GeV")
                    break

    txt, data = fetch("t-q")
    done_direct = False
    for ln in txt.splitlines():
        m = re.search(r"^\s*(17\d\.\d+)\s*±\s*(\d+\.\d+)\s+OUR AVERAGE", ln)
        if m and 165.0 <= float(m.group(1)) <= 176.0:
            reg("m_t_direct", float(m.group(1)), float(m.group(2)), "t-q", ln,
                scheme="direct average (pole-interpreted)", units="GeV")
            done_direct = True
            break
    assert done_direct, "t direct OUR AVERAGE not found"
    m = re.search(r"\+\s*(\d+\.\d+)\s+OUR AVERAGE\s*\n\s*(16\d\.\d+)\s*[−-]\s*(\d+\.\d+)", txt)
    assert m, "t-quark MSbar (cross-section) OUR AVERAGE block not found"
    reg("m_t_ms", float(m.group(2)), None, "t-q",
        f"{m.group(2)} + {m.group(1)} / - {m.group(3)}   OUR AVERAGE "
        "(t-Quark Mass from Cross-Section Measurements, MSbar)",
        err_plus=float(m.group(1)), err_minus=float(m.group(3)),
        scheme="MSbar", scale="m_t", units="GeV")

    txt, data = fetch("qcd")
    found = False
    for ln in txt.splitlines():
        if "PDG 20" in ln and "average" in ln and "without lattice" not in ln:
            m = re.search(r"=\s*(0\.\d+)\s*±\s*(0\.\d+)", ln)
            if m:
                reg("alpha_s", float(m.group(1)), float(m.group(2)), "qcd", ln,
                    scheme="QCD coupling at M_Z", units="dimensionless")
                found = True
                break
    assert found, "alpha_s PDG average line not found"

    txt, data = fetch("leptons")

    def lep(window, name):
        for ln in txt.splitlines():
            m = re.search(r"Mass m = (\d+\.\d+)\s*±\s*(\d+\.\d+) MeV", ln)
            if m and window[0] <= float(m.group(1)) <= window[1]:
                reg(name, float(m.group(1)), float(m.group(2)), "leptons", ln,
                    scheme="pole", units="MeV")
                return
        raise AssertionError(f"lepton {name} not found")

    lep((0.5009, 0.5110), "m_e")
    lep((105.0, 106.0), "m_mu")
    lep((1700.0, 1900.0), "m_tau")

    txt, data = fetch("gauge")
    for ln in txt.splitlines():
        m = re.search(r"Mass m = (91\.\d+)\s*±\s*(0\.\d+) GeV", ln)
        if m:
            reg("M_Z", float(m.group(1)), float(m.group(2)), "gauge", ln,
                scheme="pole", units="GeV")
            break
    assert "M_Z" in INPUTS, "M_Z not found"

    for key in PDG_FILES:
        path = os.path.join(PDFDIR, os.path.basename(PDG_FILES[key]))
        with open(path, "rb") as f:
            blob = f.read()
        meta[key] = dict(url=PDG_BASE + PDG_FILES[key],
                         sha256=hashlib.sha256(blob).hexdigest(),
                         bytes=len(blob))
    return meta


def drift_check():
    bad = []
    for name, (pv, pe) in PINNED.items():
        got = INPUTS[name]
        if abs(got["value"] - pv) > 1e-9 * max(1.0, abs(pv)):
            bad.append((name, "value", pv, got["value"]))
        if pe is not None and got["error"] is not None and abs(got["error"] - pe) > 1e-9:
            bad.append((name, "error", pe, got["error"]))
    for name, (pp, pm) in PINNED_ASYM.items():
        got = INPUTS[name]
        if abs(got["err_plus"] - pp) > 1e-9 or abs(got["err_minus"] - pm) > 1e-9:
            bad.append((name, "asym-error", (pp, pm), (got["err_plus"], got["err_minus"])))
    return bad


def main():
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    meta = parse_all()
    bad = drift_check()

    me = INPUTS["m_e"]["value"]
    mmu = INPUTS["m_mu"]["value"]
    mtau = INPUTS["m_tau"]["value"]
    mustar = me + mmu + mtau                       # MeV, exact algebra
    P2me = 2.0 * me                                # MeV
    G = math.sqrt(1.5) * mustar * 1e-3             # GeV
    anchors = {
        "mustar":          mustar,
        "two_me":          P2me,
        "G":               G,                      # GeV
        "anchor_m_tau":    mtau,
        "mustar_plus_mtau": mustar + mtau,
        "two_m_tau":       2.0 * mtau,
        "half_mustar":     mustar / 2.0,
        "two_mustar":      2.0 * mustar,
        "three_half_mustar": 1.5 * mustar,
    }
    for k, v in anchors.items():
        assert v > 0

    if abs(mustar - PINNED_DERIVED["mustar_MeV"]) > 5e-7 or \
       abs(G - PINNED_DERIVED["G_GeV"]) > 5e-7:
        bad.append(("derived", "mustar/G",
                    (PINNED_DERIVED["mustar_MeV"], PINNED_DERIVED["G_GeV"]),
                    (mustar, G)))

    doc = {
        "meta": {
            "task": "geometric-mean crossover sweep of charged-fermion masses over running scale",
            "fetch_timestamp_utc": ts,
            "pdg_edition": "PDG Live 2026 (pdg.lbl.gov/2026/)",
            "fetch_policy": "PDG LIVE 2026 VALUES ONLY; fetched fresh at freeze time; sweep.py reads only this file",
            "generator": "scripts/freeze_inputs.py",
        },
        "sources": meta,
        "inputs": INPUTS,
        "derived": {
            "units": "mustar and non-G anchors in MeV; G in GeV (as pinned by the task)",
            "mustar_MeV": mustar,
            "two_me_MeV": P2me,
            "G_GeV": G,
            "algebra": "mustar = m_e + m_mu + m_tau ; P = 2 m_e ; G = sqrt(3/2) * mustar",
            "anchor_menu": anchors,
        },
        "pinned_drift_check": {
            "status": "PASS" if not bad else "FAIL",
            "pinned": {k: {"value": v[0], "error": v[1]} for k, v in PINNED.items()},
            "asymmetric": {k: {"plus": v[0], "minus": v[1]} for k, v in PINNED_ASYM.items()},
            "derived_expected": PINNED_DERIVED,
            "mismatches": [dict(quantity=b[0], what=b[1], pinned=b[2], live=b[3]) for b in bad],
        },
    }
    with open(OUT_YAML, "w") as f:
        yaml.safe_dump(doc, f, sort_keys=False, default_flow_style=False, width=100)

    for k, v in INPUTS.items():
        print(f"  {k:12s} = {v['value']!r:<16} +/- {v['error']}"
              f"{'  [+' + str(v['err_plus']) + '/-' + str(v['err_minus']) + ']' if v.get('err_plus') else ''}")
        print(f"       src: {v['src_url']}")
        print(f"       line: {v['src_line']}")
    print(f"\nmustar = {mustar!r} MeV ; G = {G!r} GeV")
    print(f"drift check: {doc['pinned_drift_check']['status']}")
    if bad:
        for b in bad:
            print(f"  DRIFT {b}")
        print("ABORT: live PDG values differ from task-pinned values.", file=sys.stderr)
        sys.exit(2)
    print(f"wrote {OUT_YAML}")


if __name__ == "__main__":
    main()
