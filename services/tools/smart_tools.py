"""Smart everyday utility tools:
1. Safe AST calculator (never uses eval/exec; supports Indian lakh/crore shorthand).
2. Unit conversion (length, weight, temperature, volume, area incl. cent/ground, data, time).
3. Live currency conversion via free rate APIs (Frankfurter / Open-ER), honest error if offline.
4. Translation helper (free MyMemory API or optional LLM router), honest error if offline.
5. Draft message / email generator (English, Tamil, Tanglish; formal, polite, casual tones).
"""

from __future__ import annotations

import ast
import logging
import math
import operator
import re
from typing import Any

import httpx

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# 1. Safe AST Calculator
# ---------------------------------------------------------------------------

_BINARY_OPS: dict[type[ast.operator], Any] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
}

_UNARY_OPS: dict[type[ast.unaryop], Any] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}

_SAFE_FUNCS: dict[str, Any] = {
    "sqrt": math.sqrt,
    "abs": abs,
    "round": round,
    "min": min,
    "max": max,
    "pow": pow,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "log": math.log,
    "log10": math.log10,
    "ceil": math.ceil,
    "floor": math.floor,
}

_SAFE_CONSTS: dict[str, float] = {
    "pi": math.pi,
    "e": math.e,
    "tau": math.tau,
}

_MAX_EXPONENT = 1000
_MAX_BASE = 10**9


def _preprocess_math_expression(expr: str) -> str:
    """Normalize commas, symbols, percentages, and Indian number words (lakh/crore/k)."""
    s = (expr or "").strip()
    s = s.replace("×", "*").replace("÷", "/").replace("−", "-").replace("^", "**")
    # Remove commas inside numbers: 1,00,000 -> 100000
    s = re.sub(r"(?<=\d),(?=\d)", "", s)
    # "15% of 200" -> "(15/100)*200"
    s = re.sub(
        r"(\d+(?:\.\d+)?)\s*%\s*of\s*",
        r"((\1)/100)*",
        s,
        flags=re.IGNORECASE,
    )
    # Indian & shorthand multipliers: crore/cr, lakh/lac/L, k
    s = re.sub(
        r"(\d+(?:\.\d+)?)\s*(?:crores?|cr)\b",
        r"((\1)*10000000)",
        s,
        flags=re.IGNORECASE,
    )
    s = re.sub(
        r"(\d+(?:\.\d+)?)\s*(?:lakhs?|lacs?|l)\b",
        r"((\1)*100000)",
        s,
        flags=re.IGNORECASE,
    )
    s = re.sub(
        r"(\d+(?:\.\d+)?)\s*k\b",
        r"((\1)*1000)",
        s,
        flags=re.IGNORECASE,
    )
    return s


def _eval_ast_node(node: ast.AST) -> float | int:
    if isinstance(node, ast.Expression):
        return _eval_ast_node(node.body)

    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            raise ValueError("Only numeric constants are allowed.")
        if not math.isfinite(node.value):
            raise ValueError("Non-finite numbers are not allowed.")
        return node.value

    if isinstance(node, ast.Name):
        key = node.id.lower()
        if key in _SAFE_CONSTS:
            return _SAFE_CONSTS[key]
        raise ValueError(f"Unknown identifier: {node.id}")

    if isinstance(node, ast.UnaryOp):
        op_fn = _UNARY_OPS.get(type(node.op))
        if op_fn is None:
            raise ValueError(f"Unsupported unary operator: {type(node.op).__name__}")
        return op_fn(_eval_ast_node(node.operand))

    if isinstance(node, ast.BinOp):
        left = _eval_ast_node(node.left)
        right = _eval_ast_node(node.right)
        if isinstance(node.op, ast.Pow):
            if abs(right) > _MAX_EXPONENT or abs(left) > _MAX_BASE:
                raise ValueError("Exponent or base too large.")
            result = left**right
            if isinstance(result, complex) or not math.isfinite(result):
                raise ValueError("Result is not a finite real number.")
            return result
        op_fn = _BINARY_OPS.get(type(node.op))
        if op_fn is None:
            raise ValueError(f"Unsupported operator: {type(node.op).__name__}")
        return op_fn(left, right)

    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.keywords:
            raise ValueError("Only simple math function calls are allowed.")
        fn_name = node.func.id.lower()
        fn = _SAFE_FUNCS.get(fn_name)
        if fn is None:
            raise ValueError(f"Unsupported function: {node.func.id}")
        args = [_eval_ast_node(arg) for arg in node.args]
        if fn_name == "pow" and len(args) >= 2:
            if abs(args[1]) > _MAX_EXPONENT or abs(args[0]) > _MAX_BASE:
                raise ValueError("Exponent or base too large.")
        result = fn(*args)
        if isinstance(result, complex) or not math.isfinite(result):
            raise ValueError("Result is not a finite real number.")
        return result

    raise ValueError(f"Disallowed expression element: {type(node).__name__}")


