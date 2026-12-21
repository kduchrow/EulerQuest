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

### Punkte & Streak (XP-Engine v1, siehe `app/xp.py`)

- **Grund-XP = `KIND_BASE × Level`**: Aufwärmen 2, Gleichung 4, Herausforderung 10 — Aufwärmen/Gleichung nur bei richtig, Herausforderung schon für den Versuch
- **Korrekt-Bonus (nur Herausforderung)**: `20 × Level`
- **Zeitbonus (nur bei richtig)**: `min(Level, Zielsekunden − gebrauchte Sekunden)`, Ziele 15 s / 40 s / 180 s; ohne gemessene Zeit kein Bonus. Die Zeit läuft ab dem Moment, in dem die Aufgabe die nächste offene ist (`tasks.served_at` → `elapsed_ms`).
- **Beispiel Level 2**: Aufwärmen 5×(4+2)=30, Gleichung 3×(8+2)=30, Herausforderung 20+40+2=62 → **122 XP/Tag** maximal
- **Streak**: zählt, sobald Aufwärmen **und** Gleichung eines Tages fertig sind
- Die Regeln stehen als reine Funktionen in `app/xp.py` (kein I/O) — damit kann jeder andere Knoten dieselbe Zahl nachrechnen (siehe „Dezentrale XP-Validierung“).

## Architektur

```
app/
  db.py          SQLite-Schema (users, sessions, days, lessons, tasks, peers, meta, api_keys, receipts, attestations)
  auth.py        PBKDF2-Passwörter, Session-Tokens, Matrix-MXID → Account, MCP-API-Keys
  xp.py          deterministische XP-Engine (Engine-Version 1)
  ledger.py      XP-Belege, Hash-Kette, Peer-Verifikation (Issue #2)
  mcp.py         MCP-Server (JSON-RPC 2.0, Tools) für KI-Agenten (Issue #1)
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
| GET/POST | `/api/v1/keys` | MCP-API-Keys listen (maskiert) / erzeugen (Key nur einmal in der Antwort) |
| POST | `/api/v1/keys/{id}/revoke` · `/rotate` | Key widerrufen / rotieren |
| POST | `/mcp` · `/api/v1/mcp` | MCP-Endpunkt (JSON-RPC 2.0), Auth per `mqk_`-Key |
| POST | `/api/v1/verify/receipt` | öffentlich: Beleg + Evidenz nachrechnen (Peer-Verifikation) |
| GET | `/api/v1/ledger` | eigene Belege (Hash-Kette, Status, Bestätigungen) |
| GET | `/api/v1/verify/attested` | öffentlich: was dieser Knoten bestätigt hat |
| POST | `/api/v1/receipts/verify` | ausstehende Belege erneut bei Peers vorlegen |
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

## MCP-Server & API-Keys (Issue #1)

MathQuest ist ab jetzt ein **MCP-Server** (Model Context Protocol, JSON-RPC 2.0, Streamable
HTTP ohne Streaming):

- **Endpunkt:** `POST https://<host>/mcp` (auch `/api/v1/mcp`)
- **Auth:** `Authorization: Bearer mqk_…` – ein **eigener API-Key pro Account** (nicht der Web-Login).
- **Keys im Account:** Web-UI → Karte „🔑 MCP & API-Keys" oder API:
  ```bash
  curl -s -H "Authorization: Bearer <session>" -H "Content-Type: application/json" \
       -d '{"label":"Hermes"}' https://<host>/api/v1/keys
  # -> {"key":"mqk_…","meta":{"prefix":"mqk_abc…","masked":"mqk_abc…"}}
  ```
  Der vollständige Key steht **nur einmal** in dieser Antwort. Gespeichert wird nur der
  SHA-256-Hash (+ Prefix für die Anzeige) – Klartext ist nicht rekonstruierbar.
  `POST /api/v1/keys/{id}/rotate` (alter Key wird sofort ungültig) und `/revoke` jederzeit möglich.
- **Scoping:** Jeder MCP-Aufruf läuft mit dem `user_id` des Keys – Tools können nur die eigenen
  Daten lesen/schreiben (getestet: Key von Account B sieht nie Account A).
