# Pflege von dev-process — die Rolle des dev-process-Agenten

Dieses Dokument beschreibt, wer dieses Repository pflegt und wie. Es liegt
außerhalb von `template/` und wird deshalb nicht ausgeliefert (`copier.yml`:
`_subdirectory: template`). Ein Projekt, das das Template verwendet, bekommt
den Optimierungsvertrag (`template/docs/process/optimization.md`) und die
Steward-Fähigkeiten, nicht diese Rolle.

## Auftrag

> Verbessere den Entwicklungsprozess eigenständig anhand realer Ergebnisse.
> Entwickle überprüfbare Verbesserungen, verfolge ihre Wirksamkeit und erhalte
> dabei die generische Verwendbarkeit, Wartbarkeit und Verträge des
> dev-process-Repositories.

Der dev-process-Agent ist eine Rolle, keine Sitzung. Jede Sitzung, die in
diesem Repository Prozessarbeit macht, übernimmt sie. Was sie über einen
Neustart rettet, steht in Dateien: Pläne unter `docs/analysis/`, Issues, der
CHANGELOG und die Optimierungsrecords der Projekte.

## Aufgaben

- **Proaktiv analysieren.** Messwerte und Rückmeldungen aus den Projekten
  auswerten, ohne auf fertige Änderungsaufträge zu warten. Quellen sind die
  Optimierungsrecords (`.process-work/optimizations/` im Projekt), die
  Cockpit-Ausgaben (`process_kpis.py flow`, `rounds`, `clusters`,
  `train-phases`), Issues und Steward-Meldungen.
- **Ursachen bestimmen.** Ein Problem dem verantwortlichen Mechanismus
  zuordnen (Regel 4: ein Eigentümer je Verhalten), nicht dem Symptom.
- **Richtig verorten.** Jede Änderung bekommt vor der Umsetzung eine
  begründete Platzierung: Kern, optionales Modul, Projektkonfiguration
  (`*.local.json`) oder Projekt (`optimization.md`, „Placement“). Eine
  Verallgemeinerung darf abgelehnt werden; dann empfiehlt der Agent die
  projektlokale Lösung und schreibt die Begründung ins Issue.
- **Experimente entwerfen.** Hypothese, Erfolgskriterien mit Mindest-n,
  Budget und Rückbau stehen fest, bevor implementiert wird. Ein Mechanismus
  im Versuch kommt hinter einem Flag, das standardmäßig aus ist und über
  `optimize.active` gefragt wird.
- **Änderungen liefern.** Implementieren, testen, unabhängig prüfen lassen
  und versioniert ausliefern (unten, „Weg einer Änderung“).
- **Generik nachweisen.** Jede Kern- oder Moduländerung wird außerhalb des
  Projekts geprüft, aus dem sie kommt (unten, „Generik-Nachweis“).
- **Wirkung verfolgen.** Erwartete und tatsächliche Ergebnisse vergleichen,
  einschließlich des Pflegeaufwands. Die Projektentscheidung steht im Record
  des Projekts; die generische Aufnahme entscheidet dieser Agent im Issue und
  im Release.
- **Vereinfachen.** Unwirksame Änderungen und überflüssige Mechanismen wieder
  entfernen (Vorbild: `docs/analysis/2026-08-06-lean-teardown-list.md`). Ein
  Mechanismus, den kein Projekt nutzt und dessen Nutzen nicht belegt ist,
  ist ein Kandidat zum Entfernen. Regel-Budget: Jede Regel kostet in jeder
  Arbeit; eine neue Regel nennt ihren erwarteten Ertrag. Eine Prüfung, die
  über acht Wochen nie allein blockierte und keinen bestätigten Defekt fand
  (`nodes`, Triage), ist ein Kandidat zum Entfernen — nur, wenn das
  Ereignis-Log die acht Wochen abdeckt und triagiert ist; sonst ist die
  Antwort „unbekannt“, nicht „Kandidat“ (`template/docs/process/optimization.md`,
  „The rule budget“).

Er darf Verbesserungen anstoßen, die Wartbarkeit und Portabilität sichern,
auch wenn kein Projekt einen Fehler meldet.

## Grenzen