def safe_calculate(expression: str) -> dict[str, Any]:
    """Safely evaluate a math expression using Python AST (never eval/exec)."""
    raw = (expression or "").strip()
    if not raw or len(raw) > 300:
        return {
            "status": "failed",
            "expression": raw,
            "error": "Provide a math expression between 1 and 300 characters.",
        }
    normalized = _preprocess_math_expression(raw)
    try:
        tree = ast.parse(normalized, mode="eval")
        value = _eval_ast_node(tree)
        if isinstance(value, float) and value.is_integer():
            clean_val: int | float = int(value)
        elif isinstance(value, float):
            clean_val = round(value, 10)
        else:
            clean_val = value
        return {
            "status": "success",
            "expression": raw,
            "result": clean_val,
            "formatted": f"{raw} = {clean_val:,}" if isinstance(clean_val, (int, float)) else f"{raw} = {clean_val}",
        }
    except ZeroDivisionError:
        return {"status": "failed", "expression": raw, "error": "Division by zero is undefined."}
    except (SyntaxError, ValueError, TypeError, OverflowError) as exc:
        return {"status": "failed", "expression": raw, "error": str(exc)}


# ---------------------------------------------------------------------------
# 2. Unit Conversion
# ---------------------------------------------------------------------------

# Each category maps canonical unit -> factor to base unit
_UNIT_CATEGORIES: dict[str, dict[str, float]] = {
    "length": {
        "mm": 0.001,
        "cm": 0.01,
        "m": 1.0,
        "km": 1000.0,
        "in": 0.0254,
        "ft": 0.3048,
        "yd": 0.9144,
        "mi": 1609.344,
    },
    "weight": {
        "mg": 0.001,
        "g": 1.0,
        "kg": 1000.0,
        "tonne": 1_000_000.0,
        "oz": 28.349523125,
        "lb": 453.59237,
    },
    "volume": {
        "ml": 0.001,
        "l": 1.0,
        "tsp": 0.00492892,
        "tbsp": 0.0147868,
        "cup": 0.236588,
        "gal": 3.785411784,
    },
    "area": {
        "sqm": 1.0,
        "sqft": 0.09290304,
        "sqkm": 1_000_000.0,
        "acre": 4046.8564224,
        "hectare": 10_000.0,
        "cent": 40.468564224,      # 1/100 acre (common in Tamil Nadu)
        "ground": 222.967296,      # 2400 sqft (common in Chennai/TN)
    },
    "data": {
        "b": 1.0,
        "kb": 1024.0,
        "mb": 1024.0**2,
        "gb": 1024.0**3,
        "tb": 1024.0**4,
    },
    "time": {
        "s": 1.0,
        "min": 60.0,
        "hr": 3600.0,
        "day": 86400.0,
        "week": 604800.0,
    },
}

