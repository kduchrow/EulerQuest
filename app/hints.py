"""Stolperstein-Hinweise (issue #69): deterministic retry hints per task.

``for_task(task, lesson_kind=None)`` inspects the task prompt/answer/kind/meta
and returns ``{"category": ..., "text": ...}``.  Rules are pure stdlib and
deterministic; hint texts are German like the tasks themselves and never
contain the answer value (or any digit at all), so a hint can never leak the
solution.
"""
from fractions import Fraction
import json
import re

CATEGORY_LABEL = {
    "negative": "Vorzeichen",
    "zero": "Null",
    "borrow": "Zehner leihen",
    "carry": "Zehnerübergang",
    "addition": "Addieren",
    "subtraction": "Subtrahieren",
    "multiply_split": "Multiplikation zerlegen",
    "division_check": "Probe mit der Umkehrung",
    "percent": "Prozentwert",
    "percent_base": "Grundwert",
    "square": "Quadrat/Potenz",
    "sqrt": "Wurzel",
    "order_ops": "Punkt vor Strich",
    "brackets": "Klammer zuerst",
    "fraction_common": "Brüche auf Hauptnenner",
    "fraction_mul": "Brüche multiplizieren",
    "decimal": "Dezimalzahlen",
    "isolate_x": "x freistellen",
    "negative_x": "Negatives x",
    "quadratic": "Quadratische Gleichung",
    "system": "Gleichungssystem",
    "sequence": "Folge fortsetzen",
    "word": "Sachaufgabe",
    "proportional": "Proportional rechnen",
    "fallback": "Schritt für Schritt",
}

TEXT = {
    "negative": "Achte auf das Vorzeichen: Das Ergebnis ist negativ.",
    "zero": "Achte auf die Null: Das Ergebnis ist null – prüfe die Rechnung noch einmal.",
    "borrow": "Beim Subtrahieren leihen: Ist die obere Ziffer kleiner, leih dir von der Zehnerstelle.",
    "carry": "Zehnerübergang beim Addieren: Wird die Summe der Einer größer als neun, merk dir einen Zehner.",
    "addition": "Addiere erst die Einer, dann die Zehner.",
    "subtraction": "Subtrahiere erst die Einer, dann die Zehner.",
    "multiply_split": "Zerlege eine Zahl in Zehner und Einer und multipliziere beide Teile einzeln.",
    "multiply_split_small": "Rechne in Schritten: erst das große Vielfache, dann den Rest dazu.",
    "division_check": "Mach die Probe: Multipliziere dein Ergebnis mit dem Divisor.",
    "percent": "Prozentwert: Grundwert mal Prozentsatz, geteilt durch hundert.",
    "percent_base": "Gesucht ist der Ausgangswert: Nach Rabatt oder Erhöhung sind es nicht mehr hundert Prozent.",
    "square": "Multipliziere die Zahl mit sich selbst – bei hoch drei zwei Mal.",
    "sqrt": "Frage dich: Welche Zahl mal sich selbst ergibt die Zahl unter der Wurzel?",
    "order_ops": "Punkt vor Strich: Rechne erst die Multiplikation oder Division, dann die Addition oder Subtraktion.",
    "brackets": "Klammer zuerst: Rechne zuerst, was in der Klammer steht.",
    "fraction_common": "Bringe beide Brüche zuerst auf den Hauptnenner, dann addiere oder subtrahiere die Zähler.",
    "fraction_mul": "Zähler mal Zähler und Nenner mal Nenner – kürze das Ergebnis am Schluss.",
    "decimal": "Achte auf das Komma: Multipliziere mit dem Bruchteil oder verschiebe das Komma.",
    "isolate_x": "Bringe x auf eine Seite und die Zahlen auf die andere; teile zum Schluss durch die Zahl vor dem x.",
    "negative_x": "Das x wird negativ: Kontrolliere beim Umstellen besonders das Vorzeichen.",
    "quadratic": "Suche zwei Zahlen, deren Summe und Produkt zur Gleichung passen – beide Lösungen angeben.",
    "system": "Löse eine Gleichung nach einer Variablen auf und setze in die andere ein; beide Werte prüfen.",
    "sequence": "Bestimme den Abstand oder Faktor zwischen zwei Gliedern und setze das Muster fort.",
    "word": "Schreibe die Angaben als Rechnung auf und prüfe, welche Größe gesucht ist.",
    "proportional": "Rechne zuerst den Wert für eine Einheit aus und multipliziere dann mit der gesuchten Menge.",
    "fallback": "Rechne in kleinen Schritten und prüfe dein Ergebnis mit der Umkehrung.",
}

# Fallback used when a task yields no rule-based category.
_FALLBACK = {"category": "fallback", "text": TEXT["fallback"]}

_NUM_RE = re.compile(r"-?\d+(?:[.,]\d+)?(?:\s*/\s*\d+)?")
_PLAIN_OP_RE = re.compile(r"^(\d+)\s*([+\-])\s*(\d+)$")
_PURE_MUL_RE = re.compile(r"^(?:(\d+)\s*[×x]\s*(\d+))$")


