"""Problem generators + answer checking.

Three lesson kinds:
  warmup   – mental arithmetic (Kopfrechnen), 5 tasks
  equation – solve for x, 3 tasks
  challenge – above level, 1 task, always explained
"""
import math
import random
import re
from fractions import Fraction

LEVELS = (1, 2, 3, 4, 5)

# ---------------------------------------------------------------- helpers


def _sign_term(b, first=False):
    if first:
        return ("-" if b < 0 else "") + str(abs(b))
    if b == 0:
        return ""
    return (f" + {b}" if b > 0 else f" - {abs(b)}")


def _frac_str(value):
    value = Fraction(value)
    if value.denominator == 1:
        return str(value.numerator)
    return f"{value.numerator}/{value.denominator}"


def _dec(value):
    """Nice decimal string for quarters/halves, else fraction."""
    value = Fraction(value)
    if value.denominator in (1, 2, 4, 5, 10, 20, 25, 50, 100):
        d = value.numerator / value.denominator
        s = f"{d:.2f}".rstrip("0").rstrip(".")
        return s.replace(".", ",")
    return _frac_str(value)


def parse_numbers(text):
    """Extract numbers (int, decimal, fraction) from a user answer."""
    if text is None:
        return []
    t = str(text).replace("−", "-").replace("–", "-").replace("—", "-")
    out = []
    for m in re.finditer(r"-?\d+(?:[.,]\d+)?(?:\s*/\s*\d+)?", t):
        tok = m.group(0).replace(" ", "").replace(",", ".")
        try:
            if "/" in tok:
                a, b = tok.split("/")
                if Fraction(b) == 0:
                    continue
                out.append(Fraction(a) / Fraction(b))
            else:
                out.append(Fraction(tok))
        except (ValueError, ZeroDivisionError):
            continue
    return out


def check_answer(task, given):
    """Return (correct, normalized_user_answer)."""
    kind = task["kind"]
    expected = task["answer"]
    nums = parse_numbers(given)
    if not nums:
        return False, ""

    if kind in ("int", "rational", "numeric"):
        exp = parse_numbers(expected)[0]
        ok = nums[0] == exp
        return ok, _frac_str(nums[0])

    if kind == "quadratic":
        # drop subscript labels like x1= / x_2= before parsing numbers
        cleaned = re.sub(r"[a-zA-Z]+_?\d+\s*=", "", str(given)).replace(",", " ").replace(";", " ")
        exp = sorted(parse_numbers(expected), reverse=True)
        got = sorted(set(parse_numbers(cleaned)), reverse=True)
        if len(got) == 1 and len(exp) == 2:
            return False, _frac_str(got[0])
        return got == exp, ", ".join(_frac_str(n) for n in got)

    if kind == "system":
        meta = task.get("meta") or {}
        labels = {m.group(1): m.group(2) for m in re.finditer(r"([xy])\s*=\s*(-?\d+(?:[.,]\d+)?)", str(given))}
        if labels:
            got = {k: Fraction(v.replace(",", ".")) for k, v in labels.items()}
            ok = got.get("x") == Fraction(meta.get("x")) and got.get("y") == Fraction(meta.get("y"))
            return ok, ", ".join(f"{k}={_frac_str(v)}" for k, v in sorted(got.items()))
        if len(nums) >= 2:
            ok = nums[0] == Fraction(meta.get("x")) and nums[1] == Fraction(meta.get("y"))
            return ok, f"x={_frac_str(nums[0])}, y={_frac_str(nums[1])}"
        return False, ""
    return False, ""


# ---------------------------------------------------------------- warmup