_UNIT_ALIASES: dict[str, str] = {
    "millimeter": "mm", "millimeters": "mm", "millimetre": "mm",
    "centimeter": "cm", "centimeters": "cm", "centimetre": "cm",
    "meter": "m", "meters": "m", "metre": "m", "metres": "m",
    "kilometer": "km", "kilometers": "km", "kilometre": "km", "kms": "km",
    "inch": "in", "inches": "in",
    "foot": "ft", "feet": "ft",
    "yard": "yd", "yards": "yd",
    "mile": "mi", "miles": "mi",
    "milligram": "mg", "milligrams": "mg",
    "gram": "g", "grams": "g", "gm": "g",
    "kilogram": "kg", "kilograms": "kg", "kgs": "kg",
    "t": "tonne", "ton": "tonne", "tons": "tonne", "tonnes": "tonne",
    "ounce": "oz", "ounces": "oz",
    "pound": "lb", "pounds": "lb", "lbs": "lb",
    "milliliter": "ml", "milliliters": "ml", "millilitre": "ml",
    "liter": "l", "liters": "l", "litre": "l", "litres": "l",
    "teaspoon": "tsp", "tablespoon": "tbsp", "cups": "cup", "gallon": "gal", "gallons": "gal",
    "m2": "sqm", "sq.m": "sqm",
    "ft2": "sqft", "sq.ft": "sqft", "sft": "sqft",
    "km2": "sqkm", "sq.km": "sqkm",
    "acres": "acre", "hectares": "hectare", "cents": "cent", "grounds": "ground",
    "byte": "b", "bytes": "b",
    "sec": "s", "secs": "s", "second": "s", "seconds": "s",
    "mins": "min", "minute": "min", "minutes": "min",
    "h": "hr", "hrs": "hr", "hour": "hr", "hours": "hr",
    "days": "day", "weeks": "week",
    "celsius": "c", "degc": "c", "°c": "c",
    "fahrenheit": "f", "degf": "f", "°f": "f",
    "kelvin": "k",
}


def _normalize_unit(u: str) -> str:
    clean = (u or "").strip().lower()
    return _UNIT_ALIASES.get(clean, clean)


def convert_units(value: float, from_unit: str, to_unit: str) -> dict[str, Any]:
    """Convert between supported physical, area (incl. cent/ground), data, or temperature units."""
    if not math.isfinite(value):
        return {"status": "failed", "error": "Value must be a finite number."}

    src = _normalize_unit(from_unit)
    dst = _normalize_unit(to_unit)

    # Temperature special case
    if src in {"c", "f", "k"} and dst in {"c", "f", "k"}:
        if src == "c":
            celsius = value
        elif src == "f":
            celsius = (value - 32.0) * 5.0 / 9.0
        else:
            celsius = value - 273.15

        if dst == "c":
            out = celsius
        elif dst == "f":
            out = celsius * 9.0 / 5.0 + 32.0
        else:
            out = celsius + 273.15
        rounded = round(out, 6)
        return {
            "status": "success",
            "value": value,
            "from_unit": src.upper(),
            "to_unit": dst.upper(),
            "result": rounded,
            "formatted": f"{value} {src.upper()} = {rounded} {dst.upper()}",
        }

    for category, factors in _UNIT_CATEGORIES.items():
        if src in factors and dst in factors:
            base = value * factors[src]
            out = round(base / factors[dst], 6)
            return {
                "status": "success",
                "category": category,
                "value": value,
                "from_unit": src,
                "to_unit": dst,
                "result": out,
                "formatted": f"{value} {src} = {out} {dst}",
            }

    return {
        "status": "failed",
        "from_unit": from_unit,
        "to_unit": to_unit,
        "error": f"Unsupported or incompatible units: '{from_unit}' to '{to_unit}'.",
    }


# ---------------------------------------------------------------------------
# 3. Currency Conversion (Free Live Rates, Honest Error if Offline)
# ---------------------------------------------------------------------------

_CURRENCY_ALIASES: dict[str, str] = {
    "rs": "INR", "rs.": "INR", "inr": "INR", "₹": "INR", "rupee": "INR", "rupees": "INR",
    "usd": "USD", "$": "USD", "dollar": "USD", "dollars": "USD",
    "eur": "EUR", "€": "EUR", "euro": "EUR", "euros": "EUR",
    "gbp": "GBP", "£": "GBP", "pound": "GBP", "pounds": "GBP",
    "cad": "CAD", "aud": "AUD", "sgd": "SGD", "myr": "MYR",
    "aed": "AED", "dirham": "AED", "sar": "SAR", "riyal": "SAR",
    "jpy": "JPY", "¥": "JPY", "yen": "JPY",
}


def normalize_currency(code: str) -> str:
    clean = (code or "").strip().lower()
    if clean in _CURRENCY_ALIASES:
        return _CURRENCY_ALIASES[clean]
    return clean.upper()


