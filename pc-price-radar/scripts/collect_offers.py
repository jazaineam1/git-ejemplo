#!/usr/bin/env python3
"""Conector opt-in SerpApi Google Shopping (GL=CO).

No scrapea directamente tiendas, no esquiva protecciones y no genera precios
si falta la credencial. Credenciales solo en servidor/GitHub Actions.
"""
from __future__ import annotations
import datetime as dt
import json
import os
from pathlib import Path
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "offers.json"
DEFAULT_QUERIES = [
    ("tower", "torre RTX 5060 Ti 16GB VRAM 32GB RAM 1TB SSD Bogotá"),
    ("card", "tarjeta gráfica RTX 5060 Ti 16GB GDDR7 Bogotá"),
    ("tower", "PC ensamblado RTX 5060 Ti 16GB GDDR7 Colombia"),
    ("card", "tarjeta de video RTX 5060 Ti 16G Colombia"),
]
USER_AGENT = "PCPriceRadar/0.1 (price research; authorized aggregator)"

RAM_LABEL = r"(?:RAM|DDR[45]|LPDDR[45]X?)"
RAM_PREFIX = re.compile(rf"\b{RAM_LABEL}\s*[:=-]?\s*(\d{{1,3}})\s*GB\b", re.I)
RAM_SUFFIX = re.compile(rf"\b(\d{{1,3}})\s*GB\s*{RAM_LABEL}\b", re.I)
STORAGE = r"(?:SSD(?:\s+NVME)?|NVME(?:\s+SSD)?)"
CAPACITY = r"(\d+(?:[.,]\d+)?)\s*(TB|GB)\b"
SSD_PREFIX = re.compile(rf"\b{STORAGE}\s*[:=-]?\s*{CAPACITY}", re.I)
SSD_SUFFIX = re.compile(rf"\b{CAPACITY}\s*{STORAGE}\b", re.I)
RTX = re.compile(r"\bRTX\s*[- ]?\s*(\d{4})\s*(?:(TI\s*SUPER|TI|SUPER)\b)?", re.I)
GPU_VALUE = r"(\d{1,2})\s*G(?:B)?\b"
GPU_LABEL = r"(?:VRAM|GDDR[567]X?|memoria\s+(?:(?:gr[aá]fica|de\s+video|de\s+v[ií]deo)\s+)?dedicada|memoria\s+(?:gr[aá]fica|de\s+video|de\s+v[ií]deo)|dedicated\s+(?:graphics\s+|video\s+)?memory)"
GPU_PREFIX = re.compile(rf"\b{GPU_LABEL}\s*[:=-]?\s*{GPU_VALUE}", re.I)
GPU_SUFFIX = re.compile(rf"\b{GPU_VALUE}\s*{GPU_LABEL}\b", re.I)
GPU_DIRECT = re.compile(rf"\s*(?:[-–:]\s*)?{GPU_VALUE}", re.I)
GPU_ALTERNATE = re.compile(rf"\s*(?:{GPU_LABEL}\s*)?(?:/|\||\bo\b)\s*(?:{GPU_LABEL}\s*)?(\d{{1,2}})\s*(?:GB?\b|(?=\s*[/|]))", re.I)


def _only(values):
    unique = set(values)
    return next(iter(unique)) if len(unique) == 1 else None


def _without(text, matches):
    chars = list(text)
    for m in matches:
        chars[m.start():m.end()] = " " * (m.end() - m.start())
    return "".join(chars)


def _ram_matches(title):
    prefix = []
    for match in RAM_PREFIX.finditer(title):
        # "32GB RAM 512GB SSD" owns 32GB on the left of RAM,
        # unlike "RAM 32GB SSD 1TB", where SSD has its own value.
        has_left = re.search(r"\b\d{1,3}\s*GB\s*$", title[:match.start()], re.I)
        right_labels_drive = re.match(rf"\s*{STORAGE}\b", title[match.end():], re.I)
        drive_has_own_value = SSD_PREFIX.match(title[match.end():].lstrip())
        if not (has_left and right_labels_drive and not drive_has_own_value):
            prefix.append(match)
    suffix = list(RAM_SUFFIX.finditer(_without(title, prefix)))
    return prefix + suffix


def _ssd_gb(match):
    return int(float(match[1].replace(",", ".")) * (1024 if match[2].upper() == "TB" else 1))


