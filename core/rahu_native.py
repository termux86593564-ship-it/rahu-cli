# -*- coding: utf-8 -*-
"""
===============================================================================
RAHU CLI — Drop-in Compatibility Shim (`core/rahu_native.py`)
Allows existing RAHU v2 / v3.1 Brains that do `import rahu_native` to run
seamlessly inside Termux CLI without modifying a single line of brain code.
===============================================================================
"""

import json


def progress(pct: int, label: str = "", speed: str = "") -> None:
    """Emit structured progress event for RAHU CLI progress bar renderer."""
    try:
        clamped = max(0, min(100, int(pct)))
    except (TypeError, ValueError):
        clamped = 0
    print(f"[RAHU_PROGRESS] {clamped}|{label}|{speed}", flush=True)


def metric(data: dict) -> None:
    """Emit structured metrics for RAHU CLI telemetry status line."""
    try:
        payload = json.dumps(data if isinstance(data, dict) else {"value": str(data)}, ensure_ascii=False)
    except Exception:
        payload = "{}"
    print(f"[RAHU_METRIC] {payload}", flush=True)


def result(title: str, text: str, copyable: bool = True) -> None:
    """Emit multi-line result summary card using encoded markers."""
    payload = json.dumps(
        {"title": str(title or "RESULT"), "text": str(text or ""), "copyable": bool(copyable)},
        ensure_ascii=False,
    )
    print(f"[RAHU_RESULT_JSON] {payload}", flush=True)


def log(text: str, level: str = "info") -> None:
    """Print tagged log line."""
    tag = str(level or "info").upper()
    print(f"[{tag}] {text}", flush=True)


def clone_and_sign(*args, **kwargs):
    """Gracefully block APK-only native cloning inside Termux CLI."""
    raise NotImplementedError(
        "APK Cloning (`rahu_native.clone_and_sign`) သည် RAHU Android APK အတွင်း၌သာ "
        "အလုပ်လုပ်နိုင်ပါသည် (Termux CLI တွင် မပံ့ပိုးပါ)။"
    )
    
