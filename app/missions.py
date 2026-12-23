"""Mission Control: applied-math missions with real-world outcomes (issue #7).

Missions are an optional 4th unit. They reuse the existing ``lessons`` and
``tasks`` tables, so this module ships no schema of its own. A mission is a
short real-world scenario whose computed number decides the outcome; three
consecutive days form one story arc (``arc_for_day``).
"""
import datetime
import os
import random
from fractions import Fraction
from zoneinfo import ZoneInfo

_TZ = ZoneInfo(os.environ.get("MATHQUEST_TZ", "Europe/Berlin"))

SCHEMA = ""

MIN_LEVEL, MAX_LEVEL = 1, 10

ARCS = ("rakete", "bremse", "solar", "statik", "farbe", "akku")
ARC_TITLES = {
    "rakete": "Mission Rakete",
    "bremse": "Mission Bremsung",
    "solar": "Mission Solaranlage",
    "statik": "Mission Tragwerk",
    "farbe": "Mission Farbe",
    "akku": "Mission Akku",
}


def ensure_schema():
    """Missions reuse the existing lessons/tasks tables: nothing to create."""
    return None


def today():
    """Local calendar day (MATHQUEST_TZ, default Europe/Berlin)."""
    return datetime.datetime.now(_TZ).strftime("%Y-%m-%d")


def _as_date(day):
    if day is None:
        return datetime.date.fromisoformat(today())
    if isinstance(day, datetime.datetime):
        return day.date()
    if isinstance(day, datetime.date):
        return day
    return datetime.date.fromisoformat(str(day))


