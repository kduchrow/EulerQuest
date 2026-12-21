# MathQuest 🦉

Gamifizierter Mathe-Trainer im Duolingo-Stil — aber dezentral: jeder betreibt
seinen eigenen Server, Freunde werden als Peers hinzugefügt, der Highscore wird
geteilt. Reines Python (Stdlib) + SQLite, kein Build, keine Abhängigkeiten.

## Drei Einheiten pro Tag

1. **🧠 Aufwärmen** — 5 Kopfrechen-Aufgaben (Level 1–5, adaptiv)
2. **✏️ Gleichung** — 3 Gleichungen nach x auflösen (Level 1–5, adaptiv)
3. **🔥 Herausforderung** — 1 Aufgabe *über* deinem Level (Quadratik, lineares
   System, Prozent-/Textaufgabe, Folge). Scheitern ist ok: es gibt Punkte fürs
   Versuchen und danach eine Schritt-für-Schritt-Erklärung.

Feedback pro Einheit (`!leicht` / `!ok` / `!schwer` bzw. Buttons im Web)
verschiebt das Level der **nächsten** Einheit dieses Typs um ±1.

### Punkte & Streak

- Aufwärmen: 2 P pro richtige Aufgabe (max. 10)
- Gleichung: 8 P pro richtige Aufgabe (max. 24)
- Herausforderung: 15 P fürs Versuchen, +40 P bei richtig
- Streak: zählt, sobald Aufwärmen **und** Gleichung eines Tages fertig sind
- Maximal 74 P pro Tag bei perfekter Leistung

## Architektur

```
app/
  db.py          SQLite-Schema (users, sessions, days, lessons, tasks, peers, meta)
  auth.py        PBKDF2-Passwörter, Session-Tokens, Matrix-MXID → Account
  generators.py  Aufgaben-Generatoren + toleranter Antwort-Checker
  engine.py      Tages-Sets, Punkte, Streak, Feedback/Level, Föderation
  chat.py        Chat-Befehle (gemeinsam für Matrix-Bot und Web-UI)
  matrix_bot.py  Matrix-Client (login/sync/send) + Tages-Scheduler
  wolfram.py     optionale Wolfram|Alpha-Anreicherung
  server.py      HTTP-Server, JSON-API, statische UI
  static/index.html  Web-UI inkl. Maskottchen „Euler“ (Inline-SVG)
```

Chat und Web teilen sich `chat.handle_chat()` — derselbe Text, derselbe Flow.

## API (v1)

Alle geschützten Endpunkte: `Authorization: Bearer <token>`.

| Methode | Pfad | Zweck |
|---|---|---|
| POST | `/api/v1/register` | `{username, password}` → `{token}` |
| POST | `/api/v1/login` | `{username, password}` → `{token}` |
| GET | `/api/v1/me` | Punkte, Streak, Level, Quote |
| GET | `/api/v1/daily` | heutige 3 Einheiten inkl. offener Aufgaben |
| POST | `/api/v1/answer` | `{lesson_id, answer}` oder `{lesson_id, seq, answer}` |
| POST | `/api/v1/feedback` | `{lesson_id, feedback: easy\|ok\|hard}` |
| POST | `/api/v1/chat` | `{text}` → Chat-Antwort (Befehle wie im Bot) |
| GET | `/api/v1/leaderboard` | lokale Spieler + Freundeserver |
| GET/POST | `/api/v1/friends` | Freundeserver listen / hinzufügen |
| GET | `/api/v1/federation/export` | öffentlicher Score-Export |
| GET | `/api/v1/node` | Knoten-Identität, Features |
| GET | `/api/v1/health` | Healthcheck |
| POST | `/api/v1/bridge/tasks` | `X-Bridge-Key` → Tagesaufgaben-Text (Cron-Bridge, ohne Login) |
| POST | `/api/v1/bridge/answer` | `X-Bridge-Key` → Chat-Text gegen `chat.handle_chat`, `ignored` bei Smalltalk |
| POST | `/api/v1/admin/announce` | `X-Admin-Key` → tägliche Nachricht an alle Matrix-User |