async def convert_currency(
    amount: float,
    from_currency: str,
    to_currency: str,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Convert currency using live free rate APIs (Frankfurter primary, Open-ER fallback).

    Never returns hardcoded/fake exchange rates when offline.
    """
    if not math.isfinite(amount) or amount < 0:
        return {"status": "failed", "error": "Amount must be a non-negative finite number."}

    src = normalize_currency(from_currency)
    dst = normalize_currency(to_currency)
    if len(src) != 3 or len(dst) != 3 or not src.isalpha() or not dst.isalpha():
        return {"status": "failed", "error": f"Invalid currency code: {from_currency} -> {to_currency}"}

    if src == dst:
        return {
            "status": "success",
            "amount": amount,
            "from_currency": src,
            "to_currency": dst,
            "rate": 1.0,
            "result": round(amount, 2),
            "source": "identity",
            "formatted": f"{amount:.2f} {src} = {amount:.2f} {dst}",
        }

    async def _fetch(http: httpx.AsyncClient) -> dict[str, Any] | None:
        # 1. Frankfurter (ECB rates, free, no key)
        try:
            resp = await http.get(
                "https://api.frankfurter.app/latest",
                params={"amount": amount, "from": src, "to": dst},
            )
            if resp.status_code == 200:
                data = resp.json()
                rates = data.get("rates") or {}
                if dst in rates:
                    converted = round(float(rates[dst]), 4)
                    rate = round(converted / amount, 6) if amount > 0 else 0.0
                    return {
                        "status": "success",
                        "amount": amount,
                        "from_currency": src,
                        "to_currency": dst,
                        "rate": rate,
                        "result": round(converted, 2),
                        "date": data.get("date", ""),
                        "source": "Frankfurter (ECB)",
                        "formatted": f"{amount:g} {src} = {converted:.2f} {dst} (Rate: 1 {src} = {rate} {dst})",
                    }
        except Exception as exc:
            logger.warning("Frankfurter currency lookup failed (%s)", type(exc).__name__)

        # 2. Open Exchange Rates free endpoint (no key)
        try:
            resp = await http.get(f"https://open.er-api.com/v6/latest/{src}")
            if resp.status_code == 200:
                data = resp.json()
                rates = data.get("rates") or {}
                if data.get("result") == "success" and dst in rates:
                    rate = float(rates[dst])
                    converted = round(amount * rate, 2)
                    return {
                        "status": "success",
                        "amount": amount,
                        "from_currency": src,
                        "to_currency": dst,
                        "rate": round(rate, 6),
                        "result": converted,
                        "date": data.get("time_last_update_utc", ""),
                        "source": "Open-ER API",
                        "formatted": f"{amount:g} {src} = {converted:.2f} {dst} (Rate: 1 {src} = {round(rate, 4)} {dst})",
                    }
        except Exception as exc:
            logger.warning("Open-ER currency lookup failed (%s)", type(exc).__name__)

        return None

    if client is not None:
        res = await _fetch(client)
    else:
        async with httpx.AsyncClient(timeout=10.0) as http:
            res = await _fetch(http)

    if res is not None:
        return res

    return {
        "status": "failed",
        "amount": amount,
        "from_currency": src,
        "to_currency": dst,
        "error": "Live currency exchange rates are unavailable (offline or rate provider unreachable).",
    }


# ---------------------------------------------------------------------------
# 4. Translation Helper
# ---------------------------------------------------------------------------

_LANG_CODES: dict[str, str] = {
    "english": "en", "en": "en",
    "tamil": "ta", "ta": "ta",
    "hindi": "hi", "hi": "hi",
    "malayalam": "ml", "ml": "ml",
    "telugu": "te", "te": "te",
    "kannada": "kn", "kn": "kn",
    "french": "fr", "fr": "fr",
    "spanish": "es", "es": "es",
}


async def translate_text(
    text: str,
    target_language: str,
    source_language: str = "en",
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Translate text via free MyMemory API; returns honest error if offline/unsupported."""
    clean_text = (text or "").strip()
    if not clean_text:
        return {"status": "failed", "error": "Text to translate cannot be empty."}

    tgt = _LANG_CODES.get((target_language or "").strip().lower())
    src = _LANG_CODES.get((source_language or "en").strip().lower(), "en")
    if not tgt:
        return {
            "status": "unsupported",
            "error": f"Unsupported target language: {target_language}",
        }

    if src == tgt:
        return {
            "status": "success",
            "source_language": src,
            "target_language": tgt,
            "translated_text": clean_text,
            "source": "identity",
        }

    async def _call(http: httpx.AsyncClient) -> dict[str, Any] | None:
        try:
            resp = await http.get(
                "https://api.mymemory.translated.net/get",
                params={"q": clean_text[:500], "langpair": f"{src}|{tgt}"},
            )
            if resp.status_code == 200:
                data = resp.json()
                translated = (data.get("responseData") or {}).get("translatedText", "").strip()
                if translated and data.get("responseStatus") == 200:
                    return {
                        "status": "success",
                        "source_language": src,
                        "target_language": tgt,
                        "translated_text": translated,
                        "source": "MyMemory",
                    }
        except Exception as exc:
            logger.warning("Translation lookup failed (%s)", type(exc).__name__)
        return None

    if client is not None:
        res = await _call(client)
    else:
        async with httpx.AsyncClient(timeout=10.0) as http:
            res = await _call(http)

    if res is not None:
        return res

    return {
        "status": "failed",
        "source_language": src,
        "target_language": tgt,
        "error": "Translation service is unavailable (offline or provider unreachable).",
    }


# ---------------------------------------------------------------------------
# 5. Draft Message / Email Generator
# ---------------------------------------------------------------------------

def draft_message(
    purpose: str,
    recipient: str = "",
    tone: str = "polite",
    language: str = "english",
    details: str = "",
    channel: str = "whatsapp",
) -> dict[str, Any]:
    """Generate a clean draft WhatsApp message or email in English, Tamil, or Tanglish."""
    clean_purpose = (purpose or "").strip()
    if not clean_purpose:
        return {"status": "failed", "error": "Please specify what the message is about."}

    lang = (language or "english").strip().lower()
    if lang not in {"english", "tamil", "tanglish"}:
        lang = "english"
    clean_tone = (tone or "polite").strip().lower()
    if clean_tone not in {"formal", "polite", "casual"}:
        clean_tone = "polite"
    clean_channel = (channel or "whatsapp").strip().lower()
    if clean_channel not in {"whatsapp", "email"}:
        clean_channel = "whatsapp"

    to_name = (recipient or "").strip() or ("Sir/Madam" if clean_tone == "formal" else "there")
    extra = (details or "").strip()
    extra_line = f"\n\n{extra}" if extra else ""

    subject = f"Regarding: {clean_purpose.capitalize()}"

    if lang == "tamil":
        greeting = f"வணக்கம் {to_name}," if recipient else "வணக்கம்,"
        closing = "நன்றி,\n[உங்கள் பெயர்]"
        body = f"{greeting}\n\n{clean_purpose} தொடர்பாக இந்த செய்தியை அனுப்புகிறேன்.{extra_line}\n\nதயவுசெய்து உங்கள் பதிலை தெரிவிக்கவும்.\n\n{closing}"
    elif lang == "tanglish":
        greeting = f"Hi {to_name}," if recipient else "Vanakkam,"
        closing = "Thanks,\n[Your Name]"
        body = (
            f"{greeting}\n\n{clean_purpose} pathi pesalaam nu message panren.{extra_line}\n\n"
            f"Free-aa irukkumbodhu reply pannunga.\n\n{closing}"
        )
    else:
        if clean_tone == "formal":
            greeting = f"Dear {to_name},"
            closing = "Sincerely,\n[Your Name]"
            body = (
                f"{greeting}\n\nI am writing to you regarding {clean_purpose}.{extra_line}\n\n"
                f"I would appreciate your response at your earliest convenience.\n\n{closing}"
            )
        elif clean_tone == "casual":
            greeting = f"Hey {to_name},"
            closing = "Thanks,\n[Your Name]"
            body = (
                f"{greeting}\n\nQuick note about {clean_purpose}.{extra_line}\n\n"
                f"Let me know what you think!\n\n{closing}"
            )
        else:
            greeting = f"Hi {to_name},"
            closing = "Best regards,\n[Your Name]"
            body = (
                f"{greeting}\n\nHope you're doing well. Reaching out regarding {clean_purpose}.{extra_line}\n\n"
                f"Please let me know when you get a chance.\n\n{closing}"
            )

    formatted = f"*Subject:* {subject}\n\n{body}" if clean_channel == "email" else body
    return {
        "status": "success",
        "channel": clean_channel,
        "language": lang,
        "tone": clean_tone,
        "subject": subject if clean_channel == "email" else "",
        "draft": formatted,
        "note": "Draft ready — please review and fill in [Your Name] before sending.",
    }