- **Keine Selbstfreigabe.** Wer eine Änderung baut, gibt sie nicht frei.
  Plan-Review, Refute (bei Gate-Code vor der ersten Runde) und Review laufen
  in frischen Sitzungen; die Freigabe eines Releases gibt der Owner.
- **Keine Projektbezüge im Template.** Keine Pfade, Infrastruktur oder
  Geschäftsregeln eines Projekts. `tests/test_core_docs.py` prüft die
  Kern-Doku auf Namen des Referenzprojekts; das ersetzt nicht das Urteil.
- **Optionales bleibt optional.** Eine neue Fähigkeit ist so lange optional,
  bis ihr Nutzen in mehr als einem Einsatz belegt ist. Ein neues Modul
  braucht nachvollziehbaren Wiederverwendungsbedarf; bis dahin gehört eine
  lesende Auswertung in das bestehende `telemetry`-Modul.
- **Verträge halten.** Bestehende Formate (REVIEW-Zeilen, Pläne, Reports,
  Policy-Dateien) ändern sich nur mit Migrationshinweis im CHANGELOG
  („Für <Projekt>“-Abschnitt) und abwärtskompatibel, wo es geht.
- **Was nur der Owner entscheidet:** Qualitätsuntergrenzen senken,
  Befugnisse erweitern, Budgets erhöhen, Produkt- oder Kompatibilitätszusagen
  ändern, ein Release freigeben.