def arc_for_day(day):
    """Return (arc_id, day_index) for a day.

    The ordinal groups days into blocks of three: each block is one arc and
    the position inside the block is the 0..2 day index.
    """
    ordinal = _as_date(day).toordinal()
    return ARCS[(ordinal // 3) % len(ARCS)], ordinal % 3


# ---------------------------------------------------------------- helpers


def _num(value):
    """Exact decimal string for clean fractions (German comma), else fraction."""
    f = Fraction(value)
    if f.denominator == 1:
        return str(f.numerator)
    d = f.denominator
    for p in (2, 5):
        while d % p == 0:
            d //= p
    if d == 1:
        s = f"{float(f):.4f}".rstrip("0").rstrip(".")
        return s.replace(".", ",")
    return f"{f.numerator}/{f.denominator}"


def _pick(rng, level, low, mid, high):
    """Pick a parameter from the tier that matches the level (1-4, 5-7, 8-10)."""
    if level <= 4:
        options = low
    elif level <= 7:
        options = mid
    else:
        options = high
    return rng.choice(options)


def _seed_int(seed):
    try:
        return int(seed)
    except (TypeError, ValueError):
        return int.from_bytes(str(seed).encode("utf-8"), "big")


# ---------------------------------------------------------------- templates


def _rocket(level, rng):
    mass = _pick(rng, level, (800, 1000, 1200), (1500, 2000, 2500), (3000, 4000, 5000))
    accel = _pick(rng, level, (4, 5, 6, 8, 10), (8, 10, 12, 15), (12, 15, 18, 20, 25))
    burn = _pick(rng, level, (4, 6, 8), (6, 8, 10, 12), (10, 12, 15, 18, 20))
    force = mass * accel
    dv = accel * burn
    ans = str(dv)
    why = "Vor dem Start rechnest du aus Schub, Masse und Brenndauer aus, ob die Rakete genug Tempo für den Orbit bekommt."
    explanation = (
        "Grundgesetz der Mechanik: F = m · a  →  a = F / m, und Δv = a · t.\n"
        f"1) Beschleunigung: a = {force} N / {mass} kg = {accel} m/s²\n"
        f"2) Geschwindigkeit: Δv = {accel} m/s² · {burn} s = {dv} m/s\n"
        f"Wofür brauchst du das? {why}"
    )
    return {
        "prompt": (
            f"Mission Rakete: Eine Rakete hat die Masse m = {mass} kg. Das Triebwerk liefert "
            f"die Schubkraft F = {force} N und brennt t = {burn} s. Welche Geschwindigkeit "
            f"Δv (in m/s) erreicht die Rakete am Ende des Brennvorgangs?"
        ),
        "answer": ans,
        "explanation": explanation,
        "why": why,
        "outcome_ok": f"Die Rakete erreicht {ans} m/s – die Nutzlast ist im Orbit. 🚀",
        "outcome_bad_tpl": (
            "Bei {given} m/s bleibt die Rakete zu langsam: sie erreicht den Orbit nicht "
            "und stürzt zurück zur Erde."
        ),
    }


def _braking(level, rng):
    speed = _pick(rng, level, (4, 6, 8, 10), (8, 10, 12, 14, 16, 20), (16, 18, 20, 24, 26, 28, 30))
    decel = _pick(rng, level, (2, 4, 5), (4, 5, 8, 10), (5, 8, 10))
    reaction_time = _pick(rng, level, (1,), (1, 2), (1, 2))
    reaction = Fraction(speed * reaction_time)
    brake = Fraction(speed * speed, 2 * decel)
    total = reaction + brake
    ans = _num(total)
    why = "Ob du rechtzeitig bremst, entscheidet die Rechnung – ein paar Meter können Leben retten."
    explanation = (
        "Anhalteweg: s = v · t_r + v² / (2 · a).\n"
        f"1) Reaktionsweg: {speed} m/s · {reaction_time} s = {_num(reaction)} m\n"
        f"2) Bremsweg: ({speed} m/s)² / (2 · {decel} m/s²) = {_num(brake)} m\n"
        f"3) Anhalteweg: {_num(reaction)} m + {_num(brake)} m = {ans} m\n"
        f"Wofür brauchst du das? {why}"
    )
    return {
        "prompt": (
            f"Mission Bremsung: Eine Radfahrerin fährt v = {speed} m/s. Während der "
            f"Reaktionszeit t_r = {reaction_time} s fährt sie ungebremst weiter, dann bremst "
            f"sie mit a = {decel} m/s². Welchen Anhalteweg s (in m) braucht sie?"
        ),
        "answer": ans,
        "explanation": explanation,
        "why": why,
        "outcome_ok": f"Der Anhalteweg beträgt {ans} m – du stoppst rechtzeitig vor dem Kind. 🚲",
        "outcome_bad_tpl": (
            "Bei {given} m ist der Bremsweg zu kurz gerechnet: bei diesem Tempo brauchst du "
            "mehr Meter und es kracht."
        ),
    }


def _pv(level, rng):
    module_w = _pick(rng, level, (400,), (400, 450), (450, 500, 550))
    count = _pick(rng, level, (6, 8, 10), (10, 12, 14, 16), (16, 18, 20, 24))
    yield_kwh = rng.choice((900, 950, 1000))
    kwp = Fraction(count * module_w, 1000)
    production = kwp * yield_kwh
    candidates = []
    for percent in (60, 70, 75, 80, 85, 90, 95, 100, 110, 120, 130):
        consumption = production * 100 / percent
        if consumption.denominator == 1 and 1500 <= int(consumption) <= 15000:
            candidates.append((percent, int(consumption)))
    if not candidates:  # defensive: production is always an integer here
        candidates = [(100, int(production))]
    percent, consumption = rng.choice(candidates)
    coverage = Fraction(production * 100, consumption)
    ans = _num(coverage)
    why = "Bei der Planung einer Solaranlage entscheidet die Rechnung, ob der Strom fürs ganze Jahr reicht."
    explanation = (
        "Deckungsgrad: Ertrag / Verbrauch · 100.\n"
        f"1) Leistung: {count} Module · {module_w} W = {count * module_w} W = {_num(kwp)} kWp\n"
        f"2) Jahresertrag: {_num(kwp)} kWp · {yield_kwh} kWh/kWp = {_num(production)} kWh\n"
        f"3) Deckung: {_num(production)} kWh / {consumption} kWh · 100 = {ans} %\n"
        f"Wofür brauchst du das? {why}"
    )
    return {
        "prompt": (
            f"Mission Solar: Auf ein Dach kommen n = {count} Module mit je {module_w} Wp. "
            f"Der Ertrag liegt bei y = {yield_kwh} kWh pro kWp und Jahr; der Haushalt "
            f"verbraucht C = {consumption} kWh im Jahr. Wie viel Prozent des Jahresverbrauchs "
            f"deckt die Anlage?"
        ),
        "answer": ans,
        "explanation": explanation,
        "why": why,
        "outcome_ok": f"Die Anlage deckt {ans} % des Jahresverbrauchs – der Solarstrom reicht für fast das ganze Jahr. ☀️",
        "outcome_bad_tpl": (
            "Bei {given} % Deckung bleibt ein großer Teil des Stroms aus dem Netz – die Anlage "
            "ist zu klein geplant."
        ),
    }


def _load(level, rng):
    area = _pick(rng, level, (100, 150, 200, 250), (200, 300, 400), (400, 500, 600, 800))
    stress = _pick(rng, level, (4, 5, 6), (6, 8, 10), (8, 10, 12, 15))
    force = stress * area * 100  # N: stress in N/mm², area cm² -> ×100 mm²
    mass = force // 10  # g = 10 m/s²
    ans = str(mass)
    why = "Bei Decken, Brücken und Gerüsten entscheidet die Rechnung, ob ein Bauteil die Last trägt."
    explanation = (
        "Druck: σ = F / A  →  F = σ · A; Gewichtskraft F = m · g mit g = 10 m/s².\n"
        f"1) Fläche: A = {area} cm² = {area * 100} mm²\n"
        f"2) Kraft: F = {stress} N/mm² · {area * 100} mm² = {force} N\n"
        f"3) Masse: m = F / g = {force} N / 10 m/s² = {mass} kg\n"
        f"Wofür brauchst du das? {why}"
    )
    return {
        "prompt": (
            f"Mission Tragwerk: Ein Betonpfeiler hat die Querschnittsfläche A = {area} cm². "
            f"Beton darf mit σ = {stress} N/mm² belastet werden. Wie viele Kilogramm kann der "
            f"Pfeiler tragen (g = 10 m/s²)?"
        ),
        "answer": ans,
        "explanation": explanation,
        "why": why,
        "outcome_ok": f"Der Pfeiler trägt {ans} kg – die Decke hält. 🏗️",
        "outcome_bad_tpl": (
            "Bei {given} kg wäre der Pfeiler überlastet – der Beton bricht und die Decke stürzt ein."
        ),
    }


def _paint(level, rng):
    length = _pick(rng, level, (3, 4, 5), (4, 5, 6, 7), (6, 8, 9, 10))
    width = _pick(rng, level, (3, 4), (3, 4, 5, 6), (5, 7, 8))
    height = _pick(rng, level, (2.5, 3), (2.5, 3, 3.5), (2.5, 3, 3.5, 4))
    windows = _pick(rng, level, (0, 1), (1, 2), (2, 3))
    h = Fraction(str(height))
    door = Fraction(2)
    window = Fraction(3, 2)
    perimeter = 2 * (length + width)
    wall = perimeter * h
    openings = door + windows * window
    area = wall - openings
    ans = _num(area)
    why = "Beim Renovieren musst du vorher wissen, wie viel Fläche du streichst – sonst kaufst du zu wenig oder zu viel Farbe."
    window_txt = "" if windows == 0 else f" und {windows} Fenster mit je 1,5 m²"
    extra = "" if windows == 0 else f" + {windows} · 1,5 m²"
    explanation = (
        "Wandfläche: A = 2 · (l + w) · h − Öffnungen.\n"
        f"1) Umfang: U = 2 · ({length} + {width}) = {perimeter} m\n"
        f"2) Wandfläche: A = {perimeter} m · {_num(h)} m = {_num(wall)} m²\n"
        f"3) Abzüge: Tür 2 m²{extra} = {_num(openings)} m²\n"
        f"4) Streichfläche: {_num(wall)} m² − {_num(openings)} m² = {ans} m²\n"
        f"Wofür brauchst du das? {why}"
    )
    return {
        "prompt": (
            f"Mission Farbe: Ein Zimmer ist l = {length} m lang, w = {width} m breit und "
            f"h = {height} m hoch. Es hat eine Tür (2 m²){window_txt}. Wie viele Quadratmeter "
            f"Wand müssen gestrichen werden?"
        ),
        "answer": ans,
        "explanation": explanation,
        "why": why,
        "outcome_ok": f"{ans} m² Wand sind gestrichen – der Raum ist fertig und die Farbe hat genau gereicht. 🎨",
        "outcome_bad_tpl": (
            "Bei {given} m² stimmt die Fläche nicht: entweder bleibt die Wand fleckig oder du "
            "zahlst für übrig gebliebene Farbe."
        ),
    }


def _battery(level, rng):
    voltage = _pick(rng, level, (12,), (12, 24), (12, 24))
    capacity = _pick(rng, level, (40, 60, 80, 100), (60, 100, 120, 150), (100, 150, 200, 240))
    energy = voltage * capacity  # Wh
    if level <= 4:
        low, high = 15, 120
    elif level <= 7:
        low, high = 40, 250
    else:
        low, high = 80, 600
    divisors = [p for p in range(low, high + 1) if energy % p == 0]
    if not divisors:  # defensive: fall back to any clean divisor
        divisors = [p for p in (10, 20, 25, 30, 40, 50, 60, 75, 80, 100, 120, 150, 200, 240, 300, 400, 600)
                    if energy % p == 0] or [1]
    power = rng.choice(divisors)
    hours = energy // power
    ans = str(hours)
    why = "Beim Camping oder im Notstrombetrieb entscheidet die Rechnung, ob der Akku bis zum Morgen durchhält."
    explanation = (
        "Energie: E = U · Q, Laufzeit: t = E / P.\n"
        f"1) Energie: E = {voltage} V · {capacity} Ah = {energy} Wh\n"
        f"2) Laufzeit: t = {energy} Wh / {power} W = {hours} h\n"
        f"Wofür brauchst du das? {why}"
    )
    return {
        "prompt": (
            f"Mission Akku: Eine Batterie hat U = {voltage} V und Q = {capacity} Ah. Ein "
            f"Kühlschrank zieht P = {power} W. Wie viele Stunden hält die Batterie "
            f"(ohne Verluste)?"
        ),
        "answer": ans,
        "explanation": explanation,
        "why": why,
        "outcome_ok": f"Der Akku hält {ans} Stunden – das Kühlgut bleibt die ganze Nacht kalt. 🔋",
        "outcome_bad_tpl": (
            "Bei {given} Stunden ist der Akku zu früh leer – mitten in der Nacht taut das "
            "Kühlgut auf."
        ),
    }


_TEMPLATES = (
    ("rocket_dv", _rocket),
    ("braking", _braking),
    ("pv", _pv),
    ("load", _load),
    ("paint", _paint),
    ("battery", _battery),
)
TEMPLATES = tuple(name for name, _ in _TEMPLATES)
_BUILDERS = dict(_TEMPLATES)


# ---------------------------------------------------------------- public API


def generate_mission(level, seed, day=None):
    """Build one deterministic mission task for (level, seed, day)."""
    lvl = max(MIN_LEVEL, min(MAX_LEVEL, int(level)))
    day_date = _as_date(day)
    day_str = day_date.isoformat()
    arc_id, day_index = arc_for_day(day_date)
    seed_value = _seed_int(seed)
    template_id = TEMPLATES[(seed_value + day_index + ARCS.index(arc_id)) % len(TEMPLATES)]
    rng = random.Random(f"mathquest-mission|{lvl}|{seed_value}|{day_str}|{template_id}")
    built = _BUILDERS[template_id](lvl, rng)
    meta = {
        "mission": template_id,
        "arc": arc_id,
        "day_index": day_index,
        "outcome_ok": built["outcome_ok"],
        "outcome_bad_tpl": built["outcome_bad_tpl"],
    }
    return {
        "prompt": built["prompt"],
        "answer": str(built["answer"]),
        "kind": "numeric",
        "meta": meta,
        "explanation": built["explanation"],
        "topic": "applied",
        "why": built["why"],
    }


def outcome_text(meta, given_answer, correct):
    """Outcome line for a result: success text or failure text built from the input."""
    meta = meta or {}
    if correct:
        return str(meta.get("outcome_ok") or "Mission erfüllt.")
    given = "" if given_answer is None else str(given_answer)
    tpl = str(meta.get("outcome_bad_tpl") or "")
    if "{given}" in tpl:
        try:
            return tpl.format(given=given)
        except (KeyError, IndexError, ValueError):
            return tpl.replace("{given}", given)
    if not tpl:
        return f"Mit der Eingabe {given} hat es nicht gereicht."
    try:
        base = tpl.format()
    except (KeyError, IndexError, ValueError):
        base = tpl
    if given:
        return f"{base} (Eingabe: {given})"
    return base


def certificate_text(username, arc_id, day):
    """German 'Mission erfüllt' certificate text for a finished arc."""
    title = ARC_TITLES.get(arc_id, f"Mission {arc_id}")
    when = _as_date(day).strftime("%d.%m.%Y")
    return (
        f"Mission erfüllt: {title} – {username} hat am {when} alle drei Tagesmissionen "
        f"dieses Bogens abgeschlossen. 🏅"
    )


def outcome_svg(meta, given_answer, correct):
    """Deterministic SVG outcome card for a mission result (issue #18)."""
    import html as _html

    meta = meta or {}
    title = ARC_TITLES.get(meta.get("arc", ""), "Mission")
    color = "#3fae73" if correct else "#e05a5a"
    label = "Geschafft!" if correct else "Knapp daneben"
    given = _html.escape(str(given_answer or "?")[:14])
    arc_title = _html.escape(str(title))
    line = _html.escape(str(meta.get("outcome_ok" if correct else "outcome_bad_tpl", "")).format(given=str(given_answer or "?"))[:70])
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="340" height="140" viewBox="0 0 340 140" role="img">'
        '<rect width="340" height="140" rx="14" fill="#141b2b"/>'
        f'<text x="16" y="30" fill="#e8eefc" font-size="15" font-family="sans-serif">{arc_title}</text>'
        f'<rect x="16" y="44" width="308" height="16" rx="8" fill="#1c2333"/>'
        f'<rect x="16" y="44" width="{308 if correct else 110}" height="16" rx="8" fill="{color}"/>'
        f'<text x="16" y="84" fill="{color}" font-size="14" font-family="sans-serif">{label} – deine Zahl: {given}</text>'
        f'<text x="16" y="106" fill="#9bb0c9" font-size="11" font-family="sans-serif">{line}</text>'
        '</svg>'
    )