## Chat-Befehle (Matrix oder Web)

```
!heute            heutige Einheiten
!1 <antwort>      Aufwärmen
!2 <antwort>      Gleichung
!3 <antwort>      Herausforderung
<antwort>         ohne Präfix → nächste offene Aufgabe
!leicht !ok !schwer   Feedback zur letzten Einheit
!erklärung        Rechenweg der letzten Aufgabe
!me               Statistik
!highscore        Bestenliste inkl. Freunde
!hilfe            Übersicht
```

## Dezentral / Föderation

- Jeder Knoten hat eine eigene `node_id` und eine eigene SQLite-Datei.
- Ein Peer ist nichts weiter als eine URL. Hinzufügen:
  `POST /api/v1/friends {"name": "Daniels Server", "url": "https://math.daniel.tld"}`
- Beim Leaderboard wird `/api/v1/federation/export` des Peers geholt
  (60 s Cache, Fehler werden pro Peer gespeichert und nicht fatal).
- Export enthält nur `name, points, streak, best_streak, level_sum` — keine
  Passwörter, keine Aufgabendaten.
- PoC-Grenze: Export ist unauthentifiziert (LAN/öffentlich lesbar). Für echten
  Betrieb Signatur/Shared-Secret pro Peer nachrüsten.

## Starten

```bash
python3 run.py                     # http://0.0.0.0:8488
MATHQUEST_PORT=8489 python3 run.py # zweiter Knoten zum Testen
python3 -m unittest discover -s tests
python3 scripts/e2e_federation.py  # zwei Knoten + Freundschaft + Highscore
```

Docker:

```bash
docker compose up -d --build
```

## Matrix-Bot (Nachrichten & Antworten im Chat)

`matrix_bot.py` ist ein vollwertiger Client (Client-Server-API, Long-Poll
`/sync`, stdlib-only). Er braucht einen eigenen Matrix-Account, z. B.
`@euler:matrix.awaysome.de`, und entweder `MATHQUEST_MATRIX_TOKEN` oder
`MATHQUEST_MATRIX_USER` + `MATHQUEST_MATRIX_PASSWORD`.

Ablauf:
1. Tages-Scheduler erzeugt um `notify_hour` (Default 08:00) die Einheiten und
   schickt sie als DM an alle verknüpften Matrix-User.
2. Antworten im DM werden direkt vom Server verarbeitet (`!1 42`, `42`, …).
3. Der erste Kontakt per `!start` legt automatisch einen lokalen Account an
   (MXID → `users.matrix_user`), kein Web-Login nötig.

Ohne Bot-Credentials läuft alles andere normal weiter; die tägliche Nachricht
lässt sich dann per `POST /api/v1/admin/announce` auslösen.

## Zustellung in den Chat (ohne Matrix-Bot)

MathQuest braucht **keinen** Matrix-Zugriff. Der Hermes-Cron-Job
`mathquest-daily` (täglich 08:00, `no_agent`) ruft
`POST /api/v1/bridge/tasks` mit `X-Bridge-Key` und liefert die Antwort
verbatim in den Chat. Antworten aus dem Chat gehen über
`POST /api/v1/bridge/answer` zurück; `looks_like_answer()` filtert Smalltalk
heraus (`{"ignored": true}`), damit normale Nachrichten nie als Lösung gelten.

Helper:

```bash
python3 scripts/bridge.py tasks          # Tages-Nachricht
python3 scripts/bridge.py answer "42"    # Antwort weiterleiten (IGNORED bei Smalltalk)
```

Der optionale Matrix-Bot (`app/matrix_bot.py`, `MATHQUEST_MATRIX_*`) bleibt
als Alternative erhalten, ist aber standardmäßig aus (`MATHQUEST_MATRIX_ENABLED=0`).

## Wolfram|Alpha

`WOLFRAM_APP_ID` aktiviert die Full-Results-API (`v2/query`, `format=plaintext`).
Für Challenge-Aufgaben (Quadratik, lineares System, Folgen) wird ein
Quervergleich angehängt („Wolfram|Alpha: x = 2, x = 3“); Generative
Textaufgaben werden übersprungen, weil die Short-Answer-Pods dort unzuverlässig
sind. Generiert und geprüft wird immer lokal — ohne Key läuft alles weiter.
Echte Step-by-Step-Pods sind eine Pro-Funktion der API und nicht eingebunden.