def extract_specs(title: str) -> dict:
    s = str(title or "")
    ram_hits = _ram_matches(s)
    no_ram = _without(s, ram_hits)
    ssd_prefix = list(SSD_PREFIX.finditer(no_ram))
    # Mask only previously assigned spans: an SSD marker can't claim two sizes.
    ssd_suffix = list(SSD_SUFFIX.finditer(_without(no_ram, ssd_prefix)))
    ssd_hits = ssd_prefix + ssd_suffix

    rtx_hits = list(RTX.finditer(s))
    models = [m[1] + re.sub(r"\s+", "", m[2] or "").lower() for m in rtx_hits]
    no_system_memory = _without(no_ram, ssd_hits)
    # Masking prevents capacity reuse; proximity still uses the original title.
    explicit = list(GPU_PREFIX.finditer(no_system_memory)) + list(GPU_SUFFIX.finditer(no_system_memory))
    vram_values = [int(m[1]) for m in explicit]
    candidates = [m.end() for m in explicit]
    for model in rtx_hits:
        direct = GPU_DIRECT.match(s, model.end())
        if direct and no_system_memory[direct.start(1):direct.end(1)].strip():
            vram_values.append(int(direct[1]))
            candidates.append(direct.end())
        else:
            # A compact variant list can omit GB on its first number: 16/8GB.
            compact = re.match(r"\s*(\d{1,2})\s*(?:/|\|)\s*(\d{1,2})\s*GB?\b", s[model.end():], re.I)
            if compact:
                vram_values.extend(map(int, compact.groups()))
    for end in candidates:
        alternate = GPU_ALTERNATE.match(s, end)
        if alternate:
            vram_values.append(int(alternate[1]))
    # Also catch explicit capacities in lists such as "16GB / 8GB GDDR7".
    if explicit and re.search(r"\b\d{1,2}\s*GB?\s*(?:/|\||\bo\b)\s*\d{1,2}\s*GB?\b", no_system_memory, re.I):
        vram_values.extend(int(n) for n in re.findall(r"\b(\d{1,2})\s*GB?\b", no_system_memory, re.I))

    kind = ""
    if re.search(r"\b(?:caja\s+vac[ií]a|gabinete\s+vac[ií]o|sin\s+(?:gpu|tarjeta)|para\s+repuestos|cooler|waterblock|soporte\s+para\s+(?:gpu|tarjeta)|cable\s+riser)\b", s, re.I):
        kind = "other"
    elif re.search(r"\b(?:port[aá]til|laptop|notebook|laptop\s+gpu)\b", s, re.I):
        kind = "laptop"
    elif re.search(r"\bmini[ -]?pc\b", s, re.I):
        kind = "minipc"
    elif re.search(r"\b(?:torre|pc\s+(?:gamer|ensamblad[oa]|armad[oa]|de\s+escritorio)|desktop|computador\s+(?:gamer|de\s+escritorio))\b", s, re.I):
        kind = "tower"
    elif not (ram_hits or ssd_hits) and re.search(r"\b(?:tarjeta\s+(?:gr[aá]fica|de\s+video)|gpu|gddr[567]x?)\b", s, re.I):
        kind = "card"

    gpu = ("nvidia" if rtx_hits or re.search(r"\bGEFORCE\s+\d{4}\b", s, re.I)
           else "arc" if re.search(r"\bIntel\s+Arc\b", s, re.I)
           else "amd" if re.search(r"\bRadeon\b", s, re.I) else "")
    return {
        "ram": _only(int(m[1]) for m in ram_hits),
        "ssd": _only(_ssd_gb(m) for m in ssd_hits),
        "vram": _only(vram_values) if len(set(models)) <= 1 else None,
        "gpu": gpu, "gpu_model": _only(models), "kind": kind,
        "screen": "OLED" if "OLED" in s.upper() else "", "battery": None,
    }


def matches_target(offer: dict, kind: str) -> bool:
    if kind not in {"tower", "card"} or offer["kind"] != kind:
        return False
    if (offer["gpu_model"] != "5060ti" or offer["vram"] != 16
            or re.search(r"\b(?:variantes|a\s+elegir)\b", offer["title"], re.I)):
        return False
    return kind == "card" or (offer["ram"] == 32 and (offer["ssd"] or 0) >= 1024)


def safe_url(url: str) -> bool:
    try:
        u = urllib.parse.urlsplit(str(url or ""))
        return u.scheme == "https" and bool(u.hostname)
    except ValueError:
        return False


