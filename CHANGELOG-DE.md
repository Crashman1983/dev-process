# Changelog — dev-process

Was sich je Release geändert hat, warum und wozu es führt — neueste Version oben.
Jeder Eintrag hat dieselben Teile: **Warum** (das beobachtete Problem), **Was sich
ändert** (aus Sicht eines Projekts, das die Vorlage nutzt), **Wirkung**, **Update**
(Schritte für bestehende Projekte) und **Details** (der Plan mit den technischen
Einzelheiten, die Issues); ein kleines Fix-Release kann die Wirkung weglassen, und
ein Eintrag ohne Plan oder Issue hat keine Details-Zeile. In wenigen Sätzen je Version: [NEWS-DE.md](NEWS-DE.md).
English version: [CHANGELOG.md](CHANGELOG.md). Die Releases vor v2.28.2:
[docs/changelog-archive-DE.md](docs/changelog-archive-DE.md).

## v2.110.0 — Schnellerer CI-Testunterbau, geteilter Render-/Git-Cache & Spec-Kit-Lint-Bereinigung · 2026-11-30

**Warum.** Der Linux-CI-Testlauf des Template-Repos war durch mehrfache Copier-Renders pro Worker, tausende komplette 164-Datei-`git init`/`add`/`commit`-Zyklen, eine 96-fache kartesische TOCTOU-Matrix und Subprozess-Schleifen auf ~20–24 Minuten angewachsen; gleichzeitig sparte `test_rendered_lint.py` die aktiven Module `speckit` und `sbom` aus und übersah sechs `F541`-Lint-Fehler in `check_speckit.py`, und `test_stale_review.py` stellte einen gepatchten `subprocess.run` nicht wieder her.

**Was sich ändert.**
- [recommended] **Spec-Kit-Lint-Fix (`scripts/process/check_speckit.py`):** Entfernt sechs überflüssige `f`-String-Präfixe (`F541`), die durch die Abdeckung aller aktiven Module (`speckit`, `sbom`) in `test_rendered_lint.py` sichtbar wurden.
- [optional] **Schlankerer, schnellerer Test-Unterbau & CI (`.github/workflows/ci.yml`, `tests/conftest.py`, `tests/_helpers.py`, `pyproject.toml`):** Nutzt `-n auto --dist worksteal`, teilt einen worker-übergreifenden, normalisierten Copier-Render-Cache (`render_ro`, `render_git` und `.git`-Grafting via `init_repo()`), ersetzt 55 `py_compile`-Subprozesse durch In-Process-`compile()`, setzt reine Modul-Fixtures (`ev_mod`, `_train_mod`, `_dispatch_mod`, gecachtes `_mod`/`_train`) auf Modul-Scope, reduziert die kartesische 96×-TOCTOU-Matrix in `test_attest_evidence.py` auf 30 orthogonale Fälle mit gecachten Paar-Seeds, prüft fehlerhafte Inventar-Configs in-process, schließt das `subprocess.run`-Patch-Leak in `test_stale_review.py`, pinnt die `ruff`-Regelauswahl (`E4, E7, E9, F`) in `pyproject.toml` und führt `test_dor_dod.py` + `test_spine.py` in `test_core_docs.py` zusammen.

**Wirkung.**
- Drastisch kürzere CI-Laufzeiten bei voller Invarianten-Abdeckung und lückenloser Lint-Prüfung aller aktiven Module.

**Update.**
- Reines Update (`migration: false`).

## v2.109.0 — Komponenten-UI-Hygiene, `track_refs`, Consumer-Blast-Radius & Tier-2-Light-Abgleich · 2026-11-29

**Warum.** Teams mit komponentenbasierten Frontends (Single-Owner-UI-Primitives und Design-Tokens, z. B. React + Playwright) mussten Design-Referenzen per `--ref` bei jedem UI-Track-Start wiederholen, hatten keine schlanken Opt-in-Diff-Prüfungen für rohe Farbwerte, Raw-HTML-Sinks, unregistrierte Shared-Komponenten oder den Consumer-Blast-Radius (insbesondere auf Tier-1-`/quick`-Branches) und stießen auf zwei Prozess-Reibungen: `dispatch.py chain` blockierte bei Tier-2-Light-Plänen mit `skipped plan-review` dauerhaft (während `risk-tiers.md` `work=<id>:` statt `work=<id>-plan:` nannte), und Tier 0 überlappte bei kleinen Einzelfunktions-Änderungen mit Tier 1.

**Was sich ändert.**
- [optional] **Opt-in-UI-Hygiene & Consumer-Blast-Radius (`scripts/process/check_ui.py`, `scripts/process/make_review_bundle.py`, `scripts/process/check_review.py`):** Mit `docs/process/ui-hygiene.local.json` (in `check_review.GATE_FILES` geschützt; ohne Datei keinerlei Ausgabe) prüft `check_ui.py` auch Tier-1-Branches ohne Plan deterministisch gegen den Integrations-Branch als nicht abschwächbaren Floor (`color_includes_ui`, `color_token_owners`, `token_allowlist`, `component_catalog`, Symlink-/Loop-Eindämmung, Single-Owner `process_git.fork_point`, Hunk-aware Diff-Parser mit `--literal-pathspecs`/`--no-renames`/`--src-prefix=a/ --dst-prefix=b/`, quote-aware Kommentar-Filter): meldet neue rohe Hex-/`rgb()`-/`hsl()`-Literale außerhalb von `token_owners`/`token_allowlist`, blockiert Raw-HTML-Sinks (`dangerouslySetInnerHTML`, `.innerHTML`, `.outerHTML`, `.insertAdjacentHTML(`, `v-html`, `{@html`) ohne gebundenen Tier-2+-Plan, verlangt Katalog-Einträge in `component_catalog` für neue oder verschobene Komponenten unter `component_dirs` und erzwingt optional Tier-2+-Pläne für Änderungen an Shared-Primitives/Tokens (`require_plan_for_shared`). `make_review_bundle.py` zeigt neue Shared-Komponenten, statische Consumer-Import-Zahlen (direkte, Side-Effect-CSS-, `require()`-, `@import`- und benannte/Type-Barrel-Imports) sowie Hygiene-Findings im UI-Nachweis-Abschnitt (unter Erhalt des DoD-D8-Screenshot-Hinweises). `testing.md` ergänzt ein direkt kopierbares React+Playwright-Starter-Setup und den Hinweis auf `gate_modes.py restore ui-check`.
- [optional] **Track-gebundene Standard-Referenzen (`track_refs` in `model-policy*.json` / `model-policy*.local.json`, `scripts/process/dispatch.py`):** Optionales Mapping `"track_refs": {"<track>": ["<repo-relativer-Pfad>", ...]}` wird in `load_policy()` fail-closed validiert (getrimmte Keys, strikte Liste, `_validate_refs` + Symlink-Loop-Schutz) und bei Nicht-Review-Starts automatisch vor CLI-`--ref` gemergt und dedupliziert (inkl. über History, `wip_check` oder `tower.issue_facts` geerbter Tracks; limitiert auf `MAX_REFS = 10` und strikt niemals in `review` injiziert).
- [recommended] **Tier-2-Light-`skipped plan-review`-Fix & Tier-0/1-Schärfung (`scripts/process/dispatch.py`, `risk-tiers.md`, `tower.md`, `plan.md`):** Vereinheitlicht die Tier-2-Light-Notation auf `skipped plan-review work=<id>-plan: tier-2-light, 1 parcel, <=200 LOC, no risk triggers` in `risk-tiers.md`, `tower.md`, `plan.md` und Tier-2-Warm-Build-Prompts und erkennt sie in `dispatch.py:_plan_states()` strikt nur für Tier-2-Pläne aus dem lesbaren Plantext selbst — niemals für Tier 3+, niemals aus historischen Journal-Shards, niemals bei `REPLAN … rebuild`, Gate-Code (in Plan-Prosa oder Git-Diff) oder einem stehenden `-plan`-Block (kanonisch normalisiert über `71-plan` / `#71-plan` / `owner/repo#71-plan`, `-z`-Journal-Shards und nur validierte Passes). Schärft in `risk-tiers.md` die Abgrenzung Tier 0 vs. Tier 1 (jede beobachtbare Verhaltensänderung gehört zu Tier 1 mit Quick-Flow + Test), bei unveränderter Tier-2/3-Tabelle, den vier Tier-Fragen und der Intact-Guard-Ausnahme.

**Wirkung.**
- Komponentenbasierte Frontend-Teams halten Design-Tokens und Single-Owner-Primitives auch auf schnellen Tier-1-Branches sauber, geben Workern pro Track automatisch die richtigen Design-Referenzen mit, liefern Reviewern sofort den Consumer-Blast-Radius und bringen Tier-2-Light-Parzellen ohne Deadlock durch `dispatch.py chain`.

**Geänderte Abschnitte.**
- `risk-tiers.md` (Risk Tiers; Parceling, UI changes and Tier-2-Light)
- `testing.md` (Areas — gates by what a change contains)
- `tower.md` (Dispatch and the model policy)

**Update.**
- Reines Update (`migration: false`).
- Optional für Frontend-Projekte: `docs/process/ui-hygiene.local.json` und `"track_refs"` in `docs/process/model-policy.local.json` anlegen (React+Playwright-Starter in `docs/process/testing.md`) und den blockierenden Modus mit `uv run scripts/process/gate_modes.py restore ui-check --reason "ui hygiene baseline clean"` scharfschalten.

Details: [Plan](docs/analysis/2026-11-29-v2.109.md)

## v2.108.0 — Minimalistisches LAN-Frontend (`tower_ui.py`) und race-sichere Queue-Operationen · 2026-11-29

**Warum.** Im Betrieb mit parallelen Workern und dem Zero-LLM-Autopilot fehlte eine ruhige, abhängigkeitsfreie Web-Ansicht für andere Geräte im eigenen LAN, die laufende Items, Plan-Fortschritt, Queue, rote Gates und Overlaps zeigt sowie rudimentäre sichere Eingriffe erlaubt, ohne Logik aus `dispatch.py` oder `tower.py` zu duplizieren.

**Was sich ändert.**
- [optional] **Minimalistische Single-Repo-LAN-Ansicht (`scripts/process/tower_ui.py`):** stdlib-only `ThreadingHTTPServer` mit einer ruhigen Offline-Seite (reines Inline-HTML/CSS/JS, kein CDN, Hell/Dunkel per `prefers-color-scheme`, reines DOM-`textContent` mit strikter CSP, 5-Sekunden-Polling nur bei sichtbarem Tab unter Erhalt aktiver Eingaben und Scroll-Positionen). Zeigt aktive Worktrees/Sessions (mit inline ausklappbaren Plan- + Spec-Kit-`tasks.md`-Checklisten, On-Demand-`/api/log`-Tail sowie `say`, Codex-`handoff` und `stop` ohne `--force`), `queue.json` (`↑` / `↓` / `✕`), rote Gates und Overlaps. Bindet standardmäßig `127.0.0.1:8765`; explizites `--host` schaltet LAN-Zugriff frei mit `Host`-Allowlist (DNS-Rebinding-Schutz), `Origin` + `Sec-Fetch-Site: same-origin`-CSRF-Prüfung, Pro-Client-Auth-Throttling, fail-closed Bearer-Token (`$TOWER_UI_TOKEN` oder beim Start generiert) für Schreibaktionen und Nicht-Loopback-`/api/log` (plus `--read-only`, `--auth-all`, `--allowed-host`), Redaktion von Live-Terminal-Snippets auf unauthentifiziertem LAN-`/api/state`, entfernten lokalen Dateipfaden, Prozessgruppen-Cleanup bei Timeouts und Entfernen von `TOWER_UI_TOKEN` aus gestarteten `dispatch.py`-Kindprozessen.
- [recommended] **Race-sichere Queue-Operationen & gehärtetes Locking (`scripts/process/dispatch.py`, `scripts/process/tower.py`):** ergänzt `dispatch.py queue move` (`--to` oder `--delta`), `dispatch.py queue drop` (1-basierter `--index` oder kanonischer Schlüssel `--issue` + `--phase` + `--plan-review`/`--warm`/`--fix`, fail-closed bei Mehrdeutigkeit oder ungültigen Grenzen), `dispatch.py queue list --json` und seiteneffektfreies `queue_load(read_only=True)` (legt keine Verzeichnisse an und benennt defekte `queue.json` beim Lesen nicht um). Härtet `_FileLock` plattformübergreifend (POSIX `fcntl` + Windows `msvcrt.LK_NBLCK`-Retry + `BaseException`-Cleanup), `_QueueLock`-Rollback bei Migration sowie Worktree-Symlink-Eindämmung und 256-KiB-Dateigrößenlimit in `tower.plans()` und `tower.questions()`.

**Wirkung.**
- Teams erhalten eine sofort einsatzbereite, ruhige LAN-Statusansicht mit sicheren Basis-Eingriffen ohne zusätzliche Abhängigkeiten — alle Prozess-Invarianten, Locks und Vertrauensgrenzen bleiben strikt in `dispatch.py` und `tower.py`.

**Geänderte Abschnitte.**
- `tower.md` (Dispatch and the model policy; Minimal LAN view (`tower_ui.py`))

**Update.**
- Reines Update (`migration: false`).
- Optional: lokal mit `uv run scripts/process/tower_ui.py` starten oder in einem vertrauenswürdigen privaten LAN bzw. über SSH-/WireGuard-Tunnel mit `uv run scripts/process/tower_ui.py --host 0.0.0.0` (stdlib-HTTP hat kein TLS).

Details: [Plan](docs/analysis/2026-11-29-v2.108.md)

## v2.107.0 — Partner-Steward-Profil, Zero-LLM-Autopilot und schlanke Worker-Übergänge · 2026-11-29

**Warum.** Im Mehr-Agenten-Betrieb zeigte sich, dass ein rein stummer „Fluglotsen“-Steward in beide Richtungen bremst:
- rein mechanische Routine-Übergänge (`planned → execute`, `pushed → review`, fertige Codex-Review-Handoffs, Queue-Nachrücken und Host-Aufräumen) weckten immer wieder das Steward-LLM und stockten, sobald der Owner mit dem Steward Ideen entwickelte oder Frontend-Drafts besprach;
- kleine Parzellen (Tier 1 und Tier-2-Light) zahlten zwischen `plan` und `execute` unnötig einen Kaltstart samt Modellwechsel, während Fix-Runden nach einem Review-Block wieder auf ein kleineres Modell zurückfielen (was Runde-2/3-Folgefehler begünstigte) und `chain`/`start` ein neues Plan-Review nach `REPLAN … rebuild` noch nicht automatisch erzwangen.

**Was sich ändert.**
- [recommended] **Partner-Steward-Profil:** `steward.md` und `tower.md` richten den Steward als interaktiven Produkt- und Engineering-Partner aus (Ideenentwicklung, Brainstorming, Parzellenschnitt, Brief-Übergabe und wegwerfbare Frontend-Drafts über kurze Research-/Draft-Subagents), bei strikt erhaltener Grenze (niemals Produktcode implementieren, reviewen oder attestieren). Der Steward-Watch ergänzt `failed` und beschränkt sich bei aktivem `dispatch.py autopilot` auf Ausnahme-/Entscheidungs-Events (`blocked,failed,stale,prompt,review-pass`).
- [recommended] **Zero-LLM-Autopilot & Host-only-Tidy:** `dispatch.py autopilot [--dry-run] [--tidy] [--tidy-hours N] [--purge-caches]` läuft unter nicht-blockierendem `_ChainLock` (Exit 75 bei Konkurrenz): übernimmt fertige lokale Codex-Review-Handoffs (mit begrenztem einmaligem Push-Retry, Fehler-Markern, `SystemExit`-Isolation und `PROCESS_PHASE`-Wiederherstellung), führt `chain` + `drain` mit frischem Remote-Head-Cache aus und erledigt optional intervallgesteuert reine Host-Hygiene über `tidy.collect_host_items()` + `tidy.apply_host()` (bereinigte Git-Umgebung ohne Hook-`LOCAL_ENV_VARS`, fail-closed Prüfung ungetrackter `.bundle.md`, exklusiver nicht-blockierender `train.lock`-Schutz beim `train/*`-Pruning; fasst getrackte Arbeitsbaum-Dateien oder den Git-Index niemals an).
- [recommended] **Schlanke Worker-Übergänge & `REPLAN … rebuild`-Schutz:** `PHASES` bleibt unverändert `("brainstorm", "plan", "execute", "review")` (`merge_route.KNOWN_PHASES` und bestehende `model-policy*.local.json` bleiben voll kompatibel). Optionale Policy-Zellen `fix` und `build` fallen auf `execute` zurück (`--class` gewinnt weiterhin vor dem Tier); Post-Block-Execute-Runden ab Tier 2 wählen automatisch die `fix`-Zelle (über kanonisches `has_review_block()` oder explizites `--fix`, nie bei `/quick`). Tier-1/2-Parzellen können mit `--phase build` / `--warm` warm kombiniert planen und umsetzen (fail-closed auf explizites Tier 1–2; blockiert Tier-3-Pläne, `brainstorm`-Abkürzungen und ungeklärte `REPLAN … rebuild`). `--brief` und wiederholbares `--ref` übergeben Steward-Entscheidungen und committete Repo-Referenzen sauber an Nicht-Review-Worker (Single-Pass-`build_argv`, Symlink-Eindämmung). `REPLAN … rebuild` entwertet ältere Plan-Passes und blockiert `execute`, `build`, `review` und `chain`-Code-Review-Queuing, bis ein neues Plan-Review die Rebuild-Zeilen abdeckt (bleibt nach `- [x]`-Task-Abhaken offen).

**Wirkung.**
- Der Steward bleibt für Brainstorming, UI-Drafts und Entscheidungen reaktionsschnell und token-arm, während Routine-Übergänge und Host-Hygiene deterministisch mit 0 LLM-Tokens durchlaufen; kleine Parzellen sparen Kaltstarts, und Fix-Runden nach Review-Blockern behalten Reviewer-Modellstärke.

**Geänderte Abschnitte.**
- `tower.md` (The tower — situation table for parallel work; Dispatch and the model policy)
- `.claude/commands/steward.md` (/steward; Partner & ideation; Loop; Housekeeping — the repo stays clean)

**Update.**
- Reines Update (`migration: false`). Bestehende `model-policy*.local.json`-Dateien bleiben unverändert lauffähig.
- Optional: `uv run scripts/process/dispatch.py autopilot --tidy` per Cron/Timer oder Hook einplanen und im `/steward` auf `--states blocked,failed,stale,prompt,review-pass` warten.

Details: [Plan](docs/analysis/2026-11-29-v2.107.md)

## v2.106.0 — Host-Hygiene, Simulator-Pool, Doku-Quietness, Parzellierung und Re-Review-Entlastung · 2026-11-29

**Warum.** Der Praxisbetrieb mit parallelen Agenten zeigte fünf wiederkehrende Reibungspunkte bei Systemressourcen, Doku-Änderungen, UI-Überarbeitungen und Re-Reviews:
- abgeschlossene Agent-Worktrees, tote tmux-Fenster, verwaiste Kind-/Enkelprozesse, alte `train/*`-Branches, Logs/Bundles/Stamps und pro Issue neu angelegte macOS-CoreSimulator-Instanzen füllten Platten und Hosts;
- reine Doku-Änderungen (`README.md`, `frontend/README.md`, `docs/process/adr/*.md`) starteten weiterhin Frontend-/Backend-Testsuiten in `train.py`, `finish.py` und `test_select.py`, `test_select --class merge --certify` schrieb ein `"push"`- statt `"merge"`-Zertifikat, `gate_runner.py` entwertete seinen Clean-HEAD-Stamp bei pfad-übersprungenen `exec`-Gates, Feature-Branch-Push-Zielen und `shadow_failed`-Hinweisen, und `check_plan_structure.py`/`check_ui.py` starteten ~4 serielle Git-Subprozesse pro archiviertem Plan;
- normales auto-escaped UI-Styling/Layout wurde unnötig auf Tier 3 gehoben, Design-Contracts kannten keinen unversiegelten Iterationsmodus für Redesigns, und `check_ui.py` reagierte auf Doku/Lockfiles und ließ `extra_axes` anderer Plattformen auf fremde Pläne durchschlagen;
- in Phasen geteilte Issues erbten die Block-Runden aus Phase 1 und konnten bei Phase-2-Tier-3-Plänen in einen Push-Deadlock laufen, Post-Review-Bookkeeping (`tasks.md`, `NEWS.md`, `CHANGELOG.md`) oder saubere Rebases + Force-Pushes entwerteten Reviews, und `check_doc_drift.py` / `plan_names_gate_code()` stolperten über Code-Fences, bare relative Links, Modul-Konstanten, parametrisierte Pytest-IDs und verneinte Erwähnungen.

**Was sich ändert.**
- [recommended] **Worktree-, Prozess-, tmux- und Disk-Hygiene**.
  - `dispatch.py` räumt saubere gemergte Worktrees samt verifiziert gemergter lokaler Branches bei `start()`/`chain()` automatisch auf, erweitert `DISPOSABLE_IGNORED` um gängige Frontend-/Mobile-/Test-Caches sowie streng validiertes `worktree_disposable_ignored` aus `testing.local.json` (strikt am Integrations-Ref gelesen, fail-closed), gibt leeren abgebrochenen Worktrees eine 24h-Schonfrist (`PROCESS_EMPTY_WORKTREE_GRACE_S`), unterstützt optionales `max_worktrees` in `model-policy.json`, schließt tote/gestoppte tmux-Fenster bei `stop()`, `_start()`-Überschreibung und `forget_branch()`, nutzt `os.killpg` bei Stop-Timeouts und macht `_ChainLock` non-blocking (Exit `75`).
  - `process_git.run_isolated()` und `kill_process_group()` isolieren Test-/Gate-/Lane-Subprozesse in eigenen Unix-Process-Groups und beenden bei Timeout/Abbruch auch überlebende Enkelprozesse (mit Windows-Fallback); `train.py` ergänzt konfigurierbare `merge_suite_timeout`/`deploy_timeout`, `SIGTERM`-Handler und vollständiges `_cleanup()` (inkl. `refs/heads/train/<stamp>`) bei Abbruch; `merge_route.py` pruned abgelaufene Stamps beim Schreiben; `report.py` rotiert `reports.jsonl` (max. 500 Zeilen / 512 KiB) und fetcht mit `--prune`; `finish.py` ruft `dispatch.forget_branch()` auf; `tidy.py --apply` löscht gemergte lokale Branches, verwaiste `train/*`-Branches, alte `.bundle.md`-Dateien sowie Dispatch-/Train-Logs, bündelt Remote-Deletes und ergänzt `--purge-caches` für sichere Cache-Bereinigung in inaktiven Worktrees (unter Erhalt des `rc = 1`-Vertrags).
- [recommended] **Multi-Slot-Lanes und begrenzter macOS Simulator-Pool**.
  - `testing_config.py` und `lane.py` unterstützen optional `"slots": N` und `"resources": [...]` pro Lane (`DEFAULT_LANES` und Single-Slot-Dateinamen/-Status bleiben unverändert) mit exklusiven Slot-Locks, `PROCESS_LANE_SLOT`/`PROCESS_LANE_RESOURCE`-Export und sicherer FD-/Env-Wiederherstellung.
  - Das neue Stdlib-Skript `scripts/process/sim_pool.py` (`run`, `status`, `prune`) verwendet einen festen Pool aus `dp-pool-*`-macOS-Simulatoren wieder (Standard: 3 Slots auf lokaler `ios-sim`-Lane), exportiert `PROCESS_SIM_UDID`/`SIMULATOR_UDID`/`PROCESS_SIM_NAME` und setzt den App-Zustand zurück, statt pro Issue neue Simulatoren anzulegen; `tidy.py` meldet Simulator-Altlasten auf macOS und führt bei `--apply` das sichere `xcrun simctl delete unavailable` aus.
- [recommended] **Ehrliche Doku-Quietness, funktionierende Merge-Zertifikate und schnellere Gates**.
  - `testing_config.py` ergänzt Opt-in `"inert": "default"` / `"@default"` (`DEFAULT_INERT`, geschnitten mit Branch-Einschränkungen) sowie `"exclude"` / `"include_docs"` pro Stack; `quiet.py` nimmt reine ADR-Prosa unter `docs/process/adr/*.md` aus dem Schreibschutz (alle übrigen Prozessregeln bleiben geschützt); `test_select.py` verhindert, dass Stack-Prosa außerhalb von Testverzeichnissen `unmapped="full"` auslöst, korrigiert `run --class merge --certify` auf `clear_run()` + `"merge"`-Zertifikat via `run_evidence()`, und ergänzt `test_select.py scope`.
  - `train.py` überspringt die `merge_suite` bei ruhigen Batches (Prozess-Gates laufen weiter), hasht `green-suites` über `certificate.evidence_tree()` und nutzt gültige `"merge"`-Zertifikate; `finish.py --apply --tests <merge_suite>` berücksichtigt ruhige Bereiche und Merge-Zertifikate, führt benutzerdefinierte `--tests`-Befehle jedoch immer aus.
  - `gate_runner.py` berechnet `_stamp_context()` über tatsächlich laufende Gates (pfad-übersprungene `exec`-Gates cachen weiter), normalisiert Feature-Branch-`push_targets` und gibt `shadow_failed`-Hinweise beim Cache-Treffer erneut aus; `check_review._unhomed_plans()` pruned `node_modules`/`.venv`/Build-Ordner per `os.walk`; `check_plan_structure.bound_set()` und `check_ui.py` prüfen archivierte Pläne gebündelt in ~2 statt ~4×N Git-Aufrufen.
- [recommended] **Parzellierung, klare UI-Tiers und `design-contracts`-Iterationsmodus**.
  - `risk-tiers.md` ergänzt `## Parceling, UI changes and Tier-2-Light` (Kern-Tabelle, -Fragen und Intact-Guard-Abschnitt bleiben wörtlich unverändert): grenzt normales auto-escaped UI-Styling/Layout in einer Parzelle als Tier 1 ab, Shared-UI-Primitives/Tokens als Tier 2, dokumentiert Tier-2-Light für kleine risikofreie 1-Parzellen-Änderungen per bestehender `skipped plan-review`-Zeile sowie „Peel the Risk“; `workflow.md` verweist darauf.
  - `testing_config.py` und `make_review_bundle.py` ergänzen optionales `"parcels"` mit Parzellen-Übersicht und nicht-blockierendem Split-Hinweis ab > 2 berührten Parzellen.
  - `check_design_contracts.py` unterstützt `status: "iterating"` (1 Hinweis, stellt ADR-/GO-/Seal-Prüfungen zurück bei weiter harter Prüfung von Contract, sha256-Pin und IDs); `check_ui.py` ignoriert Nicht-UI-Doku/Lockfiles bei `branch_ui`, verhindert Cross-Surface-`extra_axes`-Bleed auf ungebundenen Plänen und normalisiert relative `./`/`../`-Pfade in `rules:`.
- [required] **Phased-Issue-Support, strikter Rebase-Digest, Post-Review-Bookkeeping und Doc-Drift-Fixes**.
  - `check_review.py` und `attest.py` halten `round` über Phasen eines Issues strikt monoton, isolieren `ROUND_CAP` und Plan-Review-Vorgängerprüfungen aber auf Runden strikt oberhalb des letzten gemergten `verdict=pass` am Integrations-Ref, und lösen den Tier-3-Push-Deadlock für neue Folgephasen-Pläne auf, wenn am Integrations-Ref bereits ein stehender `tier >= 2`-Pass vorliegt.
  - Der gemeinsame Filter `_is_post_review_bookkeeping()` nimmt `.process-work/`, `specs/*/tasks.md`, `NEWS*.md`, `CHANGELOG*.md` und `changelog.d/*` von der Review-Entwertung aus; `check_review.canonical_diff_digest()` und `attest.py` ergänzen optionales `patch=<32-hex>` (strikter LF-Split, Host-Gitconfig-unabhängiger SHA-256 unter Erhalt von Whitespace/Einrückung, Modes, Symlinks, Hunk-Funktionskontext und Binaries samt `_auto_merge`-Anti-Evil-Merge-Prüfung auf `train/*`), sodass saubere Rebases + Force-Pushes auf frischen Clones ohne Sicherheitsverlust akzeptiert werden.
  - `check_doc_drift.py` strippt Fences/Kommentare per `check_review.readable`, erzwingt Repo-Root-Containment, löst `./`/`../` strikt gegen `doc.parent` und bare Markdown-Links `doc.parent`-zuerst auf und erkennt Modul-Konstanten sowie parametrisierte Pytest-IDs; `attest_evidence.plan_names_gate_code()` ignoriert explizit verneinte Gate-Pfad-Erwähnungen in derselben Klausel.

**Wirkung.**
- Agent-Hosts bleiben bei Platte, Prozessen und macOS-Simulatoren sauber; reine Doku-Änderungen sparen überflüssige Front-/Backend-Testläufe; Frontend-Umbauten bleiben parzelliert bei Tier 1/2 statt Tier 3; und saubere Rebases, Post-Review-Bookkeeping und mehrphasige Issues lösen keine falschen Re-Reviews mehr aus.

**Geänderte Abschnitte.**
- `risk-tiers.md` (Parceling, UI changes and Tier-2-Light)
- `testing.md` (Test economy — scoped inner loop, full merge boundary)
- `workflow.md` (Plan)
- `modules/design-contracts.md` (The registry entry)

**Update.**
- Reines Update (`migration: false`). Keine Pflichtschritte.
- Optional: `"areas": {"inert": "default"}` und `"parcels": {...}` in `docs/process/testing.local.json` setzen, auf macOS `scripts/process/sim_pool.py run -- <cmd>` statt `xcrun simctl create` nutzen und bei laufenden UI-Redesigns `"status": "iterating"` im Design-Contract setzen.

Details: [Plan](docs/analysis/2026-11-29-v2.106.md)

## v2.105.0 — Parallele Gates, schneller Merge-Train und ehrliche Telemetrie · 2026-11-29

**Warum.** Lokale Pushes, der Merge-Train und die KPI-Auswertung verloren Minuten an serielle oder wiederholte Arbeit, während Token- und Kontextmessungen blinde Flecken ließen:
- `gate_runner.py` führte alle aktiven Gates seriell aus, wiederholte Setup-Abfragen je Gate, lief auf unveränderten sauberen Commits zwischen `finish` und `pre-push` doppelt, und `certificate.evidence_tree()` startete drei Git-Subprozesse samt losen Tree-Objekten; reine Stdlib-Hooks (`merge_route.py`, `report.py`) zahlten `uv run`-Overhead, und `process-gates.yml` cachte `uv` nicht;
- in `test_select.py` eskalierte ein Stack mit `select`-Befehl und Standard `unmapped="full"` auf `full`, selbst wenn der Selector konkrete Targets lieferte; Merge-Pushes starteten Stack-Preflights vor der Prüfung eines bereits gültigen lokalen Merge-Zertifikats;
- `train.py` las Journal-Shards mit je einem `git show` pro Datei, baute das Staging-Worktree bei jedem Probe/Retry ohne exklusiven Run-Lock neu, löschte gemergte Remote-Branches einzeln nacheinander und durchsuchte komplette `node_modules`/`.venv`-Bäume in `_nested_repository()`; `plan_drift.py` startete drei vollständige `git ls-tree -r`-Läufe für wenige benannte Pfade, und `dispatch._remote_head()` wiederholte ungescopte `ls-remote`-Aufrufe in `start()`/`chain()`;
- das Transkript-Parsing kannte weder OpenAI/Codex-Cache-/Reasoning-Felder (Gefahr der Doppelzählung) noch Claude-Code-`compact_boundary`-Events, `process_kpis.py report` berechnete `flow_items()` fünfmal, `rounds` fehlten `--window`/`--json` sowie `SIZE`/`REVIEW-EXCEPTION`, und `process_context.py --cost` warf alle On-Demand-Commands in `mandatory`.

**Was sich ändert.**
- [recommended] **Parallele Gate-Ausführung, fail-closed Clean-HEAD-Gate-Stamp, 1-Subprozess-`evidence_tree()` und schlankere CI/Hooks**.
  - `gate_runner.py` führt unabhängige aktive Gates parallel aus (`--jobs N`, Default `min(4, cpu_count)`; `--jobs 1` erzwingt seriell) mit deterministischer Hauptthread-Ausgabe und seriellem `gate_events`-Log, dedupliziert `base_ref`/`protected_gates`/`_pep723` und cacht grüne Clean-HEAD-Läufe unter `<git-common-dir>/process-gates-ok/<sha256>` (`--no-cache` umgeht den Cache; fail-closed über symbolischen Branch vs. `train/*` vs. detached HEAD, Push-Modus/-Ziele, Integrations-Refs, `.copier-answers.yml`, alle `docs/process/**/*.local.*`, aktive lokale `command`-Gate-Skripte, `certificate_env`, `SKIP_SBOM`, `CI`, `--warn`, `--all-notes`, `shadow_failed` und aktive lokale `exec`-Gates; räumt veraltetes per-Worktree-`process-red-ledger` bei Treffer ab).
  - `certificate.evidence_tree()` berechnet die bit-identische Git-Tree-OID aus einem einzigen `git ls-tree -z HEAD` ohne lose Objekte, und `pre_push.py` reicht sie an `test_select.run()` weiter.
  - `.pre-commit-config.yaml` startet reines Stdlib-`merge_route.py --hook-check` per `language: python` (`python scripts/process/merge_route.py --hook-check`), `dispatch.py` nutzt `python3` für `report.py`, und `process-gates.yml` aktiviert den `uv`-Cache (`enable-cache: true`, `cache-dependency-glob: "scripts/process/gate_runner.py"`).
- [required] **Reparierte `test_select`-Selektion, schnellerer Merge-Train und gebündelte Git-Prüfungen**.
  - `test_select.py` führt nicht-leere Selector-Targets auch bei Default `unmapped="full"` aus (`action="run"`) und eskaliert bei leerem Selector weiter fail-closed auf `full`; indiziert getrackte Verzeichnisse und Test-Ordner vor (`O(1)`, geteilt mit `graph.py`); und prüft lokale Zertifikate vor Merge-Stack-Preflights (`#373` bleibt geschlossen).
  - `train.py` liest Journal-Shards gebündelt per `cat-file --batch` über `check_review._blob_texts()` (`git diff --raw --no-abbrev` auf Branches), schützt schreibende `run()`-Läufe mit einem exklusiven `train.lock` (Exit `75` bei Belegung), verwendet bestehende `refs/heads/train/*`-Worktrees sicher in-place per `checkout --force -B` + `clean -ffdx` wieder (`fresh_tree=True` bei Retry und `disk-full`; verweigert detached/fremde Worktrees und Submodule) und löscht gemergte Remote-Branches in nicht-atomaren `--porcelain`-Batches (trennt serverseitige `[remote rejected]`-Hook-/Auth-Fehler sauber von Lease-Rejects).
  - `dispatch._nested_repository()` begrenzt Walks in `node_modules` (Tiefe 1 + `@scope/<pkg>/.git`), `.venv`/`venv` (`src/<pkg>/.git`) und Cache-Ordnern; `_remote_head_or_none()` ruft zuerst `ls-remote` auf und memoisiert strikt gescopt innerhalb von `start()`/`chain()`; `plan_drift.py` ersetzt 3× `ls-tree -r` durch 1× `cat-file --batch-check=%(objecttype)` + `git_environment()` und meldet fehlende explizite Tips als `unknown`.