def _warm_one(level, rng):
    if level <= 1:
        op = rng.choice(["+", "-", "×"])
        if op == "+":
            a, b = rng.randint(2, 9), rng.randint(2, 9)
            return _int_task(f"{a} + {b}", a + b, rng)
        if op == "-":
            a = rng.randint(6, 18)
            b = rng.randint(2, a - 1)
            return _int_task(f"{a} - {b}", a - b, rng)
        a, b = rng.randint(2, 9), rng.randint(2, 9)
        return _int_task(f"{a} × {b}", a * b, rng)
    if level == 2:
        op = rng.choice(["+", "-", "×", "÷"])
        if op == "+":
            a, b = rng.randint(12, 49), rng.randint(12, 49)
            return _int_task(f"{a} + {b}", a + b, rng)
        if op == "-":
            a = rng.randint(30, 89)
            b = rng.randint(12, a - 1)
            return _int_task(f"{a} - {b}", a - b, rng)
        if op == "×":
            a, b = rng.randint(2, 9), rng.randint(11, 39)
            return _int_task(f"{a} × {b}", a * b, rng)
        b = rng.randint(2, 9)
        q = rng.randint(3, 12)
        return _int_task(f"{b * q} ÷ {b}", q, rng)
    if level == 3:
        op = rng.choice(["+", "-", "×", "²"])
        if op == "+":
            a, b = rng.randint(120, 480), rng.randint(120, 480)
            return _int_task(f"{a} + {b}", a + b, rng)
        if op == "-":
            a = rng.randint(200, 900)
            b = rng.randint(110, a - 1)
            return _int_task(f"{a} - {b}", a - b, rng)
        if op == "×":
            a, b = rng.randint(12, 49), rng.randint(3, 9)
            return _int_task(f"{a} × {b}", a * b, rng)
        a = rng.randint(11, 20)
        return _int_task(f"{a}²", a * a, rng)
    if level == 4:
        op = rng.choice(["×", "%", "÷", "+"])
        if op == "×":
            a, b = rng.choice([12, 15, 16, 24, 25, 35]), rng.randint(11, 29)
            return _int_task(f"{a} × {b}", a * b, rng)
        if op == "%":
            p = rng.choice([10, 20, 25, 50, 15])
            base = rng.choice([120, 160, 200, 240, 300, 400, 800])
            val = Fraction(base * p, 100)
            return _rational_task(f"{p} % von {base}", val, rng)
        if op == "÷":
            b = rng.randint(3, 9)
            q = rng.randint(11, 99)
            return _int_task(f"{b * q} ÷ {b}", q, rng)
        a, b = rng.randint(180, 880), rng.randint(90, 499)
        return _int_task(f"{a} + {b}", a + b, rng)
    # level 5
    op = rng.choice(["×", "gemischt", "%", "²"])
    if op == "×":
        a, b = rng.randint(101, 299), rng.choice([12, 14, 15, 16, 21, 24, 25])
        return _int_task(f"{a} × {b}", a * b, rng)
    if op == "gemischt":
        a, b, c = rng.randint(6, 19), rng.randint(3, 9), rng.randint(2, 9)
        return _int_task(f"({a} + {b}) × {c}", (a + b) * c, rng)
    if op == "%":
        p = rng.choice([15, 30, 35, 45])
        base = rng.choice([240, 320, 360, 480, 640, 720])
        val = Fraction(base * p, 100)
        return _rational_task(f"{p} % von {base}", val, rng)
    a = rng.randint(21, 35)
    b = rng.randint(4, 19)
    return _int_task(f"{a}² - {b}", a * a - b, rng)


def _int_task(prompt, answer, rng):
    return {"prompt": prompt, "answer": str(answer), "kind": "int", "meta": {}, "explanation": ""}


def _rational_task(prompt, answer, rng):
    return {
        "prompt": prompt,
        "answer": _frac_str(answer),
        "kind": "rational",
        "meta": {},
        "explanation": "",
    }


def gen_warmup(level, rng, n=5):
    tasks, seen = [], set()
    guard = 0
    while len(tasks) < n and guard < 200:
        guard += 1
        t = _warm_one(level, rng)
        if t["prompt"] in seen:
            continue
        seen.add(t["prompt"])
        tasks.append(t)
    return tasks