## Docker

```bash
cp .env.example .env   # Werte eintragen
docker compose up -d --build
docker compose ps      # healthcheck: GET /api/v1/health
```

Das Image ist `python:3.12-slim`, läuft als Non-Root-User `mq` (UID 1000),
Daten liegen im Volume `/data` (`MATHQUEST_DB=/data/mathquest.db`).
`env_file: .env` reicht alle Einstellungen durch; der Port ist 8488.

## Fertiges Image (GHCR) & Unraid

Jeder Push auf `main` baut das Image über GitHub Actions (`.github/workflows/docker.yml`,
erst Tests, dann Buildx) und schiebt es nach:

```
ghcr.io/kduchrow/mathquest:latest        # immer der letzte main-Stand
ghcr.io/kduchrow/mathquest:<short-sha>   # Reproduzierbar
ghcr.io/kduchrow/mathquest:v0.1.0        # Tag-Push (optional)
```

**Unraid (Template):** `unraid/mathquest.xml` im Repo. In Unraid:
Docker → Add Container → Template aus URL laden
(`https://raw.githubusercontent.com/kduchrow/MathQuest/main/unraid/mathquest.xml`),
oder die Datei nach `/boot/config/plugins/dockerMan/templates-user/my-MathQuest.xml`
kopieren und „Add Container" wählen. Wichtige Felder:

- **Repository:** `ghcr.io/kduchrow/mathquest:latest`
- **Port:** `8488` (Web-UI + API, WebUI-Button erscheint im Docker-Tab)
- **Pfad:** `/data` → `/mnt/user/appdata/mathquest`
- **Variablen:** `MATHQUEST_NODE_NAME`, `MATHQUEST_NODE_URL` (z. B. `https://math.duchrow.email`),
  `PUID=99`/`PGID=100` (Unraid appdata-Rechte; der Entrypoint chownt `/data` und dropped dann
  die Rechte), `TZ=Europe/Berlin`, optional `WOLFRAM_APP_ID`, `MATHQUEST_BRIDGE_KEY`,
  `MATHQUEST_BRIDGE_USER`, `MATHQUEST_MATRIX_ENABLED` (Default 0)

**Updates:** Im Unraid Docker-Tab „Check for Updates" (Vergleich des Digest gegen
`ghcr.io`). Für automatische Updates per „Docker Autoupdate"/CA-Plugin das gleiche Repo
mit `:latest` angeben. Ein Löschen des Containers verliert nichts, solange `/data` auf
`/mnt/user/appdata/mathquest` liegt (SQLite `mathquest.db` inkl. Konten, Punkte, Streak).

**Daten umziehen** (z. B. von einer Testinstanz): `data/mathquest.db` in den
`appdata`-Ordner kopieren, **vorher** Container stoppen, `MATHQUEST_BRIDGE_KEY`
in der Unraid-Variable auf denselben Wert wie in der bisherigen `.env` setzen –
der Hermes-Cron spricht die Bridge-API mit diesem Schlüssel an.

Für die Chat-Bridge (Hermes-Cron) ist `MATHQUEST_BASE_URL` in der lokalen
`/opt/data/mathquest/.env` setzbar, z. B. `http://<unraid-ip>:8488` – dann holt der
08:00-Job die Aufgaben von der Unraid-Instanz statt von `127.0.0.1`.

## Bekannte PoC-Grenzen

- Kein Passwort-Reset, keine E-Mail, keine Rate-Limits.
- Föderations-Export ohne Signatur.
- Feedback wirkt erst auf das nächste Tages-Set.
- Wolfram nur als Anreicherung, nicht als Aufgabenquelle.
- Docker-Image ist gebaut/konfiguriert, aber auf dem Hermes-Host nicht
  ausführbar getestet (kein Docker-Socket); der gleiche Code läuft nativ.