- [recommended] **Ehrliche Token-, Compaction-, Preis- und Kontextkosten-Telemetrie**.
  - `dispatch.py` normalisiert OpenAI/Codex-Usage (`prompt_tokens`, `completion_tokens`, `cached_input_tokens`, `prompt_tokens_details.cached_tokens`, `input_tokens_details.cached_tokens`) ohne Doppelzählung von Cache- oder Reasoning-Tokens, zählt Claude-Code-`compact_boundary`-Events ohne `unstamped`/`sessions` zu verfälschen, cacht geparste Transkripte pro Prozess über `(realpath, mtime_ns, size)` und stellt `phase_usage_details()` in einem Durchlauf bereit (Tupel-Arities von `PhaseCost` und `issue_token_coverage` bleiben unverändert).
  - `check_review.COST_LINE` / `cost_line()` und `finish.py --apply` schreiben optionale `in=`-, `cr=`-, `cw=`- und `compactions=`-Felder bei gemessenen Transkripten (weggelassen bei `tokens=-`; valide für `attest._cost_only`); `check_review.SIZE_LINE` bildet den einen Grammatik-Owner für Journal-`SIZE`-Zeilen.
  - `process_kpis.py` ruft `flow_items()` in `report()` genau einmal auf, ergänzt `rounds --window SINCE:UNTIL --json` sowie `SIZE`-/`REVIEW-EXCEPTION`-Auswertung, nutzt `#`-normalisiertes `_rounds_of_issue()` mit single-issue-sicherem `_work_group()` einheitlich in `models()` und `execution()`, bewahrt 4-Key-Dicts auf Legacy-`COST`-Zeilen und berechnet Cache-Hit-Rate sowie optionale USD-Schätzungen aus `"pricing"` in `docs/process/model-policy*.local.json` (`not configured` / `partial: unpriced models: …` / `estimated`, niemals still `$0`).
  - `process_context.py --cost` ergänzt additiv `startup_always_on`, `on_demand_commands` (inkl. Command-Overlays) und `phase_budgets` (identisch mit und ohne `--all`) bei unveränderten Legacy-Schlüsseln.

**Wirkung.**
- Saubere Wiederholungen lokaler Gates laufen in Millisekunden, volle Gate-Läufe parallel deutlich schneller, der Merge-Train spart Worktree-Neubauten und serielle Git-/Push-Aufrufe, und das Cockpit liefert eine ehrliche Baseline für Tokens, Cache-Hit-Rate, Compactions und Kosten.

**Geänderte Abschnitte.**
- `journal-state-plans.md` (Journal)
- `modules/telemetry.md` (The KPI cockpit)

**Update.**
- Reines Update. Keine Schritte.
- Optional: Für USD-Schätzungen in `process_kpis.py cost` eine `"pricing"`-Tabelle (USD pro 1M Tokens) in `docs/process/model-policy.local.json` hinterlegen.

Details: [Plan](docs/analysis/2026-11-29-v2.105.md)

## v2.104.0 — Weniger Review-Runden, schlankere Bundles und begrenzter Kontext · 2026-11-29