def _get(task, key, default=None):
    """Read a field from a dict or sqlite3.Row without raising."""
    if task is None:
        return default
    try:
        value = task[key]
    except (KeyError, IndexError, TypeError):
        getter = getattr(task, "get", None)
        value = getter(key, default) if callable(getter) else default
    return default if value is None else value


def _meta(task):
    meta = _get(task, "meta", None)
    if isinstance(meta, dict):
        return meta
    if isinstance(meta, str) and meta.strip():
        try:
            loaded = json.loads(meta)
        except ValueError:
            return {}
        return loaded if isinstance(loaded, dict) else {}
    return {}


def _numbers(text):
    """Parse numbers from an answer string (ints, decimals, fractions)."""
    out = []
    raw = str(text or "").replace("−", "-").replace("–", "-").replace("—", "-")
    for match in _NUM_RE.finditer(raw):
        token = match.group(0).replace(" ", "").replace(",", ".")
        try:
            if "/" in token:
                num, den = token.split("/")
                if Fraction(den) == 0:
                    continue
                out.append(Fraction(num) / Fraction(den))
            else:
                out.append(Fraction(token))
        except (ValueError, ZeroDivisionError):
            continue
    return out


def _has_two_digit_mul(prompt):
    match = _PURE_MUL_RE.match(prompt)
    if not match:
        return False
    return max(int(match.group(1)), int(match.group(2))) >= 10


def _is_order_ops(prompt):
    """Mixed +/− with ×/÷ and no brackets: 'Punkt vor Strich' applies."""
    if "(" in prompt or "²" in prompt or "³" in prompt:
        return False
    if not any(sym in prompt for sym in ("×", "÷")):
        return False
    return bool(re.search(r"[×÷].*[+\-]\s*\d", prompt) or re.search(r"[+\-]\s*\d+\s*[×÷]", prompt))


def _category(task, lesson_kind=None):
    prompt = str(_get(task, "prompt", "") or "").strip()
    answer = str(_get(task, "answer", "") or "")
    kind = str(_get(task, "kind", "") or "")
    topic = str(_get(task, "topic", "") or "")
    text = prompt.replace("−", "-")
    low = text.lower()
    vals = _numbers(answer)
    has_neg = any(v < 0 for v in vals)
    only_zero = bool(vals) and all(v == 0 for v in vals)
    lkind = str(lesson_kind or "")

    # --- challenge families / structured task kinds -----------------------
    if kind == "system" or topic == "systems" or "gesucht: x und y" in low:
        return "system"
    if kind == "quadratic" or topic == "quadratic":
        return "quadratic"
    if topic == "sequences" or low.startswith("setze die folge fort"):
        return "sequence"
    if "%" in text and ("vorher" in low or "vor dem" in low or "waren es" in low):
        return "percent_base"
    if (" kg " in low and "kosten" in low) or "km/h" in low:
        return "proportional"
    if "%" in text:
        return "percent"
    if topic == "word":
        return "word"

    # --- result-level rules (zero before negative per spec) ---------------
    if only_zero:
        return "zero"

    # --- linear equations: isolate x / negative solution -------------------
    if "x" in low and "=" in text and kind not in ("quadratic", "system"):
        return "negative_x" if has_neg else "isolate_x"

    if has_neg:
        return "negative"

    # --- brackets beat order of operations --------------------------------
    if "(" in text:
        return "brackets"
    if "√" in text:
        return "sqrt"
    if "²" in text or "³" in text:
        return "square"
    if _is_order_ops(text):
        return "order_ops"

    # --- fractions / decimals ---------------------------------------------
    if "/" in text and (kind in ("rational", "numeric") or lesson_kind == "warmup"):
        if "×" in text:
            return "fraction_mul"
        if "+" in text or "-" in text:
            return "fraction_common"
    if re.search(r"\d,\d", text):
        return "decimal"

    # --- mental arithmetic ------------------------------------------------
    plain = _PLAIN_OP_RE.match(text)
    if plain:
        a, op, b = int(plain.group(1)), plain.group(2), int(plain.group(3))
        if op == "-":
            return "borrow" if (a % 10) < (b % 10) else "subtraction"
        return "carry" if (a % 10) + (b % 10) >= 10 else "addition"
    if "÷" in text:
        return "division_check"
    if "×" in text:
        return "multiply_split"
    return "fallback"


def for_task(task, lesson_kind=None):
    """Return ``{"category", "text"}`` for a task, or None if task is empty."""
    if task is None:
        return None
    category = _category(task, lesson_kind=lesson_kind) or "fallback"
    text = TEXT.get(category) or TEXT["fallback"]
    if category == "multiply_split":
        prompt = str(_get(task, "prompt", "") or "").strip()
        if not _has_two_digit_mul(prompt):
            text = TEXT["multiply_split_small"]
    if not text:
        return None
    return {"category": category, "text": text}


def category_label(category):
    """German label for a category (UI/debug)."""
    return CATEGORY_LABEL.get(category or "", CATEGORY_LABEL["fallback"])