- **Tools:** `get_daily`, `submit_answer`, `set_feedback`, `get_stats`, `get_leaderboard`, `help`
- **Beispiel (initialize + Tool-Call):**
  ```bash
  curl -s -X POST https://<host>/mcp -H "Authorization: Bearer mqk_…" -H "Content-Type: application/json" \
    -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"curl","version":"1"}}}'
  curl -s -X POST https://<host>/mcp -H "Authorization: Bearer mqk_…" -H "Content-Type: application/json" \
    -d '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"get_daily","arguments":{}}}'
  ```
  Antworten sind `{"jsonrpc":"2.0","id":…,"result":…}`; Tool-Ergebnisse liegen als JSON-Text in
  `result.content[0].text`, Tool-Fehler als `result.isError=true`. Notifications (ohne `id`) → 202.
- **MCP-Client (z. B. Hermes):** HTTP-Server `https://<host>/mcp` mit Header
  `Authorization: Bearer mqk_…` eintragen – kein SSE/WebSocket nötig.

## Dezentrale XP-Validierung (Issue #2)

Ziel: XP-Regeln nachvollziehbar und von fremden Servern nachrechenbar machen, ohne Blockchain.

- **Regeln = Code:** `app/xp.py` (Version 1) ist rein deterministisch (Integer, Level 1–5 geclampt,
  `elapsed_ms // 1000`, keine Zufallszahlen). Formel: Grund-XP `KIND_BASE × Level`, Challenge-Korrekt-Bonus
  `20 × Level`, Zeitbonus `min(Level, Ziel − Sekunden)` – Details in der Tabelle oben.
- **Beleg pro abgeschlossener Einheit:** `POST /api/v1/ledger`-Daten kommen automatisch: `receipts`
  speichert `scope` (Einheit), `xp`, `evidence` (jede Aufgabe mit `prompt`, `expected`, `given`,
  `correct`, `elapsed_ms`, `kind`, `meta`, `level`), `evidence_hash`, `prev_hash` und `hash` =
  `sha256(prev_hash + canonical_json(receipt, evidence))`. Die `receipts` bilden eine Hash-Kette.
- **Nachrechnen durch Peers:** Beim Abschluss einer Einheit schickt der Knoten den Beleg an alle
  eingetragenen Freundeserver: `POST {peer}/api/v1/verify/receipt`. Der Peer prüft **selbst**:
  Antwort gegen `check_answer` (Correctness-Flag), `xp.day_xp(evidence)`, `engine_version`, Hash.
  Ergebnis `{"valid":true,"expected_xp":30}` oder `{"valid":false,"errors":[…]}`, und speichert bei
  Erfolg eine Attestierung (`GET /api/v1/verify/attested`).
- **Status:** `confirmed` (genug Peers bestätigt, `MATHQUEST_MIN_CONFIRMATIONS`, Default 1),
  `pending` (noch keine Bestätigung / kein Peer), `disputed` (ein Peer lehnt ab).
  Ein `disputed`-Beleg zählt **nicht** in `confirmed_points`.
- **Highscore:** `users.points` = eigene Gutschrift; `confirmed_points` = Summe der bestätigten
  Belege. `/api/v1/me`, `/api/v1/federation/export` und `/api/v1/leaderboard` liefern beide;
  die Web-UI zeigt „Bestätigt" als eigene Kachel. `POST /api/v1/receipts/verify` versucht
  ausstehende Belege erneut (z. B. wenn ein Peer wieder online ist).
- **Grenzen (bewusst einfach):** kein BFT-Konsens; eine Mehrheit unehrlicher Peers könnte
  bestätigen; die Hash-Kette schützt gegen nachträgliche Änderungen nur, soweit Peers die
  Attestierungen aufbewahren (`attested`). Nächste Stufe wäre: Attestierungen unter Peers
  austauschen/querprüfen oder Belege in einem öffentlichen Log (GitHub-Issue/Gist) spiegeln.

## Bekannte PoC-Grenzen

- Kein Passwort-Reset, keine E-Mail, keine Rate-Limits.
- Föderations-Export ohne Signatur.
- Feedback wirkt erst auf das nächste Tages-Set.
- Wolfram nur als Anreicherung, nicht als Aufgabenquelle.
- XP-Engine v1 ändert die Punktzahlen gegenüber dem ersten PoC (Level-Faktor + Zeitbonus).
- MCP: kein SSE-Streaming, nur Request/Response; kein OAuth (nur Bearer-Keys).
- Docker-Image ist gebaut/konfiguriert, aber auf dem Hermes-Host nicht
  ausführbar getestet (kein Docker-Socket); der gleiche Code läuft nativ.