**Warum.** Lange Reviews und parallele Worktree-Sitzungen verloren Tokens und Runden durch unbegrenzten Kontext, wiederkehrende Befunde und sechs Fehler in Bundles und Gates (#449):
- das 3-Runden-Limit im Review war nur Prosa, Plan-Review-Freigaben stuften unattestierte Folgerunden still auf Runde 1 herab, und spekulative „ein künftiger Autor könnte …“-Befunde öffneten statische Guards immer wieder;
- Delta-Bundles mit Binärdateien druckten den Diff doppelt, ließen begleitende `specs/<dir>/spec.md`-Dateien aus und schickten Plan-Reviewern volle Code-Checklisten und doppelte Neuplan-Diffs;
- JS-Tests mit `.skip` in String-Literalen lösten Fehlalarme aus, und Standing-Block-Prüfungen konnten `#42` und `42` verfehlen;
- `rehydrate --codex` injizierte Kernel und Pflichtregeln doppelt, `process_context` übersah `journal/issue-<N>/`-Shards, `tower --json` wuchs unbegrenzt mit alten `done`-Reports und großen Diffs, `compact_journal` löschte `ROOT-CAUSE`/`REPLAN`/`REFUTE`/`skipped`/`DECISION owner:`-Zeilen, und `model-policy*.json` trug 9 KB Kommentartext.

**Was sich ändert.**
- [required] **Durchgesetztes 3-Runden-Limit, attestierte Plan-Review-Kette und geschlossene Bypass-Liste für statische Guards** (#449).
  - Nach drei distinct geblockten Runden (`len(blocks) >= 3`) verlangt eine weitere Runde eine Cap-gebundene Owner-Entscheidung (`DECISION <YYYY-MM-DD> owner: round-cap work=<id> …`) oder `--exception` / `REVIEW-EXCEPTION` (nur auf neu gepushten Records geprüft — bestehende Historie bleibt grün).
  - Ein Plan-Review-`pass` ab Runde 2 wird verweigert, wenn nicht jede Vorrunde als `block` attestiert ist.
  - Pläne für statische/strukturelle Guards nennen ihre abgedeckten Bypass-Klassen als geschlossene Liste; hypothetische Zukunfts-Szenarien ohne erreichbaren Pfad im Diff sind `minor`, nie `block`.
- [required] **Korrekte Review-Bundles und Evidenzprüfungen**.
  - `--since`-Bundles mit Binärdateien geben `--stat=200` einmal aus statt den Delta-Diff zu verdoppeln; `specs/<dir>/spec.md` wird neben `plan.md` eingebettet; `--plan-review`-Bundles filtern die Checkliste auf Plan-Review-Pflichten, lassen Code-Warnungen weg und überspringen doppelte Diff-Hunks neu angelegter Pläne.
  - `--since`-Code-Bundles (ab Tier 2) warnen früh bei fehlenden `ROOT-CAUSE`- oder `REPLAN`-Records (optional bricht `--strict-records` ab).
  - JS/TS-Skip-Prüfungen ignorieren String-Literale, behalten aber Template-Interpolationen (`${...}`) und Nicht-JS-Sprachen (etwa Rust-Lifetimes) fail-closed; `latest_verdicts` und Standing-Block-Prüfungen normalisieren `#42` und `42` kanonisch.
- [recommended] **Begrenzter Langzeit-Kontext, echte Lazy-Tower-Sektionen und sicheres Aufräumen**.
  - `rehydrate --codex` entfernt doppelte Kernel-/Regel-/Overlay-Blöcke und hält frühe, `[pinned]`- und aktuelle Entscheidungen im 12er-Budget; `process_context` löst `journal/issue-<N>/` nach `_scope()` auf und kappt Plan-/Spec-Indizes.
  - `tower --json` filtert `done`-Reports älter als 7 Tage (`--all-reports` behält alle) und kappt `in_flight` auf 20 Pfade (`--full-paths` behält alle) nach `overlaps()`/`findings()`; `--section` berechnet nur benötigte Abhängigkeiten; `codex_findings` dedupliziert identische Shards über Worktrees; `prompt_minutes` sinkt von 10 auf 3 Minuten; `/steward` fragt schlanke Sektionen ab.
  - `compact_journal` nutzt `markdown_read` und bewahrt alle strukturierten Gate-Records; `tidy` entfernt gemergte oder verwaiste `.process-work/state/<slug>.md`-Dateien per `git rm` und schützt ungemergte Branches; `model-policy*.json`-Kommentare schrumpfen um über 70 %, und die `REVIEW model=`-Doku nennt durchgängig konkrete Model-IDs.

**Wirkung.**
- Reviews konvergieren innerhalb von drei Runden mit kleineren, fehlerfreien Bundles und weniger verschwendeten Läufen; langlebige Codex-, Steward- und Tower-Schleifen bleiben im Token-Budget begrenzt und erkennen hängende Prompts schneller.

**Geänderte Abschnitte.**
- `journal-state-plans.md` (Review attestations)
- `review-checklist.md` (Design — one owner per behavior)
- `tower.md` (Findings (deterministic))
- `verification-independence.md` (The review bundle — the portable interface to any reviewer; Independence is attested, not assumed)
- `.claude/commands/review.md` (/review)
- `.claude/commands/steward.md` (/steward; Loop)
- `.github/prompts/review.prompt.md` (review)

**Update.**
- Reines Update. Keine Schritte.
- `prompt_minutes` steht standardmäßig auf `3` (bisher `10`); Projekte mit anderer Schwelle können sie in `docs/process/model-policy.local.json` überschreiben.

Details: [Plan](docs/analysis/2026-11-28-v2.104.md) #449

## v2.103.0 — Der Zug mergt, was auf origin liegt; eine volle Platte warnt, bevor sie hält; eine Faltung trägt keine Arbeit · 2026-11-25

**Warum.** Kennis Zug verlor am 24. und 25. November Läufe an vier Fehlern im Zug und im Review-Gate (#445–#448):
- ein lokaler Branch, der hinter origin lag, wurde als Merge-Konflikt gemeldet, und sein Worker bekam die Schuld;
- die Platten-Grenze von 90 % hielt den Zug dreimal an;
- das Falten alter Journal-Dateien machte das Review-Gate für längst gemergte Arbeit rot;
- ein Test, der mehrere Lanes probierte und eine besetzte abfing, machte jeden roten Lauf zum Abbruch, auch den auf der roten Basis.

**Was sich ändert.**
- [required] **Der Zug holt die Branches und mergt den Stand von origin, wenn der lokale Branch nur zurückliegt** (#445).
  - Er holt die Branches vor dem Plan von origin (`--prune`, ausdrücklicher Refspec).
  - Ist der lokale Kopf ein Vorfahr von `origin/<branch>`, fährt der Stand von origin mit, und der Zug sagt das.
  - Ein auseinandergelaufener Branch wird ohne Schuld gehalten; die Meldung nennt den Befehl für jede Richtung.
  - Löschen und `done` arbeiten mit dem gesehenen und dem gemergten Stand.
  - Ein gescheiterter Fetch wird genannt.
- [required] **Die Platten-Grenze warnt; erst unter 2 GiB frei hält der Zug** (#446).
  - An `PROCESS_DISK_LIMIT_PCT` (Vorgabe 90) warnen Zug und `dispatch` einmal je Datenträger und Lauf.
  - Unter `PROCESS_DISK_FLOOR_GB` (Vorgabe 2) halten sie als `disk-full`.
  - Während einer Suite misst der Zug den freien Platz. Ein roter oder unentschiedener Lauf, dessen tiefster Wert unter der Untergrenze lag, ist ein Abbruch, und niemand bekommt die Schuld.
  - `DiskUse.full` wird durch `over_pct` und `low_free` ersetzt.
- [required] **Eine gelöschte Journal-Datei trägt keine Arbeit in einen Push** (#447). Das Review-Gate zählt nur die `journal/issue-<W>/`-Dateien, die der gepushte Stand noch hat. Eine Faltung durch `compact_journal` oder ein Aufräumen holt keinen Block mehr hervor, der auf main schon steht.
- [required] **Nur wer wirklich aufgibt, schreibt einen `lane-busy`-Abbruch** (#448).
  - `lane.hold` schreibt keine Abbruch-Zeile mehr. `lane.give_up` tut es, aufgerufen von `lane.py run` und `wait`, von `test_select` und von `finish`, wenn sie aufgeben.
  - Die Zeile trägt `dir=<Lane-Verzeichnis>`. Der Zug zählt nur sein eigenes Lane-Verzeichnis und Zeilen ohne `dir=`.
  - Ein relatives `lane_dir` wird am Projekt-Wurzelverzeichnis verankert.
- [recommended] **Der Test-Harness eines Projekts entfernt `PROCESS_SUITE_ABORT`** und die übrigen Lauf-Variablen aus der Umgebung seiner Tests (`testing.md`). Ein Bibliotheksaufrufer, der nach `LaneBusy` aufhört, ruft `lane.give_up`.

**Wirkung.**
- Ein veralteter lokaler Branch, eine volle, aber nutzbare Platte, eine Journal-Faltung oder ein Test, der Lanes ausprobiert, kostet keinen Zuglauf mehr und gibt keinem Worker mehr die Schuld.

**Geänderte Abschnitte.**
- `testing.md` (Unmeasurable is not red)
- `tower.md` (Dispatch and the model policy)
- `train.md` (Boarding — computed, never claimed; The run; Red, undefined, aborted)

**Update.**
- Reines Update. Neue Variable `PROCESS_DISK_FLOOR_GB` (Vorgabe 2).
- Ein Skript, das `DiskUse.full` gelesen hat, liest `low_free` (der Halt) oder `over_pct` (die Warnung).
- Ein Test-Harness eines Projekts, der `PROCESS_SUITE_ABORT` an seine Tests weitergibt, sollte die Variable entfernen.

Details: [Plan](docs/analysis/2026-11-25-v2.103.md) #445 #446 #447 #448

## v2.102.0 — Ein Leser für Markdown-Überschriften; ein Release-Lauf, der die Platte schont · 2026-11-23

**Warum.**
- Die Gates lasen Markdown-Überschriften mit etwa zehn eigenen Mustern (#443, gefunden in Kennis Registry-Checker). Gefunden auf v2.101.0:
  - `##` mit „Regel“ in der nächsten Zeile galt als Überschrift „Regel“;
  - eine Fence-Zeile wie ```` ```suffix ```` schloss einen Code-Block;
  - eine Fence-Marke in einem HTML-Kommentar verbarg alles danach;
  - U+2028 teilte eine Überschrift.

  Ein Design-Vertrag konnte so eine Klausel als definiert lesen, die das gerenderte Dokument nicht zeigt.
- `tools/release.py` brach auf voller Platte mit einem Traceback ab und ließ einen halb geschriebenen Versions-Bump liegen. Die Suite füllte pytests Standard-Temp-Verzeichnis, rund 15 GB pro Lauf.

**Was sich ändert.**
- [required] **Ein Leser für Überschriften.** `markdown_read.py` (neu, nur Standardbibliothek) ist Eigentümer von `headings()`, `visible_lines()` und `ambiguity_problem()`. Die Datensatz-Leser (`fenced_lines`, `readable`, `uncommented`) ziehen unverändert dorthin um und bleiben aus `check_review` importierbar.
  - **Gates auf dem Leser:** Design-Contract-Gate, Overlays-Gate, Plan-Struktur-Gate, Produkt-Rahmen, Decisions-Gate, Spec Kit sowie die Überschriften Transitions und Decisions. Jedes liest Überschriften nach CommonMarks ATX-Regeln: Einrückung bis 3, nie über eine Zeile hinweg, schließende `#` abgeschnitten.
  - **Was als sichtbar gilt:** Der Leser sieht nur den Text, den die Datensatz-Leser sehen.
- [required] **Eine Datei, die sich zweifach lesen lässt, ist rot.** Jedes Gate, das Überschriften liest, fragt für dieselbe Datei `ambiguity_problem` und scheitert hart bei:
  - abweichender Lesart eines Code-Blocks, etwa ```` ```suffix ````;
  - einem Kommentar, der in einem Code-Block schließt;
  - U+2028 und anderen ungewöhnlichen Zeilentrennern;
  - einem Inline-Kommentar über eine Überschrift hinweg;
  - einem offenen Kommentar;
  - einem um 4+ Leerzeichen eingerückten Code-Block ohne passenden Schließer;
  - `<!-->`.

  Kein Gate rät, welche Lesart der Renderer nimmt. Die Template-Doku ist sauber, und in Kenni wird keine von einem Gate gelesene Datei rot (4452 Dateien geprüft).
- [recommended] **Benannte Verhaltensänderungen:**
  - Eine Überschrift in einem HTML-Kommentar zählt nicht mehr, etwa als Pflichtabschnitt eines Plans.
  - Eine eingerückte Überschrift (bis 3 Leerzeichen) zählt überall.
  - Ein bloßes `##` verbindet nie die nächste Zeile.
  - Die Trace des Design-Contract-Gates endet auch an einer Überschrift der Ebene 1.
  - Ein ADR-`## Status`, das um 4 oder mehr Leerzeichen eingerückt ist, ist eingerückter Code und zählt nicht mehr.
- [optional] **`tools/release.py`.** Das sind Änderungen am Werkzeug der Maintainer; Adopter sind nicht betroffen.
  - Es prüft vor dem Bump den freien Platz (`RELEASE_MIN_FREE_GB`, Vorgabe 18).
  - Es lässt die Suite in einem eigenen Temp-Ordner laufen und löscht ihn danach.
  - Scheitert ein Schritt vor dem Stagen, schreibt es genau die Dateien zurück, die der Bump und die SBOM geschrieben haben, nie die Release-Notizen.

**Wirkung.**
- Jedes Gate liest dieselben Überschriften, die ein Leser sieht. Ein Dokument, dessen Code-Blöcke oder Kommentare sich zweifach lesen lassen, wird gemeldet, statt still gelesen zu werden.

**Geänderte Abschnitte.**
- `overlays.md` (Overlays: project notes on template docs; What an overlay says)

**Update.**
- Reines Update. Overlay-Anker behalten ihre Hashes, geprüft gegen den v2.101-Leser für jedes gerenderte Template-Dokument und alle Anker von Kenni.
- Eine Projektdatei, die sich zweifach lesen lässt, lässt ihr Gate jetzt scheitern. Die Meldung nennt die Zeile und was zu ändern ist.
- Wie bisher nicht gelesen: Überschriften in Listenpunkten, Zitaten oder rohen HTML-Blöcken sowie Setext-Überschriften außerhalb des Plan-Struktur-Gates.

Details: [Plan](docs/analysis/2026-11-23-v2.102.md) #443

## v2.101.0 — Gemeinsames Verhalten über mehrere Surfaces · 2026-11-21

**Warum.** Kenni verfolgt gemeinsame Funktionen mit unterschiedlichem Liefer- und Nachweisstand auf Web, iPhone und Mac. In v2.100 konnte ein gemeinsamer Plan an gleichen ID-Präfixen in getrennten Verträgen scheitern.

**Was sich ändert.**
- [required] Ein gemeinsamer Plan kann Designreferenzen im Design Contract Trace unter `### Surface: <surface>` zuordnen. Gate und Review-Bundle verwenden dieselbe Zuordnung.
- [recommended] Wer den Plan schneidet, prüft eine entscheidende technische Annahme am bestehenden Verbraucher. Ein neuer Test kann als erste Aufgabe in die Umsetzung gehen.
- [optional] Jedes Ziel kann ein Issue je Surface tragen. Projekte können Implementierungsverweise und Story-Gruppen in der Registry aktivieren.
- [optional] Der Rundenbericht zählt Urteile, verschiedene geprüfte Bereiche und Urteile mit unbekanntem Bereich.

**Wirkung.** Ein Team kann ein Nutzerziel gemeinsam prüfen und erkennen, auf welcher Oberfläche die Funktion oder ihr Nachweis fehlt.

**Geänderte Abschnitte.**
- `workflow.md` (Workflow, Plan)
- `modules/design-contracts.md` (Module: design-contracts, Binding a plan to its contract, Declaring the contract)
- `modules/feature-registry.md` (Module: feature-registry — the feature inventory, One entry per file, Acceptance items, Writing rule and split rule, Configuration, Hard vs. best-effort (no false-green))
- `modules/telemetry.md` (Module: telemetry, The KPI cockpit)

**Update.** Reines Update. Bestehende Pläne und einfache Issue-Verweise funktionieren weiter. Vor dem Einschalten der Implementierungsverweise die erforderlichen Codestellen zusammentragen.

Details: [Spezifikation v2.101](docs/analysis/2026-11-21-v2.101-issues.md) · [#441](https://github.com/Crashman1983/dev-process/issues/441)

## v2.100.0 — Härtung hinter einem intakten Schutz; vier Review-Regeln; eine Regel für die Zugehörigkeit von Reports · 2026-11-20

**Warum.**
- Bei Kenni (#488) lief eine Konsolidierung hinter Schutzschichten, die in Kraft blieben, zwei Tage als Tier 3. Das Template hatte keinen Weg, eine Härtung unter Tier 3 einzustufen (#434).
- Kennis Reviews nutzen vier Regeln, die dem Template fehlten: zuerst der Feature-Vertrag, Prozessideen nur gemeldet und nicht angewandt, ein Feld-Trace bis zum Endzustand, ein Folge-Issue pro Ursache (#436).
- Kenni musste die Zugehörigkeitsregel aus `check_review.report_of` herauskopieren. Diese Projekt-Abweichung machte jedes Template-Update der Datei zu einem Review (#439).

**Was sich ändert.**
- [recommended] **Härtung hinter einem intakten Schutz darf Tier 2 sein** (`risk-tiers.md`). Die Ausnahme hat eine Begrenzung, drei Bedingungen und Ausschlüsse.
  - **Begrenzung:** Sie gilt nur, wenn Tier 3 allein aus der Sicherheitsoberfläche folgt.
  - **Bedingungen:**
    1. Die Tier-Begründung führt die Consumer-Suche und nennt je Pfad den verbleibenden Schutz mit `file:line`.
    2. Zwei Tests belegen sie: die gehärtete Prüfung allein, rot gegen die Vorfassung, und der verbleibende Schutz, der den Angriff ohne die Härtung abwehrt.
    3. Die Härtung landet beim Owner der Grenze.
  - **Ausgeschlossen:** jede Änderung an der einzigen Durchsetzungsstelle, eine gelockerte oder entfernte Sicherheitskontrolle, jede Änderung an Gate-Code und Template-Updates, die Durchsetzung verlagern.
  - **Untergrenze:** Eine Änderung unter der Ausnahme geht nie unter Tier 2. Tabelle, die vier Fragen und die Kategorien bleiben unverändert.
- [recommended] **Vier Review-Regeln** (`review-checklist.md`, `refute.md`):
  - Der Report nennt nach seinem Kopfblock den Feature-Vertrag in einem Satz.
  - Prozessideen stehen unter `## Process ideas` und werden im Review nie angewandt.
  - Der Punkt zum Endzustand bekommt das Vokabular `persisted | emitted | displayed | cached | ignored by design | future work` und eine Tabelle für Felder, die über Persistenz, eine API oder einen Worker getragen werden; ein Feld ohne Endzustand blockiert nach der üblichen Schwelle.
  - Folge-Issues werden nach Ursache gebündelt, die Ursache einmal genannt.
- [optional] **`check_review.report_matches_work`** ist das öffentliche Prädikat für die Zugehörigkeit eines Reports zu einer Arbeit (`"issue"`, `"slug"` oder None). `report_of` nutzt es und verhält sich wie vorher, und `tidy.py` ruft es statt eines `report_of` mit nur einem Element.

**Wirkung.**
- Eine Härtung, die keine Grenze wieder öffnen kann, zahlt das Tier-3-Ritual nicht mehr.
- Ein Review sagt vor seinen Befunden, wofür die Änderung da ist, und hält seine eigenen Prozessideen aus dem Diff heraus.

**Geänderte Abschnitte.**
- `risk-tiers.md` (Risk Tiers)
- `review-checklist.md` (Review Checklist; Does the declared tier hold?; Completeness)
- `refute.md` (Refuting a plan; What happens with the findings)
- `modules/github-issues.md` (Discovered work keeps the form and the trail)
- `.claude/commands/review.md`
- `.github/prompts/review.prompt.md`

**Update.**
- Reines Update. Kein neuer Konfigurationsschlüssel.
- Kenni: v2.99 und v2.100 in einem Update nehmen. Sein `scripts/process/check_review.py` übernimmt dann das `report_matches_work` des Templates, und danach ist die Datei der Render.

Details: [Plan](docs/analysis/2026-11-20-v2.100.md) #434 #436 #439

## v2.99.0 — Eine stillgelegte Story behält ihre ID; kein grünes Gate ohne git; eine Regel für Freigaben · 2026-11-20

**Warum.**
- Kenni konnte doppelte Stories nicht auflösen. Eine leere Story wurde abgelehnt, und eine gelöschte brach jeden Plan, der sie nannte, und gab ihre ID zur Wiederverwendung frei (#428).
- Auf einem frischen Branch, dessen Spitze `origin/main` gleicht, wurde ein hinterherhinkendes lokales `main` zur Basis, und Änderungen, die längst auf main waren, galten als neu (#429).
- Fehlte `git` oder lief es in eine Zeitüberschreitung, las die Basis-Suche „kein Abzweigpunkt“, und die basisbezogenen Gates gingen mit einem Hinweis durch (#430).
- `attest.py` schrieb Tier-2-Freigaben, die das Review-Gate danach ablehnte. Das Journal, an das nur angehängt wird, musste dann von Hand repariert werden (#418).
- attest las Registry-Kurzverweise als Plan-Kriterien und fand Testtitel aus Schleifen nicht (#423). Ein Altbefund aus dem Refute musste immer ein Issue werden (#421). Dem Start-Beispiel des Stewards fehlte `--track` (#420).

**Was sich ändert.**
- [required] **Kein Gate ist grün, wenn git nicht laufen kann.** Eine Probe (`process_git.repo_probe`, `git rev-parse --git-dir` unter `LC_ALL=C`) läuft am Eingang des Gate-Runners und vor jeder Basis-Suche. Ein Verzeichnis ohne `.git`, in dem git nach oben gesucht hat, bleibt beim heutigen Hinweis „kein Bereich“. Alles andere scheitert hart mit `git cannot run (…)`: kein git im `PATH`, eine Zeitüberschreitung, „dubious ownership“, eine veraltete `.git`-Datei eines Worktrees, ein `GIT_DIR`, das nichts nennt. Die Basis-Suche liest streng. Registry-Gate, `--assign-ids`, `check_issues`, `dispatch`, Plan- und UI-Gate und die Historie des Review-Gates gehen fail-closed. `GitReadError` liegt jetzt in `process_git`; `check_review` exportiert ihn weiter.
- [required] **Eine Story kann als Grabstein stillgelegt werden.** Eine Story mit dem Feld `retired_into` (die Stories, in die ihr Inhalt wanderte, oder `[]`) und `acceptance: []`, mit jeder je vergebenen ID unter `retired`, ist grün. Sie zählt nicht als fehlende Abdeckung, und ihre ID bleibt dem Plan-Gate bekannt. Sie braucht keine Tests, keinen Status und kein Issue. Hart:
  - ein Item, das in `acceptance` übrig ist, oder ein fehlender `acceptance`-Schlüssel;
  - ein leeres `retired` oder `split_into` an einem retired Eintrag;
  - Tests am Grabstein;
  - ein `retired_into`, das eine unbekannte Story oder sich selbst nennt oder einen Zyklus schließt. Ketten sind erlaubt.

  Mit `stable_ids` ist ein Grabstein der Basis, der verschwindet, hart (gepaart nach ID). Ein Verweis auf ein Item eines Grabsteins ist ein Hinweis, der die Nachfolger nennt; ohne Nachfolger ist er hart.
- [required] **attest verweigert eine Freigabe, die das Gate ablehnen würde.** `check_review.independence_problems` ist der eine Eigentümer der Freigabe-Arithmetik: Tier 2+ braucht `non-implementing` und `bundle`, Tier 3 `cross-model` oder `single-family`. `attest.py` prüft sie, bevor es etwas schreibt.
- [recommended] **Ein hinterherhinkendes lokales main entscheidet die Basis nicht mehr.** Enthält ein Remote-Ref die Spitze, wird ein lokaler Ref desselben Namens (oder ein anderes Remote), der nur dahinter liegt, übersprungen. Eine Spitze auf dem Integrationszweig hat dann, wie es sein soll, keine Basis. Ein Merge-Push behält die heutige Regel Wort für Wort. Dass der Merge-Push seinen Bereich vom `main` des Servers nimmt, ist #431.
- [recommended] **attest liest Registry-Kurzverweise und Schleifen-Titel.**
  - `, #AC5` und `/AC73` nach einem qualifizierten `SID#ACn` sind Registry-Verweise.
  - Ein loses `AC<n>`, das die Registry einem Item einer im Plan genannten Story zuordnet, lässt attest verweigern: „qualify `AC<n>` as `<SID>#AC<n>` (line N)“ statt einer verlangten Report-Zeile. Ein vom Plan selbst deklariertes `AC<n>` bleibt sein Kriterium.
  - Testtitel aus Template-Literalen mit `${…}` passen wie `.each`-Titel, und ``path::`Titel` `` nennt einen Test.
- [optional] **Ein Altbefund unter der Schwelle bleibt ein Rest.** `refute.md` ist der Eigentümer der Regel. Ein Altbefund wird ein Issue, wenn er ein AC oder DoD gemergter Arbeit bricht, ein Korrektheits- oder Sicherheitsfehler auf main ist oder der Owner es entscheidet. Sonst wird er in der Zusammenfassung der REFUTE-Zeile als `residual <label>: <grund>` benannt (mit github-issues: `FINDING … action=accept`).
- [recommended] **`process_git.git_ignored`** ist der öffentliche Eigentümer von „ignoriert git es?“ (`None`: git kann es nicht sagen). `check_issues._git_ignored` bleibt als Hülle mit der alten Signatur.
- [optional] **Das Start-Beispiel des Stewards zeigt `[--track <name>]`**, Pflicht beim ersten Start, sobald `steering.tracks` gesetzt ist. Ein Doku-Test pinnt jedes Start-Beispiel.

**Wirkung.**
- Ein Projekt kann Stories zusammenlegen und auflösen, ohne Pläne zu brechen oder IDs freizugeben.
- Ein kaputtes git macht die Gates nicht mehr grün.
- attest schreibt nur, was das Gate annimmt, und seine Verweigerungen sagen, was zu qualifizieren ist.

**Geänderte Abschnitte.**
- `refute.md` (What happens with the findings)
- `tower.md` (Dispatch and the model policy)
- `verification-independence.md` (The review bundle — the portable interface to any reviewer)
- `modules/feature-registry.md` (Stable ids; Hard vs. best-effort (no false-green); neu: Retiring a story)
- `.claude/commands/steward.md` (Loop)

**Update.**
- Reines Update. Ein neues Story-Feld, `retired_into`; kein neuer Konfigurationsschlüssel.
- Ein Klon mit „dubious ownership“, einer veralteten `.git`-Datei eines Worktrees oder einem ins Leere zeigenden `GIT_DIR` lässt die Gates jetzt scheitern statt durchgehen: den Klon reparieren (`git config --global --add safe.directory <pfad>`).
- Ein Skript, das `check_issues._git_ignored` importiert, läuft weiter; auf `process_git.git_ignored` umstellen.

Details: [Plan](docs/analysis/2026-11-20-v2.99.md) #418 #420 #421 #423 #428 #429 #430; Folge-Issue #431

## v2.98.0 — Der Zug verliert keine Stunden mehr an fremde Gründe · 2026-11-16

**Warum.**
- Gemessen in Kenni (letzte 50 Züge): Ein Issue wartete im Median 4,8 h gegen 1,1 h Arbeit; 21 von 50 Zügen endeten rot; ein Bisect dauerte bis zu 3,7 h; die Phase `plan` brauchte vor jedem Zug im Median 346 s.
- Die letzten zwei Kenni-Züge liefen 6 h und 4 h, rot aus Gründen außerhalb des Codes der Passagiere — eine volle Platte und ein Review-Befund zu einem Commit, der ein anderes Issue nur erwähnte —, und der Bisect fraß den größten Teil (#424, #425, #426).

**Was sich ändert.**
- [recommended] **Eine volle Platte beschuldigt niemanden.** Der Zug prüft die Platte unter seinen Worktrees und das Temp-Verzeichnis (`PROCESS_DISK_LIMIT_PCT`, Vorgabe 90 %) vor dem Bau eines Baums, vor den Gates und um jeden Suite-Lauf. Über der Grenze hält er: `result="environment"`, `red_path="disk-full"`, niemand beschuldigt, nichts gemergt, früher Abgesetzte gemeldet. Ein roter Lauf, der die Platte voll hinterlässt, ist ein Abbruch nach der Regel aus v2.95, ohne Lastwarten und ohne frische Basis. Ein Passagier, der die Platte in seinem Baum füllt, wird weiter gefunden; einer, der Dateien außerhalb liegen lässt, hält den Zug an, statt beschuldigt zu werden. Die Plattenverweigerung von dispatch in einer Suite schreibt eine Abbruch-Zeile. `train-phases` zählt `disk-full` getrennt.
- [recommended] **Die Phase `plan` liest nur Branches, die einsteigen können.** Ein Branch ohne eigenen archivierten Plan und ohne Bericht `review-pass` wird nach seinem Vorsprung gezählt und bekommt eine kurze Zeile (`not read further: it cannot board`); die teuren Lesungen entfallen. Die Entscheidungen bleiben gleich. Im Bench mit 200 solchen Branches dauerte `plan` 7,3 s statt 12,9 s. `PROCESS_TRAIN_PLAN_PROFILE` gibt die Zeit je Abschnitt aus.
- [optional] **Ein Anspruch über `(#N)` nennt seinen Commit und den Ausweg.** Die Regel bleibt: `(#N)` am Ende des Betreffs und schließende Wörter beanspruchen das Issue. Der Review-Befund nennt jetzt jeden beanspruchenden Commit und sagt, wie es aufzulösen ist (zu `see #N` umformulieren, das schließende Wort streichen oder den Plan von #N reviewen); ein vom Zug geschriebenes `Closes #N` nennt den Passagier. `commits.md` unterscheidet Anspruch und Verweis. `finish` zeigt die Befunde eines roten Gates statt nur der Zusammenfassung.

**Wirkung.**
- Züge verlieren keine Stunden mehr an eine volle Platte; die Phase `plan` wächst nicht mehr mit alten Branches; ein Commit, der ein anderes Issue nur erwähnt, ist in einem Schritt behoben.

**Geänderte Abschnitte.**
- `commits.md` (Message format)
- `testing.md` (Unmeasurable is not red)
- `tower.md` (Dispatch and the model policy)
- `train.md` (Departure; The run; Red, undefined, aborted)
- `modules/telemetry.md` (The KPI cockpit)

**Update.**
- Reines Update. Kein neuer Konfigurationsschlüssel.
- Ein Zug auf einer Platte über 90 % hält jetzt als `disk-full`, statt zu laufen; Platz schaffen oder `PROCESS_DISK_LIMIT_PCT` setzen.
- `train.py plan` zeigt Branches, die nicht einsteigen können, in einer kurzen Zeile.

Details: [Plan](docs/analysis/2026-11-16-v2.98.md) #424 #425 #426

## v2.97.0 — Steuerung mit Grenzen: offene Arbeit gemessen und begrenzt, Lanes für schwere Läufe · 2026-11-13

**Warum.**
- Vergleich Kenni gegen ein zweites Projekt (#411–#417): Das Template kostet beide je Commit etwa gleich viel, trotzdem kommt Kenni langsamer voran — 65 Issues gleichzeitig in Arbeit, 156 eröffnet gegen 26 geschlossen in zwei Wochen, 32 Template-Releases in 30 Tagen. Die Optimierungsschleife maß davon nichts.
- `outcomes` las nur die 100 zuletzt geänderten Issues und 50 Sub-Issues je Epic; ein lange laufendes Produkt-Epic war unsichtbar (#417).

**Was sich ändert.**
- [recommended] **`outcomes` liest jedes offene Issue und jedes im Fenster geänderte**, geblättert und mit Budget (`rateLimit`, Seitengrenze). Sub-Issues werden über 50 hinaus gelesen und nur bei einer `label:`/`title:`-Marke aufgelöst. Eine abgeschnittene Liste sagt `complete: false` und nennt den Schnitt; ein Epic mit nicht vollständig gelesenen Sub-Issues ist `missing`, nie nutzbar.
- [optional] **Neue Messung `process_kpis.py intake`** (Telemetrie): je Woche eröffnete und geschlossene Issues, der offene Bestand und die Issues in Arbeit (Label und die letzten Berichte der Worker, andere Hosts vorher geholt) mit Claim-Zeit, Tagen seit dem Claim und Wachstum — Commits auf ihren Branches und über ihre Merge-Ereignisse gelandete Commits.
- [optional] **`process_context.py --cost` misst die Ankerlast:** ein Block `entry_load` mit Zeilen und Token je Harness-Anker, Teilbaum-Ankern und Overlays je Befehl; `--trend` gibt dieselben Summen an jedem Template-Release.
- [recommended] **`template_update.py --dry-run` nennt, was ein Update verlangt:** je Release seit dem installierten die `[required]`-Änderungen und die Zahl der übrigen, dazu die Overlays, deren verankerte Abschnitte das Template geändert hat.
- [optional] **Release Notes tragen ab diesem Release eine Marke:** jede Änderung ist `[required]`, `[recommended]` oder `[optional]`. `required` heißt Sicherheit, gebrochener Vertrag, Datenverlust oder ein Fehler, der Arbeit blockiert.
- [required] **WIP-Grenzen aus dem Mandat.** Ein neuer Block `steering` (`optimization.md`; die Schlüsselnamen eines bestehenden Projekt-Blocks bleiben): `dispatch.py start` hält den ersten Start eines Issues an die Grenze seines Tracks (`wip_per_track`, für den Track `process` `process_issues_in_progress`), endet an der Grenze mit 3 und nennt sie; `--over-wip "<Grund>"` startet trotzdem und hält es fest. Sobald `tracks` gesetzt ist, braucht ein erster Start `--track <name>` — ein Steward, der ohne startet, wird abgewiesen. In Arbeit zählt beide Hosts (Berichte beim ersten Start veröffentlicht und geholt; Zug und `finish` veröffentlichen ihr `done`); stille Arbeit ist nach 14 Tagen `dormant`. Ein gewachsenes Issue (`growth_max_commits`, `growth_max_days`) bekommt „split or finish“.
- [recommended] **Der Prozessanteil hat eine Grenze.** `share` und der Tower messen den Anteil reiner Prozess-Commits gegen `steering.process_share_max` über seine Wochen (Vorgabe 40 % über 4); der Wochenlauf rangiert eine Maßnahme, wenn er darüber liegt.
- [optional] **Update-Takt.** `template_update.py --dry-run` nennt das letzte Update und mit `steering.kit_update_cadence_days`, ob das nächste fällig ist, sofort fällig (eine `[required]`-Änderung) oder warten kann.
- [recommended] **`finish --tests` und der Zug belegen die Lane `full`.** Zwei schwere Läufe auf einem Host überlappen nicht mehr; der Zug hält sie vom Preboard bis vor seinen Push. Ein Zug, der sie nicht bekommt, endet `lane-held`, niemand beschuldigt. Nur mit dem `lane.py` des Templates.
- [recommended] **`report.py` weist einen Worker ab, der kein Branch ist** (oder einen losgelösten `HEAD`): Zug und Tower ordnen Berichte über den Branch zu. `done` und `idle` dürfen einen bekannten, nach dem Merge gelöschten Branch nennen.

**Wirkung.**
- Steward und Wochenlauf sehen offene Arbeit und Wachstum, nicht nur gemergte Arbeit, und der Steward startet nichts in einem vollen Track; ein Update lässt sich bündeln, wenn nichts darin verlangt ist.

**Geänderte Abschnitte.**
- `optimization.md` (Goals and how they are measured; The process as a check graph)
- `improvement-weekly.md` (Inputs; Steps; Report)
- `releases.md` (Updating the process template)
- `testing.md` (Test economy)
- `tower.md` (Dispatch and the model policy)
- `train.md` (Departure; The run; Red, undefined, aborted)
- `modules/github-issues.md` (Example label schema)
- `modules/telemetry.md` (The KPI cockpit)
- `commands/prime.md`, `commands/report.md`, `commands/steward.md` (Loop; Housekeeping)

**Update.**
- Neue, optionale Konfiguration: der Block `steering` im Mandat. Ohne ihn ändert sich an dispatch nichts.
- **Mit `steering.tracks`** braucht jeder erste Start `--track <name>`: das Steward-Overlay und Skripte, die `dispatch.py start` oder `queue add` aufrufen, nachziehen; laufende Arbeit mit `dispatch.py track --issue N --track <name>` zuordnen.
- Ein Bericht unter einem Namen, der kein Branch ist, endet jetzt mit 2.
- `outcomes` macht mehr `gh`-Aufrufe (einige Seiten je Lauf); bei einem großen Repository kann ein Lauf mit `complete: false` enden.

Details: [Plan v2.96](docs/analysis/2026-11-13-v2.96.md), [Plan v2.97](docs/analysis/2026-11-13-v2.97.md) #411 #412 #413 #414 #415 #416 #417

## v2.95.0 — Ein Abbruch durch Last ist kein Befund über einen Passagier · 2026-11-11

**Warum.**
- In Kenni kosteten rote Züge 37 % der Zug-Minuten, 971 ihrer 1.196 Minuten in Wiederholung und Suche (Prozess-Audit, PR #407).
- Zug 0519 war ein Last-Timeout in einem Test mit 10-s-Budget bei Load 8,2; die Basis allein war grün, trotzdem dauerte die Suche nach dem Verursacher fast drei Stunden.
- Heute endet eine belegt bleibende Lane oder ein Projekt-Watchdog als gewöhnliches Rot. Unter `make -k` wird ein Exit 75 zu make Exit 2. Der Zug sucht dann und setzt einen Passagier ab, der nichts verursacht hat.

**Was sich ändert.**
- **Ein Marker, den der Zug setzt und liest.** Für jeden Suite-Lauf legt der Zug unter `<git-common-dir>/process-train/suite-abort/` eine leere Datei an und gibt ihren Pfad als `PROCESS_SUITE_ABORT` weiter, nur an Suite-Läufe und Proben der Vorab-Prüfung, nie an Gates, Preflight, Deploy oder Push. Ein Werkzeug, das einen Lauf wegen Last oder Zeitlimit abbricht, hängt eine Zeile an. `lane.py` tut das, wenn eine Lane belegt bleibt.
- **Ein abgebrochener Lauf beschuldigt niemanden.** Ein Exit ≠ 0 mit Marker-Zeile oder ein Exit 75 ganz oben ist ein Abbruch.
  - Der Zug wartet, bis die Last unter der Zahl der CPUs liegt (höchstens 600 s), und wiederholt den Lauf einmal auf einem neu gebauten Baum.
  - Bricht auch die Wiederholung ab, entscheidet ein frischer Basis-Lauf. Nach grüner Basis läuft der Lauf noch einmal: Sein Grün oder Rot gilt, eine inzwischen vorbeigezogene Last beschuldigt also niemanden. Erst wenn er wieder abbricht, zählt er als rot; ein Test, der bei jedem Lauf hängt, wird so gefunden und sein Passagier abgesetzt. Bei roter Basis endet die Runde als `base-red`. Bricht auch die Basis ab, endet die Runde als `suite-aborted`, Ergebnis `environment`: niemand beschuldigt, nichts gemergt.
  - Ein abgebrochener Lauf füttert nie den Merker für grüne Läufe, ein Merge-Zertifikat oder den Baum-Cache. Eine Probe der Vorab-Prüfung, die abbricht, steigt ungeprüft ein.
- **Meldungen.** Passagiere, die früher im selben Zug wegen echtem Rot abgesetzt wurden, werden bei jedem Stopp wegen der Umgebung und bei roter Basis gemeldet; ein Passagier, der nur einen Konflikt hatte, nicht.
- **Telemetrie.** `red_path="suite-aborted"`, Lauf-Art `retry_abort`, `rounds[].aborts` mit Grund, Wartezeit und wie das Warten endete. `train-phases` nennt Suite-Abbrüche getrennt vom roten Preflight und zählt Züge in Folge, die an derselben Art und demselben Gegenstand stoppten (die ersten zwei Wörter der Zeile).
- **Unverändert:** Ohne Marker und ohne Exit 75 ganz oben entscheidet der Zug wie bisher. Ein grüner Lauf bleibt grün.

**Wirkung.**
- Eine Lastspitze oder eine belegte Lane kostet eine Wiederholung und höchstens eine frische Basis und einen weiteren Lauf, statt einer Suche über alle Passagiere und eines falschen Absetzens.

**Geänderte Abschnitte.**
- `train.md` (The run; Red, undefined, aborted (neu))
- `testing.md` (Unmeasurable is not red)

**Update.**
- Reines Update. Kein neuer Konfigurationsschlüssel.
- Für Projekte:
  - Eine belegt bleibende Lane endet jetzt als Abbruch, nicht als Rot, auch unter `make -k`.
  - Ein Projekt-Watchdog meldet einen Abbruch, indem er eine Zeile an `$PROCESS_SUITE_ABORT` anhängt (`O_APPEND`, ohne `O_CREAT`).
  - Verschachtelte Läufe und Tests, die absichtlich einen Abbruch auslösen, sollen ohne die Variable laufen; sonst kostet ein echtes Rot zusätzliche Läufe.
  - Ein Exit 75 ganz oben in der Suite ist ein Abbruch.

Details: [Plan](docs/analysis/2026-11-10-v2.95.md) PR #407

## v2.94.0 — Weniger Wiederholung im Durchlauf; Messwerte, die Werkzeuge schreiben · 2026-11-10

**Warum.**
- Ein Prozess-Audit von Template und Kennis Historie (PR #407) zeigte: Eine Arbeit läuft mehrmals durch dieselben Prüfungen auf unverändertem Inhalt, und Texte laden zu Review-Runden ein, die der Code nicht verlangt.
  - `finish` sagte, ein Rebase verwerfe Review-Digests; die gibt es seit v2.53 nicht mehr, ein sauberer Rebase hält das Review.
  - `workflow.md` archivierte den Plan vor dem Bundle, die übrigen Regeln nach dem Pass.
  - Der `finish`-Tail nannte `publish_and_prune`-Schritte für Specs fremder Branches.
  - Plan-Review-Bundles fuhren den vollen Gate-Runner, obwohl der Plan-Reviewer keinen Code liest.
- Merge-Prüfungen waren nur im Push-Hook hart. `finish` und der Zug fanden ein solches Rot erst, wenn der Push abgelehnt wurde.
- Für Entscheidungen über den Prozess fehlten Daten, die kein Werkzeug schrieb: Kosten je Phase, Größe beim ersten Review, Regressionen, wer einen Befund fand.
- Owner-Entscheidung 2026-11-10: Das Template ist bis 2026-12-08 eingefroren, keine neuen Regeln, Gates oder Pflichtzeilen. Dieses Release entfernt nur Aufwand, korrigiert Text und ergänzt Messwerte, die Werkzeuge schreiben.

**Was sich ändert.**
- **Texte.**
  - Der Rebase-Text in `finish` (vier Stellen) und in `releases.md`: Ein sauber anwendbarer Rebase hält das Review; eine Konfliktlösung braucht eine neue Runde.
  - `workflow.md` und `commits.md`: Der Plan wird nach dem Review-Pass archiviert, in einem eigenen Commit.
  - `MAINTAINING.md` hält das Einfrieren fest.
  - `test_select`: Ein Stack, der über seinen `select`-Befehl auswählt, meldet Quelldateien ohne `map`-Eintrag nicht mehr als „skipped here“ (Kenni #2954).
- **`finish`.**
  - Der Tail nennt nur die eigenen Specs; ohne Fork-Punkt alle, mit „range unknown“.
  - `/finish` beginnt mit `finish.py --apply` (ohne Zug: `--apply --tests`); der getrennte Vorschau-Lauf entfällt. `--apply` druckt die `publish_and_prune`-Zeilen der eigenen Specs.
  - Ohne Remote übernimmt der lokale Merge das Gate-Ergebnis, das `check()` im selben Prozess auf demselben HEAD, mit sauberem Baum und demselben Ziel sah.
- **Merge-Ziel für die Gates.** `finish` und der Zug übergeben `PROCESS_PUSH_TARGETS` an den Gate-Runner, Merge-Prüfungen blockieren dort also vor dem Push. Für seine Basis und einen Baum gleich der Basis, die nie gepusht werden, übergibt der Zug keines. Ein Merge-Rot geht jetzt durch die Suche des Zugs nach dem Verursacher statt in einen abgelehnten Push. Der Merge-Hook fährt seine Gates weiter (kein Merker in diesem Release).
- **Plan-Review-Bundles ohne Preflight.** `/plan` lässt die Gates nach dem Plan-Commit laufen, vor dem Bundle.
- **`/speckit-analyze` und `/speckit-converge` sind auf jedem Tier optional.** Hinter ihnen als Tier-3-Schritten stand kein Vorfall und keine Prüfung.
- **Messwerte, die Werkzeuge schreiben oder Leser berechnen, nie ein Agent:**
  - `SIZE work=<id> round=<r> lines=<n> files=<n>`: attest schreibt sie neben jede REVIEW-Zeile eines Code-Reviews, die geänderten Zeilen des Branches ohne Tests, Buchhaltung, Lockfiles und Changelogs. Die REVIEW-Zeile selbst bleibt unverändert. Der Kopf des Bundles zeigt dieselbe Zahl. Noch rechnet kein Leser damit.
  - `COST work=<issue> phase=<p> wall_seconds=<n> tokens=<n>|- [not-measured: <reason>]`: `finish --apply` schreibt je Phase eine Zeile in einem eigenen Commit, `docs: record cost — #<issue>`, direkt vor dem Archiv-Commit. Der Phasen-Verlauf hält jetzt die Phasenstarts. Keine Zeile ohne Dispatch-Record, ohne Issue im Branch-Namen oder ohne Fork-Punkt. `process_kpis.py cost` liest die Zeilen.
  - Verdacht auf Regression in `process_kpis.py works --window`: Für jeden Fix-Commit nennt `git blame` am Elternteil den Merge, der die geänderten Zeilen schrieb. Eine Zeile aus dem Merge einer früheren Arbeit ist ein Verdacht auf deren Regression; Review-Fixes, spätere Phasen desselben Issues, Lockfiles und Changelogs nicht. Getrennt von `Regression-of:`-Trailern gezählt. Es wird nichts geschrieben.
  - Ein Befund ohne `by=` übernimmt in `rounds` und `coverage` die Modell-Familie der einzigen REVIEW-Zeile seiner Runde, getrennt von `by=` aus dem Report ausgewiesen.

**Wirkung.**
- Weniger Gate-Läufe je Arbeit: keiner für ein Plan-Review-Bundle, einer weniger in `finish`, und ein Merge-Rot fällt vor dem Push auf.
- Weniger Review-Runden durch veraltete Texte.
- Die Historie des Projekts trägt ab jetzt Kosten je Phase, Größe je Review-Runde und eine Regressionszählung, ohne dass ein Agent eine Zeile schreibt.

**Geänderte Abschnitte.**
- `commits.md` (Merging)
- `journal-state-plans.md` (Journal; Retention — growth is unbounded by design)
- `releases.md` (Updating the process template)
- `workflow.md` (Plan; Review)
- `speckit.md` (Setup (once per repo, after the copier render); The Tier 2+ flow)
- `telemetry.md` (The KPI cockpit)
- `/finish`, `/plan`

**Update.**
- Reines Update. Kein neuer Konfigurationsschlüssel, keine neue Zeile für Agenten.
- Für Projekte:
  - Neue Journal-Zeilen `SIZE` und `COST`, nur mit dem Modul `telemetry`; die Kompaktierung behält sie.
  - Ein zusätzlicher Commit `docs: record cost — #<issue>` vor dem Archiv-Commit von `finish --apply`.
  - `phases/<issue>.json` trägt `starts`.
  - Merge-Prüfungen blockieren in `finish` und im Zug statt erst am Push.
  - `/finish` beginnt mit `--apply`.

Details: [Plan](docs/analysis/2026-11-10-v2.94.md) PR #407

## v2.93.0 — Stabile AC-Kennungen; ein Design-GO nur mit voller Abdeckung · 2026-11-09

**Warum.**
- Die ID eines Akzeptanzkriteriums war nur je Story eindeutig. Ein gelöschtes Item hinterließ eine Lücke, die `--assign-ids` wieder füllte, und wer Text nach oben schob, nummerierte still um. Ein Plan, der `NAV-US-003#AC19` zitiert, konnte dann ein anderes Item meinen, und `attest` las dieses `AC19` als Kriterium der Arbeit (#404 I4).
- Eine Design-Runde erreichte GO, ohne dass jemand prüfte, ob jedes sichtbare Akzeptanzkriterium einen Design-Zustand oder eine Owner-Entscheidung hat. Nichts listete die Zustände, Viewports und Themes der Runde, „abgedeckt“ war eine Behauptung in der Review-Datei (#404 B).
- Die unausgefüllte Auswahl `GO | GO with conditions | NO GO` der Review-Vorlage galt als GO.

**Was sich ändert.**
- **Stabile IDs, verglichen am Fork-Punkt** (#404 I4).
  - Ein gelöschtes Item kommt in die Liste `retired` der Story, wahlweise mit `split_into` für seine Nachfolger. Eine zurückgezogene ID wird nie wieder vergeben.
  - Der Checker liest die Registry am Fork-Punkt (`merge_base`) und prüft jede Story, die dort und heute existiert:
    - eine Basis-ID verschwindet nicht ohne `retired`;
    - eine neue ID ist höher als jede Basis-ID;
    - der Text eines Items wandert nicht auf eine andere ID.
  - Ohne Basis (dort noch keine Registry, eine unlesbare oder ungültige Basis-Konfiguration, ein Symlink oder ein Blob ohne UTF-8, ein flacher Klon, Criss-Cross, die Integrationsbasis selbst) gibt der Checker einen Hinweis, nie einen Fehler und nie ein stilles OK.
  - Verweise `<Story>#AC<n>` müssen auf ein vorhandenes Item zeigen. Ein Verweis auf eine zurückgezogene ID mit `split_into` ist ein Hinweis.
  - `--assign-ids` zählt vom Maximum aus, die Basis eingeschlossen, und vergibt nie eine ID, die die Basis hatte.
  - `stable_ids: false` in `feature-registry.json` schaltet den Vergleich ab. Es gilt nur, wenn Basis und Branch beide false sagen; ein Branch hebt die Pflicht nicht für sich selbst auf.
- **`attest` liest `NAV-US-003#AC19` als Registry-Verweis, nicht als Plan-Kriterium.** Ein eigenes `AC-19` und ein bloßes `AC19` zählen weiter.
- **Design-Runden listen ihre Zustände** (#404 B).
  - Ein Runden-Ordner trägt `states.json`: Plattformen, Stories, Viewports, Themes, Varianten, die Elementkarte (jedes Element mit einem Owner und optionaler Rolle) und die Ansichten mit ihren Zuständen. `not_applicable` nimmt Katalog-Zustände mit Grund auf.
  - `state_catalogue` im Registry-Eintrag nennt die Zustände, die jede Ansicht beantworten muss. Der Katalog ist die Vereinigung von Basis und Branch; ein Push streicht keinen Zustand für sein eigenes GO.
  - Die Pflicht beginnt, wenn ein Push die Runde berührt: eine neue Referenz, `draft` → `accepted`, ein geänderter Review-Pfad, ein geändertes Siegel oder eine geänderte Review-Datei, eine neue Eintragsdatei.
  - Eine akzeptierte, versiegelte Runde wird nur hart geprüft, wenn der Push sie berührt. Änderungen an Registry oder Katalog an anderer Stelle geben Hinweise; das Aufräumen von Stories macht fremde Pushes nie rot.
- **Anker und berechnete Abdeckung.**
  - `design` eines Items trägt Anker `<runde>/<ansicht>#<zustand>`. Der Registry-Checker prüft sie, wenn das Modul Design-Contracts aktiv ist.
  - Sichtbar für eine Runde ist ein Item ohne `owned_by`, dessen Plattformen die der Runde treffen. Abgedeckt ist es durch einen Anker oder eine Owner-Entscheidung mit ID: `DECISION <datum> owner <ID>: change|drop <Story>#AC<n> — <Grund>`. Im Vertrag zählt eine Entscheidung nur an ihre Runde gebunden (`owner <runde>/<ID>`).
  - Ein `accepted`-Eintrag mit GO, dessen Runde ein sichtbares Item ohne Abdeckung hat, ist ein Fehler, der jedes Item nennt.
  - Gegenüber dem Fork-Punkt verlorene Abdeckung ist ein Fehler für ein Item, das an beiden Enden existiert und sichtbar ist. Gelöschte Stories und zurückgezogene Items zählen nicht.
  - `check_design_contracts.py --coverage <surface>` druckt die Tabelle, das Review-Bundle zeigt sie.
- **Entscheidungszeilen.** Eine unausgefüllte Auswahl (`GO | GO with conditions | NO GO`, `GO / NO GO`, `GO or NO GO`) ist keine Entscheidung. Eine Tabelle nach der Zeile verdeckt sie nicht. Entscheidungen in HTML-Kommentaren und Gründe, die Platzhalter geblieben sind (`<reason>`, `TODO`, `…`), entscheiden nichts.

**Wirkung.**
- Ein Verweis auf ein Akzeptanzkriterium meint über Releases hinweg dasselbe Item, und ein Umnummerieren zeigt sich im Gate.
- Ein Design-GO sagt in einer berechneten Tabelle, welche Items es abdeckt und warum.

**Geänderte Abschnitte.**
- `feature-registry.md` (Acceptance items; Writing rule and split rule; Stable ids (neu); Configuration; Migration; Hard vs. best-effort (no false-green))
- `design-contracts.md` (The registry entry; Hard vs. best-effort (no false-green); The round's state list and element map (neu); Coverage — computed, and a GO only with all of it (neu); Seed)
- `round-README.md` (Contents; states.json — state list and element map (neu); Workflow of a round)
- `surface-contract.md` (9. Decisions)
- `independent-review.md`

**Update.**
- Projekte, die Akzeptanzkriterien löschen, führen sie in `retired` oder setzen `"stable_ids": false` in `feature-registry.json`. Die Einstellung wirkt erst nach dem Merge des Updates, weil sie an der Basis gelesen wird.
- Eine Design-Runde, die ein Push berührt, braucht `states.json` im Ordner; `templates/states.example.json` zeigt die Form. Owner-Entscheidungen zu Items tragen eine ID, Items tragen `design`-Anker.

Details: [Plan](docs/analysis/2026-11-09-v2.93.md) #404

## v2.92.0 — Ein Registry-Checker für Template und Projekt; Tokens aus Claude-Code-Transkripten · 2026-11-09

**Warum.**
- Downstream lief neben dem Checker des Templates ein eigener Feature-Registry-Checker des Projekts. Er hatte ein anderes Layout, eine andere Story-Form mit Status und Tests je Plattform. Die 1714 Akzeptanzkriterien waren bloße Strings, und verwiesen wurde auf sie über ihre Position (#404).
- Token-Kosten wurden nie gemessen. Der Glob `transcripts` konnte Claude Codes Projektverzeichnis nicht adressieren, also sagten `cost --issue`, `models` und `finish` „not measured“ (#403).

**Was sich ändert.**
- **Konfigurierbarer Registry-Checker** (#404 Teil A, Owner-Entscheidung).
  - `docs/process/feature-registry.json` trägt die Template-Vorgaben, die Wahl des Projekts steht in `docs/process/feature-registry.local.json`. Ohne lokale Datei verhält sich der Checker wie bisher, bis auf die Item-IDs unten.
  - Das Layout `capabilities` sieht ein Verzeichnis je Fähigkeit vor, mit Kopfdatei `_capability.json`, die das ID-`prefix` trägt, und einer Datei je Story.
  - Konfigurierbar sind:
    - ID-Muster;
    - Pflichtfelder der Story;
    - Plattformen (`surfaces`) und gemeinsame Beleg-Schichten;
    - `tests` oder `test_mapping` je Plattform;
    - eine Issue-Liste;
    - ein optionaler Story-Status;
    - Wurzeln für Test-Verweise;
    - `planned:`-Platzhalter;
    - abgeschaffte Felder.
  - Unbekannte Konfigurationsschlüssel sind ein Fehler.
  - Beide Konfigurationsdateien gelten als Gate-Code.
- **Akzeptanzkriterien tragen eine `id`** (`AC<n>`, eindeutig je Story; Verweise lauten `<Story>#AC<n>`). Optionale Item-Felder werden geprüft, wo sie stehen:
  - `surfaces`;
  - `state` (`proven`/`target`, auch je Plattform; ein Ziel braucht ein `issue`);
  - `tests` je Plattform;
  - `owned_by` für Verhalten, das eine gemeinsame Schicht wie das Backend für alle Plattformen belegt.

  Ein Item ohne jede Plattform hat eine implizite.
- **Test-Verweise:** Die Datei muss existieren. Ein `::node` wird je Segment geprüft (AST bei Python, sonst als Teilstring), standardmäßig als Hinweis, mit `node_check: hard` als Fehler. Ein `planned:`-Platzhalter ist nie ein Beleg.
- **Ein Lader für alle Leser.** Die Gates Product-Frame, Issues und Plan-Structure lesen die Registry über das neue Kernmodul `registry_config.py`.
  - Der Issues-Gate prüft die Existenz mit gebündelten GraphQL-Anfragen statt einem `gh`-Aufruf je Verweis.
  - Seine Regel „done braucht ein Issue“, die keine Konfiguration mehr erreichte, entfällt.
  - Der Plan-Structure-Gate nimmt das Story-Muster nur dann aus der Registry, wenn die lokale Registry-Datei an der Integrationsbasis existiert.
- **Migration:** `check_feature_registry.py --assign-ids [--write]` nummeriert Items nach ihrer Position, nimmt bei einer Kollision die nächste freie Nummer, meldet nicht konforme IDs und erhält die Formatierung der Dateien.
- **Tokens aus Claude Code** (#403).
  - Der Platzhalter `{worktree_slug}` folgt der Regel, nach der Claude Code sein Projektverzeichnis benennt; empfohlen ist `~/.claude/projects/{worktree_slug}/**/*.jsonl`.
  - Eine Sitzungsdatei zählt nur, wenn ihr `cwd` der Worktree ist, und ihre Subagent-Dateien zählen mit ihr.
  - Die Phasen-Historie hält Zeitfenster je Issue und Branch, damit alle Phasen eines Issues zählen, auch nachdem die Kette die Sitzung gestoppt hat. Ein wiederverwendeter Branch-Name, ein wiedereröffnetes Issue und zwei Issues im Wechsel auf einem Branch werden richtig zugeordnet.
  - Ein Besitzer, `dispatch.token_reason`, nennt den Grund für fehlende Tokens: `not-configured`, `no-record`, `no-files`, `remote` oder `partial`.
- **Testhinweise:** Ein Fake liefert das echte Wire-Format seines Produzenten, samt Zeitzone; zeitabhängige Suiten laufen nicht in UTC; Fehlerpfade werden auch aus späteren Zuständen getestet.
- **Probe-Build:** Ein billiger Bau aus dem Design-Paket allein, vor dem Einfrieren, findet die Stellen, an denen ein Implementierer improvisieren müsste.

**Wirkung.**
- Das Projekt kann seinen eigenen Checker ablösen und behält nur seine Projektregeln. Auf der echten Registry des Projekts findet der Checker genau die 1714 Items ohne ID, und `--assign-ids --write` migriert sie.
- Token-Kosten je Issue werden für Claude-Code-Sitzungen messbar.

**Geänderte Abschnitte.**
- `feature-registry.md` (neu geschrieben: Proven behaviour and addressable targets — not a work log; Acceptance items; Writing rule and split rule; Test refs; Configuration; Overlay: the project's choices; Migration)
- `github-issues.md` (Prerequisites (optional); The issue field)
- `telemetry.md` (The KPI cockpit)
- `testing.md` (What earns a test beyond the happy path)
- `design-contracts.md` (Probe build — a completeness check before the freeze)
- `workflow.md` (Spike)
- `journal-state-plans.md` (Plans)
- `overlays.md` (Where an overlay lives)

**Update.**
- Projekte mit Akzeptanzkriterien ohne `id` führen einmal `python scripts/process/check_feature_registry.py --assign-ids --write` aus.
- Items, die schon `surfaces` oder `tests` tragen, brauchen die `surfaces` des Projekts in `feature-registry.local.json`.
- Für die Token-Messung `"transcripts": "~/.claude/projects/{worktree_slug}/**/*.jsonl"` in `model-policy.local.json` setzen; mit `CLAUDE_CONFIG_DIR` den dortigen Pfad.

Details: [Plan](docs/analysis/2026-11-09-v2.92.md) #404 #403

## v2.91.0 — Der Zug plant schneller und sagt, wer warum zurückbleibt · 2026-11-04

**Warum.** Downstream, bei 603 Branches und 247 Journal-Shards:
- `train plan` und jeder Zug-Start brauchten über 16 Minuten (#398).
- Branches blieben ohne Grund in der Ausgabe von `run` zurück (#399).

Auf einem synthetischen Repo derselben Form (600 Branches, 250 Pläne) brauchte `plan` 44 s, davon 94 % für den Start von 14.625 git-Prozessen.

**Was sich ändert.**
- **Die Planung liest weniger.**
  - Branches, die schon in der Basis gemergt sind, sortiert ein einziges `for-each-ref --merged` vor jedem Diff aus; `plan --json` zählt sie in `no_lead`.
  - Record-Texte werden je Blob einmal mit einem `cat-file --batch` gelesen und je Prozess behalten, für den Arbeitsbaum nie.
  - Die Konflikthinweise von `plan` kommen aus einem `merge-tree --stdin` für alle Paare; ein älteres git prüft wie bisher Paar für Paar.
  - Zwei Kandidaten ohne gemeinsamen Commit jenseits der Basis kosten kein `merge-base`.
  - Die Dispatch-Zuordnung wird je Planung einmal gelesen.
  - Die Familien-Regel wird am Snapshot der Basis gelesen.
- **Wer zurückbleibt, und warum.**
  - Jeder `run` druckt die Gründe aller Kandidaten, die nicht einsteigen, in den Worten von `plan`, dazu eine Zeile für die Branches ohne Vorsprung. Das gilt, ob der Lauf abfährt, hält oder nichts zu tun hat.
  - Ein abfahrender Lauf schreibt die Zeilen vor dem ersten Build in sein Log.
  - Ein haltender Lauf überschreibt `<git-common-dir>/process-train/last-hold.txt`.
- **Die Planungszeit wird gemessen:** eine Phase `plan` in `phases.jsonl` und in `process_kpis.py train-phases`.
- **Zwei bewusste Urteilsänderungen, beide strenger oder neutral:**
  - Ein unlesbarer Plan-Diff eines schon gemergten Branches blockiert die anderen Kandidaten nicht mehr.
  - In einem seltenen Fall zählen zwei Pläne als zwei: Die Basis-Historie enthält einen Merge, und eine Seite hat den Plan gelöscht und neu angelegt.

**Wirkung.** `plan` auf dem synthetischen Repo: 43,6 s → 9,2 s, bei gleichen Kandidaten und Urteilen. Ein Steward sieht in jedem `run`, warum ein Branch nicht eingestiegen ist.

**Geänderte Abschnitte.**
- `train.md` (Departure — a number, not a judgment; The run)

**Update.** Reines Update. Alte Zeilen in `phases.jsonl` ohne `plan` bleiben lesbar; der Median der Planung zählt nur Zeilen, die sie tragen.

Details: [Plan](docs/analysis/2026-11-04-v2.91.md) #398 #399

## v2.90.0 — Der Zug bleibt bei dem, was er geprüft hat · 2026-11-04

**Warum.** Downstream an einem Tag:
- Ein Zug beschuldigte einen Passagier, der mit dem roten Test nichts zu tun hatte. Der Fix eines anderen Passagiers kam während des Laufs, die Bisect-Proben enthielten ihn schon, der rote Baum nicht (#391).
- Ein Hold, der im Lauf gesetzt wurde, kam vor dem Push nicht mehr an (#335), und der Tower zeigte einen Hold nicht, den der Zug sah (#336).
- `dispatch say` ließ seinen Text unabgeschickt im Eingabefeld stehen (#390).
- Ein entfernter Quick-Lauf konnte auf einem Branch, der nicht nach seiner Issue heißt, nicht attestieren (#384).
- attest zählte die Runden nach einer ersetzten Block-Runde falsch. Ein Pass stand gleichauf mit einem Block, und ein Merge-Push blieb gesperrt (#397).

**Was sich ändert.**
- **Ein Schnappschuss beim Boarden.** Der Zug liest die SHAs aller Branches und der Basis mit einem `for-each-ref`. Alles, was er als Inhalt liest, nutzt diese Commits: Diffs, Pläne, Review-Abdeckung und die Prüfung auf ein Template-Update. Ebenso jeder Build des Laufs, auch die Proben und der Neubau nach einem Drop. Die Identität eines Branches (Issues, eigene Pläne, `Closes`/`Refs`) liest er weiter nach Namen.
  - Ein Commit, der während des Laufs kommt, fährt mit einem späteren Zug.
  - Ein Branch, der sich seit dem Boarden bewegt hat, bleibt stehen: kein `done`, kein Aufräumen. Die Kopie auf origin wird nur mit einem Lease auf den geboardeten SHA gelöscht.
  - Nach einem Push nennt `done` die Issue wieder; vorher kam `log base..b` leer zurück.
- **Holds vor dem Push.** Der Zug liest die Reports vor dem Push neu. Ein Passagier, dessen Worker im Lauf `blocked` gemeldet hat, steigt aus, auch wenn danach eine Freigabe folgt, und ein darauf gestapelter Passagier mit ihm. Der Rest wird neu gebaut und geurteilt; die Phasenzeile nennt die Ausgestiegenen in `held`. Der Zug vergleicht Mengen von Reports, nie die Uhr eines anderen Hosts.
- **Ein Besitzer der Hold-Regel.** `tower.train_holds` gilt für den Zug und den Tower. Der neue Tower-Befund `train-hold` zeigt einen Hold, den ein späterer Report (`idle`, `planned`) verdeckt.
- **`dispatch say`** liest die aktuelle Eingabezeile von Claude Code: `❯` mit geschütztem Leerzeichen, und `>` wie bisher. Eine nummerierte Dialog-Option hält es nie für die Eingabezeile. Es tippt nur in eine lesbare, leere Zeile, sonst Exit 6 oder 7, und nichts ist getippt. Wird die Zeile nach dem Tippen unlesbar, löscht es den Text vor Enter.
- **Ein entfernter Quick-Start** braucht einen Branch namens `<issue>-…`, denn die entfernte Sitzung attestiert ihre Issue über den Branch-Namen.
- **attest** zählt die nächste Runde nach der höchsten Block-Runde, auch über Lücken.

**Wirkung.** Keine falsche Beschuldigung nach einem bewegten Passagier, kein Merge über einen frischen Hold, keine halb getippte Nachricht im Eingabefeld eines Workers.

**Geänderte Abschnitte.**
- `train.md` (The merge train — one full suite per batch; Boarding — computed, never claimed)
- `tower.md` (die Befundliste; der Abschnitt zu `say`)

**Update.** Reines Update. Entfernte Quick-Läufe brauchen einen Branch-Namen `<issue>-…`. Ein lokales `say_prompt` für die `❯`-Eingabezeile kann weg.

Details: [Plan](docs/analysis/2026-11-04-v2.90.md) #391 #335 #336 #390 #384 #397

## v2.89.0 — Eine schnelle Prüfung je Kandidat, bevor der Zug boardet · 2026-11-04

**Warum.** Downstream lief ein gemischter Zug 50 Minuten durch seine Merge-Suite und wurde an einem Test rot, der Sekunden braucht (ein Anker-Budget). Danach kamen Retry und voller Neustart. Nichts prüfte einen Kandidaten billig, bevor er einstieg (#386).

**Was sich ändert.**
- **`preboard` in `testing.local.json`** ist ein argv von Sekunden (`preboard_timeout`, Standard 120 s). `train.py run --preboard ""` schaltet die Prüfung für einen Lauf ab. Der Zug führt sie vor dem kombinierten Build aus:
  - **Zuerst auf der Basis.** Ist sie dort rot oder nicht ausführbar — ein kaputter Host, oder main selbst fällt durch —, wird niemand geprüft, und der Zug läuft wie ohne sie. Der Preflight bleibt, wo er war: auf dem ersten kombinierten Baum.
  - **Dann je Kandidat,** auf der Basis mit diesem Kandidaten gemergt. Den Baum baut `build_train` selbst, in einem zweiten Worktree; Pläne werden also wie im echten Merge archiviert.
  - **Zweimal rot** — beim zweiten Mal auf einem neu gebauten Baum — heißt: Der Kandidat steigt nicht ein und wird `blocked` gemeldet. Ein Kandidat mit Konflikt, Timeout oder nicht ausführbarer Prüfung steigt ein, im Log steht „not pre-checked“.
  - Bevor jemand gemeldet wird, prüft der Zug die Basis noch einmal und lässt den Preflight auf ihrem Baum laufen. Ein Host, der während der Prüfung bricht oder dem fehlt, was nur die Prüfung eines Kandidaten braucht, hält niemanden zurück.
  - Steigen alle aus, wird nichts gebaut, und der Lauf endet mit dem Ergebnis `preboard`.
- **Zeiten und Zahlen:** `phases.jsonl` trägt die Phase `preboard` (Sekunden) und `preboard_checks` (geprüft, ausgestiegen, nicht geprüft, Grund). `train-phases` druckt beides, damit eine Prüfung, die nie läuft, auffällt.

**Wirkung.** Ein Kandidat, der an einem Wächter von Sekunden scheitert, steigt vor der vollen Suite aus statt danach. Ein kaputter Wächter oder ein main, das an ihm scheitert, beschuldigt niemanden.

**Geänderte Abschnitte.**
- `train.md` (The merge train — one full suite per batch; The run)
- `testing.md` (Test economy — scoped inner loop, full merge boundary)

**Update.** Reines Update. Ohne `preboard` ändert sich nichts. Ein Wächter, der eine Projektumgebung braucht (`uv sync`, `npm install`), gehört nicht hierher; ein schneller Test gehört zuerst in die `pins` seines Stacks.

Details: [Plan](docs/analysis/2026-11-04-v2.89.md) #386

## v2.88.0 — Der rote Pfad des Zuges, gemessen · 2026-11-04

**Warum.** #378 schlug vor, nach einem roten Zug nur die roten Tests zu wiederholen: im Retry, auf der Basis und in jeder Bisect-Probe. Vier Plan-Runden haben diesen Teillauf blockiert. Seine Sicherheit wurde mit jeder Runde schwieriger, und die letzte Runde fand die Ersparnis unbelegt. Führt der Täter den roten Test selbst ein, fehlt dieser auf der Basis, und der Teillauf fällt auf die volle Suite zurück. Wie oft das so ist, hatte niemand gemessen. Der Owner hat entschieden: erst messen.

**Was sich ändert.**
- **Jeder Lauf des roten Pfads wird gezählt, je Runde.** Die `phases.jsonl`-Zeile des Zuges trägt `rounds`, mit einem Eintrag für die erste Runde und einem je Runde nach einem Drop. Jeder Eintrag hat `red_path`, wie die Runde endete: `green`, `flaky`, `gate-flaky`, `base-red`, `undefined`, `dropped:<branch>`, `none-survived`, `conflicts`, `environment`, `push-rejected` oder `aborted`. Dazu kommen `runs` je Art (`first`, `retry_gates`, `retry_failed`, `retry_full`, `base`, `probe`) mit Anzahl, Build- und Gates-Sekunden und, getrennt davon, Suite-Sekunden.
- **Rote Tests, nur lesend, aus pytests eigenem Protokoll.** Mit `red_ids` in `testing.local.json` liest der Zug nach einem in der Suite roten ersten Lauf die `lastfailed`-Datei jeder pytest-Stage. Jeder Eintrag nennt den Pfad der `lastfailed`-Datei, das pytest-`rootdir` und die Stage. Der Zug hält die roten Stages fest und je rotem Test, ob es ihn auf der Basis schon gab:
  - `true`: die Testdatei ist auf Basis und Bord gleich und definiert den Test selbst;
  - `false`: Datei oder Testfunktion sind neu;
  - `unknown`: alles andere.

  Ein Fehler beim Lesen kostet ein Feld, nie den Lauf.
- **`train-phases` druckt die Entscheidungszahl.** Je Art druckt es die Zahl der Läufe und den Median der Suite-Sekunden. Rote Runden sortiert es in fähig, nicht fähig oder unbestimmt, getrennt nach Flake- und Täter-Runden. Nur eine Täter-Runde kann für Basis und Bisect im Teillauf fähig sein. Die Ersparnis ist eine Obergrenze, denn die Kosten eines Teillaufs sind noch nicht gemessen.
- `train.md` („The red path, measured“) und `testing.md` („Red tests“) beschreiben beides.

**Wirkung.** Der Zug läuft wie bisher. Nach einigen Wochen Zügen sagen die Zahlen, ob ein Teillauf Suite-Zeit sparen würde und in wie vielen roten Runden.

**Geänderte Abschnitte.**
- `testing.md` (Testing — how to shape a suite; Test economy — scoped inner loop, full merge boundary)
- `train.md` (The merge train — one full suite per batch; The run)

**Update.** Reines Update. Wer die Zahlen beitragen will, setzt `red_ids` für die pytest-Stages. Die Merge-Suite muss den pytest-Cache anlassen (kein `-p no:cacheprovider`), und zwei pytest-Stages mit gemeinsamem rootdir brauchen je ein eigenes `cache_dir`.

Details: [Plan](docs/analysis/2026-11-04-v2.88.md) #378

## v2.87.0 — Weniger Leerlauf und Doppelarbeit im Zug · 2026-11-04

**Warum.** Der Steward downstream hat eine Woche Züge ausgewertet (28.10. bis 03.11.): 42 Läufe, 39 % der Zugminuten rot. Vier Ursachen hatten einen Hebel im Template. Ein Tier-1-Start lief durch den vollen Execute-Ablauf. Eine Sitzung wartete bis zu 155 Minuten an einem Freigabe-Prompt, ohne dass es jemand erfuhr. Ein Konflikt mit main fiel erst im Zug auf, nach dem letzten Review. Und ein Zug mit eigenem `--suite` ließ die Suite ein zweites Mal laufen, weil der Hook diesen Lauf nicht anerkannte (#376 #377 #379 #381).

**Was sich ändert.**
- **Ein Tier-0/1-Start ohne eigenen Plan läuft als Quick-Ablauf** (#376). `dispatch.py start --phase execute --tier 0|1` schickt `/quick` nur, wenn der Branch keinen eigenen Plan trägt, Spec-Kit-Pläne eingeschlossen, weder auf origin noch am HEAD einer lokalen Sitzung. Ein unerreichbares origin weist ab, statt als „kein Plan“ zu gelten. Ein Branch mit Plan führt diesen aus. Der Quick-Prompt endet mit einer Tier-1-Selbstprüfung per `attest.py`, einem Push und `report.py review-pass`. So gibt die Kette die Sitzung frei, und der Zug nimmt den Branch mit. Wächst der Umfang, meldet die Sitzung `blocked` mit „needs /plan“. `attest.py` akzeptiert die Issue, die dispatch auf den Branch gelegt hat, wie der Zug. So kann ein Quick-Lauf auf einem Branch, dessen Name nicht mit der Issue beginnt, seinen Pass schreiben; eine entfernte Sitzung auf so einem Branch kann das noch nicht (#384). Eine Spitze ohne Abzweig, etwa in einem flachen Klon, weist den Start ab, statt als „kein Plan“ zu gelten.
- **Ein tmux-Worker an einem Freigabe-Prompt weckt den Steward** (#377). Nach 10 stillen Minuten (`--prompt-minutes`, `PROCESS_PROMPT_MINUTES` oder `prompt_minutes` der Policy; ein ungültiger Wert wird abgewiesen) meldet der Tower `permission-prompt` (high). Der Befund nennt Sitzung, Minuten und Dialogzeile. `tower.py --wait --states prompt` weckt darauf. Erkannt wird mit dem Erkenner, den `dispatch say` schon nutzte, jetzt auch für `Allow …?` und `(y/n)`, über die letzten 15 Bildschirmzeilen. Ein `claude -p`-Lauf (detached) zeigt nie einen Prompt und bekommt den Befund nie. Der Shell-Form-Block jedes Worker-Prompts sagt zusätzlich: Gewartet wird mit einem Hintergrund-Job oder einer Prüfung je Aufruf, nie mit einer `until …; do sleep …; done`-Schleife.
- **Ein Code-Review startet nur auf einem Branch, der sich in main mergen lässt** (#379). `make_review_bundle.py` weist vor dem Gate-Preflight ab, wenn der Branch mit dem Integrationsref kollidiert. Die Ablehnung nennt Pfade und Abhilfe. Ein mit `--base` genannter Eltern-Branch wird als Ursache genannt. Ein Branch, den nur der Graph nahelegt, heißt Verdacht, mit beiden Abhilfen. Hat der Eltern-Branch den Konflikt schon gelöst, heißt es: auf ihn rebasen. Geprüft wird die Spitze, die die Review-Sitzung liest: die von origin oder die lokale, wo sie voraus ist. `dispatch.py start --phase review` und der Kettenschritt pushed → review fragen dasselbe, bevor eine Sitzung startet. Kann die Prüfung nicht laufen, heißt es „could not check“ mit Basis-SHA, und das gilt nie als sauber. Ein Plan-Review wird nicht geprüft.
- **`train.py plan` nennt Konflikte zwischen Kandidaten paarweise** als Hinweis (#379). Das gilt nur für Kandidaten, die mitfahren dürfen, im Text und additiv in `--json`. `train.py run` rechnet das nicht.
- **`train.py run --suite X` wird abgewiesen, wenn `merge_suite` gesetzt ist und `X.strip()` davon abweicht** (#381), nach derselben Regel wie `finish.py`. Gleich nach `strip` läuft `merge_suite` selbst. `--suite-differs-ok` erlaubt die Ausnahme für einen Passagier, der `merge_suite` ändert, und das Zug-Log hält sie fest.

**Wirkung.** Weniger rote Minuten: Kleine Fixes sparen den Plan-Zyklus, eine hängende Sitzung wird in Minuten gemeldet, ein Konflikt fällt vor dem letzten Review auf, und ein Zug zahlt seine Suite nicht mehr doppelt.

**Update.** Reines Update. Wer den Zug mit eigenem `--suite` aufruft, lässt es weg oder setzt es gleich `merge_suite`. Ein Start mit `--tier 0|1` auf einem Branch ohne Plan läuft jetzt als `/quick` statt `/execute`.

Details: [Plan](docs/analysis/2026-11-04-v2.87.md) #376 #377 #379 #381

## v2.86.0 — Wartung: nichts Fehlendes gilt als bestanden · 2026-11-04

**Warum.** Acht offene Fehler, jeder eine Prüfung, die im Fehlerfall durchließ, eine Zahl, die falsch maß, oder eine Suche, die das Falsche nahm — gegen die Regel, dass eine fehlende Prüfung nie als bestanden gilt.

**Was sich ändert.**
- **Plan-Struktur und UI-Check weisen einen Klon ohne Abzweigpunkt ab** (#302). Gibt es einen Integrationsref, aber der Abzweig des Branches ist nicht bestimmbar (flacher Klon, fehlende Historie), weist das Gate ab und nennt die Abhilfe — `git fetch --unshallow` bei einem flachen Klon —, statt nichts zu prüfen. Auf dem Integrationsbranch selbst oder ohne jeden Integrationsref bleibt es ein Hinweis.
- **testing_config lehnt `inf` und `nan` ab** für `lanes.<name>.wait` und `stacks.<name>.timeout` (#309).
- **attest liest einen JS/TS-Test in einer übersprungenen Suite als übersprungen** (#338): `describe.skip`, `.todo`, `.skip.each`, `xdescribe`, `context.skip`. Die umschließende Suite bestimmt die Klammerschachtelung, Strings, Kommentare und Regex-Literale sind ausgeblendet; eine nicht geschlossene übersprungene Suite gilt als übersprungen.
- **KPI-Rückfälle:** Das Fenster öffnet beim ersten Merge einer Work, wenn dieser keine eigene Train-Zeile hat; Host und Klon zählen gleich (#342).
- **KPI-Größe:** Bei ungelesener Git-Historie stehen die Bänder auf `unknown`, nicht auf 0 (#346).
- **Das Delta-Review-Bundle nimmt die Vorrunde derselben Work**, nie den Bericht einer Geschwister-Phase mit gleicher Issue-Nummer; ohne Vorrunde sagt es das (#345).
- **publish_and_prune weist vor dem Posten ab**, wenn das Lesen der Kommentare kein Inventar liefert, auch bei leerer Ausgabe mit Exit 0 (#347).
- **check_issues:** Ein Befund, der mit `origin=` neu formuliert wird — hinzugefügt oder geändert —, bleibt derselbe und schuldet kein neues `class=`/`at=` (#362).

**Wirkung.** Weniger stille Durchläufe und ehrliche Zahlen; die einzige neue Ablehnung ist ein Klon, der seinen Abzweig nicht nennen kann.

**Update.** Reines Update. Ein Push aus einem flachen Klon mit Integrationsref wird mit Abhilfe abgewiesen; die CI-Checkouts des Templates nutzen `fetch-depth: 0` und sind nicht betroffen.

Details: [Plan](docs/analysis/2026-11-04-v2.86.md) #302 #309 #338 #342 #345 #346 #347 #362

## v2.85.0 — Ein Host, der einen Stack nicht kann · 2026-11-03

**Warum.** Downstream kann ein Mac-Agent den Backend-Stack nicht ausführen; sein Preflight fällt dort durch. Jeder Branch-Push, der den Stack wählte, wurde abgewiesen, und der einzige Weg vorbei war `PROCESS_SKIP=tests` mit dem Wort des Owners — dreimal an einem Tag (#373, Kenni #2844). Der Skip schützte nichts, weil die Merge-Suite ohnehin im Zug auf dem Gate-Host läuft, und seine Protokollzeile trug keinen Grund.

**Was sich ändert.**
- Ein Stack darf einen eigenen `preflight` tragen. Exit 3 heißt „dieser Host kann den Stack nicht“, jeder andere Code ungleich 0 „der Host ist kaputt“.
- **Beim Branch-Push** lässt eine 3 den Stack **auf dem Gate-Host fällig**: Sein Selektor läuft nicht, die übrigen Stacks laufen, die Ausgabe nennt ihn. Nichts zählt als bestanden: kein Push-Zertifikat, kein Stempel.
- **Aufschieben darf nur ein Host-Check, den der Integrationsbranch hat.** Der `preflight` des Stacks muss dort unverändert stehen, sein argv muss mindestens eine Repo-Datei als eigenes Argument nennen, und jede solche Datei muss Byte für Byte der des Integrationsbranches gleichen, kein Symlink. `sh -c "…"` und `-m modul` schieben nie auf. Ein Branch erklärt seinen Stack nie selbst für untauglich.
- **Ein Merge schiebt nie auf.** Merge-Push (bevor ein Zertifikat zählt), Zug und `finish --tests` prüfen jeden Stack; jeder Code ungleich 0, auch 3, ist der Host — der Zug hält als „Umgebung“ und beschuldigt niemanden. `train.py --preflight ""` ersetzt nur den globalen Check.
- Der Check eines Stacks läuft nur, wenn die Änderung dem Stack Arbeit gibt; `preflight_timeout` gilt auch nur mit Stack-Preflights.
- **Jeder Skip braucht einen Grund.** `PROCESS_SKIP`, `SKIP=process-gates` von pre-commit und `--bypass NAME` eines Hooks verlangen `PROCESS_SKIP_REASON="<warum>"`; ohne wird der Push abgewiesen, mit steht er in der Protokollzeile. Eine dispatchte Sitzung wird wie bisher zuerst abgewiesen.

**Wirkung.** Ein Host, der einen Stack nicht kann, pusht seine Branches ohne Owner-Skip und kann sie trotzdem nicht mergen. Jeder verbleibende Skip nennt seinen Grund.

**Update.**
- Reines Update. Ohne Stack-`preflight` ist nur der Pflichtgrund neu: `PROCESS_SKIP_REASON` neben jeden Skip setzen.
- Zur Nutzung bekommt ein Stack einen Host-Check als committete Datei, die dort mit 3 endet, wo der Host den Stack nicht kann, etwa `"preflight": ["python3", "scripts/host_check.py"]`, und der landet zuerst auf main.

**Geänderte Abschnitte.**
- `testing.md` (One test path: A host that cannot run a stack; Skipping)
- `train.md` (Preflight des Zugs; Skipped gates)
- `git-hooks.md`

Details: [Plan](docs/analysis/2026-11-03-v2.85.md) #373

## v2.84.0 — Bilder und Notizen ohne Software-Kette; UI-Arbeit sagt, wie sie bedacht wurde · 2026-11-03

**Warum.** Zwei Anliegen des Owners. Erstens ließ ein Bild, eine Aufnahme oder eine Notiz die ganze Software-Kette laufen: eine Testsuite beim Merge-Push, `--tests` in `finish`. Diese Reibung hat einmal Agenten-Werkzeug in ein eigenes Repository getrieben (#366). Zweitens soll UI-Arbeit zeigen, dass Größen, Zustände, Navigation vor und zurück und die eigenen UI-Regeln des Projekts bedacht wurden. Eine Maschine beurteilt das nicht, aber bedacht muss es sein (#368). Beides sollte nach dem Inhalt greifen, nicht über einen Schalter je Projekt.

**Was sich ändert.**
- **Ruhige Ranges.** Ein Range, dessen Pfade alle Buchhaltung (`.process-work/`) oder **inert** sind, fährt die Gates und keine Suite, auch beim Merge-Push. `finish.py --apply` merged ihn ohne `--tests`, sagt das und schreibt kein Merge-Zertifikat. Das Zertifikat selbst bleibt unverändert.
- **Was inert ist.** Der Bereich `inert` in `testing.local.json` nennt, wo Medien und Notizen liegen. Inert ist ein Pfad nur, wenn alles gilt:
  - sein Typ ist Bild, Audio, Video, `pdf` oder Prosa (`md rst adoc`, nicht `txt`);
  - die Datei des Integrationsbranches nennt ihn — ein Branch erklärt sich nie selbst inert;
  - er ist nicht geschützt (Gate-Code, `docs/process/`, `.claude/`, `.github/`, `.specify/`, Copier-Antworten);
  - kein Stack-Glob, kein Pin-Ziel, kein `tests`-Verzeichnis und kein Map-Ziel deckt ihn.

  Jeder Zweifel ist Code. Eine Build-Datei, Konfiguration oder ein Lockfile ist nie inert.
- **`quiet.py [BASE..HEAD]`** druckt die Klasse jedes Pfads und endet nur bei einem ruhigen Range mit 0, für Projekte, deren eigener Pre-push-Hook über die Suite entscheidet.
- **`ui-check`**, ein neues Template-Gate in jedem Projekt, ohne Modul-Schalter:
  - Ein Tier-2+-Plan, den der Branch hinzufügt, beantwortet einen Block `ui-check:`, wenn er einen Design-Vertrag deklariert oder der Branch UI-Pfade ändert (`areas.ui` oder die `paths` einer Vertrags-Registry).
  - Eine Zeile pro Achse: board, viewports, themes, states, navigation, interaction, content extremes, accessibility, rules. `rules` nennt die UI-Regeldateien, gegen die geprüft wurde, den Wiederverwendungsentscheid und jede Abweichung; `rule_sources` einer Registry verlangt, dass eine davon zitiert wird.
  - Ein Plan, der UI nur mitträgt, schreibt `ui-check: n/a — <Grund>`; mit deklariertem Vertrag geht das nicht.
  - Das Gate prüft, dass die Fragen beantwortet sind, nie die Antworten. Review-Bundle und Digest zeigen jeden Block mit Zählern und jedes `n/a`.
- **Das Gate startet beobachtend.** Template-Gates auf der Liste `OBSERVE_FIRST` des Runners starten, als wäre ihr erster Eintrag `shadow --observe`, in `gate_modes.fold`. `gate_modes.py restore ui-check` schaltet es scharf. Ein Projekt-Gate gleichen Namens behält seinen Modus; es zu entfernen, braucht einen Eintrag (`gate-handover` ist bis dahin rot).
- **Gate-Modi.**
  - Der Sentinel setzt ein beobachtetes Gate bei einer gerissenen Leitplanke nicht mehr zurück; es hat nie blockiert, es gibt nichts zurückzurollen.
  - `--observe` gilt nur noch für ein Gate, das nie blockiert hat. Nach einem `restore` oder einem früheren Eintrag zählt es als normales `shadow`, und das CLI lehnt es ab, auch für Template-Gates, die von Anfang an blockierten.

**Wirkung.** Ein Bild oder eine Notiz landet mit den Gates und ohne Suite. UI-Pläne tragen eine kurze, strukturierte Auskunft, wie die UI bedacht wurde, und der Reviewer sieht jedes `n/a`.

**Update.**
- Reines Update. Ohne `areas.inert` ist die einzige Änderung in B, dass `finish` einen Range nur aus Buchhaltung ohne `--tests` merged.
- `ui-check` läuft in jedem Projekt, beobachtend, und schweigt ohne UI. Scharf schalten mit `gate_modes.py restore ui-check --reason …`, sobald die Branches in Arbeit gemerged sind.
- Ein Projekt mit eigenem Pre-push-Hook ruft `quiet.py` vor seiner Suite; ein `testing.local.json` nur mit `areas` genügt dafür.

**Geänderte Abschnitte.**
- `testing.md` (Inert changes — images and notes without the software chain; One test path; Areas)
- `commits.md` (Merging)
- `train.md` (Who pushes to main)
- `risk-tiers.md` (Tier 0)
- `optimization.md` (Gate-Modi: neues Gate, neues Template-Gate)
- `review-checklist.md` (Surfaces)
- `design-contracts.md` (UI check)
- `/plan`

Details: [Plan](docs/analysis/2026-11-03-v2.84.md) #366 #368; Folge-Issues #371 #372

## v2.83.0 — Gates nach dem Inhalt einer Änderung · 2026-11-03

**Warum.** Der Grundsatz des Owners: Gates greifen nach dem Inhalt einer Änderung. Ein UI-Lint hat einem reinen Backend-Push nichts zu sagen. Bisher ließen sich nur die eigenen Gates eines Projekts auf rohe Pfad-Globs beschränken. Ein gemeinsamer Begriff davon, welche Bereiche ein Projekt hat, fehlte, und die Zusammenfassung des Runners nannte übersprungene oder abgeschaltete Gates „passed“. Unabhängig davon verlangte attest ein fremdes Kriterium, wenn die Spec es als `#N/AC-x` zitierte, und empfahl genau die Schreibweise, die schon dastand (downstream #2840).

**Was sich ändert.**
- `testing.local.json` nennt die **Bereiche** des Projekts einmal, als Globs: `"areas": {"ui": [...], "ios": [...]}`. Eine leere Liste heißt „solchen Inhalt gibt es hier nicht“.
- Ein lokales Gate in `gates.local.json` darf die Bereiche nennen, für die es da ist (`"areas": ["ui"]`). Es läuft, wenn sein Bereich in der Änderung liegt, und wird sonst übersprungen, mit dem Grund im Event.
- Bereiche gelten als Vereinigung aus der Datei am Integrationsbranch und der im Checkout. Ein Branch kann einen Bereich erweitern, aber nie verengen, um sein eigenes Gate zu umgehen. Ein neuer Bereich und das Gate, das ihn nennt, können zusammen landen. Kann git die Pfade nicht nennen, oder ist die Datei im Checkout nicht lesbar, läuft das Gate.
- Die Zusammenfassung zählt übersprungene, ohne Blockade gescheiterte (shadow oder sampled) und per Modus nicht gelaufene Gates getrennt. Sie nennt sie nie „passed“. Ohne solche Gates bleibt der Wortlaut gleich.
- Eine Spec, die `#N/AC-x` zitiert, macht dieses Kriterium nicht mehr zum eigenen.

**Wirkung.** Die Prüfungen eines Projekts für sein Produkt laufen dort, wo sie greifen, und die Ausgabe sagt klar, was nicht lief.

**Update.** Reines Update. Ohne `areas` ändert sich nichts. Template-Gates sind Prozess-Gates und laufen weiter bei jedem Push.

**Geänderte Abschnitte.** `testing.md` (One test path, Areas — gates by what a change contains)

Details: [Plan](docs/analysis/2026-11-03-v2.83.md) #369 (teilweise) #366 #368 (nächstes Release)

## v2.82.0 — Läuft in einer abgeschotteten Sandbox · 2026-11-03

**Warum.** In einer Sandbox, die GitHub erreicht, aber nicht den Paket-Index, blieb der Prozess an zwei Stellen stehen. `specify init` schreibt die `/speckit-*`-Skills in das Skill-Verzeichnis des Agenten. Ein Projekt, das dieses Verzeichnis ignorierte, hat sie nie committet, ohne Warnung. Jedem frischen Klon fehlten deshalb die Befehle, und er brauchte das Spec-Kit-CLI, das die Sandbox verweigert (#363). Außerdem startete jedes Gate, das PyYAML deklariert, über `uv run`, auch wenn das System-Python es schon hatte. Ohne PyPI scheiterte uv. Der Gate-Runner sagte dann nur `FAILED gates: …`, und jeder Push wurde verweigert (#365). Ein Experiment in einem frischen Repo ohne Netz hat beides bestätigt.

**Was sich ändert.**
- Das Setup committet `.specify/` und die behaltenen Skills und nennt die Skills, die der Ablauf nutzt. Es zeigt die `.gitignore`-Form, die wirkt, wenn das Skill-Verzeichnis oder sein Elternverzeichnis ignoriert ist. Die drei entfernten Skills werden auch unter `.agents/skills` entfernt, als Skill und als Befehlsdatei.
- Das Gate `speckit` liest die Manifeste der installierten Integrationen und meldet:
  - Skills, die nie in HEAD committet wurden, mit der Ignore-Regel;
  - committete Skills, die im Checkout fehlen;
  - einen entfernten Skill, der zurück ist;
  - einen committeten Skill, den kein Manifest nennt.

  Es blockiert nie wegen eines Skills. Ungewöhnliche Manifest-Daten oder fehlendes Git ergeben „ungeprüft“.
- Ein Gate läuft mit dem aktuellen Python, wenn dieses die Deklaration des Gates nachweislich erfüllt: requires-python, jede Anforderung in passender Version und ein auffindbares Modul. Nur sonst geht es über uv. Der Gate-Runner selbst startet genauso.
- Ist ein Gate höchstwahrscheinlich nie gelaufen, weil uv oder ein Import scheiterte, nennt sein Abschnitt ein Startproblem statt eines Gate-Befunds. Das Gate bleibt rot.
- `SYSTEM-REQUIREMENTS.md` nennt den Weg ohne Paket-Index: Python ≥ 3.11 mit PyYAML 6 und Hooks über `install_hooks.py`. Ein eigener Pre-push-Hook ruft den Rahmen mit `python3` auf.

**Wirkung.** Mit committeten Skills und einem Python mit PyYAML laufen in einem Sandbox-Klon der Spec-Kit-Ablauf, alle Gates und der Push, ohne PyPI zu erreichen.

**Update.** Reines Update. Ein Projekt, dessen Spec-Kit-Skills nicht committet sind, sieht den neuen Hinweis und committet sie einmal; die `.gitignore` passt es an, wie das Setup zeigt. Ein Projekt mit eigenem Pre-push-Hook, der `uv run scripts/process/pre_push.py` oder `uv run scripts/process/gate_runner.py` ruft, stellt auf `python3` um, wo es ohne Paket-Index arbeiten muss.

**Geänderte Abschnitte.** `modules/speckit.md` (Setup, What the gate enforces), `testing.md` (One test path, Gates must survive a fresh checkout)

Details: [Plan](docs/analysis/2026-11-03-v2.82.md) #363 #364 #365

## v2.81.0 — Erst richtig messen · 2026-11-02

**Warum.** Zwei unabhängige Analysen, welche KPIs der Prozess je Schritt braucht (#356, #357), fanden, dass das Cockpit in einem echten Projekt falsch zählte. Es las nur die First-Parent-Kette von main: Nachdem main in einen Branch gemergt und auf ihn vorgespult worden war, fehlten in drei Wochen 109 von 168 Train-Merges, ohne Warnung. `losses` zeigte „high“ Konfidenz über 93 Issues ohne einen einzigen Wert, `cost` zählte eine Nachricht je Inhaltsblock, und Codex-Reviews konnten nicht sagen, woher ein Befund stammt. Leere Spalten nannten keinen Grund, sodass fehlende Projektkonfiguration wie eine Lücke im Template aussah. Die Plan-Regel aus v2.80.1 hatte keine Schwere und erreichte nur den Claude-Befehl (#351, Prüfung von v2.80.1).

**Was sich ändert.**
- Die Population folgt der zweiten Seite eines Merges ohne Marker, und jeder Bereich endet an allen früheren Ereignissen, sodass nichts doppelt zählt. Ein `finish`-Bereich summiert die Zeilen seiner Commits. Die Kopfzeile nennt die so gefundenen Ereignisse.
- `losses` nimmt die Konfidenz aus den Issues mit Wert; `cost` zählt eine Nachricht einmal.
- Codex-Befunde tragen `origin=` (`draft`, `fix`, `late`, oder keines, wenn der Reviewer es nicht sagen kann).
- Ein leerer Token- oder Nachfehlerwert nennt seinen Grund, zum Beispiel „transcripts not configured“ oder „no Regression-of trailer since the window's start — unmeasured, not zero“.
- `rounds` zeigt die Befolgung der geschuldeten Zeilen (ROOT-CAUSE, REPLAN, `kind=` bei Blockern), ab der Version, die die Pflicht eingeführt hat, am vom Review gesehenen Stand, und zeigt optionale Felder getrennt als Abdeckung. `baseline` und `works` zeigen den Anteil der Ausreißer an Runden und Zeilen, `baseline` die Revert-Quote, und `baseline --split-version vX.Y.Z` vergleicht Arbeiten nach der Version, die ihr erstes Review sah.
- Die Plan-Regel aus v2.80.1 steht jetzt in `workflow.md` für jedes Harness. Ein Fakt ohne Quelle und ein `[assumption]` bekommen eine Schwere: blockierend nur, wenn Code oder Vertrag dem widersprechen, worauf eine Entscheidung ruht, sonst minor.

**Wirkung.** Die Zahlen des Cockpits decken die ganze Historie ab und sagen, wo sie dünn sind; ob eine Regel befolgt wird und ob sie wirkt, wird messbar, bevor die nächste Regel kommt.

**Update.** Reines Update. Ein Projekt mit eigenem Codex-Review-Schema nimmt das optionale Feld `origin` auf oder lässt es weg; kein Gate verlangt es. Die Zahlen von `baseline`, `works`, `size` und `load` ändern sich, wo main je auf einen Branch vorgespult wurde, der main hineingemergt hatte; neue Läufe nur mit neuen vergleichen.

**Geänderte Abschnitte.** `review-checklist.md` (Completeness), `workflow.md` (Plan), `telemetry.md` (The KPI cockpit), Befehl `/plan`

Details: [Plan](docs/analysis/2026-11-02-v2.81.md) #360 #356 #357 #351

## v2.80.1 — Ein Plan nennt, worauf er baut · 2026-10-30

**Warum.** In einem nutzenden Projekt entstand ein Plan, bevor der API-Vertrag gelesen war, und übernahm die Nachricht einer anderen Agent-Session als Tatsache. Drei Endpunkte, die er hinzufügen wollte, standen schon im Vertrag. Regel 1 behandelte die Zusammenfassung eines Subagenten als Annahme, nicht aber die Aussage einer anderen Agent-Session, und `/plan` verlangte Belege nur für die Abnehmer einer Änderung, nicht für die Fakten, auf die der Plan baut (#351).

**Was sich ändert.**
- Regel 1: Die Aussage einer anderen Agent-Session (eine Peer-Nachricht, ein von einem Agenten geschriebener Issue-Kommentar, eine Übergabe) ist `[assumption]`, bis sie am beschriebenen Artefakt geprüft ist.
- `/plan`: Ein Tier-2+-Plan nennt, worauf er sich in bestehendem Code oder einem Vertrag stützt, mit Quelle (`path:line`, Vertragsabschnitt oder Befehl mit Ausgabe), oder markiert es als `[assumption]`; ein Plan, dessen Arbeit von einer API abhängt, nennt die gelesene Vertragsstelle. Kein neuer Abschnitt, kein Gate.
- Plan-Review: Ein Fakt, auf den der Plan baut, ohne Quelle und ohne `[assumption]` ist ein Befund, ebenso eine `[assumption]`, auf der eine Entscheidung ruht und die ein Lesen hätte klären können.

**Update.** Reines Update; keine Schritte.

**Geänderte Abschnitte.** `mandatory-rules.md` (Mandatory Rules), `review-checklist.md` (Review Checklist; Completeness), Befehl `/plan`

Details: #351

## v2.80.0 — Messen, wo der Prozess wächst, und dort schneiden, wo er kostet · 2026-10-28

**Warum.** Projekte werden mit wachsender Größe langsamer: Kenni deutlich, spkiam beginnt damit. Eine Analyse von acht Wochen Kenni (9.111 Commits, 281 Train-Merges) zeigte den Anteil reiner Prozess-Commits von etwa einem Drittel auf zwei Drittel steigen, und die Review-Runden mit der Größe einer Arbeit und der Zahl ihrer Stacks. Die Analyse lief von Hand, weil das KPI-Cockpit auf jedem Klon `works 0` zählte: Es nahm seine gemergten Arbeiten nur aus Daten des Hosts (#341). Kosten je Arbeit (#314), Wert je Runde (#318) und Durchrutscher je Tier (#320) waren offene Fragen ohne Zahlen. Unabhängig davon konnte Kennis `tidy.py --apply` die Spec-Verzeichnisse, die es veröffentlicht, nicht pushen: `plan-structure` prüfte ihre archivierten Pläne nach heutigen Regeln, und ein erneuter Lauf von `publish_and_prune` hätte 46 Pläne ein zweites Mal gepostet (#343).

**Was sich ändert.**
- Das Cockpit liest gemergte Arbeiten aus Git: Jeder Train-Merge (`train: merge <branch>`) und jeder `finish`-Archiv-Commit auf dem Integrationsbranch ist ein Merge-Ereignis; seine Issues kommen aus `Closes`/`Refs`-Zeilen, sonst aus den Plänen, die er trägt. Eine Arbeit ist eine Issue mit ihren Ereignissen (gestapelte Phasen summieren sich); Start ist die früheste Autorzeit, Ende das letzte Ereignis. Die Kopfzeile jedes Berichts nennt die Quelle der Menge, gemischte Bereiche, Merges mit Plänen, die Git nicht lesen konnte, unbekannte Bereiche, Arbeiten ohne Plan oder REVIEW-Zeile, Commits außerhalb jedes Merge-Bereichs und einen flachen Klon. Durchrutscher, Integrationsbranch und Prozessversion kommen aus `tower.integration_ref`; ein gescheitertes Git-Lesen ist unbekannt, nie null.
- `works` (neu, #314): je gemergter Arbeit eine Zeile — Tier, Art (`fix`, `change`, `template-update`), Plan- und Code-Runden, Durchlaufzeit, Sitzungszeit und Sitzungen je Modellfamilie, wo der Host sie hat, Produktzeilen; Median und p90 je Tier und Art.
- `rounds` ergänzt eine Tabelle je Rundennummer (1, 2, 3, ≥4), Code- und Plan-Reviews getrennt: Median der Blocker, Anteil der Arbeiten, die noch blockieren, Anteil der Blocks auf seit Runde 1 unveränderten Zeilen, Median der Kosten, wo der Host sie hat (#318).
- `baseline` ergänzt je Tier: gemergte Arbeiten, Durchrutscher über geschlossene Fenster (offene daneben), Median der Runden und Tokens; unter etwa 20 Arbeiten als `thin` markiert (#320).
- `load` (neu): Woche für Woche über die Merge-Ereignisse — Prozess- und Produktzeilen und ihr Verhältnis, Median der Prozessdateien je Merge, Merges ohne Produktdatei, die Zeilen außerhalb jedes Merge-Bereichs (Records eines Stewards direkt auf dem Integrationsbranch), der Trend.
- `size` (neu): Review-Runden nach Produktzeilen einer Arbeit (<200, 200–500, 500–1500, >1500) mit Runden je 100 Produktzeilen und Prozesszeilen je Produktzeile je Stufe; ein Stack gegen mehrere (Stacks aus `testing.local.json`); die Code-Dateien, die die meisten Arbeiten berührten; der Anteil der Produktzeilen auf Dateien, die nicht mehr existieren.
- `report` ruft `baseline`, `works`, `load` und `size` mit auf. `load` und `size` ordnen Pfade mit `tower.is_process_path` ein und kennzeichnen sich als Proxy.
- `/plan` empfiehlt, ohne Feld und ohne Gate: Ein Plan, der deutlich mehr als etwa 500 Produktzeilen erwartet, prüft eine Teilung in gestapelte Pläne entlang der Verträge; Arbeit über mehrere Stacks prüft, den Vertrag zuerst zu schneiden. Jede Teilung kostet einen festen Satz Prozess, und `size` zeigt im Projekt, ob sie sich lohnt. Ein offener Ansatz beginnt mit einem Wegwerf-Spike (kein Review, kein Merge; sein Ergebnis ist ein Plan). Die Größenwarnung von `/review` und `/brainstorm` verweisen darauf.
- `.process-work/.gitignore` ignoriert erzeugte Dateien unter `reviews/` (`*.log`, `*.jsonl`, `*.json`, `*.txt`, `*.gz`, `*.patch`, `*.diff`); Berichte (`*.md`) und Bilder bleiben versioniert.
- `plan-structure` behandelt einen Plan, den `publish_and_prune` archiviert (`specs/<slug>/plan.md` → `.process-work/plans/archive/<slug>.md`), als Historie, wenn derselbe Text dort am Integrationsstand mit Tier 2+ stand (neue Arbeit unter einem alten Slug wird weiter geprüft) — wie schon bei Plänen, die `/finish` archiviert (#343).
- `publish_and_prune` postet nur die Teile, die eine Issue noch nicht hat, und seine Prüfung liest jeden Teil des Laufs zurück statt irgendeines Marker-Kommentars; kann es die Kommentare der Issue nicht lesen, bricht es ab, bevor es etwas postet (#343).
- Ein Regel-Budget: Eine neue Prüfung nennt ihren erwarteten Ertrag; eine, die über acht triagierte Wochen nie allein blockierte und keinen bestätigten Defekt fand, ist ein Kandidat zum Entfernen — ohne acht abgedeckte, triagierte Wochen ist die Antwort „unbekannt“. Die Monatsrunde fragt danach.

**Wirkung.** Das Cockpit beantwortet auf jedem Klon, wohin die Prozesslast geht, wie Größe und Stacks die Runden treiben und was eine Arbeit je Tier kostet; die Entlastungsregeln sind Empfehlungen, die das Projekt an den eigenen Zahlen prüfen kann, statt neuer Gates.

**Update.** Reines Update; ein wegen #343 zurückgehaltenes `tidy --apply` kann danach erneut laufen — schon gepostete Teile werden übersprungen. Ein Projekt, das erzeugte Dateien unter `.process-work/reviews/` schon versioniert, nimmt sie einmal aus dem Index (`git rm -r --cached` auf die neuen Muster); Berichte und Bilder bleiben.

**Geänderte Abschnitte.** `improvement-monthly.md` (What you review), `journal-state-plans.md` (Review reports), `optimization.md` (The process as a check graph), `telemetry.md` (The KPI cockpit), `speckit.md` (The Tier 2+ flow), Befehle `/brainstorm`, `/plan`, `/review`

Details: [Plan](docs/analysis/2026-10-28-v2.80.md) #341 #314 #318 #320 #343

## v2.79.0 — Gates, die im Alltag halten, und die Invariante im Plan · 2026-10-27

**Warum.** Seit v2.78 meldeten die nutzenden Projekte Gates, die im Alltag falsch entschieden. Der Merge-Train nahm einen Branch mit, den der Steward mit `report.py blocked` angehalten hatte (#326). Zwei Branches bestanden Branch-Push und Review und scheiterten erst am Push nach main, weil eine Transitions-Testzelle keinen Pfad nannte (#327). attest kannte weder Testtitel aus `it.each`-Tabellen (#328) noch `*.vitest.*`-Dateien (#300). Interaktive Worker hingen stundenlang an einer Berechtigungsfrage für eine Shell-Form, die die Allowlist nicht zuordnen kann (#323). Das erste Projekt auf einer frischen Installation (spkiam) brachte `finish.py` ohne Remote (#330), attest-Meldungen, die den nächsten Schritt offenließen (#332), und Plan-Runden, die an einer falschen Zahl blockierten (#329). Daneben brauchten drei Arbeiten je etwa sechs Code-Runden und konvergierten erst mit einer ausdrücklichen Invariante im Entwurf (#312).

**Was sich ändert.**
- Ein Branch, dessen letzter haltender Bericht ein `blocked` von Steward oder Worker ist, fährt nicht mit, gleich was sein archivierter Plan oder seine REVIEW-Records sagen; der Grund nennt den Bericht. Frei gibt nur ein neuerer `pushed` oder `review-pass` — `idle` aus `dispatch stop`, `planned` und `done` nicht. Das eigene `blocked` des Trains (Konflikt, rot mit an Bord) beschreibt einen Lauf und hält nichts. Ein veröffentlichter Bericht ohne Worker oder mit nicht numerischer Epoche wird übersprungen, statt den Train abzubrechen. Der Train liest die Berichte dieses Hosts und die veröffentlichten anderer Hosts (`report.py blocked --sync`); er holt sie best effort.
- `plan-structure` verlangt Testbelege ab dem ersten Push eines gebundenen Tier-2+-Plans, nicht erst ab einer angehakten Aufgabe oder am Merge-Push: jede `AC-<id>`-Zeile und jede Transitions-Testzelle nennt `<path>::<test>` (die Datei darf noch fehlen) oder `struck — <reason>`.
- Ein Transitions-Abschnitt trägt eine Invariante-Zeile: `Invariant: <Aussage> — owner: <Owner> — <path>::<test>` oder `Invariant: none — <Grund>`. Das Gate liest sie von rechts, die Aussage darf ` — ` enthalten, der Owner in Backticks stehen. Der Zustandsraum-Schritt des Plan-Reviews fragt, ob sie für jeden Übergang hält.
- attest liest einen Testtitel als das Literal, das direkt auf das Test-Schlüsselwort folgt — `it("x"`, `it.only("x"`, `test.skipIf(c)("x"`, RSpec `it "x" do`, Rails und ExUnit `test "x" do`, ein nach `it(` umbrochener Aufruf —, sodass eine Tabellenzelle mit `should` darin nichts deklariert. Ein `it.each`/`test.each`-Titel deklariert die Namen, die seine Vorlage deckt (`%d`, `%i`, `%$` nur Zahlen, `%s`, `$name`, `${…}` beliebigen Text); `describe.each` deklariert keinen Test. Ob eine Tabellenzeile genau diesen Namen erzeugt, wird nicht geprüft, und ein String, dessen Text ein ganzer Testaufruf ist, deklariert weiterhin.
- `*.vitest.*` zählt als Testdatei in den Vorgaben von attest, im Review-Bundle und im Digest.
- attest verweigert ein `--journal-dir`, das der Shard ist, den es selbst anhängt (`issue-<N>`), nennt den vollen SHA, wenn ein kurzer eindeutig auflöst, und druckt bei einem Code-Review-Block die Runde für ROOT-CAUSE und REPLAN und was der Pass brauchen wird (`AC-<id>`-Zeilen, den Aufruf von `red_evidence.py`). `red_evidence.py` verweigert denselben Shard.
- Jeder Worker-Prompt der Claude-Policy endet mit einem Block zur Shell-Form: ein einfacher Befehl je Bash-Aufruf, keine Shell-Variablen, Expansionen, Klammergruppen, Subshells oder `eval`, Dateien mit Write/Edit, Lesen mit Read/Grep/Glob. Der Policy-Schlüssel `worker_shell_form` ersetzt ihn (`""` schaltet ihn ab); die Codex-Variante ignoriert ihn. Die Remote-Übergabe nennt `report.py … --sync` statt Umgebungsvariablen.
- `finish.py` in einem Repository ohne jeden Remote merged lokal: es lässt die Gates laufen wie der Push nach main, führt die mit `--tests` genannte Suite aus (ein bloßes `--tests-passed` wird verweigert: kein Pre-push führt sie aus), rebased auf einen vorgerückten lokalen main, spult vor, löscht den gemergten Branch und schreibt kein Zertifikat. Remote-Tracking-Refs, an denen sich die Gates verankern und die ohne Remote übrig sind, werden mit dem Befehl verweigert, der sie entfernt; ein scheiterndes Auflisten der Refs ist ebenfalls ein Blocker. Ein Repository mit einem anderen Remote als `origin` bleibt auf dem heutigen Weg.
- Eine falsche Zahl oder Liste im Plan, nach der die Arbeit handelt (die Anzahl, die ein Test prüft, die Dateien, die eine Aufgabe ändert), ist `minor` mit `action=fix`, nie blockierend, außer sie verdeckt ein unentschiedenes Verhalten; eine Zählung, nach der nichts handelt, bleibt `nit`.

**Wirkung.** Ein angehaltener Branch bleibt angehalten, bis jemand sagt, dass er behoben ist; die Testbelege eines Plans sind vor dem ersten Review vollständig statt am Merge; tabellengetriebene Vitest- und Jest-Tests lassen sich zuordnen; Worker warten nicht mehr auf Rückfragen, die die Allowlist nicht beantworten kann; ein Projekt ohne Remote schließt ohne scheiternden Push ab.

**Update.**
1. Laufende Tier-2+-Pläne auf einem Branch: ab dem ersten Push nach dem Update braucht jede AC-Zeile und jede Transitions-Testzelle `<path>::<test>` oder `struck — <reason>`, jeder Transitions-Abschnitt eine `Invariant:`-Zeile. Pläne auf main und auf main archivierte Pläne sind nicht betroffen.
2. Nach einem `blocked`-Bericht von Steward oder Worker gibt `report.py pushed` nach dem Fix oder `review-pass` den Branch frei; ein Push allein gibt ihn nicht mehr frei.
3. Ein Projekt, das `review_evidence.test_files` in seiner Policy überschreibt, ergänzt `*.vitest.*` selbst.
4. Ein Projekt, das eigenen Shell-Form-Text an Worker-Prompts hängt, setzt `worker_shell_form` oder lässt die eigene Kopie weg.

**Geänderte Abschnitte.** `commits.md` (Merging), `design-template.md` (Sections), `journal-state-plans.md` (Plans), `refute.md` (Refuting a plan), `review-checklist.md` (Completeness), `tower.md` (Dispatch and the model policy), `train.md` (Boarding — computed, never claimed; The run), `verification-independence.md` (The review bundle — the portable interface to any reviewer), Befehle `/execute`, `/finish`, `/plan`, `/review`

Details: [Plan](docs/analysis/2026-10-27-v2.79.md) #326 #327 #312 #328 #300 #332 #323 #330 #329

## v2.78.1 — Ein Pass stützt sich nur auf Belege, die ins Repository gelangen · 2026-10-25

**Warum.** `attest` las ROOT-CAUSE- und Skip-Zeilen aus jedem Journal-Shard im Arbeitsbaum, auch aus uncommitteten, während sein Commit nur den heutigen Shard und explizite `--with`-Pfade trug. Ein Beleg im uncommitteten Shard eines anderen Tages konnte so einen committeten Pass autorisieren, ohne je im Repository zu landen. Daneben akzeptierte `plan-structure` eine `## Transitions`-Tabelle, deren Trennzeile weniger Spalten nannte als der Kopf.

**Was sich ändert.**
- Der Owner der Belege zählt eine Journal-Zeile nur, wenn sie am geprüften Head committet ist oder in einer Datei liegt, die dieselbe Attestierung committet (heutiger Shard, `--with`). Nur die gezählten Belege dieser Arbeit — ihre ROOT-CAUSE und die Skip-Arten, die das Journal tragen darf — können einen Pass verweigern; fremde Arbeit und Arten, die nur aus dem Plan zählen, bleiben unsichtbar. Eine solche Zeile nur in einem anderen uncommitteten Shard wird mit Datei und Zeile verweigert, nie still gezählt.
- Belege im heutigen Shard landen wie bisher mit der REVIEW-Zeile im Commit; neben dem Beleg-Owner steht keine zweite Liste.
- `attest` liest jeden Record einmal und committet genau die geprüften Bytes — jeden Pfad einmal. Ein scheiterndes Index- oder Ref-Update endet mit Exit ≠ 0 und verliert nichts.
- Eine blockierende REVIEW-Zeile der Arbeit, die weder committet ist noch mit der Attestierung reist, wird mit Namen verweigert statt gezählt.
- Ein Record, der anders gestagt ist als im Arbeitsbaum und an HEAD, wird verweigert statt überschrieben; das fremde Staging bleibt.
- Während des Schreibens hält `attest` selbst die `index.lock` des Index; ein paralleles `git add` scheitert daran, statt überschrieben zu werden. Der heutige Shard wird über einen auf Identität und Inhalt geprüften Deskriptor angehängt. Ein Split-Index wird verweigert.
- Der Attest-Commit ruft wie bisher die Hooks von `git commit` (pre-commit, prepare-commit-msg, commit-msg) auf dem Index des Commits selbst; ein verweigernder Hook beendet den Commit, die Zeile bleibt geschrieben und gestagt. Ein Hook, der weitere Dateien in diesen Commit stagt, wird verweigert statt übernommen, und `post-commit` läuft dafür nicht.
- Ein Symlink oder Submodul, das als Record oder als Verzeichnis, unter dem Records liegen, committet ist, wird verweigert statt als leere Heimat gelesen.
- `attest --archive` verschiebt den Plan nicht mehr: Es verweigert, bevor es etwas liest, und nennt den Weg zum Archiv. Jede Art, eine Datei nach der Prüfung zu verschieben, konnte Bytes eines anderen Prozesses verlieren; das Gate erkennt einen Plan, den ein späterer `git mv`-Commit archiviert, an seinem Inhalt, wie nach `/finish`.
- `plan-structure` vergleicht die Zellenzahl von Kopf- und Trennzeile einer Tabelle (GFM) und meldet eine Abweichung als Befund.

**Update.** Keine Schritte für die Befehle der Vorlage. Ein Skript oder eine Gewohnheit, die `attest … --archive <plan>` aufruft, lässt die Option weg: erst attestieren (mit `--with <plan>`, wenn dem Plan Records angehängt sind), danach `git mv <plan> <Archivpfad> && git commit` — die Verweigerung nennt den Pfad.

**Geänderte Abschnitte.** `verification-independence.md` (Bind the verdict to the reviewed range)

Details: [Plan](docs/analysis/2026-10-24-v2.77.3.md) #308

## v2.78.0 — Ein Befund nennt seinen Ort; Blocks auf altem Code werden gezählt · 2026-10-24

**Warum.** Das Claude-Code-Team fand per git blame: 59 % des wiederholt markierten Codes lag schon seit Runde 1 vor (#311). Dieselbe Zahl wollten wir für unsere Review-Runden und konnten sie nicht erheben: In Kennis 571 Review-Berichten nannten nur 24 % der FINDING-Zeilen überhaupt eine Stelle `Datei:Zeile`, frei im Titel, und von 37 Blockern ab Runde 2 waren zwei messbar.

**Was sich ändert.**
- Eine FINDING-Zeile hat ein Ortsfeld, `at=<path>:<line>`, `<path>:<first>-<last>`, `<path>` oder `-` (kein einzelner Ort). Das Bericht-Gate des Moduls github-issues verlangt es bei jedem Blocker und Major, den ein Branch hinzufügt, wie `class=`; Befunde, die am Gabelpunkt standen, bleiben gültig, und wer einen alten Befund klassifiziert oder verortet, macht ihn nicht neu. Das Review-Bundle und das Codex-Ergebnisschema fragen danach; ein Codex-Lauf von vor dem Update wird mit `at=-` übergeben.
- `process_kpis.py rounds` und `baseline` zeigen Blocks auf altem Code (#311): die `sev=blocker`-Befunde von Code-Reviews ab Runde 2, deren Zeilen so stehen wie an einem Stand von Runde 1, als Anteil an den gemessenen, je Runde und je Arbeit, und was nicht messbar war, nach Grund. Verglichen wird der Inhalt der Bäume; ein Rebase zwischen den Runden ändert nichts, solange der Stand von Runde 1 existiert.

**Wirkung.** Ab dem ersten Review nach dem Update zeigt das Cockpit, wie viele späte Blocks auf Code liegen, den Runde 1 schon gesehen hat — das Maß für #310 (feste Befund-Kennungen, als Nächstes) und für jede Änderung an den Review-Runden.

**Update.**
1. Neue Blocker- und Major-Befunde eines Branches tragen `at=`; projekteigene Review-Prompts (Briefs für andere Reviewer) nehmen es in ihre FINDING-Vorgabe auf.
2. Berichte auf main bleiben gültig.

**Geänderte Abschnitte.** `verification-independence.md` (The review bundle — the portable interface to any reviewer), Modul `github-issues` (Review and audit visibility), Modul `telemetry` (The KPI cockpit), Befehl `/review`

Details: [Plan](docs/analysis/2026-10-24-v2.78.md) #311

## v2.77.2 — Ein pytest-Parameter mit Klammern behält die ganze ID · 2026-10-23

**Warum.** `red_evidence` schnitt den Parameteranhang einer pytest-ID am letzten `[` ab. Eine gültige ID wie `test_x[a[b]]` wurde als `test_x[a` gelesen, während `attest_evidence` `test_x` liest; ein gültiger Rot→Grün-Nachweis wurde auf dem pytest- und dem JUnit-Pfad verweigert.

**Was sich ändert.**
- `attest_evidence` besitzt die Testnamen-Normalisierung als öffentliche Funktion `attest_name`; `red_evidence` ruft sie auf beiden Pfaden und hat keine eigene `[`-Regel mehr.
- Ein Parameterwert darf Klammern, `]`, Kommas, Unicode oder leer sein; die Identität ist die Funktion, die attest auflöst.
- Die geschriebene Referenzform bleibt unverändert.

**Update.** Keine Schritte.

Details: [Plan](docs/analysis/2026-10-23-v2.77.2.md) #306

## v2.77.1 — Fixes aus der v2.77.0-Übernahme · 2026-10-23

**Warum.** v2.77.0 konnte einen Fix als belegt melden, obwohl kein einzelner Test von Rot auf Grün ging: Zwei JUnit-Fälle mit gleicher Datei und gleichem Namen, aber verschiedenen Klassen wurden zu einem verschmolzen, sodass ein rot-dann-übersprungener Fall neben einem immer grünen grün aussah. Daneben stürzte `process_kpis.py findings` an jeder FINDING-Zeile ab, das Review-Bundle nannte für eine zweite Linse auf einem blockierten Kopf die nächste Runde, und der Docstring des Plan-Gates beschrieb eine lockerere Transitions-Überschrift als das Gate erzwingt.

**Was sich ändert.**
- `red_evidence` hält JUnit-Fälle nach Datei, Klasse und Name getrennt und verweigert eine geschriebene Testreferenz, die das Gate wie einen anderen Fall des Laufs liest, oder — mit `--sites` — nicht als diesen Test; verschachtelte Python-Klassen behalten die ganze Kette. Die Referenzform für andere Sprachen bleibt unverändert.
- `process_kpis.py findings` endet mit Exit 0 und zählt verschiedene Arbeiten; das Bundle nennt die blockierte Runde, die `--round` bei attest annimmt; der Docstring nennt die Transitions-Regel ab Ebene 2.
- Die Regel der Linsen-Runde liegt jetzt in `attest.py`; Bundle und Codex-Übergabe teilen sie.

**Update.** Keine Schritte.

Details: [Plan](docs/analysis/2026-10-23-v2.77.1.md) #303

## v2.77.0 — Pläne entscheiden den Zustandsraum, Fix-Runden schließen die Klasse · 2026-10-22

**Warum.** In Kennis Review-Historie (510 Issues, 808 Runden) waren in den längsten Arbeiten 39 % der blockierenden Befunde Plan-Lücken und 35 % kamen aus dem Fix der Vorrunde; Review-Rauschen gab es keines. Fix-induzierte Fehler wuchsen mit der Größe des Fix-Durchgangs (6–9 Befunde: 46 % der Folgerunden blockierten erneut, ab 10: 86 %), und ein roter Test vorab senkte sie nicht (41 % gegen 40 %). Regel 4, „Inkrement oder Neubau“ ab dem zweiten Block, war Prosa; attest las ROOT-CAUSE nur im Plan, obwohl `red_evidence` es ins Journal schreibt; und eine Pflicht-Tatsache, die Git nicht bestimmen konnte, fiel bei allen außer zwei Tatsachen still weg.

**Was sich ändert.**
- Zwei Pflichtnachweise (#293, #297): Ab der zweiten blockierten Code-Runde einer Arbeit schuldet jeder weitere Block `REPLAN work=<id> round=<r>: increment|rebuild — <warum>` im Plan; jede blockierte Runde schuldet einen Klassentest — `ROOT-CAUSE … — sites: <Geschwisterstellen> — <pfad>::<test>` mit einem Test, der am Kopf steht (`red_evidence.py --sites` schreibt die Form), oder `sites: none — <Grund>` für eine Runde ohne Codefehler. Es zählen nur Runden und Records, die der Branch hinzufügt, inhaltlich gegen seinen Gabelpunkt verglichen; Ausweg ist ein begründetes `skipped replan|class-test`.
- attest verweigert jeden Pass, den eine nicht bestimmbare Tatsache offen ließe, und liest ROOT-CAUSE-Zeilen und die neuen Skips auch im Journal.
- `plan-structure` prüft die `## Transitions`-Tabelle eines Plans (auch in einem neuen Spec-Kit-Plan): Spalte `Test`, mindestens eine Zeile, jede Zelle gefüllt, und sobald Tests fällig sind je Zeile `<pfad>::<test>` oder `struck — <Grund>`.
- Das Report-Gate des github-issues-Moduls verlangt `class=` an jedem Blocker und Major, den ein Branch hinzufügt.
- Das Plan-Review bekommt den Schritt STATE SPACE und eine Kalibrierung (eine offene Fehlerklasse ist mindestens `major`); Execute bekommt „Fixing a review round“ (Geschwisterstellen, Differentialtest, Durchgänge über etwa 300 Zeilen oder sechs Befunde in Schritten, zuerst REPLAN); eine gemessene Alt/Neu-Differenz zählt als Score 100; der Fehlerkatalog bekommt „Decision after an await on a stale snapshot“; das Delta-Bundle warnt bei einem großen Fix-Durchgang.
- Berichte tragen `round:`; `process_kpis.py baseline` zählt Blocker nach Herkunft, Runden mit und ohne Plan-Review, zu fixende Befunde gegen fix-induzierte Blocker der Folgerunde und Skips je Art.

**Wirkung.** Ein zweiter Block lässt sich nicht mehr ohne die Neubau-Frage überflicken, ein Fix nennt die Klasse, die er schließt, und die Stellen, die er geprüft hat, und die Grundlinie zeigt, ob fix-induzierte Blocker und Fix-Runden sinken.

**Update.**
1. Laufende Arbeiten: Ein Pass nach zwei oder mehr blockierten Runden, die der Branch hinzugefügt hat, schuldet die REPLAN-Zeilen und die Klassentest-Ursachen — oder `skipped replan|class-test work=<id>: blocked before v2.77`; eigene neue Blocker- oder Major-Befunde ohne `class=` bekommen eines; ein laufender Plan mit `## Transitions` bekommt die Spalte `Test`.
2. Berichte auf main und schon gemergte Pläne bleiben gültig.

**Geänderte Abschnitte.** `design-template.md` (Sections), `failure-catalog.md` (Facts and state), `improvement-monthly.md` (What you review, What you produce), `journal-state-plans.md` (Review attestations), `mandatory-rules.md`, `refute.md` (Refuting a plan), `review-checklist.md` (Decisions — recorded, not embodied silently), `tower.md` (Dispatch and the model policy), `verification-independence.md` (The review bundle — the portable interface to any reviewer, Bind the verdict to the reviewed range, Enforcement), `workflow.md` (Execute, Review), Modul `github-issues` (Review and audit visibility), Modul `telemetry` (The KPI cockpit), Befehle `/execute`, `/plan`, `/review`

Details: [Plan](docs/analysis/2026-10-21-v2.77.md) #293 #297

## v2.76.1 — Ein dispatchter Codex-Bericht ist lesbar; das Kriterium eines anderen Issues ist keine Pflicht · 2026-10-21

**Warum.** Zwei Template-Fehler sind in Kenni angekommen. Der Codex-Dispatch schrieb den Titel des Berichts über den Header-Block. Der Header ist der Block bis zur ersten Leerzeile, also las das Report-Gate des github-issues-Moduls kein `review:` und lehnte den Push ab: zweimal an einem Tag (Kenni #2683, #2691), jedes Mal von Hand behoben. Auch `check_review.report_header` las aus so einem Bericht kein `work:`. Und attest zählte jede `AC-<id>` eines Plans als Kriterium der Arbeit, auch eine, die der Plan nur aus einem anderen Issue zitiert („bis zur AC-11-Messung (#2659)“). Dann verweigerte attest einen Pass für einen Test, den dieses Kriterium nie schuldete. Ein dritter kam aus Kenni #2338: Der Codex-Handoff attestierte die Issue-Nummer, und ein Issue mit mehreren Plänen ließ attest sie ablehnen, ohne Weg, den Plan zu nennen.

**Was sich ändert.**
- Der Codex-Dispatch schreibt zuerst den Header-Block, danach den Titel (#286).
- Ein Plan zitiert das Kriterium eines anderen Issues qualifiziert, `#2659/AC-11`: attest verlangt es nicht und nennt es in einem Hinweis (#287). Eine nackte `AC-<id>` bleibt ein eigenes Kriterium — Prosa unterscheidet kein Zitat von einem eigenen Kriterium mit Herkunftsangabe —, und ihre Ablehnung nennt jetzt die qualifizierte Form als Ausweg.
- Ein dispatchtes Codex-Review hält seine Arbeit fest: die Issue-Nummer, oder — wenn sie am geprüften Head mehrere Pläne benennt — den Slug des Plans, den es prüft. Der Handoff attestiert damit, und der Fallback-Hinweis nennt sie (#290).
- `verification-independence.md`: Ein lesender Reviewer über opencode braucht auch gesperrte Umleitungen, Pipes und Verkettungen — ein erlaubtes `git show*` ließ ein Review `git show … > <Datei>` schreiben.

**Update.** Ein Plan, der das Kriterium eines anderen Issues nennt, schreibt es `#<issue>/AC-<id>`; eine nackte ID bleibt Pflicht, und attest sagt das. Ein dispatchter Codex-Bericht von vor dem Update hat den Titel noch oben: Lehnt das Gate ihn ab, den Titel unter den Header-Block verschieben.

**Geänderte Abschnitte.** `journal-state-plans.md` (Plans), `verification-independence.md` (The review bundle — the portable interface to any reviewer)

Details: #286 #287 #290

## v2.76.0 — Deterministische Prüfungen vor dem Review, und das Maß ihrer Wirkung · 2026-10-21

**Warum.** Kennis Review-Historie (315 Berichte, 1.694 Befunde, dev-process #277 Schritt 0) zeigte: Von den 423 blockierenden oder schweren Befunden brauchten nur 85 das Urteil eines Lesers; den Rest hätte eine Regel oder ein Test gefangen. Sieben von zwanzig Befunden, bei denen eine Prüfung nie wirkte, waren Regeln, die nur eine Warnung druckten, sieben weitere standen nur als Prosa da. Ein Template-Update konnte sein eigenes Review nicht freigeben, ein Zug mit einem Update wurde abgelehnt, und ein Testlauf unter `MAKEFLAGS=-n` passierte den Push-Hook.

**Was sich ändert.**
- Pflichtnachweise (#282): Eine Tabelle, `review_evidence.required_records` in `model-policy.json`, sagt, was eine Arbeit schuldet — einen REFUTE für Gate-Code und ab Tier 3, eine ROOT-CAUSE-Zeile nach drei Fix-Commits auf einer Datei, das Wort des Owners (`DECISION <Datum> owner:`) hinter einer `review-waived:`-Zeile, wo immer der Plan liegt (aktiv, Archiv, Spec Kit), und schon bei `/finish`. attest verweigert ohne den Nachweis oder ein begründetes `skipped <kind> work=<id>: <Grund>` (das Wort des Owners lässt sich nicht überspringen); ein Projekt ergänzt Zeilen unter `required_records_extra`. Das Bundle liest seine Refute-Warnung aus derselben Tabelle.
- Neues Core-Gate `plan-structure` (#278): In einem Tier-2+-Plan, den der Branch neu anlegt — aktiv oder schon archiviert, oder hier von Tier 1 hochgestuft —, hat jedes `AC-<id>:`-Kriterium genau ein `shall`, eine nur einmal vergebene ID und — sobald eine Aufgabe abgehakt ist und beim Merge-Push — seinen geplanten Test (`AC-<id>: <pfad>::<test>` oder `struck — <Grund>`, die Grammatik, die attest annimmt); beim Merge-Push bleibt keine Aufgabe `- [ ]` ohne `struck:` oder `moved: #N`. Projektabschnitte, weitere `shall`-Wörter und eine Story-Registry kommen aus `plan-structure.local.json`, gelesen an der Integrations-Ref.
- Die Review-Checkliste lässt sich auf den Diff zuschneiden (#281): `review-sections.local.json` ordnet Abschnitte Pfadklassen zu; das Bundle lässt Abschnitte weg, die keine berührte Klasse erreicht, nennt sie und behält alle, wenn ein Pfad in keine Klasse fällt.
- FINDING-Zeilen tragen `class=mechanical|testable|judgment` und `rule=<Prüfung>` (#276); `process_kpis.py findings` zählt sie und nennt eine Prüfung, die sich über Arbeiten wiederholt. Der Codex-Reviewer schreibt beides.
- `process_kpis.py baseline` (#277): je gemergter Arbeit in einem oder zwei Datumsfenstern die Mediane von Tokens, Review- und Fix-Runden, Befunden und Durchlaufzeit, die je Phase angegebenen Tokens, durchgerutschte Arbeiten und der Change-Failure-Proxy. `testing.md` bekommt „Classes, not cases“; das github-issues-Modul liefert eine Vorlage für Prüfungsänderungen mit „Replaces“ und „Measure“.
- Dispatch (#270): `start` und `queue add` nehmen `--class`, die Klasse wandert durch die Kette; `report.py` kennt den Zustand `failed` (Absturz, Timeout — der Tower listet ihn hoch) und `--usage input=…,cached=…,output=…[,cost_usd=…]`, das `models` zeigt; ein `status_file` in der Policy-Zelle ist ein Lebenszeichen. `deepseek-` ist eine eigene Modellfamilie.
- `verification-independence.md` ergänzt einen Reviewer über opencode (ein OpenAI-kompatibles Modell wie DeepSeek): das Modell mit `reasoning` und `tool_call` deklariert, Lesezugriff aufs Repo und ein Brief mit `verified=` und einem Scope je Lens — gemessen am Cross-Model-Review dieses Releases hielten mit Lesezugriff neun von zehn Befunden, allein aus dem Diff einer von sechs.
- Fixes: Der eigene Review-Bericht eines Template-Updates zählt nicht mehr als ungesehenes Projekt-Delta (#272); das Gate beurteilt ein Template-Update im Zug auf seinem eigenen Branch (#271); ein Testlauf unter `MAKEFLAGS=-n` oder einer Variable aus `certificate_env` verweigert den Push, und ein grüner Stufen-Retry schreibt das Merge-Zertifikat (#265); ein Spec-Kit-Plan im Flug schuldet Präsenz und eigene Familie im Gate und in `finish.py` (#266); `due_measurements.py` nennt eine fehlende Meilensteindatei (#259).

**Wirkung.** Was eine Regel oder ein Test fangen kann, wird vor dem Review gefangen; Warnungen, denen niemand folgen musste, wurden Pflichten mit einem ausdrücklichen Ausweg, und die Grundlinie zeigt, ob weniger Fix-Runden und Tokens je Arbeit folgen — mit durchgerutschten Arbeiten als Wächter.

**Update.**
1. Für bestehende Pläne ist nichts nötig: `plan-structure` bindet nur Pläne, die ein Branch neu anlegt.
2. Strenger als bisher:
   - jeder Tier-3-Code-Review-Pass braucht eine REFUTE-Zeile der Arbeit oder `skipped refute work=<id>: <Grund>`;
   - drei Fix-Commits auf einer Datei brauchen eine ROOT-CAUSE-Zeile oder einen Skip;
   - ein `review-waived:`-Plan im Flug braucht `DECISION <Datum> owner: …`; `/finish` fragt es vor dem Archivieren ab;
   - die Kriterien eines neuen Tier-2+-Plans folgen der EARS-Zeilenform mit einem `shall` (ein Projekt, das in einer anderen Sprache schreibt, ergänzt sein Wort in `shall_words`);
   - ein Push unter `MAKEFLAGS=-n` oder einer `certificate_env`-Variable wird verweigert;
   - ein Spec-Kit-Plan im Flug blockiert `finish.py` ohne sein Review.
3. Optional:
   - `plan-structure.local.json` für Projektabschnitte und eine Story-Registry;
   - `review-sections.local.json`, um die Checkliste zuzuschneiden;
   - `class=`/`rule=` an Befunden;
   - `--usage` und `status_file` für Harnesses ohne Transkripte.

**Geänderte Abschnitte.** `journal-state-plans.md` (Plans, Review attestations), `mandatory-rules.md`, `refute.md` (What happens with the findings), `start-here.md` (The standard setup), `testing.md` (Classes, not cases — neu), `train.md` (The run), `tower.md` (The worker protocol), `verification-independence.md` (The review bundle — the portable interface to any reviewer), Modul `telemetry` (The KPI cockpit)

Details: [Plan](docs/analysis/2026-10-21-v2.76.md) #259 #265 #266 #270 #271 #272 #276 #277 #278 #281 #282

## v2.75.0 — Template-Updates überstehen ein wanderndes main, eine Lesart für Fences, Buchführung aus den Läufen · 2026-10-19

**Warum.** Kennis v2.74-Update brauchte nach jedem Zug, der main bewegte, sein Ack und sein volles Tier-3-Review neu, obwohl sich am Update nichts geändert hatte; die Retry-Meldung des Zugs nannte zudem den falschen Retry. Die drei Leser von Fence-Blöcken waren sich uneins, was einen Fence schließt, sodass ein zitiertes `REVIEW … verdict=pass` oder `review-waived:` als echt zählen konnte. REFUTE- und Red-Evidence-Zeilen wurden noch von Hand getippt, ein gelöschter Plan entging seinem Review, und die v2.74-Reviews hinterließen kleinere Reste in attest, finish, dem Designvertrags-Gate und dem Review-Bundle.

**Was sich ändert.**
- Template-Update: Ack und REVIEW des Updates gehen auf ein neues main über, wenn die alte Basis ein Vorfahr der neuen ist und die Commits dazwischen keinen Pfad des Updates berühren; das Gate nennt ein abgelaufenes Ack (`ack_expired`), und ein Update-REVIEW zählt nur, wenn sein Head die Antworten, die Owned-Liste und das Projekt-Delta des Updates gesehen hat.
- Die Retry-Meldung des Zugs sagt, was lief: grün unter dem Retry-Befehl, ein Gate-Flake oder das klassische FLAKY.
- Fences: ein Durchlauf (`check_review.fenced_lines`) für den REVIEW-Parser, den Deklarationsleser und das Klärungs-Gate. Sie lesen Fences wie bisher. Wo die Schließregel von CommonMark (sonst nichts auf der Zeile, also schließt ` ```python ` in einem ` ```md `-Beispiel nichts) eine Zeile eines Journal-Shards, Plans oder Spec-Dokuments anders lesen würde, ist das ein harter Befund — ein zitiertes REVIEW oder Waiver, das früher zählte, wird jetzt abgelehnt. Ein am Ende eines Plans oder Journal-Shards noch offener Fence, der `tier:`, `issue:`, `review-waived:`, eine REVIEW-Zeile, `DECISION NEEDED` oder einen Klärungsmarker verdeckt, ist ebenfalls ein harter Befund (im Archiv ein Hinweis).
- Ein Tier-2+-Plan, den ein Push löscht oder dorthin verschiebt, wo kein Zweig einen Plan liest (`notes.txt`, ein Unterordner, `archive/<dir>/`), schuldet weiter sein Review; die Dispatch-Kette stellt kein execute ein, solange ein Branch keinen eindeutigen Fork-Punkt hat.
- `refute_line.py` schreibt die REFUTE-Zeile aus dem Bericht des Refuters: Der Brief endet jetzt mit `SCENARIO`- und `PATTERN`-Zeilen, das Werkzeug zählt sie und nimmt die nächste Runde; die Zusammenfassung ist der einzige freie Text.
- `red_evidence.py --junit PATH` misst Rot-vorher/Grün-nachher für jeden Runner, der JUnit-XML schreibt (vitest, jest, XCTest); `PATH` ist eine nicht versionierte `.xml`-Datei, und der alte Baum leiht sich die installierten `node_modules`.
- `process_kpis.py models` zeigt den Anteil jedes Modells an den Tokens der dispatchten Sitzungen, Subagenten eingeschlossen.
- `finish.py --tests` ohne Befehl fährt die konfigurierte `merge_suite`; `--tests-passed` wird verweigert, solange eine gesetzt ist.
- attest: Die niedrigste Modellklasse reviewt keinen Plan, ein ungemessener Modell-Report wird mit Hinweis verweigert, und eine Basis ohne `review_evidence` übernimmt die strengeren Tier-Untergrenzen von HEAD.
- Designverträge: Ein flacher Klon datiert alte Pläne nicht mehr auf seine Grenze (ein Hinweis nennt `git fetch --unshallow`); der Status `legacy` registriert eine Norm von vor der Registry mit einem Hinweis.
- Das Review-Bundle trägt die `CLAUDE.md`/`AGENTS.md` der Ordner, die ein Diff berührt; `dispatch.py` nutzt den Fork-Punkt des Gates, und `--plan` findet einen Plan über das Issue, das er deklariert.
- `testing.md`: Ein Projekt, dessen `merge_scope` Stufen überspringt, plant einen vollen Lauf mit Alarm als Netz unter seiner Auswahl.
- Das Changelog-Archiv vor v2.28.2 ist jetzt ein Eintrag je Release, deutsch und englisch.

**Wirkung.** Ein Template-Update wird einmal quittiert und einmal reviewt, auch wenn dazwischen Züge mergen. Ein zitiertes Beispiel kann kein Review mehr freigeben oder erlassen, und ein kaputter Fence schaltet kein Gate mehr ab. REFUTE- und Red-Evidence-Einträge kommen aus den Läufen, und der Token-Bericht zeigt, ob mechanische Schritte wirklich beim kleineren Modell gelandet sind.

**Update.**
1. Nichts ist nötig.
2. Strenger als bisher: Eine Zeile wie ` ```python ` in einem Fence schließt ihn nicht mehr; ein offen gelassener Fence, der `tier:`, `issue:`, `review-waived:` oder eine REVIEW-Zeile verdeckt, ist jetzt hart — den Fence schließen. `finish.py --tests-passed` wird verweigert, wo `merge_suite` gesetzt ist (`--tests` nutzen). Einen Tier-2+-Plan ohne sein Review zu löschen, verweigert der Merge-Push.
3. Optional: Refute-Berichte in der `SCENARIO`/`PATTERN`-Form schreiben und mit `refute_line.py` anhängen; `--junit` für Suiten außer pytest; mit `merge_scope` den vollen Lauf planen (`testing.md`).

**Geänderte Abschnitte.** `commits.md` (Merging), `journal-state-plans.md` (Review attestations), `refute.md` (The brief, What happens with the findings), `releases.md` (Updating the process template), `review-checklist.md` (Extending this list), `risk-tiers.md` (Template updates), `testing.md` (Test economy — scoped inner loop, full merge boundary), `tower.md` (Dispatch and the model policy), `verification-independence.md` (The review bundle — the portable interface to any reviewer, Enforcement), Modul `design-contracts` (The registry entry, Hard vs. best-effort (no false-green), Declaring the contract), `/execute`, `/finish`, `/review`

Details: [Plan](docs/analysis/2026-10-15-v2.75.md) #124 #125 #207 #228 #229 #230 #232 #250 #251 #252 #253 #254 #255 #256 #257 #262 #263

## v2.74.2 — `make -k` zertifiziert wieder · 2026-10-16

**Warum.** v2.74.0 verweigerte Zertifikate unter MAKEFLAGS, die verändern, was läuft, und zählte `-k` dazu. Keep-going verdeckt aber nichts: make läuft nach einem Fehler die übrigen Ziele weiter und endet trotzdem mit einem Exit ungleich 0. Der eigene Rat des Templates fährt die Suite als `make -k test-merge`, und genau so tut es Kennis Merge-Suite. Zwei Züge sind gescheitert: Unter dem geerbten `MAKEFLAGS=k` wurden die Tests rot, die Zertifikate schreiben, und der Push auf main wurde verweigert.

**Was sich ändert.**
- `-k` und `--keep-going` sperren kein Zertifikat mehr.
- `-i`, `-n`, `-t`, `--eval` und abgekürzte Langoptionen sperren weiter.

**Update.** Nichts zu tun.

**Geänderte Abschnitte.** `testing.md` (Test economy — scoped inner loop, full merge boundary)

Details: #263

## v2.74.1 — Der Familienname aus /review gibt ab own_family_from_tier wieder frei · 2026-10-15

**Warum.** `/review` hält einen Pass mit `--model <family>` fest, zum Beispiel `claude`. Ab `own_family_from_tier` zählte v2.74.0 nur Modelle, deren Klasse die Ränge kennen (`claude-opus`). Ein Pass, der so festgehalten wurde, wie es dokumentiert ist, gab deshalb weder im Gate noch in `finish.py` noch im Zug frei. Kenni fand das im Review seines v2.74-Updates; dort hätte es laufende Tier-3-Pässe abgelehnt.

**Was sich ändert.**
- Ein bloßer Familienname zählt als eigene Familie, wenn eine gerankte Klasse zu ihm gehört (`claude` für `claude-*`). Der Name einer anderen Familie (`codex`, `gpt`), ein angefangenes Präfix (`claude-op`) und ein Nicht-Name (`opus`) zählen nicht.
- Der bloße Name bleibt ohne Klasse: Eine Plan-Review braucht weiter die konkrete Modell-ID.

**Update.** Nichts zu tun. Nur Projekte, die `own_family_from_tier` setzen, merken es.

**Geänderte Abschnitte.** `verification-independence.md` (Enforcement)

Details: #260

## v2.74.0 — Weniger Projektabweichung, Codex-Handoff repariert, lesbarer CHANGELOG · 2026-10-15

**Warum.** Kenni hielt nach v2.73 noch eine eigene Kernel-Fassung, zwei eigene Gate-Skripte im Template-Verzeichnis und mehrere Overlays nur dafür, dass dem Template eine Option fehlte. Der neue Codex-Handoff ließ einen fehlgeschlagenen Push liegen und prüfte den Katalog im falschen Verzeichnis. Der CHANGELOG war ein Commit-Protokoll ohne Gliederung.

**Was sich ändert.**
- Die Sprache der Artefakte ist eine Copier-Antwort: `artifact_language: english` (wie bisher) oder `conversation` (Code, Commits, Issues und Contract-Docs englisch, Prosa des Operators in der Gesprächssprache).
- `review_evidence.own_family_from_tier` lässt ab einem Tier nur Pässe der eigenen Modellfamilie freigeben; Gate, `finish.py` und Train fragen denselben Owner.
- Das Modul `design_contracts` kennt eine Opt-in-Pflicht: Mit `design-contract-declaration.local.json` erklärt jeder Tier-2+-Plan seinen Contract oder `n/a — <Grund>`.
- `due_measurements.py` meldet fällige Messmeilensteine aus `milestones.local.json`, bis ein Bericht `milestone: <id>` trägt.
- `/execute` verlangt für jede Übergabe verbotene Pfade, ACs und engen Prüfbefehl, zurück kommt Rot vor und Grün nach der Änderung; ein größeres Modell braucht einen benannten Grund.
- Weitere Korrekturen: Ein fehlgeschlagener Attest-Push wird wiederholt, der Codex-Katalog wird im Worktree gefragt, Testtitel dürfen Kommas tragen, FINDING-Zeilen nennen mit `by=` ihren Reviewer, und MAKEFLAGS, die verändern, was läuft (`-i`, `--eval`, Abkürzungen), zertifizieren nichts.

**Wirkung.** Ein Projekt drückt seine Eigenheiten über Antworten und lokale Dateien aus statt über eigene Fassungen von Template-Dateien; Updates laufen ohne Konflikte im Kernel und ohne eigene Gate-Skripte. Der CHANGELOG sagt je Release, warum es sich geändert hat und wozu es führt, auf Englisch und Deutsch.

**Update.**
1. Wer die Prosa in der Gesprächssprache schreibt, setzt vor dem Update `artifact_language: conversation` in `.copier-answers.yml`; eine handgepflegte Sprachzeile im Kernel entfällt dann.
2. Wer die neuen Optionen will: `own_family_from_tier` in `model-policy.local.json`, `milestones.local.json`, `design-contract-declaration.local.json`. Ohne sie ändert sich nichts.
3. Strenger als bisher: eine AC-Zeile mit Komma im Text, die keine zweite Referenz meint, ist jetzt eine Referenz; MAKEFLAGS mit unbekannter Langoption zertifiziert nichts.
4. Für Kenni: die Schritte stehen im Abschnitt Migration des [Plans](docs/analysis/2026-10-15-v2.74.md); das alte Gate `check_tier3_claude_pass.py` entfällt erst in einem Folge-Commit nach dem Merge.

**Geänderte Abschnitte.** `kernel.md` (Always-on kernel, nur bei `conversation`), `start-here.md` (Purpose, Dialogue rules, nur bei `conversation`), `improvement-weekly.md` (Inputs, Steps), `optimization.md` (The record), `tower.md` (Dispatch and the model policy), `train.md` (The run), `verification-independence.md` (Enforcement), Modul `github-issues` (Review and audit visibility), Modul `design-contracts`, `/execute` und sein Copilot-Prompt

Details: [Plan](docs/analysis/2026-10-15-v2.74.md) #231 #237 #239 #240 #241 #242 #243 #244 #245 #246 #247 #248

## v2.73.0 — Codex-Review attestiert, Overlays für Projektnotizen, manuelles CI · 2026-10-15

**Warum.** Kenni führte Codex-Worker, die Übergabe-Regel je Paket und den Verzicht auf gehostetes CI als eigene Fassungen; das Template nimmt sie auf, damit Kenni nicht davonläuft. Projektnotizen in Template-Docs hatten keine Prüfung, ob eine Template-Änderung sie bricht.

**Was sich ändert.**
- `--harness codex` für `start`, `queue add` und `policy` startet einen Codex-Worker unter Supervisor mit Zeitlimit; Voraussetzung ist eine eingeloggte Codex CLI.
- `dispatch.py handoff <branch>` prüft Belege, attestiert und pusht; fällt Codex aus, bleibt eine Spur, Ausweg: `--harness claude` oder `skipped cross-model`.
- `/plan` verlangt je größerem Paket `Execution: delegate | retain-context` mit Begründung; `report.py --execution` und `process_kpis.py execution` zeigen, ob Delegieren Review-Runden kostet.
- `ci.github: manual` rendert Workflows nur per `workflow_dispatch` und ohne Schutz-Skript; durchgesetzt wird im pre-push-Hook, erlaubt sind `true`, `false`, `manual`.
- Projektnotizen zu Template-Docs und -Befehlen stehen in `docs/process/<doc>.local.md` bzw. `docs/process/commands/<name>.local.md`, verankert mit `extends`/`replaces: "<Überschrift>" @<hash>`.
- Das Gate `overlays` wird rot, wenn sich ein verankerter Abschnitt ändert, bis er mit `--stamp` neu gestempelt ist; `template_update.py` nennt betroffene Overlays.

**Wirkung.** Codex wird vollwertiger Reviewer und hinterlässt eine Spur, wenn er ausfällt. Eigene Regeln brechen bei Template-Änderungen nicht mehr unbemerkt, kosten aber bei jeder Änderung eines verankerten Abschnitts eine Sichtung; Kenni braucht keinen Gate-Code mehr in `.process-owned`.

**Update.**
1. Wer `ci.github: manual` will, setzt die Antwort in `.copier-answers.yml` vor dem Update. Erlaubt sind `true`, `false` und `manual`; der String `"true"` wird verweigert.
2. Eigene Notizen in Template-Docs und -Befehlen nach dem Update in Overlays verschieben, verankern und mit `--stamp` stempeln. Der Kernel nimmt kein Overlay.
3. Für Kenni, vor dem Update: `ci: {github: manual}` setzen und `legacy_preflight` aus `scripts/process/_dispatch_codex.py` in eine eigene Datei außerhalb von `scripts/process/` verschieben — das Template ersetzt die Datei.
4. Für Kenni, danach: Codex-Werte nach `model-policy.codex.local.json`, eigene Regeln in Overlays, `.process-owned` leeren, die Tests zum beratenden Codex-Handoff anpassen oder streichen.

**Geänderte Abschnitte.** `commits.md` (Merging), `start-here.md` (The standard setup, Anchors: what goes where…, Definition of ready), `tower.md` (Dispatch and the model policy), `verification-independence.md` (The review bundle…), `workflow.md` (Plan), Module `arch-onboarding`, `doc-drift-gate`, `feature-registry`, `git-hooks` (Honest ceiling), `sbom` (The gate), alle Befehle und Copilot-Prompts (neue Overlay-Zeile unter dem Titel)

Details: [Plan](docs/analysis/2026-10-15-kenni-backport-2.md)

## v2.72.0 — Merge-Scope im Zertifikat, Stufenzeiten, gestrichene ACs · 2026-10-15

**Warum.** Kennis Änderungen sollen so weit wie möglich im Template liegen. Ein Render mit Kennis Antworten fand 27 abweichende Template-Dateien, sieben davon trug Kenni als eigenen Gate-Code in `.process-owned`; das machte jedes Template-Update dort zur Migration.

**Was sich ändert.**
- `testing.local.json` kennt `merge_scope`, ein argv, das die Stufen der `merge_suite` nennt; ein engerer Lauf zertifiziert nie einen volleren Push.
- Zug und `finish --tests` löschen vor der Suite alte Stufen- und Zeitdateien, und das Memo des Zugs gilt nur bei gleichem Scope.
- Eine gestufte Merge-Suite hinterlässt in `<git-dir>/merge-suite/` `stages` und je Stufe `<stufe>.time`; `process_kpis.py train-phases` zeigt je Stufe Median, Maximum und Übersprünge.
- `AC-<id>: struck — <Grund>` oder `dropped` nimmt eine eigene AC aus der Testpflicht; der Review-Bericht muss jede Streichung bestätigen, sonst verweigert attest.
- Kleinere Änderungen: ungültiges `stale_minutes` und falsche Policy-Form werden gemeldet, Design-Contract-Notizen und `.process-work/inbox.md` mergen mit `merge=union`, CI bricht ältere Läufe auf Branches ab, nie auf `main`.
- Docs und Befehle aus Kenni: zwei Test-Lanes mit begrenztem Push-Warten, kohärente Pakete in `/plan` (Median 53 statt 183 Turns), `/finish --tests` mit dem `merge_suite`-String.

**Wirkung.** Ein schmalerer Lauf kann keinen volleren Push mehr freigeben, und der Zug zeigt, welche Stufe Zeit kostet. Der erste Push nach dem Update läuft einmal neu, weil die Konfiguration jetzt `merge_scope` trägt.

**Update.** Keine Schritte. Optional für Kenni, in dieser Reihenfolge:
1. Update auf v2.72.0 mit den Einträgen in `.process-owned`.
2. `certificate.py`, `testing_config.py`, `test_select.py`, `train.py` und `finish.py` durch den neuen Render ersetzen.
3. Die fünf Zeilen aus `.process-owned` streichen.

Details: [Plan](docs/analysis/2026-10-15-kenni-backport.md) #226 #234 #235 #221

## v2.71.0 — Nachweise vor dem Pass: Cross-Model, Refute, ein Test je AC · 2026-10-14

**Warum.** Kenni mergte in einer Nacht sechs Tier-2-Branches mit Pass in Review-Runde 1; ein Audit fand danach sechs Major-Fehler, vier davon Tests, die nicht rot werden können. 4 von 4 Gate-Code-Branches ließen den Refute aus, und der Cross-Model-Lauf fehlte ohne Hinweis, denn beides hatte bisher nur gewarnt.

**Was sich ändert.**
- Ein Code-Review-Pass ab Tier 2 braucht einen Bericht (`--with`) mit einer Zeile `AC-<id>: <pfad>::<test>` je AC; `unproven` verweigert den Pass.
- Das Projekt deklariert seine Testdateien in `review_evidence` (`python_files`, `python_classes`, `test_files`); der Test muss wirklich laufen, nicht abgeschaltet.
- Berührt der Bereich Gate-Code, braucht ein Pass ab Tier 2 eine REFUTE-Zeile im eigenen Plan oder `skipped refute work=<id>: <Grund>`.
- Ab `review_evidence.cross_model_from_tier` (Standard 3) trägt der Pass `cross-model` oder `single-family` mit `skipped cross-model`.
- Ein Plan-Review-Pass ab Tier 2 nennt mit `--model` die Modell-ID, deren Rang nicht unter dem der Plan-Session liegt; Pläne tragen `plan-session model: <id>`.
- Jede Regel hat einen committeten Ausweg `skipped <art> work=<id>: <Grund>` (`cross-model`, `refute`, `plan-review`, `ac-trace`).

**Wirkung.** Ein Pass belegt, was er behauptet, und fehlende Nachweise sind zählbar statt still. Das kostet mehr Pflichtzeilen; eine von Hand geschriebene REVIEW-Zeile umgeht die Prüfung weiterhin, und ob ein Test seine AC prüft, beurteilt der Reviewer.

**Update.**
1. Tier-2+-Reviews: Bericht mit AC-Zeile je AC schreiben und mit `--with` attestieren; Plan-Reviews mit `--model`.
2. Pläne tragen `plan-session model: <id>`; ein Single-Family-Pass auf Tier 3 braucht `skipped cross-model work=<id>: <Grund>`.
3. Spec-Kit-Projekte geben Plan oder `spec.md` AC-IDs oder tragen `skipped ac-trace work=<id>: <Grund>` in den Plan, sonst wird jeder Tier-2+-Pass verweigert.
4. Für Kenni: die Schritte stehen im Abschnitt Migration des [Plans](docs/analysis/2026-10-14-review-evidence.md).

Details: [Plan](docs/analysis/2026-10-14-review-evidence.md) #225

## v2.70.0 — Erzeugte Bestandslisten, Leser-Suche im Plan, Neuigkeiten · 2026-10-13

**Warum.** Rund 200 blockierende Review-Befunde eines Projekts, nach Ursache sortiert, zeigten ~47 % Implementierungsfehler und 10–16 % fehlendes Wissen über Bestehendes. Die Wissenslücken entstanden beim Lesen von Code und bei unbekannten Lesern, nicht durch eine fehlende Gesamtspezifikation.

**Was sich ändert.**
- `inventory.py update` erzeugt Bestandslisten (Umgebungsvariablen, Jobs, Tabellen, Tools) nach `docs/inventory/<name>.md` aus Extraktoren in `docs/process/inventories.local.json`.
- `inventory.py check` vergleicht bytegenau und ist ohne Konfiguration inaktiv; das Projekt registriert den Check in `gates.local.json`.
- `inventory.py for-plan <plan>` nennt die Bestandszeilen der berührten Dateien, `/plan` übernimmt sie in die Tasks.
- Ein Plan, der eine Konstante, einen Standardwert, ein Timeout, ein Format oder eine Umgebungsvariable ändert, belegt in `## Consumers` die Suche nach Lesern und Schreibern.
- FINDING-Zeilen tragen optional `kind=` (`knowledge-gap`, `requirement`, `implementation`, `test-gap`, `process`, `environment`), und `process_kpis.py rounds` zählt Blocker danach.
- Jede nutzersichtbare Änderung bringt ein Fragment `news/<slug>.md` (`news.py new`); der Steward rendert wöchentlich `NEWS.md`, Titel und Bezeichnungen aus `news.local.json`.

**Wirkung.** Planer und Reviewer sehen Bestand und Leser, bevor sie etwas ändern, und Blocker lassen sich nach Ursache auswerten; Nicht-Techies lesen, was neu ist. Die Extraktoren muss jedes Projekt selbst schreiben.

**Update.** Keine Schritte.

Details: [Plan](docs/analysis/2026-10-13-knowledge-anchors-plan.md) #223

## v2.69.0 — Plan-Drift-Messung, Worktree-Probelauf, zwei Release-Arten · 2026-10-13

**Warum.** Ein Plan war über 1000 Commits alt, als sein Execute startete, und Migrationen, die Skripte löschen oder ersetzen, hatten keinen vorgeschriebenen Probelauf in einem frischen Worktree. Ein Test, der in einem eigenen Temp-Repo committete, traf beim Push das pushende Repo.

**Was sich ändert.**
- `dispatch.py start --phase execute` misst Plan-Drift; Mandat `plan_drift`: `mode` `shadow` (Standard, nur protokollieren), `warn` oder `block` (aufhebbar mit `--stale-plan-ok`).
- Ein migrierender Plan oder einer, der ein Gate-, Hook- oder Lane-Skript löscht oder ersetzt, trägt einen `## Fresh-worktree dry run` mit Exit-Codes aus einem frischen `git worktree`.
- Ein Release ist ein reines Update oder ein Migrations-Release mit eigenem Abschnitt `Migration` (`releases.md`).
- `tower.py --wait` weckt bei stillen Workern ohne Bericht und Commit seit der Schwelle (`--stale-minutes`, `PROCESS_STALE_MINUTES`, Policy `stale_minutes`, sonst 60), je Funkstille einmal.
- pre-push entfernt die git-Variablen des Repos (`GIT_DIR`, `GIT_INDEX_FILE`, …) aus den Kindprozessen von Gates, Testläufern und Merge-Suite.
- `DoD-deviation: …`-Zeilen eigener Pläne gehen in den Merge-Commit; `open AC-3 — …` oder `continues #42 — …` hält das Issue offen (`Refs #N`).

**Wirkung.** Veraltete Pläne fallen auf, bevor Arbeit darauf aufbaut, stille Worker wecken den Steward, und Tests können das pushende Repo nicht mehr verändern. Ein Issue schließt nicht vorzeitig, wenn der Plan eine Abweichung von der Definition of Done nennt.

**Update.** Keine Schritte. Plan-Drift läuft zunächst nur protokollierend; nach zwei bis vier Wochen zeigen `nodes` und `flow`, ob die Grenzen passen, dann entscheidet der Owner über `warn` oder `block`.

Details: #213 #214 #217 #218 #219 #220

## v2.68.0 — Prozess als Prüfgraph: Knotenmessung, Gate-Modi, Wochenschleife · 2026-10-13

**Warum.** Der Prozess soll mehr Output bei gleicher Qualität liefern und dafür Gates abschwächen oder entfernen können. Es fehlte die Messung, was ein Gate kostet und fängt, und ein sicherer Weg, es abzuschwächen.

**Was sich ändert.**
- Der Gate-Runner schreibt je Gate-Lauf eine Zeile (Ergebnis, Dauer, Commit, Modus) nach `process-gate-events.jsonl` im gemeinsamen git-Verzeichnis.
- `process_kpis.py nodes` zeigt je Gate Kosten, Blockaden und Flips, `losses` vier Verlustmaße, `outcomes` Epics und Bugs bis zum ausgelieferten Ergebnis.
- `gate_modes.py` setzt den Modus eines Gates (`block`, `shadow`, `sampled`, `off`) im Protokoll `docs/process/gate-changes.local.jsonl`; Abschwächen braucht eine Owner-Zeile, Kern-Gates sind ausgenommen.
- Der Steward ruft täglich `gate_modes.py sentinel` auf (Rückbau bei gerissener Leitplanke); `improvement-weekly.md` und `improvement-monthly.md` beschreiben die Schleifen.
- Token-Summen zählen eine API-Nachricht einmal statt je Zeile (vorher überhöht); `flow` endet am Deploy, sonst am Merge, und sagt welcher.
- Verhaltensänderung: `optimize.py` `active()` liefert eine `Activation` mit Wahrheitswert an/aus (in v2.67 war `if active(...)` immer wahr), und zwei laufende Versuche schalten sich gegenseitig ab.

**Wirkung.** Ein Projekt sieht je Gate, was es kostet und ob es etwas fängt, kann ein neues Gate im Schatten beobachten, bevor es blockiert, und bei gerissener Leitplanke automatisch zurückbauen. Preis: Jeder Gate-Lauf schreibt eine Zeile, und jede Abschwächung kostet eine Owner-Zeile.

**Update.** Keine Schritte. Optional: Bugs mit `cause:*` und `channel:*` labeln und für Epics im Mandat `outcomes.usable` setzen (etwa `label:acceptance`), damit `outcomes` die Abdeckung zeigt.

Details: [Plan](docs/analysis/2026-10-12-closed-loop-plan.md)

## v2.67.0 — Optimierungsvertrag mit eingefrorenen Kriterien und Flow-Messung · 2026-10-12

**Warum.** Der Owner wollte einen Prozess, der sich selbst verbessert: beobachten, Ursache finden, Verbesserung unabhängig prüfen, begrenzt einsetzen, Wirkung bewerten. Dafür fehlten ein Vertrag, der Kriterien vor dem Versuch festlegt, und eine Messung von der ersten Phase bis zum Deploy.

**Was sich ändert.**
- `docs/process/optimization.md` beschreibt den Regelkreis; `optimize.py` führt je Verbesserung einen Record unter `.process-work/optimizations/`.
- Vor `piloting` braucht es ein Mandat (`docs/process/optimization.local.json`), Budgets und eine unabhängige `REVIEWED`-Zeile; danach sind Kriterien, Grenzen, Laufzeit und Budget byte-genau eingefroren.
- Ein Mechanismus im Versuch fragt `optimize.py active <flag>` (Zweifel heißt aus); übernehmen darf der Owner, der Steward nur mit `adopt` im Mandat, nie der Implementierer.
- `process_kpis.py flow [--issue N]` verfolgt ein Issue bis Deploy oder Merge: Arbeits- und Wartezeit, Tokens, Owner-Entscheidungen und Folgefehler über den Commit-Trailer `Regression-of: #N`.
- `graph.py build|context|missed` leitet Kanten aus Plänen, Testkarte, git-Co-Change und REVIEW-Zeilen ab und empfiehlt nur, ohne je ein Gate einzuengen.
- Der Steward bekommt den Abschnitt „Improvement loop“ (täglich, nicht pro Tick).

**Wirkung.** Ein Projekt kann Prozessänderungen als begrenzten Versuch fahren, ohne dass jemand nachträglich die Kriterien lockert, und sieht, wo ein Issue Zeit und Tokens verliert. Ohne Mandat und Records ändert sich nichts.

**Update.** Keine Schritte.

Details: [Konzept und Review](docs/analysis/2026-10-12-self-improving-process.md)

## v2.66.0 — Eine Regel für eigene Pläne, Plan-Review fail-closed · 2026-10-12

**Warum.** Dispatch zählte nur hinzugefügte Pläne: Ein Branch, der den main-Plan seiner Issue änderte, ging ohne Plan-Review direkt nach execute. Dazu urteilte `plan_review_due` bei unerreichbarem origin oder nicht-UTF-8-Ausgabe von git falsch oder stürzte ab.

**Was sich ändert.**
- Eigen ist ein vom Branch hinzugefügter Plan oder ein Basisplan, der eine Issue des Branches deklariert; Dispatch und Zug nutzen dieselbe Regel.
- Ändert ein Branch den main-Plan einer Issue, für die er dispatcht wurde, startet eine Plan-Review, und ihr Pass gibt die Chain frei.
- Ein Paket für #72 auf `70-pkg-…` prüft den Plan seines Epics #70 nicht.
- Prompt und Wartemeldung der Plan-Review nennen die fälligen Pläne mit Pfad und verlangen einen Pass je Plan.
- Im Zweifel wählt dispatch die Code-Review: bei unerreichbarem origin, in einer Remote-Session, bei `--dry-run` und bei nicht-UTF-8-Ausgabe von git.
- Im Zug gilt ein Branch, der einen aktiven Plan löscht, nicht mehr als „unlesbar“, und ein umbenannter Plan zählt nur einmal.

**Wirkung.** Ein geänderter Plan geht nicht mehr an der Plan-Review vorbei, und unklare Lage führt in die sichere Richtung. Ein Branch, der einen main-Plan ändert, braucht dafür vorher einen `-plan`-Pass, und `start --phase review` wird für ihn zur Plan-Review.

**Update.** Keine Schritte.

Details: #207 #204 #201

## v2.65.0 — Umgebungs-Preflight vor jedem Testlauf · 2026-10-10

**Warum.** In Kenni kam ein kaputtes Worktree-venv an einem Tag dreimal als rote certify- und Operator-Tests an; in v2.64 hatte nur der Zug ein `--preflight`.

**Was sich ändert.**
- `testing.local.json` kennt `preflight` (argv ohne Shell) und `preflight_timeout` (Standard 600 s).
- Er läuft einmal vor dem ersten Testbefehl, im pre-push-Rahmen, bei `run --certify` und bei Läufen von Hand; ein Zertifikatstreffer braucht ihn nicht.
- Ist er rot, läuft kein Test, es entsteht kein Stempel und kein Zertifikat, und der Lauf endet mit Exit 2.
- Der Zug nimmt ihn als Standard für `--preflight` mit demselben Zeitlimit; ein hängender Preflight wird samt Prozessgruppe beendet, `--preflight ""` läuft ohne.
- Beim Push laufen die Prozess-Gates vor dem Preflight.

**Wirkung.** Ein kaputter Host zeigt sich als Umgebungsfehler statt als roter Test und verbraucht keine Testläufe.

**Update.** Keine Schritte.

Details: #209

## v2.64.0 — Ein Testpfad: Auswahl, Lanes und Zertifikate aus Daten · 2026-10-10

**Warum.** `testing.md` beschrieb vier Regeln für Testauswahl und Lanes, die jedes Projekt selbst bauen musste. Kenni baute `lane.py`, pre-push und Selektoren selbst, und `certify` ließ dort für eine Ein-Datei-Änderung die volle Suite laufen.

**Was sich ändert.**
- `docs/process/testing.local.json` beschreibt je Stack Runner, Test-Globs, Map, `select`, `merge_suite`, Lanes und `certificate_env`; fehlt sie, laufen nur Gates, ist sie kaputt, wird der Push verweigert.
- `test_select.py plan|run|check` ist die eine Auswahlregel für Hook, `certify` und Handlauf; `check` meldet veraltete Pins und Map-Ziele.
- `lane.py` hält die Lanes `scoped` und `full` für alle Stacks eines Pushs gemeinsam; bleibt die Lane belegt, läuft kein Test.
- Zertifikate `push` und `merge` gelten für einen unveränderten Baum; ein Merge-Push ohne Zertifikat führt `merge_suite` aus, sonst je Stack `full`.
- `pre_push.py` ist die eine Abfolge jedes Pushs; `PROCESS_SKIP=gates|tests` ist der geloggte Owner-Notausgang, `gates.local.json` kennt `exec` und `paths`.
- Der Train kennt `--preflight CMD` und schreibt nach grüner Suite das Merge-Zertifikat; `finish.py --tests CMD` mit `merge_suite` ebenso. **Vertragsänderung:** `--tests-passed` schreibt keins.

**Wirkung.** Ein Projekt liefert Daten statt eigener Skripte, eine Ein-Datei-Änderung wählt nur ihre Tests, und eine grüne Merge-Suite läuft im Push nicht noch einmal.

**Update.** Für Kenni:
1. `testing.local.json` mit den Stacks schreiben, `unmapped: "skip"` und `merge_suite` auf das Merge-Target setzen; `.githooks/pre-push` auf `exec uv run scripts/process/pre_push.py "$@"` reduzieren.
2. `finish --tests-passed` durch `finish --tests <merge_suite>` ersetzen, sonst läuft die Suite im Push.

**Geänderte Abschnitte.** `testing.md` („One test path“), `train.md`, `failure-catalog.md`, BOOTSTRAP

Details: #206

## v2.63.0 — Plan-Review wird erkannt, Codex-Block zählt erst ab Score 80 · 2026-10-10

**Warum.** In Kenni (#2480, #2483) wurde ein Plan nach seinem Plan-Pass geändert, die Review-Session startete ohne `--plan-review` und brach mit „kein Code“ ab. Außerdem verhinderte eine Projektregel den Plan-Pass, sobald Codex blockte, obwohl die unabhängige Bewertung bei 75 lag und nur ein Residuum offen war.

**Was sich ändert.**
- `dispatch.py start --phase review` startet ein Plan-Review selbst, wenn der Branch nur Pläne und Bookkeeping ändert und ein eigener Tier-2+-Plan keinen Pass für seinen aktuellen Text hat.
- Maßgeblich ist der Stand, den die Session prüft; kann git die Frage nicht beantworten, bleibt es ein Code-Review.
- `--plan-review` erzwingt das Plan-Review weiterhin und ist nötig, wenn ein Plan, der schon auf main liegt, auf dem Branch geändert wird (#204).
- Ein Block einer zweiten Modellfamilie zählt erst ab Score 80, wie bei Plan-Reviews (`verification-independence.md`).
- Ein `review.local.md` darf die Rundenzahl verschärfen, nicht die Schwelle.

**Wirkung.** Ein geänderter Plan wird als Plan geprüft statt als Code-Review abgebrochen, und ein Residuum unter der Schwelle verhindert den Plan-Pass nicht mehr.

**Update.** Für Kenni: die eigene Regel anpassen, die die Score-Schwelle verschärft.

Details: #203

## v2.62.1 — Gültige Runde mit gleicher Nummer löst die alte Zeile ab · 2026-10-10

**Warum.** `attest.py` zählt Runde = 1 + blockierende Runden, die Runde nach einem Pass behält also dessen Nummer; v2.62.0 verlangte für die ablösende Vollrunde aber eine höhere. In Kenni #2396 blieb deshalb eine alte formwidrige Delta-Zeile bestehen, und jeder Push blieb verweigert.

**Was sich ändert.** Eine Vollrunde löst die alte Zeile auch bei gleicher Nummer ab, sofern sie ein Pass ist und ihr Head vom alten abstammt.

**Update.** Keine Schritte.

Details: #199

## v2.62.0 — Vier Gate-Lücken aus dem Kenni-Betrieb geschlossen · 2026-10-10

**Warum.** Der Kenni-Steward meldete vier Lücken auf v2.61: hängende Branches nach dem Merge von main (#2240, #2396), ein vom Zug abgewiesener Branch mit aktivem Plan, ein durch `attest --with` stale gemachter Spec-Kit-Plan und `finish.py --tests` mit `shell=True`. Letzteres löste die Security-Scanner der Consumer aus.

**Was sich ändert.**
- Eine überholte REVIEW-Zeile blockiert nicht mehr, wenn eine gültige Vollrunde derselben Arbeit mit höherer Runde und abstammendem Head folgt; sie wird zur Notiz.
- Der Zug zählt den aktiven Plan eines Branches als dessen Arbeit, wenn der Branch ihn hinzufügt oder er eine Issue des Branches trägt.
- Ein Spec-Kit-Plan wird nicht mehr stale durch angehängte Records (REFUTE, ROOT-CAUSE, REVIEW, datierte DECISION), eine beantwortete `DECISION NEEDED` oder das Archivieren.
- `finish.py --tests` läuft ohne Shell: Führende Zuweisungen (`FOO=1 make test`) gelten als Umgebung, Shell-Operatoren werden vor dem ersten Schritt abgelehnt.

**Wirkung.** Branches hängen nach dem Merge nicht mehr fest, die eigene Attestierung entwertet kein Review mehr, und die Scanner schlagen nicht mehr an. Mehrere Teststufen gehören dafür in ein make-Target oder Skript.

**Update.**
1. `finish.py --tests` mit mehreren Stufen oder Shell-Operatoren: in ein make-Target oder Skript legen.
2. Für Kenni: Den Scanner für Merge-Commits im eigenen `.githooks/pre-commit` pflegt Kenni selbst; das Template liefert keinen.

Details: #199

## v2.61.0 — Tier wird nachgerechnet, geänderte Werte werden gesucht · 2026-10-09

**Warum.** In Kenni #2454 schrieb ein Tier-2-Plan den Redirect-Pfad um, an dem der einzige SSRF-Guard hing, ohne dass das Tier nachgerechnet wurde; in #2456 sahen Plan und Review bei einem Image-Tag nur die Paketliste, nicht Makefile, Tests und Doku, und der Zug lief rot. Außerdem startete `template_update.py --help` ein `copier update` im aktuellen Checkout, vermutlich die Ursache von Kenni #2463.

**Was sich ändert.**
- Ab Tier 2 nennt der Plan die berührte Grenze und ihren unabhängigen Guard (`file:line`); ist der geänderte Code die einzige Durchsetzung, gilt Tier 3.
- `review-checklist.md`, `/plan` und der Plan-Brief in `refute.md` stellen diese Frage; hält das Tier nicht, stoppt das Review und die Arbeit wird neu eingestuft.
- `/plan` inventarisiert geänderte Versionen, Pfade und Konstanten wie eine Umbenennung und zitiert die Suche; das Code-Review sucht den alten Wert selbst noch einmal.
- `template_update.py` liest Argumente mit argparse: `--help` ändert nichts, unbekannte Argumente und ein Verzeichnis ohne `.copier-answers.yml` werden vor copier abgelehnt.

**Wirkung.** Eine Änderung an der einzigen Durchsetzung eines Guards wird als Tier 3 geprüft, ein Wert, der an mehreren Stellen steht, wird vor dem Zug gefunden, und `--help` ist wieder harmlos.

**Update.** Keine Schritte.

Details: #197

## v2.60.0 — Mechanische Tasks laufen auf Haiku · 2026-10-09

**Warum.** Seit v2.58.0 schneidet `/plan` Tasks so, dass ein kleines Modell sie ohne eigene Entscheidung ausführen kann; die Klasse `mechanical` lief trotzdem auf Sonnet.

**Was sich ändert.** In `model-policy.json` zeigt `classes.mechanical.execute` jetzt auf `claude-haiku-5`; `[design]`-Tasks bleiben auf Opus, Review und Refute folgen weiter dem Tier.

**Wirkung.** `[mechanical]`-Tasks laufen mit dem Update auf dem kleineren Modell.

**Update.** Wer bei Sonnet bleiben will, setzt in `model-policy.local.json`: `{"classes": {"mechanical": {"execute": "claude-sonnet-5"}}}`.

## v2.59.1 — Der Zug testet einen schon grünen Baum nicht noch einmal · 2026-10-09

**Warum.** Im Kenni-Zug 20261009-0935 sah die Bisektion main+#2445 grün; nach dem Abwerfen von #2456 lief der Neubau, also derselbe Baum, noch einmal 25 min durch die Suite. Ein reiner Doku-Branch hielt die Lane so fast zwei Stunden.

**Was sich ändert.** `judge` überspringt die Suite für Bäume, die im selben Zug schon grün waren; die Gates laufen weiter.

**Update.** Keine Schritte.

## v2.59.0 — Der Zug wiederholt einen roten Lauf günstig · 2026-10-09

**Warum.** Der Zug baute einen roten kombinierten Baum bisher immer neu und ließ die ganze Suite noch einmal laufen, auch bei deterministischem Rot. In Kenni kostete das bei einem 25-minütigen `test-merge` einen zweiten 24-Minuten-Lauf vor dem Drop.

**Was sich ändert.**
- Rote Gates laufen noch einmal auf demselben Worktree, bei Grün danach die Suite; das Log nennt Entscheidung und Grund.
- Bei roter Suite führt `--retry` den Projektbefehl auf demselben Worktree aus; ohne `--retry` wird wie bisher neu gebaut.
- `--retry` wiederholt, was fehlschlug und was nicht lief, damit Stufen hinter der ersten roten nicht ungetestet gemergt werden.
- Hinterlässt der erste Lauf etwas, das git sieht, wird neu gebaut; die Suite-Ausgabe gehört daher in die gitignore.

**Wirkung.** Ein deterministisches Rot kostet nur noch den Wiederholungslauf der Fehlschläge, und der Schutz vor Flakes bleibt.

**Update.** Für Kenni:
1. Die Suite als `make -k test-merge` laufen lassen, damit jede Stufe einmal läuft.
2. `--retry "make test-merge-retry"` über `TRAIN_ARGS` oder das `train`-Target übergeben; je Stufe laufen nur die fehlgeschlagenen Tests.

Details: #193

## v2.58.0 — Ein Plan wird unabhängig geprüft, bevor Code entsteht · 2026-10-09

**Warum.** Zwischen Plan und execute las niemand den Plan unabhängig; der erste unabhängige Blick kam mit dem Code-Review. In Kenni #2454 deckte ein Tier-2-Plan alle acht ACs ab und hatte trotzdem zwei Lücken, die erst nach einer vollen Execute-Runde aufgefallen wären.

**Was sich ändert.**
- `review-checklist.md` beginnt jeden Abschnitt mit „Plan decides:“; der Plan entscheidet dort für die berührten Dimensionen, das Code-Review prüft den Code dagegen.
- Tier 2: Ein frischer Subagent prüft den Plan mit dem Plan-Brief in `refute.md`, der Planer attestiert mit `attest.py --plan-review --commit`.
- Tier 3: Eine eigene Plan-Review-Session mit zweiter Modellfamilie prüft den Plan.
- `dispatch.py chain` stellt execute erst ein, wenn jeder eigene Tier-2+-Plan einen bestandenen Plan-Review für seinen aktuellen Text trägt.
- `/plan` schneidet Tasks möglichst als `[mechanical]` (exakte Dateien, Contract, Test, Befehl); was ein Urteil braucht, wird `[design]`.
- Prüfungen, die `.process-work/` lesen, sind Gates statt Tests hinter dem Baum-Stempel.

**Wirkung.** Lücken im Plan fallen vor dem Code auf, und mehr Tasks laufen auf dem kleinsten Modell. Grenze: `chain` handelt nur auf lokalen Sessions, nach einem Plan-Review auf einem anderen Host stellt der Steward execute selbst ein.

**Update.** Für Kenni: Laufende Tier-2+-Pläne brauchen vor execute einen Plan-Pass; eine Arbeit, deren execute schon läuft, ist nicht betroffen. Die mechanische Zelle in Kennis `model-policy.json` kann auf ein kleineres Modell zeigen.

**Geänderte Abschnitte.** `/plan`, `/review`, `workflow.md` (Plan), DoR R3, `tower.md`, `refute.md`, Copilot-Prompts

Details: #192

## v2.57.1 — Gemeinsame Dateien halten geprüfte Branches nicht auf · 2026-10-08

**Warum.** Ein Kandidat stieg nicht in den Zug ein, wenn er eine Datei mit einem Branch an Bord teilte. In Kenni wartete so ein ganzer Zuglauf auf drei geprüfte Branches, nur wegen eines gemeinsamen Tests, Contract-Dokuments oder einer Registry-Datei.

**Was sich ändert.** Git führt den Batch in Einstiegsreihenfolge zusammen und die volle Suite läuft auf dem kombinierten Baum; nur bei echtem Konflikt fliegt der spätere Kandidat mit `blocked` raus und rebased.

**Wirkung.** Branches, die verschiedene Stellen derselben Datei ändern, fahren zusammen. Bekannte Grenze: Wird B nach einer Kollision mit C als Verursacher entfernt, verpasst C den Zug trotzdem; sicher kollidierende Kandidaten zählen bei `--min-candidates` mit.

**Update.** Keine Schritte.

## v2.57.0 — Zug und Sessions warten nicht mehr auf Pre-Pushes · 2026-10-08

**Warum.** Am 08.10. hielten in Kenni serielle Pre-Pushes die `scoped`-Lane den ganzen Vormittag. Ein execute-Start wurde stundenlang abgewiesen, und es fuhr nur ein Zug, während fünf Kandidaten mit bestandenem Review warteten.

**Was sich ändert.**
- Der Zug (`departure`) wartet nicht mehr auf eine belegte `scoped`-Lane, sondern fährt die Suite mit `nice` auf `full` neben den kurzen Läufen.
- Ein Session-Start, auch execute, wird bei belegter `full`- oder `scoped`-Lane nicht mehr abgewiesen; nur die Testläufe warten an der Lane.
- Die Gates laufen schon vor `planned` im Plan-Prompt und in `/plan`; `chain` startet bei rotem Plan-Worktree kein execute und nennt den Grund.
- Eine Session startet auf dem Stand von origin: zurückliegende Worktrees werden vorgespult, abweichende abgewiesen; ein Review weist einen Worktree vor origin ab.
- Nach einem roten Batch entfällt die Suite auf dem nackten main, wenn der Zug diesen Baum schon grün sah (`green-suites`), außer vor dem Beschuldigen eines Passagiers.

**Wirkung.** Der Zug fährt neben den Pre-Pushes, execute-Starts warten nicht mehr, und Planfehler fallen vor execute auf. In Kenni scheiterte der Push dreißigmal pro Branch an einer fehlenden `design-contract:`-Zeile.

**Update.** Keine Schritte. Für Kenni: lokale Schritte in `run_issue.sh` (`gate_runner`, Nachziehen auf origin) zurückbauen; der Zug fährt ohne `--force`.

Details: Kenni #2441, #2446

## v2.56.1 — Review-Bundle bricht das Issues-Gate nicht mehr · 2026-10-08

**Warum.** Das Issues-Gate las jede `.md` in `.process-work/reviews/` als Report, auch das gitignorte Review-Bundle (`*.bundle.md`), und der Push scheiterte, weil ihm der `review:`-Kopf fehlt. In Kenni passierte das zweimal an einem Tag.

**Was sich ändert.** Von git ignorierte Dateien zählen nicht mehr als Reports, und `testing.md` beschreibt, wie Testauswahl und Lane-Skript aussehen sollen.

**Update.** Keine Schritte. Für Kenni: Auswahl (`Makefile`) und `scripts/lane.py` bleiben Kennis Code, mit Test-Unterpaketen und einer Lane-Haltung pro Push; Haltezeit vorher und nachher in #184 festhalten.

Details: #186, #184

## v2.56.0 — Debug-Methode, Brainstorm in Runden, geprüfte Review-Blocks · 2026-10-08

**Warum.** Ein Vergleich ohne Bias mit Matt Pococks `skills` v1.3.1 und Claude Codes `code-review`-Plugin zeigte Methoden, die dem Prozess fehlten. Übernommen wurde nur das; keine neuen Gates, keine neuen Artefakte.

**Was sich ändert.**
- Debug folgt einer festen Reihenfolge (`workflow.md`): rote Schleife, reproduzieren, falsifizierbare Hypothesen, Regressionstest an der Naht, Commit mit bestätigter Hypothese.
- Brainstorm stellt Fragen gebündelt in Runden, je mit einer Empfehlung; mit Spec Kit hält `/speckit-clarify` die Antworten fest.
- Ein blockierender Befund nennt sein Fehlerszenario; ein Defekt, dessen Weg nicht durch die Änderung führt, ist vorbestehend und damit ein Issue statt eines Blocks.
- Ein frischer Prozess bewertet jeden Block (0/25/50/75/100); unter 80 wird er zum Rest-Befund, und was Linter, Typprüfer oder Tests fangen, blockiert nie.
- Jede Review-Linse berichtet in höchstens etwa 400 Wörtern, das Schwerste zuerst, und schließt mit „Merge danger“.
- `review-checklist.md` bekommt „Silent failures“, `testing.md` nennt tautologische und an Interna hängende Tests, `THIRD-PARTY-NOTICES.md` führt die übernommenen Quellen.

**Wirkung.** Debug-Sessions und Reviews folgen einer festen Methode; ein Block ist belegt statt vermutet, und schwache Befunde halten den Merge nicht auf.

**Update.** Keine Schritte. Für Kenni: Die Review-Session lässt jeden Block vor dem Attestieren von einem frischen Subagenten bewerten (günstiges Modell genügt); Kennis Refute-Panel kann schmaler werden (Steward-Brief, Punkt 2).

## v2.55.0 — Review-Gate prüft Inhalt statt Historie · 2026-10-08

**Warum.** Das Gate leitete aus der Commit-Historie ab, ob ein Review noch gilt, und ließ geprüfte Arbeiten nach einer Integration als ungeprüft dastehen; in Kenni lagen drei Arbeiten mit Registry-Änderung auf einem Branch. Zudem ging eine Konfliktauflösung auf die eigene Seite durch, auch wenn sie `main`s Änderung verwarf.

**Was sich ändert.**
- Eine Datei am gepushten Tip gilt als geprüft, wenn ihr Inhalt git's Merge aus Integrationszweig und geprüften Heads entspricht; kollidierende Pfade gelten nie als geprüft.
- Ein konfliktfreier Rebase oder Merge von `main` lässt ein Review mit Fork-Point-Basis gültig (#158), und sauber mergbare geprüfte Arbeiten gelten zusammen als geprüft.
- Strenger: Jede Konfliktauflösung braucht eine neue Runde, und ein Commit, der eine geprüfte Datei auf `main`s Stand zurücksetzt, ist ungeprüft.
- Jeder git-Fehler bedeutet „veraltet“ (fail closed); der schwächere `--cc`-Ersatz nach gescheitertem `merge-tree` entfällt.
- `/review` sagt jetzt: Rebase oder Merge von `main` vor Runde 1; eine spätere konfliktfreie Integration behält das Review.

**Wirkung.** Nur noch echte Konflikte kosten eine neue Review-Runde. Ein Urteil dauert median 0,05 s statt 25 s, und rund 400 Zeilen Gate-Code samt 28 Tests entfallen.

**Update.** Voraussetzung ist git 2.38 oder neuer (`merge-tree --write-tree`). Für Kenni: Branches mit Konfliktauflösung brauchen eine neue Runde, ein konfliktfreier Rebase nicht mehr.

Details: [Plan](docs/analysis/2026-10-07-review-gate-teardown.md) #158, Kenni #2439

## v2.54.2 — Review-Gate ohne Timeout auf großer Historie · 2026-10-08

**Warum.** In Kenni lief das Review-Gate 936 s und wurde vom Gate-Runner nach 600 s abgebrochen; der Zug stand mit vier fertigen Kandidaten stundenlang.

**Was sich ändert.** Die Stale-Prüfung fragt git jede Tatsache nur einmal pro Lauf, und ein abgebrochenes Gate nennt die laufende und die längste fertige Phase.

**Wirkung.** In Kenni sank der Lauf auf einem gepushten Bereich von 900 Commits von 172 s auf 92 s, die Stale-Prüfung von 39 s auf 7,5 s. Ein Timeout liest sich jetzt als Leistungsproblem mit benannter Phase statt als Urteil.

**Update.** Keine Schritte. Für Kenni: Den lokalen Patch aus #2436 an `check_review.py` und `gate_runner.py` mit dem Update fallen lassen (eigene Gate-Code-Änderungen wären sonst eine Tier-3-Migration).

Details: #182, Kenni #2436

## v2.54.1 — Commands und Prompts nennen Inventar- und REVIEW-Regel · 2026-10-07

**Warum.** Die Regel „ein Owner pro Akzeptanzkriterium“ stand nur in Modul-Doku und Review-Checkliste, das Review fand Verstöße erst eine Runde später. Der Copilot-Review-Prompt und `AGENTS.md` ließen die `REVIEW`-Zeile von Hand schreiben, ohne `base` und `head` aus dem Bundle.

**Was sich ändert.** `/execute` und der Copilot-Execute-Prompt nennen die Owner-Regel, und Copilot-Review-Prompt und `AGENTS.md` schreiben die `REVIEW`-Zeile mit `attest.py`.

**Update.** Keine Schritte.

## v2.54.0 — Zwei Gates weniger, ein Owner pro Akzeptanzkriterium · 2026-10-07

**Warum.** In Kenni standen in einem Monat 12 `GRADE`-Zeilen gegen 126 `REVIEW`-Zeilen, und was sie messen sollten, lesen `rounds` und `models` bereits aus den Review-Records. Das Gate `ac-text-drift` verglich den Text eines Kriteriums in Spec und Inventar, weil beide ihn trugen.

**Was sich ändert.**
- Das GRADE-Gate entfällt samt `process_kpis.py convergence` und Rework-Zählung in `cost`; `workflow.md`, die Tasks-Vorlage und `speckit.md` verlangen keine `GRADE`-Zeilen mehr.
- Das Modul `telemetry` bleibt als Cockpit, alte Zeilen bleiben als Historie, ein Manifest mit `telemetry: true` bleibt gültig.
- Der Text eines Akzeptanzkriteriums hat einen Ort: bis zum Merge Spec oder Issue, danach das Inventar; sonst steht nur die ID.
- Die liefernde Änderung schreibt den Inventareintrag aus den finalen `AC-n`-Zeilen als letzten Schritt vor dem Review-Bundle.
- `ac-text-drift` entfällt; ob Eintrag und Spec zusammenpassen, prüft das Review (neue Frage in `review-checklist.md`).

**Wirkung.** Zwei Gates weniger, und kein Text steht mehr an zwei Orten, die sich auseinanderentwickeln können.

**Update.** Keine Schritte. Für Kenni: `test_process_kpis_process.py` und `test_human_digest_process.py` erwarten `check_telemetry.py` und die `convergence`-Ausgabe und müssen angepasst werden; das eigene `ac-text-drift`-Skript in `gates.local.json` bleibt unberührt.

## v2.53.0 — Schlankeres Review-Gate: Digest und Ankerkette entfallen · 2026-10-07

**Warum.** `diff=<sha256>` war `sha256(git diff base head)`, also eine Funktion der beiden SHAs in der Zeile, und brauchte Nachrechnen, Integritäts-Ledger, Cache und Fetch-Stempel. Auch die Delta-Ankerkette bei Tier 3 brachte dem Gate mehr Code als Prüfwert.

**Was sich ändert.**
- Diff-Digest, Integritäts-Ledger und `PROCESS_REVIEW_INTEGRITY`/`--full` entfallen; `attest.py` schreibt nur `base` und `head` und prüft den Fork-Point.
- Delta-Bundles (`--since`) sind auf jedem Tier eine Lesehilfe, das Verdict bindet immer den ganzen Branch; `mode=delta` und die Tier-3-Ankerkette entfallen.
- Ein leeres Delta wird benannt, ein `--since` ohne Commit und ein älteres Delta-Bundle werden verweigert.
- Ein stehender Block wird am Tip gelesen; ein vom Bereich gelöschter Block-Eintrag steht nicht mehr.
- Altdaten bleiben gültig: Zeilen mit `diff=` und `mode=` werden gelesen, die Felder ignoriert, und jede Zeile mit `base`/`head` gilt als volle Runde.

**Wirkung.** `check_review.py` sinkt von 3.080 auf 2.683 Zeilen, mit Bundle, `attest` und Tests fallen rund 1.450 Zeilen weg. Der Prüfer sieht bei einem leeren Delta nicht mehr keinen Code und bürgt trotzdem für den Branch.

**Update.**
1. Ein Branch, der beim Update mitten in den Review-Runden steckt, braucht ein Review vom Fork-Point; gemergte Zeilen bleiben gültig.

Details: [Plan](docs/analysis/2026-10-07-review-gate-teardown.md)

## v2.52.0 — Weniger Prozess-Mechanik: nur echte Fehler blocken · 2026-10-07

**Warum.** Gemessen in Kenni fiel die Zahl abgeschlossener Arbeiten mit Review von 70 (26.08.–08.09.) auf 18 (23.09.–07.10.), der Anteil blockender Reviews stieg von 5 % auf 33 %. Am 07.10. blockierte sich der Prozess mindestens sechsmal selbst, etwa als `attest` zwei `pass` verweigerte, weil `round=6` statt `round=5` in der Zeile stand (Kenni #2396).

**Was sich ändert.**
- Template-Updates mit release-gleichem Gate-Code sind keine Tier-3-Migration mehr (eigene Änderungen bleiben Tier 3); `releases.md` empfiehlt Updates alle zwei bis vier Wochen.
- `attest.py` verweigert keine Buchhaltung mehr: Zu hohe `--round` und falsch nummerierte `ROOT-CAUSE`-Zeilen sind nur Hinweise, und `--with <Bericht>` committet Bericht und Planzeilen mit der REVIEW-Zeile.
- Nur ein Fehler, auf den jemand stößt, darf blocken; Formulierungen sind `nit`, und minor- oder nit-Funde ergeben ein `pass` mit Restpunkten.
- Ab dem zweiten Block am selben Element entscheidet die Fix-Session über Inkrement oder Umbau; nach dem dritten entscheidet der Owner einmal endgültig.
- Beantwortete oder durchgestrichene `DECISION NEEDED`-Zeilen halten den Zug nicht mehr an, und Plan-, Review- und Brainstorm-Sessions starten auch bei belegter `scoped`-Lane (#177).
- Ein Push nur mit Prozessdatensätzen fährt die Prozess-Gates ohne Suite; der Tower zeigt `balance` und meldet `process-heavy` über 40 % Prozessanteil.

**Wirkung.** Weniger Selbstblockaden durch Buchhaltung und Formulierungen, und ein Template-Update kostet keine Tier-3-Runden mehr (v2.51.1 brauchte drei). Cross-Model-Review bei Tier 3, Refute vor der ersten Runde und der Zug mit voller Suite bleiben.

**Update.** Keine Schritte. Für Kenni: `review.local.md` §11 schickt bisher jede Runde nach der zweiten zum Owner und sollte stattdessen die eine Owner-Entscheidung pro Deckel übernehmen.

Details: #177, Kenni #2396, #2397, #2416

## v2.51.1 — Strikter Override-Guard und Korrekturen für Worktrees · 2026-10-07

**Warum.** Der Guard gegen `model:`-/`effort:`-Overrides in Phase-Dateien musste das Frontmatter so lesen wie Claude Code selbst (#173/#174), und mehrere Fehler traten in Kenni in Worktrees, bei `say`, bei der Slot-Zählung und bei Spec-Plänen auf.

**Was sich ändert.** `dispatch` liest das Phase-Frontmatter strikt ohne PyYAML und verweigert uneindeutige Overrides; dazu kommen Korrekturen für Worktrees, `say`, Slot-Zählung und Spec-Pläne.

**Update.** Keine Schritte. Für Kenni: Die lokale Abweichung aus #2393 mit dem Update fallen lassen.

Details: #170, #173, #174, #175, Kenni #2399, #2405, #2411, #2412, #2414

## v2.51.0 — Effort pro Policy-Zelle, Tier-3-Review auf Opus xhigh · 2026-10-05

**Warum.** Eine Zelle in `model-policy.json` war nur ein Modellname, ohne Effort und ohne eigenen Startbefehl. Zudem setzte in Kenni ein `model:`-Override im Frontmatter einer Command-Datei Pläne wochenlang still auf ein anderes Modell (#2317, #2299).

**Was sich ändert.**
- Eine Zelle in `model-policy.json` ist ein Modellname oder `{"model": …, "effort": …, "command": …}`; `model-policy.local.json` ersetzt sie ganz.
- Effort-Stufen sind `minimal`, `low`, `medium`, `high`, `xhigh`, `max`.
- Der Startbefehl kennt `{effort}` und lässt sich pro Zelle setzen (Zelle > `phases.<phase>.command` > `command`), etwa um nur das Tier-3-Review auf Codex laufen zu lassen.
- Das Tier-3-Review läuft statt auf `claude-fable-5-1` auf `{"model": "claude-opus-5", "effort": "xhigh"}`, die Attestierung ist damit `single-family`.
- `dispatch start` verweigert, wenn die Command-Datei `model:` oder `effort:` im Frontmatter setzt (`inherit` ausgenommen); ein Template-Test hält alle Dateien frei davon.
- Worker bekommen `PROCESS_EFFORT`, Berichte weisen den Effort aus, und der Tower meldet mit `transcripts` in der Policy Modell-Drift.

**Wirkung.** Modell, Effort und Startbefehl sind pro Aufgabenklasse, Tier oder Phase wählbar, ein stiller Modell-Override ist nicht mehr möglich, und Modell-Drift wird sichtbar.

**Update.**
1. Projekte mit eigenem `command` in der lokalen Policy ergänzen `--effort={effort}` oder setzen die Tier-3-Review-Zelle lokal, sonst verweigert `dispatch start`.
2. Command-Dateien mit `model:` oder `effort:` im Frontmatter bereinigen.

Details: Kenni #2317, #2299, #2244, #2247

## v2.50.1 — Sichere Template-Quelle, Spec-Bereinigung ohne Datenverlust · 2026-10-05

**Warum.** `template_update` reichte eine ungeprüfte Quelle an Copier weiter (mit `GIT_ALLOW_PROTOCOL=ext` ausführbar), und die Spec-Bereinigung konnte Spec-Ordner löschen, auf die Code noch verweist (Kenni #2382). Ablehnungen des Prozesses sagten außerdem nicht, was zu tun ist.

**Was sich ändert.** `template_update` prüft die Quelle gegen die Allowlist, die Spec-Bereinigung löscht keine noch referenzierten Spec-Ordner mehr, und Ablehnungen nennen den Ausweg.

**Update.** Keine Schritte.

Details: #166, #167, #168, #169, Kenni #2382

## v2.50.0 — Gate prüft die Basis einer vollen Review-Runde · 2026-10-05

**Warum.** Seit v2.49.1 schreiben `attest.py` und das Bundle eine volle Runde nur gegen den Fork-Point, das Gate prüfte die Basis bestehender Einträge aber nicht (#160). Außerdem prüfte es das Template am Arbeitsbaum statt am committeten Stand (#161).

**Was sich ändert.**
- Ein `mode=full`-REVIEW-Eintrag zählt nur, wenn seine Basis der Fork-Point von Kopf und Integrationszweig ist; ein falscher Eintrag ist eine fehlerhafte Zeile.
- Ein lokal vorgespultes oder gefälschtes `main`/`master` umgeht die Prüfung nicht; ohne Integrations-Ref gibt es eine Meldung (beim Integrations-Push hart).
- Das Gate prüft das Template immer am committeten Stand; `template_verify --ack` arbeitet am Arbeitsbaum, und ein Ack zählt erst nach dem Commit.
- Auf macOS nennen Git-Befehle der Template-Prüfung den gemeinsamen Bare-Clone per `--git-dir`, `safe.bareRepository=explicit` blockiert sie nicht mehr.
- Das Bundle warnt beratend vor „Übergangstabelle fehlt“: Ein Plan nutzt Zustandsvokabular ohne Abschnitt `## Transitions`; eigene Wörter per `transitions-vocabulary: …` in `review.local.md`.
- Ein zweiter Hinweis, „Regression-Pin fehlt“, erscheint, wenn ein Delta-Bundle Code, aber keine Testdatei ändert.

**Wirkung.** Eine gefälschte Basis zählt nicht mehr als volle Runde; gegen Kennis Journal (1079 Einträge) entsteht auf main kein neuer harter Fehler. Die Wirkung der beiden Hinweise ist noch nicht gemessen.

**Update.** Keine Schritte. Gemergte Alt-Einträge werden nicht geprüft; Einträge außerhalb des gepushten Bereichs nennt eine einzige Sammelnotiz.

Details: #160, #161, #163

## v2.49.1 — Eine Merge-Basis oder keine, Template-Quelle abgesichert · 2026-10-05

**Warum.** Bei mehreren Merge-Basen wurde still eine gewählt (Kenni #2381), und eine Template-Quelle wie `--upload-pack=…` erreichte einen Git-Aufruf. Kenni hatte dazu in #2352 lokale Fixes gemacht, die jetzt auf den aktuellen Code übertragen sind.

**Was sich ändert.** Keine oder mehrere Merge-Basen sind jetzt ein Fehler, und die Template-Prüfung weist ungültige Pfade und nicht erlaubte Quellen ab.

**Update.** Keine Schritte. Für Kenni: Das lokale Delta aus #2352 mit dem Update ablösen (#2383).

Details: #160, #161, Kenni #2352, #2381, #2383

## v2.49.0 — Warten ohne Abfragen, Berichte aufräumen, Modell pro Klasse · 2026-10-05

**Warum.** Kenni hält 58 MB in 983 Berichtsdateien unter `.process-work/reviews/`, die das Gate bei jedem Lauf liest. `/steward` wartete über einen harness-eigenen Monitor auf neue Reports, und mechanische Teilaufgaben ließen sich nicht gezielt auf ein günstigeres Modell legen (#157).

**Was sich ändert.**
- `tower.py --wait` blockiert ohne Modell-Turns, bis ein Report mit einem der `--states` kommt, und gibt ihn als JSON aus; `/steward` nutzt es.
- `--json --section NAME` gibt nur die genannten Teile des Lagebilds aus.
- `tidy.py` entfernt nur Berichte abgeschlossener Arbeit (letztes Urteil `pass`), die älter als `--days`, nicht die neuesten und von keinem Plan oder Journal genannt sind.
- `tidy.py` löscht nur per `git rm` getrackte, mit HEAD inhaltsgleiche Berichte; ohne `--apply` listet es nur mit Größen.
- Nach der ID trägt eine Aufgabe ein Klassen-Token (`[mechanical]`, `[design]`, eigene aus `classes`), das vor Tier und Phase gilt; `dispatch.py policy --class C` nennt das Modell.
- Jeder Subagent-Aufruf nennt sein Modell, der Harness-Standard ist keine Wahl (`tower.md`); Review und Refute folgen weiter dem Tier.

**Wirkung.** Das Warten kostet keine Modell-Turns, Berichtsordner wachsen nicht unbegrenzt, und mechanische Teilaufgaben laufen auf dem günstigeren Modell. Die Wirkung der Klassen ist pro Klasse noch nicht messbar, die Token-Summe pro Issue aus v2.48 zeigt nur die Gesamtwirkung.

**Update.** Keine Schritte.

Details: #157

## v2.48.0 — Tier-3-Folgerunden als Delta, Verbrauch sichtbar · 2026-10-05

**Warum.** Ein Tier-3-Paket downstream brauchte 5 Runden mit je 3 Prüflinsen auf vollen Bundles von 10.400–13.100 Zeilen, weil Tier 3 kein Delta kannte (#155). Die Template-Prüfung klonte außerdem bei jedem Lauf neu (Kenni #2375).

**Was sich ändert.**
- Eine Tier-3-Folgerunde darf ein Delta-Bundle nutzen, wenn sie auf einer vollen Runde für genau diesen Stand oder einer lückenlosen Delta-Kette aufsetzt, sonst zählt es nie als Pass.
- Ein volles Bundle wird erzwungen, wenn das Delta Gate-Code, Vertragspfade, Entscheidungen oder das Tier ändert oder eine im Anker-Bericht nicht genannte Datei berührt.
- Eine Prüflinse läuft in der Folgerunde nur erneut, wenn sie offene Funde hat oder eine berührte Datei nennt.
- `/execute` prüft vor dem Push auch Host-Fähigkeiten, Zugangsdaten und Integrations-Fixtures aus dem Plan; was sich nicht prüfen lässt, ist `DECISION NEEDED`.
- Jeder Report trägt ein Modell; `/finish` nennt die Output-Tokens des Issues (Policy-Schlüssel `transcripts`) und schreibt den `done`-Report selbst, `process_kpis.py cost --issue N` zeigt sie auch.
- Die Template-Prüfung nutzt einen gefilterten Klon pro Prozess statt zwei `ls-remote` plus vollem Klon; offline scheitert sie weiter hart.

**Wirkung.** Tier-3-Folgerunden prüfen den Fix statt über 10.000 Zeilen, der Verbrauch pro Issue ist sichtbar, und die Template-Prüfung klont seltener. Die Wirkung ist noch nicht gemessen; Vergleich über `process_kpis.py rounds` und die neuen Token-Zahlen auf der nächsten Tier-3-Arbeit.

**Update.** Keine Schritte.

Details: #155, Kenni #2375

## v2.47.0 — Weniger Review-Runden: Fehlerkatalog und Fragen im Vorfeld · 2026-10-05

**Warum.** In Kenni standen 386 Review-Einträge in drei Wochen, 38 % davon Blocks, und Tier-3-Features brauchten 3–7 Runden. Ein zweites Projekt hatte 10 Blocker, 6 aus dem ersten Entwurf, 2 durch einen Fix und 2 spät gefunden.

**Was sich ändert.**
- `docs/process/failure-catalog.md` ist der eine Ort der Fehlerklassen: die sechs bisherigen aus `refute.md` plus elf neue, je mit Eingabeform, Test und Helfer.
- Die Bedrohungsfrage der Design-Vorlage gilt bei Tier 3 und bei Tier 2 mit hohem Risiko (Gate-Code, Datenverlust, Autorisierung, Migration, Nebenläufigkeit).
- Neu ist der Abschnitt „Transitions“ für Zustandsautomaten, mit Tests je Zeilenklasse und Negativtests (`/execute`); `/plan` inventarisiert bei geänderter Tatsachenberechnung jeden Leser.
- Runde 1 nennt alle Blocker; eine Folgerunde prüft Fix, offene Funde und die Fehlerklasse überall und verlangt bei geändertem Vertrag oder Risikoumfang ein volles Bundle.
- Bei Tier 2 beantwortet das Review die Fragen des Refuters selbst, ein eigener Refute-Lauf nur bei Datenverlust oder Nebenläufigkeit; ab Tier 3 und für Gate-Code bleibt er.
- `process_kpis.py rounds` zeigt je Arbeit Tier, Runden und Blocker nach Ursprung; FINDING-Zeilen haben das optionale Feld `origin=draft|fix|late`.

**Wirkung.** Fehlerklassen werden im Plan abgefragt statt in der dritten Runde gefunden, und Tier 2 spart den eigenen Refute-Lauf. Die Wirkung ist noch nicht gemessen; Vergleich über `rounds` auf den nächsten vergleichbaren Lieferungen.

**Update.** Keine Schritte.

## v2.46.0 — Session-Kontext auf die aktuelle Arbeit begrenzt · 2026-10-05

**Warum.** Beim Start las `process_context.py` alle Pläne und Specs ein, auch die fremden; im Referenzprojekt (43 aktive Pläne, 91 Spec-Ordner) war das der Großteil des Kontexts, nach einer Kompaktierung ebenso bei `rehydrate.py`.

**Was sich ändert.**
- `process_context.py` zeigt nur die aktuelle Arbeit vollständig (per `--issue N`, Branch-Name oder Issue im Branch), alle anderen Pläne und Specs als Index; ohne Zuordnung nur den Index mit Hinweis auf `--issue N`.
- `--all` liefert die bisherige Ausgabe; `--cost` misst weiter über alles und trennt `mandatory` von `available`.
- `rehydrate.py` zeigt nach der Kompaktierung ebenso nur die aktuelle Arbeit vollständig, der Rest steht als höchstens 10 Indexzeilen.
- `publish_and_prune --stage` verweigert Formen wie `GH-12`, statt die Issue zu raten.
- `tools/release.py` startet die volle Suite parallel, wenn pytest-xdist installiert ist (gemessen 465 s); sonst läuft sie seriell.
- doc-drift meldet einen Verweis auf eine fehlende optionale `*.local.*`-Datei nicht mehr als Drift.

**Wirkung.** Im Referenzprojekt sinkt `process_context` von 428.644 auf etwa 19.000 Zeichen (−96 %) und `rehydrate` von 84.359 auf 6.973 (−92 %). Nichts fällt still weg, der Rest bleibt im Index.

**Update.** Keine Schritte.

Details: #140

## v2.45.0 — Tag und Release nur nach grüner CI, weniger Doppelprüfungen · 2026-10-03

**Warum.** Tag und Release liefen ohne jede Suite und konnten CI umgehen. Zugleich prüfte der Prozess doppelt: Linux lief als `portable-smoke` neben dem Job `test`, und `fix-streak` wurde bei jedem Gate-Lauf neu berechnet.

**Was sich ändert.**
- `portable-smoke` läuft nur noch auf macOS und Windows; Linux deckt der Job `test` ab.
- Vor Tag und Release verlangt `tools/ci_evidence.py` einen erfolgreichen `push`-Lauf von `ci.yml` auf `main` für exakt den Ziel-Commit.
- `release-tag.yml` (auch bei `replace`) und `release-publish.yml` prüfen das und laufen nur noch von `main`.
- Eine nicht-hexadezimale `sha` bricht ab, statt still HEAD zu taggen.
- `fix-streak` ist kein Gate mehr; das Review-Bundle enthält den Hinweis einmal pro Runde als Abschnitt „Fix streak“, die Regeln 4 und 6 bleiben.
- `tools/release.py` behält den lokalen Lauf, `--no-suite` bleibt Opt-in, und die Remote-Schritte nennen das Warten auf CI auf `main`.

**Wirkung.** Tag und Release können CI nicht mehr umgehen. Der Wegfall des Linux-Smoke spart pro CI-Lauf etwa 16 s Runner-Zeit plus Einrichtung; verloren geht nur die `::error::`-Annotation für Linux-Fehler.

**Update.**
1. Ist `portable-smoke (ubuntu-latest)` ein Required Check, ihn aus der Branch-Protection nehmen.

## v2.44.1 — Ein Owner für Aufgaben-Zuschnitt und `[P]` · 2026-10-03

**Warum.** Die Doku widersprach sich: `/execute`, `workflow.md`, die Tasks-Vorlage und die Speckit-Moduldoku verlangten „ein atomarer Commit pro Task“, `/plan` und `commits.md` erlaubten zwei Commits.

**Was sich ändert.** Überall gilt: Eine Aufgabe ist fertig, wenn ihr Verhalten grün ist (ein oder zwei Commits), und `/plan` ist einziger Owner für `[P]`.

**Wirkung.** Der Commit-Widerspruch und die verstreuten `[P]`-Regeln sind weg; es gibt kein neues Gate und keine neue Phase.

**Update.** Keine Schritte.

## v2.44.0 — Fehler früher vermeiden, ohne neue Pflichtschritte · 2026-10-03

**Warum.** Vorhandene Prozessschritte widersprachen sich: `/execute` verbot, was „Check existing code first“ verlangte, die Tasks-Vorlage stand gegen `/plan`, `testing.md` gegen sich selbst, und die Speckit-Doku gegen ein Gate, das jede Begleitdatei hart scheitern ließ.

**Was sich ändert.**
- Spec Kit kennt eine Aufgabe pro Verhalten (Test, Rot, Umsetzung, Grün); Vorlage, Gate-Meldung, Doku und Constitution sagen dasselbe.
- Bestehende Pläne mit getrennten Test- und Umsetzungsaufgaben bestehen das Gate weiter, eine Story ohne Testbezug fällt weiter durch.
- Die Inventur bei Umbenennen, Entfernen und Verschieben gehört in die Aufgaben des Plans; `/execute` gleicht vor dem Push nur den Diff mit dem Plan ab.
- `/execute` liest vor dem Anlegen oder Ändern einer Regel, eines Parsers oder Helfers den bestehenden Owner samt Aufrufern und Tests.
- Das Clarification-Gate blockiert nur bei offenen Markern in `plan.md` und `tasks.md` und bei Lesefehlern; Marker in Begleitdateien wie `research.md` sind nur Hinweise mit Datei und Zeile.
- E2E nach Risiko statt Stückzahl: „One per feature — floor AND ceiling“ entfällt, geänderte kritische Verträge brauchen einen passenden Nachweis.

**Wirkung.** Fehler fallen im Plan statt kurz vor dem Push auf, Begleitdateien blockieren nicht mehr; es kommen keine Pflichtabschnitte, Gates oder Review-Runden hinzu. Die Einsparungen sind erwartet, nicht gemessen.

**Update.** Keine Schritte.

## v2.43.2 — Sichere automatische Template-Prüfung, geprüftes Aufräumen · 2026-10-02

**Warum.** Beim automatischen Rendern der Provenienz konnten lokal als vertrauenswürdig markierte Jinja-Erweiterungen vor dem Review laufen, und das Aufräumen von Worktrees konnte ignorierte Arbeit entfernen, die erst nach der ersten Freigabe entstanden war.

**Was sich ändert.** Das automatische Rendern überspringt Tasks und läuft ohne Trust, und vor dem Entfernen eines Worktrees wird die Keep-Policy mit frischen Records neu geprüft.

**Wirkung.** Lokal vertraute Erweiterungen laufen nicht mehr vor dem Review, und später entstandene ignorierte Arbeit bleibt erhalten. Externe Schreibzugriffe während der Prüfung und das Git-Löschen bleiben nicht atomar.

**Update.** Keine Schritte.

## v2.43.1 — Doku zu verifizierten Template-Updates aktualisiert · 2026-10-02

**Warum.** Übersichten und Review-Hinweise passten nicht mehr zum aktuellen Template.

**Was sich ändert.** Die englische und deutsche Übersicht (samt deutschem PDF) sowie die Review- und Tier-Hinweise beschreiben jetzt Owner-Bestätigung, Update-Provenienz, Review des Projekt-Deltas und Durchsetzungs-Migrationen.

**Wirkung.** Nur Doku, keine Änderung des Laufzeitverhaltens.

**Update.** Keine Schritte.

## v2.43.0 — Verifizierte Template-Updates, schnellere CI · 2026-10-02

**Warum.** Ein Template-Update hätte sonst samt freigegebener Template-Dateien erneut durch das Review gemusst, obwohl nur das Projekt-Delta neu ist. Die CI-Tests brauchten außerdem 322 Sekunden.

**Was sich ändert.**
- Beide gepinnten Template-Releases werden gegen die vertrauenswürdige Quelle neu gerendert und mit den Projektdateien verglichen; verlorene lokale Anpassungen bleiben Projekt-Delta.
- Ein reines, vom Owner bestätigtes Template-Update passiert ohne erneutes Review der Template-Dateien.
- Das Projekt-Delta braucht ein frisches, digest-gebundenes Tier-2-Review; Gate-Skripte, Helfer und Konfiguration bleiben Tier 3.
- Eigene und lokale Dateien, Hooks, Makefiles sowie geänderte oder gelöschte Tests bleiben im Projekt-Review; gefälschte Provenienz gibt keine Ausnahme.
- CI-Tests laufen mit zwei Workern, gruppiert nach Testdatei.
- Audit-Reste: `prime` liest Inbox-Inhalt in allen drei Harness-Adaptern, die Sprachprüfungen decken jedes Modul ab, der Gate-Workflow nennt seinen Required Check.

**Wirkung.** Der Review-Aufwand eines Updates beschränkt sich auf das Projekt-Delta; die CI-Laufzeit sinkt gemessen von 322 auf 183 Sekunden.

**Update.**
1. Baseline und Ziel als Release-Tags oder volle Git-SHAs eintragen; ungepinnte Angaben werden verweigert.
2. Die Update-Reihenfolge aus `docs/process/releases.md` befolgen, berechnetes Delta und Behavior Notes beilegen.
3. Die Owner-Bestätigung committen.

## v2.42.0 — Downstream-Fixes im Integrationsweg, Worker-Kanäle · 2026-10-02

**Warum.** Nach früheren Releases blieben im Referenzprojekt Restfehler in Integration und Review (#142). Unter Windows konnte außerdem die Ausgabekodierung der Gate-Subprozesse von der des Runners abweichen.

**Was sich ändert.**
- Integration und Review sind gehärtet: Integrationsbereiche scheitern geschlossen, die Review-Abdeckung wird gepoolt, Nicht-Fast-Forward-Pushes sind geschützt.
- Neu sind ein vom Owner freigegebener Übergang von Brainstorm zu Plan, die Diagnose widersprüchlicher oder toter Worker und additive projektlokale tower-Findings.
- `finish` arbeitet sicher über Worktrees und Archiv-Batches, und die Modell-Policy bestimmt die Phasenwahl.
- Der Push-Timeout des Zugs ist konfigurierbar (Standard 30 Minuten), damit lange Pre-Push-Gates möglich sind (#83).
- Worker-Kanal-Events und das Steward-Restart-Feedback sind dokumentiert (#139).
- Gate-Subprozesse geben UTF-8 aus.

**Wirkung.** Die Integration bricht bei unlesbarem Stand ab, statt zu raten, und lange Gates scheitern nicht mehr am Push-Timeout.

**Update.**
1. Bundle-Producer, Attestation-Writer und Review-Gate gemeinsam aktualisieren; neue Delta-Attestierungen tragen `mode=delta`, bestehende Full-Review-Records bleiben gültig.
2. Vor einem geschützten Push den Remote-Default-Branch fetchen; Nicht-Fast-Forward-Integrationspushes brauchen eine benannte Owner-Ausnahme.

Details: #142, #83, #139

## v2.41.0 — Gemergte Worktrees werden entfernt, nie Arbeit · 2026-10-01

**Warum.** Im Referenzprojekt blieben 111 Dispatch-Worktrees nach dem Merge stehen, jeder mit eigenem venv und `node_modules`, zusammen etwa 57 GB. Die Platte lief voll, und alle Sitzungen standen still.

**Was sich ändert.**
- Der Zug entfernt die Worktrees gemergter Branches nach dem erfolgreichen Push und nennt jeden behaltenen mit Grund.
- `tidy.py` listet gemergte Worktrees mit Größe, `tidy.py --apply` entfernt sie.
- Ein Worktree bleibt stehen, wenn er Arbeit tragen könnte, etwa durch uncommittete, unversionierte oder nicht regenerierbare ignorierte Dateien oder eine laufende Sitzung.
- `dispatch.py start` verweigert ab 90 % Plattenbelegung und nennt den Aufräumbefehl (`PROCESS_DISK_LIMIT_PCT`).

**Wirkung.** Die Platte läuft nicht mehr durch Altlasten voll, ohne dass ungesicherte Arbeit verloren geht.

**Update.** Keine Schritte.

Details: #136

## v2.40.1 — Hinweise nennen den Hook-Installer des Projekts · 2026-10-01

**Warum.** Das Referenzprojekt verwaltet seine Hooks in `.githooks/` ohne das git-hooks-Modul, doch Hook-Doktor und Doku schickten es zu `scripts/process/install_hooks.py`; `tower.md` riet außerdem noch zu `model-policy.json` in `.process-owned`, was seit v2.39.0 überholt ist.

**Was sich ändert.** Der Reparatur-Hinweis nennt den Installer des Projekts (`scripts/install_hooks.sh`, ein `make hooks`-Ziel, sonst `git config core.hooksPath .githooks`), und `tower.md` verweist auf `model-policy.local.json`.

**Update.** Keine Schritte.

Details: #134

## v2.40.0 — Letzte Projekt-Abweichungen geprüft ins Template übernommen · 2026-10-01

**Warum.** Nach dem Port auf v2.39.0 hatte das Referenzprojekt keine eigenen Dateien mehr, aber vier nicht-eigene Dateien trugen noch eigene Änderungen, die ein künftiges Update überschrieben hätte.

**Was sich ändert.**
- doc-drift prüft jetzt den Pfad in `` `pfad/datei.py::symbol` ``-Zeigern, sodass veraltete Zeiger auffallen.
- Der Owner-Digest nennt jede `<gate>-waived:`-Zeile, auch den Waiver eines projekteigenen Gates (`gates.local.json`).
- `check_architecture` und `check_issues` deklarieren PyYAML (PEP 723).
- Die Markierung `doc-drift-base` des Referenzprojekts wurde nicht übernommen, weil sie dort ungenutzt ist und im Review schon einmal als Umgehung entfernt wurde.

**Wirkung.** Das Referenzprojekt muss keine eigenen Änderungen an diesen Dateien mehr tragen. Die beiden Skripte laufen allein gestartet auch ohne installiertes PyYAML.

**Update.** Keine Schritte. Wer Symbol-Zeiger in geprüften Dokumenten hat, kann nach dem Update tote finden.

## v2.39.0 — Lokale Erweiterungspunkte und ein Wächter vor main · 2026-09-30

**Warum.** Im Referenzprojekt standen 14 Dateien in `.process-owned`, jede ein Handport bei jedem Release. Eine Inventur sortierte jede Abweichung ein.

**Was sich ändert.**
- `docs/process/gates.local.json` nimmt eigene Gates auf (`{name: {module, command}}`); ein Modul-Gate darf gleichnamig ersetzt werden, ein Kern-Gate nicht.
- `docs/process/model-policy.local.json` wird Mapping für Mapping über `model-policy.json` gelegt.
- `docs/process/review.local.md` trägt eigene Review-Dimensionen, die das Review nur schärfen, nie schwächen.
- Ein Push nach `main` braucht den Weg des Zugs oder von `finish.py` (`PROCESS_MERGE_ROUTE`) oder eine benannte, protokollierte Owner-Ausnahme.
- Ein `block` im gepushten Bereich hält den Merge-Push auf, bis ein späterer `pass` für dieselbe Arbeit vorliegt (Standing Block).
- `attest.py --archive` verschiebt mit dem `pass` den eigenen Plan ins Archiv, `--commit` macht daraus einen Commit nur dieser Pfade.

**Wirkung.** Das Template übernimmt die Upstream-Kandidaten und bietet für den Rest drei lokale Dateien; danach kann `.process-owned` leer sein. Ein Push nach `main` läuft nur noch über einen benannten Weg.

**Update.** Keine Schritte.

## v2.38.0 — Frühere Umbau-Frage, gemessene Belege, Release als Skript · 2026-09-30

**Warum.** Eine Retrospektive im Referenzprojekt zeigte: Ein Wächter brauchte vier Review-Runden, obwohl alle Befunde ab Runde 2 dieselbe Ursache hatten. Rot-Belege und ROOT-CAUSE-Zeilen wurden von Hand geschrieben, mit Fehlern, und das Release bestand aus einem Dutzend Handschritten.

**Was sich ändert.**
- Der Fix-Streak-Check meldet schon den zweiten `fix`-Commit auf derselben Datei und verlangt eine DECISION „Inkrement oder Umbau“ vor dem nächsten Flicken.
- Der Refuter schreibt nach den Befunden eine Zeile MUSTER mit der gemeinsamen Ursache und dem einen Owner, der alle schließt, oder „no common cause“.
- `red_evidence.py` fährt eine pytest-Auswahl gegen den alten Stand und den Arbeitsbaum; nur ein im Aufruf gescheiterter Test zählt als „rot vorher“.
- `red_evidence.py` schreibt den Journal-Block und mit `--cause` die ROOT-CAUSE-Zeile und verweigert, wenn kein Test vorher rot lief oder danach etwas rot ist.
- `tools/release.py` erledigt den lokalen Teil eines Template-Releases in einem Lauf; `--check` meldet jede Stelle, die nicht auf der Version steht.
- Bekannt, nicht umgesetzt: Die REFUTE-Zeile wird noch nicht aus dem Refute-Bericht erzeugt (#124).

**Wirkung.** Die Frage nach dem Umbau kommt nach dem zweiten statt nach dem vierten Treffer, Belege werden gemessen statt getippt, und ein Release ist ein Skriptaufruf.

**Update.** Keine Schritte.

Details: #124

## v2.37.0 — Pfadnamen mit `-z` gelesen, „unlesbar“ ist nicht „leer“ · 2026-09-29

**Warum.** Ohne `-z` setzt git Namen mit Umlaut, Zeilenumbruch oder Tab in Anführungszeichen, und der zitierte Name trifft keine Datei. Im Referenzprojekt las der Zug so einen archivierten Tier-2-Plan als Tier 0, und der Branch stieg ohne Review ein.

**Was sich ändert.**
- Alle Prozess-Werkzeuge (Zug, tower, Review-Bündel, `dispatch`, `template_update` u. a.) lesen Pfadnamen mit `-z`.
- `template_update` setzt eigene Dateien und sucht Konfliktmarker jetzt namenssicher; vorher überschrieb ein Update eigene Dateien mit Umlaut im Namen.
- Kann git eine Liste nicht liefern, gilt sie nicht mehr als leer.
- Dann zählt das Review-Gate jeden aktiven Plan mit, `finish` blockiert, und der Zug lässt den Branch nicht einsteigen.
- tower meldet einen Branch mit unlesbarer Dateiliste als `paths-unknown`, `dispatch` antwortet dann „nicht zu sagen“.
- Bekannt, nicht behoben: Einige Stellen lesen einen git-Fehler weiter als „keine Pläne“ oder Größe 0, entscheiden aber keinen Merge.

**Wirkung.** Kein Branch steigt mehr ohne Review ein, weil ein Plan unter einem Sonderzeichen-Namen unlesbar war. Ein Update überschreibt keine eigenen Dateien mit Umlaut im Namen mehr.

**Update.** Keine Schritte.

## v2.36.0 — Worker fragen den Steward, tower sieht unbeantwortete Fragen · 2026-09-29

**Warum.** Im Referenzprojekt stand die Frage eines Workers an den Owner sechs Stunden unbeantwortet im Chat. Außerdem setzt git Plannamen mit Umlaut in Anführungszeichen, wodurch `finish` einen Tier-2-Plan ohne Review als fertig meldete und das Review-Gate den Merge-Push eines Tier-3-Plans ohne Nachweis durchließ.

**Was sich ändert.**
- Der Steward ist der Entscheidungspartner; der Worker fragt den Owner nur bei Produktgrundsätzen oder destruktiven Schritten.
- Eine Frage kommt als `DECISION NEEDED` mit `blocked` in den Plan, nie in den Chat; den Live-Kanal nennt die Policy (`decision_channel`).
- `/execute` hat vor `pushed` vier neue Pflichten, darunter eine mit `attest.py --dry-run` geprüfte `ROOT-CAUSE`-Zeile nach einer blockierten Runde.
- tower meldet einen lebenden Worker, der seit 30 Minuten nichts ausgibt, als `waiting-for-input` (Frage geleitet) oder `question-unrouted`.
- tower liest Pfade NUL-getrennt und gibt Namen, die kein UTF-8 sind, maskiert aus.
- Bekannt, nicht behoben: Weitere Werkzeuge lesen Pfade noch ohne `-z` (Folgearbeit in v2.37.0), und ein Worker auf einem anderen Host zeigt hier keinen Bildschirm.

**Wirkung.** Fragen landen dort, wo sie jemand liest, und tower zeigt eine unbeantwortete sofort. Pläne mit Umlaut im Namen laufen nicht mehr am Review vorbei.

**Update.** Keine Schritte.

## v2.35.0 — Der Zug kennt die Issue eines Paket-Branches · 2026-09-29

**Warum.** Ein Branch, der nach einem größeren Issue benannt ist (`<epic>-<paket>-…`), aber unter dem Issue seines Pakets geprüft wurde, stieg nie in den Zug ein, weil sein Name nur die Nummer des Epics trägt.

**Was sich ändert.**
- Eine Stelle beantwortet „zu welcher Issue gehört der Branch“, und der Zug fragt sie beim Einsteigen, bei den Plänen und beim `Closes #N` des Merges.
- Eine im Worker-Bericht selbst gemeldete Issue zählt dabei nicht.
- Nach dem Merge entfernt der Zug die Einträge und toten Records der Issues des Branches; ein wiederverwendeter Branch-Name erbt keine alten Issues.
- Wer Issue-Map und Records liest, legt kein Verzeichnis an, fragt keinen Worker ab und überspringt kaputte Einträge.
- Bekannt, nicht behoben: Ein außerhalb des Zugs gemergter Branch behält seine Einträge, bis seine Issue neu vergeben wird.
- Bekannt, nicht behoben: Ein zweiter, noch laufender Versuch auf einem anderen Branch verliert seine Zuordnung, sobald die Issue gemergt ist.

**Wirkung.** Paket-Branches steigen in den Zug ein, und ihr Merge schließt die richtige Issue; vorher stieg ein solcher Branch ein, schloss aber nichts.

**Update.** Keine Schritte.

## v2.34.0 — Ein Refuter ab Tier 2: Owner-Check zuerst, dann Grenzfälle · 2026-09-28

**Warum.** Refute war nur für Gate-Code Pflicht, hat sich aber darüber hinaus bewährt: Beim Stale-Check fand jede Runde echte Fehler, etwa die Hälfte davon aus der vorherigen Fix-Runde. Die teuersten Blocker im Referenzprojekt kamen von einem zweiten Owner einer Regel.

**Was sich ändert.**
- Refute ist nach Tier gestaffelt: Tier 0 keiner, Tier 1 optional, Tier 2 ein Lauf vor der ersten Review-Runde (Fix-Runde: Regressionstests), Tier 3 und Gate-Code nach jeder Fix-Runde erneut.
- Der Refuter prüft in fester Reihenfolge Owner-Check, Fehler-als-Erfolg, Grenzfälle und Stichprobe des Belegs; vorbestehende Funde werden Issues.
- Ein zweiter Owner sperrt auf jedem Tier, außer eine `DECISION` im Plan nennt den Grund.
- Das Review-Bündel warnt, wenn ein Plan ab Tier 2 keine eigene REFUTE-Zeile trägt.
- Tier und Verzicht eines Plans liest nur noch ein Owner, für Bündel und Gate gleich.

**Wirkung.** Fehler fallen vor statt in der Fix-Runde auf, Doppel-Owner werden zuerst gesucht, Preis ist ein zusätzlicher Refute-Lauf bei Tier 2. Bekannt, nicht behoben: Die Delta-Verweigerung zählt Design-Dokumente und Pläne mit Review-Verzicht noch mit, und `dispatch` liest den Tier noch mit eigener Logik.

**Update.** Keine Schritte.

## v2.33.1 — Verwerfen im Stale-Check, auch im Bereich anderer Reviews · 2026-09-27

**Warum.** Ein Review im Referenzprojekt zeigte: Der Bereich `base..head` eines anderen Reviews entschuldigte mehr als den Inhalt, den dieses Review gesehen hat, sodass ein Merge dort geprüften Code unbemerkt verwerfen konnte.

**Was sich ändert.** Der Stale-Check prüft Merges im Bereich eines anderen Reviews wieder auf Verwerfen; fehlen Basis oder Kopf, zählt alles seit der Abzweigung.

**Wirkung.** Verworfener geprüfter Code fällt auch im Bereich eines anderen Reviews auf; fünf Grenzfälle bleiben offen und sind dokumentiert.

**Update.** Keine Schritte.

## v2.33.0 — Belege, Zug-Urteil und dispatch gehärtet · 2026-09-27

**Warum.** Fünf Prozess-Baustellen kamen aus Befunden des Referenzprojekts: Belegzeilen wurden uneinheitlich gelesen, Suite-Urteil und Stale-Check des Zugs hatten Lücken, ein Zug-Merge schloss die Arbeit nicht ab, und `dispatch` war schwach abgesichert.

**Was sich ändert.**
- Eine Stelle legt fest, wo REVIEW-, ROOT-CAUSE- und REFUTE-Zeilen stehen; Beispiele, Kommentare und Platzhalter zählen nicht.
- Ein roter make-Aufruf bleibt rot, und „nicht vorhanden“ gilt nur für die eigene Datei oder das eigene Ziel der Suite.
- Fehlt die Suite nur im kombinierten Baum, wird das dem Passagier angelastet, der sie entfernt hat.
- Ein Zug-Merge archiviert eigene fertige Pläne und schließt die Issues dieses Repositorys per `Closes #N`; `plan-stays-active:` hält einen Plan offen.
- Im Stale-Check gilt Code als geprüft, den ein anderes Code-Review in seinem Bereich `base..head` gesehen hat; Plan-Reviews decken keinen Code.
- `dispatch`: `say` prüft die Zustellung, `chain` schiebt Phasen aus Berichten weiter, die Warteschlange ist gesperrt und dedupliziert, Worker laufen unter `nice` (`worker_nice`).

**Wirkung.** attest, Bündel und Gate werten Belege einheitlich aus, und ein Zug-Merge hinterlässt keine fertigen Pläne und offenen Issues. Jeder Fund ist mit einem Test belegt, der gegen die Vorfassung fällt, oder als bekannte Grenze dokumentiert.

**Update.** Keine Schritte.

## v2.32.5 — Stale-Check urteilt nach einer gepinnten Tabelle · 2026-09-26

**Warum.** Nach der dritten Flickung am Stale-Check wurden im Referenzprojekt Züge täglich abgelehnt; jetzt sammelt der Check Fakten aus git und urteilt nach einer gepinnten Tabelle.

**Was sich ändert.** Der Stale-Check zählt bei sauberen Merges nur noch, was über git's eigenen Merge hinausgeht, und bleibt bei fehlenden Daten oder versteckten Änderungen fail-closed.

**Wirkung.** Saubere Merges lehnen den Zug nicht mehr ab, böse Auflösungen und verworfene Reviews rutschen nicht durch.

**Update.** Keine Schritte.

## v2.32.4 — REFUTE-Zeile als Beleg, genauere Suite-Erkennung · 2026-09-25

**Warum.** Ein Review des Refute-Ports im Referenzprojekt blockierte, und ein frischer Agent fand danach mit rund 165 Szenarien drei Majors.

**Was sich ändert.** Eine REFUTE-Zeile braucht `round=<n>:`, Inhalt und die work-id ihres Plans, und die Erkennung von „Suite nicht vorhanden“ im Zug ist enger gefasst.

**Wirkung.** Nur echte REFUTE-Belege zählen, und die Zeile eines gestapelten Plans deckt keinen anderen.

**Update.** Keine Schritte.

## v2.32.3 — Der Zug nimmt nur Branches mit Review am Kopf mit · 2026-09-25

**Warum.** Ein Branch, den ein Zug schon gemergt hatte, stand nach neuen Commits im nächsten Zug als einstiegsbereit da, weil der alte Bericht `done` und der alte REVIEW-Pass weiter galten.

**Was sich ändert.** Ein Branch steigt in den Zug nur ein, wenn sein REVIEW-Pass den Kopf des Branches abdeckt und dahinter kein ungeprüfter Code steht.

**Wirkung.** Neue Commits nach einem Zug-Merge kommen nicht ohne neues Review in den nächsten Zug.

**Update.** Keine Schritte.

## v2.32.2 — Refute der Restbefund-Fixes aus v2.31.6/7 · 2026-09-25

**Warum.** Ein frischer Agent prüfte die Fixes aus v2.31.6/7 mit 27 Szenarien, 8 fielen durch.

**Was sich ändert.** Stale-Check und Suite-Erkennung des Zugs sind für Umbenennungen, saubere Merges, fehlende Vorbedingungen und weitere make-Varianten korrigiert.

**Wirkung.** Fehlalarme bei sauberen Merges entfallen, und der Zug-Bericht bleibt vollständig.

**Update.** Keine Schritte.

## v2.32.1 — Die REFUTE-Warnung hält dem eigenen Refute stand · 2026-09-25

**Warum.** Die Regel aus v2.32.0 wurde gleich auf ihre eigene Umsetzung angewandt: Ein frischer Agent fand an der REFUTE-Warnung drei Majors und drei Minors.

**Was sich ändert.** Die REFUTE-Warnung erkennt jetzt auch wegbewegte Dateien, mehr Gate-Pfade (u. a. `Makefile`, `.github/workflows/`) und Nicht-ASCII-Namen und ignoriert Beispielzeilen.

**Wirkung.** Die Warnung lässt sich weder über Umbenennungen noch über Beispielzeilen umgehen.

**Update.** Keine Schritte.

## v2.32.0 — Refute vor dem ersten Review für Gate-Code · 2026-09-25

**Warum.** Gate-Änderungen brauchten im Referenzprojekt vier und mehr Review-Runden; ein Refute-Durchlauf fand in zwei Läufen mehr als drei Review-Runden zuvor.

**Was sich ändert.**
- Ändert ein Diff `scripts/process/`, `.githooks/` oder die Gate-Konfiguration, greift ihn ein frischer Agent an, bevor der Review ihn sieht.
- `docs/process/refute.md` (neu) beschreibt Zeitpunkt, Rolle, Auftrag zum Kopieren und Umgang mit Funden.
- Das Ergebnis steht als Zeile `REFUTE work=<id> round=<r>: …` im Plan.
- Das Review-Bündel warnt bei Gate-Code ohne REFUTE-Zeile, sperrt aber nicht.
- `review.md` und `verification-independence.md` verweisen auf die neue Regel.

**Wirkung.** Gate-Code wird vor dem Review angegriffen; jeder Fund wird ein Regressionstest oder eine DECISION. Die Warnung ist vorerst nur ein Hinweis.

**Update.** Keine Schritte.

## v2.31.7 — „Suite nicht vorhanden“ auch unter `make train` · 2026-09-25

**Warum.** v2.31.6 erkannte „Suite nicht vorhanden“ nur unter `make:`; unter `make train` meldet sich das make der Suite als `make[1]:`, und der Fall wäre wieder rot gewesen.

**Was sich ändert.** Es zählt jetzt die make-Ebene direkt unter der des Zugs; tiefere Ebenen bleiben rot.

**Update.** Keine Schritte.

## v2.31.6 — Vier Restbefunde im Zug, in tidy und im Stale-Check · 2026-09-25

**Warum.** Das Review zu v2.31.5 ließ vier Restbefunde offen.

**Was sich ändert.** Der Zug erkennt „Suite nicht vorhanden“ enger und wiederholt nach einem Abwurf Flakes, `tidy` übersteht unlesbare Dateien, und der Stale-Check erkennt verworfene Konfliktauflösungen.

**Wirkung.** Ein Fehler in einem Test sieht nicht mehr wie eine fehlende Suite aus, und ein verworfener Review rutscht nicht durch.

**Update.** Keine Schritte.

## v2.31.5 — `stale_review` prüft die Regel statt des Symptoms · 2026-09-25

**Warum.** Runde 3 des Reviews im Referenzprojekt zeigte: Nach `commit --amend` oder Rebase liegt der geprüfte Stand nicht mehr in der Vorgeschichte, und die Prüfung ließ das durch.

**Was sich ändert.** Der Stale-Check prüft die Regel statt des Symptoms: Ein geprüfter Stand außerhalb der Vorgeschichte ist ungültig, alles Ungeprüfte zählt, Git-Fehler führen zur Ablehnung.

**Wirkung.** Ein eingemergter Nebenbranch, ein Amend neben dem geprüften Stand und ein Merge mit `-s ours` fallen jetzt auf. Die Funde eines unabhängigen Refute-Agenten liegen als Regressionstests vor.

**Update.** Keine Schritte.

## v2.31.4 — Journal-Zeilen zweier Branches mergen ohne Konflikt · 2026-09-25

**Warum.** Im Referenzprojekt blockierten sich zwei geprüfte Branches im Zug über angehängte REVIEW-Zeilen in derselben Tagesdatei.

**Was sich ändert.** `.process-work/journal/.gitattributes` setzt `*.md merge=union`, sodass der Merge beide Zeilen behält; eine Root-`.gitattributes` des Projekts bleibt unberührt.

**Update.** Keine Schritte.

## v2.31.3 — Ein Prüfer-Set über alle Review-Runden · 2026-09-25

**Warum.** Ein neuer Prüfer in einer späteren Runde fand Altbefunde, und jeder davon wurde zu einer eigenen Runde.

**Was sich ändert.** `review.md` verlangt ein festes Prüfer-Set pro Arbeit und lässt Folgerunden nur den Fix und sein Umfeld prüfen; ältere Befunde werden eigene Issues.

**Update.** Keine Schritte.

## v2.31.2 — Konfliktauflösungen in Merge-Commits zählen als ungeprüft · 2026-09-25

**Warum.** Runde 2 des Reviews im Referenzprojekt: Der Fix aus v2.31.0 (`--no-merges`) übersah eine nach dem Review von Hand aufgelöste Konfliktstelle im Merge-Commit.

**Was sich ändert.** Der Stale-Check liest Merges über ihren kombinierten Diff (`--cc`): Eine Konfliktauflösung zählt als Code der Arbeit, ein sauberer Merge nicht.

**Update.** Keine Schritte.

## v2.31.1 — Rundenzähler zählt Runden statt Block-Zeilen · 2026-09-25

**Warum.** Das erste Review des Rundenzählers zeigte: Mehrere Prüfer-Linsen einer Runde wurden mehrfach gezählt.

**Was sich ändert.** `attest` zählt eindeutige blockierte Runden statt Block-Zeilen, und `--exception` schreibt die `REVIEW-EXCEPTION`-Zeile auch ohne greifende Regel.

**Wirkung.** Mehrere Linsen einer Runde zählen nicht mehr als mehrere Runden, und Ausnahmen bleiben immer zählbar.

**Update.** Keine Schritte.

## v2.31.0 — Zug unterscheidet Flake, fehlende Suite und fremde Passagiere · 2026-09-25

**Warum.** Befunde aus dem Referenzprojekt (Zug 31 und 34): Eine Bisektion über einen Flake beschuldigt einen Unbeteiligten, ein Passagier mit neuem Make-Ziel machte den Baum rot, und der Merge-Push lehnte jeden Zug mit mehreren Passagieren ab.

**Was sich ändert.**
- Ist der kombinierte Baum rot, läuft er ein zweites Mal; ist er dann grün, meldet der Zug FLAKY und merged.
- Fehlt die Suite auf einem Baum, ist dieser nicht vergleichbar statt rot: main gilt nicht als rot, kein Präfix wird beschuldigt.
- Jedes Rot-Urteil protokolliert die Systemlast, und ein abgelehnter Push nennt, ob origin oder der pre-push-Hook abgelehnt hat.
- Das Review-Gate zählt als „Code nach dem Review“ nur noch Nicht-Merge-Commits, die vom geprüften Stand abstammen.
- `tidy` führt Spec-Verzeichnisse, die der Pruner ablehnen würde, mit dem fehlenden Teil als Owner-Entscheidung auf; `--apply` übergibt sie nicht mehr.

**Wirkung.** Ein Flake blockiert den Zug nicht mehr, Mitpassagiere führen nicht mehr zur Ablehnung, und `tidy --apply` übergibt nichts, was der Pruner ablehnt.

**Update.** Keine Schritte.

## v2.30.0 — Weniger Review-Runden: zählen, erst die Ursache, dann der Fix · 2026-09-24

**Warum.** Die Analyse im Referenzprojekt ergab: Arbeiten mit drei oder mehr Runden stiegen von 11 % auf 23 %, vor allem durch Fixes, die den nächsten Blocker selbst erzeugten, und einen aufgeblähten Rundenzähler. Dazu kamen Arbeiten mit 3.000–5.500 Zeilen.

**Was sich ändert.**
- `attest` zählt die Runde selbst (1 plus erfasste Blocks) und lehnt eine abweichende Behauptung ab; Plan-Reviews zählen getrennt (`--plan-review`).
- Vor jeder Runde nach einem Block verlangt `attest` pro Block eine Zeile `ROOT-CAUSE work=<id> round=<r>: …` im Journal oder Plan.
- `--exception` hebt beide Regeln auf und schreibt eine zählbare `REVIEW-EXCEPTION`-Zeile.
- Das Review-Bündel warnt ab 30 Dateien oder 1.500 Zeilen (`PROCESS_REVIEW_MAX_FILES`/`_LINES`).
- Laut `review.md` übernimmt eine frische Sitzung den Fix, wenn dieselbe Stelle zweimal blockiert.

**Wirkung.** Eine Fix-Runde beginnt erst mit dokumentierter Ursache, der Zähler zeigt echte Runden, und zu große Arbeiten fallen früh auf.

**Update.** Keine Schritte.

## v2.29.0 — Nur die eigene Arbeit gibt einen Branch frei · 2026-09-24

**Warum.** Im Referenzprojekt stieg ein Template-Update-Branch in den Zug ein, während sein eigenes Review noch lief, weil er nur fremde, längst freigegebene Pläne archivierte.

**Was sich ändert.**
- Im Zug gibt ein archivierter Plan einen Branch nur frei, wenn es der eigene ist.
- Ein Branch, der `scripts/process/` oder `.githooks/` ändert, steigt unabhängig vom Tier nur mit einem REVIEW-Pass für die eigene Arbeit ein.
- Das Review-Bündel markiert ungültige Belege als VOID: identische Vorher/Nachher-Paare, identische Bilder und bekannte Leerzustände unter `docs/process/void-evidence/`.
- `model-policy.json` kennt `env` global und pro Phase (etwa `CLAUDE_CODE_SUBAGENT_MODEL`), gültig nur für Worker-Sitzungen.
- Der tmux-Runner entfernt Policy-Variablen nicht mehr zusammen mit den `CLAUDE_CODE_*`-Variablen des Stewards.
- `tower.md` nennt den attest-Commit auf dem Arbeitsbranch als Weg für ein Urteil aus der Cloud.

**Wirkung.** Aufräumen fremder Pläne gibt keinen Branch mehr frei, leere Belege gelten nicht, und Policy-Variablen erreichen die Worker.

**Update.** Keine Schritte.

## v2.28.2 — Die Merge-Suite ist die volle Suite jedes Stacks · 2026-09-24

**Warum.** Im Referenzprojekt fuhr der Zug nur die Backend-Suite; eine CSS-Änderung brach einen Frontend-Pin, und nichts vor dem Merge startete ihn.

**Was sich ändert.** `--suite` gilt jetzt als volle Suite jedes Stacks (`train.md`, `testing.md`), und `train.py run` ohne `--suite` warnt auf stderr, dass nur die Prozess-Gates laufen.

**Update.** Keine Schritte.