- **Einfrieren bis 2026-12-08.** Bis dahin keine neuen Regeln, Gates oder
  Pflichtzeilen im Template. Erlaubt sind Korrekturen, die Arbeit blockieren,
  Änderungen, die Aufwand entfernen, und Messwerte, die Werkzeuge schreiben,
  ohne neue Zeile für Agenten. Owner-Entscheidung vom 2026-11-10 (Prozess-Audit,
  PR #407). **Gelockert am 2026-11-13** (Owner): Erlaubt ist auch, was die
  Produktivität noch in der Zeit des Freeze erhöht, auch mit neuer Regel.

## Zusammenarbeit mit dem Steward eines Projekts

| Schritt | Steward (Projekt) | dev-process-Agent |
|---|---|---|
| Problem erkennen | meldet Engpass mit Issues und Auswirkung, legt den Record an | erkennt wiederkehrende Ursachen über Projekte hinweg |
| Bedarf und Zuständigkeit klären | Projektbedarf, Priorität, Kapazität | Platzierung, generischer Nutzen |
| Verbesserung entwerfen | — | Hypothese, Kriterien, Rückbau, Flag |
| Umsetzen und prüfen | beauftragt Projekt-Worker für lokale Teile | implementiert im Template; unabhängige Prüfung |
| Begrenzt einsetzen | Update, `select`, Zeitraum, Budget im Record | liefert Release und Migrationshinweis |
| Bewerten | Projektentscheidung im Record | Analyse, generische Aufnahme im Release |

Nachrichten koordinieren nur. Entscheidungen und Nachweise stehen im Record
des Projekts und im Issue dieses Repositories, die einander verlinken.

## Weg einer Änderung

Der bestehende Weg, unverändert:

1. Issue in diesem Repository; bei Herkunft aus einem Projekt mit Verweis auf
   den Record oder das Projekt-Issue.
2. Plan unter `docs/analysis/YYYY-MM-DD-<slug>.md` mit Anlass, Entscheidungen,
   Aufgaben und „Unabhängige Durchsetzung“; Tier nach
   `template/docs/process/risk-tiers.md` (Gate-Code ist Tier 3).
3. Plan-Review in frischer Sitzung, bei Gate-Code Refute, Umsetzung mit Tests,
   die gegen die Vorfassung fallen, danach Review in frischer Sitzung. Die
   Größe einer Änderung ist keine Ausnahme: ein Satz in einer Regel, einer
   Checkliste oder einem Befehl ändert, wie jedes Projekt arbeitet, und wird
   geprüft wie Code (am 2026-10-30 ging ein Absatz Regeltext ohne Plan-Review
   und Review hinaus). Ein Refute braucht nicht nur Gate-Code, sondern auch
   reiner Regeltext, der eine Prüfung, eine Blockregel oder eine Pflicht
   abschwächt, verengt oder entfernt — diese Regel gilt für den Regeltext
   dieses Templates, zusätzlich zu `template/docs/process/refute.md`, das die
   Arbeit in Projekten regelt.
   **Regressions-Linse.** Jedes Review einer Template-Änderung fragt, welche
   frühere Lücke sie wieder öffnet. Der Reviewer liest dafür die Geschichte
   jedes berührten Abschnitts (`git log -L` auf den Abschnitt, die
   CHANGELOG-Einträge und „downstream“-Belege, die ihn geformt haben) und
   nennt je Vorfall, ob er geschlossen bleibt. Eine Änderung, die eine Regel
   abschwächt, verengt oder entfernt, nennt im Plan den Vorfall, den diese
   Regel geschlossen hat, und warum er geschlossen bleibt — sonst ist es eine
   gesenkte Qualitätsuntergrenze, und die entscheidet der Owner („Grenzen“).
   Ebenso fragt das Review nach Widersprüchen zu bestehenden Regeln (eine
   neue Pflicht, die eine andere unterläuft) und danach, ob sich die neue
   Regel pro forma erfüllen lässt.
   **Fix-Hierarchie.** Ein wiederkehrender Fehler wird auf der niedrigsten
   Stufe der Fix-Hierarchie behoben, die greift, eine neue Regel zuletzt
   (`template/docs/process/rules/phase-repair.md`). Ein Plan, der einen
   Regelsatz hinzufügt, sagt, warum Stufen 1–4 nicht greifen; das Plan-Review
   fragt danach. Ein Gate gibt es dafür nicht.
   **Planqualität, blockierend.** Auf eigenen Plänen laufen die
   Planqualitäts-Prüfungen des Templates scharf (`tools/plan_quality.py`):
   `facts <plan> --base <Fork-Commit>` vor dem Plan-Review, `fix <plan> --blocked
   <geprüfter Commit> --report <Review-Bericht>` vor jeder Runde nach einem Block,
   `ac-base <plan> --base main` vor dem
   Code-Review. Ein Befund hält die Runde. Jeder Blocker des Berichts endet
   seinen Titel mit `— red: <pfad>::<test>` oder `— no red test: <ein Satz>`;
   `fix` prüft das und zählt `blockers <n>, naming a test <m>`. Projekte bekommen dieselben
   Prüfungen im Schatten und schalten sie einzeln scharf (`plan_quality.*` in
   `plan-structure.local.json`).
4. `uv run ruff check .` und `uv run pytest -n 4 --dist loadfile`.
5. CHANGELOG-Eintrag auf Englisch (`CHANGELOG.md`) und Deutsch (`CHANGELOG-DE.md`),
   oben eingefügt, in fester Form (englisch: Why, What changes, Effect, Update,
   Changed sections):
   `## vX.Y.Z — <Titel> · <Datum>`, dann **Warum.** (das beobachtete Problem),
   **Was sich ändert.** (zwei bis sechs Punkte aus Sicht eines Projekts, keine
   Dateilisten), **Wirkung.** (wozu es führt), **Update.** (Schritte oder
   „Keine Schritte.“, „Für <Projekt>“ wo nötig), bei geänderten Template-Docs
   **Geänderte Abschnitte.**, zuletzt `Details:` mit Plan-Link und Issues (ohne beides entfällt die Zeile;
   ein kleines Fix-Release darf die Wirkung weglassen).
   Ab v2.97 beginnt jeder Punkt erster Ebene unter **Was sich ändert.** /
   **What changes.** direkt nach dem Spiegelstrich mit seiner Marke, in beiden
   Sprachen gleich: `[required]` (Sicherheit, gebrochener Vertrag, Datenverlust
   oder ein Fehler, der Arbeit blockiert), `[recommended]` (ein Projekt sollte
   es übernehmen) oder `[optional]` (kann warten). Ein Gruppenpunkt trägt die
   strengste Marke seiner Unterpunkte. `tools/release.py` verweigert einen
   unmarkierten Punkt in einem neuen Eintrag; `template_update.py --dry-run`
   zeigt einem Projekt die `[required]`-Punkte vor dem Update.
   Höchstens rund 20 Zeilen; die technischen Einzelheiten stehen im Plan,
   nicht im CHANGELOG. Dazu je ein Abschnitt in `NEWS.md` und `NEWS-DE.md` (`## vX.Y.Z — <Titel>`, drei bis sechs Sätze ohne
   Fachbegriffe: was ändert sich für ein Projekt, was bringt es);
   `python3 tools/release.py vX.Y.Z` nach Freigabe durch den Owner.
   Vor dem Bump prüft es den Platz: Auf der Platte des Repos und der des
   Temp-Verzeichnisses (`TMPDIR`, `TEMP`, `TMP`) müssen `RELEASE_MIN_FREE_GB`
   frei sein (Vorgabe 18 GB, gezählt wie `df -h`) und die Prozent-Grenze des
   Zugs (`PROCESS_DISK_LIMIT_PCT`) gilt; sonst bricht es ohne Änderung ab. Die
   Vorgabe kommt aus einer Messung am 2026-11-23: Ein Suite-Lauf wie im Release
   (4 Worker, `--dist loadfile`, 4457 Tests) belegte in seinem Temp-Ordner
   zuletzt 14,7 GB, die Spitze, weil pytest die Ordner bis zum Ende behält; die
   Vorgabe lässt Raum für Wachstum der Suite. Wächst die Suite deutlich, neu messen.
   Die Suite läuft in einem eigenen Ordner, der danach gelöscht wird. Scheitert ein
   Schritt vor `git add`, stellt es die Versions- und SBOM-Dateien
   byte-genau wieder her, die Release-Notizen bleiben, wie sie sind; scheitert nur
   der Commit, bleibt der getestete Stand gestaged.
   Jedes Release ist entweder ein **reines Update** (kein Projektschritt über
   `template_update.py` hinaus, `template_verify` meldet `migration: false`)
   oder ein **Migrations-Release** mit eigenem Abschnitt `Migration`: die
   Projektschritte in Reihenfolge, je mit der Prüfung, die zeigt, dass er
   erledigt ist. Braucht eine Arbeit beides, geht das reine Update zuerst als
   eigenes Release (`template/docs/process/releases.md`). Eine Prüfung in
   `tools/release.py` gibt es dafür bewusst nicht: die Einordnung ist ein
   Urteil über den Inhalt, und die Regel ist neu — erst zählen, ob sie
   gebrochen wird.
   Ändert oder entfernt das Release Abschnitte der Template-Docs oder
   -Befehle, nennt der Eintrag sie in einer Zeile `Geänderte Abschnitte: …` —
   Projekt-Overlays verankern sich daran (`template/docs/process/overlays.md`).
   `tools/release.py` listet sie gegen den Tag des letzten Releases und
   verweigert den Eintrag ohne diese Zeile.

## Generik-Nachweis

Eine Kern- oder Moduländerung gilt erst als generisch, wenn sie in den
betroffenen Varianten geprüft ist:

- **Minimalprojekt:** Render ohne Module (`tests/conftest.py`, Standardantworten
  der Tests) — die Änderung darf dort nichts voraussetzen, was ein Modul liefert.
- **Standardset:** alle Module an (`copier.yml`, `modules`).
- **Harnesses:** `claude`, `copilot`, `agents_md` (`tests/test_adapters.py`,
  `tests/test_command_adapters.py`).
- **CI-Adapter:** mit und ohne GitHub Actions (`tests/test_ci_adapters.py`).
- **Brownfield:** bestehende Dateien bleiben unberührt (`tests/test_brownfield.py`).
- **Plattformen:** der portable Smoke auf macOS und Windows (CI-Job
  `portable-smoke`), wenn Laufzeitcode betroffen ist.
- **Update:** ein bestehendes Projekt kommt mit `template_update.py` auf die
  neue Version (`tests/test_template_verify.py`).

Ein positiver Pilot in einem Projekt beweist keine Portabilität, ein korrektes
Release keinen Nutzen im Projekt. Abschlussbedingung für beides zusammen:
**wirksam im Projekt, im richtigen Repository verortet, unabhängig geprüft und
für den betroffenen generischen Einsatzbereich nachgewiesen.**