# ---------------------------------------------------------------- equation


def _eq_one(level, rng):
    if level <= 1:
        b = rng.randint(2, 20)
        x = rng.randint(2, 20)
        return _eq_task(f"x + {b} = {x + b}", x, f"Beide Seiten minus {b}: x = {x + b} - {b} = {x}.")
    if level == 2:
        a = rng.randint(2, 9)
        x = rng.randint(2, 12)
        return _eq_task(f"{a}x = {a * x}", x, f"Beide Seiten durch {a} teilen: x = {a * x} ÷ {a} = {x}.")
    if level == 3:
        a = rng.randint(2, 9)
        x = rng.randint(-9, 15)
        b = rng.randint(2, 25)
        c = a * x + b
        return _eq_task(
            f"{a}x + {b} = {c}",
            x,
            f"1) -{b} auf beiden Seiten: {a}x = {c - b}\n2) ÷ {a}: x = {_frac_str(Fraction(c - b, a))}",
        )
    if level == 4:
        a = rng.randint(4, 9)
        c = rng.randint(1, a - 1)
        x = rng.randint(-8, 14)
        b = rng.randint(1, 20)
        d = (a - c) * x + b
        return _eq_task(
            f"{_lin(a, b)} = {_lin(c, d)}",
            x,
            f"1) x-Terme nach links, Zahlen nach rechts: {a - c}x = {d - b}\n"
            f"2) ÷ {a - c}: x = {_frac_str(Fraction(d - b, a - c))}\n"
            f"Probe: x = {x} einsetzen stimmt auf beiden Seiten.",
        )
    # level 5: three shapes
    shape = rng.choice(["paren", "fraction", "both"])
    if shape == "paren":
        a = rng.randint(2, 9)
        x = rng.randint(-9, 12)
        b = rng.randint(1, 12)
        c = a * (x + b)
        return _eq_task(
            f"{a}(x + {b}) = {c}",
            x,
            f"1) Klammer auflösen oder direkt ÷ {a}: x + {b} = {c} ÷ {a} = {c // a}\n"
            f"2) -{b}: x = {c // a - b}",
        )
    if shape == "fraction":
        a = rng.choice([2, 3, 4, 5])
        k = rng.randint(-6, 12)
        x = a * k
        b = rng.randint(1, 15)
        c = k + b
        return _eq_task(
            f"x/{a} + {b} = {c}",
            x,
            f"1) -{b}: x/{a} = {c - b}\n2) × {a}: x = {x}",
        )
    a, c = rng.randint(5, 9), rng.randint(1, 3)
    x = rng.randint(-6, 10)
    b = rng.randint(1, 15)
    d = (a - c) * x + b
    return _eq_task(
        f"{_lin(a, b)} = {_lin(c, d)}",
        x,
        f"1) {a}x - {c}x = {d} - {b}  →  {a - c}x = {d - b}\n"
        f"2) ÷ {a - c}: x = {_frac_str(Fraction(d - b, a - c))}",
    )


def _lin(a, b):
    s = "x" if a == 1 else ("-x" if a == -1 else f"{a}x")
    if b > 0:
        s += f" + {b}"
    elif b < 0:
        s += f" - {abs(b)}"
    return s


def _eq_task(prompt, x, explanation):
    return {
        "prompt": prompt,
        "answer": _frac_str(Fraction(x)),
        "kind": "rational",
        "meta": {},
        "explanation": explanation,
    }


def gen_equation(level, rng, n=3):
    tasks, seen = [], set()
    guard = 0
    while len(tasks) < n and guard < 200:
        guard += 1
        t = _eq_one(level, rng)
        if t["prompt"] in seen:
            continue
        seen.add(t["prompt"])
        tasks.append(t)
    return tasks


# ---------------------------------------------------------------- challenge


