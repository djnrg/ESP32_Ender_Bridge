# /// script
# requires-python = ">=3.12"
# dependencies = []
#
# [tool.orcaslicer.plugin]
# name = "MRiscoC Ender 3 V2 Bridge"
# version = "1.5.0"
# description = "Ender 3 V2 (MRiscoC) control, BFT M28 B1, JPG thumbnails, SlicingPipeline AML C29 A + C108, SD Card, UBL/Tramming/BLTouch/Kinematics, MPC/PID, C11 & console (PL/EN)"
# author = "djnrg"
# ///

"""OrcaSlicer 2.5.2 plugin for ESP32-S3 <-> Ender 3 V2 (MRiscoC) bridge."""

from __future__ import annotations

import base64
from collections import deque
import copy
import http.client
import json
import math
import os
import re
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any, Callable

try:
    import orca
    from orca.pages import PagesPluginCapabilityBase
    from orca.script import ScriptPluginCapabilityBase
    from orca.slicing import SlicingPipelineCapabilityBase, Step
    HAS_ORCA = True
except ImportError:
    HAS_ORCA = False

    class _StubPluginResult:
        RecoverableError = 1
        PermanentError = 2

    class _StubExecutionResult:
        def __init__(self, ok: bool = True, msg: str = "", detail: str = "") -> None:
            self.ok = ok
            self.msg = msg
            self.detail = detail

        @classmethod
        def success(cls, msg: str = "", detail: str = "") -> "_StubExecutionResult":
            return cls(True, msg, detail)

        @classmethod
        def failure(cls, _code: Any = None, msg: str = "", detail: str = "") -> "_StubExecutionResult":
            return cls(False, msg, detail)

    class _StubOrcaModule:
        ExecutionResult = _StubExecutionResult
        PluginResult = _StubPluginResult
        base = object

        @staticmethod
        def plugin(cls: Any) -> Any:
            return cls

        @staticmethod
        def request_permissions(**_kwargs: Any) -> None:
            return None

        @staticmethod
        def register_capability(_cap: Any) -> None:
            return None

    class _StubCapabilityBase:
        def __init__(self) -> None:
            self._cfg = "{}"

        def get_config(self) -> str:
            return self._cfg

        def save_config(self, raw: str) -> bool:
            self._cfg = str(raw)
            return True

    class _StubStep:
        psGCodePostProcess = 12

    orca = _StubOrcaModule()
    PagesPluginCapabilityBase = _StubCapabilityBase
    ScriptPluginCapabilityBase = _StubCapabilityBase
    SlicingPipelineCapabilityBase = _StubCapabilityBase
    Step = _StubStep

PLUGIN_VERSION = "1.5.0"
DEFAULT_LANG = "pl"


DEFAULT_HOST = "http://ender3v2.local"
DEFAULT_FALLBACK_HOST = "http://192.168.0.205"
DEFAULT_POLL_INTERVAL = 2.0
VALID_CMD_RE = re.compile(r"^[GMTC]\d+(?:\s.*)?$", re.IGNORECASE)

DEFAULT_FILAMENT_PRESETS: list[dict[str, Any]] = [
    {"id": "pla", "name": "PLA", "hotend": 205, "bed": 60, "style": "primary"},
    {"id": "petg", "name": "PETG", "hotend": 235, "bed": 80, "style": "primary"},
    {"id": "pctg", "name": "PCTG", "hotend": 255, "bed": 85, "style": "warn"},
    {"id": "tpu", "name": "TPU-87A", "hotend": 225, "bed": 50, "style": "sec"},
    {"id": "cooldown", "name": "Schłodź", "hotend": 0, "bed": 0, "style": "danger"},
]

LCD_ELEMENTS: list[dict[str, Any]] = [
    {"e": 2, "key": "bg", "label": "Tło ekranu (Screen Background)", "labelEn": "Screen Background", "default": [1, 2, 1]},
    {"e": 3, "key": "cursor", "label": "Kursor / ikona (Cursor)", "labelEn": "Cursor / Icon", "default": [29, 49, 15]},
    {"e": 4, "key": "titleBg", "label": "Tło nagłówka (Title Background)", "labelEn": "Title Background", "default": [2, 9, 5]},
    {"e": 5, "key": "titleFg", "label": "Tekst nagłówka (Title Text)", "labelEn": "Title Text", "default": [31, 63, 31]},
    {"e": 6, "key": "text", "label": "Tekst zwykły (Text)", "labelEn": "Normal Text", "default": [31, 63, 31]},
    {"e": 7, "key": "selected", "label": "Zaznaczony wiersz (Selected)", "labelEn": "Selected Row", "default": [6, 29, 27]},
    {"e": 8, "key": "split", "label": "Linia podziału (Split Line)", "labelEn": "Split Line", "default": [7, 19, 10]},
    {"e": 9, "key": "highlight", "label": "Podświetlenie wartości (Highlight)", "labelEn": "Value Highlight", "default": [31, 63, 31]},
    {"e": 10, "key": "statusBg", "label": "Tło paska statusu (Status Bg)", "labelEn": "Status Bar Background", "default": [0, 20, 20]},
    {"e": 11, "key": "statusFg", "label": "Tekst statusu (Status Text)", "labelEn": "Status Bar Text", "default": [31, 56, 15]},
    {"e": 12, "key": "popupBg", "label": "Tło okienka Popup (Popup Bg)", "labelEn": "Popup Background", "default": [6, 15, 8]},
    {"e": 13, "key": "popupFg", "label": "Tekst Popup (Popup Text)", "labelEn": "Popup Text", "default": [26, 53, 26]},
    {"e": 14, "key": "alertBg", "label": "Tło alertu (Alert Bg)", "labelEn": "Alert Background", "default": [30, 0, 15]},
    {"e": 15, "key": "alertFg", "label": "Tekst alertu (Alert Text)", "labelEn": "Alert Text", "default": [31, 56, 15]},
    {"e": 16, "key": "pctFg", "label": "Tekst procentowy (Percent Text)", "labelEn": "Percent Text", "default": [31, 49, 9]},
    {"e": 17, "key": "barFill", "label": "Wypełnienie paska (Bar Fill)", "labelEn": "Progress Bar Fill", "default": [2, 7, 4]},
    {"e": 18, "key": "indFg", "label": "Wskaźniki temperatur (Indicator)", "labelEn": "Temperature Indicators", "default": [31, 63, 31]},
    {"e": 19, "key": "coordFg", "label": "Współrzędne X/Y/Z (Coordinate)", "labelEn": "X/Y/Z Coordinates", "default": [31, 63, 31]},
]

DEFAULT_LCD_COLORS: dict[str, list[int]] = {
    str(el["e"]): list(el["default"]) for el in LCD_ELEMENTS
}

LCD_THEME_PRESETS: dict[str, dict[str, Any]] = {
    "default": {
        "name": "MRiscoC Default (Oryginalny)",
        "nameEn": "MRiscoC Default (Original)",
        "colors": copy.deepcopy(DEFAULT_LCD_COLORS),
    },
    "dark_cyan": {
        "name": "Dark Cyan (Nocny)",
        "nameEn": "Dark Cyan (Night)",
        "colors": {
            "2": [0, 2, 3], "3": [0, 52, 31], "4": [1, 10, 16], "5": [28, 61, 31],
            "6": [27, 56, 29], "7": [2, 26, 28], "8": [3, 20, 22], "9": [10, 63, 31],
            "10": [1, 14, 20], "11": [12, 62, 31], "12": [2, 12, 18], "13": [28, 60, 31],
            "14": [28, 6, 8], "15": [31, 63, 31], "16": [0, 58, 31], "17": [0, 42, 26],
            "18": [14, 63, 31], "19": [29, 61, 31],
        },
    },
    "deep_blue": {
        "name": "Deep Black & Blue",
        "colors": {
            "2": [0, 0, 2], "3": [6, 30, 31], "4": [1, 6, 14], "5": [31, 63, 31],
            "6": [26, 52, 30], "7": [3, 16, 28], "8": [3, 10, 18], "9": [14, 56, 31],
            "10": [0, 5, 12], "11": [22, 54, 31], "12": [2, 8, 16], "13": [30, 60, 31],
            "14": [24, 2, 6], "15": [31, 63, 31], "16": [12, 54, 31], "17": [4, 28, 31],
            "18": [20, 58, 31], "19": [30, 61, 31],
        },
    },
    "prusa_amber": {
        "name": "Amber / Orange Dark",
        "colors": {
            "2": [1, 2, 1], "3": [31, 36, 0], "4": [6, 12, 1], "5": [31, 63, 28],
            "6": [30, 58, 25], "7": [20, 22, 2], "8": [12, 20, 4], "9": [31, 44, 4],
            "10": [5, 10, 1], "11": [31, 48, 8], "12": [8, 14, 2], "13": [31, 58, 22],
            "14": [28, 4, 2], "15": [31, 63, 29], "16": [31, 46, 4], "17": [30, 32, 0],
            "18": [31, 48, 6], "19": [31, 60, 20],
        },
    },
    "emerald_matrix": {
        "name": "Emerald Matrix",
        "colors": {
            "2": [0, 2, 0], "3": [6, 58, 8], "4": [1, 14, 3], "5": [24, 63, 24],
            "6": [20, 60, 20], "7": [3, 30, 7], "8": [3, 24, 6], "9": [10, 63, 12],
            "10": [0, 10, 3], "11": [10, 63, 14], "12": [2, 16, 4], "13": [24, 63, 24],
            "14": [26, 6, 4], "15": [31, 63, 28], "16": [12, 63, 14], "17": [3, 44, 7],
            "18": [12, 63, 16], "19": [24, 63, 24],
        },
    },
    "crimson_dark": {
        "name": "Crimson Graphite",
        "colors": {
            "2": [2, 2, 3], "3": [31, 14, 10], "4": [10, 3, 5], "5": [31, 60, 28],
            "6": [29, 56, 28], "7": [20, 6, 9], "8": [12, 8, 10], "9": [31, 28, 14],
            "10": [7, 2, 4], "11": [31, 46, 20], "12": [8, 3, 5], "13": [31, 58, 28],
            "14": [31, 4, 4], "15": [31, 63, 31], "16": [31, 24, 12], "17": [26, 6, 8],
            "18": [31, 32, 14], "19": [31, 58, 28],
        },
    },
}


def sanitize_lcd_theme(raw_colors: Any) -> dict[str, list[int]]:
    """Normalizuje slownik kolorow C11 E2..E19 w zakresie DWIN R:0..31, G:0..63, B:0..31."""
    clean = copy.deepcopy(DEFAULT_LCD_COLORS)
    if not isinstance(raw_colors, dict):
        return clean
    for el in LCD_ELEMENTS:
        ekey = str(el["e"])
        val = raw_colors.get(ekey)
        if isinstance(val, (list, tuple)) and len(val) >= 3:
            try:
                r = max(0, min(31, int(round(float(val[0])))))
                g = max(0, min(63, int(round(float(val[1])))))
                b = max(0, min(31, int(round(float(val[2])))))
                clean[ekey] = [r, g, b]
            except (TypeError, ValueError):
                pass
    return clean


def build_c11_theme_gcode(colors: dict[str, list[int]], include_save: bool = False) -> str:
    """Generuje kompletny skrypt motywu kolorow MRiscoC (C10 + C11 E2..E19 + C11 E0)."""
    norm = sanitize_lcd_theme(colors)
    lines = [
        "C10 ; MRiscoC Color Theme wygenerowany przez OrcaSlicer MRiscoC Panel",
    ]
    for el in LCD_ELEMENTS:
        e = el["e"]
        r, g, b = norm[str(e)]
        lines.append(f"C11 E{e} R{r} G{g} B{b} ; {el['label']}")
    lines.append("C11 E0 ; Odswiez podglad kolorow na ekranie LCD")
    if include_save:
        lines.append("M500 ; Zapisz motyw w EEPROM")
    else:
        lines.append("; M500 ; Odkomentuj, aby zapisac motyw trwale w EEPROM")
    return "\n".join(lines) + "\n"

FILAMENT_PRESETS: dict[str, tuple[int, int, str]] = {
    p["id"]: (int(p["hotend"]), int(p["bed"]), f"{p['name']} ({p['hotend']}/{p['bed']}°C)")
    for p in DEFAULT_FILAMENT_PRESETS
}


def sanitize_presets(raw_list: Any) -> list[dict[str, Any]]:
    """Waliduje i normalizuje liste edytowalnych presetow filamentow."""
    if not isinstance(raw_list, list) or not raw_list:
        return copy.deepcopy(DEFAULT_FILAMENT_PRESETS)

    clean: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(raw_list[:16]):
        if not isinstance(item, dict):
            continue
        name = str(item.get("name", "")).strip()[:24] or f"Preset {idx + 1}"
        pid_raw = re.sub(r"[^a-z0-9_-]+", "_", str(item.get("id") or name).lower()).strip("_")
        pid = pid_raw or f"preset_{idx + 1}"
        if pid in seen_ids:
            pid = f"{pid}_{idx + 1}"
        seen_ids.add(pid)
        try:
            hotend = max(0, min(275, int(round(float(item.get("hotend", 0))))))
        except (TypeError, ValueError):
            hotend = 0
        try:
            bed = max(0, min(110, int(round(float(item.get("bed", 0))))))
        except (TypeError, ValueError):
            bed = 0
        style = str(item.get("style", "primary")).strip().lower()
        if style not in ("primary", "sec", "warn", "danger"):
            if hotend == 0 and bed == 0:
                style = "danger"
            elif hotend > 245:
                style = "warn"
            else:
                style = "primary"
        clean.append({
            "id": pid,
            "name": name,
            "hotend": hotend,
            "bed": bed,
            "style": style,
        })
    return clean if clean else copy.deepcopy(DEFAULT_FILAMENT_PRESETS)

_ACTIVE_HOST_LOCK = threading.Lock()
_ACTIVE_HOST = DEFAULT_HOST
_ACTIVE_FALLBACK_HOST = DEFAULT_FALLBACK_HOST


def normalize_host_url(raw: str) -> str:
    """Normalizuje adres bazowy HTTP mostka."""
    text = (raw or "").strip().rstrip("/")
    if not text:
        return ""
    if "://" not in text:
        text = "http://" + text
    parsed = urllib.parse.urlparse(text)
    if parsed.scheme not in ("http", "https"):
        return ""
    if not parsed.hostname or any(ch.isspace() for ch in parsed.netloc):
        return ""
    try:
        _ = parsed.port
    except ValueError:
        return ""
    return f"{parsed.scheme}://{parsed.netloc}".rstrip("/")


_ACTIVE_LANG = DEFAULT_LANG


def _normalize_lang(raw: Any) -> str:
    return "en" if str(raw or "").strip().lower() == "en" else "pl"


def _tr_str(lang: str, pl_text: str, en_text: str) -> str:
    return en_text if _normalize_lang(lang) == "en" else pl_text


def _set_shared_lang(lang: str) -> None:
    global _ACTIVE_LANG
    with _ACTIVE_HOST_LOCK:
        _ACTIVE_LANG = _normalize_lang(lang)


def _get_shared_lang() -> str:
    with _ACTIVE_HOST_LOCK:
        return _ACTIVE_LANG


def normalize_gcode_command(raw: str, lang: str = "pl") -> tuple[bool, str, str]:
    """Waliduje i normalizuje pojedyncza komende G/M/T/C."""
    cmd = (raw or "").strip()
    if not cmd:
        return False, "", _tr_str(lang, "Wpisz komendę G/M/T/C.", "Enter a G/M/T/C command.")
    if "\n" in cmd or "\r" in cmd:
        return False, "", _tr_str(lang, "Dozwolona jest jedna komenda na linię.", "Only one command per line is allowed.")
    if len(cmd) >= 127:
        return False, "", _tr_str(lang, "Komenda przekracza limit 126 znaków.", "Command exceeds the 126-character limit.")
    if not VALID_CMD_RE.match(cmd):
        return False, "", _tr_str(
            lang,
            "Komenda musi zaczynać się od G, M, T lub C i numeru (np. G28, M503, C108).",
            "Command must start with G, M, T, or C followed by a number (e.g. G28, M503, C108).",
        )
    # Ujednolic tylko prefiks komendy (np. c108 -> C108), zachowujac wielkosc liter argumentow
    first_space = cmd.find(" ")
    if first_space > 0:
        cmd = cmd[:first_space].upper() + cmd[first_space:]
    else:
        cmd = cmd.upper()
    return True, cmd, ""


def _set_shared_hosts(host: str, fallback: str) -> None:
    global _ACTIVE_HOST, _ACTIVE_FALLBACK_HOST
    with _ACTIVE_HOST_LOCK:
        if host:
            _ACTIVE_HOST = host
        _ACTIVE_FALLBACK_HOST = fallback


def _get_shared_hosts() -> tuple[str, str]:
    with _ACTIVE_HOST_LOCK:
        return _ACTIVE_HOST, _ACTIVE_FALLBACK_HOST


def _strip_echo_prefix(line: str) -> str:
    s = line.strip()
    if s.lower().startswith("echo:"):
        s = s[5:].strip()
    return s


def _extract_num_params(line_no_comment: str) -> dict[str, float]:
    """Wyciaga parametry typu <Litera><Liczba> (np. P40.00, Z-2.26)."""
    params: dict[str, float] = {}
    for match in re.finditer(r"\b([A-Z])([+-]?\d+(?:\.\d+)?)\b", line_no_comment):
        params[match.group(1)] = float(match.group(2))
    return params


def parse_m503_output(text: str) -> dict[str, Any]:
    """Parsuje pelny zrzut M503 z MRiscoC (C29, C100-104, C125, M851, C851, M306, M304, M420)."""
    res: dict[str, Any] = {
        "raw": text or "",
        "m420": {"enabled": False, "fadeHeight": 10.0, "activeSlot": 0, "slotsTotal": 7},
        "m401": {"hsMode": True},
        "c29": {"L": 26.0, "R": 204.0, "F": 26.0, "B": 204.0, "X": 5, "Y": 5, "T": 50.0, "V": 1},
        "c100": {"X": 0.0, "Y": 0.0, "Z": None},
        "c101": {"X": 248.0, "Y": 231.0, "Z": 250.0},
        "c102": {"X": 230.0, "Y": 230.0},
        "c104": {"T": 275.0},
        "c125": {"X": 240.0, "Y": 221.0, "Z": 20.0},
        "m851": {"X": -44.0, "Y": -6.0, "Z": -2.26},
        "c851": {"F": 0.0, "S": 480, "M": 0},
        "m306": {"E": 0, "P": 40.0, "C": 13.27, "R": 1.0633, "A": 0.0918, "F": 0.1008, "H": 0.0056},
        "m304": {"P": 105.60, "I": 20.00, "D": 371.70},
        "m92": {},
        "parsedLines": 0,
    }
    if not text:
        return res

    for raw_line in text.splitlines():
        line = _strip_echo_prefix(raw_line)
        if not line or line.startswith(";"):
            continue
        code_part = line.split(";", 1)[0].strip()
        if not code_part:
            continue

        m_slot = re.search(r"Active\s+Mesh\s+Slot\s+(\d+)", line, re.IGNORECASE)
        if m_slot:
            res["m420"]["activeSlot"] = int(m_slot.group(1))
            continue

        m_slots_total = re.search(r"EEPROM\s+can\s+hold\s+(\d+)\s+meshes", line, re.IGNORECASE)
        if m_slots_total:
            res["m420"]["slotsTotal"] = int(m_slots_total.group(1))
            continue

        tokens = code_part.split()
        cmd = tokens[0].upper()
        p = _extract_num_params(" ".join(tokens[1:]))

        if cmd == "M420":
            if "S" in p:
                res["m420"]["enabled"] = int(round(p["S"])) != 0
            if "Z" in p:
                res["m420"]["fadeHeight"] = p["Z"]
            res["parsedLines"] += 1
        elif cmd == "M401":
            if "S" in p:
                res["m401"]["hsMode"] = int(round(p["S"])) != 0
            res["parsedLines"] += 1
        elif cmd == "C29":
            for k in ("L", "R", "F", "B", "T"):
                if k in p:
                    res["c29"][k] = p[k]
            for k in ("X", "Y", "V"):
                if k in p:
                    res["c29"][k] = int(round(p[k]))
            res["parsedLines"] += 1
        elif cmd == "C100":
            for k in ("X", "Y", "Z"):
                if k in p:
                    res["c100"][k] = p[k]
            res["parsedLines"] += 1
        elif cmd == "C101":
            for k in ("X", "Y", "Z"):
                if k in p:
                    res["c101"][k] = p[k]
            res["parsedLines"] += 1
        elif cmd == "C102":
            for k in ("X", "Y"):
                if k in p:
                    res["c102"][k] = p[k]
            res["parsedLines"] += 1
        elif cmd == "C104" and "T" in p:
            res["c104"]["T"] = p["T"]
            res["parsedLines"] += 1
        elif cmd == "C125":
            for k in ("X", "Y", "Z"):
                if k in p:
                    res["c125"][k] = p[k]
            res["parsedLines"] += 1
        elif cmd == "M851":
            for k in ("X", "Y", "Z"):
                if k in p:
                    res["m851"][k] = p[k]
            res["parsedLines"] += 1
        elif cmd == "C851":
            if "F" in p:
                res["c851"]["F"] = p["F"]
            if "S" in p:
                res["c851"]["S"] = int(round(p["S"]))
            if "M" in p:
                res["c851"]["M"] = int(round(p["M"]))
            res["parsedLines"] += 1
        elif cmd == "M306":
            if "E" in p:
                res["m306"]["E"] = int(round(p["E"]))
            for k in ("P", "C", "R", "A", "F", "H"):
                if k in p:
                    res["m306"][k] = p[k]
            res["parsedLines"] += 1
        elif cmd == "M304":
            for k in ("P", "I", "D"):
                if k in p:
                    res["m304"][k] = p[k]
            res["parsedLines"] += 1
        elif cmd == "M92":
            for k in ("X", "Y", "Z", "E"):
                if k in p:
                    res["m92"][k] = p[k]
            res["parsedLines"] += 1

    return res


def parse_m420v_output(text: str) -> dict[str, Any]:
    """Parsuje raport topografii siatki M420 V (wiersze od maxY do minY, aktywny punkt [z], puste '.')."""
    out: dict[str, Any] = {
        "valid": False,
        "rows": 0,
        "cols": 0,
        "matrixRows": [],
        "rowIndices": [],
        "activeCell": None,
        "bounds": {"xMin": 26.0, "xMax": 204.0, "yMin": 26.0, "yMax": 204.0},
        "slot": None,
        "levelingEnabled": None,
        "fadeHeight": None,
        "minZ": None,
        "maxZ": None,
        "meanZ": None,
        "rangeZ": None,
        "probedCount": 0,
        "totalCount": 0,
        "raw": text or "",
    }
    if not text:
        return out

    row_map: list[tuple[int, list[float | None]]] = []
    coord_pairs: list[tuple[float, float]] = []

    for raw_line in text.splitlines():
        line = raw_line.rstrip("\r")
        stripped = line.strip()

        m_row = re.match(r"^\s*(\d+)\s*\|\s*(.+)$", line)
        if not m_row:
            m_bi = re.match(r"^\s*(\d+)\s+((?:(?:\[?[+-]?\d+\.\d+\]?|\.)\s*)+)$", line)
            if m_bi and len(m_bi.group(2).split()) >= 2:
                m_row = m_bi
        if m_row:
            r_idx = int(m_row.group(1))
            cells_raw = m_row.group(2).split()
            row_vals: list[float | None] = []
            for c_idx, tok in enumerate(cells_raw):
                if tok == ".":
                    row_vals.append(None)
                    continue
                is_active = tok.startswith("[") and tok.endswith("]")
                clean_tok = tok.strip("[]")
                try:
                    val = float(clean_tok)
                    row_vals.append(val)
                    if is_active:
                        out["activeCell"] = {"row": r_idx, "col": c_idx, "val": val}
                except ValueError:
                    row_vals.append(None)
            row_map.append((r_idx, row_vals))
            continue

        # Wyciagnij wspolrzedne rogow np. ( 26,204) (204,204)
        for m_c in re.finditer(r"\(\s*([+-]?\d+(?:\.\d+)?)\s*,\s*([+-]?\d+(?:\.\d+)?)\s*\)", line):
            coord_pairs.append((float(m_c.group(1)), float(m_c.group(2))))

        if re.search(r"Mesh\s+is\s+valid", stripped, re.IGNORECASE):
            out["valid"] = True
        elif re.search(r"Mesh\s+is\s+invalid", stripped, re.IGNORECASE):
            out["valid"] = False

        m_slot = re.search(r"Storage\s+slot:\s*(\d+)", stripped, re.IGNORECASE)
        if m_slot:
            out["slot"] = int(m_slot.group(1))

        m_lvl = re.search(r"Bed\s+Leveling\s+(ON|OFF)", stripped, re.IGNORECASE)
        if m_lvl:
            out["levelingEnabled"] = m_lvl.group(1).upper() == "ON"

        m_fade = re.search(r"Fade\s+Height\s+([+-]?\d+(?:\.\d+)?)", stripped, re.IGNORECASE)
        if m_fade:
            out["fadeHeight"] = float(m_fade.group(1))

    if coord_pairs:
        xs = [pt[0] for pt in coord_pairs]
        ys = [pt[1] for pt in coord_pairs]
        out["bounds"] = {
            "xMin": min(xs),
            "xMax": max(xs),
            "yMin": min(ys),
            "yMax": max(ys),
        }

    if row_map:
        # Sortuj wiersze malejaco (od tylu stolu maxY do przodu minY, tak jak M420 V)
        row_map.sort(key=lambda pair: pair[0], reverse=True)
        out["rowIndices"] = [pair[0] for pair in row_map]
        out["matrixRows"] = [pair[1] for pair in row_map]
        out["rows"] = len(row_map)
        out["cols"] = max(len(pair[1]) for pair in row_map)

        # Ujednolic activeCell na indeks wizualny w matrixRows (rowDisplayIdx)
        if out["activeCell"] is not None:
            orig_r = out["activeCell"]["row"]
            for disp_r, orig_idx in enumerate(out["rowIndices"]):
                if orig_idx == orig_r:
                    out["activeCell"]["displayRow"] = disp_r
                    break

        vals = [v for _, rvals in row_map for v in rvals if v is not None]
        out["totalCount"] = sum(len(rvals) for _, rvals in row_map)
        out["probedCount"] = len(vals)
        if vals:
            out["minZ"] = min(vals)
            out["maxZ"] = max(vals)
            out["meanZ"] = sum(vals) / len(vals)
            out["rangeZ"] = out["maxZ"] - out["minZ"]
            if not out["valid"] and len(vals) == out["totalCount"]:
                out["valid"] = True

    return out


def parse_m48_output(text: str, lang: str = "pl") -> dict[str, Any]:
    """Parsuje wynik testu powtarzalnosci sondy M48 (probki + Mean/Min/Max/Range/Sigma)."""
    samples: list[dict[str, Any]] = []
    mean_v: float | None = None
    min_v: float | None = None
    max_v: float | None = None
    range_v: float | None = None
    sigma_v: float | None = None

    for raw_line in (text or "").splitlines():
        line = _strip_echo_prefix(raw_line)
        m_s = re.match(r"^(\d+)\s+of\s+(\d+)\s*:\s*z:\s*([+-]?\d+(?:\.\d+)?)", line, re.IGNORECASE)
        if m_s:
            samples.append({"index": int(m_s.group(1)), "total": int(m_s.group(2)), "z": float(m_s.group(3))})

        m_mean = re.search(r"\bMean:\s*([+-]?\d+(?:\.\d+)?)", line, re.IGNORECASE)
        if m_mean:
            mean_v = float(m_mean.group(1))
        m_min = re.search(r"\bMin:\s*([+-]?\d+(?:\.\d+)?)", line, re.IGNORECASE)
        if m_min:
            min_v = float(m_min.group(1))
        m_max = re.search(r"\bMax:\s*([+-]?\d+(?:\.\d+)?)", line, re.IGNORECASE)
        if m_max:
            max_v = float(m_max.group(1))
        m_rng = re.search(r"\bRange:\s*([+-]?\d+(?:\.\d+)?)", line, re.IGNORECASE)
        if m_rng:
            range_v = float(m_rng.group(1))
        m_sig = re.search(r"(?:Standard\s+Deviation|Sigma)\s*:\s*([+-]?\d+(?:\.\d+)?)", line, re.IGNORECASE)
        if m_sig:
            sigma_v = float(m_sig.group(1))

    z_vals = [s["z"] for s in samples]
    if z_vals:
        if mean_v is None:
            mean_v = sum(z_vals) / len(z_vals)
        if min_v is None:
            min_v = min(z_vals)
        if max_v is None:
            max_v = max(z_vals)
        if range_v is None:
            range_v = max_v - min_v
        if sigma_v is None and len(z_vals) > 1:
            avg = mean_v
            sigma_v = math.sqrt(sum((v - avg) ** 2 for v in z_vals) / len(z_vals))
    elif min_v is not None and max_v is not None and range_v is None:
        range_v = max_v - min_v

    rating = "unknown"
    rating_label = _tr_str(lang, "Brak danych", "No data")
    if sigma_v is not None:
        if sigma_v <= 0.005:
            rating = "ok"
            rating_label = _tr_str(lang, "Doskonała (<= 0.005 mm)", "Excellent (<= 0.005 mm)")
        elif sigma_v <= 0.015:
            rating = "ok"
            rating_label = _tr_str(lang, "Bardzo dobra (<= 0.015 mm)", "Very good (<= 0.015 mm)")
        elif sigma_v <= 0.030:
            rating = "warn"
            rating_label = _tr_str(lang, "Przeciętna (<= 0.030 mm)", "Fair (<= 0.030 mm)")
        else:
            rating = "err"
            rating_label = _tr_str(lang, "Niestabilna (> 0.030 mm)", "Unstable (> 0.030 mm)")

    return {
        "ok": (sigma_v is not None or bool(samples)),
        "samples": samples,
        "sampleCount": len(samples),
        "mean": mean_v,
        "min": min_v,
        "max": max_v,
        "range": range_v,
        "sigma": sigma_v,
        "rating": rating,
        "ratingLabel": rating_label,
        "raw": text or "",
    }


def parse_g35_output(text: str) -> dict[str, Any]:
    """Parsuje opcjonalna odpowiedz G35 (lub wykrywa brak komendy na korzysc LCD C35)."""
    low = (text or "").lower()
    if "unknown command" in low:
        return {"supported": False, "corners": {}, "turns": [], "raw": text or ""}

    corners: dict[str, float] = {}
    turns: list[str] = []
    corner_patterns = {
        "FL": r"(?:front[-_\s]*left|fl)\s*[:=]\s*([+-]?\d+(?:\.\d+)?)",
        "FR": r"(?:front[-_\s]*right|fr)\s*[:=]\s*([+-]?\d+(?:\.\d+)?)",
        "BL": r"(?:back[-_\s]*left|rear[-_\s]*left|bl)\s*[:=]\s*([+-]?\d+(?:\.\d+)?)",
        "BR": r"(?:back[-_\s]*right|rear[-_\s]*right|br)\s*[:=]\s*([+-]?\d+(?:\.\d+)?)",
    }
    for raw_line in (text or "").splitlines():
        line = _strip_echo_prefix(raw_line)
        for key, pat in corner_patterns.items():
            m = re.search(pat, line, re.IGNORECASE)
            if m:
                corners[key] = float(m.group(1))
        if re.search(r"\bTurn\b", line, re.IGNORECASE):
            turns.append(line)

    return {"supported": True, "corners": corners, "turns": turns, "raw": text or ""}


def parse_g30_z(text: str) -> dict[str, float] | None:
    """Parsuje odpowiedz pojedynczego sondowania G30 (Bed X: .. Y: .. Z: ..)."""
    for raw_line in reversed((text or "").splitlines()):
        m = re.search(
            r"Bed\s+X:\s*([+-]?\d+(?:\.\d+)?)\s+Y:\s*([+-]?\d+(?:\.\d+)?)\s+Z:\s*([+-]?\d+(?:\.\d+)?)",
            raw_line,
            re.IGNORECASE,
        )
        if m:
            return {"x": float(m.group(1)), "y": float(m.group(2)), "z": float(m.group(3))}
    return None


def compute_tramming_analysis(corners: dict[str, float], screw_pitch_mm: float = 0.70, lang: str = "pl") -> dict[str, Any]:
    """Oblicza odchylki naroznikow stolu i zalecane obroty pokretel M4 (CW=w dol, CCW=w gore)."""
    vals = [float(v) for v in corners.values() if isinstance(v, (int, float))]
    if not vals:
        return {"ok": False, "corners": {}, "advice": {}, "range": 0.0, "mean": 0.0}

    mean_z = sum(vals) / len(vals)
    min_z = min(vals)
    max_z = max(vals)
    rng = max_z - min_z
    advice: dict[str, dict[str, Any]] = {}
    for key, val in corners.items():
        delta = val - mean_z  # >0 oznacza za wysoko (trzeba opuscic = CW)
        turns = abs(delta) / screw_pitch_mm
        minutes = int(round(turns * 60.0))
        if abs(delta) <= 0.02:
            action = _tr_str(lang, "OK (w normie)", "OK (within tolerance)")
            direction = "ok"
        elif delta > 0:
            action = _tr_str(lang, f"CW ↻ (opuść o {minutes} min / {turns:.2f} obr.)", f"CW ↻ (lower by {minutes} min / {turns:.2f} turns)")
            direction = "cw"
        else:
            action = _tr_str(lang, f"CCW ↺ (podnieś o {minutes} min / {turns:.2f} obr.)", f"CCW ↺ (raise by {minutes} min / {turns:.2f} turns)")
            direction = "ccw"
        advice[key] = {
            "z": round(val, 4),
            "delta": round(delta, 4),
            "minutes": minutes,
            "turns": round(turns, 2),
            "direction": direction,
            "text": action,
        }
    return {
        "ok": True,
        "corners": corners,
        "advice": advice,
        "mean": round(mean_z, 4),
        "min": round(min_z, 4),
        "max": round(max_z, 4),
        "range": round(rng, 4),
    }


def parse_thermal_stream(text: str, heater: str = "bed", target_default: float = 0.0, lang: str = "pl") -> dict[str, Any]:
    """Parsuje na zywo strumien temperatur/mocy/cykli podczas M303 lub M306 T."""
    points: list[dict[str, Any]] = []
    cycles_done = 0
    bias_seen = 0
    phase = _tr_str(lang, "Oczekiwanie na dane...", "Waiting for data...")
    last_min: float | None = None
    last_max: float | None = None

    for raw_line in (text or "").splitlines():
        line = _strip_echo_prefix(raw_line)
        low = line.lower()

        if "cooling to ambient" in low:
            phase = _tr_str(lang, "Chłodzenie do temp. otoczenia", "Cooling to ambient temperature")
        elif "heating" in low or "mpc autotune start" in low:
            phase = _tr_str(lang, "Nagrzewanie / pomiar krzywej MPC", "Heating / measuring MPC curve")
        elif "pid autotune start" in low:
            phase = _tr_str(lang, "Start nagrzewania PID stołu", "Starting Bed PID heating")
        elif "measuring" in low or "tuning" in low:
            phase = _tr_str(lang, "Pomiar parametrów termicznych", "Measuring thermal parameters")
        elif "finished" in low:
            phase = _tr_str(lang, "Kalibracja zakończona", "Calibration finished")

        m_b = re.search(r"\bmin:\s*([+-]?\d+(?:\.\d+)?)\s+max:\s*([+-]?\d+(?:\.\d+)?)", line, re.IGNORECASE)
        if m_b:
            last_min = float(m_b.group(1))
            last_max = float(m_b.group(2))
        if "bias:" in low:
            bias_seen += 1
        if re.search(r"\bKp:\s*[+-]?\d+", line):
            cycles_done += 1
            phase = _tr_str(lang, f"Zakończono cykl pomiarowy #{cycles_done}", f"Completed measurement cycle #{cycles_done}")

        # Wyciagnij linie temperatur Marlina: T:26.0 /0.0 B:57.8 /0.0 @:0 B@:127
        if heater == "bed":
            m_temp = re.search(r"\bB:\s*([+-]?\d+(?:\.\d+)?)(?:\s*/\s*([+-]?\d+(?:\.\d+)?))?", line)
            m_pwm = re.search(r"\bB@:\s*(\d+)", line)
        else:
            m_temp = re.search(r"\bT:\s*([+-]?\d+(?:\.\d+)?)(?:\s*/\s*([+-]?\d+(?:\.\d+)?))?", line)
            m_pwm = re.search(r"(?<![A-Za-z])@:\s*(\d+)", line)

        if m_temp:
            val = float(m_temp.group(1))
            tgt = float(m_temp.group(2)) if m_temp.group(2) is not None else float(target_default)
            if tgt <= 0 and target_default > 0:
                tgt = float(target_default)
            pwm_raw = int(m_pwm.group(1)) if m_pwm else 0
            pwm_pct = round(min(100.0, max(0.0, pwm_raw * 100.0 / 127.0)), 1)
            points.append({
                "idx": len(points),
                "temp": val,
                "target": tgt,
                "pwm": pwm_pct,
                "cycleMark": False,
            })
        elif re.search(r"\bKp:\s*[+-]?\d+", line) and points:
            points[-1]["cycleMark"] = True

    if cycles_done == 0 and bias_seen > 0:
        cycles_done = bias_seen

    return {
        "phase": phase,
        "cyclesDone": cycles_done,
        "points": points[-300:],
        "lastTemp": points[-1]["temp"] if points else None,
        "lastPwm": points[-1]["pwm"] if points else None,
        "oscMin": last_min,
        "oscMax": last_max,
    }


def parse_m306_result(text: str) -> dict[str, Any]:
    """Parsuje wynik autotune MPC (M306 T) lub ostatnia linie M306."""
    parsed: dict[str, float] = {}
    for raw_line in (text or "").splitlines():
        line = _strip_echo_prefix(raw_line)
        if re.search(r"\bM306\b", line):
            params = _extract_num_params(line.split(";", 1)[0])
            for k in ("P", "C", "R", "A", "F", "H"):
                if k in params:
                    parsed[k] = params[k]

        # Obsluga ewentualnego formatu #define / label
        m_p = re.search(r"(?:MPC_HEATER_POWER|P(?:ower)?)\s*[:=]\s*([+-]?\d+(?:\.\d+)?)", line, re.IGNORECASE)
        if m_p and "P" not in parsed:
            parsed["P"] = float(m_p.group(1))

    return {"ok": bool(parsed), "params": parsed, "raw": text or ""}


def parse_m303_result(text: str) -> dict[str, Any]:
    """Parsuje wynik PID Autotune (M303 E-1 S.. C.. -> Kp, Ki, Kd)."""
    kp: float | None = None
    ki: float | None = None
    kd: float | None = None

    for raw_line in (text or "").splitlines():
        line = _strip_echo_prefix(raw_line)
        m_all = re.search(
            r"Kp:\s*([+-]?\d+(?:\.\d+)?)\s+Ki:\s*([+-]?\d+(?:\.\d+)?)\s+Kd:\s*([+-]?\d+(?:\.\d+)?)",
            line,
            re.IGNORECASE,
        )
        if m_all:
            kp, ki, kd = float(m_all.group(1)), float(m_all.group(2)), float(m_all.group(3))
            continue

        m_kp = re.search(r"#define\s+DEFAULT_(?:bed)?Kp\s+([+-]?\d+(?:\.\d+)?)", line, re.IGNORECASE)
        if m_kp:
            kp = float(m_kp.group(1))
        m_ki = re.search(r"#define\s+DEFAULT_(?:bed)?Ki\s+([+-]?\d+(?:\.\d+)?)", line, re.IGNORECASE)
        if m_ki:
            ki = float(m_ki.group(1))
        m_kd = re.search(r"#define\s+DEFAULT_(?:bed)?Kd\s+([+-]?\d+(?:\.\d+)?)", line, re.IGNORECASE)
        if m_kd:
            kd = float(m_kd.group(1))

    return {
        "ok": (kp is not None and ki is not None and kd is not None),
        "P": kp,
        "I": ki,
        "D": kd,
        "raw": text or "",
    }


def build_c10_backup_gcode(m503_text: str) -> str:
    """Buduje skrypt konfiguracyjny .gco z obowiazkowym naglowkiem 'C10 ' z zrzutu M503."""
    lines = ["C10 ; Backup konfiguracji MRiscoC (wygenerowano przez OrcaSlicer MRiscoC Panel)"]
    keep_cmds = {
        "G21", "M104", "M149", "M92", "M203", "M201", "M204", "M205",
        "M420", "M401", "M145", "M304", "M255", "M256", "M413", "M207",
        "M208", "M210", "M851", "M86", "M603", "M412", "M306",
        "C100", "C101", "C102", "C29", "C104", "C125", "C412", "C562", "C851",
    }
    for raw_line in (m503_text or "").splitlines():
        clean = _strip_echo_prefix(raw_line)
        if not clean or clean.startswith(";"):
            continue
        code_part = clean.split(";", 1)[0].strip()
        if not code_part:
            continue
        head = code_part.split()[0].upper()
        if head in keep_cmds:
            lines.append(code_part)
    lines.append("; Odkomentuj M500 ponizej tylko jesli chcesz trwale zapisac do EEPROM:")
    lines.append("; M500")
    return "\n".join(lines) + "\n"


def _fmt_gcode_num(val: float) -> str:
    txt = f"{val:.2f}".rstrip("0").rstrip(".")
    return "0" if txt in ("-0", "") else txt


def _parse_req_finite(raw: dict[str, Any], key: str, label: str, lo: float, hi: float, lang: str = "pl") -> tuple[bool, float, str]:
    val = raw.get(key)
    if val is None or str(val).strip() == "":
        return False, 0.0, _tr_str(lang, f"Pole {label} jest wymagane.", f"Field {label} is required.")
    try:
        num = float(val)
    except (TypeError, ValueError):
        return False, 0.0, _tr_str(lang, f"Pole {label} musi być liczbą.", f"Field {label} must be a number.")
    if not math.isfinite(num) or num < lo or num > hi:
        return False, 0.0, _tr_str(lang, f"Pole {label} musi mieścić się w zakresie {lo:g}..{hi:g} mm.", f"Field {label} must be within {lo:g}..{hi:g} mm.")
    return True, round(num, 2), ""


def validate_kinematics_config(raw: dict[str, Any], require_park: bool = True, lang: str = "pl") -> tuple[bool, dict[str, Any], str]:
    """Waliduje relacje kinematyczne C100-C102 oraz punkt parkowania C125."""
    if not isinstance(raw, dict):
        return False, {}, _tr_str(lang, "Brak danych konfiguracji kinematyki.", "Missing kinematics configuration data.")

    ok, x_min, err = _parse_req_finite(raw, "c100X", "C100 Min X", -50.0, 100.0, lang=lang)
    if not ok:
        return False, {}, err
    ok, y_min, err = _parse_req_finite(raw, "c100Y", "C100 Min Y", -50.0, 100.0, lang=lang)
    if not ok:
        return False, {}, err

    raw_z_min = raw.get("c100Z")
    z_min: float | None = None
    if raw_z_min is not None and str(raw_z_min).strip() != "":
        ok, z_min, err = _parse_req_finite(raw, "c100Z", "C100 Min Z", -50.0, 100.0, lang=lang)
        if not ok:
            return False, {}, err

    ok, x_max, err = _parse_req_finite(raw, "c101X", "C101 Max X", 50.0, 400.0, lang=lang)
    if not ok:
        return False, {}, err
    ok, y_max, err = _parse_req_finite(raw, "c101Y", "C101 Max Y", 50.0, 400.0, lang=lang)
    if not ok:
        return False, {}, err
    ok, z_max, err = _parse_req_finite(raw, "c101Z", "C101 Max Z", 50.0, 400.0, lang=lang)
    if not ok:
        return False, {}, err

    ok, bed_x, err = _parse_req_finite(raw, "c102X", _tr_str(lang, "C102 Stół X", "C102 Bed X"), 50.0, 400.0, lang=lang)
    if not ok:
        return False, {}, err
    ok, bed_y, err = _parse_req_finite(raw, "c102Y", _tr_str(lang, "C102 Stół Y", "C102 Bed Y"), 50.0, 400.0, lang=lang)
    if not ok:
        return False, {}, err

    if not (x_min < bed_x <= x_max):
        return False, {}, _tr_str(
            lang,
            f"Wymagane: C100 Min X ({_fmt_gcode_num(x_min)}) < Stół X C102 ({_fmt_gcode_num(bed_x)}) ≤ C101 Max X ({_fmt_gcode_num(x_max)}).",
            f"Required: C100 Min X ({_fmt_gcode_num(x_min)}) < Bed X C102 ({_fmt_gcode_num(bed_x)}) ≤ C101 Max X ({_fmt_gcode_num(x_max)}).",
        )
    if not (y_min < bed_y <= y_max):
        return False, {}, _tr_str(
            lang,
            f"Wymagane: C100 Min Y ({_fmt_gcode_num(y_min)}) < Stół Y C102 ({_fmt_gcode_num(bed_y)}) ≤ C101 Max Y ({_fmt_gcode_num(y_max)}).",
            f"Required: C100 Min Y ({_fmt_gcode_num(y_min)}) < Bed Y C102 ({_fmt_gcode_num(bed_y)}) ≤ C101 Max Y ({_fmt_gcode_num(y_max)}).",
        )
    if z_min is not None and z_min >= z_max:
        return False, {}, _tr_str(
            lang,
            f"Wymagane: C100 Min Z ({_fmt_gcode_num(z_min)}) < C101 Max Z ({_fmt_gcode_num(z_max)}).",
            f"Required: C100 Min Z ({_fmt_gcode_num(z_min)}) < C101 Max Z ({_fmt_gcode_num(z_max)}).",
        )

    c100_cmd = f"C100 X{_fmt_gcode_num(x_min)} Y{_fmt_gcode_num(y_min)}"
    if z_min is not None:
        c100_cmd += f" Z{_fmt_gcode_num(z_min)}"
    c101_cmd = f"C101 X{_fmt_gcode_num(x_max)} Y{_fmt_gcode_num(y_max)} Z{_fmt_gcode_num(z_max)}"
    c102_cmd = f"C102 X{_fmt_gcode_num(bed_x)} Y{_fmt_gcode_num(bed_y)}"

    clean: dict[str, Any] = {
        "c100X": x_min,
        "c100Y": y_min,
        "c100Z": z_min,
        "c101X": x_max,
        "c101Y": y_max,
        "c101Z": z_max,
        "c102X": bed_x,
        "c102Y": bed_y,
        "c100Cmd": c100_cmd,
        "c101Cmd": c101_cmd,
        "c102Cmd": c102_cmd,
    }

    has_park = require_park or any(k in raw for k in ("c125X", "c125Y", "c125Z"))
    if has_park:
        ok, park_x, err = _parse_req_finite(raw, "c125X", "C125 Park X", -50.0, 400.0, lang=lang)
        if not ok:
            return False, {}, err
        ok, park_y, err = _parse_req_finite(raw, "c125Y", "C125 Park Y", -50.0, 400.0, lang=lang)
        if not ok:
            return False, {}, err
        ok, park_z, err = _parse_req_finite(raw, "c125Z", "C125 Park Z", -50.0, 400.0, lang=lang)
        if not ok:
            return False, {}, err

        z_floor = z_min if z_min is not None else 0.0
        if not (x_min <= park_x <= x_max):
            return False, {}, _tr_str(
                lang,
                f"C125 Park X ({_fmt_gcode_num(park_x)}) musi mieścić się w C100..C101 X ({_fmt_gcode_num(x_min)}..{_fmt_gcode_num(x_max)}).",
                f"C125 Park X ({_fmt_gcode_num(park_x)}) must be within C100..C101 X ({_fmt_gcode_num(x_min)}..{_fmt_gcode_num(x_max)}).",
            )
        if not (y_min <= park_y <= y_max):
            return False, {}, _tr_str(
                lang,
                f"C125 Park Y ({_fmt_gcode_num(park_y)}) musi mieścić się w C100..C101 Y ({_fmt_gcode_num(y_min)}..{_fmt_gcode_num(y_max)}).",
                f"C125 Park Y ({_fmt_gcode_num(park_y)}) must be within C100..C101 Y ({_fmt_gcode_num(y_min)}..{_fmt_gcode_num(y_max)}).",
            )
        if not (z_floor <= park_z <= z_max):
            return False, {}, _tr_str(
                lang,
                f"C125 Park Z ({_fmt_gcode_num(park_z)}) musi mieścić się w {_fmt_gcode_num(z_floor)}..{_fmt_gcode_num(z_max)}.",
                f"C125 Park Z ({_fmt_gcode_num(park_z)}) must be within {_fmt_gcode_num(z_floor)}..{_fmt_gcode_num(z_max)}.",
            )

        clean["c125X"] = park_x
        clean["c125Y"] = park_y
        clean["c125Z"] = park_z
        clean["c125Cmd"] = f"C125 X{_fmt_gcode_num(park_x)} Y{_fmt_gcode_num(park_y)} Z{_fmt_gcode_num(park_z)}"

    return True, clean, ""


def validate_c104_temp(raw_temp: Any, allow_above_ptfe: bool = False, lang: str = "pl") -> tuple[bool, int, str]:
    """Waliduje limit maksymalnej temperatury hotendu (C104 U1 T_) z ochrona PTFE <= 260 C."""
    if raw_temp is None or str(raw_temp).strip() == "":
        return False, 0, _tr_str(lang, "Podaj maksymalną temperaturę hotendu (200..320°C).", "Enter maximum hotend temperature (200..320°C).")
    try:
        temp_f = float(raw_temp)
    except (TypeError, ValueError):
        return False, 0, _tr_str(lang, "Temperatura C104 musi być liczbą całkowitą.", "C104 temperature must be an integer.")
    if not math.isfinite(temp_f):
        return False, 0, _tr_str(lang, "Nieprawidłowa wartość temperatury C104.", "Invalid C104 temperature value.")
    temp = int(round(temp_f))
    if temp < 200 or temp > 320:
        return False, temp, _tr_str(lang, "Temperatura C104 musi mieścić się w zakresie 200..320°C.", "C104 temperature must be within 200..320°C.")
    if temp > 260 and not allow_above_ptfe:
        return False, temp, _tr_str(
            lang,
            f"Limit {temp}°C przekracza bezpieczne 260°C dla łącznika PTFE — zaznacz potwierdzenie posiadania hotendu all-metal.",
            f"Limit {temp}°C exceeds the safe 260°C for a PTFE heatbreak — check the all-metal hotend confirmation.",
        )
    return True, temp, ""


MAX_MRISCOC_THUMB_B64_BYTES = 25000  # MRiscoC hasPreview() limit tsize <= 0x61A8 znaków Base64
MAX_MRISCOC_THUMB_BYTES = 18750      # Maks. surowy JPEG mieszczący się w 25000 znakach Base64
PIPELINE_CONFIG_FILENAME = ".mrisoc_ender_bridge_pipeline.json"
PIPELINE_CONFIG_PATH = os.path.realpath(
    os.path.join(os.path.expanduser("~"), PIPELINE_CONFIG_FILENAME)
)

DEFAULT_PIPELINE_CONFIG: dict[str, Any] = {
    "enabled": True,
    "mesh_mode": "none",  # "none" | "ubl_load" | "aml_c29a" | "adaptive_c29"
    "ubl_slot": 0,
    "c29_margin": 5.0,
    "c29_grid_x": 5,
    "c29_grid_y": 5,
    "c29_min_probe_x": 26.0,
    "c29_max_probe_x": 204.0,
    "c29_min_probe_y": 26.0,
    "c29_max_probe_y": 204.0,
    "format_thumbnails": True,
    "inject_metadata": True,
    "auto_dismiss_mesh_viewer": True,
    "auto_save_mesh": False,
    "auto_save_mesh_slot": 6,
    "replace_existing_load": False,
    "last_report": None,
}
_SHARED_PIPELINE_CONFIG: dict[str, Any] | None = None
_SHARED_PIPELINE_LOCK = threading.Lock()
_DIRECT_HTTP_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _default_save_dirs() -> dict[str, str]:
    dirs: dict[str, str] = {}
    for key, sub in (("downloads", "Downloads"), ("desktop", "Desktop"), ("documents", "Documents")):
        p = os.path.realpath(os.path.expanduser(f"~/{sub}"))
        dirs[key] = p
    return dirs


def _default_rw_paths() -> list[str]:
    paths: list[str] = [
        PIPELINE_CONFIG_PATH,
        "/tmp/*",
        "/private/tmp/*",
        "/private/var/folders/*",
    ]
    for p in _default_save_dirs().values():
        if p and os.path.isdir(p):
            paths.append(f"{p}/*")
    dedup: list[str] = []
    for p in paths:
        if p not in dedup:
            dedup.append(p)
    return dedup


def sanitize_pipeline_config(raw: Any) -> dict[str, Any]:
    cfg = copy.deepcopy(DEFAULT_PIPELINE_CONFIG)
    if not isinstance(raw, dict):
        return cfg

    cfg["enabled"] = bool(raw.get("enabled", cfg["enabled"]))
    mode = str(raw.get("mesh_mode", cfg["mesh_mode"])).strip()
    if mode in ("none", "ubl_load", "aml_c29a", "adaptive_c29"):
        cfg["mesh_mode"] = mode

    try:
        slot = int(raw.get("ubl_slot", cfg["ubl_slot"]))
    except (TypeError, ValueError):
        slot = 0
    cfg["ubl_slot"] = max(0, min(6, slot))

    def _fval(key: str, default: float, lo: float, hi: float) -> float:
        try:
            v = float(raw.get(key, default))
            if not math.isfinite(v):
                return default
            return round(max(lo, min(hi, v)), 2)
        except (TypeError, ValueError):
            return default

    def _ival(key: str, default: int, lo: int, hi: int) -> int:
        try:
            return max(lo, min(hi, int(raw.get(key, default))))
        except (TypeError, ValueError):
            return default

    cfg["c29_margin"] = _fval("c29_margin", 5.0, 0.0, 40.0)
    cfg["c29_grid_x"] = _ival("c29_grid_x", 5, 3, 9)
    cfg["c29_grid_y"] = _ival("c29_grid_y", 5, 3, 9)
    cfg["c29_min_probe_x"] = _fval("c29_min_probe_x", 26.0, 0.0, 220.0)
    cfg["c29_max_probe_x"] = _fval("c29_max_probe_x", 204.0, 20.0, 250.0)
    cfg["c29_min_probe_y"] = _fval("c29_min_probe_y", 26.0, 0.0, 220.0)
    cfg["c29_max_probe_y"] = _fval("c29_max_probe_y", 204.0, 20.0, 250.0)
    if cfg["c29_min_probe_x"] >= cfg["c29_max_probe_x"] - 10.0:
        cfg["c29_min_probe_x"] = 26.0
        cfg["c29_max_probe_x"] = 204.0
    if cfg["c29_min_probe_y"] >= cfg["c29_max_probe_y"] - 10.0:
        cfg["c29_min_probe_y"] = 26.0
        cfg["c29_max_probe_y"] = 204.0
    cfg["format_thumbnails"] = bool(raw.get("format_thumbnails", cfg["format_thumbnails"]))
    cfg["inject_metadata"] = bool(raw.get("inject_metadata", cfg["inject_metadata"]))
    cfg["auto_dismiss_mesh_viewer"] = bool(raw.get("auto_dismiss_mesh_viewer", cfg["auto_dismiss_mesh_viewer"]))
    cfg["auto_save_mesh"] = bool(raw.get("auto_save_mesh", cfg["auto_save_mesh"]))
    cfg["auto_save_mesh_slot"] = _ival("auto_save_mesh_slot", 6, 0, 6)
    cfg["replace_existing_load"] = bool(raw.get("replace_existing_load", cfg["replace_existing_load"]))
    last_rep = raw.get("last_report")
    cfg["last_report"] = copy.deepcopy(last_rep) if isinstance(last_rep, dict) else None
    return cfg


def _resolve_cli_python() -> str:
    exe = sys.executable or ""
    if "python" in os.path.basename(exe).lower():
        return exe
    orca_py = "/Applications/OrcaSlicer.app/Contents/Resources/python/bin/python3"
    if os.path.isfile(orca_py):
        return orca_py
    return "python3"


def _get_shared_pipeline_config(config_path: str = PIPELINE_CONFIG_PATH) -> dict[str, Any]:
    global _SHARED_PIPELINE_CONFIG
    with _SHARED_PIPELINE_LOCK:
        if _SHARED_PIPELINE_CONFIG is None:
            loaded: dict[str, Any] | None = None
            try:
                if os.path.isfile(config_path):
                    with open(config_path, "r", encoding="utf-8") as fh:
                        parsed = json.load(fh)
                    if isinstance(parsed, dict):
                        loaded = sanitize_pipeline_config(parsed)
            except Exception:
                loaded = None
            _SHARED_PIPELINE_CONFIG = loaded if loaded is not None else sanitize_pipeline_config({})
        return copy.deepcopy(_SHARED_PIPELINE_CONFIG)


def _set_shared_pipeline_config(raw: Any, config_path: str = PIPELINE_CONFIG_PATH, persist: bool = True) -> dict[str, Any]:
    global _SHARED_PIPELINE_CONFIG
    clean = sanitize_pipeline_config(raw)
    with _SHARED_PIPELINE_LOCK:
        _SHARED_PIPELINE_CONFIG = copy.deepcopy(clean)
        if persist:
            try:
                with open(config_path, "w", encoding="utf-8") as fh:
                    json.dump(clean, fh, indent=2, ensure_ascii=False)
            except Exception:
                pass
    return clean


def parse_jpeg_dimensions(raw: bytes) -> tuple[int, int] | None:
    if len(raw) < 4 or raw[0] != 0xFF or raw[1] != 0xD8:
        return None
    i = 2
    n = len(raw)
    while i + 1 < n:
        if raw[i] != 0xFF:
            i += 1
            continue
        while i < n and raw[i] == 0xFF:
            i += 1
        if i >= n:
            break
        marker = raw[i]
        i += 1
        if marker in (0x00, 0x01, 0xD8, 0xD9) or (0xD0 <= marker <= 0xD7):
            continue
        if i + 2 > n:
            break
        seg_len = struct.unpack(">H", raw[i : i + 2])[0]
        if seg_len < 2 or i + seg_len > n:
            break
        if marker in (0xC0, 0xC1, 0xC2, 0xC3):
            if seg_len >= 7:
                height, width = struct.unpack(">HH", raw[i + 3 : i + 7])
                return int(width), int(height)
            break
        i += seg_len
    return None


_THUMB_BEGIN_RE = re.compile(
    r"^\s*;\s*(thumbnail(?:_JPG|_PNG|_QOI)?|jpg)\s+begin\s+(\d+)x(\d+)\s+(\d+)\s*$",
    re.IGNORECASE,
)
_THUMB_END_RE = re.compile(
    r"^\s*;\s*(thumbnail(?:_JPG|_PNG|_QOI)?|jpg)\s+end\b",
    re.IGNORECASE,
)


def inspect_gcode_thumbnails(text: str) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    lines = text.splitlines(keepends=True)
    idx = 0
    while idx < len(lines):
        line_stripped = lines[idx].rstrip("\r\n")
        m = _THUMB_BEGIN_RE.match(line_stripped)
        if not m:
            idx += 1
            continue
        tag = m.group(1)
        decl_w = int(m.group(2))
        decl_h = int(m.group(3))
        decl_size = int(m.group(4))
        start_idx = idx
        b64_parts: list[str] = []
        end_idx = idx
        idx += 1
        closed = False
        while idx < len(lines):
            cur = lines[idx].rstrip("\r\n")
            if _THUMB_END_RE.match(cur):
                end_idx = idx
                closed = True
                idx += 1
                break
            if cur.lstrip().startswith(";"):
                chunk = cur.lstrip()[1:].strip()
                if chunk:
                    b64_parts.append(chunk)
            idx += 1
        if not closed:
            break
        b64_str = "".join(b64_parts)
        raw = b""
        decode_err = ""
        try:
            raw = base64.b64decode(b64_str, validate=False)
        except Exception as exc:
            decode_err = str(exc)

        fmt = "UNKNOWN"
        dims: tuple[int, int] | None = None
        if raw.startswith(b"\xff\xd8\xff"):
            fmt = "JPG"
            dims = parse_jpeg_dimensions(raw)
        elif raw.startswith(b"\x89PNG\r\n\x1a\n"):
            fmt = "PNG"
            if len(raw) >= 24:
                dims = struct.unpack(">II", raw[16:24])
        elif raw.startswith(b"qoif"):
            fmt = "QOI"
            if len(raw) >= 12:
                dims = struct.unpack(">II", raw[4:12])
        elif "png" in tag.lower():
            fmt = "PNG"
        elif "jpg" in tag.lower():
            fmt = "JPG"

        byte_len = len(raw) if raw else decl_size
        b64_len = len(b64_str)
        actual_w, actual_h = dims if dims else (decl_w, decl_h)
        mriscoc_dims_ok = 100 <= actual_w <= 230 and actual_h <= 200
        mriscoc_size_ok = b64_len <= MAX_MRISCOC_THUMB_B64_BYTES
        mriscoc_ok = (
            fmt == "JPG"
            and len(raw) > 0
            and not decode_err
            and mriscoc_size_ok
            and mriscoc_dims_ok
        )
        mriscoc_decl_ok = (
            (tag.lower() == "thumbnail" and decl_size == b64_len)
            or (tag.lower() == "jpg" and decl_size == len(raw))
        )
        blocks.append({
            "tag": tag,
            "format": fmt,
            "declWidth": decl_w,
            "declHeight": decl_h,
            "width": actual_w,
            "height": actual_h,
            "declBytes": decl_size,
            "bytes": byte_len,
            "b64Bytes": b64_len,
            "b64": b64_str,
            "raw": raw,
            "decodeError": decode_err,
            "mriscocReady": (mriscoc_ok and mriscoc_decl_ok),
            "mriscocCompatible": mriscoc_ok,
            "startLine": start_idx,
            "endLine": end_idx,
        })
    return blocks


def format_mriscoc_thumbnails(text: str, strip_non_jpg: bool = True) -> tuple[str, dict[str, Any]]:
    blocks = inspect_gcode_thumbnails(text)
    warnings: list[str] = []
    if not blocks:
        return text, {
            "found": 0,
            "hasJpg": False,
            "hasPng": False,
            "selected": None,
            "thumbBlock": "",
            "warnings": ["Brak osadzonych miniatur w G-code (ustaw w OrcaSlicer: Miniatury 230x180, Format JPG)."],
        }

    jpg_blocks = [b for b in blocks if b["format"] == "JPG" and b["raw"]]
    png_blocks = [b for b in blocks if b["format"] in ("PNG", "QOI")]
    selected: dict[str, Any] | None = None
    if jpg_blocks:
        within_limit = [b for b in jpg_blocks if b["b64Bytes"] <= MAX_MRISCOC_THUMB_B64_BYTES]
        pool = within_limit if within_limit else jpg_blocks
        # Prefer 230x180 or MRiscoC-compatible (width 100..230, height <= 200) fitting <= 25000 B Base64
        selected = max(
            pool,
            key=lambda b: (
                1 if (b["width"], b["height"]) == (230, 180) else 0,
                1 if (100 <= b["width"] <= 230 and b["height"] <= 200) else 0,
                b["width"] * b["height"],
                -b["bytes"],
            ),
        )
        if selected["b64Bytes"] > MAX_MRISCOC_THUMB_B64_BYTES:
            warnings.append(
                f"Miniatura JPG ma {selected['bytes']} B ({selected['b64Bytes']} B Base64 > 25000 B / ~18.3 KB JPG, limit < 20 KB MRiscoC DWIN) — zmniejsz rozdzielczość do 230x180 lub uprość model."
            )
        if selected["width"] < 100 or selected["width"] > 230 or selected["height"] > 200:
            warnings.append(
                f"Rozmiar miniatury {selected['width']}x{selected['height']} wykracza poza zakres parsera MRiscoC (szer. 100..230 px, wys. <= 200 px; zalecane 230x180)."
            )
    elif png_blocks:
        warnings.append(
            "Wykryto wyłącznie miniaturę PNG/QOI — ekran Ender 3 V2 (MRiscoC ProUI) obsługuje tylko JPEG! Zmień Format miniatur na JPG (230x180) w ustawieniach drukarki OrcaSlicer."
        )

    lines = text.splitlines(keepends=True)
    remove_ranges: list[tuple[int, int]] = []
    for b in blocks:
        is_non_jpg = b["format"] != "JPG"
        if strip_non_jpg or not is_non_jpg or b is selected:
            remove_ranges.append((b["startLine"], b["endLine"]))

    kept_lines: list[str] = []
    skip_idx: set[int] = set()
    for st, en in remove_ranges:
        for k in range(st, en + 1):
            skip_idx.add(k)
    for idx, ln in enumerate(lines):
        if idx not in skip_idx:
            kept_lines.append(ln)

    # Usun opcjonalne puste bloki ; THUMBNAIL_BLOCK_START ... ; THUMBNAIL_BLOCK_END po wyczyszczeniu PNG
    cleaned_kept: list[str] = []
    k = 0
    while k < len(kept_lines):
        if kept_lines[k].strip().upper() == "; THUMBNAIL_BLOCK_START":
            j = k + 1
            empty_wrapper = False
            while j < len(kept_lines) and j < k + 8:
                s_inner = kept_lines[j].strip()
                if s_inner.upper() == "; THUMBNAIL_BLOCK_END":
                    empty_wrapper = True
                    break
                if s_inner not in ("", ";"):
                    break
                j += 1
            if empty_wrapper:
                k = j + 1
                if k < len(kept_lines) and kept_lines[k].strip() == "":
                    k += 1
                continue
        cleaned_kept.append(kept_lines[k])
        k += 1
    kept_lines = cleaned_kept

    thumb_block = ""
    if selected is not None:
        raw_bytes = selected["raw"]
        b64 = base64.b64encode(raw_bytes).decode("ascii")
        w, h = selected["width"], selected["height"]
        chunked = [f"; {b64[pos : pos + 78]}" for pos in range(0, len(b64), 78)]
        # MRiscoC getFileHeader() / hasPreview() oczekuje dla '; thumbnail begin' długości ciągu Base64
        thumb_block = "\n".join(
            [f"; thumbnail begin {w}x{h} {len(b64)}"] + chunked + ["; thumbnail end"]
        ) + "\n"

    summary_selected = None
    if selected is not None:
        summary_selected = {
            "width": selected["width"],
            "height": selected["height"],
            "bytes": selected["bytes"],
            "b64Bytes": len(b64),
            "format": "JPG",
            "originalTag": selected["tag"],
            "within20Kb": len(b64) <= MAX_MRISCOC_THUMB_B64_BYTES,
            "previewDataUrl": "data:image/jpeg;base64," + b64,
        }

    return "".join(kept_lines), {
        "found": len(blocks),
        "hasJpg": bool(jpg_blocks),
        "hasPng": bool(png_blocks),
        "selected": summary_selected,
        "thumbBlock": thumb_block,
        "warnings": warnings,
    }


def _parse_slicer_duration_s(raw: str) -> int | None:
    s = raw.strip()
    if not s:
        return None
    if re.fullmatch(r"\d+(\.\d+)?", s):
        return int(round(float(s)))
    total = 0
    matched = False
    for num, unit in re.findall(r"(\d+)\s*([dhms])", s.lower()):
        matched = True
        val = int(num)
        if unit == "d":
            total += val * 86400
        elif unit == "h":
            total += val * 3600
        elif unit == "m":
            total += val * 60
        elif unit == "s":
            total += val
    return total if matched else None


def compute_gcode_print_bbox(lines: list[str]) -> dict[str, Any]:
    abs_xyz = True
    abs_e = True
    cur_x = 0.0
    cur_y = 0.0
    cur_z = 0.0
    cur_e = 0.0

    all_bounds = [math.inf, math.inf, math.inf, -math.inf, -math.inf, -math.inf]
    model_bounds = [math.inf, math.inf, math.inf, -math.inf, -math.inf, -math.inf]
    in_custom_block = False
    saw_layer_change = False
    after_first_layer = False

    est_time_s: int | None = None
    filament_mm: float | None = None
    layer_height: float | None = None
    total_positive_e = 0.0

    def _upd(b: list[float], x: float, y: float, z: float) -> None:
        if x < b[0]:
            b[0] = x
        if y < b[1]:
            b[1] = y
        if z < b[2]:
            b[2] = z
        if x > b[3]:
            b[3] = x
        if y > b[4]:
            b[4] = y
        if z > b[5]:
            b[5] = z

    for raw_ln in lines:
        s = raw_ln.strip()
        if not s:
            continue
        if s.startswith(";"):
            low = s.lower()
            if ";layer_change" in low or "; layer:" in low or low.startswith(";layer:"):
                saw_layer_change = True
                after_first_layer = True
            elif ";type:custom" in low:
                in_custom_block = True
            elif low.startswith(";type:"):
                in_custom_block = False
            elif low.startswith(";time:"):
                try:
                    est_time_s = int(float(s.split(":", 1)[1].strip()))
                except ValueError:
                    pass
            elif "estimated printing time" in low and "=" in s:
                parsed = _parse_slicer_duration_s(s.split("=", 1)[1])
                if parsed is not None:
                    est_time_s = parsed
            elif "filament used [mm]" in low and "=" in s:
                try:
                    vals = [float(v.strip()) for v in s.split("=", 1)[1].split(",") if v.strip()]
                    if vals:
                        filament_mm = sum(vals)
                except ValueError:
                    pass
            elif low.startswith(";filament used:"):
                val_s = s.split(":", 1)[1].strip().lower()
                try:
                    if val_s.endswith("m") and not val_s.endswith("mm"):
                        filament_mm = float(val_s[:-1].strip()) * 1000.0
                    elif val_s.endswith("mm"):
                        filament_mm = float(val_s[:-2].strip())
                except ValueError:
                    pass
            elif (low.startswith("; layer_height =") or low.startswith(";layer_height =")) and "=" in s:
                try:
                    layer_height = float(s.split("=", 1)[1].strip())
                except ValueError:
                    pass
            elif low.startswith(";layer height:"):
                try:
                    layer_height = float(s.split(":", 1)[1].strip())
                except ValueError:
                    pass
            continue

        code_part = s.split(";", 1)[0].strip()
        if not code_part:
            continue
        tokens = code_part.split()
        cmd = tokens[0].upper()

        if cmd == "G90":
            abs_xyz = True
            continue
        if cmd == "G91":
            abs_xyz = False
            continue
        if cmd == "M82":
            abs_e = True
            continue
        if cmd == "M83":
            abs_e = False
            continue
        if cmd == "G92":
            for tok in tokens[1:]:
                if len(tok) < 2:
                    continue
                ax, rest = tok[0].upper(), tok[1:]
                try:
                    v = float(rest)
                except ValueError:
                    continue
                if ax == "X":
                    cur_x = v
                elif ax == "Y":
                    cur_y = v
                elif ax == "Z":
                    cur_z = v
                elif ax == "E":
                    cur_e = v
            continue

        if cmd not in ("G0", "G1", "G2", "G3"):
            continue

        nx, ny, nz, ne = cur_x, cur_y, cur_z, cur_e
        has_xy = False
        has_e = False
        for tok in tokens[1:]:
            if len(tok) < 2:
                continue
            ax, rest = tok[0].upper(), tok[1:]
            try:
                v = float(rest)
            except ValueError:
                continue
            if ax == "X":
                nx = v if abs_xyz else (cur_x + v)
                has_xy = True
            elif ax == "Y":
                ny = v if abs_xyz else (cur_y + v)
                has_xy = True
            elif ax == "Z":
                nz = v if abs_xyz else (cur_z + v)
            elif ax == "E":
                ne = v if abs_e else (cur_e + v)
                has_e = True

        de = (ne - cur_e) if has_e else 0.0
        if de > 0:
            total_positive_e += de

        is_extruding = has_xy and has_e and (de > 1e-6)
        if is_extruding:
            _upd(all_bounds, cur_x, cur_y, cur_z)
            _upd(all_bounds, nx, ny, nz)
            if not in_custom_block and (after_first_layer or not saw_layer_change):
                _upd(model_bounds, cur_x, cur_y, cur_z)
                _upd(model_bounds, nx, ny, nz)

        cur_x, cur_y, cur_z, cur_e = nx, ny, nz, ne

    chosen = model_bounds if math.isfinite(model_bounds[0]) else all_bounds
    has_bbox = math.isfinite(chosen[0]) and math.isfinite(chosen[3])
    return {
        "hasBbox": has_bbox,
        "minx": round(chosen[0], 2) if has_bbox else 0.0,
        "miny": round(chosen[1], 2) if has_bbox else 0.0,
        "minz": round(chosen[2], 2) if has_bbox else 0.0,
        "maxx": round(chosen[3], 2) if has_bbox else 0.0,
        "maxy": round(chosen[4], 2) if has_bbox else 0.0,
        "maxz": round(chosen[5], 2) if has_bbox else 0.0,
        "timeSeconds": est_time_s if est_time_s is not None else 0,
        "filamentMeters": round((filament_mm if filament_mm is not None else total_positive_e) / 1000.0, 5),
        "layerHeight": round(layer_height if layer_height is not None else 0.2, 3),
    }


def apply_mriscoc_start_automation(
    lines: list[str],
    bbox: dict[str, Any],
    cfg: dict[str, Any],
) -> tuple[list[str], dict[str, Any]]:
    mode = str(cfg.get("mesh_mode", "none"))
    if mode == "none":
        return lines, {"meshMode": "none", "action": "disabled", "insertedLines": []}

    g28_idx = -1
    search_limit = min(len(lines), 400)
    for idx in range(search_limit):
        code = lines[idx].split(";", 1)[0].strip().upper()
        if code == "G28" or code.startswith("G28 "):
            g28_idx = idx
            break
        if ";layer_change" in lines[idx].lower() or lines[idx].strip().lower().startswith(";type:"):
            if idx > 80 and g28_idx < 0:
                break

    if g28_idx < 0:
        return lines, {
            "meshMode": mode,
            "action": "no_g28",
            "insertedLines": [],
            "warning": "Nie znaleziono komendy G28 w sekcji startowej — pominięto wstrzykiwanie UBL/AML.",
        }

    # Anti-duplication: rozroznij pelne sondowanie (C29 / G29 P / nasz blok) od statycznego ladowania slotu (G29 L / M420 S1)
    dynamic_cmds: list[str] = []
    static_load_indices: list[int] = []
    static_cmds: list[str] = []
    scan_end = min(len(lines), g28_idx + 50)
    for idx in range(max(0, g28_idx - 10), scan_end):
        raw_line = lines[idx]
        if "; mrisoc bridge:" in raw_line.lower():
            dynamic_cmds.append("; MRiscoC Bridge")
            continue
        raw_upper = raw_line.split(";", 1)[0].strip().upper()
        if not raw_upper:
            continue
        if re.match(r"^(C29\b|G29\s+P\d*)", raw_upper):
            dynamic_cmds.append(raw_upper)
        elif re.match(r"^(G29\s+[LA]\d*\b|M420\s+S1\b)", raw_upper):
            static_load_indices.append(idx)
            static_cmds.append(raw_upper)

    replace_load = bool(cfg.get("replace_existing_load", False))
    if dynamic_cmds or (static_cmds and not replace_load):
        existing_all = dynamic_cmds + static_cmds
        return lines, {
            "meshMode": mode,
            "action": "skipped_existing",
            "existing": existing_all,
            "insertedLines": [],
            "warning": f"Start G-code zawiera już aktywne komendy poziomowania ({existing_all[0]}) — pominięto duplikację.",
        }

    eol = "\r\n" if (lines and lines[0].endswith("\r\n")) else "\n"
    auto_dismiss = bool(cfg.get("auto_dismiss_mesh_viewer", True))
    auto_save = bool(cfg.get("auto_save_mesh", False))
    auto_save_slot = max(0, min(6, int(cfg.get("auto_save_mesh_slot", 6))))

    inserted: list[str] = []
    if mode == "ubl_load":
        slot = max(0, min(6, int(cfg.get("ubl_slot", 0))))
        inserted = [
            f"; MRiscoC Bridge: UBL slot {slot}",
            f"G29 L{slot} ; zaladuj slot UBL",
            "G29 A ; aktywuj UBL",
            "G29 J ; 3-punktowe pochylenie siatki (tilt)",
        ]
    elif mode == "aml_c29a":
        inserted = [
            "; MRiscoC Bridge: Adaptive Mesh Leveling 2.0",
            "C29 A ; automatyczne dopasowanie obszaru do modelu",
            "G29 P1 ; sondowanie adaptacyjne",
        ]
        if auto_dismiss:
            inserted.append("C108 ; zamknij ekran Auto Build Mesh i kontynuuj druk")
        if auto_save:
            inserted.append(f"G29 S{auto_save_slot} ; zapisz zmierzona siatke do slotu {auto_save_slot}")
        inserted.append("G29 A ; aktywacja UBL")
    elif mode == "adaptive_c29":
        if not bbox.get("hasBbox"):
            return lines, {
                "meshMode": mode,
                "action": "no_bbox",
                "insertedLines": [],
                "warning": "Nie wykryto obrysu modelu (MINX..MAXY) — pominięto generowanie C29.",
            }
        margin = float(cfg.get("c29_margin", 5.0))
        min_x = float(cfg.get("c29_min_probe_x", 26.0))
        max_x = float(cfg.get("c29_max_probe_x", 204.0))
        min_y = float(cfg.get("c29_min_probe_y", 26.0))
        max_y = float(cfg.get("c29_max_probe_y", 204.0))
        gx = max(3, min(9, int(cfg.get("c29_grid_x", 5))))
        gy = max(3, min(9, int(cfg.get("c29_grid_y", 5))))

        l_val = max(min_x, float(bbox["minx"]) - margin)
        r_val = min(max_x, float(bbox["maxx"]) + margin)
        f_val = max(min_y, float(bbox["miny"]) - margin)
        b_val = min(max_y, float(bbox["maxy"]) + margin)

        # Ensure minimum 40mm span inside probe bounds so mesh grid stays well-conditioned
        if r_val - l_val < 40.0:
            mid_x = max(min_x + 20.0, min(max_x - 20.0, 0.5 * (l_val + r_val)))
            l_val = max(min_x, mid_x - 20.0)
            r_val = min(max_x, mid_x + 20.0)
        if b_val - f_val < 40.0:
            mid_y = max(min_y + 20.0, min(max_y - 20.0, 0.5 * (f_val + b_val)))
            f_val = max(min_y, mid_y - 20.0)
            b_val = min(max_y, mid_y + 20.0)

        inserted = [
            f"; MRiscoC Bridge: Siatka adaptacyjna L={l_val:.1f} R={r_val:.1f} F={f_val:.1f} B={b_val:.1f}",
            f"C29 L{l_val:.1f} R{r_val:.1f} F{f_val:.1f} B{b_val:.1f} X{gx} Y{gy}",
            "G29 P1 ; sondowanie w obrysie modelu",
        ]
        if auto_dismiss:
            inserted.append("C108 ; zamknij ekran Auto Build Mesh i kontynuuj druk")
        if auto_save:
            inserted.append(f"G29 S{auto_save_slot} ; zapisz zmierzona siatke do slotu {auto_save_slot}")
        inserted.append("G29 A ; aktywacja UBL")

    if not inserted:
        return lines, {"meshMode": mode, "action": "noop", "insertedLines": []}

    work_lines = list(lines)
    replaced_static: list[str] = []
    for idx in static_load_indices:
        if idx != g28_idx:
            replaced_static.append(work_lines[idx].rstrip("\r\n"))
            work_lines[idx] = f"; [MRiscoC Bridge zastapiono] {work_lines[idx].lstrip()}"

    new_lines = work_lines[: g28_idx + 1] + [ln + eol for ln in inserted] + work_lines[g28_idx + 1 :]
    meta_out: dict[str, Any] = {
        "meshMode": mode,
        "action": "replaced_static" if replaced_static else "injected",
        "insertedLines": inserted,
    }
    if replaced_static:
        meta_out["replacedLines"] = replaced_static
    return new_lines, meta_out


def inject_mriscoc_headers(text: str, meta: dict[str, Any], thumb_block: str) -> str:
    eol = "\r\n" if "\r\n" in text[:4096] else "\n"
    existing_lines = text.splitlines(keepends=True)

    header_prefixes = (
        ";flavor:",
        ";time:",
        ";filament used:",
        ";layer height:",
        ";minx:",
        ";miny:",
        ";minz:",
        ";maxx:",
        ";maxy:",
        ";maxz:",
        ";postprocessed",
    )
    cleaned_lines: list[str] = []
    for idx, ln in enumerate(existing_lines):
        if idx < 120 and ln.lstrip().lower().startswith(header_prefixes):
            continue
        cleaned_lines.append(ln)

    hdr_items = [
        ";FLAVOR:Marlin",
        f";TIME:{int(meta.get('timeSeconds', 0))}",
        f";Filament used: {float(meta.get('filamentMeters', 0.0)):.5f}m",
        f";Layer height: {float(meta.get('layerHeight', 0.2)):.3f}",
        f";MINX:{float(meta.get('minx', 0.0)):.2f}",
        f";MINY:{float(meta.get('miny', 0.0)):.2f}",
        f";MINZ:{float(meta.get('minz', 0.0)):.2f}",
        f";MAXX:{float(meta.get('maxx', 0.0)):.2f}",
        f";MAXY:{float(meta.get('maxy', 0.0)):.2f}",
        f";MAXZ:{float(meta.get('maxz', 0.0)):.2f}",
        ";POSTPROCESSED",
    ]
    hdr_block = eol.join(hdr_items) + eol
    if thumb_block and eol != "\n":
        thumb_block = thumb_block.replace("\n", eol)

    # Keep OrcaSlicer ; generated by ... comment on line 0 if present so slicer heuristics work too
    if cleaned_lines and cleaned_lines[0].lstrip().lower().startswith("; generated by"):
        return cleaned_lines[0] + hdr_block + thumb_block + "".join(cleaned_lines[1:])
    return hdr_block + thumb_block + "".join(cleaned_lines)


def postprocess_mriscoc_gcode(
    source: str,
    raw_cfg: dict[str, Any] | None = None,
    *,
    is_text: bool = False,
    in_place: bool = True,
) -> dict[str, Any]:
    cfg = sanitize_pipeline_config(raw_cfg) if raw_cfg is not None else _get_shared_pipeline_config()
    if is_text:
        orig_text = source
        source_name = "buffer.gcode"
    else:
        source_name = os.path.basename(source)
        with open(source, "r", encoding="utf-8", errors="replace") as fh:
            orig_text = fh.read()

    orig_bytes = len(orig_text.encode("utf-8"))
    lines = orig_text.splitlines(keepends=True)
    bbox = compute_gcode_print_bbox(lines)

    warnings: list[str] = []
    thumb_info: dict[str, Any] = {"found": 0, "hasJpg": False, "hasPng": False, "selected": None, "thumbBlock": "", "warnings": []}

    work_text = orig_text
    if cfg["format_thumbnails"]:
        work_text, thumb_info = format_mriscoc_thumbnails(work_text, strip_non_jpg=True)
        warnings.extend(thumb_info.get("warnings", []))
    else:
        found = inspect_gcode_thumbnails(work_text)
        thumb_info["found"] = len(found)
        thumb_info["hasJpg"] = any(b["format"] == "JPG" for b in found)
        thumb_info["hasPng"] = any(b["format"] in ("PNG", "QOI") for b in found)

    work_lines = work_text.splitlines(keepends=True)
    work_lines, mesh_info = apply_mriscoc_start_automation(work_lines, bbox, cfg)
    if mesh_info.get("warning"):
        warnings.append(str(mesh_info["warning"]))
    work_text = "".join(work_lines)

    if cfg["inject_metadata"]:
        work_text = inject_mriscoc_headers(work_text, bbox, str(thumb_info.get("thumbBlock", "")))
    elif thumb_info.get("thumbBlock"):
        work_text = str(thumb_info["thumbBlock"]) + work_text

    final_bytes = len(work_text.encode("utf-8"))
    modified = (work_text != orig_text) and bool(cfg.get("enabled", True))
    out_text = work_text if cfg.get("enabled", True) else orig_text

    if not is_text and in_place and modified:
        with open(source, "r+", encoding="utf-8", errors="replace") as fh:
            fh.seek(0)
            fh.write(out_text)
            fh.truncate()

    report = {
        "fileName": source_name,
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "enabled": bool(cfg.get("enabled", True)),
        "modified": modified,
        "origBytes": orig_bytes,
        "finalBytes": final_bytes if modified else orig_bytes,
        "bbox": bbox,
        "thumbnail": thumb_info.get("selected"),
        "thumbnailsFound": thumb_info.get("found", 0),
        "hasJpg": bool(thumb_info.get("hasJpg", False)),
        "hasPng": bool(thumb_info.get("hasPng", False)),
        "mesh": mesh_info,
        "warnings": warnings,
    }
    return {
        "ok": True,
        "modified": modified,
        "report": report,
        "gcode": None if (not is_text and in_place) else out_text,
    }


class BridgeHttpError(Exception):
    """Blad HTTP zwrocony przez REST API mostka."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


class BridgeConnectionError(Exception):
    """Blad sieciowy lub timeout podczas komunikacji z mostkiem."""


class BridgeHttpClient:
    """Lekki klient HTTP oparty wylacznie na bibliotece standardowej Pythona."""

    def __init__(self, host: str = DEFAULT_HOST, fallback_host: str = DEFAULT_FALLBACK_HOST) -> None:
        self._lock = threading.Lock()
        self._host = normalize_host_url(host) or DEFAULT_HOST
        self._fallback_host = normalize_host_url(fallback_host)
        self._resolved_host = ""

    def set_hosts(self, host: str, fallback_host: str = "") -> None:
        clean_host = normalize_host_url(host) or DEFAULT_HOST
        clean_fb = normalize_host_url(fallback_host)
        with self._lock:
            if clean_host != self._host or clean_fb != self._fallback_host:
                self._host = clean_host
                self._fallback_host = clean_fb
                self._resolved_host = ""

    def get_effective_host(self) -> str:
        with self._lock:
            return self._resolved_host or self._host

    def _resolve_local_ipv4_url(self, base_url: str) -> str:
        """Rozwiazuje hosta .local przez AF_INET, omijajac ~5s timeout AAAA w macOS."""
        parsed = urllib.parse.urlparse(base_url)
        hostname = parsed.hostname or ""
        if not hostname.endswith(".local"):
            return ""
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        try:
            infos = socket.getaddrinfo(hostname, port, socket.AF_INET, socket.SOCK_STREAM)
            if infos:
                ip = infos[0][4][0]
                default_port = 443 if parsed.scheme == "https" else 80
                port_suffix = f":{port}" if port != default_port else ""
                return f"{parsed.scheme}://{ip}{port_suffix}"
        except OSError:
            pass
        return ""

    def _candidate_hosts(self) -> list[str]:
        with self._lock:
            resolved = self._resolved_host
            host = self._host
            fallback = self._fallback_host

        candidates: list[str] = []
        if resolved:
            candidates.append(resolved)
        elif host:
            ipv4_url = self._resolve_local_ipv4_url(host)
            if ipv4_url:
                candidates.append(ipv4_url)
        if host and host not in candidates:
            candidates.append(host)
        if fallback and fallback not in candidates:
            candidates.append(fallback)
        return candidates

    def _mark_working(self, host: str) -> None:
        with self._lock:
            self._resolved_host = host

    def _invalidate_resolved(self, failed_host: str) -> None:
        with self._lock:
            if self._resolved_host == failed_host:
                self._resolved_host = ""

    def _send_http(
        self,
        method: str,
        path: str,
        body: bytes | None,
        headers: dict[str, str],
        timeout: float,
    ) -> tuple[int, Any]:
        candidates = self._candidate_hosts()
        last_net_err: Exception | None = None

        is_large_upload = body is not None and len(body) > 65536
        for idx, base in enumerate(candidates):
            has_next = idx + 1 < len(candidates)
            req_timeout = (
                min(timeout, 3.5)
                if (has_next and base.endswith(".local") and not is_large_upload)
                else timeout
            )
            req = urllib.request.Request(f"{base}{path}", data=body, headers=headers, method=method)
            try:
                with _DIRECT_HTTP_OPENER.open(req, timeout=req_timeout) as resp:
                    raw = resp.read().decode("utf-8", errors="replace").strip()
                    self._mark_working(base)
                    data = json.loads(raw) if raw else None
                    return resp.status, data
            except urllib.error.HTTPError as exc:
                self._mark_working(base)
                raw = exc.read().decode("utf-8", errors="replace").strip()
                err_msg = f"HTTP {exc.code}"
                if raw:
                    try:
                        parsed = json.loads(raw)
                        if isinstance(parsed, dict) and parsed.get("error"):
                            err_msg = str(parsed["error"])
                        else:
                            err_msg = raw
                    except Exception:
                        err_msg = raw
                raise BridgeHttpError(exc.code, err_msg) from exc
            except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as exc:
                self._invalidate_resolved(base)
                last_net_err = exc

        raise BridgeConnectionError(str(last_net_err or "Brak połączenia z mostkiem"))

    def request_json(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        timeout: float = 5.0,
    ) -> tuple[int, Any]:
        body: bytes | None = None
        headers = {"Accept": "application/json"}
        if payload is not None:
            body = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        return self._send_http(method, path, body, headers, timeout)

    def get_status(self) -> dict[str, Any]:
        _, data = self.request_json("GET", "/api/bridge/status", timeout=4.0)
        return data if isinstance(data, dict) else {}

    def send_command(self, command: str | list[str]) -> None:
        payload = {"commands": command} if isinstance(command, list) else {"command": command}
        self.request_json("POST", "/api/printer/command", payload=payload, timeout=4.0)

    def _poll_exec_id(
        self,
        exec_id: int,
        label: str,
        timeout_s: float = 190.0,
        on_progress: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        deadline = time.monotonic() + timeout_s
        poll_delay = 0.15
        last_out_len = -1
        consec_net_errors = 0

        while time.monotonic() < deadline:
            try:
                _, snap = self.request_json("GET", f"/api/bridge/exec?id={exec_id}", timeout=5.0)
                consec_net_errors = 0
            except BridgeConnectionError:
                consec_net_errors += 1
                if consec_net_errors >= 5 or time.monotonic() >= deadline:
                    raise
                time.sleep(0.35)
                continue

            if isinstance(snap, dict):
                state = snap.get("state")
                if on_progress is not None:
                    cur_len = len(str(snap.get("output", "")))
                    if cur_len != last_out_len:
                        last_out_len = cur_len
                        try:
                            on_progress(snap)
                        except Exception:
                            pass
                if state in ("done", "error", "timeout"):
                    return snap
            time.sleep(poll_delay)
            if poll_delay < 0.35:
                poll_delay = 0.30

        raise BridgeConnectionError(f"Przekroczono czas oczekiwania na wykonanie {label} (id={exec_id})")

    def exec_command(
        self,
        command: str,
        timeout_s: float = 190.0,
        custom_timeout_ms: int = 0,
        on_progress: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        req_body: dict[str, Any] = {"command": command}
        if custom_timeout_ms > 0:
            req_body["timeoutMs"] = custom_timeout_ms

        _, queued = self.request_json("POST", "/api/bridge/exec", payload=req_body, timeout=5.0)
        if not isinstance(queued, dict) or "id" not in queued:
            raise BridgeConnectionError("Nieprawidłowa odpowiedź kolejkowania /api/bridge/exec")

        return self._poll_exec_id(
            int(queued["id"]),
            command,
            timeout_s=timeout_s,
            on_progress=on_progress,
        )

    def get_sd_files(self, refresh: bool = False, wait_refresh: bool = True, timeout_s: float = 35.0) -> dict[str, Any]:
        path = "/api/bridge/sd/files?refresh=1" if refresh else "/api/bridge/sd/files"
        _, data = self.request_json("GET", path, timeout=5.0)
        if not isinstance(data, dict):
            return {}
        if not wait_refresh or not data.get("refreshing", False):
            return data

        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            time.sleep(0.20)
            _, data = self.request_json("GET", "/api/bridge/sd/files", timeout=5.0)
            if isinstance(data, dict) and not data.get("refreshing", False):
                return data
        return data if isinstance(data, dict) else {}

    def print_sd_file(self, path: str) -> dict[str, Any]:
        _, queued = self.request_json("POST", "/api/bridge/sd/print", payload={"path": path}, timeout=5.0)
        if not isinstance(queued, dict) or "id" not in queued:
            raise BridgeConnectionError("Nieprawidłowa odpowiedź /api/bridge/sd/print")
        return self._poll_exec_id(int(queued["id"]), f"M23/M24 {path}", timeout_s=20.0)

    def cancel_sd_print(self) -> dict[str, Any]:
        _, queued = self.request_json("POST", "/api/bridge/sd/cancel", timeout=5.0)
        if not isinstance(queued, dict) or "id" not in queued:
            raise BridgeConnectionError("Nieprawidłowa odpowiedź /api/bridge/sd/cancel")
        return self._poll_exec_id(int(queued["id"]), "M524", timeout_s=20.0)

    def delete_sd_file(self, path: str) -> dict[str, Any]:
        encoded = urllib.parse.quote(path.lstrip("/"), safe="/")
        _, queued = self.request_json("DELETE", f"/api/files/local/{encoded}", timeout=5.0)
        if not isinstance(queued, dict) or "id" not in queued:
            raise BridgeConnectionError("Nieprawidłowa odpowiedź DELETE /api/files/local")
        return self._poll_exec_id(int(queued["id"]), f"M30 {path}", timeout_s=20.0)

    def get_console(self, since: int = 0) -> dict[str, Any]:
        _, data = self.request_json("GET", f"/api/bridge/console?since={int(since)}", timeout=5.0)
        return data if isinstance(data, dict) else {}

    def set_console_filter(self, filter_temp: bool) -> bool:
        _, data = self.request_json(
            "POST",
            "/api/bridge/console",
            payload={"filterTemp": bool(filter_temp)},
            timeout=4.0,
        )
        if isinstance(data, dict) and "filterTemp" in data:
            return bool(data["filterTemp"])
        return bool(filter_temp)

    def set_bft_enabled(self, enabled: bool) -> dict[str, Any]:
        _, data = self.request_json(
            "POST",
            "/api/bridge/bft",
            payload={"enabled": bool(enabled)},
            timeout=5.0,
        )
        return data if isinstance(data, dict) else {}

    def upload_sd_file(
        self,
        filename: str,
        content: bytes,
        start_print: bool = False,
        timeout_s: float = 180.0,
    ) -> dict[str, Any]:
        clean_name = os.path.basename(str(filename or "print.gcode").strip()) or "print.gcode"
        boundary = f"----MRiscoCUpload{uuid.uuid4().hex}"
        safe_hdr_name = clean_name.replace('"', "_").replace("\r", "").replace("\n", "")
        parts = [
            f"--{boundary}\r\n".encode("ascii"),
            b'Content-Disposition: form-data; name="select"\r\n\r\nfalse\r\n',
            f"--{boundary}\r\n".encode("ascii"),
            (
                f'Content-Disposition: form-data; name="print"\r\n\r\n'
                f'{"true" if start_print else "false"}\r\n'
            ).encode("ascii"),
            f"--{boundary}\r\n".encode("ascii"),
            (
                f'Content-Disposition: form-data; name="file"; filename="{safe_hdr_name}"\r\n'
                f"Content-Type: application/octet-stream\r\n\r\n"
            ).encode("utf-8"),
            content,
            f"\r\n--{boundary}--\r\n".encode("ascii"),
        ]
        body = b"".join(parts)
        headers = {
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Content-Length": str(len(body)),
            "Accept": "application/json",
        }
        _, data = self._send_http("POST", "/api/files/local", body, headers, timeout_s)
        return data if isinstance(data, dict) else {"done": True}


PANEL_HTML = r"""<!DOCTYPE html>
<html lang="pl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>MRiscoC Panel</title>
<style>
  :root {
    --bg: #11161f;
    --card: #18202c;
    --card-border: #293446;
    --panel-alt: #131923;
    --input-bg: #0d1219;
    --text: #e6edf3;
    --muted: #8b949e;
    --accent: #2563eb;
    --accent-hover: #1d4ed8;
    --sec: #2c3545;
    --sec-hover: #3a465b;
    --ok-bg: #133926;
    --ok-fg: #4ade80;
    --warn-bg: #3e2b10;
    --warn-fg: #fbbf24;
    --err-bg: #451a22;
    --err-fg: #f87171;
  }
  * { box-sizing: border-box; }
  html, body {
    height: 100%;
    overflow-y: auto;
  }
  body {
    margin: 0;
    padding: 14px;
    background: var(--bg);
    color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    font-size: 13px;
    line-height: 1.4;
  }
  .layout {
    max-width: 1220px;
    margin: 0 auto;
    display: grid;
    gap: 12px;
  }
  .card {
    background: var(--card);
    border: 1px solid var(--card-border);
    border-radius: 10px;
    padding: 13px 15px;
  }
  .subcard {
    background: var(--panel-alt);
    border: 1px solid var(--card-border);
    border-radius: 8px;
    padding: 10px 12px;
    margin-top: 10px;
  }
  .header-top {
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: center;
    gap: 10px;
  }
  .title-wrap h1 {
    margin: 0;
    font-size: 1.12rem;
    font-weight: 700;
  }
  .badges {
    display: flex;
    flex-wrap: wrap;
    gap: 7px;
    align-items: center;
  }
  .badge {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 4px 10px;
    border-radius: 999px;
    font-size: 11.5px;
    font-weight: 600;
  }
  .badge.ok { background: var(--ok-bg); color: var(--ok-fg); }
  .badge.warn { background: var(--warn-bg); color: var(--warn-fg); }
  .badge.err { background: var(--err-bg); color: var(--err-fg); }
  .sub { color: var(--muted); font-size: 12px; }
  .row {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    align-items: center;
    margin-top: 9px;
  }
  .grid-2 {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
    gap: 12px;
  }
  .grid-params {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(112px, 1fr));
    gap: 8px;
    margin-top: 8px;
  }
  .field {
    display: flex;
    flex-direction: column;
    gap: 3px;
  }
  .field label {
    font-size: 11px;
    color: var(--muted);
    font-weight: 600;
  }
  .temp-val {
    font-size: 1.6rem;
    font-weight: 700;
    margin: 3px 0;
    font-variant-numeric: tabular-nums;
  }
  input[type="text"], input[type="number"], select, textarea {
    background: var(--input-bg);
    border: 1px solid var(--card-border);
    color: var(--text);
    border-radius: 6px;
    padding: 6px 9px;
    font-size: 12.5px;
    outline: none;
  }
  input:focus, select:focus, textarea:focus { border-color: var(--accent); }
  textarea {
    width: 100%;
    min-height: 150px;
    font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    font-size: 11.5px;
    resize: vertical;
  }
  .grow { flex: 1; min-width: 160px; }
  .num-in { width: 86px; }
  button {
    background: var(--accent);
    color: #fff;
    border: 0;
    border-radius: 6px;
    padding: 7px 12px;
    font-size: 12.2px;
    font-weight: 600;
    cursor: pointer;
    transition: background 0.12s ease;
  }
  button:hover:not(:disabled) { background: var(--accent-hover); }
  button:disabled { opacity: 0.45; cursor: not-allowed; }
  button.sec { background: var(--sec); }
  button.sec:hover:not(:disabled) { background: var(--sec-hover); }
  button.warn { background: #92400e; }
  button.warn:hover:not(:disabled) { background: #b45309; }
  button.danger { background: #b91c1c; }
  button.danger:hover:not(:disabled) { background: #dc2626; }
  button.ok-btn { background: #15803d; }
  button.ok-btn:hover:not(:disabled) { background: #16a34a; }
  button.chip {
    background: #141922;
    border: 1px solid var(--card-border);
    padding: 4px 9px;
    font-size: 11.5px;
    color: #cbd5e1;
  }
  button.chip:hover:not(:disabled) { background: #222a38; }
  button.chip.active { background: #1e3a8a; border-color: #3b82f6; color: #fff; }
  .tabs {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    border-bottom: 1px solid var(--card-border);
    padding-bottom: 8px;
  }
  .tab-btn {
    background: #161d29;
    border: 1px solid var(--card-border);
    color: #cbd5e1;
    padding: 7px 14px;
    border-radius: 8px;
    font-weight: 600;
  }
  .tab-btn.active {
    background: var(--accent);
    border-color: var(--accent);
    color: #fff;
  }
  .tab-panel { display: none; gap: 12px; }
  .tab-panel.active { display: grid; }
  .section-title {
    font-size: 11.5px;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--muted);
    font-weight: 700;
    margin-bottom: 6px;
  }
  .canvas-wrap {
    position: relative;
    background: #0b0f17;
    border: 1px solid var(--card-border);
    border-radius: 8px;
    padding: 8px;
    margin-top: 8px;
  }
  canvas { display: block; width: 100%; }
  .tooltip {
    position: absolute;
    pointer-events: none;
    background: rgba(15, 20, 29, 0.96);
    border: 1px solid #3b82f6;
    color: #e6edf3;
    border-radius: 6px;
    padding: 5px 8px;
    font-size: 11.5px;
    display: none;
    z-index: 10;
    white-space: nowrap;
  }
  .banner {
    margin-top: 8px;
    padding: 7px 10px;
    border-radius: 6px;
    font-size: 12px;
    display: none;
  }
  .banner.show {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
  }
  .banner-close {
    background: transparent;
    color: inherit;
    border: 0;
    padding: 0 5px;
    font-size: 15px;
    line-height: 1.1;
    opacity: 0.75;
    flex-shrink: 0;
  }
  .banner-close:hover:not(:disabled) {
    background: rgba(255, 255, 255, 0.08);
    opacity: 1;
  }
  .banner.info { background: #16243b; color: #93c5fd; border: 1px solid #264270; }
  .banner.ok { background: var(--ok-bg); color: var(--ok-fg); border: 1px solid #205739; }
  .banner.err { background: var(--err-bg); color: var(--err-fg); border: 1px solid #6b2430; }
  .calib-bar {
    display: none;
    margin-top: 8px;
    padding: 8px 11px;
    border-radius: 7px;
    background: #172554;
    border: 1px solid #3b82f6;
    color: #dbeafe;
    justify-content: space-between;
    align-items: center;
    gap: 10px;
  }
  .calib-bar.show { display: flex; flex-wrap: wrap; }
  .eeprom-box {
    margin-top: 10px;
    padding: 9px 11px;
    border-radius: 8px;
    background: #1d1a10;
    border: 1px solid #6b4e18;
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: center;
    gap: 8px;
  }
  .mesh-table, .cmp-table {
    width: 100%;
    border-collapse: collapse;
    margin-top: 8px;
    font-size: 11.5px;
    font-variant-numeric: tabular-nums;
  }
  .mesh-table th, .mesh-table td, .cmp-table th, .cmp-table td {
    border: 1px solid #253042;
    padding: 4px 6px;
    text-align: center;
  }
  .mesh-table th, .cmp-table th {
    background: #131923;
    color: var(--muted);
    font-weight: 600;
  }
  .cmp-table td:first-child { text-align: left; font-weight: 600; color: #cbd5e1; }
  .sd-table {
    width: 100%;
    border-collapse: collapse;
    margin-top: 10px;
    font-size: 12.5px;
    font-variant-numeric: tabular-nums;
  }
  .sd-table th, .sd-table td {
    border-bottom: 1px solid #253042;
    padding: 8px 8px;
    text-align: left;
    vertical-align: middle;
  }
  .sd-table th {
    background: #131923;
    color: var(--muted);
    font-weight: 600;
    font-size: 11.5px;
    position: sticky;
    top: 0;
    z-index: 1;
  }
  .sd-table tr:hover td {
    background: #141c28;
  }
  .sd-name-main { font-weight: 600; color: #e6edf3; word-break: break-word; }
  .sd-name-short { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 11px; color: var(--muted); }
  .sd-actions { display: flex; gap: 6px; justify-content: flex-end; flex-wrap: wrap; }
  .stat-row {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    margin-top: 8px;
  }
  .stat-pill {
    background: #111722;
    border: 1px solid var(--card-border);
    border-radius: 6px;
    padding: 4px 8px;
    font-size: 11.5px;
  }
  .bed-corners {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 8px;
    margin-top: 8px;
    padding: 10px;
    background: #0d121a;
    border: 1px solid var(--card-border);
    border-radius: 8px;
  }
  .corner-box {
    background: #161e2b;
    border: 1px solid #2d3b50;
    border-radius: 6px;
    padding: 8px 10px;
  }
  .corner-title { font-weight: 700; font-size: 12px; color: #cbd5e1; }
  .preset-row {
    display: grid;
    grid-template-columns: 1.2fr 80px 80px 95px auto;
    gap: 6px;
    align-items: center;
    margin-top: 6px;
  }
  .console-box {
    background: #0b0e14;
    border: 1px solid var(--card-border);
    border-radius: 8px;
    height: 310px;
    overflow-y: auto;
    padding: 8px 10px;
    font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    font-size: 12px;
    line-height: 1.45;
  }
  .log-line {
    display: flex;
    gap: 8px;
    white-space: pre-wrap;
    word-break: break-word;
    padding: 1px 0;
  }
  .log-ts { color: #64748b; flex-shrink: 0; }
  .log-dir { width: 26px; font-weight: 700; flex-shrink: 0; }
  .dir-tx { color: #60a5fa; }
  .dir-rx { color: #a7f3d0; }
  .dir-info { color: #fbbf24; }
  .dir-err { color: #f87171; }
  progress { width: 100%; height: 10px; margin-top: 8px; display: none; }
  label.chk {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    font-size: 12px;
    color: var(--muted);
    cursor: pointer;
    user-select: none;
  }
  .lcd-layout {
    display: grid;
    grid-template-columns: 300px 1fr;
    gap: 14px;
    align-items: start;
  }
  @media (max-width: 780px) {
    .lcd-layout { grid-template-columns: 1fr; }
  }
  .lcd-list {
    display: grid;
    gap: 6px;
    max-height: 410px;
    overflow-y: auto;
    padding-right: 4px;
  }
  .lcd-row {
    display: grid;
    grid-template-columns: 1.5fr 40px 54px 54px 54px;
    gap: 6px;
    align-items: center;
    background: var(--panel-alt);
    border: 1px solid var(--card-border);
    border-radius: 6px;
    padding: 5px 8px;
  }
  .lcd-row input[type="color"] {
    width: 36px;
    height: 28px;
    padding: 1px;
    border: 1px solid var(--card-border);
    background: var(--input-bg);
    border-radius: 4px;
    cursor: pointer;
  }
  .modal-backdrop {
    display: none;
    position: fixed;
    inset: 0;
    background: rgba(8, 12, 18, 0.82);
    z-index: 9999;
    align-items: center;
    justify-content: center;
    padding: 18px;
  }
  .modal-backdrop.open { display: flex; }
  .modal-box {
    width: min(940px, 96vw);
    max-height: 92vh;
    background: var(--card);
    border: 1px solid var(--card-border);
    border-radius: 10px;
    display: flex;
    flex-direction: column;
    overflow: hidden;
    box-shadow: 0 18px 48px rgba(0, 0, 0, 0.55);
  }
  .modal-head, .modal-foot {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    padding: 12px 16px;
    background: var(--panel-alt);
    border-bottom: 1px solid var(--card-border);
  }
  .modal-foot {
    border-bottom: none;
    border-top: 1px solid var(--card-border);
    justify-content: flex-end;
  }
  .modal-body {
    padding: 14px 16px;
    display: flex;
    flex-direction: column;
    gap: 10px;
    overflow: auto;
  }
  #gcodePreviewBox {
    width: 100%;
    min-height: 290px;
    font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, monospace;
    font-size: 11px;
    line-height: 1.4;
    background: var(--input-bg);
    color: var(--fg);
    border: 1px solid var(--card-border);
    border-radius: 6px;
    padding: 10px;
    resize: vertical;
    box-sizing: border-box;
  }
</style>
</head>
<body>
<div class="layout">
  <div class="card">
    <div class="header-top">
      <div class="title-wrap">
        <h1>MRiscoC Panel &mdash; Ender 3 V2 Bridge</h1>
        <div class="sub" id="sysMeta" data-i18n="sys_connecting">Łączenie z mostkiem ESP32-S3...</div>
      </div>
      <div class="badges">
        <span id="httpBadge" class="badge warn" data-i18n="badge_connecting">Łączenie...</span>
        <span id="usbBadge" class="badge err" data-i18n="usb_offline_badge">USB: Offline</span>
        <span id="sdBadge" class="badge warn" data-i18n="sd_idle_badge">SD: Bezczynna</span>
        <span id="quickTempBadge" class="badge warn">T: -- / -- | B: -- / --</span>
        <span class="lang-switch" role="group" aria-label="Language" style="display:inline-flex;gap:4px;margin-left:4px;">
          <button type="button" class="chip active" id="langBtnPl" onclick="setLang('pl')" title="Polski">PL</button>
          <button type="button" class="chip" id="langBtnEn" onclick="setLang('en')" title="English">EN</button>
        </span>
      </div>
    </div>
    <div class="row">
      <span class="sub" data-i18n="host_lbl">Host:</span>
      <input id="hostInput" type="text" class="grow" placeholder="http://ender3v2.local" value="http://ender3v2.local">
      <button class="chip" onclick="setHostPreset('http://ender3v2.local')">ender3v2.local</button>
      <button class="chip" onclick="setHostPreset('http://192.168.0.205')">192.168.0.205</button>
      <button onclick="saveHost()" data-i18n="btn_save_connect">Zapisz i połącz</button>
      <button class="chip" id="connOptsBtn" onclick="toggleConnOpts()">Opcje ▾</button>
      <button class="sec" onclick="postAction('refresh')" data-i18n="btn_refresh">Odśwież</button>
      <button class="sec" onclick="execCmd('G28')">G28</button>
      <button class="sec" onclick="execCmd('M84')">M84</button>
      <button class="warn" onclick="execCmd('C108')">C108</button>
      <button class="danger" onclick="sendPreset(0, 0)" data-i18n="btn_stop_heat">Stop Grzania</button>
    </div>
    <div id="connOptsWrap" style="display:none; margin-top:8px; padding-top:8px; border-top:1px solid var(--card-border);">
      <div class="row">
        <span class="sub" data-i18n="lbl_fallback_http">Fallback HTTP:</span>
        <input id="fallbackHostInput" type="text" class="grow" data-i18n-placeholder="ph_fallback_host" placeholder="opcjonalnie, np. http://192.168.0.205 (puste = wyłącz)" value="http://192.168.0.205">
        <span class="sub" data-i18n="lbl_poll_interval">Odświeżanie (s):</span>
        <input id="pollIntervalInput" type="number" class="num-in" min="1" max="10" step="0.5" value="2">
        <button onclick="saveHost()" data-i18n="btn_apply_opts">Zastosuj opcje</button>
      </div>
      <div class="sub" style="margin-top:4px;" data-i18n-html="hint_custom_host">Własny host spoza <code>ender3v2.local</code> / <code>192.168.0.205</code> wymaga też dopisania w <code>orca.request_permissions(network=[...])</code>.</div>
    </div>
    <progress id="sdProg" value="0" max="100"></progress>
    <div id="calibBar" class="calib-bar">
      <span id="calibStepText" data-i18n="calib_in_progress">Kalibracja w toku...</span>
      <button class="warn" onclick="execCmd('C108')" data-i18n="btn_send_c108">Wyślij C108</button>
    </div>
    <div id="statusBanner" class="banner info">
      <span id="statusBannerText"></span>
      <button type="button" class="banner-close" onclick="dismissBanner()" data-i18n-title="btn_hide_banner" title="Ukryj komunikat" aria-label="Ukryj komunikat">&times;</button>
    </div>
  </div>

  <div class="tabs">
    <button class="tab-btn active" id="tabBtn-main" onclick="switchTab('main')" data-i18n="tab_main">Sterowanie i Wykres</button>
    <button class="tab-btn" id="tabBtn-level" onclick="switchTab('level')" data-i18n="tab_level">Poziomowanie i Sonda</button>
    <button class="tab-btn" id="tabBtn-thermal" onclick="switchTab('thermal')" data-i18n="tab_thermal">Termika (MPC &amp; PID)</button>
    <button class="tab-btn" id="tabBtn-kinematics" onclick="switchTab('kinematics')" data-i18n="tab_kinematics">Kinematyka (C100–C125)</button>
    <button class="tab-btn" id="tabBtn-lcd" onclick="switchTab('lcd')" data-i18n="tab_lcd">Motywy LCD (C11)</button>
    <button class="tab-btn" id="tabBtn-sd" onclick="switchTab('sd')" data-i18n="tab_sd">Karta SD</button>
    <button class="tab-btn" id="tabBtn-slicing" onclick="switchTab('slicing')" data-i18n="tab_slicing">Slicing i Miniatury</button>
    <button class="tab-btn" id="tabBtn-console" onclick="switchTab('console')" data-i18n="tab_console">Konsola i Backup C10</button>
  </div>

  <!-- TAB 1: STEROWANIE I WYKRES -->
  <div id="tab-main" class="tab-panel active">
    <div class="grid-2">
      <div class="card">
        <div class="section-title" data-i18n="hdr_hotend">Dysza (Hotend)</div>
        <div class="temp-val" id="hotendActual">--.- &deg;C</div>
        <div class="sub" id="hotendTarget">Cel: -- &deg;C</div>
        <div class="row">
          <input id="hotendIn" type="number" min="0" max="275" step="1" class="num-in" placeholder="205">
          <button onclick="setSingleTemp('hotend')" data-i18n="btn_set_hotend">Ustaw dyszę</button>
          <button class="sec" onclick="sendPreset(0, null)">OFF</button>
        </div>
      </div>
      <div class="card">
        <div class="section-title" data-i18n="hdr_bed">Stół (Bed)</div>
        <div class="temp-val" id="bedActual">--.- &deg;C</div>
        <div class="sub" id="bedTarget">Cel: -- &deg;C</div>
        <div class="row">
          <input id="bedIn" type="number" min="0" max="110" step="1" class="num-in" placeholder="60">
          <button onclick="setSingleTemp('bed')" data-i18n="btn_set_bed">Ustaw stół</button>
          <button class="sec" onclick="sendPreset(null, 0)">OFF</button>
        </div>
      </div>
    </div>

    <div class="card">
      <div class="header-top">
        <div>
          <div class="section-title" style="margin:0;" data-i18n="hdr_temp_chart">Wykres temperatury i nastawy (Setpoint)</div>
          <div class="sub" data-i18n-html="sub_temp_chart">Dysza: pomarańczowy ciągły / przerywany cel &bull; Stół: niebieski ciągły / przerywany cel</div>
        </div>
        <div class="row" style="margin-top:0;">
          <button class="chip active" id="win5" onclick="setChartWindow(5)">5 min</button>
          <button class="chip" id="win15" onclick="setChartWindow(15)">15 min</button>
          <button class="chip" id="win30" onclick="setChartWindow(30)">30 min</button>
          <label class="chk">
            <input id="chartAutoScale" type="checkbox" checked onchange="drawTempChart()">
            <span data-i18n="chk_auto_y">Auto skala Y</span>
          </label>
          <button class="sec" onclick="clearTempHistory()" data-i18n="btn_clear">Wyczyść</button>
        </div>
      </div>
      <div class="canvas-wrap">
        <canvas id="tempCanvas" height="220"></canvas>
        <div id="tempTooltip" class="tooltip"></div>
      </div>
    </div>

    <div class="grid-2">
      <div class="card">
        <div class="header-top">
          <div class="section-title" style="margin:0;" data-i18n="hdr_presets">Presety grzania filamentów</div>
          <button class="chip" onclick="togglePresetEditor()" data-i18n="btn_edit_presets">Edytuj presety</button>
        </div>
        <div id="presetButtonsRow" class="row"></div>
        <div class="sub" style="margin-top:8px;" data-i18n="hint_ptfe_260">Uwaga: dla fabrycznego łącznika PTFE nie przekraczaj 260&deg;C.</div>

        <div id="presetEditorBox" class="subcard" style="display:none;">
          <div class="section-title" data-i18n="hdr_preset_editor">Edytor presetów (zapis w konfiguracji pluginu OrcaSlicer)</div>
          <div id="presetEditorRows"></div>
          <div class="row">
            <button class="chip" onclick="addPresetRow()" data-i18n="btn_add_preset">+ Dodaj preset</button>
            <button class="ok-btn" onclick="savePresets()" data-i18n="btn_save_presets">Zapisz presety</button>
            <button class="sec" onclick="resetPresets()" data-i18n="btn_reset_presets">Przywróć domyślne</button>
          </div>
        </div>
      </div>

      <div class="card">
        <div class="section-title" data-i18n="hdr_quick_actions">Szybkie akcje drukarki (MRiscoC)</div>
        <div class="row">
          <button onclick="execCmd('G28')">Home All (G28)</button>
          <button class="sec" onclick="execCmd('M84')" data-i18n="btn_motors_off">Silniki OFF (M84)</button>
          <button class="sec" onclick="execCmd('M115')">Info FW (M115)</button>
          <button class="sec" onclick="syncM503(true)" data-i18n="btn_fetch_m503_mesh">Pobierz M503 + Siatkę</button>
          <button class="warn" onclick="execCmd('C108')" data-i18n="btn_dismiss_lcd">Zamknij LCD (C108)</button>
        </div>
        <div class="sub" id="execStateText" style="margin-top:8px;" data-i18n="exec_ready_hint">Gotowy. Transakcje /api/bridge/exec obsługują długie operacje do 600 s.</div>
      </div>
    </div>
  </div>

  <!-- TAB 2: POZIOMOWANIE I SONDA -->
  <div id="tab-level" class="tab-panel">
    <div class="card">
      <div class="header-top">
        <div>
          <div class="section-title" style="margin:0;" data-i18n="hdr_lvl_sync">Synchronizacja nastaw poziomowania MRiscoC (UBL + BLTouch)</div>
          <div class="sub" id="lvlMetaText" data-i18n="sub_lvl_sync">Kliknij „Pobierz z M503”, aby wczytać bieżące parametry C29, M851, C851 oraz siatkę M420 V.</div>
        </div>
        <div class="row" style="margin-top:0;">
          <button onclick="syncM503(true)" data-i18n="btn_fetch_m503_m420">Pobierz z M503 + M420 V</button>
          <button class="sec" onclick="loadMeshOnly()" data-i18n="btn_refresh_m420">Odśwież M420 V</button>
          <button class="warn" onclick="execCmd('C108')">C108 (LCD)</button>
        </div>
      </div>
    </div>

    <!-- AUTO BUILD MESH -->
    <div class="card">
      <div class="header-top">
        <div>
          <div class="section-title" style="margin:0;">Auto Build Mesh &mdash; UBL (C29 + G29 P1 / P3 + M420)</div>
          <div class="sub" data-i18n="sub_auto_build_mesh">Konfiguracja siatki pomiarowej, budowanie UBL i wizualizacja topografii Z stołu.</div>
        </div>
        <div class="badges">
          <span id="meshStatusBadge" class="badge warn" data-i18n="badge_mesh_none">Siatka niepobrana</span>
        </div>
      </div>

      <div class="grid-params">
        <div class="field"><label data-i18n="lbl_c29_l">Lewy L (C29 L)</label><input id="c29L" type="number" step="1" value="26"></div>
        <div class="field"><label data-i18n="lbl_c29_r">Prawy R (C29 R)</label><input id="c29R" type="number" step="1" value="204"></div>
        <div class="field"><label data-i18n="lbl_c29_f">Przód F (C29 F)</label><input id="c29F" type="number" step="1" value="26"></div>
        <div class="field"><label data-i18n="lbl_c29_b">Tył B (C29 B)</label><input id="c29B" type="number" step="1" value="204"></div>
        <div class="field"><label data-i18n="lbl_c29_x">Punkty X (C29 X)</label><input id="c29X" type="number" min="3" max="15" value="5"></div>
        <div class="field"><label data-i18n="lbl_c29_y">Punkty Y (C29 Y)</label><input id="c29Y" type="number" min="3" max="15" value="5"></div>
        <div class="field"><label data-i18n="lbl_c29_t">Temp. stołu T (&deg;C)</label><input id="c29T" type="number" min="0" max="110" value="50"></div>
        <div class="field"><label>Fade Z (M420 Z)</label><input id="m420Z" type="number" min="0" max="50" step="0.5" value="10"></div>
      </div>

      <div class="row">
        <label class="chk"><input id="meshApplyC29" type="checkbox" checked> <span data-i18n="chk_apply_c29">Zastosuj C29 przed G29</span></label>
        <label class="chk"><input id="meshHeatBed" type="checkbox"> <span data-i18n="chk_heat_bed">Nagrzej stół (M190 S[T])</span></label>
        <label class="chk"><input id="meshHomeFirst" type="checkbox" checked> <span data-i18n="chk_home_first">Najpierw G28</span></label>
        <label class="chk"><input id="meshSmartFill" type="checkbox" checked> Smart Fill (G29 P3)</label>
        <label class="chk"><input id="meshEnableAfter" type="checkbox" checked> <span data-i18n="chk_enable_m420">Włącz M420 S1 po zakończeniu</span></label>
        <label class="chk"><input id="meshDismissLcd" type="checkbox" checked> <span data-i18n="chk_dismiss_lcd">Zamknij podgląd LCD (C108)</span></label>
      </div>

      <div class="row">
        <button data-calib="1" onclick="buildMesh()">Auto Build Mesh (G29 P1)</button>
        <button data-calib="1" class="sec" onclick="applyC29(false)" data-i18n="btn_apply_c29_ram">Zastosuj C29 w RAM</button>
        <button data-calib="1" class="sec" onclick="loadMeshOnly()" data-i18n="btn_fetch_m420">Pobierz M420 V</button>
        <button data-calib="1" class="sec" onclick="setLeveling(true)" data-i18n="btn_enable_m420">Włącz M420 S1</button>
        <button data-calib="1" class="sec" onclick="setLeveling(false)" data-i18n="btn_disable_m420">Wyłącz M420 S0</button>
      </div>
      <div id="meshProgressText" class="sub" style="margin-top:6px;"></div>

      <div class="grid-2" style="margin-top:10px;">
        <div>
          <div class="canvas-wrap" style="margin-top:0;">
            <canvas id="meshCanvas" height="270"></canvas>
            <div id="meshTooltip" class="tooltip"></div>
          </div>
          <div id="meshStatsRow" class="stat-row"></div>
        </div>
        <div>
          <div class="section-title" data-i18n-html="hdr_mesh_table">Tabela wysokości Z (mm) &mdash; wiersze od tyłu (B) do przodu (F)</div>
          <div id="meshTableWrap" class="sub" data-i18n="sub_mesh_table_empty">Kliknij „Pobierz M420 V” lub zbuduj nową siatkę.</div>
        </div>
      </div>

      <div class="eeprom-box">
        <div>
          <strong data-i18n="lbl_printer_mem">Pamięć drukarki (wybór użytkownika):</strong>
          <span class="sub" data-i18n="sub_mesh_ram_slot">Nowa siatka pozostaje najpierw tylko w RAM. Zapisz wybranym slotem (0..6):</span>
        </div>
        <div class="row" style="margin-top:0;">
          <label class="sub">Slot:</label>
          <select id="meshSlotSelect">
            <option value="0">Slot 0</option>
            <option value="1">Slot 1</option>
            <option value="2">Slot 2</option>
            <option value="3">Slot 3</option>
            <option value="4">Slot 4</option>
            <option value="5">Slot 5</option>
            <option value="6">Slot 6</option>
          </select>
          <button data-calib="1" class="sec" onclick="saveMeshSlot(false)" data-i18n="btn_save_slot">Zapisz slot (G29 S)</button>
          <button data-calib="1" class="warn" onclick="saveMeshSlot(true)" data-i18n="btn_save_slot_eeprom">Zapisz do EEPROM (G29 S + M500)</button>
        </div>
      </div>
    </div>

    <div class="grid-2">
      <!-- BED TRAMMING -->
      <div class="card">
        <div class="header-top">
          <div class="section-title" style="margin:0;" data-i18n="hdr_bed_tramming">Bed Tramming (Poziomowanie narożników)</div>
          <span id="tramRangeBadge" class="badge warn" data-i18n="badge_no_meas">Brak pomiaru</span>
        </div>
        <div class="sub" style="margin-top:4px;" data-i18n-html="sub_bed_tramming">Używa marginesów L/R/F/B z pola C29. <b>Pomiar 4× G30</b> wysyła wyniki do pluginu (wykres + kierunek pokręteł), a <b>C35</b> otwiera kreator bezpośrednio na LCD.</div>
        <div class="row">
          <label class="chk"><input id="tramApplyC29" type="checkbox"> <span data-i18n="chk_tram_c29">Wyślij C29 L/R/F/B najpierw</span></label>
          <label class="chk"><input id="tramHomeFirst" type="checkbox" checked> <span data-i18n="chk_home_first">Najpierw G28</span></label>
        </div>
        <div class="row">
          <button data-calib="1" onclick="runTramming('g30')" data-i18n="btn_tram_g30">Pomiar 4 rogów + wizualizacja (G30)</button>
          <button data-calib="1" class="sec" onclick="runTramming('c35')" data-i18n="btn_tram_c35">Kreator LCD (C35)</button>
          <button class="warn" onclick="execCmd('C108')">C108 (LCD)</button>
          <button data-calib="1" class="chip" onclick="runTramming('g35')" data-i18n="btn_tram_g35">Test G35</button>
        </div>
        <div class="canvas-wrap">
          <canvas id="tramCanvas" height="210"></canvas>
        </div>
        <div class="bed-corners" id="tramCornersGrid">
          <div class="corner-box"><div class="corner-title" data-i18n="corner_bl">Tył-Lewy (BL)</div><div class="sub" id="tramValBL" data-i18n="tram_waiting">Czekam na pomiar</div></div>
          <div class="corner-box"><div class="corner-title" data-i18n="corner_br">Tył-Prawy (BR)</div><div class="sub" id="tramValBR" data-i18n="tram_waiting">Czekam na pomiar</div></div>
          <div class="corner-box"><div class="corner-title" data-i18n="corner_fl">Przód-Lewy (FL)</div><div class="sub" id="tramValFL" data-i18n="tram_waiting">Czekam na pomiar</div></div>
          <div class="corner-box"><div class="corner-title" data-i18n="corner_fr">Przód-Prawy (FR)</div><div class="sub" id="tramValFR" data-i18n="tram_waiting">Czekam na pomiar</div></div>
        </div>
        <div id="tramResultText" class="sub" style="margin-top:8px;" data-i18n="tram_result_hint">Kliknij „Pomiar 4 rogów + wizualizacja (G30)”, aby zmierzyć stół i obliczyć obrót pokręteł M4 (CW=opuść, CCW=podnieś).</div>
        <div class="sub" style="margin-top:6px; padding:6px 8px; border-left:3px solid #d97706; background:#1c1608; border-radius:4px;" data-i18n-html="tram_c35_tip">
          <b>Wskazówka C35 / AML:</b> na tym firmware wynik <b>C35</b> pojawia się wyłącznie na pasku statusu LCD (dla wykresu w pluginie użyj <b>4× G30</b>). Po wcześniejszym użyciu <b>AML</b> (Adaptive Mesh Leveling) sprawdź/zresetuj marginesy <code>C29</code> przed poziomowaniem.
        </div>
        <div class="eeprom-box">
          <span class="sub" data-i18n="lbl_save_c29_margins">Zapis marginesów C29:</span>
          <div class="row" style="margin-top:0;">
            <button data-calib="1" class="sec" onclick="applyC29(false)" data-i18n="btn_ram_only">Tylko RAM</button>
            <button data-calib="1" class="warn" onclick="applyC29(true)" data-i18n="btn_save_eeprom_m500">Zapisz EEPROM (M500)</button>
          </div>
        </div>
      </div>

      <!-- TILT MESH -->
      <div class="card">
        <div class="section-title" data-i18n="hdr_tilt_mesh">Tilt Mesh (Pochylenie aktywnej siatki G29 J)</div>
        <div class="sub" data-i18n="sub_tilt_mesh">Szybkie dopasowanie płaszczyzny zapisanej siatki przed drukiem bez pełnego sondowania 25 punktów.</div>
        <div class="grid-params">
          <div class="field">
            <label data-i18n="lbl_load_slot">Załaduj slot (G29 L)</label>
            <select id="tiltSlotSelect">
              <option value="-1" data-i18n="opt_current_ram_mesh">Aktualna siatka w RAM</option>
              <option value="0">Slot 0 (G29 L0)</option>
              <option value="1">Slot 1 (G29 L1)</option>
              <option value="2">Slot 2 (G29 L2)</option>
              <option value="3">Slot 3 (G29 L3)</option>
              <option value="4">Slot 4 (G29 L4)</option>
              <option value="5">Slot 5 (G29 L5)</option>
              <option value="6">Slot 6 (G29 L6)</option>
            </select>
          </div>
          <div class="field">
            <label data-i18n="lbl_tilt_mode">Tryb Tilt (G29 J)</label>
            <select id="tiltModeSelect">
              <option value="J" data-i18n-html="opt_tilt_j">G29 J (3 punkty &mdash; standard)</option>
              <option value="J2" data-i18n="opt_tilt_j2">G29 J2 (siatka 2x2 = 4 pkt)</option>
              <option value="J3" data-i18n="opt_tilt_j3">G29 J3 (siatka 3x3 = 9 pkt)</option>
            </select>
          </div>
        </div>
        <div class="row">
          <label class="chk"><input id="tiltHomeFirst" type="checkbox" checked> <span data-i18n="chk_home_first">Najpierw G28</span></label>
          <label class="chk"><input id="tiltEnableAfter" type="checkbox" checked> <span data-i18n="chk_tilt_m420">Włącz M420 S1 po Tilt</span></label>
        </div>
        <div class="row">
          <button data-calib="1" onclick="runTiltMesh()" data-i18n="btn_run_tilt">Wykonaj Tilt Mesh (G29 J)</button>
        </div>
        <div id="tiltDeltaWrap" class="subcard" style="display:none;">
          <div class="section-title" data-i18n="hdr_tilt_delta">Zmiana płaszczyzny po Tilt (Δ Z mm)</div>
          <div id="tiltDeltaSummary" class="sub"></div>
          <div id="tiltDeltaTableWrap"></div>
        </div>
        <div class="eeprom-box">
          <span class="sub" data-i18n="sub_tilt_ram_save">Tilt działa w RAM; zapisz zmodyfikowaną siatkę opcjonalnie:</span>
          <button data-calib="1" class="warn" onclick="saveTiltSlot()" data-i18n="btn_save_tilt_eeprom">Zapisz wynik do slotu EEPROM (G29 S + M500)</button>
        </div>
      </div>
    </div>

    <!-- PROBE TEST & BLTOUCH -->
    <div class="card">
      <div class="header-top">
        <div>
          <div class="section-title" style="margin:0;">Probe Test &amp; BLTouch (M48 + M851 / C851)</div>
          <div class="sub" data-i18n="sub_probe_test">Badanie powtarzalności sondy BLTouch oraz regulacja Z-offsetu i prędkości ProUI.</div>
        </div>
        <span id="probeQualityBadge" class="badge warn" data-i18n="badge_no_m48">Brak pomiaru M48</span>
      </div>

      <div class="grid-2" style="margin-top:8px;">
        <div class="subcard" style="margin-top:0;">
          <div class="header-top">
            <div class="section-title" style="margin:0;" data-i18n="hdr_m48_params">Parametry testu M48</div>
            <span id="probeHsBadge" class="badge warn">HS Mode: ?</span>
          </div>
          <div class="grid-params">
            <div class="field"><label data-i18n="lbl_m48_p">Próbki P (3..20)</label><input id="m48P" type="number" min="3" max="20" value="10"></div>
            <div class="field">
              <label data-i18n="lbl_m48_v" data-i18n-title="title_m48_v" title="Poziom szczegółowości odpowiedzi M48 wysyłanej po USB">Szczegóły logów (V)</label>
              <select id="m48V">
                <option value="4" selected data-i18n-html="opt_m48_v4">4 &mdash; Próbki + szczegóły (zalecane)</option>
                <option value="2" data-i18n-html="opt_m48_v2">2 &mdash; Próbki + średnia</option>
                <option value="1" data-i18n-html="opt_m48_v1">1 &mdash; Podstawowy</option>
                <option value="0" data-i18n-html="opt_m48_v0">0 &mdash; Tylko statystyka końcowa</option>
              </select>
            </div>
            <div class="field"><label data-i18n="lbl_m48_x">X (opcjonalnie)</label><input id="m48X" type="number" step="1" data-i18n-placeholder="ph_center" placeholder="środek"></div>
            <div class="field"><label data-i18n="lbl_m48_y">Y (opcjonalnie)</label><input id="m48Y" type="number" step="1" data-i18n-placeholder="ph_center" placeholder="środek"></div>
            <div class="field" data-i18n-title="title_m48_l" title="Liczba losowych odjazdów XY między pomiarami w celu wykrycia luzów pasków/wózków">
              <label data-i18n="lbl_m48_l">Ruchy XY pomiędzy (L: 0..10)</label>
              <input id="m48L" type="number" min="0" max="10" value="0">
            </div>
          </div>
          <div class="row">
            <label class="chk" data-i18n-title="title_m48_e" title="Chowa i wysuwa pin BLTouch między każdym pomiarem (koliduje z M401 S1 HS Mode)">
              <input id="m48E" type="checkbox"> <span data-i18n="chk_m48_e">Schowaj/wysuń pin pomiędzy (E)</span>
            </label>
            <label class="chk" data-i18n-title="title_m48_hs" title="Wyłącza M401 S0 przed testem M48 E i przywraca M401 S1 po jego zakończeniu">
              <input id="m48TempDisableHs" type="checkbox" checked> <span data-i18n="chk_m48_hs">Wyłącz tymczasowo HS (M401 S0) dla E</span>
            </label>
          </div>
          <div class="row">
            <label class="chk"><input id="m48HomeFirst" type="checkbox" checked> <span data-i18n="chk_home_first">Najpierw G28</span></label>
            <label class="chk"><input id="m48RestoreM420" type="checkbox"> <span data-i18n="chk_restore_m420">Przywróć M420 S1 po M48</span></label>
          </div>
          <div class="row">
            <button data-calib="1" onclick="runProbeTest()" data-i18n="btn_run_m48">Uruchom Probe Test (M48)</button>
          </div>
          <div class="sub" style="margin-top:6px;" data-i18n-html="hint_m48_params">
            <b>V</b> = ilość danych na wyjściu (V4 potrzebne do wykresu na żywo). <b>L</b> = losowe odjazdy XY między próbami (test luzów mechanicznych, 0 = w miejscu). <b>E</b> = chowanie igły po każdej próbce (wymaga wyłączonego trybu HS na czas testu).
          </div>
        </div>

        <div class="subcard" style="margin-top:0;">
          <div class="section-title" data-i18n="hdr_probe_offsets">Offset i parametry BLTouch (M851 + C851)</div>
          <div class="grid-params">
            <div class="field"><label>Z-Offset (M851 Z)</label><input id="m851Z" type="number" step="0.01" value="-2.26"></div>
            <div class="field"><label>X-Offset (M851 X)</label><input id="m851X" type="number" step="0.1" value="-44.0"></div>
            <div class="field"><label>Y-Offset (M851 Y)</label><input id="m851Y" type="number" step="0.1" value="-6.0"></div>
            <div class="field"><label data-i18n="lbl_c851_s">Prędkość Z (C851 S)</label><input id="c851S" type="number" min="60" max="1500" step="10" value="480"></div>
            <div class="field"><label>Multi-Probe (C851 M)</label><input id="c851M" type="number" min="0" max="5" step="1" value="0"></div>
            <div class="field"><label>Z-Fix (C851 F)</label><input id="c851F" type="number" step="0.0001" value="0"></div>
          </div>
          <div class="eeprom-box">
            <span class="sub" data-i18n="lbl_apply_offsets">Zastosuj offsety:</span>
            <div class="row" style="margin-top:0;">
              <button data-calib="1" class="sec" onclick="applyProbeOffset(false)" data-i18n="btn_ram_only">Tylko RAM</button>
              <button data-calib="1" class="warn" onclick="applyProbeOffset(true)" data-i18n="btn_save_eeprom_m500">Zapisz EEPROM (M500)</button>
            </div>
          </div>
        </div>
      </div>

      <div class="subcard" style="margin-top:10px;">
        <div class="header-top">
          <strong id="probeCountText" data-i18n="probe_count_init">Wykonane pomiary: 0 / 0</strong>
          <span id="probeLastSampleText" class="sub" data-i18n="probe_wait_init">Oczekiwanie na uruchomienie M48</span>
        </div>
        <progress id="probeProgressBar" value="0" max="10" style="display:block;margin-top:6px;"></progress>
      </div>
      <div class="canvas-wrap">
        <canvas id="probeCanvas" height="190"></canvas>
      </div>
      <div id="probeStatsRow" class="stat-row"></div>
    </div>
  </div>

  <!-- TAB 3: TERMIKA MPC I BED PID -->
  <div id="tab-thermal" class="tab-panel">
    <div class="grid-2">
      <!-- MPC -->
      <div class="card">
        <div class="header-top">
          <div>
            <div class="section-title" style="margin:0;">MPC Settings &mdash; Hotend (M306)</div>
            <div class="sub" data-i18n="sub_mpc">Model Predictive Control dla głowicy drukującej (E0).</div>
          </div>
          <button class="chip" onclick="syncM503(false)" data-i18n="btn_read_m503">Odczytaj M503</button>
        </div>

        <div class="grid-params">
          <div class="field"><label data-i18n="lbl_mpc_p">P (Moc grzałki W)</label><input id="mpcP" type="number" step="0.01" value="40.00"></div>
          <div class="field"><label data-i18n="lbl_mpc_c">C (Pojemność J/K)</label><input id="mpcC" type="number" step="0.01" value="13.27"></div>
          <div class="field"><label data-i18n="lbl_mpc_r">R (Czujnik)</label><input id="mpcR" type="number" step="0.0001" value="1.0633"></div>
          <div class="field"><label data-i18n="lbl_mpc_a">A (Otoczenie)</label><input id="mpcA" type="number" step="0.0001" value="0.0918"></div>
          <div class="field"><label data-i18n="lbl_mpc_f">F (Wentylator)</label><input id="mpcF" type="number" step="0.0001" value="0.1008"></div>
          <div class="field"><label data-i18n="lbl_mpc_h">H (Filament)</label><input id="mpcH" type="number" step="0.0001" value="0.0056"></div>
        </div>

        <div class="subcard">
          <div class="section-title">Autotune MPC (M306 T)</div>
          <div class="row" style="margin-top:4px;">
            <label class="sub" data-i18n-html="lbl_target_temp_s">Temp. docelowa S (&deg;C):</label>
            <input id="mpcTuneTemp" type="number" min="150" max="275" value="200" class="num-in">
            <button data-calib="1" onclick="runMpcAutotune()" data-i18n="btn_run_mpc">Uruchom M306 T</button>
          </div>
          <div id="mpcPhaseText" class="sub" style="margin-top:6px;" data-i18n-html="mpc_ready_hint">Gotowy do autotune MPC (M306 T). Limit czasu: 20 min. PTFE max 260&deg;C.</div>
          <div class="canvas-wrap">
            <canvas id="mpcCanvas" height="180"></canvas>
          </div>
          <div id="mpcCompareWrap" style="margin-top:8px;"></div>
        </div>

        <div class="eeprom-box">
          <span class="sub" data-i18n="lbl_save_mpc_choice">Wybór zapisu parametrów MPC:</span>
          <div class="row" style="margin-top:0;">
            <button data-calib="1" class="sec" onclick="applyMpc(false)" data-i18n="btn_apply_ram_m306">Zastosuj w RAM (M306)</button>
            <button data-calib="1" class="warn" onclick="applyMpc(true)" data-i18n="btn_save_eeprom_m306">Zapisz EEPROM (M306 + M500)</button>
          </div>
        </div>
      </div>

      <!-- BED PID -->
      <div class="card">
        <div class="header-top">
          <div>
            <div class="section-title" style="margin:0;" data-i18n-html="hdr_bed_pid">Bed PID Settings &mdash; Stół (M304 / M303)</div>
            <div class="sub" data-i18n="sub_bed_pid">Strojenie regulatora PID grzałki stołu (E-1).</div>
          </div>
          <button class="chip" onclick="syncM503(false)" data-i18n="btn_read_m503">Odczytaj M503</button>
        </div>

        <div class="grid-params">
          <div class="field"><label>P (Kp)</label><input id="pidP" type="number" step="0.01" value="105.60"></div>
          <div class="field"><label>I (Ki)</label><input id="pidI" type="number" step="0.01" value="20.00"></div>
          <div class="field"><label>D (Kd)</label><input id="pidD" type="number" step="0.01" value="371.70"></div>
        </div>

        <div class="subcard">
          <div class="section-title">Autotune Bed PID (M303 E-1)</div>
          <div class="row" style="margin-top:4px;">
            <label class="sub" data-i18n-html="lbl_pid_temp_s">Temp. S (&deg;C):</label>
            <input id="pidTuneTemp" type="number" min="35" max="105" value="60" class="num-in">
            <label class="sub" data-i18n="lbl_pid_cycles">Cykle C:</label>
            <input id="pidTuneCycles" type="number" min="3" max="10" value="5" class="num-in">
            <button data-calib="1" onclick="runPidAutotune()" data-i18n="btn_run_pid">Uruchom M303 E-1</button>
          </div>
          <div class="row" style="justify-content:space-between;margin-top:6px;">
            <strong id="pidCycleText" data-i18n="pid_cycle_init">Cykl: 0 / 5</strong>
            <span id="pidLiveInfo" class="sub" data-i18n="pid_ready_hint">Gotowy (limit czasu: 20 min)</span>
          </div>
          <progress id="pidProgressBar" value="0" max="5" style="display:block;margin-top:5px;"></progress>
          <div class="canvas-wrap">
            <canvas id="pidCanvas" height="180"></canvas>
          </div>
          <div id="pidCompareWrap" style="margin-top:8px;"></div>
        </div>

        <div class="eeprom-box">
          <span class="sub" data-i18n="lbl_save_pid_choice">Wybór zapisu parametrów Bed PID:</span>
          <div class="row" style="margin-top:0;">
            <button data-calib="1" class="sec" onclick="applyPid(false)" data-i18n="btn_apply_ram_m304">Zastosuj w RAM (M304)</button>
            <button data-calib="1" class="warn" onclick="applyPid(true)" data-i18n="btn_save_eeprom_m304">Zapisz EEPROM (M304 + M500)</button>
          </div>
        </div>
      </div>
    </div>

    <div class="card">
      <div class="header-top">
        <div>
          <div class="section-title" style="margin:0;" data-i18n-html="hdr_c104">Maksymalna temperatura hotendu (C104 U1 T_ &mdash; Zaawansowane)</div>
          <div class="sub" data-i18n-html="sub_c104">Domyślnie ukryte dla ochrony łącznika PTFE przed przegrzaniem (&gt; 260&deg;C wymaga hotendu all-metal).</div>
        </div>
        <label class="chk">
          <input id="c104UnlockToggle" type="checkbox" onchange="toggleC104Panel()">
          <span data-i18n="chk_show_c104">Pokaż zaawansowane C104 U1 T_</span>
        </label>
      </div>
      <div id="c104Panel" style="display:none; margin-top:10px; padding-top:10px; border-top:1px solid var(--card-border);">
        <div class="sub" style="padding:7px 9px; border-left:3px solid #ef4444; background:#230d12; color:#fecaca; border-radius:4px; margin-bottom:8px;" data-i18n-html="warn_c104_ptfe">
          <b>Uwaga termiczna (PTFE):</b> fabryczny łącznik PTFE na Ender 3 V2 ulega degradacji powyżej <b>260&deg;C</b> (uwolnienie toksycznych oparów i zatkanie dyszy). Ustawienie limitu &gt; 260&deg;C jest bezpieczne wyłącznie z łącznikiem <b>All-Metal / Bi-Metal</b>.
        </div>
        <div class="row">
          <label class="sub" data-i18n-html="lbl_c104_limit">Limit max. hotendu (C104 T, &deg;C):</label>
          <input id="c104T" type="number" min="200" max="320" step="5" value="275" class="num-in">
          <label class="chk">
            <input id="c104ConfirmPtfe" type="checkbox">
            <span data-i18n-html="chk_confirm_ptfe">Potwierdzam bezpieczną konfigurację (All-Metal jeśli &gt; 260&deg;C)</span>
          </label>
        </div>
        <div class="eeprom-box">
          <span class="sub" data-i18n="lbl_save_c104_choice">Wybór zapisu C104:</span>
          <div class="row" style="margin-top:0;">
            <button data-calib="1" class="sec" onclick="applyC104(false)" data-i18n="btn_apply_ram_c104">Zastosuj w RAM (C104 U1 T)</button>
            <button data-calib="1" class="warn" onclick="applyC104(true)" data-i18n="btn_save_eeprom_c104">Zapisz EEPROM (C104 U1 T + M500)</button>
          </div>
        </div>
      </div>
    </div>
  </div>

  <!-- TAB 4: KINEMATYKA I PARKOWANIE C100-C125 -->
  <div id="tab-kinematics" class="tab-panel">
    <div class="card">
      <div class="header-top">
        <div>
          <div class="section-title" style="margin:0;" data-i18n="hdr_kinematics">Bezpieczny Konfigurator Kinematyki (C100–C102) i Parkowania (C125 / G27)</div>
          <div class="sub" data-i18n-html="sub_kinematics">Przed zmianą limitów wykonaj kopię <b>C10</b> z M503. Brak automatycznego <code>M500</code> — testuj nowe granice najpierw w RAM przy niskiej prędkości z ręką przy wyłączniku 24V.</div>
        </div>
        <div class="badges">
          <span id="kinEnvelopeBadge" class="badge ok">Stół: 230×230 | Fiz.: 248×231×250</span>
        </div>
      </div>
      <div class="row">
        <button data-calib="1" onclick="syncM503(false)" data-i18n="btn_read_printer_m503">Odczytaj z drukarki (M503)</button>
        <button data-calib="1" class="sec" onclick="exportC10AndSwitch()" data-i18n="btn_gen_c10_m503">Generuj kopię C10 z M503</button>
        <button class="warn" onclick="execCmd('C108')">C108 (LCD)</button>
        <button class="chip" onclick="resetDefaultEnder3V2Kin()" data-i18n="btn_default_e3v2_kin">Wstaw fabryczne E3V2 (230 / 248)</button>
      </div>
    </div>

    <div class="grid-2">
      <div class="card">
        <div class="section-title" data-i18n="hdr_kin_bounds">Granice fizyczne (C100, C101) i rozmiar stołu (C102)</div>
        <div class="sub" data-i18n-html="sub_kin_bounds">Relacje obowiązkowe: <code>C100 Min &lt; Stół C102 ≤ C101 Max</code>. Uwaga: MRiscoC w M503 często pomija <code>Z</code> w <code>C100</code> — puste pole oznacza brak wysyłania <code>Z</code>.</div>
        <div class="grid-params">
          <div class="field"><label>Min X (C100 X)</label><input id="c100X" type="number" step="0.5" value="0" oninput="updateKinPreview()"></div>
          <div class="field"><label>Min Y (C100 Y)</label><input id="c100Y" type="number" step="0.5" value="0" oninput="updateKinPreview()"></div>
          <div class="field"><label data-i18n="lbl_min_z_opt">Min Z opcj. (C100 Z)</label><input id="c100Z" type="number" step="0.5" data-i18n-placeholder="ph_empty_no_z" placeholder="puste = bez Z" oninput="updateKinPreview()"></div>
          <div class="field"><label>Max X (C101 X)</label><input id="c101X" type="number" step="0.5" value="248" oninput="updateKinPreview()"></div>
          <div class="field"><label>Max Y (C101 Y)</label><input id="c101Y" type="number" step="0.5" value="231" oninput="updateKinPreview()"></div>
          <div class="field"><label>Max Z Dual-Z (C101 Z)</label><input id="c101Z" type="number" step="0.5" value="250" oninput="updateKinPreview()"></div>
          <div class="field"><label data-i18n="lbl_bed_x">Stół roboczy X (C102 X)</label><input id="c102X" type="number" step="0.5" value="230" oninput="updateKinPreview()"></div>
          <div class="field"><label data-i18n="lbl_bed_y">Stół roboczy Y (C102 Y)</label><input id="c102Y" type="number" step="0.5" value="230" oninput="updateKinPreview()"></div>
        </div>
        <div id="kinValidationMsg" class="sub" style="margin-top:8px;" data-i18n="kin_checking">Sprawdzanie relacji kinematycznych...</div>
        <div class="eeprom-box">
          <span class="sub" data-i18n="lbl_apply_kin">Zastosuj C100–C102:</span>
          <div class="row" style="margin-top:0;">
            <button data-calib="1" class="sec" onclick="applyKinematics(false)" data-i18n="btn_ram_kin">Tylko RAM (C100–C102)</button>
            <button data-calib="1" class="warn" onclick="applyKinematics(true)" data-i18n="btn_save_eeprom_m500">Zapisz EEPROM (M500)</button>
          </div>
        </div>
      </div>

      <div class="card">
        <div class="section-title" data-i18n="hdr_park">Punkt parkowania głowicy (C125 + G27 P2)</div>
        <div class="sub" data-i18n-html="sub_park">Punkt parkowania musi mieścić się w granicach <code>C100..C101</code>. Przed <code>G27 P2</code> zawsze wymagane jest wcześniejsze bazowanie <code>G28</code> (ochrona przed błędem „Head cannot be parked”).</div>
        <div class="grid-params">
          <div class="field"><label>Park X (C125 X)</label><input id="c125X" type="number" step="0.5" value="240" oninput="updateKinPreview()"></div>
          <div class="field"><label>Park Y (C125 Y)</label><input id="c125Y" type="number" step="0.5" value="221" oninput="updateKinPreview()"></div>
          <div class="field"><label>Park Z (C125 Z)</label><input id="c125Z" type="number" step="0.5" value="20" oninput="updateKinPreview()"></div>
        </div>
        <div class="row">
          <label class="chk"><input id="parkApplyC125" type="checkbox" checked> <span data-i18n="chk_park_c125">Wyślij C125 w RAM przed testem</span></label>
          <label class="chk"><input id="parkHomeFirst" type="checkbox" checked> <span data-i18n="chk_park_g28">Najpierw G28 (ochrona G27 P2)</span></label>
        </div>
        <div class="row">
          <button data-calib="1" onclick="testParkHead()" data-i18n="btn_test_park">Testuj Parkowanie (G27 P2)</button>
        </div>
        <div class="canvas-wrap">
          <canvas id="kinEnvelopeCanvas" height="205"></canvas>
        </div>
        <div class="eeprom-box">
          <span class="sub" data-i18n="lbl_apply_c125">Zastosuj C125:</span>
          <div class="row" style="margin-top:0;">
            <button data-calib="1" class="sec" onclick="applyParkSettings(false)" data-i18n="btn_ram_c125">Tylko RAM (C125)</button>
            <button data-calib="1" class="warn" onclick="applyParkSettings(true)" data-i18n="btn_save_eeprom_m500">Zapisz EEPROM (M500)</button>
          </div>
        </div>
      </div>
    </div>
  </div>

  <!-- TAB 5: MOTYWY LCD C11 -->
  <div id="tab-lcd" class="tab-panel">
    <div class="card">
      <div class="header-top">
        <div>
          <div class="section-title" style="margin:0;" data-i18n="hdr_lcd_themes">Motywy kolorystyczne ekranu LCD MRiscoC (C11)</div>
          <div class="sub" data-i18n="sub_lcd_themes">Zakresy sprzętowe ekranu DWIN: R (0..31), G (0..63), B (0..31). Zmiany można od razu wyświetlić na żywo na ekranie drukarki.</div>
        </div>
        <div class="row" style="margin-top:0;">
          <select id="lcdPresetSelect"></select>
          <button class="sec" onclick="loadSelectedLcdPreset()" data-i18n="btn_load_palette">Załaduj paletę</button>
        </div>
      </div>

      <div class="lcd-layout" style="margin-top:12px;">
        <div>
          <div class="section-title" data-i18n="hdr_lcd_preview">Podgląd ekranu LCD Ender 3 V2</div>
          <div class="canvas-wrap" style="margin-top:0;">
            <canvas id="lcdPreviewCanvas" height="390"></canvas>
          </div>
        </div>
        <div>
          <div class="section-title" data-i18n="hdr_lcd_elements">Elementy interfejsu (C11 E2..E19)</div>
          <div id="lcdElementsList" class="lcd-list"></div>
        </div>
      </div>

      <div class="eeprom-box">
        <span class="sub" data-i18n="lbl_apply_c11">Zastosowanie motywu C11 na drukarce:</span>
        <div class="row" style="margin-top:0;">
          <button class="sec" onclick="saveLcdThemeConfig()" data-i18n="btn_save_in_plugin">Zapisz w pluginie</button>
          <button data-calib="1" onclick="applyLcdTheme(false)" data-i18n="btn_send_lcd_live">Wyślij na żywo na LCD (RAM)</button>
          <button data-calib="1" class="warn" onclick="applyLcdTheme(true)" data-i18n="btn_send_lcd_eeprom">Wyślij + zapisz w EEPROM (M500)</button>
          <button class="sec" onclick="exportC11Theme()" data-i18n="btn_gen_gco">Generuj skrypt .gco</button>
        </div>
      </div>

      <div id="c11ExportWrap" class="subcard" style="display:none;">
        <div class="header-top">
          <div class="section-title" style="margin:0;" data-i18n="hdr_c11_script">Skrypt motywu C10 / C11 (.gcode / .gco)</div>
          <div class="row" style="margin-top:0;">
            <button class="sec" onclick="copyC11()" data-i18n="btn_copy">Kopiuj</button>
            <button class="sec" onclick="downloadC11()" data-i18n="btn_download_c11">Pobierz theme_c11.gco</button>
          </div>
        </div>
        <textarea id="c11Box" readonly style="margin-top:8px;"></textarea>
      </div>
    </div>
  </div>

  <!-- TAB 6: KARTA SD DRUKARKI -->
  <div id="tab-sd" class="tab-panel">
    <div class="card">
      <div class="header-top">
        <div>
          <div class="section-title" style="margin:0;" data-i18n="hdr_sd_files">Pliki na karcie SD drukarki (M20 L / M23+M24 / M30 / M524)</div>
          <div class="sub" data-i18n-html="sub_sd_files">Wyświetlane są pliki <code>.gcode</code> i <code>.gco</code> (również z podkatalogów projektów, z pominięciem plików ukrytych macOS).</div>
        </div>
        <div class="row" style="margin-top:0;">
          <button id="sdRefreshBtn" onclick="refreshSdFiles(true)" data-i18n="btn_sd_refresh">Odśwież (M20 L)</button>
          <button id="sdCancelBtn" class="danger" onclick="cancelSdPrint()" data-i18n="btn_sd_cancel">Anuluj druk (M524)</button>
        </div>
      </div>

      <div class="row" style="margin-top:10px;">
        <input id="sdSearchInput" type="text" class="grow" data-i18n-placeholder="ph_sd_search" placeholder="Filtruj po nazwie pliku lub folderu..." oninput="renderSdFilesTable()">
        <select id="sdFolderSelect" onchange="renderSdFilesTable()" style="min-width:190px;">
          <option value="__all__" data-i18n="opt_all_folders">Wszystkie foldery</option>
        </select>
      </div>

      <div class="stat-row" id="sdStatsRow">
        <span class="stat-pill" id="sdCountPill">Pliki SD: --</span>
        <span class="stat-pill" id="sdMediaPill">Karta SD: --</span>
        <span class="stat-pill" id="sdSpoolPill" data-i18n-html="pill_spool">Bufor hybrydowy: PSRAM &le; 6 MB | LittleFS &gt; 6 MB</span>
        <span class="stat-pill" id="sdBftPill">Transfer SD: sprawdzanie BFT (M28 B1)...</span>
      </div>

      <div id="sdWarnBox" class="warn-box" style="display:none;"></div>

      <div style="overflow-x:auto; max-height:360px; overflow-y:auto;">
        <table class="sd-table">
          <thead>
            <tr>
              <th data-i18n="th_gcode_file">Plik G-code</th>
              <th data-i18n="th_folder">Folder</th>
              <th data-i18n="th_short_path">Ścieżka 8.3 (Marlin)</th>
              <th style="text-align:right;" data-i18n="th_size">Rozmiar</th>
              <th style="text-align:right;" data-i18n="th_actions">Akcje</th>
            </tr>
          </thead>
          <tbody id="sdTableBody">
            <tr><td colspan="5" class="sub" data-i18n="sd_table_empty_init">Kliknij „Odśwież (M20 L)”, aby pobrać listę plików z karty SD drukarki.</td></tr>
          </tbody>
        </table>
      </div>
    </div>
  </div>

  <!-- TAB 7: KONSOLA I BACKUP -->
  <div id="tab-console" class="tab-panel">
    <div class="card">
      <div class="header-top" style="margin-bottom:8px;">
        <div class="section-title" style="margin:0;" data-i18n="hdr_console">Konsola szeregowa (G / M / T / C)</div>
        <div class="row" style="margin-top:0;">
          <button class="chip" onclick="execCmd('M115')">M115</button>
          <button class="chip" onclick="execCmd('M503')">M503</button>
          <button class="chip" onclick="execCmd('M420 V')">M420 V</button>
          <button class="chip" onclick="execCmd('M114')">M114</button>
          <button class="chip" onclick="execCmd('C108')">C108</button>
          <label class="chk">
            <input id="filterTempChk" type="checkbox" checked onchange="toggleTempFilter()">
            <span data-i18n="chk_hide_m105">Ukryj cykliczne M105</span>
          </label>
          <label class="chk">
            <input id="autoScrollChk" type="checkbox" checked>
            Auto-scroll
          </label>
          <button class="sec" onclick="clearConsoleView()" data-i18n="btn_clear_view">Wyczyść widok</button>
        </div>
      </div>

      <div id="consoleBox" class="console-box"></div>

      <div class="row">
        <input id="cmdInput" type="text" class="grow" data-i18n-placeholder="ph_cmd_input" placeholder="Wpisz komendę G, M, T lub C (np. G28, M503, M420 V, C108)">
        <button id="sendCmdBtn" onclick="sendConsoleCmd()" data-i18n="btn_send_exec">Wyślij (exec)</button>
      </div>
      <div id="cmdError" class="sub" style="color:var(--err-fg);margin-top:4px;min-height:16px;"></div>
    </div>

    <div class="card">
      <div class="header-top">
        <div>
          <div class="section-title" style="margin:0;" data-i18n="hdr_c10_backup">Backup konfiguracji EEPROM (C10 .gco) i ręczny zapis M500</div>
          <div class="sub" data-i18n="sub_c10_backup">Pliki .gco zaczynające się od „C10 ” służą do łatwego przywracania nastaw z karty SD w MRiscoC.</div>
        </div>
        <div class="row" style="margin-top:0;">
          <button data-calib="1" onclick="exportC10()" data-i18n="btn_gen_c10">Generuj backup C10 z M503</button>
          <button class="sec" onclick="copyC10()" data-i18n="btn_copy_clip">Kopiuj do schowka</button>
          <button class="sec" onclick="downloadC10()" data-i18n="btn_download_gco">Pobierz .gco</button>
          <button data-calib="1" class="danger" onclick="confirmSaveEeprom()" data-i18n="btn_save_ram_eeprom">Zapisz cały RAM do EEPROM (M500)</button>
        </div>
      </div>
      <div style="margin-top:10px;">
        <textarea id="c10Box" readonly data-i18n-placeholder="ph_c10_box" placeholder="Kliknij „Generuj backup C10 z M503”, aby utworzyć aktualną kopię zapasową..."></textarea>
      </div>
    </div>
  </div>

  <!-- TAB 8: SLICING PIPELINE, MINIATURY JPG I BFT -->
  <div id="tab-slicing" class="tab-panel">
    <div class="grid2">
      <div class="card">
        <div class="header-top">
          <div>
            <div class="section-title" style="margin:0;" data-i18n="hdr_bft">Binarny transfer SD (BFT M28 B1) i możliwości Marlina</div>
            <div class="sub" data-i18n-html="sub_bft">Wykryte automatycznie z <code>M115</code> po połączeniu USB. Tryb BFT chroni miniatury JPEG i komentarze przed obcięciem w trakcie transferu.</div>
          </div>
          <span class="badge warn" id="slicingBftBadge">BFT: sprawdzanie...</span>
        </div>
        <div class="row" style="margin-top:10px;">
          <span class="stat-pill" id="slicingCapsPill">Cap:BINARY_FILE_TRANSFER: -- | PROUI_AML: --</span>
          <span class="stat-pill" id="slicingLastXferPill">Ostatni transfer SD: brak</span>
        </div>
        <div class="row" style="margin-top:10px;">
          <label class="row" style="margin:0;cursor:pointer;font-size:12px;">
            <input type="checkbox" id="bftEnableChk" checked onchange="toggleBridgeBft(this.checked)">
            <span data-i18n-html="chk_use_bft">Używaj binarnego transferu BFT (<code>M28 B1</code>) podczas uploadu na SD (zalecane)</span>
          </label>
          <button class="sec" onclick="postAction('refresh')" data-i18n="btn_refresh_status">Odśwież status</button>
        </div>
        <div class="sub" style="margin-top:8px;" data-i18n-html="hint_orca_thumb">
          Wskazówka dla OrcaSlicer &rarr; <strong>Ustawienia drukarki &rarr; Informacje podstawowe</strong>:
          ustaw <code>Miniatury G-code: 230x180</code> oraz <code>Format miniatur: JPG</code> (&lt; 20 KB), aby ekran LCD Ender 3 V2 pokazywał podgląd modelu.
        </div>
      </div>

      <div class="card">
        <div class="header-top">
          <div>
            <div class="section-title" style="margin:0;" data-i18n="hdr_pipeline">SlicingPipeline (Etap 6): Nagłówki MRiscoC i Adaptive Mesh</div>
            <div class="sub" data-i18n-html="sub_pipeline">Współdzielona konfiguracja post-procesora (<code>psGCodePostProcess</code> oraz tryb CLI <code>--postprocess</code>). Nigdy nie wywołuje <code>M500</code>.</div>
          </div>
          <button class="sec" onclick="syncPipelineFromM503()" data-i18n="btn_fetch_c29_m503">Pobierz granice C29 z M503</button>
        </div>
        <div class="row" style="margin-top:8px;">
          <label style="display:flex;align-items:center;gap:6px;font-size:12px;cursor:pointer;">
            <input type="checkbox" id="plEnabledChk" checked> <span data-i18n="chk_pl_enabled">Aktywuj post-procesor</span>
          </label>
          <label style="display:flex;align-items:center;gap:6px;font-size:12px;cursor:pointer;">
            <input type="checkbox" id="plThumbChk" checked> <span data-i18n-html="chk_pl_thumb">Konwertuj <code>thumbnail_JPG</code> &rarr; <code>thumbnail</code> (usuń PNG)</span>
          </label>
          <label style="display:flex;align-items:center;gap:6px;font-size:12px;cursor:pointer;">
            <input type="checkbox" id="plMetaChk" checked> <span data-i18n-html="chk_pl_meta">Wstrzyknij <code>;TIME / ;Filament / ;MINX..MAXZ</code></span>
          </label>
        </div>
        <div class="row" style="margin-top:6px;">
          <label style="display:flex;align-items:center;gap:6px;font-size:12px;cursor:pointer;">
            <input type="checkbox" id="plAutoDismissChk" checked> <span data-i18n-html="chk_pl_c108">Zamknij ekran Auto Build Mesh po <code>G29 P1</code> i kontynuuj (<code>C108</code>)</span>
          </label>
          <label style="display:flex;align-items:center;gap:6px;font-size:12px;cursor:pointer;">
            <input type="checkbox" id="plReplaceLoadChk"> <span data-i18n-html="chk_pl_replace">Zastąp statyczne ładowanie (<code>G29 L / M420</code>) wybranym trybem</span>
          </label>
        </div>
        <div class="row" style="margin-top:6px;align-items:center;">
          <label style="display:flex;align-items:center;gap:6px;font-size:12px;cursor:pointer;">
            <input type="checkbox" id="plAutoSaveChk"> <span data-i18n-html="chk_pl_autosave">Zapisz siatkę przed kontynuacją (<code>G29 S&lt;slot&gt;</code>)</span>
          </label>
          <label style="font-size:11px;color:var(--muted);" data-i18n="lbl_save_slot">Slot zapisu:</label>
          <input id="plAutoSaveSlot" type="number" min="0" max="6" value="6" style="width:54px;">
          <span class="sub" data-i18n-html="hint_pl_autosave">Uwaga: auto-zapis zużywa pamięć Flash płyty; dla <code>C29 A</code> użyj slotu pomocniczego (np. 6), aby nie nadpisać pełnej siatki ze slotu 0.</span>
        </div>
        <div class="form-grid" style="margin-top:10px;grid-template-columns:1.6fr 0.7fr 0.7fr 0.7fr 0.7fr;">
          <div class="field">
            <label for="plMeshMode" data-i18n-html="lbl_pl_mesh_mode">Poziomowanie po <code>G28</code></label>
            <select id="plMeshMode">
              <option value="none" data-i18n="opt_mesh_none">Brak modyfikacji start G-code</option>
              <option value="ubl_load" data-i18n="opt_mesh_ubl">UBL Load + Tilt (G29 L&lt;slot&gt; + A + J)</option>
              <option value="aml_c29a" data-i18n="opt_mesh_aml">MRiscoC AML 2.0 (C29 A + G29 P1 + G29 A)</option>
              <option value="adaptive_c29" data-i18n="opt_mesh_adaptive">Siatka adaptacyjna pod obrys (C29 L/R/F/B + G29 P1)</option>
            </select>
          </div>
          <div class="field"><label for="plSlot" data-i18n="lbl_pl_slot">Slot UBL</label><input id="plSlot" type="number" min="0" max="6" value="0"></div>
          <div class="field"><label for="plMargin" data-i18n="lbl_pl_margin">Margines mm</label><input id="plMargin" type="number" min="0" max="40" step="0.5" value="5"></div>
          <div class="field"><label for="plGridX" data-i18n="lbl_pl_gridx">Siatka X</label><input id="plGridX" type="number" min="3" max="9" value="5"></div>
          <div class="field"><label for="plGridY" data-i18n="lbl_pl_gridy">Siatka Y</label><input id="plGridY" type="number" min="3" max="9" value="5"></div>
        </div>
        <div class="form-grid" style="margin-top:8px;grid-template-columns:repeat(4,minmax(70px,1fr));">
          <div class="field"><label for="plMinX">C29 min L</label><input id="plMinX" type="number" step="0.5" value="26"></div>
          <div class="field"><label for="plMaxX">C29 max R</label><input id="plMaxX" type="number" step="0.5" value="204"></div>
          <div class="field"><label for="plMinY">C29 min F</label><input id="plMinY" type="number" step="0.5" value="26"></div>
          <div class="field"><label for="plMaxY">C29 max B</label><input id="plMaxY" type="number" step="0.5" value="204"></div>
        </div>
        <div class="row" style="margin-top:10px;">
          <button onclick="savePipelineConfig()" data-i18n="btn_save_pl">Zapisz konfigurację post-procesora</button>
          <button class="sec" onclick="copyCliCmd()" data-i18n="btn_copy_cli">Kopiuj komendę CLI post-procesora</button>
        </div>
        <div id="plCliHint" class="sub" style="margin-top:6px;word-break:break-all;"></div>
      </div>
    </div>

    <div class="grid2" style="margin-top:12px;">
      <div class="card">
        <div class="section-title" data-i18n="hdr_gcode_inspector">Inspektor, formatowanie i wysyłka pliku .gcode na kartę SD</div>
        <div class="row">
          <input id="gcodeFileInput" type="file" accept=".gcode,.gco" style="max-width:340px;" onchange="onGcodeFileSelected(this)">
          <button id="gcodeInspectBtn" class="sec" onclick="runGcodePipelineAction('inspect')" disabled data-i18n="btn_inspect_gcode">Przelicz i sprawdź</button>
          <button id="gcodeDownloadBtn" class="sec" onclick="runGcodePipelineAction('preview')" disabled data-i18n="btn_preview_save_gcode">Podgląd i zapisz .gcode</button>
          <button id="gcodeUploadBtn" class="ok" onclick="runGcodePipelineAction('upload_sd', false)" disabled data-i18n="btn_upload_sd_bft">Wyślij na SD (BFT)</button>
          <button id="gcodeUploadPrintBtn" class="warn" onclick="runGcodePipelineAction('upload_sd', true)" disabled data-i18n="btn_upload_print">Wyślij i drukuj</button>
        </div>
        <div class="row" style="margin-top:10px;align-items:flex-start;">
          <div style="width:234px;min-height:184px;background:var(--input-bg);border:1px solid var(--card-border);border-radius:8px;display:flex;align-items:center;justify-content:center;overflow:hidden;">
            <img id="gcodeThumbImg" alt="Podgląd miniatury JPEG" style="display:none;max-width:230px;max-height:180px;">
            <span id="gcodeThumbPlaceholder" class="sub" style="padding:12px;text-align:center;" data-i18n="thumb_placeholder">Brak podglądu JPEG 230×180</span>
          </div>
          <div style="flex:1;min-width:220px;">
            <div class="stat-pill" id="gcodeThumbPill" style="display:inline-block;margin-bottom:6px;">Miniatura: --</div>
            <div id="gcodeMetaSummary" class="sub" style="line-height:1.55;" data-i18n-html="gcode_meta_empty">Wybierz plik <code>.gcode</code> wyeksportowany z OrcaSlicer, aby zweryfikować miniaturę JPEG (&lt; 20 KB), nagłówki MRiscoC i obrys modelu, a następnie wysłać go przez <code>M28 B1</code>.</div>
            <div id="gcodeWarnBox" class="sub" style="color:var(--warn-fg);margin-top:6px;"></div>
          </div>
        </div>
      </div>

      <div class="card">
        <div class="section-title" data-i18n="hdr_last_pl_report">Ostatni raport automatycznego SlicingPipeline</div>
        <div id="lastPipelineSummary" class="sub" style="line-height:1.55;" data-i18n-html="last_pl_empty">Brak zarejestrowanego przebiegu <code>psGCodePostProcess</code> w tej sesji. Po pocięciu modelu w OrcaSlicer lub uruchomieniu inspektora pojawi się tutaj pełny raport (obrys, miniatura, wstrzyknięty kod G29/C29).</div>
        <pre id="lastPipelineDetails" style="margin-top:8px;padding:10px;background:var(--panel-alt);border:1px solid var(--card-border);border-radius:6px;font-size:11px;max-height:180px;overflow:auto;display:none;"></pre>
      </div>
    </div>
  </div>
</div>

<!-- MODAL PODGLADU I ZAPISU SFORMATOWANEGO .GCODE (BEZ OPUSZCZANIA OKNA PLUGINU) -->
<div id="gcodePreviewModal" class="modal-backdrop" onclick="if (event.target === this) closeGcodePreviewModal();">
  <div class="modal-box" role="dialog" aria-modal="true" aria-labelledby="gcodeModalTitle">
    <div class="modal-head">
      <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">
        <div class="section-title" id="gcodeModalTitle" style="margin:0;" data-i18n="hdr_modal_title">Podgląd i zapis sformatowanego pliku G-code</div>
        <span class="stat-pill" id="gcodeModalMetaPill">--</span>
      </div>
      <button class="sec" onclick="closeGcodePreviewModal()" data-i18n-html="btn_modal_close_top">&times; Zamknij i wróć</button>
    </div>
    <div class="modal-body">
      <div class="row" style="align-items:center;flex-wrap:wrap;">
        <label for="gcodeSavePathInput" style="font-size:12px;font-weight:600;" data-i18n="lbl_save_path">Ścieżka zapisu:</label>
        <input id="gcodeSavePathInput" type="text" class="grow" placeholder="/Users/.../Downloads/model.gcode">
        <button class="sec" id="gcodePickPathBtn" onclick="pickGcodeSavePath()" data-i18n="btn_pick_path">Wybierz ścieżkę...</button>
        <button class="ok" id="gcodeSaveDiskBtn" onclick="saveFormattedGcodeToDisk()" data-i18n="btn_save_disk">Zapisz .gcode na dysk</button>
      </div>
      <div class="row" style="margin-top:0;align-items:center;">
        <span class="sub" data-i18n="lbl_quick_dirs">Szybkie foldery:</span>
        <button class="sec" style="padding:3px 8px;font-size:11px;" onclick="setQuickSaveDir('downloads')" data-i18n="btn_dir_downloads">Pobrane (Downloads)</button>
        <button class="sec" style="padding:3px 8px;font-size:11px;" onclick="setQuickSaveDir('desktop')" data-i18n="btn_dir_desktop">Biurko (Desktop)</button>
        <button class="sec" style="padding:3px 8px;font-size:11px;" onclick="setQuickSaveDir('documents')" data-i18n="btn_dir_documents">Dokumenty (Documents)</button>
      </div>
      <div id="gcodeSaveStatus" class="sub" style="min-height:16px;"></div>
      <textarea id="gcodePreviewBox" readonly data-i18n-placeholder="ph_gcode_preview" placeholder="Podgląd sformatowanego kodu G-code..."></textarea>
    </div>
    <div class="modal-foot">
      <button class="ok" onclick="saveFormattedGcodeToDisk()" data-i18n="btn_save_disk">Zapisz .gcode na dysk</button>
      <button class="sec" onclick="closeGcodePreviewModal()" data-i18n="btn_modal_close_foot">Zamknij i wróć do okna pluginu</button>
    </div>
  </div>
</div>

<script>
(function () {
  let currentLang = "pl";
  const I18N = {
    pl: {
      sys_connecting: "Łączenie z mostkiem ESP32-S3...",
      badge_connecting: "Łączenie...",
      usb_offline_badge: "USB: Offline",
      sd_idle_badge: "SD: Bezczynna",
      host_lbl: "Host:",
      btn_save_connect: "Zapisz i połącz",
      btn_opts_open: "Opcje ▴",
      btn_opts_closed: "Opcje ▾",
      btn_refresh: "Odśwież",
      btn_stop_heat: "Stop Grzania",
      lbl_fallback_http: "Fallback HTTP:",
      ph_fallback_host: "opcjonalnie, np. http://192.168.0.205 (puste = wyłącz)",
      lbl_poll_interval: "Odświeżanie (s):",
      btn_apply_opts: "Zastosuj opcje",
      hint_custom_host: "Własny host spoza <code>ender3v2.local</code> / <code>192.168.0.205</code> wymaga też dopisania w <code>orca.request_permissions(network=[...])</code>.",
      calib_in_progress: "Kalibracja w toku...",
      btn_send_c108: "Wyślij C108",
      btn_hide_banner: "Ukryj komunikat",
      tab_main: "Sterowanie i Wykres",
      tab_level: "Poziomowanie i Sonda",
      tab_thermal: "Termika (MPC & PID)",
      tab_kinematics: "Kinematyka (C100–C125)",
      tab_lcd: "Motywy LCD (C11)",
      tab_sd: "Karta SD",
      tab_slicing: "Slicing i Miniatury",
      tab_console: "Konsola i Backup C10",
      hdr_hotend: "Dysza (Hotend)",
      hdr_bed: "Stół (Bed)",
      lbl_target_c: "Cel: {t} °C",
      btn_set_hotend: "Ustaw dyszę",
      btn_set_bed: "Ustaw stół",
      hdr_temp_chart: "Wykres temperatury i nastawy (Setpoint)",
      sub_temp_chart: "Dysza: pomarańczowy ciągły / przerywany cel &bull; Stół: niebieski ciągły / przerywany cel",
      chk_auto_y: "Auto skala Y",
      btn_clear: "Wyczyść",
      hdr_presets: "Presety grzania filamentów",
      btn_edit_presets: "Edytuj presety",
      hint_ptfe_260: "Uwaga: dla fabrycznego łącznika PTFE nie przekraczaj 260°C.",
      hdr_preset_editor: "Edytor presetów (zapis w konfiguracji pluginu OrcaSlicer)",
      btn_add_preset: "+ Dodaj preset",
      btn_save_presets: "Zapisz presety",
      btn_reset_presets: "Przywróć domyślne",
      hdr_quick_actions: "Szybkie akcje drukarki (MRiscoC)",
      btn_motors_off: "Silniki OFF (M84)",
      btn_fetch_m503_mesh: "Pobierz M503 + Siatkę",
      btn_dismiss_lcd: "Zamknij LCD (C108)",
      exec_ready_hint: "Gotowy. Transakcje /api/bridge/exec obsługują długie operacje do 600 s.",
      hdr_lvl_sync: "Synchronizacja nastaw poziomowania MRiscoC (UBL + BLTouch)",
      sub_lvl_sync: "Kliknij „Pobierz z M503”, aby wczytać bieżące parametry C29, M851, C851 oraz siatkę M420 V.",
      btn_fetch_m503_m420: "Pobierz z M503 + M420 V",
      btn_refresh_m420: "Odśwież M420 V",
      sub_auto_build_mesh: "Konfiguracja siatki pomiarowej, budowanie UBL i wizualizacja topografii Z stołu.",
      badge_mesh_none: "Siatka niepobrana",
      lbl_c29_l: "Lewy L (C29 L)",
      lbl_c29_r: "Prawy R (C29 R)",
      lbl_c29_f: "Przód F (C29 F)",
      lbl_c29_b: "Tył B (C29 B)",
      lbl_c29_x: "Punkty X (C29 X)",
      lbl_c29_y: "Punkty Y (C29 Y)",
      lbl_c29_t: "Temp. stołu T (°C)",
      chk_apply_c29: "Zastosuj C29 przed G29",
      chk_heat_bed: "Nagrzej stół (M190 S[T])",
      chk_home_first: "Najpierw G28",
      chk_enable_m420: "Włącz M420 S1 po zakończeniu",
      chk_dismiss_lcd: "Zamknij podgląd LCD (C108)",
      btn_apply_c29_ram: "Zastosuj C29 w RAM",
      btn_fetch_m420: "Pobierz M420 V",
      btn_enable_m420: "Włącz M420 S1",
      btn_disable_m420: "Wyłącz M420 S0",
      hdr_mesh_table: "Tabela wysokości Z (mm) &mdash; wiersze od tyłu (B) do przodu (F)",
      sub_mesh_table_empty: "Kliknij „Pobierz M420 V” lub zbuduj nową siatkę.",
      lbl_printer_mem: "Pamięć drukarki (wybór użytkownika):",
      sub_mesh_ram_slot: "Nowa siatka pozostaje najpierw tylko w RAM. Zapisz wybranym slotem (0..6):",
      btn_save_slot: "Zapisz slot (G29 S)",
      btn_save_slot_eeprom: "Zapisz do EEPROM (G29 S + M500)",
      hdr_bed_tramming: "Bed Tramming (Poziomowanie narożników)",
      badge_no_meas: "Brak pomiaru",
      sub_bed_tramming: "Używa marginesów L/R/F/B z pola C29. <b>Pomiar 4× G30</b> wysyła wyniki do pluginu (wykres + kierunek pokręteł), a <b>C35</b> otwiera kreator bezpośrednio na LCD.",
      chk_tram_c29: "Wyślij C29 L/R/F/B najpierw",
      btn_tram_g30: "Pomiar 4 rogów + wizualizacja (G30)",
      btn_tram_c35: "Kreator LCD (C35)",
      btn_tram_g35: "Test G35",
      corner_bl: "Tył-Lewy (BL)",
      corner_br: "Tył-Prawy (BR)",
      corner_fl: "Przód-Lewy (FL)",
      corner_fr: "Przód-Prawy (FR)",
      tram_waiting: "Czekam na pomiar",
      tram_result_hint: "Kliknij „Pomiar 4 rogów + wizualizacja (G30)”, aby zmierzyć stół i obliczyć obrót pokręteł M4 (CW=opuść, CCW=podnieś).",
      tram_c35_tip: "<b>Wskazówka C35 / AML:</b> na tym firmware wynik <b>C35</b> pojawia się wyłącznie na pasku statusu LCD (dla wykresu w pluginie użyj <b>4× G30</b>). Po wcześniejszym użyciu <b>AML</b> (Adaptive Mesh Leveling) sprawdź/zresetuj marginesy <code>C29</code> przed poziomowaniem.",
      lbl_save_c29_margins: "Zapis marginesów C29:",
      btn_ram_only: "Tylko RAM",
      btn_save_eeprom_m500: "Zapisz EEPROM (M500)",
      hdr_tilt_mesh: "Tilt Mesh (Pochylenie aktywnej siatki G29 J)",
      sub_tilt_mesh: "Szybkie dopasowanie płaszczyzny zapisanej siatki przed drukiem bez pełnego sondowania 25 punktów.",
      lbl_load_slot: "Załaduj slot (G29 L)",
      opt_current_ram_mesh: "Aktualna siatka w RAM",
      lbl_tilt_mode: "Tryb Tilt (G29 J)",
      opt_tilt_j: "G29 J (3 punkty &mdash; standard)",
      opt_tilt_j2: "G29 J2 (siatka 2x2 = 4 pkt)",
      opt_tilt_j3: "G29 J3 (siatka 3x3 = 9 pkt)",
      chk_tilt_m420: "Włącz M420 S1 po Tilt",
      btn_run_tilt: "Wykonaj Tilt Mesh (G29 J)",
      hdr_tilt_delta: "Zmiana płaszczyzny po Tilt (Δ Z mm)",
      sub_tilt_ram_save: "Tilt działa w RAM; zapisz zmodyfikowaną siatkę opcjonalnie:",
      btn_save_tilt_eeprom: "Zapisz wynik do slotu EEPROM (G29 S + M500)",
      sub_probe_test: "Badanie powtarzalności sondy BLTouch oraz regulacja Z-offsetu i prędkości ProUI.",
      badge_no_m48: "Brak pomiaru M48",
      hdr_m48_params: "Parametry testu M48",
      lbl_m48_p: "Próbki P (3..20)",
      lbl_m48_v: "Szczegóły logów (V)",
      title_m48_v: "Poziom szczegółowości odpowiedzi M48 wysyłanej po USB",
      opt_m48_v4: "4 &mdash; Próbki + szczegóły (zalecane)",
      opt_m48_v2: "2 &mdash; Próbki + średnia",
      opt_m48_v1: "1 &mdash; Podstawowy",
      opt_m48_v0: "0 &mdash; Tylko statystyka końcowa",
      lbl_m48_x: "X (opcjonalnie)",
      lbl_m48_y: "Y (opcjonalnie)",
      ph_center: "środek",
      title_m48_l: "Liczba losowych odjazdów XY między pomiarami w celu wykrycia luzów pasków/wózków",
      lbl_m48_l: "Ruchy XY pomiędzy (L: 0..10)",
      title_m48_e: "Chowa i wysuwa pin BLTouch między każdym pomiarem (koliduje z M401 S1 HS Mode)",
      chk_m48_e: "Schowaj/wysuń pin pomiędzy (E)",
      title_m48_hs: "Wyłącza M401 S0 przed testem M48 E i przywraca M401 S1 po jego zakończeniu",
      chk_m48_hs: "Wyłącz tymczasowo HS (M401 S0) dla E",
      chk_restore_m420: "Przywróć M420 S1 po M48",
      btn_run_m48: "Uruchom Probe Test (M48)",
      hint_m48_params: "<b>V</b> = ilość danych na wyjściu (V4 potrzebne do wykresu na żywo). <b>L</b> = losowe odjazdy XY między próbami (test luzów mechanicznych, 0 = w miejscu). <b>E</b> = chowanie igły po każdej próbce (wymaga wyłączonego trybu HS na czas testu).",
      hdr_probe_offsets: "Offset i parametry BLTouch (M851 + C851)",
      lbl_c851_s: "Prędkość Z (C851 S)",
      lbl_apply_offsets: "Zastosuj offsety:",
      probe_count_init: "Wykonane pomiary: 0 / 0",
      probe_wait_init: "Oczekiwanie na uruchomienie M48",
      sub_mpc: "Model Predictive Control dla głowicy drukującej (E0).",
      btn_read_m503: "Odczytaj M503",
      lbl_mpc_p: "P (Moc grzałki W)",
      lbl_mpc_c: "C (Pojemność J/K)",
      lbl_mpc_r: "R (Czujnik)",
      lbl_mpc_a: "A (Otoczenie)",
      lbl_mpc_f: "F (Wentylator)",
      lbl_mpc_h: "H (Filament)",
      lbl_target_temp_s: "Temp. docelowa S (&deg;C):",
      btn_run_mpc: "Uruchom M306 T",
      mpc_ready_hint: "Gotowy do autotune MPC (M306 T). Limit czasu: 20 min. PTFE max 260&deg;C.",
      lbl_save_mpc_choice: "Wybór zapisu parametrów MPC:",
      btn_apply_ram_m306: "Zastosuj w RAM (M306)",
      btn_save_eeprom_m306: "Zapisz EEPROM (M306 + M500)",
      hdr_bed_pid: "Bed PID Settings &mdash; Stół (M304 / M303)",
      sub_bed_pid: "Strojenie regulatora PID grzałki stołu (E-1).",
      lbl_pid_temp_s: "Temp. S (&deg;C):",
      lbl_pid_cycles: "Cykle C:",
      btn_run_pid: "Uruchom M303 E-1",
      pid_cycle_init: "Cykl: 0 / 5",
      pid_ready_hint: "Gotowy (limit czasu: 20 min)",
      lbl_save_pid_choice: "Wybór zapisu parametrów Bed PID:",
      btn_apply_ram_m304: "Zastosuj w RAM (M304)",
      btn_save_eeprom_m304: "Zapisz EEPROM (M304 + M500)",
      hdr_c104: "Maksymalna temperatura hotendu (C104 U1 T_ &mdash; Zaawansowane)",
      sub_c104: "Domyślnie ukryte dla ochrony łącznika PTFE przed przegrzaniem (&gt; 260&deg;C wymaga hotendu all-metal).",
      chk_show_c104: "Pokaż zaawansowane C104 U1 T_",
      warn_c104_ptfe: "<b>Uwaga termiczna (PTFE):</b> fabryczny łącznik PTFE na Ender 3 V2 ulega degradacji powyżej <b>260&deg;C</b> (uwolnienie toksycznych oparów i zatkanie dyszy). Ustawienie limitu &gt; 260&deg;C jest bezpieczne wyłącznie z łącznikiem <b>All-Metal / Bi-Metal</b>.",
      lbl_c104_limit: "Limit max. hotendu (C104 T, &deg;C):",
      chk_confirm_ptfe: "Potwierdzam bezpieczną konfigurację (All-Metal jeśli &gt; 260&deg;C)",
      lbl_save_c104_choice: "Wybór zapisu C104:",
      btn_apply_ram_c104: "Zastosuj w RAM (C104 U1 T)",
      btn_save_eeprom_c104: "Zapisz EEPROM (C104 U1 T + M500)",
      hdr_kinematics: "Bezpieczny Konfigurator Kinematyki (C100–C102) i Parkowania (C125 / G27)",
      sub_kinematics: "Przed zmianą limitów wykonaj kopię <b>C10</b> z M503. Brak automatycznego <code>M500</code> — testuj nowe granice najpierw w RAM przy niskiej prędkości z ręką przy wyłączniku 24V.",
      btn_read_printer_m503: "Odczytaj z drukarki (M503)",
      btn_gen_c10_m503: "Generuj kopię C10 z M503",
      btn_default_e3v2_kin: "Wstaw fabryczne E3V2 (230 / 248)",
      hdr_kin_bounds: "Granice fizyczne (C100, C101) i rozmiar stołu (C102)",
      sub_kin_bounds: "Relacje obowiązkowe: <code>C100 Min &lt; Stół C102 ≤ C101 Max</code>. Uwaga: MRiscoC w M503 często pomija <code>Z</code> w <code>C100</code> — puste pole oznacza brak wysyłania <code>Z</code>.",
      lbl_min_z_opt: "Min Z opcj. (C100 Z)",
      ph_empty_no_z: "puste = bez Z",
      lbl_bed_x: "Stół roboczy X (C102 X)",
      lbl_bed_y: "Stół roboczy Y (C102 Y)",
      kin_checking: "Sprawdzanie relacji kinematycznych...",
      lbl_apply_kin: "Zastosuj C100–C102:",
      btn_ram_kin: "Tylko RAM (C100–C102)",
      hdr_park: "Punkt parkowania głowicy (C125 + G27 P2)",
      sub_park: "Punkt parkowania musi mieścić się w granicach <code>C100..C101</code>. Przed <code>G27 P2</code> zawsze wymagane jest wcześniejsze bazowanie <code>G28</code> (ochrona przed błędem „Head cannot be parked”).",
      chk_park_c125: "Wyślij C125 w RAM przed testem",
      chk_park_g28: "Najpierw G28 (ochrona G27 P2)",
      btn_test_park: "Testuj Parkowanie (G27 P2)",
      lbl_apply_c125: "Zastosuj C125:",
      btn_ram_c125: "Tylko RAM (C125)",
      hdr_lcd_themes: "Motywy kolorystyczne ekranu LCD MRiscoC (C11)",
      sub_lcd_themes: "Zakresy sprzętowe ekranu DWIN: R (0..31), G (0..63), B (0..31). Zmiany można od razu wyświetlić na żywo na ekranie drukarki.",
      btn_load_palette: "Załaduj paletę",
      hdr_lcd_preview: "Podgląd ekranu LCD Ender 3 V2",
      hdr_lcd_elements: "Elementy interfejsu (C11 E2..E19)",
      lbl_apply_c11: "Zastosowanie motywu C11 na drukarce:",
      btn_save_in_plugin: "Zapisz w pluginie",
      btn_send_lcd_live: "Wyślij na żywo na LCD (RAM)",
      btn_send_lcd_eeprom: "Wyślij + zapisz w EEPROM (M500)",
      btn_gen_gco: "Generuj skrypt .gco",
      hdr_c11_script: "Skrypt motywu C10 / C11 (.gcode / .gco)",
      btn_copy: "Kopiuj",
      btn_download_c11: "Pobierz theme_c11.gco",
      hdr_sd_files: "Pliki na karcie SD drukarki (M20 L / M23+M24 / M30 / M524)",
      sub_sd_files: "Wyświetlane są pliki <code>.gcode</code> i <code>.gco</code> (również z podkatalogów projektów, z pominięciem plików ukrytych macOS).",
      btn_sd_refresh: "Odśwież (M20 L)",
      btn_sd_cancel: "Anuluj druk (M524)",
      ph_sd_search: "Filtruj po nazwie pliku lub folderu...",
      opt_all_folders: "Wszystkie foldery",
      pill_spool: "Bufor hybrydowy: PSRAM &le; 6 MB | LittleFS &gt; 6 MB",
      th_gcode_file: "Plik G-code",
      th_folder: "Folder",
      th_short_path: "Ścieżka 8.3 (Marlin)",
      th_size: "Rozmiar",
      th_actions: "Akcje",
      sd_table_empty_init: "Kliknij „Odśwież (M20 L)”, aby pobrać listę plików z karty SD drukarki.",
      hdr_console: "Konsola szeregowa (G / M / T / C)",
      chk_hide_m105: "Ukryj cykliczne M105",
      btn_clear_view: "Wyczyść widok",
      ph_cmd_input: "Wpisz komendę G, M, T lub C (np. G28, M503, M420 V, C108)",
      btn_send_exec: "Wyślij (exec)",
      hdr_c10_backup: "Backup konfiguracji EEPROM (C10 .gco) i ręczny zapis M500",
      sub_c10_backup: "Pliki .gco zaczynające się od „C10 ” służą do łatwego przywracania nastaw z karty SD w MRiscoC.",
      btn_gen_c10: "Generuj backup C10 z M503",
      btn_copy_clip: "Kopiuj do schowka",
      btn_download_gco: "Pobierz .gco",
      btn_save_ram_eeprom: "Zapisz cały RAM do EEPROM (M500)",
      ph_c10_box: "Kliknij „Generuj backup C10 z M503”, aby utworzyć aktualną kopię zapasową...",
      hdr_bft: "Binarny transfer SD (BFT M28 B1) i możliwości Marlina",
      sub_bft: "Wykryte automatycznie z <code>M115</code> po połączeniu USB. Tryb BFT chroni miniatury JPEG i komentarze przed obcięciem w trakcie transferu.",
      chk_use_bft: "Używaj binarnego transferu BFT (<code>M28 B1</code>) podczas uploadu na SD (zalecane)",
      btn_refresh_status: "Odśwież status",
      hint_orca_thumb: "Wskazówka dla OrcaSlicer &rarr; <strong>Ustawienia drukarki &rarr; Informacje podstawowe</strong>: ustaw <code>Miniatury G-code: 230x180</code> oraz <code>Format miniatur: JPG</code> (&lt; 20 KB), aby ekran LCD Ender 3 V2 pokazywał podgląd modelu.",
      hdr_pipeline: "SlicingPipeline (Etap 6): Nagłówki MRiscoC i Adaptive Mesh",
      sub_pipeline: "Współdzielona konfiguracja post-procesora (<code>psGCodePostProcess</code> oraz tryb CLI <code>--postprocess</code>). Nigdy nie wywołuje <code>M500</code>.",
      btn_fetch_c29_m503: "Pobierz granice C29 z M503",
      chk_pl_enabled: "Aktywuj post-procesor",
      chk_pl_thumb: "Konwertuj <code>thumbnail_JPG</code> &rarr; <code>thumbnail</code> (usuń PNG)",
      chk_pl_meta: "Wstrzyknij <code>;TIME / ;Filament / ;MINX..MAXZ</code>",
      chk_pl_c108: "Zamknij ekran Auto Build Mesh po <code>G29 P1</code> i kontynuuj (<code>C108</code>)",
      chk_pl_replace: "Zastąp statyczne ładowanie (<code>G29 L / M420</code>) wybranym trybem",
      chk_pl_autosave: "Zapisz siatkę przed kontynuacją (<code>G29 S&lt;slot&gt;</code>)",
      lbl_save_slot: "Slot zapisu:",
      hint_pl_autosave: "Uwaga: auto-zapis zużywa pamięć Flash płyty; dla <code>C29 A</code> użyj slotu pomocniczego (np. 6), aby nie nadpisać pełnej siatki ze slotu 0.",
      lbl_pl_mesh_mode: "Poziomowanie po <code>G28</code>",
      opt_mesh_none: "Brak modyfikacji start G-code",
      opt_mesh_ubl: "UBL Load + Tilt (G29 L<slot> + A + J)",
      opt_mesh_aml: "MRiscoC AML 2.0 (C29 A + G29 P1 + G29 A)",
      opt_mesh_adaptive: "Siatka adaptacyjna pod obrys (C29 L/R/F/B + G29 P1)",
      lbl_pl_slot: "Slot UBL",
      lbl_pl_margin: "Margines mm",
      lbl_pl_gridx: "Siatka X",
      lbl_pl_gridy: "Siatka Y",
      btn_save_pl: "Zapisz konfigurację post-procesora",
      btn_copy_cli: "Kopiuj komendę CLI post-procesora",
      hdr_gcode_inspector: "Inspektor, formatowanie i wysyłka pliku .gcode na kartę SD",
      btn_inspect_gcode: "Przelicz i sprawdź",
      btn_preview_save_gcode: "Podgląd i zapisz .gcode",
      btn_upload_sd_bft: "Wyślij na SD (BFT)",
      btn_upload_print: "Wyślij i drukuj",
      thumb_placeholder: "Brak podglądu JPEG 230×180",
      gcode_meta_empty: "Wybierz plik <code>.gcode</code> wyeksportowany z OrcaSlicer, aby zweryfikować miniaturę JPEG (&lt; 20 KB), nagłówki MRiscoC i obrys modelu, a następnie wysłać go przez <code>M28 B1</code>.",
      hdr_last_pl_report: "Ostatni raport automatycznego SlicingPipeline",
      last_pl_empty: "Brak zarejestrowanego przebiegu <code>psGCodePostProcess</code> w tej sesji. Po pocięciu modelu w OrcaSlicer lub uruchomieniu inspektora pojawi się tutaj pełny raport (obrys, miniatura, wstrzyknięty kod G29/C29).",
      hdr_modal_title: "Podgląd i zapis sformatowanego pliku G-code",
      btn_modal_close_top: "&times; Zamknij i wróć",
      lbl_save_path: "Ścieżka zapisu:",
      btn_pick_path: "Wybierz ścieżkę...",
      btn_save_disk: "Zapisz .gcode na dysk",
      lbl_quick_dirs: "Szybkie foldery:",
      btn_dir_downloads: "Pobrane (Downloads)",
      btn_dir_desktop: "Biurko (Desktop)",
      btn_dir_documents: "Dokumenty (Documents)",
      ph_gcode_preview: "Podgląd sformatowanego kodu G-code...",
      btn_modal_close_foot: "Zamknij i wróć do okna pluginu",
      // Dynamic JS strings
      js_mpc_empty: "Uruchom M306 T, aby zobaczyć krzywą grzania/chłodzenia i moc PWM.",
      js_pid_empty: "Uruchom M303 E-1, aby zobaczyć przebieg oscylacji stołu i moc B@.",
      js_mpc_empty_short: "Uruchom M306 T...",
      js_pid_empty_short: "Uruchom M303 E-1...",
      js_preset_ptfe_warn: "Uwaga: preset przekracza 260°C (niebezpieczne dla łącznika PTFE).",
      js_btn_del: "Usuń",
      js_btn_print: "Drukuj",
      js_temp_collecting: "Zbieranie próbek temperatury z ESP32-S3...",
      js_tooltip_temps: "{ts} | Dysza: {ha}/{ht}°C | Stół: {ba}/{bt}°C",
      js_back_lbl: "Tył",
      js_front_lbl: "Przód",
      js_mesh_range: "Rozstęp",
      js_mesh_mean: "Średnia",
      js_probe_no_samples: "Brak pojedynczych próbek (użyj V=4). Średnia: {mean} | Sigma: {sigma}",
      js_probe_empty: "Uruchom M48, aby zobaczyć rozkład próbek sondy BLTouch.",
      js_lcd_bed: "Stół:",
      js_kin_missing: "Uzupełnij wszystkie wymagane pola liczbowe kinematyki i parkowania.",
      js_kin_bad_z: "Nieprawidłowa wartość C100 Min Z.",
      js_kin_err_x: "Błąd relacji X: wymagane C100 Min X < Stół C102 X ≤ C101 Max X.",
      js_kin_err_y: "Błąd relacji Y: wymagane C100 Min Y < Stół C102 Y ≤ C101 Max Y.",
      js_kin_err_z: "Błąd relacji Z: wymagane C100 Min Z < C101 Max Z.",
      js_kin_no_data: "Brak poprawnych danych do podglądu geometrii.",
      js_kin_bed_lbl: "Stół {x}×{y}",
      js_kin_valid: "Relacje poprawne: C100 ({x0},{y0}{z0}) | Stół {bx}×{by} | Max {mx}×{my}×{mz}",
      js_kin_badge_ok: "Stół: {bx}×{by} | Fiz.: {mx}×{my}×{mz}",
      js_kin_badge_err: "Niepoprawna geometria",
      js_cmp_param: "Parametr",
      js_cmp_before: "Przed (M503)",
      js_cmp_after: "Po (Autotune)",
      js_cmp_delta: "Zmiana Δ",
      js_bridge_offline: "ESP32 Offline",
      js_usb_unknown: "USB: Nieznany",
      js_target_host: "Docelowy host: {host}",
      js_no_bridge_conn: "Brak połączenia z mostkiem: {err}",
      js_bridge_online: "Mostek Online",
      js_usb_connected: "USB: Ender 3 V2 Połączona",
      js_usb_offline: "USB: Drukarka Offline (włącz 24V)",
      js_sd_writing: "SD: Zapis {pct}%{src}",
      js_sd_busy: "SD: Zajęta",
      js_sd_ready: "SD: Gotowa",
      js_last_bridge_err: "Ostatni błąd mostka: {err}",
      js_poll_range_err: "Interwał odświeżania musi mieścić się w zakresie 1..10 s.",
      js_saving_host: "Zapisywanie hosta i test połączenia...",
      js_temp_ptfe_err: "Uwaga: temperatura > 260°C jest niebezpieczna dla łącznika PTFE!",
      js_cmd_empty: "Wpisz komendę G, M, T lub C.",
      js_cmd_invalid: "Niepoprawny format. Użyj prefiksu G, M, T lub C z numerem.",
      js_confirm_mpc_ptfe: "Uwaga: temperatura {temp}°C przekracza limit PTFE (260°C). Kontynuować?",
      js_pid_heating: "Trwa nagrzewanie stołu...",
      js_confirm_c104_ptfe: "UWAGA PTFE: Ustawienie limitu hotendu C104 T{temp}°C (> 260°C) wymaga łącznika All-Metal. Kontynuować?",
      js_confirm_c104_eeprom: "Zapisać nowy limit C104 T{temp}°C na stałe w EEPROM (M500)?",
      js_kin_defaults_inserted: "Wstawiono bazowe wymiary MRiscoC Ender 3 V2 (jeszcze nie wysłano na drukarkę).",
      js_confirm_kin_eeprom: "Zapisać limity kinematyczne C100–C102 trwale do EEPROM (M500)? Upewnij się, że masz najpierw kopię C10.",
      js_confirm_park_eeprom: "Zapisać punkt parkowania C125 trwale do EEPROM (M500)?",
      js_lcd_palette_loaded: "Załadowano podgląd palety: {name}",
      js_confirm_m500: "Czy na pewno zapisać wszystkie bieżące nastawy RAM na stałe do pamięci EEPROM drukarki (M500)?",
      js_sd_root: "/ (Katalog główny)",
      js_sd_files_count: "Pliki SD: {n}",
      js_sd_media_refresh: "Karta SD: Odświeżanie...",
      js_sd_media_ready: "Karta SD: Gotowa",
      js_sd_media_err: "Karta SD: Brak / Błąd",
      js_sd_truncated: "Lista została przycięta do 256 plików (.gcode/.gco).",
      js_sd_empty_media: "Brak plików .gcode / .gco na karcie SD.",
      js_sd_no_media: "Włóż kartę microSD do drukarki i kliknij Odśwież (M20 L).",
      js_sd_no_match: "Brak plików pasujących do filtra.",
      js_confirm_sd_print: "Uruchomić wydruk z karty SD?\n\nPlik: {longPath}\nŚcieżka 8.3 (M23/M24): {shortPath}",
      js_confirm_sd_delete: "Czy na pewno TRWALE usunąć plik z karty SD drukarki (M30)?\n\nPlik: {longPath}\nŚcieżka 8.3: {shortPath}",
      js_confirm_sd_cancel: "Anulować bieżący wydruk z karty SD zalecaną przez MRiscoC komendą M524?",
      js_bft_offline: "Drukarka Offline",
      js_bft_sd_offline: "Transfer SD: Drukarka Offline",
      js_bft_wait_m115: "BFT: Oczekiwanie na M115",
      js_bft_sd_checking: "Transfer SD: Sprawdzanie M115...",
      js_bft_ascii_no_fw: "ASCII M28 (brak BFT w FW)",
      js_bft_on: "BFT M28 B1 Aktywny",
      js_bft_off: "BFT: Wyłączony (ASCII M28)",
      js_c29_copied: "Skopiowano granice sondy C29 z M503 — kliknij „Zapisz konfigurację post-procesora”.",
      js_m503_fetching: "Brak wczytanych parametrów M503 — odpytuję drukarkę...",
      js_gcode_pick_first: "Najpierw wybierz plik .gcode.",
      js_gcode_selected: "Wybrano plik: {name} ({size}) — wczytywanie i analiza...",
      js_confirm_upload_print: "Wysłać sformatowany plik G-code na kartę SD i NATYCHMIAST rozpocząć wydruk?",
      js_gcode_read_err: "Błąd odczytu pliku G-code: {err}",
      js_thumb_pill: "Miniatura: JPG {w}x{h} ({kb} KB / {b64} B Base64){lim}",
      js_thumb_ok: " [OK <= 25000 B Base64]",
      js_thumb_too_big: " [ZA DUŻA > 25000 B Base64!]",
      js_thumb_png: "Miniatura: wykryto PNG (niekompatybilna z LCD!)",
      js_thumb_none: "Miniatura: brak JPEG",
      js_gcode_meta_tpl: "Plik: <strong>{name}</strong> ({orig} &rarr; {fin})<br>Czas: <strong>{t}</strong> | Filament: <strong>{fil} m</strong> | Warstwa: <strong>{lh} mm</strong><br>Obrys modelu: X [{minx}..{maxx}] Y [{miny}..{maxy}] Z [{minz}..{maxz}] mm<br>Start G-code (mesh): <strong>{act}</strong>",
      js_pl_injected: "Wstrzyknięte linie po G28:",
      js_pl_warnings: "Ostrzeżenia:",
      js_modal_trunc: "Podgląd skrócony (początek i koniec) dla wydajności — zapis na dysk obejmuje 100% pliku.",
      js_modal_ready: "Gotowy do zapisu na dysk. Wybierz ścieżkę lub kliknij „Zapisz .gcode na dysk”.",
      js_pick_opening: "Otwieranie okna wyboru ścieżki macOS...",
      js_enter_save_path: "Podaj docelową ścieżkę zapisu pliku .gcode.",
      js_no_fmt_buf: "Brak bufora sformatowanego pliku — kliknij najpierw „Podgląd i zapisz .gcode”.",
      js_tram_err: "Błąd",
      js_tram_err_pref: "Błąd: {err}",
      js_tram_range: "Rozstęp: {rng} mm",
      js_tram_g30_done: "Średnia Z: {mean} mm | Zakres: {rng} mm. Wyreguluj pokrętła zgodnie ze schematem i powtórz pomiar.",
      js_tram_c35_msg: "Sprawdź ekran LCD drukarki i naciśnij C108.",
      js_tram_no_g35: "G35 nie jest aktywne w tym firmware — użyj „Pomiar 4 rogów + wizualizacja (G30)” lub LCD (C35).",
      js_tram_g35_done: "G35 zakończone.",
      js_tilt_summary: " | Średnia: {bm} → {am} mm | Rozstęp: {br} → {ar} mm",
      js_probe_last: "Ostatnia próbka #{idx}: {z} mm (śr. {mean})",
      js_probe_done_cmd: "M48 zakończony",
      js_probe_done_lbl: "Zakończono",
      js_probe_stat_samples: "Próbki",
      js_probe_stat_mean: "Średnia",
      js_probe_stat_range: "Rozstęp",
      js_mpc_done: "Kalibracja MPC zakończona",
      js_mpc_no_samples: "Brak próbek temperatury z przebiegu M306 T.",
      js_pid_bed_live: "Stół: {t} / {tgt}°C | B@: {pwm}%",
      js_pid_done_ok: "Autotune Bed PID zakończony",
      js_pid_done_fail: "Zakończono bez odczytu Kp/Ki/Kd",
      js_pid_no_samples: "Brak próbek temperatury z przebiegu M303.",
      js_path_picked: "Wybrano ścieżkę: {path} — kliknij „Zapisz .gcode na dysk”.",
      js_path_cancelled: "Anulowano wybór okna — wpisz ścieżkę ręcznie lub wybierz szybki folder.",
      js_path_err: "Nie udało się otworzyć okna dialogowego.",
      js_saved_disk: "Zapisano fizycznie na dysk: {path} ({size})",
      js_save_err: "Błąd zapisu: {err}",
      js_unknown_err: "nieznany błąd",
      js_exec_err: "Błąd {cmd}: {err}",
      js_exec_fail: "niepowodzenie",
      js_exec_log_err: "Błąd wykonania",
    },
    en: {
      sys_connecting: "Connecting to ESP32-S3 bridge...",
      badge_connecting: "Connecting...",
      usb_offline_badge: "USB: Offline",
      sd_idle_badge: "SD: Idle",
      host_lbl: "Host:",
      btn_save_connect: "Save & Connect",
      btn_opts_open: "Options ▴",
      btn_opts_closed: "Options ▾",
      btn_refresh: "Refresh",
      btn_stop_heat: "Stop Heating",
      lbl_fallback_http: "Fallback HTTP:",
      ph_fallback_host: "optional, e.g. http://192.168.0.205 (empty = disable)",
      lbl_poll_interval: "Poll interval (s):",
      btn_apply_opts: "Apply options",
      hint_custom_host: "A custom host outside <code>ender3v2.local</code> / <code>192.168.0.205</code> must also be added to <code>orca.request_permissions(network=[...])</code>.",
      calib_in_progress: "Calibration in progress...",
      btn_send_c108: "Send C108",
      btn_hide_banner: "Dismiss message",
      tab_main: "Control & Chart",
      tab_level: "Leveling & Probe",
      tab_thermal: "Thermal (MPC & PID)",
      tab_kinematics: "Kinematics (C100–C125)",
      tab_lcd: "LCD Themes (C11)",
      tab_sd: "SD Card",
      tab_slicing: "Slicing & Thumbnails",
      tab_console: "Console & C10 Backup",
      hdr_hotend: "Hotend",
      hdr_bed: "Bed",
      lbl_target_c: "Target: {t} °C",
      btn_set_hotend: "Set hotend",
      btn_set_bed: "Set bed",
      hdr_temp_chart: "Temperature & Setpoint Chart",
      sub_temp_chart: "Hotend: solid orange / dashed target &bull; Bed: solid blue / dashed target",
      chk_auto_y: "Auto Y-scale",
      btn_clear: "Clear",
      hdr_presets: "Filament Heating Presets",
      btn_edit_presets: "Edit presets",
      hint_ptfe_260: "Warning: for stock PTFE heatbreak, do not exceed 260°C.",
      hdr_preset_editor: "Preset editor (saved in OrcaSlicer plugin config)",
      btn_add_preset: "+ Add preset",
      btn_save_presets: "Save presets",
      btn_reset_presets: "Restore defaults",
      hdr_quick_actions: "Printer Quick Actions (MRiscoC)",
      btn_motors_off: "Motors OFF (M84)",
      btn_fetch_m503_mesh: "Fetch M503 + Mesh",
      btn_dismiss_lcd: "Dismiss LCD (C108)",
      exec_ready_hint: "Ready. /api/bridge/exec transactions support long operations up to 600 s.",
      hdr_lvl_sync: "MRiscoC Leveling Settings Sync (UBL + BLTouch)",
      sub_lvl_sync: "Click \"Fetch from M503\" to load current C29, M851, C851 parameters and M420 V mesh.",
      btn_fetch_m503_m420: "Fetch M503 + M420 V",
      btn_refresh_m420: "Refresh M420 V",
      sub_auto_build_mesh: "Probe grid configuration, UBL mesh building, and bed Z-topography visualization.",
      badge_mesh_none: "Mesh not loaded",
      lbl_c29_l: "Left L (C29 L)",
      lbl_c29_r: "Right R (C29 R)",
      lbl_c29_f: "Front F (C29 F)",
      lbl_c29_b: "Back B (C29 B)",
      lbl_c29_x: "Points X (C29 X)",
      lbl_c29_y: "Points Y (C29 Y)",
      lbl_c29_t: "Bed temp T (°C)",
      chk_apply_c29: "Apply C29 before G29",
      chk_heat_bed: "Heat bed (M190 S[T])",
      chk_home_first: "Home first (G28)",
      chk_enable_m420: "Enable M420 S1 after finish",
      chk_dismiss_lcd: "Dismiss LCD preview (C108)",
      btn_apply_c29_ram: "Apply C29 to RAM",
      btn_fetch_m420: "Fetch M420 V",
      btn_enable_m420: "Enable M420 S1",
      btn_disable_m420: "Disable M420 S0",
      hdr_mesh_table: "Z Height Table (mm) &mdash; rows from Back (B) to Front (F)",
      sub_mesh_table_empty: "Click \"Fetch M420 V\" or build a new mesh.",
      lbl_printer_mem: "Printer memory (user choice):",
      sub_mesh_ram_slot: "New mesh stays in RAM first. Save to selected slot (0..6):",
      btn_save_slot: "Save slot (G29 S)",
      btn_save_slot_eeprom: "Save to EEPROM (G29 S + M500)",
      hdr_bed_tramming: "Bed Tramming (Corner Leveling)",
      badge_no_meas: "No measurement",
      sub_bed_tramming: "Uses L/R/F/B margins from C29. <b>4× G30</b> sends results to the plugin (chart + knob turns), while <b>C35</b> opens the wizard directly on the LCD.",
      chk_tram_c29: "Send C29 L/R/F/B first",
      btn_tram_g30: "Measure 4 corners + visual (G30)",
      btn_tram_c35: "LCD Wizard (C35)",
      btn_tram_g35: "Test G35",
      corner_bl: "Back-Left (BL)",
      corner_br: "Back-Right (BR)",
      corner_fl: "Front-Left (FL)",
      corner_fr: "Front-Right (FR)",
      tram_waiting: "Waiting for measurement",
      tram_result_hint: "Click \"Measure 4 corners + visual (G30)\" to probe the bed and compute M4 knob turns (CW=lower, CCW=raise).",
      tram_c35_tip: "<b>C35 / AML Tip:</b> on this firmware, <b>C35</b> output appears only on the LCD status bar (use <b>4× G30</b> for the in-plugin chart). After using <b>AML</b> (Adaptive Mesh Leveling), verify/reset <code>C29</code> margins before tramming.",
      lbl_save_c29_margins: "Save C29 margins:",
      btn_ram_only: "RAM only",
      btn_save_eeprom_m500: "Save EEPROM (M500)",
      hdr_tilt_mesh: "Tilt Mesh (G29 J Active Mesh Tilt)",
      sub_tilt_mesh: "Quickly tilt-align a saved mesh plane before printing without probing all 25 points.",
      lbl_load_slot: "Load slot (G29 L)",
      opt_current_ram_mesh: "Current mesh in RAM",
      lbl_tilt_mode: "Tilt mode (G29 J)",
      opt_tilt_j: "G29 J (3 points &mdash; standard)",
      opt_tilt_j2: "G29 J2 (2x2 grid = 4 pts)",
      opt_tilt_j3: "G29 J3 (3x3 grid = 9 pts)",
      chk_tilt_m420: "Enable M420 S1 after Tilt",
      btn_run_tilt: "Run Tilt Mesh (G29 J)",
      hdr_tilt_delta: "Plane change after Tilt (Δ Z mm)",
      sub_tilt_ram_save: "Tilt runs in RAM; optionally save the modified mesh:",
      btn_save_tilt_eeprom: "Save result to EEPROM slot (G29 S + M500)",
      sub_probe_test: "BLTouch repeatability test and ProUI Z-offset / probe speed tuning.",
      badge_no_m48: "No M48 measurement",
      hdr_m48_params: "M48 Test Parameters",
      lbl_m48_p: "Samples P (3..20)",
      lbl_m48_v: "Log verbosity (V)",
      title_m48_v: "Verbosity level of M48 output over USB",
      opt_m48_v4: "4 &mdash; Samples + details (recommended)",
      opt_m48_v2: "2 &mdash; Samples + mean",
      opt_m48_v1: "1 &mdash; Basic",
      opt_m48_v0: "0 &mdash; Final stats only",
      lbl_m48_x: "X (optional)",
      lbl_m48_y: "Y (optional)",
      ph_center: "center",
      title_m48_l: "Number of random XY moves between probes to detect belt/carriage backlash",
      lbl_m48_l: "XY moves between (L: 0..10)",
      title_m48_e: "Stows and deploys BLTouch pin between each probe (conflicts with M401 S1 HS Mode)",
      chk_m48_e: "Stow/deploy pin between (E)",
      title_m48_hs: "Temporarily disables HS (M401 S0) before M48 E and restores M401 S1 afterwards",
      chk_m48_hs: "Temp. disable HS (M401 S0) for E",
      chk_restore_m420: "Restore M420 S1 after M48",
      btn_run_m48: "Run Probe Test (M48)",
      hint_m48_params: "<b>V</b> = output verbosity (V4 required for live chart). <b>L</b> = random XY moves between samples (mechanical backlash test, 0 = stationary). <b>E</b> = stow pin after each sample (requires HS mode disabled during test).",
      hdr_probe_offsets: "BLTouch Offsets & Parameters (M851 + C851)",
      lbl_c851_s: "Z Speed (C851 S)",
      lbl_apply_offsets: "Apply offsets:",
      probe_count_init: "Samples completed: 0 / 0",
      probe_wait_init: "Waiting to start M48",
      sub_mpc: "Model Predictive Control for the hotend (E0).",
      btn_read_m503: "Read M503",
      lbl_mpc_p: "P (Heater power W)",
      lbl_mpc_c: "C (Heat capacity J/K)",
      lbl_mpc_r: "R (Sensor)",
      lbl_mpc_a: "A (Ambient)",
      lbl_mpc_f: "F (Fan)",
      lbl_mpc_h: "H (Filament)",
      lbl_target_temp_s: "Target temp S (&deg;C):",
      btn_run_mpc: "Run M306 T",
      mpc_ready_hint: "Ready for MPC autotune (M306 T). Timeout: 20 min. PTFE max 260&deg;C.",
      lbl_save_mpc_choice: "MPC parameter save option:",
      btn_apply_ram_m306: "Apply to RAM (M306)",
      btn_save_eeprom_m306: "Save EEPROM (M306 + M500)",
      hdr_bed_pid: "Bed PID Settings (M304 / M303)",
      sub_bed_pid: "PID controller tuning for the heated bed (E-1).",
      lbl_pid_temp_s: "Temp S (&deg;C):",
      lbl_pid_cycles: "Cycles C:",
      btn_run_pid: "Run M303 E-1",
      pid_cycle_init: "Cycle: 0 / 5",
      pid_ready_hint: "Ready (timeout: 20 min)",
      lbl_save_pid_choice: "Bed PID parameter save option:",
      btn_apply_ram_m304: "Apply to RAM (M304)",
      btn_save_eeprom_m304: "Save EEPROM (M304 + M500)",
      hdr_c104: "Maximum Hotend Temperature (C104 U1 T_ &mdash; Advanced)",
      sub_c104: "Hidden by default to protect the PTFE tube from overheating (&gt; 260&deg;C requires an all-metal hotend).",
      chk_show_c104: "Show advanced C104 U1 T_",
      warn_c104_ptfe: "<b>Thermal Warning (PTFE):</b> the stock PTFE tube on Ender 3 V2 degrades above <b>260&deg;C</b> (toxic fumes and nozzle clogs). Setting a limit &gt; 260&deg;C is safe only with an <b>All-Metal / Bi-Metal</b> heatbreak.",
      lbl_c104_limit: "Max hotend limit (C104 T, &deg;C):",
      chk_confirm_ptfe: "I confirm safe hardware (All-Metal if &gt; 260&deg;C)",
      lbl_save_c104_choice: "C104 save option:",
      btn_apply_ram_c104: "Apply to RAM (C104 U1 T)",
      btn_save_eeprom_c104: "Save EEPROM (C104 U1 T + M500)",
      hdr_kinematics: "Safe Kinematics (C100–C102) & Parking (C125 / G27) Configurator",
      sub_kinematics: "Before changing limits, create a <b>C10</b> backup from M503. No automatic <code>M500</code> — test new bounds in RAM first at low speed with a hand near the 24V power switch.",
      btn_read_printer_m503: "Read from printer (M503)",
      btn_gen_c10_m503: "Generate C10 backup from M503",
      btn_default_e3v2_kin: "Load stock E3V2 (230 / 248)",
      hdr_kin_bounds: "Physical Limits (C100, C101) & Bed Size (C102)",
      sub_kin_bounds: "Required constraints: <code>C100 Min &lt; Bed C102 ≤ C101 Max</code>. Note: MRiscoC M503 often omits <code>Z</code> in <code>C100</code> — leaving it empty omits <code>Z</code>.",
      lbl_min_z_opt: "Min Z opt. (C100 Z)",
      ph_empty_no_z: "empty = omit Z",
      lbl_bed_x: "Print bed X (C102 X)",
      lbl_bed_y: "Print bed Y (C102 Y)",
      kin_checking: "Checking kinematic constraints...",
      lbl_apply_kin: "Apply C100–C102:",
      btn_ram_kin: "RAM only (C100–C102)",
      hdr_park: "Head Park Position (C125 + G27 P2)",
      sub_park: "Park position must stay within <code>C100..C101</code> bounds. <code>G28</code> homing is always required before <code>G27 P2</code> (prevents \"Head cannot be parked\" error).",
      chk_park_c125: "Send C125 to RAM before test",
      chk_park_g28: "Home G28 first (G27 P2 safety)",
      btn_test_park: "Test Parking (G27 P2)",
      lbl_apply_c125: "Apply C125:",
      btn_ram_c125: "RAM only (C125)",
      hdr_lcd_themes: "MRiscoC LCD Color Themes (C11)",
      sub_lcd_themes: "DWIN hardware color ranges: R (0..31), G (0..63), B (0..31). Changes can be previewed live on the printer screen.",
      btn_load_palette: "Load palette",
      hdr_lcd_preview: "Ender 3 V2 LCD Screen Preview",
      hdr_lcd_elements: "UI Elements (C11 E2..E19)",
      lbl_apply_c11: "Apply C11 theme on printer:",
      btn_save_in_plugin: "Save in plugin",
      btn_send_lcd_live: "Send live to LCD (RAM)",
      btn_send_lcd_eeprom: "Send + save to EEPROM (M500)",
      btn_gen_gco: "Generate .gco script",
      hdr_c11_script: "C10 / C11 Theme Script (.gcode / .gco)",
      btn_copy: "Copy",
      btn_download_c11: "Download theme_c11.gco",
      hdr_sd_files: "Printer SD Card Files (M20 L / M23+M24 / M30 / M524)",
      sub_sd_files: "Displays <code>.gcode</code> and <code>.gco</code> files (including subdirectories, skipping hidden macOS files).",
      btn_sd_refresh: "Refresh (M20 L)",
      btn_sd_cancel: "Cancel Print (M524)",
      ph_sd_search: "Filter by filename or folder...",
      opt_all_folders: "All folders",
      pill_spool: "Hybrid spooler: PSRAM &le; 6 MB | LittleFS &gt; 6 MB",
      th_gcode_file: "G-code File",
      th_folder: "Folder",
      th_short_path: "8.3 Path (Marlin)",
      th_size: "Size",
      th_actions: "Actions",
      sd_table_empty_init: "Click \"Refresh (M20 L)\" to load the file list from the printer's SD card.",
      hdr_console: "Serial Console (G / M / T / C)",
      chk_hide_m105: "Hide cyclic M105",
      btn_clear_view: "Clear view",
      ph_cmd_input: "Enter G, M, T, or C command (e.g. G28, M503, M420 V, C108)",
      btn_send_exec: "Send (exec)",
      hdr_c10_backup: "EEPROM Configuration Backup (C10 .gco) & Manual M500 Save",
      sub_c10_backup: ".gco files starting with \"C10 \" allow easy settings restoration from the SD card in MRiscoC.",
      btn_gen_c10: "Generate C10 backup from M503",
      btn_copy_clip: "Copy to clipboard",
      btn_download_gco: "Download .gco",
      btn_save_ram_eeprom: "Save all RAM to EEPROM (M500)",
      ph_c10_box: "Click \"Generate C10 backup from M503\" to create a current backup...",
      hdr_bft: "Binary SD Transfer (BFT M28 B1) & Marlin Capabilities",
      sub_bft: "Auto-detected from <code>M115</code> on USB connect. BFT protects JPEG thumbnails and comments from truncation during transfer.",
      chk_use_bft: "Use binary BFT transfer (<code>M28 B1</code>) for SD uploads (recommended)",
      btn_refresh_status: "Refresh status",
      hint_orca_thumb: "OrcaSlicer tip &rarr; <strong>Printer Settings &rarr; Basic Information</strong>: set <code>G-code thumbnails: 230x180</code> and <code>Thumbnail format: JPG</code> (&lt; 20 KB) so the Ender 3 V2 LCD displays the model preview.",
      hdr_pipeline: "SlicingPipeline (Stage 6): MRiscoC Headers & Adaptive Mesh",
      sub_pipeline: "Shared post-processor configuration (<code>psGCodePostProcess</code> and CLI <code>--postprocess</code>). Never calls <code>M500</code>.",
      btn_fetch_c29_m503: "Fetch C29 bounds from M503",
      chk_pl_enabled: "Enable post-processor",
      chk_pl_thumb: "Convert <code>thumbnail_JPG</code> &rarr; <code>thumbnail</code> (strip PNG)",
      chk_pl_meta: "Inject <code>;TIME / ;Filament / ;MINX..MAXZ</code>",
      chk_pl_c108: "Dismiss Auto Build Mesh screen after <code>G29 P1</code> and continue (<code>C108</code>)",
      chk_pl_replace: "Replace static load (<code>G29 L / M420</code>) with selected mode",
      chk_pl_autosave: "Save mesh before continuing (<code>G29 S&lt;slot&gt;</code>)",
      lbl_save_slot: "Save slot:",
      hint_pl_autosave: "Note: auto-save wears board Flash; for <code>C29 A</code> use an auxiliary slot (e.g. 6) to avoid overwriting your full slot 0 mesh.",
      lbl_pl_mesh_mode: "Leveling after <code>G28</code>",
      opt_mesh_none: "Do not modify start G-code",
      opt_mesh_ubl: "UBL Load + Tilt (G29 L<slot> + A + J)",
      opt_mesh_aml: "MRiscoC AML 2.0 (C29 A + G29 P1 + G29 A)",
      opt_mesh_adaptive: "Adaptive mesh to model bounds (C29 L/R/F/B + G29 P1)",
      lbl_pl_slot: "UBL Slot",
      lbl_pl_margin: "Margin mm",
      lbl_pl_gridx: "Grid X",
      lbl_pl_gridy: "Grid Y",
      btn_save_pl: "Save post-processor config",
      btn_copy_cli: "Copy CLI post-processor command",
      hdr_gcode_inspector: "G-code Inspector, Formatting & SD Card Upload",
      btn_inspect_gcode: "Inspect & Check",
      btn_preview_save_gcode: "Preview & Save .gcode",
      btn_upload_sd_bft: "Upload to SD (BFT)",
      btn_upload_print: "Upload & Print",
      thumb_placeholder: "No JPEG 230×180 preview",
      gcode_meta_empty: "Select a <code>.gcode</code> file exported from OrcaSlicer to verify the JPEG thumbnail (&lt; 20 KB), MRiscoC headers, and model bounds, then upload via <code>M28 B1</code>.",
      hdr_last_pl_report: "Last Automatic SlicingPipeline Report",
      last_pl_empty: "No <code>psGCodePostProcess</code> run recorded in this session yet. After slicing in OrcaSlicer or running the inspector, the full report (bounds, thumbnail, injected G29/C29) will appear here.",
      hdr_modal_title: "Preview & Save Formatted G-code File",
      btn_modal_close_top: "&times; Close & Return",
      lbl_save_path: "Save path:",
      btn_pick_path: "Choose path...",
      btn_save_disk: "Save .gcode to disk",
      lbl_quick_dirs: "Quick folders:",
      btn_dir_downloads: "Downloads",
      btn_dir_desktop: "Desktop",
      btn_dir_documents: "Documents",
      ph_gcode_preview: "Formatted G-code preview...",
      btn_modal_close_foot: "Close & Return to Plugin",
      // Dynamic JS strings
      js_mpc_empty: "Run M306 T to view the heating/cooling curve and PWM power.",
      js_pid_empty: "Run M303 E-1 to view bed oscillation curve and B@ power.",
      js_mpc_empty_short: "Run M306 T...",
      js_pid_empty_short: "Run M303 E-1...",
      js_preset_ptfe_warn: "Warning: preset exceeds 260°C (unsafe for PTFE heatbreak).",
      js_btn_del: "Delete",
      js_btn_print: "Print",
      js_temp_collecting: "Collecting temperature samples from ESP32-S3...",
      js_tooltip_temps: "{ts} | Hotend: {ha}/{ht}°C | Bed: {ba}/{bt}°C",
      js_back_lbl: "Back",
      js_front_lbl: "Front",
      js_mesh_range: "Range",
      js_mesh_mean: "Mean",
      js_probe_no_samples: "No individual samples (use V=4). Mean: {mean} | Sigma: {sigma}",
      js_probe_empty: "Run M48 to view BLTouch probe sample distribution.",
      js_lcd_bed: "Bed:",
      js_kin_missing: "Fill in all required numeric kinematics and park fields.",
      js_kin_bad_z: "Invalid C100 Min Z value.",
      js_kin_err_x: "X constraint error: required C100 Min X < Bed C102 X ≤ C101 Max X.",
      js_kin_err_y: "Y constraint error: required C100 Min Y < Bed C102 Y ≤ C101 Max Y.",
      js_kin_err_z: "Z constraint error: required C100 Min Z < C101 Max Z.",
      js_kin_no_data: "No valid data for geometry preview.",
      js_kin_bed_lbl: "Bed {x}×{y}",
      js_kin_valid: "Constraints valid: C100 ({x0},{y0}{z0}) | Bed {bx}×{by} | Max {mx}×{my}×{mz}",
      js_kin_badge_ok: "Bed: {bx}×{by} | Phys: {mx}×{my}×{mz}",
      js_kin_badge_err: "Invalid geometry",
      js_cmp_param: "Parameter",
      js_cmp_before: "Before (M503)",
      js_cmp_after: "After (Autotune)",
      js_cmp_delta: "Delta Δ",
      js_bridge_offline: "ESP32 Offline",
      js_usb_unknown: "USB: Unknown",
      js_target_host: "Target host: {host}",
      js_no_bridge_conn: "No bridge connection: {err}",
      js_bridge_online: "Bridge Online",
      js_usb_connected: "USB: Ender 3 V2 Connected",
      js_usb_offline: "USB: Printer Offline (turn on 24V)",
      js_sd_writing: "SD: Writing {pct}%{src}",
      js_sd_busy: "SD: Busy",
      js_sd_ready: "SD: Ready",
      js_last_bridge_err: "Last bridge error: {err}",
      js_poll_range_err: "Poll interval must be between 1 and 10 s.",
      js_saving_host: "Saving host and testing connection...",
      js_temp_ptfe_err: "Warning: temperature > 260°C is unsafe for a PTFE heatbreak!",
      js_cmd_empty: "Enter a G, M, T, or C command.",
      js_cmd_invalid: "Invalid format. Use G, M, T, or C prefix followed by a number.",
      js_confirm_mpc_ptfe: "Warning: temperature {temp}°C exceeds PTFE limit (260°C). Continue?",
      js_pid_heating: "Heating bed...",
      js_confirm_c104_ptfe: "PTFE WARNING: Setting hotend limit C104 T{temp}°C (> 260°C) requires an All-Metal heatbreak. Continue?",
      js_confirm_c104_eeprom: "Save new limit C104 T{temp}°C permanently to EEPROM (M500)?",
      js_kin_defaults_inserted: "Loaded stock MRiscoC Ender 3 V2 dimensions (not sent to printer yet).",
      js_confirm_kin_eeprom: "Save kinematics limits C100–C102 permanently to EEPROM (M500)? Make sure you have a C10 backup first.",
      js_confirm_park_eeprom: "Save park position C125 permanently to EEPROM (M500)?",
      js_lcd_palette_loaded: "Loaded palette preview: {name}",
      js_confirm_m500: "Are you sure you want to permanently save all current RAM settings to printer EEPROM (M500)?",
      js_sd_root: "/ (Root folder)",
      js_sd_files_count: "SD files: {n}",
      js_sd_media_refresh: "SD Card: Refreshing...",
      js_sd_media_ready: "SD Card: Ready",
      js_sd_media_err: "SD Card: Missing / Error",
      js_sd_truncated: "List truncated to 256 files (.gcode/.gco).",
      js_sd_empty_media: "No .gcode / .gco files found on SD card.",
      js_sd_no_media: "Insert microSD card into printer and click Refresh (M20 L).",
      js_sd_no_match: "No files matching filter.",
      js_confirm_sd_print: "Start print from SD card?\n\nFile: {longPath}\n8.3 Path (M23/M24): {shortPath}",
      js_confirm_sd_delete: "Are you sure you want to PERMANENTLY delete this file from the printer SD card (M30)?\n\nFile: {longPath}\n8.3 Path: {shortPath}",
      js_confirm_sd_cancel: "Cancel current SD card print using MRiscoC recommended M524 command?",
      js_bft_offline: "Printer Offline",
      js_bft_sd_offline: "SD Transfer: Printer Offline",
      js_bft_wait_m115: "BFT: Waiting for M115",
      js_bft_sd_checking: "SD Transfer: Checking M115...",
      js_bft_ascii_no_fw: "ASCII M28 (BFT not in FW)",
      js_bft_on: "BFT M28 B1 Active",
      js_bft_off: "BFT: Disabled (ASCII M28)",
      js_c29_copied: "Copied C29 probe bounds from M503 — click \"Save post-processor config\".",
      js_m503_fetching: "No M503 parameters loaded — querying printer...",
      js_gcode_pick_first: "Select a .gcode file first.",
      js_gcode_selected: "Selected file: {name} ({size}) — loading and analyzing...",
      js_confirm_upload_print: "Upload formatted G-code to SD card and START printing immediately?",
      js_gcode_read_err: "Failed to read G-code file: {err}",
      js_thumb_pill: "Thumbnail: JPG {w}x{h} ({kb} KB / {b64} B Base64){lim}",
      js_thumb_ok: " [OK <= 25000 B Base64]",
      js_thumb_too_big: " [TOO LARGE > 25000 B Base64!]",
      js_thumb_png: "Thumbnail: PNG detected (incompatible with LCD!)",
      js_thumb_none: "Thumbnail: no JPEG",
      js_gcode_meta_tpl: "File: <strong>{name}</strong> ({orig} &rarr; {fin})<br>Time: <strong>{t}</strong> | Filament: <strong>{fil} m</strong> | Layer: <strong>{lh} mm</strong><br>Model bounds: X [{minx}..{maxx}] Y [{miny}..{maxy}] Z [{minz}..{maxz}] mm<br>Start G-code (mesh): <strong>{act}</strong>",
      js_pl_injected: "Injected lines after G28:",
      js_pl_warnings: "Warnings:",
      js_modal_trunc: "Preview truncated (head & tail) for performance — saving to disk writes 100% of the file.",
      js_modal_ready: "Ready to save to disk. Choose path or click \"Save .gcode to disk\".",
      js_pick_opening: "Opening macOS save file dialog...",
      js_enter_save_path: "Enter target path to save the .gcode file.",
      js_no_fmt_buf: "No formatted file buffer — click \"Preview & Save .gcode\" first.",
      js_tram_err: "Error",
      js_tram_err_pref: "Error: {err}",
      js_tram_range: "Range: {rng} mm",
      js_tram_g30_done: "Mean Z: {mean} mm | Range: {rng} mm. Adjust knobs per diagram and re-measure.",
      js_tram_c35_msg: "Check printer LCD screen and press C108.",
      js_tram_no_g35: "G35 is not enabled in this firmware — use \"Measure 4 corners + visual (G30)\" or LCD (C35).",
      js_tram_g35_done: "G35 finished.",
      js_tilt_summary: " | Mean: {bm} → {am} mm | Range: {br} → {ar} mm",
      js_probe_last: "Last sample #{idx}: {z} mm (avg {mean})",
      js_probe_done_cmd: "M48 finished",
      js_probe_done_lbl: "Finished",
      js_probe_stat_samples: "Samples",
      js_probe_stat_mean: "Mean",
      js_probe_stat_range: "Range",
      js_mpc_done: "MPC calibration finished",
      js_mpc_no_samples: "No temperature samples from M306 T run.",
      js_pid_bed_live: "Bed: {t} / {tgt}°C | B@: {pwm}%",
      js_pid_done_ok: "Bed PID Autotune finished",
      js_pid_done_fail: "Finished without Kp/Ki/Kd output",
      js_pid_no_samples: "No temperature samples from M303 run.",
      js_path_picked: "Selected path: {path} — click \"Save .gcode to disk\".",
      js_path_cancelled: "Dialog cancelled — enter path manually or use quick folders.",
      js_path_err: "Failed to open system dialog.",
      js_saved_disk: "Saved to disk: {path} ({size})",
      js_save_err: "Save error: {err}",
      js_unknown_err: "unknown error",
      js_exec_err: "Error {cmd}: {err}",
      js_exec_fail: "failed",
      js_exec_log_err: "Execution error",
    },
  };

  function tr(key, vars) {
    const dict = I18N[currentLang] || I18N.pl;
    let s = (dict && dict[key] !== undefined) ? dict[key] : (I18N.pl[key] !== undefined ? I18N.pl[key] : key);
    if (vars && typeof vars === "object") {
      Object.keys(vars).forEach(function (k) {
        s = s.split("{" + k + "}").join(String(vars[k] !== undefined ? vars[k] : ""));
      });
    }
    return s;
  }

  function applyI18n() {
    document.documentElement.lang = currentLang;
    const btnPl = document.getElementById("langBtnPl");
    const btnEn = document.getElementById("langBtnEn");
    if (btnPl) btnPl.classList.toggle("active", currentLang === "pl");
    if (btnEn) btnEn.classList.toggle("active", currentLang === "en");

    document.querySelectorAll("[data-i18n]").forEach(function (el) {
      el.textContent = tr(el.getAttribute("data-i18n"));
    });
    document.querySelectorAll("[data-i18n-html]").forEach(function (el) {
      el.innerHTML = tr(el.getAttribute("data-i18n-html"));
    });
    document.querySelectorAll("[data-i18n-placeholder]").forEach(function (el) {
      el.setAttribute("placeholder", tr(el.getAttribute("data-i18n-placeholder")));
    });
    document.querySelectorAll("[data-i18n-title]").forEach(function (el) {
      el.setAttribute("title", tr(el.getAttribute("data-i18n-title")));
    });

    const optsWrap = document.getElementById("connOptsWrap");
    const optsBtn = document.getElementById("connOptsBtn");
    if (optsWrap && optsBtn) {
      optsBtn.textContent = (optsWrap.style.display === "none") ? tr("btn_opts_closed") : tr("btn_opts_open");
    }

    renderPresetButtons();
    if (editingPresets) renderPresetEditor();
    if (lcdElements.length > 0) {
      const sel = document.getElementById("lcdPresetSelect");
      const prevVal = sel ? sel.value : "";
      if (sel && Object.keys(lcdPresets).length > 0) {
        sel.innerHTML = "";
        Object.keys(lcdPresets).forEach(function (k) {
          const opt = document.createElement("option");
          opt.value = k;
          opt.textContent = (currentLang === "en" && lcdPresets[k].nameEn) ? lcdPresets[k].nameEn : (lcdPresets[k].name || k);
          sel.appendChild(opt);
        });
        if (prevVal) sel.value = prevVal;
      }
      renderLcdThemeEditor();
      drawLcdPreviewCanvas();
    }
    drawTempChart();
    if (currentMesh) renderMeshData(currentMesh);
    drawTrammingCanvas(lastTramResult);
    if (lastProbeResult) drawProbeChart(lastProbeResult);
    drawThermalTuneChart("mpcCanvas", lastMpcStream, "#fb923c", "#fdba74", tr("js_mpc_empty"));
    drawThermalTuneChart("pidCanvas", lastPidStream, "#38bdf8", "#93c5fd", tr("js_pid_empty"));
    updateKinPreview();
    renderSdFilesTable();
    if (lastBridgeStatus && Object.keys(lastBridgeStatus).length > 0) {
      renderStatus({ bridgeOnline: true, status: lastBridgeStatus });
    }
  }

  window.setLang = function (lang) {
    const next = (lang === "en") ? "en" : "pl";
    if (next === currentLang) return;
    currentLang = next;
    applyI18n();
    postAction("set_lang", { lang: currentLang });
  };
  const cmdHistory = [];
  let historyIdx = -1;
  let seenSeq = 0;

  let presetsState = [];
  let editingPresets = false;
  let tempHistory = [];
  let chartWindowMin = 5;
  let currentMesh = null;
  let meshHitBoxes = [];
  let tempPlotMeta = null;
  let lastProbeResult = null;
  let lastTramResult = null;
  let lastMpcStream = null;
  let lastPidStream = null;
  let lcdElements = [];
  let lcdPresets = {};
  let lcdTheme = {};
  let sdFilesData = null;
  let sdActionBusy = false;
  let lastBridgeStatus = {};
  let bannerSource = "";
  let bridgeWasOffline = false;
  let lastBridgeErr = "";
  let pipelineCfgState = null;
  let gcodeSelectedFile = null;
  let gcodeUploadState = { id: "", uploaded: false };
  let cliPostprocessCmd = "";
  let defaultSaveDirs = {};
  let gcodeModalUploadId = "";
  let gcodeModalInlineText = "";
  let gcodeModalFileName = "formatted.gcode";

  function postAction(type, data) {
    const payload = Object.assign({ type: type }, data || {});
    if (window.orca && typeof window.orca.postMessage === "function") {
      window.orca.postMessage(payload);
    }
  }
  window.postAction = postAction;

  function showBanner(msg, level, source) {
    const el = document.getElementById("statusBanner");
    const txt = document.getElementById("statusBannerText");
    if (!msg) {
      el.className = "banner";
      txt.textContent = "";
      bannerSource = "";
      return;
    }
    bannerSource = source || "manual";
    txt.textContent = msg;
    el.className = "banner show " + (level || "info");
  }
  window.dismissBanner = function () { showBanner(""); };
  window.toggleConnOpts = function () {
    const wrap = document.getElementById("connOptsWrap");
    const btn = document.getElementById("connOptsBtn");
    const open = wrap.style.display === "none";
    wrap.style.display = open ? "block" : "none";
    btn.textContent = open ? tr("btn_opts_open") : tr("btn_opts_closed");
  };

  window.switchTab = function (tabId) {
    ["main", "level", "thermal", "kinematics", "lcd", "sd", "slicing", "console"].forEach(function (id) {
      document.getElementById("tabBtn-" + id).classList.toggle("active", id === tabId);
      document.getElementById("tab-" + id).classList.toggle("active", id === tabId);
    });
    if (tabId === "main") drawTempChart();
    if (tabId === "level") {
      if (currentMesh) drawMeshHeatmap(currentMesh);
      if (lastProbeResult) drawProbeChart(lastProbeResult);
      drawTrammingCanvas(lastTramResult);
    }
    if (tabId === "thermal") {
      drawThermalTuneChart("mpcCanvas", lastMpcStream, "#fb923c", "#fdba74", tr("js_mpc_empty"));
      drawThermalTuneChart("pidCanvas", lastPidStream, "#38bdf8", "#93c5fd", tr("js_pid_empty"));
    }
    if (tabId === "kinematics") {
      updateKinPreview();
    }
    if (tabId === "lcd") {
      drawLcdPreviewCanvas();
    }
    if (tabId === "sd") {
      renderSdFilesTable();
      if (!sdActionBusy && (!lastBridgeStatus || (lastBridgeStatus.connected && !lastBridgeStatus.sdBusy))) {
        refreshSdFiles(true);
      }
    }
  };

  function setCalibBusy(busy, stepText) {
    const bar = document.getElementById("calibBar");
    bar.classList.toggle("show", !!busy);
    if (stepText) document.getElementById("calibStepText").textContent = stepText;
    document.querySelectorAll("button[data-calib='1']").forEach(function (btn) {
      btn.disabled = !!busy;
    });
  }

  function formatTs(ms) {
    if (typeof ms !== "number" || ms < 0) return "--:--";
    const totalSec = Math.floor(ms / 1000);
    const m = Math.floor(totalSec / 60);
    const s = totalSec % 60;
    return String(m).padStart(2, "0") + ":" + String(s).padStart(2, "0");
  }

  function appendLogEntry(entry) {
    const box = document.getElementById("consoleBox");
    const row = document.createElement("div");
    row.className = "log-line";

    const ts = document.createElement("span");
    ts.className = "log-ts";
    ts.textContent = "[" + formatTs(entry.tsMs) + "]";

    const dir = document.createElement("span");
    const d = (entry.dir || "rx").toLowerCase();
    dir.className = "log-dir " + (
      d === "tx" ? "dir-tx" :
      d === "info" ? "dir-info" :
      d === "err" ? "dir-err" : "dir-rx"
    );
    dir.textContent = d === "tx" ? "TX>" : d === "info" ? "INF" : d === "err" ? "ERR" : "RX<";

    const txt = document.createElement("span");
    txt.textContent = entry.text || "";

    row.appendChild(ts);
    row.appendChild(dir);
    row.appendChild(txt);
    box.appendChild(row);

    while (box.children.length > 500) {
      box.removeChild(box.firstChild);
    }
    if (document.getElementById("autoScrollChk").checked) {
      box.scrollTop = box.scrollHeight;
    }
  }

  /* ===================== PRESETY ===================== */
  function renderPresetButtons() {
    const row = document.getElementById("presetButtonsRow");
    row.innerHTML = "";
    presetsState.forEach(function (p) {
      const btn = document.createElement("button");
      if (p.style === "warn") btn.className = "warn";
      else if (p.style === "danger") btn.className = "danger";
      else if (p.style === "sec") btn.className = "sec";
      let pName = p.name;
      if (p.id === "cooldown" && (pName === "Schłodź" || pName === "Cooldown")) {
        pName = currentLang === "en" ? "Cooldown" : "Schłodź";
      }
      btn.textContent = pName + " (" + p.hotend + "/" + p.bed + "°C)";
      btn.onclick = function () {
        if (Number(p.hotend) > 260) {
          showBanner(tr("js_preset_ptfe_warn"), "err");
        }
        postAction("preset", { preset: p.id });
      };
      row.appendChild(btn);
    });
  }

  function renderPresetEditor() {
    const box = document.getElementById("presetEditorRows");
    box.innerHTML = "";
    presetsState.forEach(function (p, idx) {
      const div = document.createElement("div");
      div.className = "preset-row";

      const inName = document.createElement("input");
      inName.type = "text";
      inName.value = p.name || "";
      inName.placeholder = currentLang === "en" ? "Name" : "Nazwa";
      inName.oninput = function () { presetsState[idx].name = inName.value; };

      const inHot = document.createElement("input");
      inHot.type = "number";
      inHot.min = "0";
      inHot.max = "275";
      inHot.value = Number(p.hotend || 0);
      inHot.title = tr("hdr_hotend") + " (°C)";
      inHot.oninput = function () { presetsState[idx].hotend = parseInt(inHot.value || "0", 10); };

      const inBed = document.createElement("input");
      inBed.type = "number";
      inBed.min = "0";
      inBed.max = "110";
      inBed.value = Number(p.bed || 0);
      inBed.title = tr("hdr_bed") + " (°C)";
      inBed.oninput = function () { presetsState[idx].bed = parseInt(inBed.value || "0", 10); };

      const sel = document.createElement("select");
      const styleOpts = currentLang === "en"
        ? [["primary", "Blue"], ["warn", "Warn"], ["sec", "Gray"], ["danger", "Red"]]
        : [["primary", "Niebieski"], ["warn", "Ostrzeg."], ["sec", "Szary"], ["danger", "Czerwony"]];
      styleOpts.forEach(function (opt) {
        const o = document.createElement("option");
        o.value = opt[0];
        o.textContent = opt[1];
        if ((p.style || "primary") === opt[0]) o.selected = true;
        sel.appendChild(o);
      });
      sel.onchange = function () { presetsState[idx].style = sel.value; };

      const delBtn = document.createElement("button");
      delBtn.className = "danger";
      delBtn.textContent = tr("js_btn_del");
      delBtn.onclick = function () {
        presetsState.splice(idx, 1);
        renderPresetEditor();
      };

      div.appendChild(inName);
      div.appendChild(inHot);
      div.appendChild(inBed);
      div.appendChild(sel);
      div.appendChild(delBtn);
      box.appendChild(div);
    });
  }

  window.togglePresetEditor = function () {
    editingPresets = !editingPresets;
    document.getElementById("presetEditorBox").style.display = editingPresets ? "block" : "none";
    if (editingPresets) renderPresetEditor();
  };

  window.addPresetRow = function () {
    presetsState.push({
      id: "custom_" + Date.now(),
      name: "Nowy",
      hotend: 200,
      bed: 60,
      style: "primary",
    });
    renderPresetEditor();
  };

  window.savePresets = function () {
    renderPresetButtons();
    postAction("save_presets", { presets: presetsState });
  };

  window.resetPresets = function () {
    postAction("reset_presets");
  };

  /* ===================== WYKRES TEMPERATUR ===================== */
  function setupCanvasHiDpi(canvas, cssHeight) {
    const dpr = window.devicePixelRatio || 1;
    const w = Math.max(280, canvas.parentElement.clientWidth - 16);
    const h = cssHeight;
    canvas.style.width = w + "px";
    canvas.style.height = h + "px";
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    return { ctx: ctx, w: w, h: h };
  }

  window.setChartWindow = function (minVal) {
    chartWindowMin = minVal;
    [5, 15, 30].forEach(function (v) {
      document.getElementById("win" + v).classList.toggle("active", v === minVal);
    });
    drawTempChart();
  };

  window.clearTempHistory = function () {
    tempHistory = [];
    drawTempChart();
    postAction("clear_temp_history");
  };

  window.drawTempChart = function () {
    const canvas = document.getElementById("tempCanvas");
    if (!canvas || canvas.offsetParent === null) return;
    const setup = setupCanvasHiDpi(canvas, 220);
    const ctx = setup.ctx, w = setup.w, h = setup.h;

    ctx.clearRect(0, 0, w, h);
    const pad = { l: 42, r: 14, t: 12, b: 24 };
    const pw = Math.max(40, w - pad.l - pad.r);
    const ph = Math.max(40, h - pad.t - pad.b);

    const nowMs = Date.now();
    const minMs = nowMs - chartWindowMin * 60 * 1000;
    const pts = tempHistory.filter(function (p) { return p.t >= minMs; });

    let yMin = 0, yMax = 280;
    if (document.getElementById("chartAutoScale").checked && pts.length > 0) {
      let lo = Infinity, hi = -Infinity;
      pts.forEach(function (p) {
        [p.ha, p.ht, p.ba, p.bt].forEach(function (v) {
          if (typeof v === "number") {
            if (v < lo) lo = v;
            if (v > hi) hi = v;
          }
        });
      });
      yMin = Math.max(0, Math.floor((lo - 8) / 10) * 10);
      yMax = Math.min(300, Math.max(yMin + 30, Math.ceil((hi + 12) / 10) * 10));
    }

    function xOf(t) {
      return pad.l + ((t - minMs) / (chartWindowMin * 60 * 1000)) * pw;
    }
    function yOf(v) {
      return pad.t + (1 - (v - yMin) / Math.max(1, yMax - yMin)) * ph;
    }

    // Siatka pozioma + etykiety Y
    ctx.strokeStyle = "#1f2937";
    ctx.fillStyle = "#8b949e";
    ctx.font = "11px sans-serif";
    ctx.lineWidth = 1;
    const yTicks = 5;
    for (let i = 0; i <= yTicks; i++) {
      const val = yMin + ((yMax - yMin) * i) / yTicks;
      const py = yOf(val);
      ctx.beginPath();
      ctx.moveTo(pad.l, py);
      ctx.lineTo(w - pad.r, py);
      ctx.stroke();
      ctx.fillText(Math.round(val) + "°", 4, py + 4);
    }

    // Siatka czasu X
    for (let m = 0; m <= chartWindowMin; m += Math.max(1, Math.floor(chartWindowMin / 5))) {
      const t = nowMs - m * 60 * 1000;
      const px = xOf(t);
      ctx.beginPath();
      ctx.moveTo(px, pad.t);
      ctx.lineTo(px, h - pad.b);
      ctx.stroke();
      const lbl = m === 0 ? (currentLang === "en" ? "now" : "teraz") : ("-" + m + "m");
      ctx.fillText(lbl, Math.max(pad.l, Math.min(w - 34, px - 12)), h - 6);
    }

    if (pts.length === 0) {
      ctx.fillStyle = "#64748b";
      ctx.fillText(tr("js_temp_collecting"), pad.l + 14, pad.t + ph / 2);
      tempPlotMeta = null;
      return;
    }

    function drawSeries(key, color, dashed) {
      ctx.save();
      ctx.strokeStyle = color;
      ctx.lineWidth = dashed ? 1.5 : 2.2;
      if (dashed) ctx.setLineDash([5, 4]);
      ctx.beginPath();
      pts.forEach(function (p, idx) {
        const px = xOf(p.t);
        const py = yOf(p[key] || 0);
        if (idx === 0) ctx.moveTo(px, py);
        else ctx.lineTo(px, py);
      });
      ctx.stroke();
      ctx.restore();
    }

    drawSeries("ht", "#fdba74", true);
    drawSeries("bt", "#93c5fd", true);
    drawSeries("ba", "#38bdf8", false);
    drawSeries("ha", "#fb923c", false);

    tempPlotMeta = { pts: pts, minMs: minMs, spanMs: chartWindowMin * 60 * 1000, pad: pad, pw: pw };
  };

  document.getElementById("tempCanvas").addEventListener("mousemove", function (ev) {
    const tip = document.getElementById("tempTooltip");
    if (!tempPlotMeta || tempPlotMeta.pts.length === 0) {
      tip.style.display = "none";
      return;
    }
    const rect = ev.target.getBoundingClientRect();
    const mx = ev.clientX - rect.left;
    const tHover = tempPlotMeta.minMs + ((mx - tempPlotMeta.pad.l) / tempPlotMeta.pw) * tempPlotMeta.spanMs;
    let best = null, bestD = Infinity;
    tempPlotMeta.pts.forEach(function (p) {
      const d = Math.abs(p.t - tHover);
      if (d < bestD) { bestD = d; best = p; }
    });
    if (!best) { tip.style.display = "none"; return; }
    const dt = new Date(best.t);
    const tsStr = dt.toTimeString().slice(0, 8);
    tip.textContent = tr("js_tooltip_temps", {
      ts: tsStr,
      ha: best.ha.toFixed(1),
      ht: best.ht.toFixed(0),
      ba: best.ba.toFixed(1),
      bt: best.bt.toFixed(0),
    });
    tip.style.left = Math.min(rect.width - 260, Math.max(8, mx + 10)) + "px";
    tip.style.top = "10px";
    tip.style.display = "block";
  });
  document.getElementById("tempCanvas").addEventListener("mouseleave", function () {
    document.getElementById("tempTooltip").style.display = "none";
  });

  /* ===================== HEATMAPA SIATKI UBL ===================== */
  function zToColor(z, minZ, maxZ) {
    if (z === null || z === undefined) return "#1e293b";
    const span = Math.max(0.08, maxZ - minZ);
    const mid = (maxZ + minZ) / 2;
    const norm = Math.max(-1, Math.min(1, (z - mid) / (span / 2)));
    if (norm < 0) {
      const t = 1 + norm;
      const r = Math.round(37 + t * 20);
      const g = Math.round(99 + t * 90);
      const b = Math.round(235 - t * 65);
      return "rgb(" + r + "," + g + "," + b + ")";
    } else {
      const t = norm;
      const r = Math.round(57 + t * 178);
      const g = Math.round(189 - t * 128);
      const b = Math.round(115 - t * 65);
      return "rgb(" + r + "," + g + "," + b + ")";
    }
  }

  function drawMeshHeatmap(mesh) {
    const canvas = document.getElementById("meshCanvas");
    if (!canvas || !mesh || !mesh.rows || !mesh.cols) return;
    if (canvas.offsetParent === null) return;
    const setup = setupCanvasHiDpi(canvas, 270);
    const ctx = setup.ctx, w = setup.w, h = setup.h;

    ctx.clearRect(0, 0, w, h);
    const pad = { l: 44, r: 22, t: 24, b: 30 };
    const gw = w - pad.l - pad.r;
    const gh = h - pad.t - pad.b;
    const cw = gw / mesh.cols;
    const ch = gh / mesh.rows;
    const minZ = typeof mesh.minZ === "number" ? mesh.minZ : -0.2;
    const maxZ = typeof mesh.maxZ === "number" ? mesh.maxZ : 0.2;
    const bounds = mesh.bounds || { xMin: 26, xMax: 204, yMin: 26, yMax: 204 };

    meshHitBoxes = [];
    for (let r = 0; r < mesh.rows; r++) {
      const rowVals = mesh.matrixRows[r] || [];
      const rowIdxLabel = (mesh.rowIndices && mesh.rowIndices[r] !== undefined) ? mesh.rowIndices[r] : (mesh.rows - 1 - r);
      const yFrac = mesh.rows > 1 ? (mesh.rows - 1 - r) / (mesh.rows - 1) : 0.5;
      const yMm = bounds.yMin + yFrac * (bounds.yMax - bounds.yMin);

      ctx.fillStyle = "#8b949e";
      ctx.font = "11px sans-serif";
      ctx.fillText(String(rowIdxLabel), 16, pad.t + r * ch + ch / 2 + 4);

      for (let c = 0; c < mesh.cols; c++) {
        const val = rowVals[c];
        const x = pad.l + c * cw;
        const y = pad.t + r * ch;
        const xFrac = mesh.cols > 1 ? c / (mesh.cols - 1) : 0.5;
        const xMm = bounds.xMin + xFrac * (bounds.xMax - bounds.xMin);

        ctx.fillStyle = zToColor(val, minZ, maxZ);
        ctx.fillRect(x + 1, y + 1, Math.max(4, cw - 2), Math.max(4, ch - 2));

        const isActive = mesh.activeCell && (mesh.activeCell.displayRow === r || mesh.activeCell.row === rowIdxLabel) && mesh.activeCell.col === c;
        if (isActive) {
          ctx.strokeStyle = "#fde047";
          ctx.lineWidth = 2.5;
          ctx.strokeRect(x + 2, y + 2, Math.max(2, cw - 4), Math.max(2, ch - 4));
        }

        ctx.fillStyle = val === null ? "#94a3b8" : "#0b0f17";
        ctx.font = "bold 11.5px ui-monospace, monospace";
        const txt = val === null ? "." : ((val >= 0 ? "+" : "") + val.toFixed(3));
        const tw = ctx.measureText(txt).width;
        ctx.fillText(txt, x + (cw - tw) / 2, y + ch / 2 + 4);

        meshHitBoxes.push({ x: x, y: y, w: cw, h: ch, row: rowIdxLabel, col: c, xMm: xMm, yMm: yMm, val: val });
      }
    }

    ctx.fillStyle = "#8b949e";
    ctx.font = "11px sans-serif";
    ctx.fillText(tr("js_back_lbl") + " (" + Math.round(bounds.xMin) + "," + Math.round(bounds.yMax) + ")", pad.l, 15);
    ctx.fillText("(" + Math.round(bounds.xMax) + "," + Math.round(bounds.yMax) + ")", w - pad.r - 60, 15);
    ctx.fillText(tr("js_front_lbl") + " (" + Math.round(bounds.xMin) + "," + Math.round(bounds.yMin) + ")", pad.l, h - 8);
    ctx.fillText("(" + Math.round(bounds.xMax) + "," + Math.round(bounds.yMin) + ")", w - pad.r - 58, h - 8);
  }

  document.getElementById("meshCanvas").addEventListener("mousemove", function (ev) {
    const tip = document.getElementById("meshTooltip");
    const rect = ev.target.getBoundingClientRect();
    const mx = ev.clientX - rect.left;
    const my = ev.clientY - rect.top;
    const hit = meshHitBoxes.find(function (b) {
      return mx >= b.x && mx <= b.x + b.w && my >= b.y && my <= b.y + b.h;
    });
    if (!hit) { tip.style.display = "none"; return; }
    const valStr = hit.val === null ? (currentLang === "en" ? "no probe (.)" : "brak pomiaru (.)") : ((hit.val >= 0 ? "+" : "") + hit.val.toFixed(3) + " mm");
    tip.textContent = (currentLang === "en" ? "Point [" : "Punkt [") + hit.col + "," + hit.row + "] (" + Math.round(hit.xMm) + "x" + Math.round(hit.yMm) + " mm): " + valStr;
    tip.style.left = Math.min(rect.width - 230, Math.max(8, mx + 10)) + "px";
    tip.style.top = Math.max(6, my - 26) + "px";
    tip.style.display = "block";
  });
  document.getElementById("meshCanvas").addEventListener("mouseleave", function () {
    document.getElementById("meshTooltip").style.display = "none";
  });

  function renderMeshData(mesh) {
    currentMesh = mesh;
    drawMeshHeatmap(mesh);

    const badge = document.getElementById("meshStatusBadge");
    if (mesh && mesh.rows > 0) {
      const lvlTxt = mesh.levelingEnabled === true ? "M420 ON" : mesh.levelingEnabled === false ? "M420 OFF" : "M420 ?";
      const okLbl = currentLang === "en" ? "Mesh OK" : "Siatka OK";
      const incLbl = currentLang === "en" ? "Mesh incomplete" : "Siatka niekompletna";
      badge.textContent = (mesh.valid ? okLbl : incLbl) + " | Slot " + (mesh.slot ?? "?") + " | " + lvlTxt;
      badge.className = mesh.valid ? "badge ok" : "badge warn";
    }

    const stats = document.getElementById("meshStatsRow");
    stats.innerHTML = "";
    if (mesh && typeof mesh.minZ === "number") {
      [
        ["Min", mesh.minZ.toFixed(3) + " mm"],
        ["Max", mesh.maxZ.toFixed(3) + " mm"],
        [tr("js_mesh_range"), mesh.rangeZ.toFixed(3) + " mm"],
        [tr("js_mesh_mean"), mesh.meanZ.toFixed(3) + " mm"],
        [tr("js_probe_stat_samples"), mesh.probedCount + "/" + mesh.totalCount],
        ["Fade Z", (mesh.fadeHeight !== null ? mesh.fadeHeight.toFixed(2) + " mm" : "--")],
      ].forEach(function (kv) {
        const s = document.createElement("span");
        s.className = "stat-pill";
        s.textContent = kv[0] + ": " + kv[1];
        stats.appendChild(s);
      });
    }

    const wrap = document.getElementById("meshTableWrap");
    if (!mesh || !mesh.rows) {
      wrap.textContent = currentLang === "en" ? "No mesh data." : "Brak danych siatki.";
      return;
    }
    const tbl = document.createElement("table");
    tbl.className = "mesh-table";
    const thead = document.createElement("tr");
    const th0 = document.createElement("th");
    th0.textContent = "Y \\ X";
    thead.appendChild(th0);
    for (let c = 0; c < mesh.cols; c++) {
      const th = document.createElement("th");
      th.textContent = String(c);
      thead.appendChild(th);
    }
    tbl.appendChild(thead);

    for (let r = 0; r < mesh.rows; r++) {
      const rowEl = document.createElement("tr");
      const rIdx = mesh.rowIndices[r] ?? (mesh.rows - 1 - r);
      const th = document.createElement("th");
      th.textContent = String(rIdx);
      rowEl.appendChild(th);
      for (let c = 0; c < mesh.cols; c++) {
        const td = document.createElement("td");
        const v = mesh.matrixRows[r][c];
        td.textContent = v === null ? "." : ((v >= 0 ? "+" : "") + v.toFixed(3));
        td.style.background = v === null ? "#131923" : zToColor(v, mesh.minZ, mesh.maxZ);
        td.style.color = v === null ? "#64748b" : "#0b0f17";
        td.style.fontWeight = "600";
        rowEl.appendChild(td);
      }
      tbl.appendChild(rowEl);
    }
    wrap.innerHTML = "";
    wrap.appendChild(tbl);
  }

  /* ===================== PROBE TEST CHART ===================== */
  function drawProbeChart(res) {
    lastProbeResult = res;
    const canvas = document.getElementById("probeCanvas");
    if (!canvas || canvas.offsetParent === null) return;
    const setup = setupCanvasHiDpi(canvas, 190);
    const ctx = setup.ctx, w = setup.w, h = setup.h;
    ctx.clearRect(0, 0, w, h);

    const pad = { l: 56, r: 16, t: 16, b: 26 };
    const pw = w - pad.l - pad.r;
    const ph = h - pad.t - pad.b;

    const samples = (res && Array.isArray(res.samples)) ? res.samples : [];
    if (samples.length === 0) {
      ctx.fillStyle = "#8b949e";
      ctx.font = "12px sans-serif";
      const msg = (res && typeof res.mean === "number")
        ? tr("js_probe_no_samples", { mean: res.mean.toFixed(4), sigma: Number(res.sigma || 0).toFixed(5) })
        : tr("js_probe_empty");
      ctx.fillText(msg, pad.l, pad.t + ph / 2);
      return;
    }

    const zs = samples.map(function (s) { return s.z; });
    const mean = res.mean ?? (zs.reduce(function (a, b) { return a + b; }, 0) / zs.length);
    const sigma = res.sigma || 0;
    const lo = Math.min.apply(null, zs) - 0.004;
    const hi = Math.max.apply(null, zs) + 0.004;
    const span = Math.max(0.015, hi - lo);

    function xOf(idx) {
      return pad.l + ((idx + 0.5) / samples.length) * pw;
    }
    function yOf(z) {
      return pad.t + (1 - (z - lo) / span) * ph;
    }

    // Pasmo +/- 1 sigma
    if (sigma > 0) {
      const yTop = yOf(mean + sigma);
      const yBot = yOf(mean - sigma);
      ctx.fillStyle = "rgba(56, 189, 248, 0.14)";
      ctx.fillRect(pad.l, yTop, pw, Math.max(2, yBot - yTop));
    }

    // Siatka i oś Y
    ctx.strokeStyle = "#1f2937";
    ctx.fillStyle = "#8b949e";
    ctx.font = "11px ui-monospace, monospace";
    for (let i = 0; i <= 4; i++) {
      const zv = lo + (span * i) / 4;
      const py = yOf(zv);
      ctx.beginPath();
      ctx.moveTo(pad.l, py);
      ctx.lineTo(w - pad.r, py);
      ctx.stroke();
      ctx.fillText(zv.toFixed(3), 4, py + 4);
    }

    // Linia średniej
    const yMean = yOf(mean);
    ctx.save();
    ctx.strokeStyle = "#4ade80";
    ctx.lineWidth = 1.6;
    ctx.setLineDash([5, 4]);
    ctx.beginPath();
    ctx.moveTo(pad.l, yMean);
    ctx.lineTo(w - pad.r, yMean);
    ctx.stroke();
    ctx.restore();

    // Próbki jako słupki od średniej + punkty
    samples.forEach(function (s, idx) {
      const px = xOf(idx);
      const py = yOf(s.z);
      ctx.strokeStyle = "#60a5fa";
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.moveTo(px, yMean);
      ctx.lineTo(px, py);
      ctx.stroke();

      ctx.fillStyle = "#93c5fd";
      ctx.beginPath();
      ctx.arc(px, py, 4, 0, Math.PI * 2);
      ctx.fill();

      ctx.fillStyle = "#94a3b8";
      ctx.font = "10px sans-serif";
      ctx.fillText("#" + s.index, px - 6, h - 7);
    });
  }

  /* ===================== BED TRAMMING WIZUALIZACJA ===================== */
  function drawTrammingCanvas(tramData) {
    lastTramResult = tramData || null;
    const canvas = document.getElementById("tramCanvas");
    if (!canvas || canvas.offsetParent === null) return;
    const setup = setupCanvasHiDpi(canvas, 210);
    const ctx = setup.ctx, w = setup.w, h = setup.h;
    ctx.clearRect(0, 0, w, h);

    const bx = 28, by = 18, bw = w - 56, bh = h - 36;
    ctx.fillStyle = "#111827";
    ctx.strokeStyle = "#334155";
    ctx.lineWidth = 1.5;
    ctx.fillRect(bx, by, bw, bh);
    ctx.strokeRect(bx, by, bw, bh);

    // Krzyz osi srodkowej
    ctx.strokeStyle = "#1e293b";
    ctx.beginPath();
    ctx.moveTo(bx + bw / 2, by);
    ctx.lineTo(bx + bw / 2, by + bh);
    ctx.moveTo(bx, by + bh / 2);
    ctx.lineTo(bx + bw, by + bh / 2);
    ctx.stroke();

    const analysis = tramData && tramData.analysis ? tramData.analysis : null;
    const advice = analysis && analysis.advice ? analysis.advice : {};
    const layout = [
      { key: "BL", label: tr("corner_bl"), x: bx + 12, y: by + 12 },
      { key: "BR", label: tr("corner_br"), x: bx + bw - 12, y: by + 12, right: true },
      { key: "FL", label: tr("corner_fl"), x: bx + 12, y: by + bh - 12, bottom: true },
      { key: "FR", label: tr("corner_fr"), x: bx + bw - 12, y: by + bh - 12, right: true, bottom: true },
    ];

    layout.forEach(function (pt) {
      const info = advice[pt.key];
      const boxW = Math.min(185, bw * 0.44);
      const boxH = 62;
      const rx = pt.right ? (pt.x - boxW) : pt.x;
      const ry = pt.bottom ? (pt.y - boxH) : pt.y;

      let border = "#334155";
      let bg = "#161e2b";
      if (info) {
        const ad = Math.abs(info.delta || 0);
        if (ad <= 0.025) { border = "#4ade80"; bg = "#133122"; }
        else if (ad <= 0.09) { border = "#fbbf24"; bg = "#2f230f"; }
        else { border = "#f87171"; bg = "#35171e"; }
      }
      ctx.fillStyle = bg;
      ctx.strokeStyle = border;
      ctx.lineWidth = 2;
      ctx.fillRect(rx, ry, boxW, boxH);
      ctx.strokeRect(rx, ry, boxW, boxH);

      ctx.fillStyle = "#e6edf3";
      ctx.font = "bold 11.5px sans-serif";
      ctx.fillText(pt.label, rx + 8, ry + 16);

      ctx.font = "bold 12px ui-monospace, monospace";
      if (info) {
        const dSign = info.delta >= 0 ? "+" : "";
        ctx.fillStyle = "#ffffff";
        ctx.fillText("Z:" + info.z.toFixed(3) + "  Δ:" + dSign + info.delta.toFixed(3), rx + 8, ry + 34);
        ctx.fillStyle = border;
        ctx.font = "11px sans-serif";
        ctx.fillText(info.text, rx + 8, ry + 52);
      } else {
        ctx.fillStyle = "#8b949e";
        ctx.font = "11px sans-serif";
        ctx.fillText(currentLang === "en" ? "Waiting for G30 / G35" : "Oczekuje na G30 / G35", rx + 8, ry + 38);
      }
    });
  }

  /* ===================== WYKRES TERMICZNY MPC / BED PID ===================== */
  function drawThermalTuneChart(canvasId, stream, colorActual, colorTarget, emptyMsg) {
    const canvas = document.getElementById(canvasId);
    if (!canvas || canvas.offsetParent === null) return;
    const setup = setupCanvasHiDpi(canvas, 180);
    const ctx = setup.ctx, w = setup.w, h = setup.h;
    ctx.clearRect(0, 0, w, h);

    const pad = { l: 42, r: 34, t: 12, b: 22 };
    const pw = Math.max(40, w - pad.l - pad.r);
    const ph = Math.max(40, h - pad.t - pad.b);

    const pts = (stream && Array.isArray(stream.points)) ? stream.points : [];
    if (pts.length === 0) {
      ctx.fillStyle = "#64748b";
      ctx.font = "11.5px sans-serif";
      ctx.fillText(emptyMsg, pad.l, pad.t + ph / 2);
      return;
    }

    let lo = Infinity, hi = -Infinity;
    pts.forEach(function (p) {
      if (p.temp < lo) lo = p.temp;
      if (p.temp > hi) hi = p.temp;
      if (p.target > 0) {
        if (p.target < lo) lo = p.target;
        if (p.target > hi) hi = p.target;
      }
    });
    const yMin = Math.max(0, Math.floor((lo - 5) / 5) * 5);
    const yMax = Math.max(yMin + 15, Math.ceil((hi + 5) / 5) * 5);
    const xOf = function (i) { return pad.l + (pts.length > 1 ? (i / (pts.length - 1)) * pw : pw / 2); };
    const yOf = function (v) { return pad.t + (1 - (v - yMin) / Math.max(1, yMax - yMin)) * ph; };
    const yPwm = function (pct) { return pad.t + (1 - Math.max(0, Math.min(100, pct)) / 100) * ph; };

    // Siatka Y
    ctx.strokeStyle = "#1f2937";
    ctx.fillStyle = "#8b949e";
    ctx.font = "10.5px sans-serif";
    for (let i = 0; i <= 4; i++) {
      const val = yMin + ((yMax - yMin) * i) / 4;
      const py = yOf(val);
      ctx.beginPath();
      ctx.moveTo(pad.l, py);
      ctx.lineTo(w - pad.r, py);
      ctx.stroke();
      ctx.fillText(Math.round(val) + "°", 4, py + 4);
    }

    // Tlo PWM grzalki (prawa os 0..100%)
    ctx.fillStyle = "rgba(234, 179, 8, 0.14)";
    ctx.beginPath();
    ctx.moveTo(xOf(0), pad.t + ph);
    pts.forEach(function (p, i) { ctx.lineTo(xOf(i), yPwm(p.pwm || 0)); });
    ctx.lineTo(xOf(pts.length - 1), pad.t + ph);
    ctx.closePath();
    ctx.fill();
    ctx.fillStyle = "#eab308";
    ctx.fillText("PWM", w - pad.r + 4, pad.t + 10);

    // Linia targetu
    if (pts[0].target > 0) {
      ctx.save();
      ctx.strokeStyle = colorTarget;
      ctx.lineWidth = 1.4;
      ctx.setLineDash([5, 4]);
      ctx.beginPath();
      pts.forEach(function (p, i) {
        const px = xOf(i), py = yOf(p.target);
        if (i === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
      });
      ctx.stroke();
      ctx.restore();
    }

    // Znaczniki cykli PID
    pts.forEach(function (p, i) {
      if (p.cycleMark) {
        const px = xOf(i);
        ctx.strokeStyle = "rgba(74, 222, 128, 0.6)";
        ctx.lineWidth = 1.2;
        ctx.beginPath();
        ctx.moveTo(px, pad.t);
        ctx.lineTo(px, pad.t + ph);
        ctx.stroke();
      }
    });

    // Krzywa temperatury
    ctx.strokeStyle = colorActual;
    ctx.lineWidth = 2.2;
    ctx.beginPath();
    pts.forEach(function (p, i) {
      const px = xOf(i), py = yOf(p.temp);
      if (i === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
    });
    ctx.stroke();
  }

  /* ===================== MOTYWY LCD C11 ===================== */
  function dwinToRgb888(rgb) {
    const r = Math.max(0, Math.min(31, Number((rgb && rgb[0]) || 0)));
    const g = Math.max(0, Math.min(63, Number((rgb && rgb[1]) || 0)));
    const b = Math.max(0, Math.min(31, Number((rgb && rgb[2]) || 0)));
    return [Math.round(r * 255 / 31), Math.round(g * 255 / 63), Math.round(b * 255 / 31)];
  }
  function dwinToCss(ekey) {
    const rgb = dwinToRgb888(lcdTheme[String(ekey)] || [0, 0, 0]);
    return "rgb(" + rgb[0] + "," + rgb[1] + "," + rgb[2] + ")";
  }
  function dwinToHex(rgb) {
    const c = dwinToRgb888(rgb);
    return "#" + c.map(function (v) { return v.toString(16).padStart(2, "0"); }).join("");
  }
  function hexToDwin(hex) {
    const m = /^#?([0-9a-f]{6})$/i.exec(hex || "");
    if (!m) return [0, 0, 0];
    const num = parseInt(m[1], 16);
    const r8 = (num >> 16) & 255, g8 = (num >> 8) & 255, b8 = num & 255;
    return [Math.round(r8 * 31 / 255), Math.round(g8 * 63 / 255), Math.round(b8 * 31 / 255)];
  }

  function drawLcdPreviewCanvas() {
    const canvas = document.getElementById("lcdPreviewCanvas");
    if (!canvas || canvas.offsetParent === null) return;
    const setup = setupCanvasHiDpi(canvas, 390);
    const ctx = setup.ctx, w = setup.w, h = setup.h;
    ctx.clearRect(0, 0, w, h);

    const sw = Math.min(256, w - 16);
    const sh = 374;
    const sx = (w - sw) / 2;
    const sy = 8;

    // Ramka i tlo (E2)
    ctx.fillStyle = dwinToCss(2);
    ctx.fillRect(sx, sy, sw, sh);
    ctx.strokeStyle = "#475569";
    ctx.lineWidth = 2;
    ctx.strokeRect(sx, sy, sw, sh);

    // Title Bar (E4 bg, E5 text)
    ctx.fillStyle = dwinToCss(4);
    ctx.fillRect(sx + 1, sy + 1, sw - 2, 30);
    ctx.fillStyle = dwinToCss(5);
    ctx.font = "bold 13px sans-serif";
    ctx.fillText("MRiscoC ProUI", sx + 12, sy + 20);

    // Kafelki menu glownego (E3 cursor, E7 selected, E6 text)
    const items = currentLang === "en"
      ? ["Print", "Prepare", "Control", "Leveling"]
      : ["Drukuj (Print)", "Przygotuj", "Sterowanie", "Poziomowanie"];
    items.forEach(function (lbl, idx) {
      const ix = sx + 12 + (idx % 2) * ((sw - 32) / 2 + 8);
      const iy = sy + 42 + Math.floor(idx / 2) * 58;
      const iw = (sw - 32) / 2;
      const ih = 48;
      ctx.fillStyle = idx === 0 ? dwinToCss(7) : dwinToCss(2);
      ctx.fillRect(ix, iy, iw, ih);
      ctx.strokeStyle = idx === 0 ? dwinToCss(3) : dwinToCss(8);
      ctx.lineWidth = idx === 0 ? 2.5 : 1;
      ctx.strokeRect(ix, iy, iw, ih);
      ctx.fillStyle = idx === 0 ? dwinToCss(9) : dwinToCss(6);
      ctx.font = "bold 11.5px sans-serif";
      ctx.fillText(lbl, ix + 10, iy + 28);
    });

    // Linia podzialu (E8)
    ctx.strokeStyle = dwinToCss(8);
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.moveTo(sx + 8, sy + 166);
    ctx.lineTo(sx + sw - 8, sy + 166);
    ctx.stroke();

    // Pasek postepu (E17 barFill, E16 pctFg)
    ctx.fillStyle = "#0b0e14";
    ctx.fillRect(sx + 14, sy + 178, sw - 28, 20);
    ctx.fillStyle = dwinToCss(17);
    ctx.fillRect(sx + 14, sy + 178, (sw - 28) * 0.64, 20);
    ctx.fillStyle = dwinToCss(16);
    ctx.font = "bold 11.5px sans-serif";
    ctx.fillText(currentLang === "en" ? "64%  SD Print" : "64%  Zapis SD", sx + sw / 2 - 36, sy + 192);

    // Mini okienko Popup (E12/E13) i Alert (E14/E15)
    ctx.fillStyle = dwinToCss(12);
    ctx.fillRect(sx + 14, sy + 208, (sw - 34) / 2, 46);
    ctx.fillStyle = dwinToCss(13);
    ctx.font = "11px sans-serif";
    ctx.fillText("Popup OK", sx + 24, sy + 235);

    ctx.fillStyle = dwinToCss(14);
    ctx.fillRect(sx + 20 + (sw - 34) / 2, sy + 208, (sw - 34) / 2, 46);
    ctx.fillStyle = dwinToCss(15);
    ctx.fillText("Alert Temp!", sx + 28 + (sw - 34) / 2, sy + 235);

    // Wskazniki temperatur & koordynatow (E18 indFg, E19 coordFg)
    ctx.fillStyle = dwinToCss(6);
    ctx.font = "11px sans-serif";
    ctx.fillText(currentLang === "en" ? "Hotend:" : "Dysza:", sx + 14, sy + 280);
    ctx.fillText(tr("js_lcd_bed"), sx + sw / 2 + 4, sy + 280);
    ctx.fillStyle = dwinToCss(18);
    ctx.font = "bold 13px ui-monospace, monospace";
    ctx.fillText("205 / 205", sx + 14, sy + 298);
    ctx.fillText("60 / 60", sx + sw / 2 + 4, sy + 298);

    ctx.fillStyle = dwinToCss(19);
    ctx.font = "12px ui-monospace, monospace";
    ctx.fillText("X:115.0  Y:115.0  Z:+0.20", sx + 14, sy + 324);

    // Pasek statusu na dole (E10 bg, E11 fg)
    ctx.fillStyle = dwinToCss(10);
    ctx.fillRect(sx + 1, sy + sh - 34, sw - 2, 33);
    ctx.fillStyle = dwinToCss(11);
    ctx.font = "bold 11.5px sans-serif";
    ctx.fillText("Ender 3 V2 Bridge Ready", sx + 12, sy + sh - 13);
  }

  function renderLcdThemeEditor() {
    const sel = document.getElementById("lcdPresetSelect");
    if (sel && sel.options.length === 0) {
      Object.keys(lcdPresets).forEach(function (k) {
        const o = document.createElement("option");
        o.value = k;
        o.textContent = (currentLang === "en" && lcdPresets[k].nameEn) ? lcdPresets[k].nameEn : (lcdPresets[k].name || k);
        sel.appendChild(o);
      });
    }

    const list = document.getElementById("lcdElementsList");
    if (!list) return;
    list.innerHTML = "";
    lcdElements.forEach(function (el) {
      const ekey = String(el.e);
      const cur = lcdTheme[ekey] ? lcdTheme[ekey].slice() : el.default.slice();
      lcdTheme[ekey] = cur;

      const row = document.createElement("div");
      row.className = "lcd-row";

      const lbl = document.createElement("span");
      lbl.className = "sub";
      lbl.style.color = "#cbd5e1";
      lbl.textContent = "E" + el.e + " " + ((currentLang === "en" && el.labelEn) ? el.labelEn : el.label);

      const cp = document.createElement("input");
      cp.type = "color";
      cp.value = dwinToHex(cur);

      const mkNum = function (idx, maxVal) {
        const inp = document.createElement("input");
        inp.type = "number";
        inp.min = "0";
        inp.max = String(maxVal);
        inp.value = cur[idx];
        inp.oninput = function () {
          const v = Math.max(0, Math.min(maxVal, parseInt(inp.value || "0", 10) || 0));
          lcdTheme[ekey][idx] = v;
          cp.value = dwinToHex(lcdTheme[ekey]);
          drawLcdPreviewCanvas();
        };
        return inp;
      };
      const inR = mkNum(0, 31);
      const inG = mkNum(1, 63);
      const inB = mkNum(2, 31);

      cp.oninput = function () {
        const dwin = hexToDwin(cp.value);
        lcdTheme[ekey] = dwin;
        inR.value = dwin[0];
        inG.value = dwin[1];
        inB.value = dwin[2];
        drawLcdPreviewCanvas();
      };

      row.appendChild(lbl);
      row.appendChild(cp);
      row.appendChild(inR);
      row.appendChild(inG);
      row.appendChild(inB);
      list.appendChild(row);
    });
    drawLcdPreviewCanvas();
  }

  /* ===================== KINEMATYKA I PARK (C100-C125) ===================== */
  function readOptNum(id) {
    const raw = document.getElementById(id).value.trim();
    if (raw === "") return null;
    const n = Number(raw);
    return Number.isFinite(n) ? n : NaN;
  }

  function readKinForm() {
    return {
      c100X: readOptNum("c100X"),
      c100Y: readOptNum("c100Y"),
      c100Z: readOptNum("c100Z"),
      c101X: readOptNum("c101X"),
      c101Y: readOptNum("c101Y"),
      c101Z: readOptNum("c101Z"),
      c102X: readOptNum("c102X"),
      c102Y: readOptNum("c102Y"),
      c125X: readOptNum("c125X"),
      c125Y: readOptNum("c125Y"),
      c125Z: readOptNum("c125Z"),
    };
  }

  function validateKinClient(k) {
    const req = ["c100X", "c100Y", "c101X", "c101Y", "c101Z", "c102X", "c102Y", "c125X", "c125Y", "c125Z"];
    for (let i = 0; i < req.length; i++) {
      if (k[req[i]] === null || Number.isNaN(k[req[i]])) {
        return tr("js_kin_missing");
      }
    }
    if (k.c100Z !== null && Number.isNaN(k.c100Z)) return tr("js_kin_bad_z");
    if (!(k.c100X < k.c102X && k.c102X <= k.c101X)) {
      return tr("js_kin_err_x");
    }
    if (!(k.c100Y < k.c102Y && k.c102Y <= k.c101Y)) {
      return tr("js_kin_err_y");
    }
    if (k.c100Z !== null && !(k.c100Z < k.c101Z)) {
      return tr("js_kin_err_z");
    }
    const zFloor = k.c100Z === null ? 0 : k.c100Z;
    if (!(k.c100X <= k.c125X && k.c125X <= k.c101X)) {
      return currentLang === "en"
        ? "C125 Park X is outside physical bounds C100..C101 X."
        : "C125 Park X poza zakresem fizycznym C100..C101 X.";
    }
    if (!(k.c100Y <= k.c125Y && k.c125Y <= k.c101Y)) {
      return currentLang === "en"
        ? "C125 Park Y is outside physical bounds C100..C101 Y."
        : "C125 Park Y poza zakresem fizycznym C100..C101 Y.";
    }
    if (!(zFloor <= k.c125Z && k.c125Z <= k.c101Z)) {
      return currentLang === "en"
        ? ("C125 Park Z is outside range " + zFloor + ".." + k.c101Z + " mm.")
        : ("C125 Park Z poza zakresem " + zFloor + ".." + k.c101Z + " mm.");
    }
    return "";
  }

  function drawKinEnvelopeCanvas(k, errMsg) {
    const canvas = document.getElementById("kinEnvelopeCanvas");
    if (!canvas) return;
    const { ctx, w, h } = setupCanvasHiDpi(canvas, 205);
    ctx.clearRect(0, 0, w, h);
    ctx.fillStyle = "#0b0f17";
    ctx.fillRect(0, 0, w, h);

    if (!k || [k.c100X, k.c100Y, k.c101X, k.c101Y, k.c102X, k.c102Y, k.c125X, k.c125Y].some(function (v) { return v === null || Number.isNaN(v); })) {
      ctx.fillStyle = "#9ca3af";
      ctx.font = "12px sans-serif";
      ctx.fillText(tr("js_kin_no_data"), 16, h / 2);
      return;
    }

    const minX = Math.min(0, k.c100X, k.c125X) - 10;
    const maxX = Math.max(250, k.c101X, k.c102X, k.c125X) + 15;
    const minY = Math.min(0, k.c100Y, k.c125Y) - 10;
    const maxY = Math.max(235, k.c101Y, k.c102Y, k.c125Y) + 15;
    const padL = 36, padR = 16, padT = 18, padB = 22;
    const pw = Math.max(40, w - padL - padR), ph = Math.max(40, h - padT - padB);
    const scale = Math.min(pw / Math.max(1, maxX - minX), ph / Math.max(1, maxY - minY));
    const drawW = (maxX - minX) * scale;
    const drawH = (maxY - minY) * scale;
    const ox = padL + (pw - drawW) / 2;
    const oy = padT + (ph - drawH) / 2;
    function tx(x) { return ox + (x - minX) * scale; }
    function ty(y) { return oy + drawH - (y - minY) * scale; }

    // Obszar fizyczny C100..C101
    const fx0 = tx(k.c100X), fy1 = ty(k.c101Y);
    const fw = Math.max(2, tx(k.c101X) - fx0), fh = Math.max(2, ty(k.c100Y) - fy1);
    ctx.fillStyle = "rgba(59, 130, 246, 0.10)";
    ctx.fillRect(fx0, fy1, fw, fh);
    ctx.strokeStyle = "#3b82f6";
    ctx.setLineDash([4, 3]);
    ctx.strokeRect(fx0, fy1, fw, fh);
    ctx.setLineDash([]);

    // Obszar uzytkowy stolu (0..C102)
    const bx0 = tx(0), by1 = ty(k.c102Y);
    const bw = Math.max(2, tx(k.c102X) - bx0), bh = Math.max(2, ty(0) - by1);
    ctx.fillStyle = "rgba(34, 197, 94, 0.14)";
    ctx.fillRect(bx0, by1, bw, bh);
    ctx.strokeStyle = "#22c55e";
    ctx.lineWidth = 1.4;
    ctx.strokeRect(bx0, by1, bw, bh);
    ctx.lineWidth = 1;

    // Etykiety granic
    ctx.fillStyle = "#86efac";
    ctx.font = "10.5px sans-serif";
    ctx.fillText(tr("js_kin_bed_lbl", { x: k.c102X, y: k.c102Y }), bx0 + 5, by1 + 13);
    ctx.fillStyle = "#93c5fd";
    ctx.fillText((currentLang === "en" ? "Phys. C101 (" : "Fiz. C101 (") + k.c101X + "," + k.c101Y + ")", fx0 + 5, fy1 - 4);

    // Punkt parkowania C125
    const px = tx(k.c125X), py = ty(k.c125Y);
    ctx.strokeStyle = errMsg ? "#f87171" : "#fbbf24";
    ctx.beginPath();
    ctx.moveTo(px - 7, py); ctx.lineTo(px + 7, py);
    ctx.moveTo(px, py - 7); ctx.lineTo(px, py + 7);
    ctx.stroke();
    ctx.fillStyle = errMsg ? "#ef4444" : "#f59e0b";
    ctx.beginPath();
    ctx.arc(px, py, 5, 0, Math.PI * 2);
    ctx.fill();

    ctx.fillStyle = "#fde68a";
    ctx.font = "11px sans-serif";
    const pLbl = "Park (" + k.c125X + "," + k.c125Y + ", Z" + (k.c125Z ?? 0) + ")";
    const alignRight = px > (ox + drawW * 0.65);
    ctx.textAlign = alignRight ? "right" : "left";
    ctx.fillText(pLbl, alignRight ? px - 8 : px + 8, Math.max(padT + 10, py - 6));
    ctx.textAlign = "left";
  }

  window.updateKinPreview = function () {
    const k = readKinForm();
    const err = validateKinClient(k);
    const msgEl = document.getElementById("kinValidationMsg");
    const badge = document.getElementById("kinEnvelopeBadge");
    if (err) {
      msgEl.style.color = "var(--err-fg)";
      msgEl.textContent = err;
      badge.className = "badge err";
      badge.textContent = tr("js_kin_badge_err");
    } else {
      msgEl.style.color = "var(--ok-fg)";
      msgEl.textContent = tr("js_kin_valid", {
        x0: k.c100X,
        y0: k.c100Y,
        z0: (k.c100Z !== null ? "," + k.c100Z : ""),
        bx: k.c102X,
        by: k.c102Y,
        mx: k.c101X,
        my: k.c101Y,
        mz: k.c101Z,
      });
      badge.className = "badge ok";
      badge.textContent = tr("js_kin_badge_ok", {
        bx: k.c102X,
        by: k.c102Y,
        mx: k.c101X,
        my: k.c101Y,
        mz: k.c101Z,
      });
    }
    drawKinEnvelopeCanvas(k, err);
  };

  /* ===================== TABELE POROWNAWCZE ===================== */
  function renderCompareTable(targetId, keys, before, after) {
    const wrap = document.getElementById(targetId);
    if (!before && !after) { wrap.innerHTML = ""; return; }
    const tbl = document.createElement("table");
    tbl.className = "cmp-table";
    const hdr = document.createElement("tr");
    [tr("js_cmp_param"), tr("js_cmp_before"), tr("js_cmp_after"), tr("js_cmp_delta")].forEach(function (h) {
      const th = document.createElement("th");
      th.textContent = h;
      hdr.appendChild(th);
    });
    tbl.appendChild(hdr);

    keys.forEach(function (k) {
      const b = before ? before[k] : null;
      const a = after ? after[k] : null;
      const rowEl = document.createElement("tr");
      const digits = (k === "R" || k === "A" || k === "F" || k === "H") ? 4 : 2;
      const cells = [
        k,
        typeof b === "number" ? b.toFixed(digits) : "--",
        typeof a === "number" ? a.toFixed(digits) : "--",
        (typeof b === "number" && typeof a === "number")
          ? (((a - b) >= 0 ? "+" : "") + (a - b).toFixed(digits))
          : "--",
      ];
      cells.forEach(function (txt) {
        const td = document.createElement("td");
        td.textContent = txt;
        rowEl.appendChild(td);
      });
      tbl.appendChild(rowEl);
    });
    wrap.innerHTML = "";
    wrap.appendChild(tbl);
  }

  /* ===================== STATUS + M503 SYNC ===================== */
  function renderStatus(msg) {
    const httpBadge = document.getElementById("httpBadge");
    const usbBadge = document.getElementById("usbBadge");
    const sdBadge = document.getElementById("sdBadge");
    const sysMeta = document.getElementById("sysMeta");
    const sdProg = document.getElementById("sdProg");
    const qBadge = document.getElementById("quickTempBadge");

    if (!msg.bridgeOnline) {
      lastBridgeStatus = {};
      httpBadge.textContent = tr("js_bridge_offline");
      httpBadge.className = "badge err";
      usbBadge.textContent = tr("js_usb_unknown");
      usbBadge.className = "badge warn";
      sdBadge.textContent = "SD: --";
      sdBadge.className = "badge warn";
      sysMeta.textContent = tr("js_target_host", { host: (msg.effectiveHost || msg.configuredHost || "--") });
      bridgeWasOffline = true;
      if (msg.error) showBanner(tr("js_no_bridge_conn", { err: msg.error }), "err", "bridge_offline");
      renderSdFilesTable();
      return;
    }

    if (bridgeWasOffline) {
      bridgeWasOffline = false;
      if (bannerSource === "bridge_offline") {
        showBanner("", "info", "bridge_offline");
      }
    }

    const st = msg.status || {};
    lastBridgeStatus = st;
    httpBadge.textContent = tr("js_bridge_online");
    httpBadge.className = "badge ok";

    if (st.connected) {
      usbBadge.textContent = tr("js_usb_connected");
      usbBadge.className = "badge ok";
    } else {
      usbBadge.textContent = tr("js_usb_offline");
      usbBadge.className = "badge err";
    }

    if (st.sdBusy && st.sdTotal > 0) {
      const pct = Math.round((100 * (st.sdProgress || 0)) / st.sdTotal);
      const srcTag = (st.spoolSource && st.spoolSource !== "none") ? (" [" + st.spoolSource + "]") : "";
      sdBadge.textContent = tr("js_sd_writing", { pct: pct, src: srcTag });
      sdBadge.className = "badge warn";
      sdProg.style.display = "block";
      sdProg.max = st.sdTotal;
      sdProg.value = st.sdProgress || 0;
    } else {
      sdBadge.textContent = st.sdBusy ? tr("js_sd_busy") : tr("js_sd_ready");
      sdBadge.className = st.sdBusy ? "badge warn" : "badge ok";
      sdProg.style.display = "none";
    }

    const ha = Number(st.hotendActual || 0);
    const ht = Number(st.hotendTarget || 0);
    const ba = Number(st.bedActual || 0);
    const bt = Number(st.bedTarget || 0);
    document.getElementById("hotendActual").innerHTML = ha.toFixed(1) + " &deg;C";
    document.getElementById("hotendTarget").textContent = tr("lbl_target_c", { t: ht.toFixed(0) });
    document.getElementById("bedActual").innerHTML = ba.toFixed(1) + " &deg;C";
    document.getElementById("bedTarget").textContent = tr("lbl_target_c", { t: bt.toFixed(0) });
    qBadge.textContent = "T: " + ha.toFixed(1) + "/" + ht.toFixed(0) + " | B: " + ba.toFixed(1) + "/" + bt.toFixed(0);
    qBadge.className = (ht > 0 || bt > 0) ? "badge warn" : "badge ok";

    if (msg.tempPoint) {
      tempHistory.push(msg.tempPoint);
      if (tempHistory.length > 900) tempHistory.shift();
      drawTempChart();
    }

    const psramMb = (Number(st.freePsram || 0) / 1048576).toFixed(2);
    const fsFreeMb = (Number(st.fsFree || 0) / 1048576).toFixed(2);
    const fsTotalMb = (Number(st.fsTotal || 0) / 1048576).toFixed(2);
    const rssi = st.wifiRssi ? (st.wifiRssi + " dBm") : "--";
    const activeHost = msg.effectiveHost || msg.configuredHost || "--";
    const lastSpool = (st.lastSpoolSource && st.lastSpoolSource !== "none") ? (" (" + st.lastSpoolSource + ((st.lastTransferMode && st.lastTransferMode !== "none") ? ("/" + String(st.lastTransferMode).toUpperCase()) : "") + ")") : "";
    const bftLabel = st.bftDetected ? (st.bftSupported ? (st.bftEnabled ? "BFT M28 B1" : "ASCII M28") : (currentLang === "en" ? "No BFT" : "Brak BFT")) : "M115 ?";
    sysMeta.textContent =
      "Host: " + activeHost +
      " | FW: " + (st.fwVersion || "--") +
      " | Wi-Fi: " + rssi +
      " | " + bftLabel +
      " | PSRAM: " + psramMb + " MB" +
      " | FS: " + fsFreeMb + "/" + fsTotalMb + " MB" +
      " | Resend: " + (st.resendTotal || 0) + lastSpool +
      " | USB Drop/Err: " + (st.usbRxDrop || 0) + "/" + (st.usbRxErr || 0);
    document.getElementById("sdSpoolPill").textContent = currentLang === "en"
      ? ("Hybrid spooler: PSRAM \u2264 6 MB | LittleFS > 6 MB (free: " + fsFreeMb + " MB)")
      : ("Bufor hybrydowy: PSRAM \u2264 6 MB | LittleFS > 6 MB (wolne: " + fsFreeMb + " MB)");
    updateBftStatusUi(st);
    renderSdButtonsState();

    const bridgeErr = st.lastError ? String(st.lastError) : "";
    if (bridgeErr) {
      if (bridgeErr !== lastBridgeErr) {
        showBanner(tr("js_last_bridge_err", { err: bridgeErr }), "err", "bridge_last_err");
      }
      lastBridgeErr = bridgeErr;
    } else {
      lastBridgeErr = "";
      if (bannerSource === "bridge_last_err") {
        showBanner("", "info", "bridge_last_err");
      }
    }
  }

  function applyM503ToForms(data) {
    if (!data) return;
    if (data.c29) {
      document.getElementById("c29L").value = data.c29.L;
      document.getElementById("c29R").value = data.c29.R;
      document.getElementById("c29F").value = data.c29.F;
      document.getElementById("c29B").value = data.c29.B;
      document.getElementById("c29X").value = data.c29.X;
      document.getElementById("c29Y").value = data.c29.Y;
      document.getElementById("c29T").value = data.c29.T;
    }
    if (data.m420) {
      document.getElementById("m420Z").value = data.m420.fadeHeight;
      if (data.m420.activeSlot !== undefined) {
        document.getElementById("meshSlotSelect").value = String(data.m420.activeSlot);
      }
      document.getElementById("lvlMetaText").textContent =
        "UBL Slot " + data.m420.activeSlot + " / " + (data.m420.slotsTotal || 7) +
        " | Leveling: " + (data.m420.enabled ? "ON" : "OFF") +
        " | Fade Z: " + data.m420.fadeHeight + " mm";
    }
    if (data.m851) {
      document.getElementById("m851X").value = data.m851.X;
      document.getElementById("m851Y").value = data.m851.Y;
      document.getElementById("m851Z").value = data.m851.Z;
    }
    if (data.c851) {
      document.getElementById("c851F").value = data.c851.F;
      document.getElementById("c851S").value = data.c851.S;
      document.getElementById("c851M").value = data.c851.M;
    }
    if (data.m401) {
      const hsOn = !!data.m401.hsMode;
      const hsBadge = document.getElementById("probeHsBadge");
      hsBadge.textContent = hsOn ? "HS Mode: ON (M401 S1)" : "HS Mode: OFF (M401 S0)";
      hsBadge.className = hsOn ? "badge warn" : "badge ok";
    }
    if (data.m306) {
      ["P", "C", "R", "A", "F", "H"].forEach(function (k) {
        if (data.m306[k] !== undefined) document.getElementById("mpc" + k).value = data.m306[k];
      });
    }
    if (data.m304) {
      ["P", "I", "D"].forEach(function (k) {
        if (data.m304[k] !== undefined) document.getElementById("pid" + k).value = data.m304[k];
      });
    }
    if (data.c100) {
      if (data.c100.X !== undefined && data.c100.X !== null) document.getElementById("c100X").value = data.c100.X;
      if (data.c100.Y !== undefined && data.c100.Y !== null) document.getElementById("c100Y").value = data.c100.Y;
      document.getElementById("c100Z").value = (data.c100.Z !== undefined && data.c100.Z !== null) ? data.c100.Z : "";
    }
    if (data.c101) {
      ["X", "Y", "Z"].forEach(function (k) {
        if (data.c101[k] !== undefined && data.c101[k] !== null) document.getElementById("c101" + k).value = data.c101[k];
      });
    }
    if (data.c102) {
      ["X", "Y"].forEach(function (k) {
        if (data.c102[k] !== undefined && data.c102[k] !== null) document.getElementById("c102" + k).value = data.c102[k];
      });
    }
    if (data.c125) {
      ["X", "Y", "Z"].forEach(function (k) {
        if (data.c125[k] !== undefined && data.c125[k] !== null) document.getElementById("c125" + k).value = data.c125[k];
      });
    }
    if (data.c104 && data.c104.T !== undefined && data.c104.T !== null) {
      document.getElementById("c104T").value = data.c104.T;
    }
    updateKinPreview();
  }

  /* ===================== AKCJE UZYTKOWNIKA ===================== */
  window.setHostPreset = function (url) { document.getElementById("hostInput").value = url; };
  window.saveHost = function () {
    const val = document.getElementById("hostInput").value.trim();
    const fb = document.getElementById("fallbackHostInput").value.trim();
    const ivRaw = Number(document.getElementById("pollIntervalInput").value);
    if (!val) { showBanner(currentLang === "en" ? "Enter ESP32 host address." : "Podaj adres hosta ESP32.", "err"); return; }
    if (!Number.isFinite(ivRaw) || ivRaw < 1 || ivRaw > 10) {
      showBanner(tr("js_poll_range_err"), "err");
      return;
    }
    showBanner(tr("js_saving_host"), "info");
    postAction("save_config", { host: val, fallbackHost: fb, pollInterval: ivRaw, lang: currentLang });
  };
  window.sendPreset = function (hotend, bed) { postAction("set_temps", { hotend: hotend, bed: bed }); };
  window.setSingleTemp = function (kind) {
    const raw = document.getElementById(kind === "hotend" ? "hotendIn" : "bedIn").value.trim();
    if (raw === "") return;
    const val = parseInt(raw, 10);
    if (Number.isNaN(val)) return;
    if (kind === "hotend") {
      if (val > 260) showBanner(tr("js_temp_ptfe_err"), "err");
      postAction("set_temps", { hotend: val, bed: null });
    } else {
      postAction("set_temps", { hotend: null, bed: val });
    }
  };
  window.execCmd = function (cmd) {
    document.getElementById("cmdError").textContent = "";
    document.getElementById("execStateText").textContent = (currentLang === "en" ? "Executing " : "Wykonywanie ") + cmd + "...";
    postAction("exec", { command: cmd });
  };
  window.sendConsoleCmd = function () {
    const input = document.getElementById("cmdInput");
    const errEl = document.getElementById("cmdError");
    const raw = input.value.trim();
    if (!raw) { errEl.textContent = tr("js_cmd_empty"); return; }
    if (!/^[GMTCgmtc]\d+(\s.*)?$/.test(raw)) {
      errEl.textContent = tr("js_cmd_invalid");
      return;
    }
    errEl.textContent = "";
    if (cmdHistory[cmdHistory.length - 1] !== raw) {
      cmdHistory.push(raw);
      if (cmdHistory.length > 50) cmdHistory.shift();
    }
    historyIdx = cmdHistory.length;
    input.value = "";
    execCmd(raw);
  };
  window.toggleTempFilter = function () {
    postAction("set_filter_temp", { filterTemp: document.getElementById("filterTempChk").checked });
  };
  window.clearConsoleView = function () { document.getElementById("consoleBox").innerHTML = ""; };

  function readC29Payload(saveEeprom) {
    return {
      L: Number(document.getElementById("c29L").value || 26),
      R: Number(document.getElementById("c29R").value || 204),
      F: Number(document.getElementById("c29F").value || 26),
      B: Number(document.getElementById("c29B").value || 204),
      X: Number(document.getElementById("c29X").value || 5),
      Y: Number(document.getElementById("c29Y").value || 5),
      T: Number(document.getElementById("c29T").value || 50),
      saveEeprom: !!saveEeprom,
    };
  }
  window.syncM503 = function (withMesh) { postAction("load_m503", { withMesh: !!withMesh }); };
  window.loadMeshOnly = function () { postAction("load_mesh"); };
  window.applyC29 = function (saveEeprom) { postAction("apply_c29", readC29Payload(saveEeprom)); };
  window.buildMesh = function () {
    const p = readC29Payload(false);
    p.applyC29 = document.getElementById("meshApplyC29").checked;
    p.heatBed = document.getElementById("meshHeatBed").checked;
    p.homeFirst = document.getElementById("meshHomeFirst").checked;
    p.smartFill = document.getElementById("meshSmartFill").checked;
    p.enableAfter = document.getElementById("meshEnableAfter").checked;
    p.dismissLcd = document.getElementById("meshDismissLcd").checked;
    p.fadeZ = Number(document.getElementById("m420Z").value || 10);
    document.getElementById("meshProgressText").textContent = currentLang === "en" ? "Starting mesh build..." : "Rozpoczynanie budowania siatki...";
    postAction("build_mesh", p);
  };
  window.saveMeshSlot = function (saveM500) {
    const slot = Number(document.getElementById("meshSlotSelect").value || 0);
    postAction("save_mesh_slot", { slot: slot, saveM500: !!saveM500 });
  };
  window.saveTiltSlot = function () {
    const tSlot = Number(document.getElementById("tiltSlotSelect").value);
    const slot = tSlot >= 0 ? tSlot : Number(document.getElementById("meshSlotSelect").value || 0);
    postAction("save_mesh_slot", { slot: slot, saveM500: true });
  };
  window.setLeveling = function (enabled) {
    postAction("set_leveling", { enabled: !!enabled, fadeZ: Number(document.getElementById("m420Z").value || 10) });
  };
  window.runTramming = function (mode) {
    const p = readC29Payload(false);
    p.mode = mode;
    p.applyMargins = document.getElementById("tramApplyC29").checked;
    p.homeFirst = document.getElementById("tramHomeFirst").checked;
    postAction("tramming_run", p);
  };
  window.runTiltMesh = function () {
    postAction("tilt_mesh", {
      slot: Number(document.getElementById("tiltSlotSelect").value),
      jMode: document.getElementById("tiltModeSelect").value,
      homeFirst: document.getElementById("tiltHomeFirst").checked,
      enableAfter: document.getElementById("tiltEnableAfter").checked,
    });
  };
  window.runProbeTest = function () {
    const p = Number(document.getElementById("m48P").value || 10);
    document.getElementById("probeCountText").textContent = (currentLang === "en" ? "Samples completed: 0 / " : "Wykonane pomiary: 0 / ") + p;
    document.getElementById("probeLastSampleText").textContent = currentLang === "en" ? "Running M48 test..." : "Trwa test M48...";
    document.getElementById("probeProgressBar").max = p;
    document.getElementById("probeProgressBar").value = 0;
    postAction("probe_test", {
      P: p,
      V: Number(document.getElementById("m48V").value || 4),
      X: document.getElementById("m48X").value.trim(),
      Y: document.getElementById("m48Y").value.trim(),
      L: Number(document.getElementById("m48L").value || 0),
      E: document.getElementById("m48E").checked,
      tempDisableHs: document.getElementById("m48TempDisableHs").checked,
      homeFirst: document.getElementById("m48HomeFirst").checked,
      restoreM420: document.getElementById("m48RestoreM420").checked,
    });
  };
  window.applyProbeOffset = function (saveEeprom) {
    postAction("apply_probe_offset", {
      X: document.getElementById("m851X").value,
      Y: document.getElementById("m851Y").value,
      Z: Number(document.getElementById("m851Z").value || -2.26),
      S: document.getElementById("c851S").value,
      M: document.getElementById("c851M").value,
      F: document.getElementById("c851F").value,
      saveEeprom: !!saveEeprom,
    });
  };
  window.runMpcAutotune = function () {
    const temp = Number(document.getElementById("mpcTuneTemp").value || 200);
    if (temp > 260 && !confirm(tr("js_confirm_mpc_ptfe", { temp: temp }))) return;
    postAction("mpc_autotune", { temp: temp });
  };
  window.applyMpc = function (saveEeprom) {
    postAction("mpc_apply", {
      P: document.getElementById("mpcP").value,
      C: document.getElementById("mpcC").value,
      R: document.getElementById("mpcR").value,
      A: document.getElementById("mpcA").value,
      F: document.getElementById("mpcF").value,
      H: document.getElementById("mpcH").value,
      saveEeprom: !!saveEeprom,
    });
  };
  window.runPidAutotune = function () {
    const c = Number(document.getElementById("pidTuneCycles").value || 5);
    document.getElementById("pidCycleText").textContent = (currentLang === "en" ? "Cycle: 0 / " : "Cykl: 0 / ") + c;
    document.getElementById("pidLiveInfo").textContent = tr("js_pid_heating");
    document.getElementById("pidProgressBar").max = c;
    document.getElementById("pidProgressBar").value = 0;
    postAction("pid_autotune", {
      temp: Number(document.getElementById("pidTuneTemp").value || 60),
      cycles: c,
    });
  };
  window.applyPid = function (saveEeprom) {
    postAction("pid_apply", {
      P: Number(document.getElementById("pidP").value || 105.6),
      I: Number(document.getElementById("pidI").value || 20.0),
      D: Number(document.getElementById("pidD").value || 371.7),
      saveEeprom: !!saveEeprom,
    });
  };
  window.toggleC104Panel = function () {
    const show = document.getElementById("c104UnlockToggle").checked;
    document.getElementById("c104Panel").style.display = show ? "block" : "none";
  };
  window.applyC104 = function (saveEeprom) {
    const temp = Number(document.getElementById("c104T").value);
    const ackPtfe = document.getElementById("c104ConfirmPtfe").checked;
    if (!Number.isFinite(temp) || temp < 200 || temp > 320) {
      showBanner(currentLang === "en" ? "Enter C104 limit within 200..320°C." : "Podaj limit C104 w zakresie 200..320°C.", "err");
      return;
    }
    if (temp > 260 && !ackPtfe) {
      showBanner(currentLang === "en" ? "Limit > 260°C is unsafe for PTFE tube — check All-Metal confirmation." : "Limit > 260°C jest niebezpieczny dla rurki PTFE — zaznacz potwierdzenie All-Metal.", "err");
      return;
    }
    if (temp > 260 && !confirm(tr("js_confirm_c104_ptfe", { temp: Math.round(temp) }))) {
      return;
    }
    if (saveEeprom && !confirm(tr("js_confirm_c104_eeprom", { temp: Math.round(temp) }))) {
      return;
    }
    postAction("apply_c104", {
      T: Math.round(temp),
      allowAbovePtfe: ackPtfe,
      saveEeprom: !!saveEeprom,
    });
  };
  window.resetDefaultEnder3V2Kin = function () {
    document.getElementById("c100X").value = 0;
    document.getElementById("c100Y").value = 0;
    document.getElementById("c100Z").value = "";
    document.getElementById("c101X").value = 248;
    document.getElementById("c101Y").value = 231;
    document.getElementById("c101Z").value = 250;
    document.getElementById("c102X").value = 230;
    document.getElementById("c102Y").value = 230;
    document.getElementById("c125X").value = 240;
    document.getElementById("c125Y").value = 221;
    document.getElementById("c125Z").value = 20;
    updateKinPreview();
    showBanner(tr("js_kin_defaults_inserted"), "info");
  };
  window.exportC10AndSwitch = function () {
    switchTab("console");
    postAction("export_c10");
  };
  window.applyKinematics = function (saveEeprom) {
    const k = readKinForm();
    const err = validateKinClient(k);
    if (err) { showBanner(err, "err"); return; }
    if (saveEeprom && !confirm(tr("js_confirm_kin_eeprom"))) {
      return;
    }
    k.saveEeprom = !!saveEeprom;
    postAction("apply_kinematics", k);
  };
  window.applyParkSettings = function (saveEeprom) {
    const k = readKinForm();
    const err = validateKinClient(k);
    if (err) { showBanner(err, "err"); return; }
    if (saveEeprom && !confirm(tr("js_confirm_park_eeprom"))) {
      return;
    }
    k.saveEeprom = !!saveEeprom;
    postAction("apply_park", k);
  };
  window.testParkHead = function () {
    const k = readKinForm();
    const err = validateKinClient(k);
    if (err) { showBanner(err, "err"); return; }
    k.applyC125 = document.getElementById("parkApplyC125").checked;
    k.homeFirst = document.getElementById("parkHomeFirst").checked;
    postAction("test_park", k);
  };
  window.loadSelectedLcdPreset = function () {
    const key = document.getElementById("lcdPresetSelect").value;
    const preset = lcdPresets[key];
    if (preset && preset.colors) {
      lcdTheme = JSON.parse(JSON.stringify(preset.colors));
      renderLcdThemeEditor();
      const pName = (currentLang === "en" && preset.nameEn) ? preset.nameEn : (preset.name || key);
      showBanner(tr("js_lcd_palette_loaded", { name: pName }), "info");
    }
  };
  window.saveLcdThemeConfig = function () { postAction("save_lcd_theme", { colors: lcdTheme }); };
  window.applyLcdTheme = function (saveEeprom) { postAction("apply_lcd_theme", { colors: lcdTheme, saveEeprom: !!saveEeprom }); };
  window.exportC11Theme = function () { postAction("export_c11", { colors: lcdTheme, includeSave: false }); };
  window.copyC11 = function () {
    const ta = document.getElementById("c11Box");
    if (!ta.value) return;
    ta.select();
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(ta.value).catch(function () {});
    } else {
      try { document.execCommand("copy"); } catch (e) {}
    }
    showBanner(currentLang === "en" ? "Copied C11 script to clipboard." : "Skopiowano skrypt C11 do schowka.", "ok");
  };
  window.downloadC11 = function () {
    const txt = document.getElementById("c11Box").value;
    if (!txt) return;
    openLocalTextSaveModal("theme_c11.gco", txt);
  };
  window.exportC10 = function () { postAction("export_c10"); };
  window.copyC10 = function () {
    const ta = document.getElementById("c10Box");
    if (!ta.value) return;
    ta.select();
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(ta.value).catch(function () {});
    } else {
      try { document.execCommand("copy"); } catch (e) {}
    }
    showBanner(currentLang === "en" ? "Copied C10 script to clipboard." : "Skopiowano skrypt C10 do schowka.", "ok");
  };
  window.downloadC10 = function () {
    const txt = document.getElementById("c10Box").value;
    if (!txt) { showBanner(currentLang === "en" ? "Generate C10 backup first." : "Najpierw wygeneruj backup C10.", "err"); return; }
    openLocalTextSaveModal("backup_eeprom_c10.gco", txt);
  };
  window.confirmSaveEeprom = function () {
    if (!confirm(tr("js_confirm_m500"))) return;
    postAction("save_eeprom");
  };

  /* ===================== KARTA SD DRUKARKI ===================== */
  function formatSdBytes(bytes) {
    const b = Number(bytes || 0);
    if (b >= 1048576) return (b / 1048576).toFixed(2) + " MB";
    if (b >= 1024) return (b / 1024).toFixed(1) + " KB";
    return b + " B";
  }

  function renderSdButtonsState() {
    const canOperate = !!(lastBridgeStatus && lastBridgeStatus.connected && !lastBridgeStatus.sdBusy && !sdActionBusy);
    const refBtn = document.getElementById("sdRefreshBtn");
    const canBtn = document.getElementById("sdCancelBtn");
    if (refBtn) refBtn.disabled = !canOperate;
    if (canBtn) canBtn.disabled = !canOperate;
    document.querySelectorAll("button[data-sd-act='1']").forEach(function (b) {
      b.disabled = !canOperate;
    });
  }

  function populateSdFolderOptions(files) {
    const sel = document.getElementById("sdFolderSelect");
    if (!sel) return;
    const prev = sel.value || "__all__";
    const folders = new Set();
    let hasRoot = false;
    files.forEach(function (f) {
      const fld = String(f.folder || "");
      if (fld) folders.add(fld);
      else hasRoot = true;
    });
    sel.innerHTML = "";
    const optAll = document.createElement("option");
    optAll.value = "__all__";
    optAll.textContent = tr("opt_all_folders") + " (" + files.length + ")";
    sel.appendChild(optAll);
    if (hasRoot) {
      const optRoot = document.createElement("option");
      optRoot.value = "";
      optRoot.textContent = tr("js_sd_root");
      sel.appendChild(optRoot);
    }
    Array.from(folders).sort().forEach(function (fld) {
      const opt = document.createElement("option");
      opt.value = fld;
      opt.textContent = fld + "/";
      sel.appendChild(opt);
    });
    if (Array.from(sel.options).some(function (o) { return o.value === prev; })) {
      sel.value = prev;
    } else {
      sel.value = "__all__";
    }
  }

  window.renderSdFilesTable = function () {
    const tbody = document.getElementById("sdTableBody");
    const countPill = document.getElementById("sdCountPill");
    const mediaPill = document.getElementById("sdMediaPill");
    const warnBox = document.getElementById("sdWarnBox");
    if (!tbody) return;

    if (!sdFilesData) {
      countPill.textContent = tr("js_sd_files_count", { n: "--" });
      mediaPill.textContent = currentLang === "en" ? "SD Card: --" : "Karta SD: --";
      warnBox.style.display = "none";
      renderSdButtonsState();
      return;
    }

    const files = Array.isArray(sdFilesData.files) ? sdFilesData.files : [];
    populateSdFolderOptions(files);

    const folderFilter = document.getElementById("sdFolderSelect").value;
    const searchQ = (document.getElementById("sdSearchInput").value || "").trim().toLowerCase();

    const filtered = files.filter(function (f) {
      const fld = String(f.folder || "");
      if (folderFilter !== "__all__" && fld !== folderFilter) return false;
      if (searchQ) {
        const hay = (String(f.path || f.display || f.name || "") + " " + String(f.shortPath || "")).toLowerCase();
        if (hay.indexOf(searchQ) < 0) return false;
      }
      return true;
    });

    countPill.textContent = tr("js_sd_files_count", { n: filtered.length + (filtered.length !== files.length ? (" / " + files.length) : "") });
    mediaPill.textContent = sdFilesData.mediaPresent ? (sdFilesData.refreshing ? tr("js_sd_media_refresh") : tr("js_sd_media_ready")) : tr("js_sd_media_err");

    const warns = [];
    if (sdFilesData.error) warns.push(String(sdFilesData.error));
    if (sdFilesData.truncated) warns.push(tr("js_sd_truncated"));
    if (warns.length > 0) {
      warnBox.textContent = warns.join(" ");
      warnBox.style.display = "block";
    } else {
      warnBox.style.display = "none";
    }

    tbody.innerHTML = "";
    if (filtered.length === 0) {
      const trEl = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 5;
      td.className = "sub";
      td.textContent = files.length === 0
        ? (sdFilesData.mediaPresent ? tr("js_sd_empty_media") : tr("js_sd_no_media"))
        : tr("js_sd_no_match");
      trEl.appendChild(td);
      tbody.appendChild(trEl);
      renderSdButtonsState();
      return;
    }

    filtered.forEach(function (f) {
      const rowEl = document.createElement("tr");
      const longPath = String(f.path || f.display || f.name || "");
      const shortPath = String(f.shortPath || longPath);
      const baseName = String(f.name || longPath);
      const folder = String(f.folder || "");

      const tdName = document.createElement("td");
      const divMain = document.createElement("div");
      divMain.className = "sd-name-main";
      divMain.textContent = baseName;
      tdName.appendChild(divMain);
      if (longPath !== baseName) {
        const divFull = document.createElement("div");
        divFull.className = "sub";
        divFull.textContent = longPath;
        tdName.appendChild(divFull);
      }

      const tdFolder = document.createElement("td");
      tdFolder.className = "sub";
      tdFolder.textContent = folder ? (folder + "/") : "/";

      const tdShort = document.createElement("td");
      const spanShort = document.createElement("span");
      spanShort.className = "sd-name-short";
      spanShort.textContent = shortPath;
      tdShort.appendChild(spanShort);

      const tdSize = document.createElement("td");
      tdSize.style.textAlign = "right";
      tdSize.textContent = formatSdBytes(f.size);

      const tdAct = document.createElement("td");
      const actWrap = document.createElement("div");
      actWrap.className = "sd-actions";

      const printBtn = document.createElement("button");
      printBtn.setAttribute("data-sd-act", "1");
      printBtn.textContent = tr("js_btn_print");
      printBtn.onclick = function () { printSdFile(shortPath, longPath); };

      const delBtn = document.createElement("button");
      delBtn.setAttribute("data-sd-act", "1");
      delBtn.className = "danger";
      delBtn.textContent = tr("js_btn_del");
      delBtn.onclick = function () { deleteSdFile(shortPath, longPath); };

      actWrap.appendChild(printBtn);
      actWrap.appendChild(delBtn);
      tdAct.appendChild(actWrap);

      rowEl.appendChild(tdName);
      rowEl.appendChild(tdFolder);
      rowEl.appendChild(tdShort);
      rowEl.appendChild(tdSize);
      rowEl.appendChild(tdAct);
      tbody.appendChild(rowEl);
    });
    renderSdButtonsState();
  };

  window.refreshSdFiles = function (forceRefresh) {
    sdActionBusy = true;
    renderSdButtonsState();
    postAction("load_sd_files", { refresh: forceRefresh !== false });
  };

  window.printSdFile = function (shortPath, longPath) {
    if (!confirm(tr("js_confirm_sd_print", { longPath: longPath, shortPath: shortPath }))) {
      return;
    }
    sdActionBusy = true;
    renderSdButtonsState();
    postAction("sd_print", { path: shortPath, longPath: longPath });
  };

  window.deleteSdFile = function (shortPath, longPath) {
    if (!confirm(tr("js_confirm_sd_delete", { longPath: longPath, shortPath: shortPath }))) {
      return;
    }
    sdActionBusy = true;
    renderSdButtonsState();
    postAction("sd_delete", { path: shortPath, longPath: longPath });
  };

  window.cancelSdPrint = function () {
    if (!confirm(tr("js_confirm_sd_cancel"))) {
      return;
    }
    sdActionBusy = true;
    renderSdButtonsState();
    postAction("sd_cancel");
  };

  document.getElementById("cmdInput").addEventListener("keydown", function (ev) {
    if (ev.key === "Enter") {
      ev.preventDefault();
      window.sendConsoleCmd();
    } else if (ev.key === "ArrowUp") {
      if (historyIdx > 0) { historyIdx--; ev.target.value = cmdHistory[historyIdx] || ""; ev.preventDefault(); }
    } else if (ev.key === "ArrowDown") {
      if (historyIdx < cmdHistory.length - 1) { historyIdx++; ev.target.value = cmdHistory[historyIdx] || ""; }
      else { historyIdx = cmdHistory.length; ev.target.value = ""; }
      ev.preventDefault();
    }
  });

  window.addEventListener("resize", function () {
    drawTempChart();
    if (currentMesh) drawMeshHeatmap(currentMesh);
    if (lastProbeResult) drawProbeChart(lastProbeResult);
    drawTrammingCanvas(lastTramResult);
    drawThermalTuneChart("mpcCanvas", lastMpcStream, "#fb923c", "#fdba74", tr("js_mpc_empty_short"));
    drawThermalTuneChart("pidCanvas", lastPidStream, "#38bdf8", "#93c5fd", tr("js_pid_empty_short"));
    updateKinPreview();
    drawLcdPreviewCanvas();
  });

  /* ===================== ETAP 6: SLICING PIPELINE, MINIATURY JPG I BFT ===================== */
  function updateBftStatusUi(st) {
    const badge = document.getElementById("slicingBftBadge");
    const sdBft = document.getElementById("sdBftPill");
    const capsPill = document.getElementById("slicingCapsPill");
    const lastPill = document.getElementById("slicingLastXferPill");
    const chk = document.getElementById("bftEnableChk");
    if (!badge) return;

    const detected = !!st.bftDetected;
    const supported = !!st.bftSupported;
    const enabled = (typeof st.bftEnabled === "boolean") ? st.bftEnabled : true;
    const aml = !!st.amlSupported;

    if (chk && document.activeElement !== chk) {
      chk.checked = enabled;
      chk.disabled = !!st.sdBusy;
    }

    if (!st.connected) {
      badge.textContent = tr("js_bft_offline");
      badge.className = "badge err";
      if (sdBft) sdBft.textContent = tr("js_bft_sd_offline");
    } else if (!detected) {
      badge.textContent = tr("js_bft_wait_m115");
      badge.className = "badge warn";
      if (sdBft) sdBft.textContent = tr("js_bft_sd_checking");
    } else if (!supported) {
      badge.textContent = tr("js_bft_ascii_no_fw");
      badge.className = "badge warn";
      if (sdBft) sdBft.textContent = currentLang === "en" ? "SD Transfer: ASCII M28 (no BFT)" : "Transfer SD: ASCII M28 (brak BFT)";
    } else if (enabled) {
      badge.textContent = tr("js_bft_on");
      badge.className = "badge ok";
      if (sdBft) sdBft.textContent = currentLang === "en" ? "SD Transfer: Binary BFT (M28 B1)" : "Transfer SD: Binarny BFT (M28 B1)";
    } else {
      badge.textContent = tr("js_bft_off");
      badge.className = "badge warn";
      if (sdBft) sdBft.textContent = currentLang === "en" ? "SD Transfer: ASCII Mode (M28)" : "Transfer SD: Tryb ASCII (M28)";
    }

    if (capsPill) {
      capsPill.textContent =
        "Cap:BINARY_FILE_TRANSFER: " + (detected ? (supported ? "1" : "0") : "?") +
        " | PROUI_AML: " + (detected ? (aml ? "1" : "0") : "?");
    }
    if (lastPill) {
      if (Number(st.lastTransferBytes || 0) > 0) {
        const modeTxt = String(st.lastTransferMode || "ascii").toUpperCase();
        const kb = (Number(st.lastTransferBytes || 0) / 1024).toFixed(1);
        const kbps = Number(st.lastTransferKbps || 0).toFixed(2);
        lastPill.textContent = (currentLang === "en" ? "Last SD transfer: " : "Ostatni transfer SD: ") + modeTxt + " | " + kb + " KB @ " + kbps + " KB/s (Resend: " + (st.lastResendCount || 0) + ")";
      } else {
        lastPill.textContent = currentLang === "en" ? "Last SD transfer: none" : "Ostatni transfer SD: brak";
      }
    }
  }

  window.toggleBridgeBft = function (enabled) {
    postAction("set_bft", { enabled: !!enabled });
  };

  function applyPipelineConfigToForm(cfg) {
    if (!cfg || typeof cfg !== "object") return;
    pipelineCfgState = cfg;
    document.getElementById("plEnabledChk").checked = !!cfg.enabled;
    document.getElementById("plThumbChk").checked = cfg.format_thumbnails !== false;
    document.getElementById("plMetaChk").checked = cfg.inject_metadata !== false;
    document.getElementById("plAutoDismissChk").checked = cfg.auto_dismiss_mesh_viewer !== false;
    document.getElementById("plAutoSaveChk").checked = !!cfg.auto_save_mesh;
    document.getElementById("plAutoSaveSlot").value = cfg.auto_save_mesh_slot ?? 6;
    document.getElementById("plReplaceLoadChk").checked = !!cfg.replace_existing_load;
    document.getElementById("plMeshMode").value = cfg.mesh_mode || "none";
    document.getElementById("plSlot").value = cfg.ubl_slot ?? 0;
    document.getElementById("plMargin").value = cfg.c29_margin ?? 5.0;
    document.getElementById("plGridX").value = cfg.c29_grid_x ?? 5;
    document.getElementById("plGridY").value = cfg.c29_grid_y ?? 5;
    document.getElementById("plMinX").value = cfg.c29_min_probe_x ?? 26.0;
    document.getElementById("plMaxX").value = cfg.c29_max_probe_x ?? 204.0;
    document.getElementById("plMinY").value = cfg.c29_min_probe_y ?? 26.0;
    document.getElementById("plMaxY").value = cfg.c29_max_probe_y ?? 204.0;
    if (cfg.last_report) renderPipelineReport(cfg.last_report);
  }

  window.savePipelineConfig = function () {
    postAction("save_pipeline_config", {
      config: {
        enabled: document.getElementById("plEnabledChk").checked,
        format_thumbnails: document.getElementById("plThumbChk").checked,
        inject_metadata: document.getElementById("plMetaChk").checked,
        auto_dismiss_mesh_viewer: document.getElementById("plAutoDismissChk").checked,
        auto_save_mesh: document.getElementById("plAutoSaveChk").checked,
        auto_save_mesh_slot: Number(document.getElementById("plAutoSaveSlot").value ?? 6),
        replace_existing_load: document.getElementById("plReplaceLoadChk").checked,
        mesh_mode: document.getElementById("plMeshMode").value,
        ubl_slot: Number(document.getElementById("plSlot").value || 0),
        c29_margin: Number(document.getElementById("plMargin").value || 5),
        c29_grid_x: Number(document.getElementById("plGridX").value || 5),
        c29_grid_y: Number(document.getElementById("plGridY").value || 5),
        c29_min_probe_x: Number(document.getElementById("plMinX").value || 26),
        c29_max_probe_x: Number(document.getElementById("plMaxX").value || 204),
        c29_min_probe_y: Number(document.getElementById("plMinY").value || 26),
        c29_max_probe_y: Number(document.getElementById("plMaxY").value || 204),
      }
    });
  };

  window.syncPipelineFromM503 = function () {
    const lVal = document.getElementById("c29L").value;
    const rVal = document.getElementById("c29R").value;
    const fVal = document.getElementById("c29F").value;
    const bVal = document.getElementById("c29B").value;
    const xVal = document.getElementById("c29X").value;
    const yVal = document.getElementById("c29Y").value;
    if (lVal !== "" && rVal !== "" && fVal !== "" && bVal !== "") {
      document.getElementById("plMinX").value = lVal;
      document.getElementById("plMaxX").value = rVal;
      document.getElementById("plMinY").value = fVal;
      document.getElementById("plMaxY").value = bVal;
      if (xVal !== "") document.getElementById("plGridX").value = xVal;
      if (yVal !== "") document.getElementById("plGridY").value = yVal;
      showBanner(tr("js_c29_copied"), "ok");
    } else {
      postAction("load_m503", { withMesh: false });
      showBanner(tr("js_m503_fetching"), "info");
    }
  };

  window.copyCliCmd = function () {
    if (!cliPostprocessCmd) return;
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(cliPostprocessCmd).then(function () {
        showBanner(currentLang === "en" ? "Copied CLI post-processor command to clipboard." : "Skopiowano polecenie post-procesora CLI do schowka.", "ok");
      });
    } else {
      showBanner((currentLang === "en" ? "CLI Command: " : "Polecenie CLI: ") + cliPostprocessCmd, "info");
    }
  };

  function setGcodeActionButtonsEnabled(enabled) {
    ["gcodeInspectBtn", "gcodeDownloadBtn", "gcodeUploadBtn", "gcodeUploadPrintBtn"].forEach(function (id) {
      const btn = document.getElementById(id);
      if (btn) btn.disabled = !enabled;
    });
  }

  window.onGcodeFileSelected = function (inputEl) {
    const f = inputEl && inputEl.files && inputEl.files[0] ? inputEl.files[0] : null;
    gcodeSelectedFile = f;
    gcodeUploadState = { id: "", uploaded: false };
    if (!f) {
      setGcodeActionButtonsEnabled(false);
      return;
    }
    setGcodeActionButtonsEnabled(true);
    document.getElementById("gcodeMetaSummary").textContent =
      tr("js_gcode_selected", { name: f.name, size: formatSdBytes(f.size) });
    runGcodePipelineAction("inspect");
  };

  window.runGcodePipelineAction = async function (action, startPrint) {
    if (!gcodeSelectedFile) {
      showBanner(tr("js_gcode_pick_first"), "warn");
      return;
    }
    if (action === "upload_sd" && startPrint && !confirm(tr("js_confirm_upload_print"))) {
      return;
    }
    setGcodeActionButtonsEnabled(false);
    try {
      if (!gcodeUploadState.uploaded) {
        const text = await gcodeSelectedFile.text();
        const uploadId = "gc_" + Date.now() + "_" + Math.floor(Math.random() * 10000);
        const chunkLen = 350000;
        const totalChunks = Math.max(1, Math.ceil(text.length / chunkLen));
        for (let idx = 0; idx < totalChunks; idx++) {
          postAction("gcode_chunk", {
            uploadId: uploadId,
            index: idx,
            total: totalChunks,
            data: text.slice(idx * chunkLen, (idx + 1) * chunkLen),
          });
        }
        gcodeUploadState = { id: uploadId, uploaded: true };
      }
      postAction("gcode_action", {
        uploadId: gcodeUploadState.id,
        fileName: gcodeSelectedFile.name,
        action: action,
        startPrint: !!startPrint,
      });
    } catch (err) {
      showBanner(tr("js_gcode_read_err", { err: err }), "err");
      setGcodeActionButtonsEnabled(true);
    }
  };

  function renderGcodeInspectResult(msg) {
    setGcodeActionButtonsEnabled(!!gcodeSelectedFile);
    const rep = msg.report || {};
    const img = document.getElementById("gcodeThumbImg");
    const ph = document.getElementById("gcodeThumbPlaceholder");
    const thumbPill = document.getElementById("gcodeThumbPill");
    const metaEl = document.getElementById("gcodeMetaSummary");
    const warnEl = document.getElementById("gcodeWarnBox");

    if (rep.thumbnail && rep.thumbnail.previewDataUrl) {
      img.src = rep.thumbnail.previewDataUrl;
      img.style.display = "block";
      ph.style.display = "none";
      thumbPill.textContent = tr("js_thumb_pill", {
        w: rep.thumbnail.width,
        h: rep.thumbnail.height,
        kb: (rep.thumbnail.bytes / 1024).toFixed(1),
        b64: (rep.thumbnail.b64Bytes || "--"),
        lim: rep.thumbnail.within20Kb ? tr("js_thumb_ok") : tr("js_thumb_too_big"),
      });
    } else {
      img.style.display = "none";
      img.removeAttribute("src");
      ph.style.display = "block";
      thumbPill.textContent = rep.hasPng ? tr("js_thumb_png") : tr("js_thumb_none");
    }

    const b = rep.bbox || {};
    const tStr = b.timeSeconds ? (Math.floor(b.timeSeconds / 60) + " min " + (b.timeSeconds % 60) + " s") : "--";
    metaEl.innerHTML = tr("js_gcode_meta_tpl", {
      name: (rep.fileName || "--"),
      orig: formatSdBytes(rep.origBytes),
      fin: formatSdBytes(rep.finalBytes),
      t: tStr,
      fil: Number(b.filamentMeters || 0).toFixed(2),
      lh: Number(b.layerHeight || 0.2).toFixed(2),
      minx: b.minx,
      maxx: b.maxx,
      miny: b.miny,
      maxy: b.maxy,
      minz: b.minz,
      maxz: b.maxz,
      act: ((rep.mesh && rep.mesh.action) || "--"),
    });
    warnEl.textContent = (rep.warnings && rep.warnings.length > 0) ? rep.warnings.join(" | ") : "";
    renderPipelineReport(rep);
  }

  function renderPipelineReport(rep) {
    if (!rep || typeof rep !== "object") return;
    const sumEl = document.getElementById("lastPipelineSummary");
    const preEl = document.getElementById("lastPipelineDetails");
    if (!sumEl || !preEl) return;
    const b = rep.bbox || {};
    const m = rep.mesh || {};
    const noJpg = currentLang === "en" ? "no JPEG" : "brak JPEG";
    const th = rep.thumbnail ? ("JPG " + rep.thumbnail.width + "x" + rep.thumbnail.height + " (" + rep.thumbnail.bytes + " B)") : noJpg;
    const modTxt = rep.modified ? (currentLang === "en" ? "Yes" : "Tak") : (currentLang === "en" ? "No" : "Nie");
    sumEl.innerHTML = currentLang === "en"
      ? ("<strong>" + (rep.fileName || "model.gcode") + "</strong> (" + (rep.timestamp || "--") + ")<br>" +
         "File modified: <strong>" + modTxt + "</strong> | Thumbnail: <strong>" + th + "</strong><br>" +
         "Bounds: X[" + b.minx + ".." + b.maxx + "] Y[" + b.miny + ".." + b.maxy + "] | Mesh: <strong>" + (m.meshMode || "none") + " (" + (m.action || "--") + ")</strong>")
      : ("<strong>" + (rep.fileName || "model.gcode") + "</strong> (" + (rep.timestamp || "--") + ")<br>" +
         "Zmieniono plik: <strong>" + modTxt + "</strong> | Miniatura: <strong>" + th + "</strong><br>" +
         "Obrys: X[" + b.minx + ".." + b.maxx + "] Y[" + b.miny + ".." + b.maxy + "] | Mesh: <strong>" + (m.meshMode || "none") + " (" + (m.action || "--") + ")</strong>");

    const lines = [];
    if (m.insertedLines && m.insertedLines.length > 0) {
      lines.push(tr("js_pl_injected"));
      m.insertedLines.forEach(function (l) { lines.push("  " + l); });
    }
    if (rep.warnings && rep.warnings.length > 0) {
      lines.push(tr("js_pl_warnings"));
      rep.warnings.forEach(function (w) { lines.push("  - " + w); });
    }
    if (lines.length > 0) {
      preEl.textContent = lines.join("\n");
      preEl.style.display = "block";
    } else {
      preEl.style.display = "none";
    }
  }

  function openGcodePreviewModal(msg) {
    gcodeModalUploadId = msg.uploadId || "";
    gcodeModalInlineText = (typeof msg.inlineText === "string") ? msg.inlineText : "";
    gcodeModalFileName = msg.fileName || "formatted.gcode";
    const metaPill = document.getElementById("gcodeModalMetaPill");
    const pathInp = document.getElementById("gcodeSavePathInput");
    const box = document.getElementById("gcodePreviewBox");
    const stEl = document.getElementById("gcodeSaveStatus");
    if (metaPill) metaPill.textContent = gcodeModalFileName + " (" + formatSdBytes(msg.bytes || 0) + ")";
    if (pathInp) pathInp.value = msg.suggestedPath || ((defaultSaveDirs.downloads || "") + "/" + gcodeModalFileName);
    if (box) box.value = msg.previewText || "";
    if (stEl) {
      stEl.style.color = "var(--muted)";
      stEl.textContent = msg.truncatedPreview
        ? tr("js_modal_trunc")
        : tr("js_modal_ready");
    }
    const modal = document.getElementById("gcodePreviewModal");
    if (modal) modal.classList.add("open");
  }

  function openLocalTextSaveModal(fileName, text) {
    openGcodePreviewModal({
      uploadId: "",
      inlineText: text,
      fileName: fileName,
      bytes: text.length,
      suggestedPath: (defaultSaveDirs.downloads || "") ? (defaultSaveDirs.downloads + "/" + fileName) : fileName,
      previewText: text,
      truncatedPreview: false,
    });
  }

  window.closeGcodePreviewModal = function () {
    const modal = document.getElementById("gcodePreviewModal");
    if (modal) modal.classList.remove("open");
  };

  window.setQuickSaveDir = function (dirKey) {
    const baseDir = defaultSaveDirs[dirKey] || "";
    const pathInp = document.getElementById("gcodeSavePathInput");
    if (!baseDir || !pathInp) return;
    const curVal = (pathInp.value || "").trim();
    const slashIdx = curVal.lastIndexOf("/");
    const namePart = (slashIdx >= 0 && curVal.slice(slashIdx + 1)) ? curVal.slice(slashIdx + 1) : gcodeModalFileName;
    pathInp.value = baseDir.replace(/\/+$/, "") + "/" + namePart;
  };

  window.pickGcodeSavePath = function () {
    const pathInp = document.getElementById("gcodeSavePathInput");
    const stEl = document.getElementById("gcodeSaveStatus");
    const pickBtn = document.getElementById("gcodePickPathBtn");
    if (pickBtn) pickBtn.disabled = true;
    if (stEl) {
      stEl.style.color = "var(--muted)";
      stEl.textContent = tr("js_pick_opening");
    }
    postAction("pick_save_path", {
      currentPath: pathInp ? pathInp.value : "",
      defaultName: gcodeModalFileName,
    });
  };

  window.saveFormattedGcodeToDisk = function () {
    const pathInp = document.getElementById("gcodeSavePathInput");
    const targetPath = pathInp ? pathInp.value.trim() : "";
    if (!targetPath) {
      showBanner(tr("js_enter_save_path"), "warn");
      return;
    }
    if (!gcodeModalUploadId && !gcodeModalInlineText) {
      showBanner(tr("js_no_fmt_buf"), "err");
      return;
    }
    const stEl = document.getElementById("gcodeSaveStatus");
    const btn = document.getElementById("gcodeSaveDiskBtn");
    if (btn) btn.disabled = true;
    if (stEl) {
      stEl.style.color = "var(--muted)";
      stEl.textContent = currentLang === "en" ? "Saving file to disk..." : "Zapisywanie pliku na dysk...";
    }
    postAction("save_formatted_gcode", {
      uploadId: gcodeModalUploadId,
      inlineText: gcodeModalInlineText,
      fileName: gcodeModalFileName,
      targetPath: targetPath,
    });
  };

  document.addEventListener("keydown", function (ev) {
    if (ev.key === "Escape") closeGcodePreviewModal();
  });

  if (window.orca && typeof window.orca.onMessage === "function") {
    window.orca.onMessage(function (msg) {
      if (!msg || typeof msg !== "object") return;

      if (msg.type === "config") {
        if (msg.lang === "en" || msg.lang === "pl") {
          const langChanged = (currentLang !== msg.lang);
          currentLang = msg.lang;
          if (langChanged) applyI18n();
          else {
            const btnPl = document.getElementById("langBtnPl");
            const btnEn = document.getElementById("langBtnEn");
            if (btnPl) btnPl.classList.toggle("active", currentLang === "pl");
            if (btnEn) btnEn.classList.toggle("active", currentLang === "en");
          }
        }
        if (msg.host) document.getElementById("hostInput").value = msg.host;
        if (typeof msg.fallbackHost === "string") document.getElementById("fallbackHostInput").value = msg.fallbackHost;
        if (typeof msg.pollInterval === "number" && Number.isFinite(msg.pollInterval)) {
          document.getElementById("pollIntervalInput").value = String(msg.pollInterval);
        }
        if (typeof msg.filterTemp === "boolean") document.getElementById("filterTempChk").checked = msg.filterTemp;
        if (Array.isArray(msg.presets)) {
          presetsState = msg.presets;
          renderPresetButtons();
          if (editingPresets) renderPresetEditor();
        }
        if (Array.isArray(msg.lcdElements)) lcdElements = msg.lcdElements;
        if (msg.lcdPresets && typeof msg.lcdPresets === "object") lcdPresets = msg.lcdPresets;
        if (msg.lcdTheme && typeof msg.lcdTheme === "object") lcdTheme = msg.lcdTheme;
        if (lcdElements.length > 0) renderLcdThemeEditor();
        return;
      }
      if (msg.type === "temp_history") {
        tempHistory = Array.isArray(msg.points) ? msg.points.slice() : [];
        drawTempChart();
        return;
      }
      if (msg.type === "status") { renderStatus(msg); return; }
      if (msg.type === "calib_busy") { setCalibBusy(msg.busy, msg.step); return; }
      if (msg.type === "m503_data") { applyM503ToForms(msg.data); return; }
      if (msg.type === "mesh_data") { renderMeshData(msg.mesh); return; }
      if (msg.type === "mesh_progress") {
        document.getElementById("meshProgressText").textContent = msg.text || "";
        return;
      }

      if (msg.type === "tramming_result") {
        const resEl = document.getElementById("tramResultText");
        const rBadge = document.getElementById("tramRangeBadge");
        if (!msg.ok) {
          resEl.textContent = tr("js_tram_err_pref", { err: (msg.error || "") });
          rBadge.textContent = tr("js_tram_err");
          rBadge.className = "badge err";
          return;
        }
        if (msg.mode === "g30" && msg.analysis) {
          drawTrammingCanvas(msg);
          const adv = msg.analysis.advice || {};
          ["BL", "BR", "FL", "FR"].forEach(function (k) {
            const info = adv[k];
            document.getElementById("tramVal" + k).textContent = info
              ? ("Z:" + info.z.toFixed(3) + " | " + info.text)
              : "--";
          });
          const rng = Number(msg.analysis.range || 0);
          rBadge.textContent = tr("js_tram_range", { rng: rng.toFixed(3) });
          rBadge.className = rng <= 0.05 ? "badge ok" : rng <= 0.15 ? "badge warn" : "badge err";
          resEl.textContent = tr("js_tram_g30_done", { mean: Number(msg.analysis.mean || 0).toFixed(3), rng: rng.toFixed(3) });
        } else if (msg.mode === "c35") {
          resEl.textContent = msg.message || tr("js_tram_c35_msg");
        } else if (msg.g35) {
          if (!msg.g35.supported) {
            resEl.textContent = tr("js_tram_no_g35");
          } else {
            if (msg.analysis) drawTrammingCanvas(msg);
            const c = msg.g35.corners || {};
            ["BL", "BR", "FL", "FR"].forEach(function (k) {
              document.getElementById("tramVal" + k).textContent = (c[k] !== undefined) ? ((c[k] >= 0 ? "+" : "") + c[k].toFixed(3) + " mm") : "--";
            });
            resEl.textContent = (msg.g35.turns || []).join(" | ") || tr("js_tram_g35_done");
          }
        }
        return;
      }

      if (msg.type === "tilt_result") {
        const wrap = document.getElementById("tiltDeltaWrap");
        wrap.style.display = "block";
        const b = msg.before, a = msg.after;
        let txt = (currentLang === "en" ? "Method: G29 " : "Metoda: G29 ") + (msg.jMode || "J");
        if (b && a && typeof b.meanZ === "number" && typeof a.meanZ === "number") {
          txt += tr("js_tilt_summary", {
            bm: b.meanZ.toFixed(3),
            am: a.meanZ.toFixed(3),
            br: b.rangeZ.toFixed(3),
            ar: a.rangeZ.toFixed(3),
          });
        }
        document.getElementById("tiltDeltaSummary").textContent = txt;
        const dm = msg.deltaMatrix || [];
        const dWrap = document.getElementById("tiltDeltaTableWrap");
        if (dm.length > 0) {
          const tbl = document.createElement("table");
          tbl.className = "mesh-table";
          dm.forEach(function (row) {
            const rowEl = document.createElement("tr");
            row.forEach(function (v) {
              const td = document.createElement("td");
              td.textContent = v === null ? "." : ((v >= 0 ? "+" : "") + v.toFixed(3));
              rowEl.appendChild(td);
            });
            tbl.appendChild(rowEl);
          });
          dWrap.innerHTML = "";
          dWrap.appendChild(tbl);
        }
        return;
      }

      if (msg.type === "probe_progress") {
        const done = Number(msg.done || 0), total = Number(msg.total || 0);
        document.getElementById("probeCountText").textContent = (currentLang === "en" ? "Samples completed: " : "Wykonane pomiary: ") + done + " / " + total;
        const pb = document.getElementById("probeProgressBar");
        pb.max = Math.max(1, total);
        pb.value = done;
        const pRes = msg.partial || {};
        if (Array.isArray(pRes.samples) && pRes.samples.length > 0) {
          const lastS = pRes.samples[pRes.samples.length - 1];
          document.getElementById("probeLastSampleText").textContent =
            tr("js_probe_last", { idx: lastS.index, z: lastS.z.toFixed(4), mean: Number(pRes.mean || lastS.z).toFixed(4) });
          drawProbeChart(pRes);
        }
        return;
      }

      if (msg.type === "probe_result") {
        const r = msg.result || {};
        const reqTotal = Number(r.totalRequested || r.sampleCount || 0);
        document.getElementById("probeCountText").textContent = (currentLang === "en" ? "Samples completed: " : "Wykonane pomiary: ") + (r.sampleCount ?? 0) + " / " + reqTotal;
        const pb = document.getElementById("probeProgressBar");
        pb.max = Math.max(1, reqTotal);
        pb.value = Number(r.sampleCount || 0);
        document.getElementById("probeLastSampleText").textContent = r.command || tr("js_probe_done_cmd");

        const qBadge = document.getElementById("probeQualityBadge");
        qBadge.textContent = r.ratingLabel || tr("js_probe_done_lbl");
        qBadge.className = "badge " + (r.rating === "ok" ? "ok" : r.rating === "err" ? "err" : "warn");
        drawProbeChart(r);
        const row = document.getElementById("probeStatsRow");
        row.innerHTML = "";
        [
          [tr("js_probe_stat_samples"), (r.sampleCount ?? 0) + " / " + reqTotal],
          [tr("js_probe_stat_mean"), typeof r.mean === "number" ? r.mean.toFixed(4) + " mm" : "--"],
          ["Sigma σ", typeof r.sigma === "number" ? r.sigma.toFixed(5) + " mm" : "--"],
          [tr("js_probe_stat_range"), typeof r.range === "number" ? r.range.toFixed(4) + " mm" : "--"],
          ["Min / Max", (typeof r.min === "number" ? r.min.toFixed(3) : "--") + " / " + (typeof r.max === "number" ? r.max.toFixed(3) : "--")],
        ].forEach(function (kv) {
          const s = document.createElement("span");
          s.className = "stat-pill";
          s.textContent = kv[0] + ": " + kv[1];
          row.appendChild(s);
        });
        return;
      }

      if (msg.type === "mpc_progress") {
        lastMpcStream = { points: msg.points || [] };
        const hotLbl = currentLang === "en" ? " | Hotend: " : " | Dysza: ";
        const tStr = typeof msg.lastTemp === "number" ? (hotLbl + msg.lastTemp.toFixed(1) + " / " + msg.target + "°C (PWM " + (msg.lastPwm ?? 0) + "%)") : "";
        document.getElementById("mpcPhaseText").textContent = (msg.phase || (currentLang === "en" ? "MPC running..." : "Trwa MPC...")) + tStr;
        drawThermalTuneChart("mpcCanvas", lastMpcStream, "#fb923c", "#fdba74", currentLang === "en" ? "Collecting M306 T data..." : "Zbieranie danych M306 T...");
        return;
      }

      if (msg.type === "mpc_result") {
        lastMpcStream = { points: msg.points || [] };
        document.getElementById("mpcPhaseText").textContent = msg.phase || tr("js_mpc_done");
        drawThermalTuneChart("mpcCanvas", lastMpcStream, "#fb923c", "#fdba74", tr("js_mpc_no_samples"));
        if (msg.after) {
          ["P", "C", "R", "A", "F", "H"].forEach(function (k) {
            if (msg.after[k] !== undefined) document.getElementById("mpc" + k).value = msg.after[k];
          });
        }
        renderCompareTable("mpcCompareWrap", ["P", "C", "R", "A", "F", "H"], msg.before, msg.after);
        return;
      }

      if (msg.type === "pid_progress") {
        lastPidStream = { points: msg.points || [] };
        const doneC = Number(msg.cyclesDone || 0), totC = Number(msg.targetCycles || 5);
        document.getElementById("pidCycleText").textContent = (currentLang === "en" ? "Cycle: " : "Cykl: ") + doneC + " / " + totC;
        const pb = document.getElementById("pidProgressBar");
        pb.max = Math.max(1, totC);
        pb.value = Math.min(totC, doneC);
        const tInfo = typeof msg.lastTemp === "number" ? tr("js_pid_bed_live", { t: msg.lastTemp.toFixed(1), tgt: msg.target, pwm: (msg.lastPwm ?? 0) }) : (msg.phase || "");
        const osc = (typeof msg.oscMin === "number" && typeof msg.oscMax === "number") ? (" | Osc: " + msg.oscMin.toFixed(1) + "–" + msg.oscMax.toFixed(1) + "°C") : "";
        document.getElementById("pidLiveInfo").textContent = tInfo + osc;
        drawThermalTuneChart("pidCanvas", lastPidStream, "#38bdf8", "#93c5fd", currentLang === "en" ? "Collecting M303 E-1 data..." : "Zbieranie danych M303 E-1...");
        return;
      }

      if (msg.type === "pid_result") {
        lastPidStream = { points: msg.points || [] };
        const doneC = Number(msg.cyclesDone || 0), totC = Number(msg.targetCycles || 5);
        document.getElementById("pidCycleText").textContent = (currentLang === "en" ? "Cycle: " : "Cykl: ") + doneC + " / " + totC;
        document.getElementById("pidProgressBar").max = Math.max(1, totC);
        document.getElementById("pidProgressBar").value = Math.min(totC, doneC);
        document.getElementById("pidLiveInfo").textContent = msg.ok ? tr("js_pid_done_ok") : tr("js_pid_done_fail");
        drawThermalTuneChart("pidCanvas", lastPidStream, "#38bdf8", "#93c5fd", tr("js_pid_no_samples"));
        if (msg.after) {
          ["P", "I", "D"].forEach(function (k) {
            if (typeof msg.after[k] === "number") document.getElementById("pid" + k).value = msg.after[k].toFixed(2);
          });
        }
        renderCompareTable("pidCompareWrap", ["P", "I", "D"], msg.before, msg.after);
        return;
      }

      if (msg.type === "c11_export") {
        document.getElementById("c11ExportWrap").style.display = "block";
        document.getElementById("c11Box").value = msg.text || "";
        return;
      }

      if (msg.type === "c10_backup") {
        document.getElementById("c10Box").value = msg.text || "";
        return;
      }

      if (msg.type === "sd_files") {
        sdActionBusy = false;
        if (msg.data && typeof msg.data === "object") {
          sdFilesData = msg.data;
        }
        renderSdFilesTable();
        return;
      }

      if (msg.type === "sd_action_done") {
        sdActionBusy = false;
        setGcodeActionButtonsEnabled(!!gcodeSelectedFile);
        renderSdButtonsState();
        return;
      }

      if (msg.type === "pipeline_config") {
        if (msg.config) applyPipelineConfigToForm(msg.config);
        if (msg.saveDirs && typeof msg.saveDirs === "object") defaultSaveDirs = msg.saveDirs;
        if (msg.cliCmd) {
          cliPostprocessCmd = msg.cliCmd;
          const hintEl = document.getElementById("plCliHint");
          if (hintEl) hintEl.textContent = "CLI Post-processing: " + cliPostprocessCmd;
        }
        return;
      }

      if (msg.type === "pipeline_report") {
        renderPipelineReport(msg.report);
        return;
      }

      if (msg.type === "gcode_inspect_result") {
        renderGcodeInspectResult(msg);
        return;
      }

      if (msg.type === "gcode_preview_ready") {
        setGcodeActionButtonsEnabled(!!gcodeSelectedFile);
        openGcodePreviewModal(msg);
        return;
      }

      if (msg.type === "gcode_save_path_picked") {
        const pickBtn = document.getElementById("gcodePickPathBtn");
        if (pickBtn) pickBtn.disabled = false;
        const pathInp = document.getElementById("gcodeSavePathInput");
        const stEl = document.getElementById("gcodeSaveStatus");
        if (msg.ok && msg.path && pathInp) {
          pathInp.value = msg.path;
          if (stEl) {
            stEl.style.color = "var(--ok-fg)";
            stEl.textContent = tr("js_path_picked", { path: msg.path });
          }
        } else if (stEl) {
          stEl.style.color = msg.cancelled ? "var(--muted)" : "var(--warn-fg)";
          stEl.textContent = msg.cancelled ? tr("js_path_cancelled") : (msg.error || tr("js_path_err"));
        }
        return;
      }

      if (msg.type === "gcode_saved_result") {
        const btn = document.getElementById("gcodeSaveDiskBtn");
        if (btn) btn.disabled = false;
        const stEl = document.getElementById("gcodeSaveStatus");
        if (stEl) {
          if (msg.ok) {
            stEl.style.color = "var(--ok-fg)";
            stEl.textContent = tr("js_saved_disk", { path: msg.path, size: formatSdBytes(msg.bytes || 0) });
          } else {
            stEl.style.color = "var(--err-fg)";
            stEl.textContent = tr("js_save_err", { err: (msg.error || tr("js_unknown_err")) });
          }
        }
        return;
      }

      if (msg.type === "bft_updated") {
        if (msg.status && typeof msg.status === "object") {
          Object.assign(lastBridgeStatus, msg.status);
          updateBftStatusUi(lastBridgeStatus);
        }
        return;
      }

      if (msg.type === "console") {
        if (typeof msg.filterTemp === "boolean") document.getElementById("filterTempChk").checked = msg.filterTemp;
        if (msg.reset) {
          document.getElementById("consoleBox").innerHTML = "";
          seenSeq = 0;
        }
        const entries = Array.isArray(msg.entries) ? msg.entries : [];
        for (let i = 0; i < entries.length; i++) {
          const e = entries[i];
          if ((e.seq || 0) > seenSeq) {
            appendLogEntry(e);
            seenSeq = e.seq;
          }
        }
        return;
      }

      if (msg.type === "exec_result") {
        const stEl = document.getElementById("execStateText");
        if (msg.ok) {
          stEl.textContent = "OK: " + msg.command + " (" + (msg.durationMs || 0) + " ms)";
        } else {
          stEl.textContent = tr("js_exec_err", { cmd: msg.command, err: (msg.error || msg.state || tr("js_exec_fail")) });
          appendLogEntry({
            tsMs: 0,
            dir: "err",
            text: "[" + msg.command + "] " + (msg.error || msg.state || tr("js_exec_log_err"))
          });
        }
        return;
      }

      if (msg.type === "notice") {
        showBanner(msg.text || "", msg.level || "info");
        if (msg.logToConsole && msg.text) {
          appendLogEntry({ tsMs: 0, dir: msg.level === "err" ? "err" : "info", text: msg.text });
        }
      }
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    updateKinPreview();
    postAction("init");
  });
})();
</script>
</body>
</html>
"""


def _load_cfg_dict(cap_obj: Any, defaults: dict[str, Any]) -> dict[str, Any]:
    cfg = dict(defaults)
    try:
        raw = cap_obj.get_config()
        if raw:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                cfg.update(parsed)
    except Exception:
        pass
    return cfg


class MRiscoCPanelCapability(PagesPluginCapabilityBase):
    """Zakladka MRiscoC Panel w OrcaSlicer 2.5.2 (wykresy, presety, UBL/BLTouch/MPC/PID, konsola)."""

    def __init__(self) -> None:
        super().__init__()
        self._state_lock = threading.Lock()
        self._calib_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._poll_thread: threading.Thread | None = None
        self._ui_ready = False
        self._host = DEFAULT_HOST
        self._fallback_host = DEFAULT_FALLBACK_HOST
        self._poll_interval = DEFAULT_POLL_INTERVAL
        self._lang = DEFAULT_LANG
        self._console_last_seq = 0
        self._last_uptime_ms = -1
        self._presets: list[dict[str, Any]] = copy.deepcopy(DEFAULT_FILAMENT_PRESETS)
        self._lcd_theme: dict[str, list[int]] = copy.deepcopy(DEFAULT_LCD_COLORS)
        self._temp_history: deque[dict[str, Any]] = deque(maxlen=900)
        self._last_mesh: dict[str, Any] | None = None
        self._last_m503: dict[str, Any] | None = None
        self._sd_files_cache: dict[str, Any] | None = None
        self._last_connected: bool | None = None
        self._last_sd_busy: bool = False
        self._gcode_chunks: dict[str, dict[str, Any]] = {}
        self._formatted_files: dict[str, dict[str, Any]] = {}
        self._last_pushed_report_sig: str = ""
        self._client = BridgeHttpClient(self._host, self._fallback_host)

    def get_name(self) -> str:
        return "MRiscoC Panel"

    def get_ui(self) -> str:
        return PANEL_HTML

    def get_default_config(self) -> dict[str, Any]:
        return {
            "host": DEFAULT_HOST,
            "fallback_host": DEFAULT_FALLBACK_HOST,
            "poll_interval": DEFAULT_POLL_INTERVAL,
            "lang": DEFAULT_LANG,
            "presets": copy.deepcopy(DEFAULT_FILAMENT_PRESETS),
            "lcd_theme": copy.deepcopy(DEFAULT_LCD_COLORS),
        }

    def has_config_ui(self) -> bool:
        return False

    def on_load(self) -> None:
        cfg = _load_cfg_dict(self, self.get_default_config())
        self._apply_config(cfg)
        self._stop_event.clear()
        self._poll_thread = threading.Thread(
            target=self._poll_loop,
            name="mrisoc-panel-poller",
            daemon=True,
        )
        self._poll_thread.start()

    def on_unload(self) -> None:
        self._stop_event.set()
        self._wake_event.set()
        with self._state_lock:
            self._ui_ready = False

    def _apply_config(self, cfg: dict[str, Any]) -> None:
        host = normalize_host_url(str(cfg.get("host", DEFAULT_HOST))) or DEFAULT_HOST
        fallback = normalize_host_url(str(cfg.get("fallback_host", DEFAULT_FALLBACK_HOST)))
        try:
            interval = float(cfg.get("poll_interval", DEFAULT_POLL_INTERVAL))
        except (TypeError, ValueError):
            interval = DEFAULT_POLL_INTERVAL
        interval = max(1.0, min(10.0, interval))
        presets = sanitize_presets(cfg.get("presets"))
        lcd_theme = sanitize_lcd_theme(cfg.get("lcd_theme"))
        lang = _normalize_lang(cfg.get("lang", DEFAULT_LANG))

        with self._state_lock:
            self._host = host
            self._fallback_host = fallback
            self._poll_interval = interval
            self._lang = lang
            self._presets = presets
            self._lcd_theme = lcd_theme
            self._console_last_seq = 0
            self._last_uptime_ms = -1

        self._client.set_hosts(host, fallback)
        _set_shared_hosts(host, fallback)
        _set_shared_lang(lang)

    def _get_lang(self) -> str:
        with self._state_lock:
            return self._lang

    def _is_en(self) -> bool:
        return self._get_lang() == "en"

    def _tr(self, pl_text: str, en_text: str) -> str:
        return en_text if self._is_en() else pl_text

    def _safe_post(self, payload: dict[str, Any]) -> None:
        try:
            self.post_message(payload)
        except Exception:
            pass

    def _spawn_worker(self, fn: Any, *args: Any) -> None:
        t = threading.Thread(target=fn, args=args, daemon=True)
        t.start()

    def on_message(self, message: str) -> None:
        try:
            payload = json.loads(message) if isinstance(message, str) else message
        except Exception:
            return
        if not isinstance(payload, dict):
            return
        if payload.get("channel") == "orca" and isinstance(payload.get("data"), dict):
            payload = payload["data"]

        msg_type = str(payload.get("type", "")).strip()
        if msg_type == "init":
            with self._state_lock:
                self._ui_ready = True
                self._console_last_seq = 0
                host = self._host
                fallback_host = self._fallback_host
                poll_interval = self._poll_interval
                lang = self._lang
                presets = copy.deepcopy(self._presets)
                lcd_theme = copy.deepcopy(self._lcd_theme)
                history = list(self._temp_history)
                cached_m503 = self._last_m503
                cached_mesh = self._last_mesh
                cached_sd = copy.deepcopy(self._sd_files_cache)
            self._safe_post({
                "type": "config",
                "host": host,
                "fallbackHost": fallback_host,
                "pollInterval": poll_interval,
                "lang": lang,
                "presets": presets,
                "lcdTheme": lcd_theme,
                "lcdElements": LCD_ELEMENTS,
                "lcdPresets": LCD_THEME_PRESETS,
            })
            pl_cfg = _get_shared_pipeline_config()
            py_exe = _resolve_cli_python()
            cli_cmd = f'"{py_exe}" "{os.path.abspath(__file__)}" --postprocess'
            self._safe_post({
                "type": "pipeline_config",
                "config": pl_cfg,
                "cliCmd": cli_cmd,
                "saveDirs": _default_save_dirs(),
            })
            if isinstance(pl_cfg.get("last_report"), dict):
                rep = pl_cfg["last_report"]
                with self._state_lock:
                    self._last_pushed_report_sig = f"{rep.get('timestamp', '')}|{rep.get('fileName', '')}"
                self._safe_post({"type": "pipeline_report", "report": rep})
            self._safe_post({"type": "temp_history", "points": history})
            if cached_m503 is not None:
                self._safe_post({"type": "m503_data", "data": cached_m503})
            if cached_mesh is not None:
                self._safe_post({"type": "mesh_data", "mesh": cached_mesh, "source": "cache"})
            if cached_sd is not None:
                self._safe_post({"type": "sd_files", "data": cached_sd})
            self._wake_event.set()
            return

        if msg_type == "refresh":
            self._wake_event.set()
            return

        if msg_type == "save_config":
            self._spawn_worker(self._handle_save_config, payload)
            return

        if msg_type == "set_lang":
            self._spawn_worker(self._handle_set_lang, payload.get("lang"))
            return

        if msg_type == "preset":
            self._spawn_worker(self._handle_preset, str(payload.get("preset", "")))
            return

        if msg_type == "save_presets":
            self._spawn_worker(self._handle_save_presets, payload.get("presets"))
            return

        if msg_type == "reset_presets":
            self._spawn_worker(self._handle_reset_presets)
            return

        if msg_type == "clear_temp_history":
            with self._state_lock:
                self._temp_history.clear()
            self._safe_post({"type": "temp_history", "points": []})
            return

        if msg_type == "set_temps":
            self._spawn_worker(self._handle_set_temps, payload.get("hotend"), payload.get("bed"))
            return

        if msg_type == "exec":
            self._spawn_worker(self._handle_exec, str(payload.get("command", "")))
            return

        if msg_type == "set_filter_temp":
            self._spawn_worker(self._handle_set_filter_temp, bool(payload.get("filterTemp", True)))
            return

        if msg_type == "load_m503":
            self._spawn_worker(self._handle_load_m503, bool(payload.get("withMesh", True)))
            return

        if msg_type == "load_mesh":
            self._spawn_worker(self._handle_load_mesh)
            return

        if msg_type == "apply_c29":
            self._spawn_worker(self._handle_apply_c29, payload)
            return

        if msg_type == "tramming_run":
            self._spawn_worker(self._handle_tramming_run, payload)
            return

        if msg_type == "build_mesh":
            self._spawn_worker(self._handle_build_mesh, payload)
            return

        if msg_type == "save_mesh_slot":
            self._spawn_worker(self._handle_save_mesh_slot, payload)
            return

        if msg_type == "set_leveling":
            self._spawn_worker(self._handle_set_leveling, payload)
            return

        if msg_type == "tilt_mesh":
            self._spawn_worker(self._handle_tilt_mesh, payload)
            return

        if msg_type == "probe_test":
            self._spawn_worker(self._handle_probe_test, payload)
            return

        if msg_type == "apply_probe_offset":
            self._spawn_worker(self._handle_apply_probe_offset, payload)
            return

        if msg_type == "mpc_autotune":
            self._spawn_worker(self._handle_mpc_autotune, payload)
            return

        if msg_type == "mpc_apply":
            self._spawn_worker(self._handle_mpc_apply, payload)
            return

        if msg_type == "pid_autotune":
            self._spawn_worker(self._handle_pid_autotune, payload)
            return

        if msg_type == "pid_apply":
            self._spawn_worker(self._handle_pid_apply, payload)
            return

        if msg_type == "apply_kinematics":
            self._spawn_worker(self._handle_apply_kinematics, payload)
            return

        if msg_type == "apply_park":
            self._spawn_worker(self._handle_apply_park, payload)
            return

        if msg_type == "test_park":
            self._spawn_worker(self._handle_test_park, payload)
            return

        if msg_type == "apply_c104":
            self._spawn_worker(self._handle_apply_c104, payload)
            return

        if msg_type == "save_eeprom":
            self._spawn_worker(self._handle_save_eeprom)
            return

        if msg_type == "export_c10":
            self._spawn_worker(self._handle_export_c10)
            return

        if msg_type == "apply_lcd_theme":
            self._spawn_worker(self._handle_apply_lcd_theme, payload)
            return

        if msg_type == "save_lcd_theme":
            self._spawn_worker(self._handle_save_lcd_theme, payload)
            return

        if msg_type == "export_c11":
            self._spawn_worker(self._handle_export_c11, payload)
            return

        if msg_type == "load_sd_files":
            self._spawn_worker(self._handle_load_sd_files, bool(payload.get("refresh", False)), True)
            return

        if msg_type == "sd_print":
            self._spawn_worker(
                self._handle_sd_print,
                str(payload.get("path", "")),
                str(payload.get("longPath", "")),
            )
            return

        if msg_type == "sd_cancel":
            self._spawn_worker(self._handle_sd_cancel)
            return

        if msg_type == "sd_delete":
            self._spawn_worker(
                self._handle_sd_delete,
                str(payload.get("path", "")),
                str(payload.get("longPath", "")),
            )
            return

        if msg_type == "set_bft":
            self._spawn_worker(self._handle_set_bft, bool(payload.get("enabled", True)))
            return

        if msg_type == "save_pipeline_config":
            self._spawn_worker(self._handle_save_pipeline_config, payload.get("config"))
            return

        if msg_type == "gcode_chunk":
            self._handle_gcode_chunk(payload)
            return

        if msg_type == "gcode_action":
            self._spawn_worker(self._handle_gcode_action, payload)
            return

        if msg_type == "pick_save_path":
            self._spawn_worker(self._handle_pick_save_path, payload)
            return

        if msg_type == "save_formatted_gcode":
            self._spawn_worker(self._handle_save_formatted_gcode, payload)
            return

    def _run_calib_steps(
        self,
        task_name: str,
        steps: list[tuple[str, float, int]],
        on_step_progress: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> tuple[bool, list[dict[str, Any]], str]:
        """Wykonuje sekwencje komend kalibracyjnych przez /api/bridge/exec pod blokada."""
        if not self._calib_lock.acquire(blocking=False):
            return False, [], self._tr(
                "Inna operacja kalibracji już trwa (poczekaj na zakończenie lub wyślij C108).",
                "Another calibration operation is already running (wait for completion or send C108).",
            )

        snaps: list[dict[str, Any]] = []
        try:
            self._safe_post({"type": "calib_busy", "busy": True, "task": task_name, "step": f"Start: {task_name}"})
            total = len(steps)
            for idx, (cmd, wait_s, custom_ms) in enumerate(steps, start=1):
                self._safe_post({
                    "type": "calib_busy",
                    "busy": True,
                    "task": task_name,
                    "step": self._tr(f"[{idx}/{total}] Wykonywanie: {cmd}", f"[{idx}/{total}] Executing: {cmd}"),
                })
                cb = (lambda snap, c=cmd: on_step_progress(c, snap)) if on_step_progress else None
                snap = self._client.exec_command(
                    cmd,
                    timeout_s=wait_s,
                    custom_timeout_ms=custom_ms,
                    on_progress=cb,
                )
                snaps.append(snap)
                if not snap.get("ok", False):
                    err = str(snap.get("error") or snap.get("state") or self._tr("Błąd komendy", "Command error"))
                    return False, snaps, f"{cmd}: {err}"
            return True, snaps, ""
        except (BridgeHttpError, BridgeConnectionError) as exc:
            return False, snaps, str(exc)
        finally:
            self._calib_lock.release()
            self._safe_post({"type": "calib_busy", "busy": False, "task": task_name, "step": ""})
            self._wake_event.set()

    def _handle_set_lang(self, raw_lang: Any) -> None:
        lang = _normalize_lang(raw_lang)
        cfg = _load_cfg_dict(self, self.get_default_config())
        cfg["lang"] = lang
        ok = self.save_config(json.dumps(cfg))
        with self._state_lock:
            self._lang = lang
        _set_shared_lang(lang)
        self._safe_post({"type": "config", "lang": lang})
        if ok:
            self._safe_post({
                "type": "notice",
                "level": "ok",
                "text": "Language switched to English." if lang == "en" else "Zmieniono język na polski.",
            })
        else:
            self._safe_post({
                "type": "notice",
                "level": "err",
                "text": "Failed to save language preference." if lang == "en" else "Nie udało się zapisać wyboru języka.",
            })

    def _handle_save_config(self, raw_payload: dict[str, Any] | str) -> None:
        if isinstance(raw_payload, str):
            payload: dict[str, Any] = {"host": raw_payload}
        elif isinstance(raw_payload, dict):
            payload = raw_payload
        else:
            payload = {}

        new_host = normalize_host_url(str(payload.get("host", "")))
        if not new_host:
            self._safe_post({
                "type": "notice",
                "level": "err",
                "text": self._tr("Nieprawidłowy adres hosta HTTP.", "Invalid HTTP host address."),
            })
            return

        cfg = _load_cfg_dict(self, self.get_default_config())
        cfg["host"] = new_host
        if "lang" in payload and payload.get("lang") is not None:
            cfg["lang"] = _normalize_lang(payload.get("lang"))

        if "fallbackHost" in payload:
            raw_fb = str(payload.get("fallbackHost", "")).strip()
            if raw_fb:
                new_fb = normalize_host_url(raw_fb)
                if not new_fb:
                    self._safe_post({
                        "type": "notice",
                        "level": "err",
                        "text": self._tr("Nieprawidłowy adres fallback HTTP.", "Invalid fallback HTTP address."),
                    })
                    return
                cfg["fallback_host"] = new_fb
            else:
                cfg["fallback_host"] = ""
        else:
            cfg["fallback_host"] = DEFAULT_FALLBACK_HOST if new_host == DEFAULT_HOST else ""

        if "pollInterval" in payload and payload.get("pollInterval") is not None:
            try:
                iv = float(payload["pollInterval"])
            except (TypeError, ValueError):
                self._safe_post({
                    "type": "notice",
                    "level": "err",
                    "text": self._tr("Nieprawidłowy interwał odświeżania (dozwolone 1..10 s).", "Invalid refresh interval (allowed 1..10 s)."),
                })
                return
            cfg["poll_interval"] = max(1.0, min(10.0, iv))

        ok = self.save_config(json.dumps(cfg))
        self._apply_config(cfg)
        with self._state_lock:
            eff_host = self._host
            eff_fb = self._fallback_host
            eff_iv = self._poll_interval
            eff_lang = self._lang
            eff_presets = copy.deepcopy(self._presets)
        self._safe_post({
            "type": "config",
            "host": eff_host,
            "fallbackHost": eff_fb,
            "pollInterval": eff_iv,
            "lang": eff_lang,
            "presets": eff_presets,
        })
        self._safe_post({"type": "console", "reset": True, "entries": []})
        if ok:
            fb_info = eff_fb or self._tr("wyłączony", "disabled")
            self._safe_post({
                "type": "notice",
                "level": "ok",
                "text": self._tr(
                    f"Zapisano konfigurację: {eff_host} (fallback: {fb_info}, co {eff_iv:g} s)",
                    f"Configuration saved: {eff_host} (fallback: {fb_info}, every {eff_iv:g} s)",
                ),
            })
        else:
            self._safe_post({"type": "notice", "level": "err", "text": self._tr("Nie udało się zapisać konfiguracji na dysk.", "Failed to save configuration to disk.")})
        self._wake_event.set()

    def _handle_save_presets(self, raw_presets: Any) -> None:
        clean = sanitize_presets(raw_presets)
        cfg = _load_cfg_dict(self, self.get_default_config())
        cfg["presets"] = clean
        ok = self.save_config(json.dumps(cfg))
        with self._state_lock:
            self._presets = clean
        self._safe_post({"type": "config", "presets": copy.deepcopy(clean)})
        self._safe_post({
            "type": "notice",
            "level": "ok" if ok else "err",
            "text": self._tr("Zapisano własne presety filamentów.", "Custom filament presets saved.") if ok else self._tr("Nie udało się zapisać presetów na dysk.", "Failed to save presets to disk."),
        })

    def _handle_reset_presets(self) -> None:
        defaults = copy.deepcopy(DEFAULT_FILAMENT_PRESETS)
        cfg = _load_cfg_dict(self, self.get_default_config())
        cfg["presets"] = defaults
        self.save_config(json.dumps(cfg))
        with self._state_lock:
            self._presets = defaults
        self._safe_post({"type": "config", "presets": copy.deepcopy(defaults)})
        self._safe_post({"type": "notice", "level": "info", "text": self._tr("Przywrócono domyślne presety filamentów.", "Default filament presets restored.")})

    def _handle_preset(self, preset_key: str) -> None:
        key_l = preset_key.strip().lower()
        with self._state_lock:
            presets = list(self._presets)
        found = next((p for p in presets if p["id"].lower() == key_l), None)
        if found is None and key_l in FILAMENT_PRESETS:
            h, b, lbl = FILAMENT_PRESETS[key_l]
            found = {"id": key_l, "name": lbl, "hotend": h, "bed": b}
        if not found:
            return
        hotend = int(found["hotend"])
        bed = int(found["bed"])
        label = f"{found['name']} ({hotend}/{bed}°C)"
        try:
            self._client.send_command([f"M104 S{hotend}", f"M140 S{bed}"])
            self._safe_post({
                "type": "notice",
                "level": "ok",
                "text": self._tr(f"Ustawiono preset {label}", f"Preset {label} applied"),
                "logToConsole": True,
            })
            self._wake_event.set()
        except (BridgeHttpError, BridgeConnectionError) as exc:
            self._safe_post({
                "type": "notice",
                "level": "err",
                "text": self._tr(f"Błąd presetu {label}: {exc}", f"Preset {label} error: {exc}"),
                "logToConsole": True,
            })

    def _handle_set_temps(self, hotend: Any, bed: Any) -> None:
        cmds: list[str] = []
        if hotend is not None:
            t_h = max(0, min(275, int(hotend)))
            cmds.append(f"M104 S{t_h}")
        if bed is not None:
            t_b = max(0, min(110, int(bed)))
            cmds.append(f"M140 S{t_b}")
        if not cmds:
            return
        try:
            self._client.send_command(cmds)
            self._wake_event.set()
        except (BridgeHttpError, BridgeConnectionError) as exc:
            self._safe_post({
                "type": "notice",
                "level": "err",
                "text": self._tr(f"Nie udało się ustawić temperatury: {exc}", f"Failed to set temperature: {exc}"),
                "logToConsole": True,
            })

    def _handle_exec(self, raw_cmd: str) -> None:
        valid, cmd, err_msg = normalize_gcode_command(raw_cmd, lang=self._get_lang())
        if not valid:
            self._safe_post({
                "type": "exec_result",
                "command": raw_cmd,
                "ok": False,
                "error": err_msg,
            })
            return

        try:
            timeout_ms = 420000 if cmd.startswith(("M303", "M306", "G29")) else 0
            wait_s = 450.0 if timeout_ms > 0 else 195.0
            snap = self._client.exec_command(cmd, timeout_s=wait_s, custom_timeout_ms=timeout_ms)
            out_txt = str(snap.get("output", ""))
            self._safe_post({
                "type": "exec_result",
                "command": cmd,
                "ok": bool(snap.get("ok", False)),
                "state": snap.get("state", "unknown"),
                "durationMs": snap.get("durationMs", 0),
                "error": snap.get("error", ""),
            })
            # Automatycznie odswiez wizualizacje po recznym M503 lub M420 V w konsoli
            if snap.get("ok", False):
                upper_cmd = cmd.upper()
                if upper_cmd.startswith("M503"):
                    parsed = parse_m503_output(out_txt)
                    with self._state_lock:
                        self._last_m503 = parsed
                    self._safe_post({"type": "m503_data", "data": parsed})
                elif upper_cmd.startswith("M420") and "V" in upper_cmd.split():
                    mesh = parse_m420v_output(out_txt)
                    if mesh["rows"] > 0:
                        with self._state_lock:
                            self._last_mesh = mesh
                        self._safe_post({"type": "mesh_data", "mesh": mesh, "source": "console"})
            self._wake_event.set()
        except (BridgeHttpError, BridgeConnectionError) as exc:
            self._safe_post({
                "type": "exec_result",
                "command": cmd,
                "ok": False,
                "state": "error",
                "error": str(exc),
            })

    def _handle_load_m503(self, with_mesh: bool = True) -> None:
        steps: list[tuple[str, float, int]] = [("M503", 20.0, 20000)]
        if with_mesh:
            steps.append(("M420 V", 20.0, 20000))
        ok, snaps, err = self._run_calib_steps(self._tr("Odczyt konfiguracji M503", "Reading M503 configuration"), steps)
        if not ok:
            self._safe_post({"type": "notice", "level": "err", "text": self._tr(f"Błąd odczytu M503: {err}", f"M503 read error: {err}")})
            return
        m503_parsed = parse_m503_output(str(snaps[0].get("output", "")))
        with self._state_lock:
            self._last_m503 = m503_parsed
        self._safe_post({"type": "m503_data", "data": m503_parsed})
        if with_mesh and len(snaps) > 1:
            mesh = parse_m420v_output(str(snaps[1].get("output", "")))
            if mesh["rows"] > 0:
                with self._state_lock:
                    self._last_mesh = mesh
                self._safe_post({"type": "mesh_data", "mesh": mesh, "source": "m420v"})
        self._safe_post({"type": "notice", "level": "ok", "text": self._tr("Pobrano aktywne nastawy z M503.", "Active settings fetched from M503.")})

    def _handle_load_mesh(self) -> None:
        ok, snaps, err = self._run_calib_steps(self._tr("Odczyt siatki M420 V", "Reading M420 V mesh"), [("M420 V", 20.0, 20000)])
        if not ok:
            self._safe_post({"type": "notice", "level": "err", "text": self._tr(f"Błąd M420 V: {err}", f"M420 V error: {err}")})
            return
        mesh = parse_m420v_output(str(snaps[0].get("output", "")))
        if mesh["rows"] > 0:
            with self._state_lock:
                self._last_mesh = mesh
        self._safe_post({"type": "mesh_data", "mesh": mesh, "source": "m420v"})
        self._safe_post({"type": "notice", "level": "ok", "text": self._tr("Odświeżono mapę topografii siatki (M420 V).", "Bed mesh topography map refreshed (M420 V).")})

    def _build_c29_command(self, payload: dict[str, Any]) -> str:
        L = int(round(float(payload.get("L", 26))))
        R = int(round(float(payload.get("R", 204))))
        F = int(round(float(payload.get("F", 26))))
        B = int(round(float(payload.get("B", 204))))
        parts = [f"C29 L{L} R{R} F{F} B{B}"]
        if payload.get("X") is not None and payload.get("Y") is not None:
            nx = max(3, min(15, int(payload["X"])))
            ny = max(3, min(15, int(payload["Y"])))
            parts.append(f"X{nx} Y{ny}")
        if payload.get("T") is not None:
            bed_t = max(0, min(110, int(round(float(payload["T"])))))
            parts.append(f"T{bed_t}")
        return " ".join(parts)

    def _handle_apply_c29(self, payload: dict[str, Any]) -> None:
        c29_cmd = self._build_c29_command(payload)
        save_eeprom = bool(payload.get("saveEeprom", False))
        steps: list[tuple[str, float, int]] = [(c29_cmd, 20.0, 20000)]
        if save_eeprom:
            steps.append(("M500", 20.0, 20000))
        steps.append(("M503", 20.0, 20000))
        ok, snaps, err = self._run_calib_steps(self._tr("Zapis marginesów C29", "Saving C29 margins"), steps)
        if not ok:
            self._safe_post({"type": "notice", "level": "err", "text": self._tr(f"Błąd C29: {err}", f"C29 error: {err}")})
            return
        parsed = parse_m503_output(str(snaps[-1].get("output", "")))
        with self._state_lock:
            self._last_m503 = parsed
        self._safe_post({"type": "m503_data", "data": parsed})
        where = self._tr("i zapisano w EEPROM (M500)", "and saved to EEPROM (M500)") if save_eeprom else self._tr("w pamięci RAM (bez M500)", "in RAM (without M500)")
        self._safe_post({"type": "notice", "level": "ok", "text": self._tr(f"Ustawiono {c29_cmd} {where}.", f"Set {c29_cmd} {where}.")})

    def _handle_tramming_run(self, payload: dict[str, Any]) -> None:
        mode = str(payload.get("mode", "g30")).lower()
        do_home = bool(payload.get("homeFirst", True))
        apply_margins = bool(payload.get("applyMargins", False))
        L = float(payload.get("L", 26))
        R = float(payload.get("R", 204))
        F = float(payload.get("F", 26))
        B = float(payload.get("B", 204))

        if mode == "g30":
            with self._state_lock:
                m503 = self._last_m503
            if m503:
                c100 = m503.get("c100", {})
                c101 = m503.get("c101", {})
                m851 = m503.get("m851", {})
                ox = float(m851.get("X", -44.0))
                oy = float(m851.get("Y", -6.0))
                min_px = float(c100.get("X", 0.0)) + ox
                max_px = float(c101.get("X", 248.0)) + ox
                min_py = float(c100.get("Y", 0.0)) + oy
                max_py = float(c101.get("Y", 231.0)) + oy
                L = max(max(5.0, min_px), min(R - 10.0, L))
                R = min(max_px, max(L + 10.0, R))
                F = max(max(5.0, min_py), min(B - 10.0, F))
                B = min(max_py, max(F + 10.0, B))

            steps: list[tuple[str, float, int]] = []
            if apply_margins:
                steps.append((self._build_c29_command(payload), 20.0, 20000))
            if do_home:
                steps.append(("G28", 190.0, 180000))
            corner_cmds = [
                ("FL", f"G30 X{L:.1f} Y{F:.1f}"),
                ("FR", f"G30 X{R:.1f} Y{F:.1f}"),
                ("BR", f"G30 X{R:.1f} Y{B:.1f}"),
                ("BL", f"G30 X{L:.1f} Y{B:.1f}"),
            ]
            for _, g30_cmd in corner_cmds:
                steps.append((g30_cmd, 45.0, 40000))

            ok, snaps, err = self._run_calib_steps("Bed Tramming 4x G30", steps)
            if not ok:
                self._safe_post({"type": "tramming_result", "ok": False, "mode": "g30", "error": err})
                self._safe_post({"type": "notice", "level": "err", "text": self._tr(f"Błąd pomiaru 4 rogów G30: {err}", f"4-corner G30 measurement error: {err}")})
                return

            g30_snaps = snaps[-4:]
            corners: dict[str, float] = {}
            for (cname, _), snap in zip(corner_cmds, g30_snaps):
                parsed = parse_g30_z(str(snap.get("output", "")))
                if parsed is not None:
                    corners[cname] = parsed["z"]

            analysis = compute_tramming_analysis(corners, lang=self._get_lang())
            self._safe_post({
                "type": "tramming_result",
                "ok": analysis["ok"],
                "mode": "g30",
                "corners": corners,
                "bounds": {"L": L, "R": R, "F": F, "B": B},
                "analysis": analysis,
            })
            if analysis["ok"]:
                self._safe_post({
                    "type": "notice",
                    "level": "ok" if analysis["range"] <= 0.05 else "info",
                    "text": self._tr(
                        f"Pomiar 4 rogów G30 zakończony! Rozstęp: {analysis['range']:.3f} mm.",
                        f"4-corner G30 measurement complete! Range: {analysis['range']:.3f} mm.",
                    ),
                })
            else:
                self._safe_post({
                    "type": "notice",
                    "level": "err",
                    "text": self._tr(
                        "G30 zakończony, ale nie odczytano wartości Bed X/Y/Z z odpowiedzi Marlina.",
                        "G30 finished, but no Bed X/Y/Z values were found in Marlin response.",
                    ),
                })
            return

        steps = []
        if apply_margins:
            steps.append((self._build_c29_command(payload), 20.0, 20000))
        if do_home:
            steps.append(("G28", 190.0, 180000))
        cmd = "G35" if mode == "g35" else "C35"
        steps.append((cmd, 200.0, 180000))

        ok, snaps, err = self._run_calib_steps(f"Bed Tramming ({cmd})", steps)
        if not ok:
            self._safe_post({"type": "tramming_result", "ok": False, "mode": mode, "error": err})
            self._safe_post({"type": "notice", "level": "err", "text": self._tr(f"Błąd {cmd}: {err}", f"{cmd} error: {err}")})
            return

        last_out = str(snaps[-1].get("output", ""))
        if mode == "g35":
            g35 = parse_g35_output(last_out)
            analysis = compute_tramming_analysis(g35["corners"], lang=self._get_lang()) if g35["corners"] else None
            self._safe_post({"type": "tramming_result", "ok": True, "mode": "g35", "g35": g35, "analysis": analysis})
            if not g35["supported"]:
                self._safe_post({
                    "type": "notice",
                    "level": "info",
                    "text": self._tr(
                        "Firmware nie ma G35 — użyj „Pomiar 4 rogów G30 (z wizualizacją)” lub kreatora LCD C35.",
                        "Firmware does not support G35 — use \"Measure 4 corners + visual (G30)\" or LCD wizard C35.",
                    ),
                })
        else:
            self._safe_post({
                "type": "tramming_result",
                "ok": True,
                "mode": "c35",
                "raw": last_out,
                "message": self._tr(
                    "Kreator C35 zakończył pomiar 4 rogów — odczytaj wartości na ekranie LCD i kliknij C108 po regulacji (lub użyj G30 dla wykresu w pluginie).",
                    "C35 wizard finished 4-corner probing — read values on the LCD and click C108 after adjusting (or use G30 for in-plugin chart).",
                ),
            })
            self._safe_post({
                "type": "notice",
                "level": "ok",
                "text": self._tr(
                    "C35 uruchomione: sprawdź odchylenia na LCD drukarki, a po regulacji naciśnij C108.",
                    "C35 started: check corner deviations on the printer LCD, then press C108 after adjusting.",
                ),
            })

    def _handle_build_mesh(self, payload: dict[str, Any]) -> None:
        do_apply_c29 = bool(payload.get("applyC29", True))
        do_heat = bool(payload.get("heatBed", False))
        do_home = bool(payload.get("homeFirst", True))
        do_smart_fill = bool(payload.get("smartFill", True))
        do_enable = bool(payload.get("enableAfter", True))
        do_dismiss_lcd = bool(payload.get("dismissLcd", True))
        fade_z = max(0.0, min(50.0, float(payload.get("fadeZ", 10.0))))
        bed_t = max(0, min(110, int(round(float(payload.get("T", 50))))))

        steps: list[tuple[str, float, int]] = []
        if do_apply_c29:
            steps.append((self._build_c29_command(payload), 20.0, 20000))
        if do_heat and bed_t > 0:
            steps.append((f"M190 S{bed_t}", 620.0, 600000))
        if do_home:
            steps.append(("G28", 190.0, 180000))
        steps.append(("G29 P1", 920.0, 900000))
        if do_dismiss_lcd:
            steps.append(("C108", 15.0, 10000))
        if do_smart_fill:
            steps.append(("G29 P3", 30.0, 25000))
        if do_enable:
            steps.append((f"M420 S1 Z{fade_z:.2f}", 20.0, 15000))
        steps.append(("M420 V", 20.0, 20000))

        def on_mesh_prog(cmd: str, snap: dict[str, Any]) -> None:
            out = str(snap.get("output", ""))
            lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
            last_ln = lines[-1] if lines else cmd
            if cmd.startswith(("M190", "G29 P1")):
                th = parse_thermal_stream(out, heater="bed", target_default=float(bed_t), lang=self._get_lang())
                if th["lastTemp"] is not None:
                    detail = self._tr(f"{cmd}: Stół {th['lastTemp']:.1f} / {bed_t}°C", f"{cmd}: Bed {th['lastTemp']:.1f} / {bed_t}°C")
                else:
                    detail = f"{cmd}: {last_ln[:70]}"
                self._safe_post({"type": "calib_busy", "busy": True, "task": "Auto Build Mesh", "step": detail})
                self._safe_post({"type": "mesh_progress", "text": detail})

        ok, snaps, err = self._run_calib_steps("Auto Build Mesh (G29 P1)", steps, on_step_progress=on_mesh_prog)
        if not ok:
            self._safe_post({"type": "mesh_progress", "text": self._tr(f"Błąd: {err}", f"Error: {err}")})
            self._safe_post({"type": "notice", "level": "err", "text": self._tr(f"Błąd budowania siatki: {err}", f"Mesh build error: {err}")})
            return

        mesh = parse_m420v_output(str(snaps[-1].get("output", "")))
        if mesh["rows"] > 0:
            with self._state_lock:
                self._last_mesh = mesh
        self._safe_post({"type": "mesh_progress", "text": self._tr(f"Gotowe ({mesh['probedCount']}/{mesh['totalCount']} pkt)", f"Done ({mesh['probedCount']}/{mesh['totalCount']} pts)")})
        self._safe_post({"type": "mesh_data", "mesh": mesh, "source": "build"})
        self._safe_post({
            "type": "notice",
            "level": "ok",
            "text": self._tr(
                "Nowa siatka UBL gotowa w RAM! Wybierz slot i zapisz do EEPROM (G29 S + M500) jeśli chcesz ją zachować.",
                "New UBL mesh ready in RAM! Select a slot and save to EEPROM (G29 S + M500) if you want to keep it.",
            ),
        })

    def _handle_save_mesh_slot(self, payload: dict[str, Any]) -> None:
        slot = max(0, min(6, int(payload.get("slot", 0))))
        run_m500 = bool(payload.get("saveM500", True))
        steps: list[tuple[str, float, int]] = [(f"G29 S{slot}", 30.0, 25000)]
        if run_m500:
            steps.append(("M500", 20.0, 20000))
        steps.append(("M420 V", 20.0, 20000))
        ok, snaps, err = self._run_calib_steps(self._tr(f"Zapis siatki do slotu {slot}", f"Saving mesh to slot {slot}"), steps)
        if not ok:
            self._safe_post({"type": "notice", "level": "err", "text": self._tr(f"Błąd zapisu siatki (G29 S{slot}): {err}", f"Mesh save error (G29 S{slot}): {err}")})
            return
        mesh = parse_m420v_output(str(snaps[-1].get("output", "")))
        if mesh["rows"] > 0:
            with self._state_lock:
                self._last_mesh = mesh
        self._safe_post({"type": "mesh_data", "mesh": mesh, "source": "save"})
        extra = " + M500" if run_m500 else ""
        self._safe_post({
            "type": "notice",
            "level": "ok",
            "text": self._tr(
                f"Zapisano aktywną siatkę do slotu EEPROM {slot} (G29 S{slot}{extra}).",
                f"Active mesh saved to EEPROM slot {slot} (G29 S{slot}{extra}).",
            ),
        })

    def _handle_set_leveling(self, payload: dict[str, Any]) -> None:
        enabled = bool(payload.get("enabled", True))
        fade_z = max(0.0, min(50.0, float(payload.get("fadeZ", 10.0))))
        cmd = f"M420 S1 Z{fade_z:.2f}" if enabled else "M420 S0"
        ok, snaps, err = self._run_calib_steps(self._tr("Przełączenie M420", "Toggling M420"), [(cmd, 20.0, 15000), ("M420 V", 20.0, 20000)])
        if not ok:
            self._safe_post({"type": "notice", "level": "err", "text": self._tr(f"Błąd {cmd}: {err}", f"{cmd} error: {err}")})
            return
        mesh = parse_m420v_output(str(snaps[-1].get("output", "")))
        if mesh["rows"] > 0:
            with self._state_lock:
                self._last_mesh = mesh
        self._safe_post({"type": "mesh_data", "mesh": mesh, "source": "toggle"})
        self._safe_post({"type": "notice", "level": "ok", "text": self._tr(f"Wykonano {cmd} (RAM).", f"Executed {cmd} (RAM).")})

    def _handle_tilt_mesh(self, payload: dict[str, Any]) -> None:
        slot = payload.get("slot")
        j_mode = str(payload.get("jMode", "J")).upper()
        if j_mode not in ("J", "J2", "J3"):
            j_mode = "J"
        do_home = bool(payload.get("homeFirst", False))
        enable_after = bool(payload.get("enableAfter", True))

        steps: list[tuple[str, float, int]] = []
        if slot is not None and str(slot) != "" and int(slot) >= 0:
            slot_i = max(0, min(6, int(slot)))
            steps.append((f"G29 L{slot_i}", 25.0, 20000))
        steps.append(("M420 V", 20.0, 20000))
        before_idx = len(steps) - 1
        if do_home:
            steps.append(("G28", 190.0, 180000))
        steps.append((f"G29 {j_mode}", 190.0, 180000))
        if enable_after:
            steps.append(("M420 S1", 20.0, 15000))
        steps.append(("M420 V", 20.0, 20000))

        ok, snaps, err = self._run_calib_steps(f"Tilt Mesh (G29 {j_mode})", steps)
        if not ok:
            self._safe_post({"type": "notice", "level": "err", "text": self._tr(f"Błąd Tilt Mesh: {err}", f"Tilt Mesh error: {err}")})
            return

        before_mesh = None
        if len(snaps) > before_idx:
            parsed_before = parse_m420v_output(str(snaps[before_idx].get("output", "")))
            if parsed_before["rows"] > 0:
                before_mesh = parsed_before

        after_mesh = parse_m420v_output(str(snaps[-1].get("output", "")))
        if after_mesh["rows"] > 0:
            with self._state_lock:
                self._last_mesh = after_mesh

        delta_matrix: list[list[float | None]] = []
        if before_mesh and after_mesh["rows"] == before_mesh["rows"] and after_mesh["cols"] == before_mesh["cols"]:
            for r in range(after_mesh["rows"]):
                drow: list[float | None] = []
                for c in range(after_mesh["cols"]):
                    a = after_mesh["matrixRows"][r][c]
                    b = before_mesh["matrixRows"][r][c]
                    drow.append(round(a - b, 4) if (a is not None and b is not None) else None)
                delta_matrix.append(drow)

        self._safe_post({"type": "mesh_data", "mesh": after_mesh, "source": "tilt"})
        self._safe_post({
            "type": "tilt_result",
            "before": before_mesh,
            "after": after_mesh,
            "deltaMatrix": delta_matrix,
            "jMode": j_mode,
        })
        self._safe_post({
            "type": "notice",
            "level": "ok",
            "text": self._tr(
                f"Tilt Mesh (G29 {j_mode}) wykonany w RAM! Zapisz do slotu EEPROM jeśli wynik jest poprawny.",
                f"Tilt Mesh (G29 {j_mode}) completed in RAM! Save to an EEPROM slot if the result looks good.",
            ),
        })

    def _handle_probe_test(self, payload: dict[str, Any]) -> None:
        p_cnt = max(3, min(20, int(payload.get("P", 10))))
        v_lvl = max(0, min(4, int(payload.get("V", 4))))
        l_legs = max(0, min(10, int(payload.get("L", 0))))
        do_engage = bool(payload.get("E", False))
        temp_disable_hs = bool(payload.get("tempDisableHs", True))
        do_home = bool(payload.get("homeFirst", True))
        restore_m420 = bool(payload.get("restoreM420", False))

        with self._state_lock:
            m503 = self._last_m503
        was_hs = bool(m503.get("m401", {}).get("hsMode", True)) if m503 else True
        swapped_hs = do_engage and temp_disable_hs and was_hs

        m48_parts = [f"M48 P{p_cnt} V{v_lvl}"]
        raw_x = str(payload.get("X", "")).strip()
        raw_y = str(payload.get("Y", "")).strip()
        if raw_x and raw_y:
            m48_parts.append(f"X{float(raw_x):.1f} Y{float(raw_y):.1f}")
        if do_engage:
            m48_parts.append("E")
        if l_legs > 0:
            m48_parts.append(f"L{l_legs}")

        steps: list[tuple[str, float, int]] = []
        if swapped_hs:
            steps.append(("M401 S0", 15.0, 10000))
        if do_home:
            steps.append(("G28", 190.0, 180000))
        m48_cmd = " ".join(m48_parts)
        steps.append((m48_cmd, 300.0, 300000))
        m48_step_pos = len(steps) - 1
        if restore_m420:
            steps.append(("M420 S1", 20.0, 15000))
        if swapped_hs:
            steps.append(("M401 S1", 15.0, 10000))

        self._safe_post({"type": "probe_progress", "done": 0, "total": p_cnt, "partial": {"samples": []}})

        def on_probe_prog(cmd: str, snap: dict[str, Any]) -> None:
            if not cmd.startswith("M48"):
                return
            partial = parse_m48_output(str(snap.get("output", "")), lang=self._get_lang())
            self._safe_post({
                "type": "probe_progress",
                "done": partial["sampleCount"],
                "total": p_cnt,
                "partial": partial,
            })

        ok, snaps, err = self._run_calib_steps(self._tr(f"Test sondy ({m48_cmd})", f"Probe test ({m48_cmd})"), steps, on_step_progress=on_probe_prog)
        if not ok:
            if swapped_hs:
                try:
                    self._client.send_command("M401 S1")
                except Exception:
                    pass
            self._safe_post({"type": "notice", "level": "err", "text": self._tr(f"Błąd M48: {err}", f"M48 error: {err}")})
            return

        res = parse_m48_output(str(snaps[m48_step_pos].get("output", "")), lang=self._get_lang())
        res["command"] = m48_cmd
        res["totalRequested"] = p_cnt
        self._safe_post({"type": "probe_result", "result": res})
        self._safe_post({
            "type": "notice",
            "level": "ok" if res["rating"] != "err" else "err",
            "text": self._tr(f"M48 zakończony ({res['sampleCount']}/{p_cnt}): {res['ratingLabel']}", f"M48 finished ({res['sampleCount']}/{p_cnt}): {res['ratingLabel']}"),
        })

    def _handle_apply_probe_offset(self, payload: dict[str, Any]) -> None:
        z_off = float(payload.get("Z", -2.26))
        x_off = payload.get("X")
        y_off = payload.get("Y")
        c_speed = payload.get("S")
        c_multi = payload.get("M")
        c_fix = payload.get("F")
        save_eeprom = bool(payload.get("saveEeprom", False))

        m851_parts = ["M851"]
        if x_off is not None and str(x_off).strip() != "":
            m851_parts.append(f"X{float(x_off):.2f}")
        if y_off is not None and str(y_off).strip() != "":
            m851_parts.append(f"Y{float(y_off):.2f}")
        m851_parts.append(f"Z{z_off:.2f}")

        steps: list[tuple[str, float, int]] = [(" ".join(m851_parts), 20.0, 15000)]

        c851_parts = ["C851"]
        if c_fix is not None and str(c_fix).strip() != "":
            c851_parts.append(f"F{float(c_fix):.5f}")
        if c_speed is not None and str(c_speed).strip() != "":
            c851_parts.append(f"S{max(60, min(1500, int(round(float(c_speed)))))}")
        if c_multi is not None and str(c_multi).strip() != "":
            c851_parts.append(f"M{max(0, min(5, int(c_multi)))}")
        if len(c851_parts) > 1:
            steps.append((" ".join(c851_parts), 20.0, 15000))

        if save_eeprom:
            steps.append(("M500", 20.0, 20000))
        steps.append(("M503", 20.0, 20000))

        ok, snaps, err = self._run_calib_steps(self._tr("Zapis offsetu sondy M851/C851", "Saving probe offset M851/C851"), steps)
        if not ok:
            self._safe_post({"type": "notice", "level": "err", "text": self._tr(f"Błąd M851/C851: {err}", f"M851/C851 error: {err}")})
            return
        parsed = parse_m503_output(str(snaps[-1].get("output", "")))
        with self._state_lock:
            self._last_m503 = parsed
        self._safe_post({"type": "m503_data", "data": parsed})
        where = self._tr("i zapisano do EEPROM (M500)", "and saved to EEPROM (M500)") if save_eeprom else self._tr("w pamięci RAM (bez M500)", "in RAM (without M500)")
        self._safe_post({"type": "notice", "level": "ok", "text": self._tr(f"Zastosowano M851/C851 {where}.", f"Applied M851/C851 {where}.")})

    def _handle_mpc_autotune(self, payload: dict[str, Any]) -> None:
        temp = max(150, min(275, int(round(float(payload.get("temp", 200))))))
        cmd = f"M306 T S{temp}"
        steps = [("M503", 20.0, 20000), (cmd, 1220.0, 1200000), ("M503", 20.0, 20000)]

        def on_mpc_prog(step_cmd: str, snap: dict[str, Any]) -> None:
            if not step_cmd.startswith("M306 T"):
                return
            st = parse_thermal_stream(str(snap.get("output", "")), heater="hotend", target_default=float(temp), lang=self._get_lang())
            self._safe_post({
                "type": "mpc_progress",
                "target": temp,
                "phase": st["phase"],
                "points": st["points"],
                "lastTemp": st["lastTemp"],
                "lastPwm": st["lastPwm"],
            })

        ok, snaps, err = self._run_calib_steps(f"Autotune MPC ({cmd})", steps, on_step_progress=on_mpc_prog)
        if not ok:
            self._safe_post({"type": "notice", "level": "err", "text": self._tr(f"Błąd M306 T: {err}", f"M306 T error: {err}")})
            return
        before = parse_m503_output(str(snaps[0].get("output", "")))["m306"]
        raw_mpc = str(snaps[1].get("output", ""))
        tuned_raw = parse_m306_result(raw_mpc)
        stream = parse_thermal_stream(raw_mpc, heater="hotend", target_default=float(temp), lang=self._get_lang())
        after = parse_m503_output(str(snaps[2].get("output", "")))["m306"]
        if tuned_raw["ok"]:
            after.update(tuned_raw["params"])
        with self._state_lock:
            self._last_m503 = parse_m503_output(str(snaps[2].get("output", "")))
        self._safe_post({
            "type": "mpc_result",
            "target": temp,
            "before": before,
            "after": after,
            "points": stream["points"],
            "phase": stream["phase"],
            "raw": raw_mpc,
        })
        self._safe_post({
            "type": "notice",
            "level": "ok",
            "text": self._tr(
                "Autotune MPC (M306 T) zakończony w RAM! Porównaj wyniki i zdecyduj czy zapisać w EEPROM (M500).",
                "MPC Autotune (M306 T) finished in RAM! Compare results and decide whether to save to EEPROM (M500).",
            ),
        })

    def _handle_mpc_apply(self, payload: dict[str, Any]) -> None:
        parts = ["M306 E0"]
        for k in ("P", "C", "R", "A", "F", "H"):
            if payload.get(k) is not None and str(payload.get(k)).strip() != "":
                val = float(payload[k])
                parts.append(f"{k}{val:.4f}" if k in ("R", "A", "F", "H") else f"{k}{val:.2f}")
        cmd = " ".join(parts)
        save_eeprom = bool(payload.get("saveEeprom", False))
        steps: list[tuple[str, float, int]] = [(cmd, 20.0, 15000)]
        if save_eeprom:
            steps.append(("M500", 20.0, 20000))
        steps.append(("M503", 20.0, 20000))
        ok, snaps, err = self._run_calib_steps(self._tr("Zastosowanie MPC M306", "Applying MPC M306"), steps)
        if not ok:
            self._safe_post({"type": "notice", "level": "err", "text": self._tr(f"Błąd M306: {err}", f"M306 error: {err}")})
            return
        parsed = parse_m503_output(str(snaps[-1].get("output", "")))
        with self._state_lock:
            self._last_m503 = parsed
        self._safe_post({"type": "m503_data", "data": parsed})
        where = self._tr("i zapisano do EEPROM (M500)", "and saved to EEPROM (M500)") if save_eeprom else self._tr("w pamięci RAM (bez M500)", "in RAM (without M500)")
        self._safe_post({"type": "notice", "level": "ok", "text": self._tr(f"Parametry MPC ustawione {where}.", f"MPC parameters set {where}.")})

    def _handle_pid_autotune(self, payload: dict[str, Any]) -> None:
        temp = max(35, min(105, int(round(float(payload.get("temp", 60))))))
        cycles = max(3, min(10, int(payload.get("cycles", 5))))
        cmd = f"M303 E-1 S{temp} C{cycles}"
        steps = [("M503", 20.0, 20000), (cmd, 1220.0, 1200000)]

        def on_pid_prog(step_cmd: str, snap: dict[str, Any]) -> None:
            if not step_cmd.startswith("M303"):
                return
            st = parse_thermal_stream(str(snap.get("output", "")), heater="bed", target_default=float(temp), lang=self._get_lang())
            self._safe_post({
                "type": "pid_progress",
                "target": temp,
                "targetCycles": cycles,
                "cyclesDone": st["cyclesDone"],
                "phase": st["phase"],
                "points": st["points"],
                "lastTemp": st["lastTemp"],
                "lastPwm": st["lastPwm"],
                "oscMin": st["oscMin"],
                "oscMax": st["oscMax"],
            })

        ok, snaps, err = self._run_calib_steps(f"Autotune Bed PID ({cmd})", steps, on_step_progress=on_pid_prog)
        if not ok:
            self._safe_post({"type": "notice", "level": "err", "text": self._tr(f"Błąd M303: {err}", f"M303 error: {err}")})
            return
        before = parse_m503_output(str(snaps[0].get("output", "")))["m304"]
        raw_pid = str(snaps[1].get("output", ""))
        tuned = parse_m303_result(raw_pid)
        stream = parse_thermal_stream(raw_pid, heater="bed", target_default=float(temp), lang=self._get_lang())
        self._safe_post({
            "type": "pid_result",
            "ok": tuned["ok"],
            "target": temp,
            "targetCycles": cycles,
            "cyclesDone": max(cycles if tuned["ok"] else 0, stream["cyclesDone"]),
            "before": before,
            "after": {"P": tuned["P"], "I": tuned["I"], "D": tuned["D"]},
            "points": stream["points"],
            "raw": raw_pid,
        })
        if tuned["ok"]:
            self._safe_post({
                "type": "notice",
                "level": "ok",
                "text": self._tr(
                    "Autotune Bed PID zakończony! Sprawdź nowe Kp/Ki/Kd i zastosuj (M304) + opcjonalnie M500.",
                    "Bed PID Autotune finished! Review the new Kp/Ki/Kd and apply (M304) + optionally M500.",
                ),
            })
        else:
            self._safe_post({
                "type": "notice",
                "level": "err",
                "text": self._tr(
                    "M303 zakończony, ale nie znaleziono wynikowych Kp/Ki/Kd w odpowiedzi — sprawdź log.",
                    "M303 finished, but resulting Kp/Ki/Kd were not found in the response — check console log.",
                ),
            })

    def _handle_pid_apply(self, payload: dict[str, Any]) -> None:
        kp = float(payload.get("P", 0.0))
        ki = float(payload.get("I", 0.0))
        kd = float(payload.get("D", 0.0))
        cmd = f"M304 P{kp:.2f} I{ki:.2f} D{kd:.2f}"
        save_eeprom = bool(payload.get("saveEeprom", False))
        steps: list[tuple[str, float, int]] = [(cmd, 20.0, 15000)]
        if save_eeprom:
            steps.append(("M500", 20.0, 20000))
        steps.append(("M503", 20.0, 20000))
        ok, snaps, err = self._run_calib_steps(self._tr("Zastosowanie Bed PID M304", "Applying Bed PID M304"), steps)
        if not ok:
            self._safe_post({"type": "notice", "level": "err", "text": self._tr(f"Błąd M304: {err}", f"M304 error: {err}")})
            return
        parsed = parse_m503_output(str(snaps[-1].get("output", "")))
        with self._state_lock:
            self._last_m503 = parsed
        self._safe_post({"type": "m503_data", "data": parsed})
        where = self._tr("i zapisano do EEPROM (M500)", "and saved to EEPROM (M500)") if save_eeprom else self._tr("w pamięci RAM (bez M500)", "in RAM (without M500)")
        self._safe_post({"type": "notice", "level": "ok", "text": self._tr(f"Parametry Bed PID ({cmd}) ustawione {where}.", f"Bed PID parameters ({cmd}) set {where}.")})

    def _apply_steps_and_refresh_m503(
        self,
        task_name: str,
        steps: list[tuple[str, float, int]],
        save_eeprom: bool,
        ok_label: str,
        err_prefix: str,
    ) -> bool:
        full_steps = list(steps)
        if save_eeprom:
            full_steps.append(("M500", 20.0, 20000))
        full_steps.append(("M503", 20.0, 20000))

        ok, snaps, err = self._run_calib_steps(task_name, full_steps)
        if not ok:
            self._safe_post({"type": "notice", "level": "err", "text": f"{err_prefix}: {err}"})
            return False
        parsed = parse_m503_output(str(snaps[-1].get("output", "")))
        with self._state_lock:
            self._last_m503 = parsed
        self._safe_post({"type": "m503_data", "data": parsed})
        where = self._tr("i zapisano w EEPROM (M500)", "and saved to EEPROM (M500)") if save_eeprom else self._tr("w pamięci RAM (bez M500)", "in RAM (without M500)")
        self._safe_post({"type": "notice", "level": "ok", "text": f"{ok_label} {where}."})
        return True

    def _merged_kinematics_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        merged = dict(payload) if isinstance(payload, dict) else {}
        with self._state_lock:
            cached = copy.deepcopy(self._last_m503) if self._last_m503 else None
        ref = cached if cached else parse_m503_output("")
        merged.setdefault("c100X", ref["c100"].get("X", 0.0))
        merged.setdefault("c100Y", ref["c100"].get("Y", 0.0))
        if ref["c100"].get("Z") is not None:
            merged.setdefault("c100Z", ref["c100"].get("Z"))
        merged.setdefault("c101X", ref["c101"].get("X", 248.0))
        merged.setdefault("c101Y", ref["c101"].get("Y", 231.0))
        merged.setdefault("c101Z", ref["c101"].get("Z", 250.0))
        merged.setdefault("c102X", ref["c102"].get("X", 230.0))
        merged.setdefault("c102Y", ref["c102"].get("Y", 230.0))
        merged.setdefault("c125X", ref["c125"].get("X", 240.0))
        merged.setdefault("c125Y", ref["c125"].get("Y", 221.0))
        merged.setdefault("c125Z", ref["c125"].get("Z", 20.0))
        return merged

    def _handle_apply_kinematics(self, payload: dict[str, Any]) -> None:
        merged = self._merged_kinematics_payload(payload)
        valid, clean, err = validate_kinematics_config(merged, require_park=False, lang=self._get_lang())
        if not valid:
            self._safe_post({"type": "notice", "level": "err", "text": err})
            return
        save_eeprom = bool(merged.get("saveEeprom", False))
        steps = [
            (clean["c100Cmd"], 20.0, 15000),
            (clean["c101Cmd"], 20.0, 15000),
            (clean["c102Cmd"], 20.0, 15000),
        ]
        self._apply_steps_and_refresh_m503(
            self._tr("Zapis kinematyki C100–C102", "Saving kinematics C100–C102"),
            steps,
            save_eeprom,
            self._tr(
                f"Ustawiono granice ({clean['c100Cmd']}, {clean['c101Cmd']}, {clean['c102Cmd']})",
                f"Limits set ({clean['c100Cmd']}, {clean['c101Cmd']}, {clean['c102Cmd']})",
            ),
            self._tr("Błąd zapisu kinematyki C100–C102", "Kinematics C100–C102 save error"),
        )

    def _handle_apply_park(self, payload: dict[str, Any]) -> None:
        merged = self._merged_kinematics_payload(payload)
        valid, clean, err = validate_kinematics_config(merged, require_park=True, lang=self._get_lang())
        if not valid:
            self._safe_post({"type": "notice", "level": "err", "text": err})
            return
        save_eeprom = bool(merged.get("saveEeprom", False))
        self._apply_steps_and_refresh_m503(
            self._tr("Zapis parkowania C125", "Saving park position C125"),
            [(clean["c125Cmd"], 20.0, 15000)],
            save_eeprom,
            self._tr(f"Ustawiono punkt parkowania ({clean['c125Cmd']})", f"Park position set ({clean['c125Cmd']})"),
            self._tr("Błąd zapisu parkowania C125", "Park C125 save error"),
        )

    def _handle_test_park(self, payload: dict[str, Any]) -> None:
        merged = self._merged_kinematics_payload(payload)
        valid, clean, err = validate_kinematics_config(merged, require_park=True, lang=self._get_lang())
        if not valid:
            self._safe_post({"type": "notice", "level": "err", "text": err})
            return

        apply_c125 = bool(merged.get("applyC125", True))
        home_first = bool(merged.get("homeFirst", True))
        steps: list[tuple[str, float, int]] = []
        if apply_c125:
            steps.append((clean["c125Cmd"], 20.0, 15000))
        if home_first:
            steps.append(("G28", 190.0, 180000))
        steps.append(("G27 P2", 65.0, 60000))

        ok, snaps, step_err = self._run_calib_steps(self._tr("Test parkowania (G27 P2)", "Park test (G27 P2)"), steps)
        if not ok:
            self._safe_post({"type": "notice", "level": "err", "text": self._tr(f"Błąd testu parkowania G27 P2: {step_err}", f"Park test G27 P2 error: {step_err}")})
            return

        park_out = str(snaps[-1].get("output", ""))
        if "head cannot be parked" in park_out.lower():
            self._safe_post({
                "type": "notice",
                "level": "err",
                "text": self._tr(
                    "G27 P2 odrzucone przez Marlina („Head cannot be parked”) — wykonaj najpierw bazowanie G28.",
                    "G27 P2 rejected by Marlin (\"Head cannot be parked\") — run G28 homing first.",
                ),
            })
            return

        self._safe_post({
            "type": "notice",
            "level": "ok",
            "text": self._tr(
                f"Test parkowania G27 P2 zakończony pomyślnie (cel: {clean['c125Cmd']}).",
                f"Park test G27 P2 succeeded (target: {clean['c125Cmd']}).",
            ),
        })

    def _handle_apply_c104(self, payload: dict[str, Any]) -> None:
        temp_raw = payload.get("T")
        allow_above = bool(payload.get("allowAbovePtfe", False))
        save_eeprom = bool(payload.get("saveEeprom", False))
        ok_t, temp, err = validate_c104_temp(temp_raw, allow_above_ptfe=allow_above, lang=self._get_lang())
        if not ok_t:
            self._safe_post({"type": "notice", "level": "err", "text": err})
            return
        cmd = f"C104 U1 T{temp}"
        self._apply_steps_and_refresh_m503(
            self._tr("Ustawienie limitu hotendu C104", "Setting hotend limit C104"),
            [(cmd, 20.0, 15000)],
            save_eeprom,
            self._tr(f"Ustawiono limit hotendu {cmd}", f"Hotend limit set {cmd}"),
            self._tr("Błąd ustawiania limitu C104", "C104 limit error"),
        )

    def _handle_save_eeprom(self) -> None:
        ok, snaps, err = self._run_calib_steps(self._tr("Zapis EEPROM (M500)", "Saving EEPROM (M500)"), [("M500", 20.0, 20000), ("M503", 20.0, 20000)])
        if not ok:
            self._safe_post({"type": "notice", "level": "err", "text": self._tr(f"Błąd zapisu EEPROM M500: {err}", f"EEPROM M500 save error: {err}")})
            return
        parsed = parse_m503_output(str(snaps[-1].get("output", "")))
        with self._state_lock:
            self._last_m503 = parsed
        self._safe_post({"type": "m503_data", "data": parsed})
        self._safe_post({"type": "notice", "level": "ok", "text": self._tr("Wszystkie bieżące parametry zapisane trwale w EEPROM (M500)!", "All current parameters permanently saved to EEPROM (M500)!")})

    def _handle_export_c10(self) -> None:
        ok, snaps, err = self._run_calib_steps(self._tr("Generowanie backupu C10", "Generating C10 backup"), [("M503", 20.0, 20000)])
        if not ok:
            self._safe_post({"type": "notice", "level": "err", "text": self._tr(f"Błąd generowania C10 z M503: {err}", f"C10 generation error from M503: {err}")})
            return
        raw_m503 = str(snaps[0].get("output", ""))
        parsed = parse_m503_output(raw_m503)
        with self._state_lock:
            self._last_m503 = parsed
        self._safe_post({"type": "m503_data", "data": parsed})
        c10_txt = build_c10_backup_gcode(raw_m503)
        self._safe_post({"type": "c10_backup", "text": c10_txt})
        self._safe_post({"type": "notice", "level": "ok", "text": self._tr("Wygenerowano skrypt backupowy C10 (.gco) z bieżących nastaw M503.", "Generated C10 backup script (.gco) from current M503 settings.")})

    def _handle_save_lcd_theme(self, payload: dict[str, Any]) -> None:
        clean = sanitize_lcd_theme(payload.get("colors"))
        cfg = _load_cfg_dict(self, self.get_default_config())
        cfg["lcd_theme"] = clean
        ok = self.save_config(json.dumps(cfg))
        with self._state_lock:
            self._lcd_theme = clean
        self._safe_post({"type": "config", "lcdTheme": copy.deepcopy(clean)})
        self._safe_post({
            "type": "notice",
            "level": "ok" if ok else "err",
            "text": self._tr("Zapisano własny motyw LCD w konfiguracji pluginu OrcaSlicer.", "Custom LCD theme saved in OrcaSlicer plugin config.") if ok else self._tr("Nie udało się zapisać motywu na dysk.", "Failed to save theme to disk."),
        })

    def _handle_apply_lcd_theme(self, payload: dict[str, Any]) -> None:
        clean = sanitize_lcd_theme(payload.get("colors"))
        save_eeprom = bool(payload.get("saveEeprom", False))
        cfg = _load_cfg_dict(self, self.get_default_config())
        cfg["lcd_theme"] = clean
        self.save_config(json.dumps(cfg))
        with self._state_lock:
            self._lcd_theme = clean

        steps: list[tuple[str, float, int]] = []
        for el in LCD_ELEMENTS:
            e = el["e"]
            r, g, b = clean[str(e)]
            steps.append((f"C11 E{e} R{r} G{g} B{b}", 10.0, 10000))
        steps.append(("C11 E0", 10.0, 10000))
        if save_eeprom:
            steps.append(("M500", 20.0, 20000))

        ok, _, err = self._run_calib_steps(self._tr("Wgrywanie motywu LCD (C11)", "Uploading LCD theme (C11)"), steps)
        if not ok:
            self._safe_post({"type": "notice", "level": "err", "text": self._tr(f"Błąd ustawiania kolorów LCD: {err}", f"LCD color update error: {err}")})
            return
        where = self._tr("i zapisano w EEPROM (M500)", "and saved to EEPROM (M500)") if save_eeprom else self._tr("(podgląd na żywo w RAM — kliknij Zapisz EEPROM jeśli zostawiasz)", "(live RAM preview — click Save EEPROM to keep)")
        self._safe_post({"type": "config", "lcdTheme": copy.deepcopy(clean)})
        self._safe_post({"type": "notice", "level": "ok", "text": self._tr(f"Motyw kolorów C11 zastosowany na LCD {where}.", f"C11 color theme applied on LCD {where}.")})

    def _handle_export_c11(self, payload: dict[str, Any]) -> None:
        clean = sanitize_lcd_theme(payload.get("colors"))
        inc_save = bool(payload.get("includeSave", False))
        txt = build_c11_theme_gcode(clean, include_save=inc_save)
        self._safe_post({"type": "c11_export", "text": txt})
        self._safe_post({"type": "notice", "level": "ok", "text": self._tr("Wygenerowano skrypt motywu C11 (.gcode / .gco).", "Generated C11 theme script (.gcode / .gco).")})

    def _handle_set_filter_temp(self, filter_temp: bool) -> None:
        try:
            effective = self._client.set_console_filter(filter_temp)
            self._safe_post({"type": "config", "filterTemp": effective})
            self._wake_event.set()
        except (BridgeHttpError, BridgeConnectionError) as exc:
            self._safe_post({
                "type": "notice",
                "level": "err",
                "text": self._tr(f"Błąd zmiany filtra M105: {exc}", f"M105 filter update error: {exc}"),
            })

    def _handle_load_sd_files(self, refresh: bool = False, notify_errors: bool = True) -> None:
        try:
            data = self._client.get_sd_files(refresh=refresh, wait_refresh=True, timeout_s=35.0)
            with self._state_lock:
                self._sd_files_cache = data
            self._safe_post({"type": "sd_files", "data": data})
        except (BridgeHttpError, BridgeConnectionError) as exc:
            self._safe_post({"type": "sd_action_done"})
            if notify_errors:
                self._safe_post({
                    "type": "notice",
                    "level": "err",
                    "text": self._tr(f"Błąd odczytu listy SD: {exc}", f"SD file list read error: {exc}"),
                })

    def _run_sd_action(self, label: str, fn: Callable[[], dict[str, Any]], ok_msg: str, refresh_after: bool = False) -> None:
        try:
            snap = fn()
            if not snap.get("ok", False):
                err = str(snap.get("error") or snap.get("output") or snap.get("state") or self._tr("Błąd operacji SD", "SD operation error"))
                self._safe_post({"type": "sd_action_done"})
                self._safe_post({"type": "notice", "level": "err", "text": f"{label}: {err}", "logToConsole": True})
                return
            if refresh_after:
                self._handle_load_sd_files(refresh=True, notify_errors=False)
            else:
                self._safe_post({"type": "sd_action_done"})
            self._safe_post({"type": "notice", "level": "ok", "text": ok_msg, "logToConsole": True})
            self._wake_event.set()
        except (BridgeHttpError, BridgeConnectionError) as exc:
            self._safe_post({"type": "sd_action_done"})
            self._safe_post({"type": "notice", "level": "err", "text": f"{label}: {exc}", "logToConsole": True})

    def _handle_sd_print(self, path: str, long_path: str = "") -> None:
        disp = long_path or path
        self._run_sd_action(
            self._tr("Start druku SD", "Start SD print"),
            lambda: self._client.print_sd_file(path),
            self._tr(f"Uruchomiono wydruk z karty SD: {disp}", f"Started print from SD card: {disp}"),
            refresh_after=False,
        )

    def _handle_sd_cancel(self) -> None:
        self._run_sd_action(
            self._tr("Anulowanie druku (M524)", "Cancel print (M524)"),
            self._client.cancel_sd_print,
            self._tr("Wysłano bezpieczne anulowanie druku z karty SD (M524).", "Sent safe SD print cancel (M524)."),
            refresh_after=False,
        )

    def _handle_sd_delete(self, path: str, long_path: str = "") -> None:
        disp = long_path or path
        self._run_sd_action(
            self._tr("Usuwanie pliku SD (M30)", "Delete SD file (M30)"),
            lambda: self._client.delete_sd_file(path),
            self._tr(f"Usunięto plik z karty SD: {disp}", f"Deleted file from SD card: {disp}"),
            refresh_after=True,
        )

    def _handle_set_bft(self, enabled: bool) -> None:
        try:
            res = self._client.set_bft_enabled(enabled)
            self._safe_post({"type": "bft_updated", "status": res})
            state_lbl = self._tr("włączony (M28 B1)", "enabled (M28 B1)") if res.get("bftEnabled", enabled) else self._tr("wyłączony (ASCII M28)", "disabled (ASCII M28)")
            self._safe_post({"type": "notice", "level": "ok", "text": self._tr(f"Tryb binarny BFT został {state_lbl}.", f"Binary BFT mode {state_lbl}.")})
            self._wake_event.set()
        except (BridgeHttpError, BridgeConnectionError) as exc:
            self._safe_post({"type": "notice", "level": "err", "text": self._tr(f"Błąd zmiany trybu BFT: {exc}", f"BFT mode change error: {exc}")})

    def _handle_save_pipeline_config(self, raw_cfg: Any) -> None:
        prev = _get_shared_pipeline_config()
        merged = dict(raw_cfg) if isinstance(raw_cfg, dict) else {}
        if "last_report" not in merged and isinstance(prev.get("last_report"), dict):
            merged["last_report"] = prev["last_report"]
        clean = _set_shared_pipeline_config(merged, persist=True)
        py_exe = _resolve_cli_python()
        cli_cmd = f'"{py_exe}" "{os.path.abspath(__file__)}" --postprocess'
        self._safe_post({
            "type": "pipeline_config",
            "config": clean,
            "cliCmd": cli_cmd,
            "saveDirs": _default_save_dirs(),
        })
        self._safe_post({
            "type": "notice",
            "level": "ok",
            "text": self._tr(
                f"Zapisano konfigurację SlicingPipeline (mesh={clean['mesh_mode']}, format_thumbnails={clean['format_thumbnails']}).",
                f"SlicingPipeline config saved (mesh={clean['mesh_mode']}, format_thumbnails={clean['format_thumbnails']}).",
            ),
        })

    def _handle_gcode_chunk(self, payload: dict[str, Any]) -> None:
        uid = str(payload.get("uploadId", "")).strip()
        if not uid:
            return
        try:
            idx = int(payload.get("index", 0))
            total = max(1, min(512, int(payload.get("total", 1))))
        except (TypeError, ValueError):
            return
        data = str(payload.get("data", ""))
        with self._state_lock:
            if len(self._gcode_chunks) >= 3 and uid not in self._gcode_chunks:
                oldest = next(iter(self._gcode_chunks))
                self._gcode_chunks.pop(oldest, None)
            entry = self._gcode_chunks.get(uid)
            if entry is None:
                entry = {"total": total, "parts": {}}
                self._gcode_chunks[uid] = entry
            entry["total"] = total
            entry["parts"][idx] = data

    def _handle_gcode_action(self, payload: dict[str, Any]) -> None:
        uid = str(payload.get("uploadId", "")).strip()
        file_name = str(payload.get("fileName", "model.gcode")).strip() or "model.gcode"
        action = str(payload.get("action", "inspect")).strip()
        start_print = bool(payload.get("startPrint", False))

        raw_text: str | None = None
        for _ in range(40):
            with self._state_lock:
                entry = self._gcode_chunks.get(uid)
                if entry is not None and len(entry["parts"]) >= entry["total"]:
                    parts = entry["parts"]
                    raw_text = "".join(parts.get(i, "") for i in range(entry["total"]))
                    break
            time.sleep(0.05)

        if raw_text is None:
            self._safe_post({"type": "sd_action_done"})
            self._safe_post({"type": "notice", "level": "err", "text": self._tr("Nie udało się złożyć bufora pliku G-code.", "Failed to reassemble G-code file buffer.")})
            return

        cfg = _get_shared_pipeline_config()
        res = postprocess_mriscoc_gcode(raw_text, cfg, is_text=True, in_place=False)
        report = res["report"]
        report["fileName"] = os.path.basename(file_name)
        formatted_text = str(res["gcode"] if res["gcode"] is not None else raw_text)

        prev = _get_shared_pipeline_config()
        prev["last_report"] = report
        _set_shared_pipeline_config(prev, persist=True)
        out_name = report["fileName"]
        if not out_name.lower().endswith((".gcode", ".gco")):
            out_name += ".gcode"

        with self._state_lock:
            self._last_pushed_report_sig = f"{report.get('timestamp', '')}|{report.get('fileName', '')}"
            if len(self._formatted_files) >= 3 and uid not in self._formatted_files:
                oldest_fmt = next(iter(self._formatted_files))
                self._formatted_files.pop(oldest_fmt, None)
            self._formatted_files[uid] = {
                "fileName": out_name,
                "text": formatted_text,
                "bytes": len(formatted_text.encode("utf-8")),
            }

        self._safe_post({"type": "gcode_inspect_result", "report": report})

        if action in ("preview", "download"):
            preview_text = formatted_text
            truncated_preview = False
            if len(formatted_text) > 80_000:
                lines = formatted_text.splitlines(keepends=True)
                if len(lines) > 280:
                    head_txt = "".join(lines[:220])
                    tail_txt = "".join(lines[-40:])
                    preview_text = (
                        f"{head_txt}\n"
                        f"; ... [pominięto {len(lines) - 260} linii w podglądzie — zapis na dysk zachowa 100% pliku] ...\n\n"
                        f"{tail_txt}"
                    )
                    truncated_preview = True
            dl_dir = _default_save_dirs().get("downloads") or os.path.expanduser("~")
            suggested = os.path.join(dl_dir, out_name)
            self._safe_post({
                "type": "gcode_preview_ready",
                "uploadId": uid,
                "fileName": out_name,
                "bytes": len(formatted_text.encode("utf-8")),
                "suggestedPath": suggested,
                "previewText": preview_text,
                "truncatedPreview": truncated_preview,
            })
            return

        if action == "upload_sd":
            try:
                content_bytes = formatted_text.encode("utf-8")
                self._client.upload_sd_file(report["fileName"], content_bytes, start_print=start_print)
                msg = (
                    self._tr(
                        f"Wysłano {report['fileName']} ({len(content_bytes)} B) na kartę SD i uruchomiono druk.",
                        f"Uploaded {report['fileName']} ({len(content_bytes)} B) to SD card and started printing.",
                    )
                    if start_print
                    else self._tr(
                        f"Wysłano {report['fileName']} ({len(content_bytes)} B) na kartę SD.",
                        f"Uploaded {report['fileName']} ({len(content_bytes)} B) to SD card.",
                    )
                )
                self._safe_post({"type": "notice", "level": "ok", "text": msg, "logToConsole": True})
                self._wake_event.set()
            except (BridgeHttpError, BridgeConnectionError) as exc:
                self._safe_post({"type": "notice", "level": "err", "text": self._tr(f"Błąd wysyłki G-code na SD: {exc}", f"SD G-code upload error: {exc}"), "logToConsole": True})
            finally:
                self._safe_post({"type": "sd_action_done"})

    def _handle_pick_save_path(self, payload: dict[str, Any]) -> None:
        cur_path = os.path.expanduser(str(payload.get("currentPath", "")).strip())
        def_name = os.path.basename(cur_path) or str(payload.get("defaultName", "formatted.gcode")).strip() or "formatted.gcode"
        if not def_name.lower().endswith((".gcode", ".gco")):
            def_name += ".gcode"
        cur_dir = os.path.dirname(cur_path) if cur_path else ""
        if not cur_dir or not os.path.isdir(cur_dir):
            cur_dir = _default_save_dirs().get("downloads") or os.path.expanduser("~")
            if not os.path.isdir(cur_dir):
                cur_dir = os.path.expanduser("~")

        prompt_txt = self._tr("Wybierz miejsce zapisu sformatowanego pliku .gcode:", "Choose save location for formatted .gcode file:")
        script = (
            "on run argv\n"
            "  set defName to item 1 of argv\n"
            "  set defDir to POSIX file (item 2 of argv)\n"
            f'  set chosenFile to choose file name with prompt "{prompt_txt}" default name defName default location defDir\n'
            "  return POSIX path of chosenFile\n"
            "end run\n"
        )
        try:
            proc = subprocess.run(
                ["/usr/bin/osascript", "-e", script, def_name, cur_dir],
                capture_output=True,
                text=True,
                timeout=120.0,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                chosen = proc.stdout.strip()
                if not os.path.splitext(chosen)[1]:
                    chosen += ".gcode"
                self._safe_post({"type": "gcode_save_path_picked", "ok": True, "path": chosen})
                return
            stderr_txt = (proc.stderr or "").strip()
            if "-128" in stderr_txt or "cancel" in stderr_txt.lower():
                self._safe_post({"type": "gcode_save_path_picked", "ok": False, "cancelled": True})
                return
            self._safe_post({
                "type": "gcode_save_path_picked",
                "ok": False,
                "cancelled": False,
                "error": stderr_txt or self._tr(f"osascript zwrócił kod {proc.returncode}", f"osascript returned code {proc.returncode}"),
            })
        except Exception as exc:
            self._safe_post({
                "type": "gcode_save_path_picked",
                "ok": False,
                "cancelled": False,
                "error": self._tr(
                    f"Okno systemowe niedostępne ({exc}) — wpisz ścieżkę ręcznie lub użyj przycisków folderów.",
                    f"System dialog unavailable ({exc}) — enter path manually or use quick folder buttons.",
                ),
            })

    def _handle_save_formatted_gcode(self, payload: dict[str, Any]) -> None:
        uid = str(payload.get("uploadId", "")).strip()
        raw_path = str(payload.get("targetPath", "")).strip()
        if not raw_path:
            self._safe_post({"type": "gcode_saved_result", "ok": False, "error": self._tr("Ścieżka docelowa jest pusta.", "Target path is empty.")})
            return

        formatted_text: str | None = None
        if isinstance(payload.get("inlineText"), str) and payload.get("inlineText"):
            formatted_text = str(payload["inlineText"])
        else:
            with self._state_lock:
                cached = self._formatted_files.get(uid)
                if cached is not None:
                    formatted_text = str(cached.get("text", ""))
                elif uid in self._gcode_chunks:
                    entry = self._gcode_chunks[uid]
                    if len(entry["parts"]) >= entry["total"]:
                        raw_text = "".join(entry["parts"].get(i, "") for i in range(entry["total"]))
                        res = postprocess_mriscoc_gcode(raw_text, _get_shared_pipeline_config(), is_text=True, in_place=False)
                        formatted_text = str(res["gcode"] if res["gcode"] is not None else raw_text)

        if formatted_text is None:
            self._safe_post({"type": "gcode_saved_result", "ok": False, "error": self._tr("Brak bufora sformatowanego pliku.", "Formatted file buffer is missing.")})
            return

        target_path = os.path.realpath(os.path.expanduser(raw_path))
        if os.path.isdir(target_path):
            fname = str(payload.get("fileName", "formatted.gcode")).strip() or "formatted.gcode"
            target_path = os.path.join(target_path, fname)
        if not os.path.splitext(target_path)[1]:
            target_path += ".gcode"

        parent = os.path.dirname(target_path)
        if not parent or not os.path.isdir(parent):
            self._safe_post({"type": "gcode_saved_result", "ok": False, "error": self._tr(f"Folder docelowy nie istnieje: {parent}", f"Target directory does not exist: {parent}")})
            return

        try:
            with open(target_path, "w", encoding="utf-8") as fh:
                fh.write(formatted_text)
            saved_bytes = len(formatted_text.encode("utf-8"))
            self._safe_post({"type": "gcode_saved_result", "ok": True, "path": target_path, "bytes": saved_bytes})
            self._safe_post({"type": "notice", "level": "ok", "text": self._tr(f"Zapisano plik G-code: {target_path} ({saved_bytes} B).", f"Saved G-code file: {target_path} ({saved_bytes} B).")})
        except Exception as exc:
            err_msg = self._tr(f"Nie udało się zapisać {target_path}: {exc}", f"Failed to save {target_path}: {exc}")
            self._safe_post({"type": "gcode_saved_result", "ok": False, "error": err_msg})
            self._safe_post({"type": "notice", "level": "err", "text": err_msg})

    def _poll_once(self) -> None:
        with self._state_lock:
            ui_ready = self._ui_ready
            configured_host = self._host
            last_uptime = self._last_uptime_ms
            since = self._console_last_seq
            prev_connected = self._last_connected
            prev_sd_busy = self._last_sd_busy
            cached_sd = self._sd_files_cache

        if not ui_ready:
            return

        try:
            status = self._client.get_status()
            effective_host = self._client.get_effective_host()
            uptime_ms = int(status.get("uptimeMs", -1))
            reboot_detected = (last_uptime >= 0 and uptime_ms >= 0 and uptime_ms < last_uptime)
            cur_connected = bool(status.get("connected", False))
            cur_sd_busy = bool(status.get("sdBusy", False))

            temp_pt: dict[str, Any] | None = None
            if cur_connected:
                temp_pt = {
                    "t": int(time.time() * 1000),
                    "ha": round(float(status.get("hotendActual", 0.0)), 2),
                    "ht": round(float(status.get("hotendTarget", 0.0)), 1),
                    "ba": round(float(status.get("bedActual", 0.0)), 2),
                    "bt": round(float(status.get("bedTarget", 0.0)), 1),
                }

            with self._state_lock:
                self._last_uptime_ms = uptime_ms
                self._last_connected = cur_connected
                self._last_sd_busy = cur_sd_busy
                if temp_pt is not None:
                    self._temp_history.append(temp_pt)
                if reboot_detected:
                    self._console_last_seq = 0
                    since = 0
                if not cur_connected:
                    self._sd_files_cache = None

            self._safe_post({
                "type": "status",
                "bridgeOnline": True,
                "configuredHost": configured_host,
                "effectiveHost": effective_host,
                "status": status,
                "tempPoint": temp_pt,
            })

            pl_rep = _get_shared_pipeline_config().get("last_report")
            if isinstance(pl_rep, dict):
                sig = f"{pl_rep.get('timestamp', '')}|{pl_rep.get('fileName', '')}"
                with self._state_lock:
                    changed_rep = (sig != self._last_pushed_report_sig)
                    if changed_rep:
                        self._last_pushed_report_sig = sig
                if changed_rep:
                    self._safe_post({"type": "pipeline_report", "report": pl_rep})

            sd_count_status = status.get("sdFilesCount")
            sd_seq_status = status.get("sdListSeq")
            sd_refreshing_status = bool(status.get("sdRefreshing", False))
            cached_count = len(cached_sd.get("files", [])) if isinstance(cached_sd, dict) else -1
            cached_seq = cached_sd.get("seq") if isinstance(cached_sd, dict) else None
            need_sd_sync = cur_connected and not cur_sd_busy and (
                cached_sd is None
                or (
                    not sd_refreshing_status
                    and (
                        bool(cached_sd.get("refreshing", False))
                        or prev_connected is False
                        or prev_sd_busy
                        or (isinstance(sd_seq_status, int) and sd_seq_status != cached_seq)
                        or (isinstance(sd_count_status, int) and sd_count_status != cached_count)
                    )
                )
            )
            if need_sd_sync:
                try:
                    sd_data = self._client.get_sd_files(refresh=False, wait_refresh=False)
                    with self._state_lock:
                        self._sd_files_cache = sd_data
                    self._safe_post({"type": "sd_files", "data": sd_data})
                except (BridgeHttpError, BridgeConnectionError):
                    pass

            console_data = self._client.get_console(since=since)
            last_seq = int(console_data.get("lastSeq", 0))
            entries = console_data.get("entries") or []

            # Wykryj restart lub owiniecie seq rowniez po samym lastSeq
            if since > 0 and last_seq < since:
                console_data = self._client.get_console(since=0)
                last_seq = int(console_data.get("lastSeq", 0))
                entries = console_data.get("entries") or []
                reboot_detected = True

            with self._state_lock:
                if last_seq > self._console_last_seq or reboot_detected:
                    self._console_last_seq = last_seq

            if reboot_detected or entries or since == 0:
                self._safe_post({
                    "type": "console",
                    "reset": reboot_detected,
                    "filterTemp": bool(console_data.get("filterTemp", True)),
                    "entries": entries,
                })
        except (BridgeHttpError, BridgeConnectionError) as exc:
            self._safe_post({
                "type": "status",
                "bridgeOnline": False,
                "configuredHost": configured_host,
                "effectiveHost": self._client.get_effective_host(),
                "error": str(exc),
            })

    def _poll_loop(self) -> None:
        while not self._stop_event.is_set():
            self._poll_once()
            with self._state_lock:
                wait_s = self._poll_interval
            self._wake_event.wait(timeout=wait_s)
            self._wake_event.clear()


class MRiscoCDismissScriptCapability(ScriptPluginCapabilityBase):
    """Szybka akcja w menu Plugins: MRiscoC Dismiss LCD (C108) & Ping."""

    def get_name(self) -> str:
        return "MRiscoC Dismiss LCD (C108) & Ping"

    def get_default_config(self) -> dict[str, Any]:
        return {
            "host": DEFAULT_HOST,
            "fallback_host": DEFAULT_FALLBACK_HOST,
        }

    def execute(self) -> orca.ExecutionResult:
        shared_host, shared_fb = _get_shared_hosts()
        cfg = _load_cfg_dict(self, self.get_default_config())
        cfg_host = normalize_host_url(str(cfg.get("host", "")))
        # Uzyj hosta z MRiscoC Panel, jesli konfiguracja skryptu pozostala domyslna
        host = shared_host if (not cfg_host or cfg_host == DEFAULT_HOST) else cfg_host
        fallback = normalize_host_url(str(cfg.get("fallback_host", shared_fb)))

        lang = _get_shared_lang()
        client = BridgeHttpClient(host, fallback)
        try:
            st = client.get_status()
            if not st.get("connected", False):
                return orca.ExecutionResult.failure(
                    orca.PluginResult.RecoverableError,
                    _tr_str(lang, "Drukarka offline (USB niepodłączone)", "Printer offline (USB disconnected)"),
                    _tr_str(
                        lang,
                        f"Mostek {client.get_effective_host()} odpowiada (FW {st.get('fwVersion', '?')}), ale zasilacz 24V drukarki lub port USB OTG nie jest aktywny.",
                        f"Bridge {client.get_effective_host()} is reachable (FW {st.get('fwVersion', '?')}), but the printer 24V PSU or USB OTG port is inactive.",
                    ),
                )
            if st.get("sdBusy", False):
                return orca.ExecutionResult.failure(
                    orca.PluginResult.RecoverableError,
                    _tr_str(lang, "Trwa transfer pliku na kartę SD", "SD card file transfer in progress"),
                    _tr_str(
                        lang,
                        "Komenda C108 została wstrzymana (409 Conflict) do zakończenia zapisu SD.",
                        "C108 command paused (409 Conflict) until SD write completes.",
                    ),
                )

            snap = client.exec_command("C108", timeout_s=15.0)
            if not snap.get("ok", False):
                return orca.ExecutionResult.failure(
                    orca.PluginResult.RecoverableError,
                    _tr_str(lang, "Błąd wykonania C108", "C108 execution error"),
                    str(snap.get("error") or snap.get("output") or _tr_str(lang, "Nieznany błąd", "Unknown error")),
                )

            t_hot = float(st.get("hotendActual", 0.0))
            t_bed = float(st.get("bedActual", 0.0))
            detail = (
                f"Host: {client.get_effective_host()} | FW: {st.get('fwVersion', '?')} | "
                f"{_tr_str(lang, 'Dysza', 'Hotend')}: {t_hot:.1f}°C | {_tr_str(lang, 'Stół', 'Bed')}: {t_bed:.1f}°C | "
                f"C108 OK ({snap.get('durationMs', 0)} ms)"
            )
            return orca.ExecutionResult.success(_tr_str(lang, "MRiscoC C108 OK — drukarka gotowa", "MRiscoC C108 OK — printer ready"), detail)
        except (BridgeHttpError, BridgeConnectionError) as exc:
            return orca.ExecutionResult.failure(
                orca.PluginResult.RecoverableError,
                _tr_str(lang, "Błąd komunikacji z mostkiem ESP32-S3", "ESP32-S3 bridge communication error"),
                str(exc),
            )


class MRiscoCSlicingPipelineCapability(SlicingPipelineCapabilityBase):
    """Post-procesor SlicingPipeline (Etap 6): miniatury JPG + naglowki MRiscoC + AML C29 A."""

    def get_name(self) -> str:
        return "MRiscoC Miniatury JPG & Adaptive Mesh"

    def get_default_config(self) -> dict[str, Any]:
        return sanitize_pipeline_config({})

    def has_config_ui(self) -> bool:
        return False

    def execute(self, ctx: Any) -> Any:
        if ctx is None:
            return orca.ExecutionResult.success("MRiscoC Post-Procesor", "Brak kontekstu")
        try:
            if ctx.cancelled():
                return orca.ExecutionResult.success("Anulowano", "")
        except Exception:
            pass

        step = getattr(ctx, "step", None)
        if step != Step.psGCodePostProcess:
            return orca.ExecutionResult.success("Pominięto krok", str(step))

        gcode_path = str(getattr(ctx, "gcode_path", "") or "").strip()
        if not gcode_path or not os.path.isfile(gcode_path):
            return orca.ExecutionResult.failure(
                orca.PluginResult.RecoverableError,
                "Brak pliku G-code dla post-procesora",
                f"Ścieżka gcode_path jest pusta lub nie istnieje: {gcode_path}",
            )

        shared_cfg = _get_shared_pipeline_config()
        cap_cfg = _load_cfg_dict(self, self.get_default_config())
        merged = dict(cap_cfg)
        merged.update(shared_cfg)

        try:
            res = postprocess_mriscoc_gcode(gcode_path, merged, is_text=False, in_place=True)
            rep = res["report"]
            merged["last_report"] = rep
            _set_shared_pipeline_config(merged, persist=True)
            detail = (
                f"Plik: {rep.get('fileName')} | Zmieniono: {rep.get('modified')} | "
                f"Mesh: {rep.get('mesh', {}).get('action')}"
            )
            return orca.ExecutionResult.success("MRiscoC Post-Procesor OK", detail)
        except Exception as exc:
            return orca.ExecutionResult.failure(
                orca.PluginResult.RecoverableError,
                "Błąd MRiscoCSlicingPipelineCapability",
                str(exc),
            )


@orca.plugin
class MRiscoCEnderBridgePlugin(orca.base):
    """Punkt wejscia pluginu OrcaSlicer 2.5.2 dla ESP32-S3 Ender 3 V2 Bridge."""

    def register_capabilities(self) -> None:
        rw_paths = _default_rw_paths()
        try:
            orca.request_permissions(
                network=[
                    "http://ender3v2.local",
                    "http://192.168.0.205",
                ],
                fs_readwrite=rw_paths,
                process=["/usr/bin/osascript"],
                threading=True,
            )
        except TypeError:
            orca.request_permissions(
                network=[
                    "http://ender3v2.local",
                    "http://192.168.0.205",
                ],
                fs_readwrite=rw_paths,
                threading=True,
            )
        orca.register_capability(MRiscoCPanelCapability)
        orca.register_capability(MRiscoCSlicingPipelineCapability)
        orca.register_capability(MRiscoCDismissScriptCapability)


def _run_cli(argv: list[str]) -> int:
    if "--postprocess" in argv:
        targets = [a for a in argv if a != "--postprocess" and not a.startswith("-")]
        if not targets:
            sys.stderr.write("Uzycie: mrisoc_ender_bridge.py --postprocess <plik.gcode> [--mesh-mode=none|ubl_load|aml_c29a|adaptive_c29]\n")
            return 2
        cfg = _get_shared_pipeline_config()
        for arg in argv:
            if arg.startswith("--mesh-mode="):
                cfg["mesh_mode"] = arg.split("=", 1)[1].strip()
        cfg = sanitize_pipeline_config(cfg)
        for gcode_path in targets:
            res = postprocess_mriscoc_gcode(gcode_path, cfg, is_text=False, in_place=True)
            cfg["last_report"] = res["report"]
            _set_shared_pipeline_config(cfg, persist=True)
            print(json.dumps(res["report"], ensure_ascii=False))
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(_run_cli(sys.argv[1:]))