def as_offer(item: dict, checked_at: str) -> dict | None:
    title = str(item.get("title") or "").strip()
    url = item.get("link") or item.get("product_link") or ""
    val = item.get("extracted_price")
    # GL=CO + extracted_price no garantiza moneda; solo aceptar importe
    # compatible con COP para evitar confundir US$ 800 con COP 800.
    if not title or not safe_url(url) or not isinstance(val, (int, float)) or not 200_000 <= val <= 150_000_000:
        return None
    specs = extract_specs(title)
    # The aggregator may advertise a different variant in its title. Explicit
    # dedicated-memory evidence in supplied descriptions must never contradict it.
    details = [item.get(name) for name in ("description", "snippet", "extensions")]
    for key, value in (item.get("product_details") or {}).items() if isinstance(item.get("product_details"), dict) else ():
        details.append(f"{key}: {value}")
    for detail in details:
        if isinstance(detail, list):
            detail = " ".join(str(v) for v in detail if isinstance(v, str))
        if not isinstance(detail, str):
            continue
        evidence = list(GPU_PREFIX.finditer(detail)) + list(GPU_SUFFIX.finditer(detail))
        if specs["vram"] is not None and any(int(m[1]) != specs["vram"] for m in evidence):
            return None
    old = item.get("extracted_old_price")
    discount = round((1 - val / old) * 100, 2) if isinstance(old, (int, float)) and old > val > 0 else 0
    source_name = str(item.get("source") or "Google Shopping (comercio no especificado)")
    pid = str(item.get("product_id") or "")
    return {
        "id": "serpapi-" + re.sub(r"[^A-Za-z0-9]", "-", pid or (url + title))[:90],
        "title": title[:170], "seller": source_name[:90], "url": url,
        "currency": "COP", "price": old if discount else val, "discount": discount, "coupon": 0,
        "shipping": None, "taxes": None, "fx": 1,
        "condition": "unknown", "checked_at": checked_at,
        "verified": False, "source": "api",
        "notes": "Precio de agregador GL=CO, moneda COP inferida por magnitud; confirmar moneda, variante, stock, estado, cupón, garantías y envío.",
        "currency_confidence": "inferred_not_verified",
        **specs,
    }


def fetch_shopping(query: str, key: str, max_price: int | None = None) -> dict:
    params = {
        "engine": "google_shopping", "q": query, "gl": "co", "hl": "es",
        "location": "Bogota, Colombia", "api_key": key,
    }
    if max_price:
        params["max_price"] = str(max_price)
    url = "https://serpapi.com/search.json?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=35) as r:
        payload = json.load(r)
    if payload.get("error"):
        raise RuntimeError("El proveedor de Shopping devolvió un error; comprueba tu cuenta y el límite de peticiones.")
    return payload


def collect(payloads: list[dict], at: str, target: str | None = None) -> list[dict]:
    results = []
    seen = set()
    for p in payloads:
        items = list(p.get("shopping_results") or [])
        for category in p.get("categorized_shopping_results") or []:
            items.extend(category.get("shopping_results") or [])
        for raw in items:
            offer = as_offer(raw, at)
            if not offer or (target is not None and not matches_target(offer, target)):
                continue
            if target is not None:
                offer["radar_target"] = target
            key = (offer["url"], offer["price"], offer["kind"], offer["gpu_model"], offer["vram"], offer["ram"], offer["ssd"])
            if key not in seen:
                seen.add(key)
                results.append(offer)
    return results


def main() -> int:
    key = os.getenv("SERPAPI_KEY", "").strip()
    if not key:
        print("Sin SERPAPI_KEY: omitiendo consulta externa; no se generan precios falsos.")
        return 2
    custom = os.getenv("PC_RADAR_QUERIES", "").strip()
    queries = [(None, q.strip()[:180]) for q in custom.split(";") if q.strip()] if custom else DEFAULT_QUERIES
    limit = max(1, min(int(os.getenv("PC_RADAR_MAX_QUERIES", "4")), 8))
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    all_payloads = []
    for target, q in queries[:limit]:
        try:
            all_payloads.append((target, fetch_shopping(q, key)))
            print("Consulta completada:", q)
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, RuntimeError) as exc:
            # Nunca mostrar URL, que contiene la clave.
            print("Consulta fallida para", repr(q), "tipo:", type(exc).__name__, file=sys.stderr)
    if len(all_payloads) != min(limit, len(queries)) or not all_payloads:
        print("Consulta incompleta: conservar offers.json previo y reportar error.", file=sys.stderr)
        return 1
    result = []
    for target in dict.fromkeys(target for target, _ in all_payloads):
        result.extend(collect([payload for group, payload in all_payloads if group == target], now, target))
    if not result:
        print("Sin fichas candidatas con precio COP plausible: se conservan los datos previos.")
        return 1
    data = {"schema_version": 1, "provider": "SerpApi Google Shopping GL=CO", "collected_at": now,
            "disclaimer": "No comprueba precios finales, inventario, envíos ni impuestos. Moneda inferida.",
            "offers": result[:180]}
    tmp = OUTPUT.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(OUTPUT)
    print("Guardadas", len(data["offers"]), "fichas. No se certifican.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