def _challenge_quadratic(rng):
    r1 = rng.randint(-6, 8)
    r2 = rng.randint(r1 + 1, 10)
    b = -(r1 + r2)
    c = r1 * r2
    prompt = f"x²{_sign_term(b)}x{_sign_term(c)} = 0"
    expl = (
        f"Das ist eine quadratische Gleichung. Gesucht sind beide Lösungen.\n"
        f"1) Wir suchen zwei Zahlen, die {c} ergeben und zusammen {r1 + r2} sind (Satz von Vieta).\n"
        f"2) Das sind {r1} und {r2}.\n"
        f"3) Faktorisiert: (x - ({r1}))(x - ({r2})) = 0  →  x = {r1} oder x = {r2}.\n"
        f"Probe: {r1}²{_sign_term(b)}·{r1}{_sign_term(c)} = 0."
    )
    return {
        "prompt": prompt,
        "answer": f"{r1}, {r2}",
        "kind": "quadratic",
        "meta": {},
        "explanation": expl,
    }


def _challenge_system(rng):
    x = rng.randint(1, 9)
    y = rng.randint(1, 9)
    a1, b1 = rng.randint(1, 5), rng.randint(1, 5)
    a2, b2 = rng.randint(1, 5), -rng.randint(1, 5)
    if a1 * b2 - a2 * b1 == 0:
        a2 += 1
    c1 = a1 * x + b1 * y
    c2 = a2 * x + b2 * y
    prompt = f"{_lin(a1, 0)} {('+' if b1 > 0 else '-')} {abs(b1)}y = {c1}\n{_lin(a2, 0)} {('+' if b2 > 0 else '-')} {abs(b2)}y = {c2}"
    expl = (
        "Lineares Gleichungssystem mit zwei Unbekannten.\n"
        f"1) Eine Gleichung nach y umstellen, z. B. aus der ersten: y = ({c1} - {a1}x)/{b1}\n"
        f"2) In die zweite einsetzen und nach x auflösen → x = {x}.\n"
        f"3) Zurück einsetzen → y = {y}.\n"
        f"Probe: {a1}·{x} + {b1}·{y} = {c1} ✓ und {a2}·{x} {('+' if b2 > 0 else '-')} {abs(b2)}·{y} = {c2} ✓"
    )
    return {
        "prompt": prompt + "\n\nGesucht: x und y",
        "answer": f"x={x}, y={y}",
        "kind": "system",
        "meta": {"x": x, "y": y},
        "explanation": expl,
    }


def _challenge_word(rng):
    family = rng.choice(["rabatt", "prozent", "proportional", "geschwindigkeit"])
    if family == "rabatt":
        p = rng.choice([10, 20, 25, 30, 40])
        base = rng.choice([200, 300, 400, 500, 600, 800])
        final = Fraction(base * (100 - p), 100)
        prompt = f"Ein Fahrrad kostet nach {p} % Rabatt noch {_dec(final)} €. Wie viel Euro kostete es vor dem Rabatt?"
        expl = (
            f"Nach Rabatt sind noch {100 - p} % des Preises übrig.\n"
            f"1) {100 - p} % ≙ {_dec(final)} €\n"
            f"2) 1 % ≙ {_dec(final / (100 - p))} €\n"
            f"3) 100 % ≙ {_dec(final / (100 - p) * 100)} €\n"
            f"Also kostete es vorher {base} €."
        )
        return {
            "prompt": prompt,
            "answer": str(base),
            "kind": "numeric",
            "meta": {},
            "explanation": expl,
        }
    if family == "prozent":
        base = rng.choice([1200, 1500, 1800, 2000, 2400, 2600])
        p = rng.choice([4, 5, 6, 7, 8, 12])
        val = Fraction(base * (100 + p), 100)
        prompt = f"Ein Gehalt von {base} € steigt um {p} %. Wie hoch ist es danach (in €)?"
        expl = (
            f"1) {p} % von {base} = {_dec(Fraction(base * p, 100))}\n"
            f"2) {base} + {_dec(Fraction(base * p, 100))} = {_dec(val)} €.\n"
            f"Alternativ direkt: {base} · {_dec(Fraction(100 + p, 100))} = {_dec(val)}."
        )
        return {
            "prompt": prompt,
            "answer": _dec(val),
            "kind": "numeric",
            "meta": {},
            "explanation": expl,
        }
    if family == "proportional":
        kg = rng.randint(2, 5)
        price = rng.randint(3, 9) * kg
        kg2 = rng.randint(kg + 1, 9)
        val = Fraction(price * kg2, kg)
        prompt = f"{kg} kg Äpfel kosten {price} €. Wie viel Euro kosten {kg2} kg?"
        expl = (
            f"1) 1 kg kostet {price} ÷ {kg} = {_dec(Fraction(price, kg))} €\n"
            f"2) {kg2} kg kosten {_dec(val)} €."
        )
        return {
            "prompt": prompt,
            "answer": _dec(val),
            "kind": "numeric",
            "meta": {},
            "explanation": expl,
        }
    v = rng.choice([60, 80, 90, 100, 120])
    t = rng.choice([1.5, 2, 2.5, 3])
    dist = Fraction(v) * Fraction(str(t))
    prompt = f"Ein Auto fährt {v} km/h. Wie viele Minuten braucht es für {_dec(dist)} km?"
    minutes = Fraction(str(t)) * 60
    expl = (
        f"1) Weg = {_dec(dist)} km, Tempo = {v} km/h → t = {_dec(dist)} ÷ {v} = {_dec(Fraction(str(t)))} h\n"
        f"2) In Minuten: {_dec(Fraction(str(t)))} × 60 = {_dec(minutes)} min."
    )
    return {
        "prompt": prompt,
        "answer": _dec(minutes),
        "kind": "numeric",
        "meta": {},
        "explanation": expl,
    }


def _challenge_sequence(rng):
    if rng.random() < 0.5:
        start = rng.randint(2, 9)
        diff = rng.randint(2, 9)
        seq = [start + i * diff for i in range(5)]
        ans = start + 5 * diff
        expl = (
            f"Die Differenz zwischen zwei Gliedern ist konstant: {diff}.\n"
            f"Also: {seq[-1]} + {diff} = {ans}."
        )
    else:
        start = rng.choice([2, 3, 4])
        ratio = rng.choice([2, 3])
        seq = [start * ratio ** i for i in range(4)]
        ans = start * ratio ** 4
        expl = (
            f"Jedes Glied ist das {ratio}-fache des vorherigen.\n"
            f"Also: {seq[-1]} × {ratio} = {ans}."
        )
    prompt = "Setze die Folge fort: " + ", ".join(str(s) for s in seq) + ", ?"
    return {"prompt": prompt, "answer": str(ans), "kind": "numeric", "meta": {}, "explanation": expl}


def gen_challenge(level, rng):
    families = {
        1: [_challenge_sequence, _challenge_word, _challenge_quadratic],
        2: [_challenge_word, _challenge_quadratic, _challenge_system],
        3: [_challenge_quadratic, _challenge_system, _challenge_word],
        4: [_challenge_system, _challenge_quadratic, _challenge_word],
        5: [_challenge_system, _challenge_quadratic, _challenge_word],
    }
    pool = families.get(int(level), families[2])
    return [rng.choice(pool)(rng)]


# ---------------------------------------------------------------- dispatcher


def generate_lesson(kind, level, seed):
    rng = random.Random(seed)
    level = max(1, min(5, int(level)))
    if kind == "warmup":
        return gen_warmup(level, rng, 5)
    if kind == "equation":
        return gen_equation(level, rng, 3)
    if kind == "challenge":
        return gen_challenge(level, rng)
    raise ValueError(f"unbekannter Lesson-Typ: {kind}")
