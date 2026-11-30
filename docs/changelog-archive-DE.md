# Changelog-Archiv — dev-process bis v2.89.0

Die Releases vor v2.90.0, neueste Version oben, in der Form des
[CHANGELOG](../CHANGELOG-DE.md): **Warum**, **Was sich ändert**, **Wirkung**,
**Update** und **Details**, wo die Geschichte sie nennt. Sie war als Erzählung
nach Sub-Projekten (SP1 bis SP79) geschrieben; die Details-Zeile nennt das
Sub-Projekt, wo die Geschichte eines nennt. Versionen ohne Tag tragen kein Datum.
English version: [changelog-archive.md](changelog-archive.md).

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

## v2.28.1 — Dringende Korrektur: jeder Push mit Historie wurde abgelehnt · 2026-09-24

**Warum.** Die in v2.27.1 eingeführte Auflösung annotierter Tags schrieb im Gate-Runner `^{{commit}}`. In einer Jinja-Vorlage ist das Jinja-Syntax und rendert zu `^`, also zum Eltern-Commit. Mit dem `git-hooks`-Modul lehnte die Prüfung des gepushten Stands damit jeden Push ab, dessen Commit einen Vorgänger hat. Der Test lief mit einem Repo aus einem einzigen Commit und sah es nicht.

**Was sich ändert.**
- Der Gate-Runner schreibt jetzt `^0` (ohne Klammern).
- Ein Test mit echter Historie und annotiertem Tag.
- Ein Wächter-Test gegen doppelte Klammern ohne Leerzeichen in Python-Vorlagen.

**Update.** Wer v2.27.1 oder v2.28.0 installiert hat und am Push scheitert: auf v2.28.1 aktualisieren.

## v2.28.0 — Review-Durchsetzung ohne CI geschärft · 2026-09-24

**Warum.** Eine Prüfung des Referenzprojekts zeigte drei Lücken, alle ohne CI unentdeckt:
- Ein Tier-2-Plan ließ sich ohne Review auf main mergen (die Pflicht griff erst beim Archivieren).
- Code nach dem Prüfvermerk blieb grün.
- Ein übersprungener Hook oder ein Merge über den Plattform-Button fiel niemandem auf.

**Was sich ändert.**
- Der Push auf main verlangt ab Tier 2 den klärenden Pass.
- Ein Pass gilt nur für den `head`, den er nennt. Später geänderter Code in den Pfaden des Pushs macht ihn beim Merge-Push und in `finish.py` ungültig (Journal und Pläne ausgenommen).
- Ein Tier-3-Plan, der noch aktiv ist, während Commits auf main sein Issue beanspruchen, macht das Gate ohne Pass oder `review-waived:` auf jedem Lauf rot.
- Aktive Pläne werden wie archivierte auch über den Kurznamen ohne Datum erkannt.
- Das Rezept für Cloud-Sitzungen installiert die Git-Hooks, denn auch dort wird gepusht.

## v2.27.1 — Befunde einer unabhängigen Funktionsprüfung von v2.27.0 behoben · 2026-09-24

**Warum.** Eine unabhängige Funktionsprüfung von v2.27.0 fand drei Fehler, die dokumentierte Wege brachen.

**Was sich ändert.**
- `no-commit-to-branch` lief auch beim Pre-Push und blockierte den Merge-Push von `finish` und dem Zug. Es läuft jetzt nur beim Commit.
- Die Prüfung des gepushten Stands verglich bei einem annotierten Tag das Tag-Objekt statt des Commits.
- Mit `ci.github=false` war doc-drift ab dem ersten Lauf rot, weil start-here ein Skript nannte, das nur mit CI gerendert wird.
- `template_update.py` hebt eine ältere Standardinstallation auf `sbom: true` (dort war `sbom: false` nur aus `regulated: false` abgeleitet).
- `check_issues` liest eine durch alte Update-Helfer vervielfachte leere Antwort als leer.
- BOOTSTRAP nennt alle Dateien, die im Brownfield ein `--skip` und danach einen Merge brauchen, und den Weg für Installationen unter v2.24.0.
- Die Lagetabelle liest Pläne aus allen Worktrees. Ein Worker-Plan ohne Issue wird jetzt gefunden.
- Das Review-Gate meldet ein beanspruchtes Issue nicht mehr als planlos, wenn ein Plan unter Tier 2 es nennt.
- Veraltete Texte zu gestrichenen Modulen sind bereinigt, `fix-streak` meldet OK, `make_review_bundle.py` und `tidy.py` kennen `--help`.
- Aus der Prüfung des Referenzprojekts: In der CI meldet die Hook-Verdrahtung nichts (dort ist der Job die Durchsetzung, lokale Hooks braucht er nicht). Ein nicht berechenbarer Review-Digest in einem flachen Klon (Standard einer Cloud-Sitzung) ist ein Hinweis statt rot.

## v2.27.0 — KISS-Pass nach Messung, neues Logo, Arbeitsdokumente entfernt · 2026-09-24

**Warum.** Ein unabhängiger Audit hat am Referenzprojekt gemessen, was trägt: Welche Gates je etwas gefunden haben, welche Module Artefakte haben, welche Skripte genutzt werden.

**Was sich ändert.**
- Gestrichen ist, was im Referenzprojekt leer oder ungenutzt war: die Module `contracts` (`contract-first`, `contracts-drift`), `arch_docs`, `github_master` (mit `gh_sync`/`gh_board`) und `security_floor`, dazu `trace.py`, `new_issue.*` und der Workflow `cleanup-branches` (ersetzt durch `tidy`).
- Die Frage `regulated` entfällt. `sbom` bleibt und gehört jetzt zum Standard-Setup, weil eine SBOM für den produktiven Einsatz zählt.
- Ein älteres Manifest, das gestrichene Module nennt, läuft weiter. `template_update.py` entfernt ihre Dateien.
- Aus dem Referenzprojekt zurückgeholt, wo es sich bewährt hat:
  - das Gate `fix-streak`: Der dritte Fix an einer Datei im Branch wird benannt (Regel 6).
  - das Gate `ac-text-drift`: Ein Akzeptanzkriterium lautet in Spec und Inventar gleich.
  - die Prüfung, dass ein Pre-Push den geprüften Stand pusht (`PRE_COMMIT_TO_REF` gegen HEAD).
  - das Attest immer in den Journal-Ordner des Branches, sodass parallele Reviews nicht mehr in einer Tagesdatei kollidieren.
  - im Zug der Gate-Start über `gate_invoke`.
  - ein zweiter Lauf bei rotem Basisstand und der Push aus dem Staging-Worktree.
  - im Delta-Bundle nur die Befunde DIESES Vorgangs und nie ein veraltetes Bundle nach einem gescheiterten Lauf.
  - eine Anleitung für den Einrichtungs-Hook von Cloud-Sitzungen (`tower.md`).
- Es gibt jetzt 15 Gates statt 16/18.
- Logo: `docs/assets/` enthält das Zeichen (`mark.svg`), die Wortmarke für helle und dunkle Flächen und ein Social-Preview-Bild (1280×640). Drei Agenten laufen auf eigenen Spuren in ein Gate aus je vier Tiers, dessen Öffnung nur eine Linie breit ist, und verlassen es als eine geprüfte Linie: ein Häkchen, das in einem Merge-Punkt endet.
- Aufgeräumt: Die Arbeitsdokumente seit Juli sind aus dem Baum entfernt. Das sind `docs/design/` und `docs/plans/` (67 Entwürfe und Pläne, die meisten aus der Zeit vor dem Lean-Pass), `docs/pilots/`, die Audit-Berichte unter `.process-work/reviews/` und `docs/CAPABILITIES.md`, das der Überblick ersetzt. Sie bleiben in der Git-Historie, dieser CHANGELOG erzählt die Entwicklung.
- Der geltende Spec-Kit-Entwurf liegt jetzt bei der Analyse unter `docs/analysis/`.

## v2.26.0 — Die Sitzung auf dem anderen Host hat einen Namen · 2026-09-24

**Warum.** Im Piloten des Referenzprojekts gab der Cloud-Start im Terminal nur Text aus, kein JSON. Die Sitzungskennung stand nur darin, und der Steward sah nicht, welche Sitzung er prüfen musste.

**Was sich ändert.**
- `dispatch.py` liest die Sitzungskennung jetzt aus der Ausgabe der Übergabe (Stdout oder Log des tmux-Fensters).
- Sie wird per `phases.<phase>.handover_id` (Regex, Gruppe 1) oder als erste URL erkannt.
- `list`, `log` und der Tower zeigen sie.

## v2.25.0 — Remote-Übergabe aus einem Terminal · 2026-09-24

**Warum.** Im Referenzprojekt scheiterte die Übergabe eines Reviews an eine Cloud-Sitzung: Der Startbefehl lief nicht ohne Terminal, und `dispatch.py` startete ihn ohne.

**Was sich ändert.**
- Eine Remote-Phase mit `"runner": "tmux"` startet den Übergabebefehl jetzt in einem tmux-Fenster.
- `log` und `say` erreichen dieses Fenster.
- `list` zeigt `HAND-OVER FAILED (exit N)`, wenn die Übergabe mit Fehler endete, statt die Phase als laufend auszugeben.

## v2.24.0 — `pushed` wird geprüft, Befunde der Greenfield-Prüfung behoben · 2026-09-24

**Warum.** Im Referenzprojekt meldeten Worker an einem Tag dreimal `pushed`, bevor die Arbeit auf origin lag. Der Steward startete daraufhin die nächste Phase auf einem Branch ohne diese Arbeit.

**Was sich ändert.**
- `report.py pushed` verweigert jetzt, solange der Branch nicht mit dem HEAD des Worktrees auf origin liegt oder origin seit Phasenstart keinen neuen Commit hat.
- `dispatch.py` gibt den Startpunkt als `PROCESS_PHASE_BASE` mit.
- `--force` bleibt für ein unerreichbares origin und markiert die Meldung als unverifiziert.
- Eine Greenfield-Prüfung durch einen unabhängigen Agenten (leeres Repo, alle Harnesses, `regulated`, Hooks, Spec Kit, ein Tier-2-Durchlauf) fand keinen Blocker. Behoben wurde:
  - `template_update.py` verdoppelte bei jedem Lauf die Quotes leerer String-Antworten (`github_repo: ''`). Es erkennt jetzt eine HEAD-Installation vor dem Lauf statt an copiers Downgrade-Fehler.
  - `scripts/process/.gitignore` und `.process-work/.gitignore` halten `__pycache__/` und die Update-Deltas aus dem Worktree.
  - Das Spec-Kit-Setup entfernt die drei Skills auch unter `.github/skills` (Copilot).
  - `start-here.md` nennt `speckit` und `design-contracts` im Standard-Setup.
  - `workflow.md` sagt, dass `/report`, `/steward` und `/finish` Claude-Code-Commands sind und andere Harnesses die Skripte direkt aufrufen.
  - `rehydrate.py --check` bestätigt Erfolg, `train.py plan` ohne Commits hält statt zu scheitern, `finish.py` nennt `publish_and_prune` nur für Änderungen mit Spec.
- Das README ist neu und schlank, mit Verweis auf den Überblick, der jetzt auch englisch vorliegt (`docs/OVERVIEW.md`).

*Dokumentation als Einstieg, ohne Template-Änderung.*
- `docs/UEBERBLICK.md` (und inhaltsgleich als PDF) erklärt den Prozess in elf Kapiteln und ist der neue Einstieg aus dem README.
- BOOTSTRAP nennt die fünf tatsächlichen Fragen, empfiehlt für Updates `template_update.py` statt eines Beispiel-Dictionaries, das Module abgeschaltet hätte, und erklärt parallele Agenten (Modellpolitik, `rehydrate.py --install`, Steward, Dispatch, Zug). Beides wurde an einem frischen Headless-Render nachgeprüft.
- SYSTEM-REQUIREMENTS nennt GitLab und `parity` nicht mehr, dafür tmux und die Koordinationsskripte.
- Das öffentliche Repo nennt das Ursprungsprojekt nur noch als Referenzprojekt und enthält keine Betriebsdetails, Klientenbezüge oder Vornamen mehr. Die Neutralitätslisten der Tests bleiben.

*Lizenztext im gerenderten Repo, SBOM erzeugt statt gepflegt.*
- Warum: Das Template lieferte den Lizenztext nicht mit, obwohl Apache 2.0 ihn bei Weitergabe verlangt. Die Repo-SBOM war von Hand gepflegt und stand auf v1.37.0.
- Jedes eingerichtete Repository erhält `docs/process/LICENSE` (Apache 2.0, identisch mit dem Repo-`LICENSE`; ein Test hält beide gleich) und `docs/process/NOTICE.md`. Die Lizenz gilt für die gerenderten Prozessdateien, nicht für Code und Inhalt des Projekts. Geänderte Prozessdateien tragen einen Änderungshinweis.
- `tools/gen_sbom.py` erzeugt jetzt `docs/SBOM.md` und `docs/sbom.cdx.json` (CycloneDX 1.5, mit Hashes und Abhängigkeitsgraph, deterministisch) aus `pyproject.toml` und `uv.lock`.
- `test_sbom.py` lässt CI rot werden, sobald eine der beiden Dateien veraltet.

## Sub-Projekt-Tabelle (SP1–SP24)

Die Tabelle wurde bis SP24 gepflegt; ab SP25 trägt das Narrativ oben die Historie allein.

| Sub-Projekt | Inhalt | Status |
|---|---|---|
| **SP1** Foundation | Kern + Adapter + copier-Init + additiver Brownfield-Drop-in | ✅ ausgeliefert |
| **SP2** Architektur-Onboarding | Architektur-Interview + Verifikation gegen echten Code | ✅ ausgeliefert |
| **SP3** Prozess-Vervollständigung (Multi-Repo/-Mensch) | feature-registry · github-issues · contracts-drift | ✅ Slices 1–3 |
| **SP4** Prozess-Vervollständigung II | git-hooks (lokale Enforcement-Säule) · contract-first (Interface-declared-first-Gate) · parity (Capability×Surface-Matrix, Gap→Issue) · security-floor (Pattern-Floor über git-getrackte Dateien) | ✅ ausgeliefert |
| **Capstone** command-adapters | Harness-native Slash-Commands (Claude / Copilot / AGENTS.md), dünn auf `docs/process/` zeigend, vom doc-drift-gate mitgeprüft — schließt das „vollständig wie das Referenzprojekt"-Programm bei `v1.0.0` | ✅ ausgeliefert |
| **SP7** ci-adapters | GitLab CI als zweiter Enforcement-Transport (`ci`-Namespace, includable Job + Root-Shim) · dokumentierte No-CI-Degradation · Install-Fallbacks ohne `uv` (pipx / venv+pip / lokaler Clone) | ✅ ausgeliefert |
| **SP8** english-canon | Alle Artefakte englisch (halbiert die Doku-Token je Session) · Kernel-Regel „Dialog in Nutzersprache" · „Wann lohnt es nicht"-Ehrlichkeit · Journal-Pflicht erst ab Tier 2 | ✅ ausgeliefert |
| **SP9** audit-fixes | Drei-Achsen-Audit: alle bestätigten False-Greens geschlossen (Manifest load-bearing, arch-Fence, unborn-main-Hook, hooksPath-Guard) · Failure-Modes mit Diagnose statt Traceback · doc-drift versteht dokument-relative Links · Doku-Drift bereinigt | ✅ ausgeliefert |
| **SP10** telemetry | Effizienz messbar (Audit-Finding, aus dem Referenzprojekt generalisiert): `GRADE`-Trace-Konvention im Journal · Gate lintet das Trace-Format (kein stiller Telemetrie-Verlust) · read-only KPI-Cockpit (`process_kpis.py`: effectiveness/convergence/suite/tempo/cost/cfr) · Grader-Kalibrier-Suite mit den drei Vertrauens-Schwellen (≥20/≥5 · 0 False-PASS · ≥90 % ≤2 Runden) | ✅ ausgeliefert |
| **SP11** reaudit + public | Adversariales Re-Audit der Telemetry-Slice: False-Greens geschlossen (Suite-Shape-Alignment in Gefahr-Richtung, Filter=Grammatik, Unicode-round, Typo-Root) · Failure-Modes sprechen statt Tracebacks · persönliche Daten aus dem Tree, englischer README-Einstieg, `uv.lock` committed, CI least-privilege | ✅ ausgeliefert |
| **SP12** verification-independence | Kontext-Unabhängigkeit der Verifikation als Kern-Methodik (die Lücke nach dem Telemetry-Slice): Produktion warm (Kohärenz), Verifikation unabhängig, tier-gestaffelt (0–1 Selbstcheck · 2 frischer Bundle-Review · 3 cross-model + adversarial-refute) · Review attestiert seine Unabhängigkeit, sonst zählt sie einen Tier schwächer | ✅ ausgeliefert |
| **SP13** anchor-guidance | Zwei portable Lücken geschlossen (aus dem Vergleich mit einem reifen Adopter): der „Anker trägt Pointer, nicht driftendes Detail"-Diskriminator ist jetzt in `start-here.md` ausgesprochen (*driftet es beim Refactor? → nicht in den Anker*), plus wie man Anker für große Multi-Stack-Repos skaliert (nested per-Subtree-Anker) — hält den dünnen Kernel dünn | ✅ ausgeliefert |
| **SP14** junior-legibility | Drei Lücken aus einer Junior-Simulation geschlossen: eine stack-neutrale `review-checklist.md` (was ein Review wirklich prüft — Vollständigkeit, Korrektheit, **Security** untrusted-input→sink, Design/ein-Owner, Tests), eine „Wie erkenne ich meinen Tier?"-Heuristik in `risk-tiers.md`, und ein ehrlicher „Muster-Floor, nicht deine Security-Review"-Satz im security-floor-Modul | ✅ ausgeliefert |
| **SP15** arch-docs | Neues opt-in Modul: stakeholder-gerichtete Architektur-Doku (arc42/C4-lite) als `ARCHITECTURE-OVERVIEW.md`-Scaffold — Kontext, Qualitätsziele, Runtime, Deployment, Risiken/Tech-Debt, Glossar; Building-Blocks→arch-Block und Decisions→ADRs *verlinkt* statt dupliziert (ein Owner); Gate prüft nur mechanisch Ehrliches (tote ADR-Refs hart, Platzhalter als Note), täuscht nie „dokumentiert" vor | ✅ ausgeliefert |
| **SP16** review-breadth | `review-checklist.md` aus der Web-Lastigkeit gelöst: zwei stack-neutrale Dimensionen ergänzt — **Performance & Effizienz** (N+1, unbounded Fan-out, heiße Pfade) und **Observability & Betreibbarkeit** (fail-fast statt stiller Degradation, deploy-abhängige Fragen konditional formuliert); untrusted-input→sink breiter gefasst | ✅ ausgeliefert |
| **SP17** parallel-friction | Reibung für parallele Agenten auf einem Repo reduziert: das eine geteilte Tages-Journal wird per Branch shardbar (`.process-work/journal/<branch-slug>/YYYY-MM-DD.md` — Gate und Cockpit lesen rekursiv, beide Layouts funktionieren); neue „## Parallel efforts"-Sektion nennt den Trade-off ehrlich (Ausführung parallel+sharded, Integration serialisiert durch ff-only, nie zwei Efforts auf einem Owner) | ✅ ausgeliefert |
| **SP18** decision-records | ADR zum getypten **Decision Record** generalisiert (`Type: architecture \| product \| process`) — signifikante Produkt-/Prozessentscheidungen haben endlich ein Zuhause; Intent bleibt *ein* Wert pro Record (Atomaritäts-Forcing-Function). Erstes **Core-Gate** (`check_decisions.py`, immer aktiv, da `adr/` Core ist): Listing-Drift + ungültige Enums + inkohärente Status×Intent-Paare (`Superseded`+`keep`) hart, unausgefüllte Menüs/fehlender Type soft. Rule 4 verankert „signifikante Entscheidung → Decision Record" + Patch-Count-Gate (dritter Patch default-falsch) | ✅ ausgeliefert |
| **SP19** review-enforcement | Review-Unabhängigkeit von Prosa zu gegatetem Artefakt: strukturierte `REVIEW`-Attestierung im Journal, zweites **Core-Gate** (`check_review.py`). **Arithmetik** hart — ein `pass` darf keinen Tier klären, den seine Independence-Flags nicht tragen (Selbst-Review/warm klärt kein Tier 2+; Tier 3 braucht `cross-model` oder ehrliches `single-family`). **Presence** hart — ein gemergter (archivierter) Tier-3+-Plan ohne klärende Attestierung fällt durch, außer benannte `review-waived:`-Ausnahme. Identität/Modell-Wahrheit bleibt attestiert (Gate sieht die Review-Runtime nicht) — ehrliche Grenze, kein False-Green | ✅ ausgeliefert |
| **SP20** issue-centricity | GitHub-Issues stärker in den Fluss gezogen: **Issue-before-code** als Gate im `github-issues`-Modul — ein *aktiver* Tier-3+-Plan ohne `issue:`-Link (oder benanntes `issue-waived:`) fällt durch. Spiegelbild zum Review-Gate: Issues bei aktiven Plänen (Start), Reviews bei archivierten (Ende), kein Overlap. Claim/Heartbeat-Disziplin geschärft (Claim-Felder + Kadenz) — bewusst *nicht* gegatet (Social/Wall-clock nicht maschinenprüfbar), ehrlich so benannt. Alles opt-in unter dem Modul (Portabilität) | ✅ ausgeliefert |
| **SP21** dependency-sequencing | Stories können Abhängigkeiten deklarieren (`blocked_by: [STORY-NNNN]`, Sequenzierung, nicht Dekomposition). Feature-registry-Gate (Owner erweitert, kein Parallel-Gate) prüft hart: dangling Ref, Selbst-Referenz, **Dependency-Zyklus** (DFS, mit Pfad); soft: `done`-Story mit unfertigem Blocker. Read-only `story_order.py` berechnet ready-to-start-Set + topologische Reihenfolge. „Blocked by #N"-Rendering ins Issue bleibt optionale Projektion (Registry = SSOT) | ✅ ausgeliefert |
| **SP22** github-master | Opt-in Adapter, der die Wahrheitsrichtung dreht: **GitHub Issues = SSOT**, Datei-Registry wird Spiegel — ohne Netz in CI. Zwei Schichten strikt getrennt: **Sync** (`gh_sync.py`, zieht Issues → committeter `.process-work/github-snapshot.json`, Netz) vs. **Gate** (`check_github_master.py`, hermetisch offline über den Snapshot). Harte Master-Invarianten: jede lebende Story hat Issue-Ref + Snapshot-Eintrag (beidseitig vollständig), Drift auf title/status↔state; `null`-Slots für blocked_by/parent/board (spätere Slices). Portabler registry-master-Default bleibt unangetastet | ✅ ausgeliefert |
| **SP23** sub-issues | Dekomposition: `parent: STORY-NNNN` (Baum, orthogonal zu `blocked_by`). Feature-registry-Gate erweitert (geteilte Zyklus-DFS, ein Owner): parent dangling/self/**Zyklus** hart; soft: parent-done-vor-Kind, wörtliche Child↔Parent-Dopplung. Epic-Test-Regel gelöst: ein Parent darf `done` ohne eigenen Test nur wenn **alle Kinder done** (Kinder-Tests decken ab), ein Leaf nie. github-master driftprüft `parent` (Sub-Issues = Master); `story_order.py` zeigt Epic→Kinder-Hierarchie. Anti-Dup ehrlich nur bei wörtlicher Gleichheit prüfbar | ✅ ausgeliefert |
| **SP24** project-board | GitHub Project Board (Backlog→Ready→In-progress→Review→Done) — **automatisiert *und* gegatet**, ohne Hermetik zu brechen: `gh_board.py` (Netz) füllt den `board_status`-Slot im Snapshot, der **Gate prüft offline** die Konsistenz Spalte↔Story-Status↔Issue-State (unbekannte Spalte / Widerspruch hart; `deprecated` exempt). Kartenbewegung (`--push`) ist ein expliziter Extension-Point (GitHub-Write, best-effort, nie Gate). Eine kanonische Mapping-Tabelle | ✅ ausgeliefert |

## v2.23.0 — Lane-Sperre nach Lane und Phase · 2026-09-24

**Was sich ändert.**
- `dispatch.py` wertet die Lane-Sperre jetzt nach Lane und Phase aus statt pauschal.
- `lane.py status` wird zeilenweise gelesen. Ein gehaltenes `full` sperrt nur `execute` (Plan und Review laufen unter dem Zug). Ein gehaltenes `scoped` oder eine unbekannte Lane sperrt alles.
- Eine Remote-Phase sieht weder `max_workers` noch Lane, denn ihre Last liegt auf dem anderen Host.
- `--dry-run` nennt die Regel, die erlaubt oder verweigert hat, und behält bei Verweigerung Exit 3.
- `tower.md` und der Docstring sagen dasselbe.

## v2.22.0 — Phasen auf einem anderen Host · 2026-09-24

**Warum.** Der Steward im Referenzprojekt stellte fest: Der Engpass ist die CPU des Steuer-Hosts, nicht die Zahl der Plätze. Reviews binden viel davon und brauchen nur git.

**Was sich ändert.**
- Die Policy kennt `phases.<phase>` mit `command`, `runner` und `remote: true`.
- Ein Remote-Phase-Start legt keinen Worktree an. Der Befehl ist die Übergabe (Cloud-Sitzung, ssh). Der Branch muss auf origin liegen. Der Prompt weist den Worker an, mit `--sync` unter eigenem `PROCESS_HOST` zu melden.
- `list` zeigt REMOTE, `stop` vergisst nur den Record, `tower.py --remote` sieht die Meldungen.
- `tower.md` sagt, warum Reviews zuerst wandern (git-only, CPU-schwer, und ein frischer Klon auf einem anderen Host ist Unabhängigkeit) und dass ein Push von dort keinen lokalen Pre-Push-Hook durchläuft.
- `rehydrate.py` druckt nur die letzten zwölf Entscheidungen eines Plans. Ein Plan mit 113 DECISION-Zeilen ist ein Log, und jede Kompaktierung zahlte ihn.

## v2.21.0 — Aus dem ersten Steward-Tag · 2026-09-23

**Warum.** Zwei Befunde des Owners, beide aus dem Betrieb.
1. Der Steward ließ einen Worker eine Stunde auf `planned` warten, weil er nur alle 30 Minuten tickte und gerade eine Frage durchreichte. Die Anleitung kannte keine Wache.
2. Ein Gate war im Zug rot, im Root nicht reproduzierbar. Der Staging-Worktree lag unter `.git/process-train/`, und ein Dateilister, der jeden Pfad mit `.git`-Segment überspringt, sah einen leeren Baum.

**Was sich ändert.**
- Claude Code hat eine Wache: `Monitor` auf `tail -f` der Reports-Datei weckt den Steward beim nächsten `planned`/`pushed`/`blocked`/`review-pass`/`done` sofort. Sie lebt maximal 30 Minuten und wird bei jedem Wecken neu gestellt. Der `/loop`-Takt bleibt Rückfallebene (ein `DECISION NEEDED` ohne `blocked` sieht nur der Tower).
- Phasenwechsel warten auf niemanden: nach `planned` sofort `execute`, nach `pushed` sofort `review`. Der Owner wird informiert, nicht gefragt.
- Der Staging-Worktree liegt jetzt als Geschwister neben dem Root (`<root>-train`, wie die Dispatch-Worktrees). Nur Logs bleiben im git common dir.

## v2.20.1 — Subagenten im Worker: Lesen auslagern, nie die Änderung · 2026-09-23

**Was sich ändert.**
- `/execute` sagt jetzt, wofür ein Worker Subagenten nutzt: Suche über die Codebasis, Diagnose aus langen Testläufen, Doku-Abgleich. Viel lesen, wenig zurückgeben.
- Es sagt auch, wofür nicht: die Änderung selbst. Der Subagent kennt weder Kernel noch Ledger, und der Worker würde einen Commit signieren, den er nicht gesehen hat (Regel 1). Die Ausnahme bleibt das `[P]`-Protokoll.
- `rehydrate.py --install` behält die Escapes der Settings-Datei bei.

## v2.20.0 — Re-Hydrierung als Mechanismus, nicht als Satz · 2026-09-23

**Warum.** Bisher stand nur im Kernel „nach einer Kompaktierung lies Kernel, Regeln und Ledger neu". Das ist ein Satz, der die Kompaktierung überleben muss, vor der er warnt. Dem Owner fiel auf, dass Worker das nicht tun.

**Was sich ändert.**
- Neu `scripts/process/rehydrate.py` druckt, was `/prime` liest, und nichts mehr: Kernel-Block, Pflichtregeln, aktive Pläne mit Tier/Issue, DECISION-Ledger, offene DECISION-NEEDED-Fragen mit dem Hinweis „nicht selbst entscheiden", nächste Aufgabe, State-File, Journal-Shard. Es läuft als Claude-Code-`SessionStart`-Hook für `compact|resume`.
- `rehydrate.py --install` trägt den Hook idempotent in `.claude/settings.json` ein, ohne den Rest der Datei anzufassen (sie bleibt Projekteigentum). `--check` sagt, ob der Hook da ist.
- `/prime` bleibt für die Fälle, die der Hook nicht abdeckt. `start-here.md` beschreibt den Mechanismus.
- `dispatch.py` ersetzt im `command` der Policy auch `{branch}` und `{issue}`, damit eine Harness die Sitzung benennen kann. In Claude Code macht `--remote-control={branch}` jeden Worker in der Claude-App sichtbar (die `=`-Form, sonst frisst der optionale Name des Flags den Prompt).

## v2.19.2 — Fragen als Menü · 2026-09-23

**Was sich ändert.**
- Der Steward reicht eine Worker-Frage nicht mehr als Absatz durch, sondern als Auswahl.
- Wo die Harness ein Frage-Werkzeug hat (Claude Code: `AskUserQuestion`): eine Frage je Worker, mit den Optionen des Workers als anklickbare Antworten. Die Empfehlung steht zuerst und ist als „(Recommended)" markiert. Issue, Branch und Lage stehen im Fragetext.
- Ohne Werkzeug: eine nummerierte Liste.
- Bis zu vier offene Fragen in einem Aufruf, älteste zuerst.

**Wirkung.** Funktioniert in der App und per Remote Control.

## v2.19.1 — Zweites unabhängiges Review (v2.18/v2.19): 19 Befunde eingearbeitet · 2026-09-22

**Warum.** Ein frischer Reviewer las Dispatch, Tower, Train, Steward und Modellpolitik ohne Vorwissen. Die harten Befunde:
- tmux-Worker galten ewig als lebendig (die Shell-PID war nicht der Worker).
- `stop` konnte fremde Prozesse treffen (recycelte PID, PID 0 = eigene Gruppe).
- Ein fremdes Verzeichnis am Worktree-Pfad wurde als Worktree akzeptiert.
- Fragen im Worktree eines Workers sah der Tower nicht (er las nur den eigenen).
- Die Modell-KPIs zählten Runden je Meldung statt je Issue.
- Der Prompt lief trotz Doku durch eine interaktive Shell.
- Der Steward hatte Anweisungen ohne Mechanismus („Dateiwache", „Nachricht ins Fenster").

**Was sich ändert.**
- `dispatch.py` neu:
  - Lebendigkeit ist der Pane-Zustand (`pane_dead`, `remain-on-exit`), nie eine Shell-PID.
  - Records tragen PID plus Startzeit; `stop` beendet nur den aufgezeichneten Prozess.
  - Das Fenster läuft eine nicht-interaktive `sh` mit exakter POSIX-Quotierung und `exec`.
  - `{model}`/`{prompt}` werden auch innerhalb eines Tokens ersetzt.
  - `CLAUDECODE`/`CLAUDE_CODE_*` werden für beide Runner entfernt.
  - `issues.json` findet den Branch eines Issues auch nach einem Stop.
  - Der Prompt beginnt mit dem Slash-Befehl und trägt das Frageprotokoll.
  - Neu: `dispatch.py say <branch> "<Text>"` tippt eine Zeile in einen tmux-Worker.
  - `log` zeigt bei tmux den Bildschirm (ein TUI-Log ist Escape-Codes), sonst den Log-Schwanz ohne ANSI.
  - Die Dirty-Prüfung zählt Untracked mit.
- Tower:
  - `questions` liest jeden Worktree dieses Klons und per `git show` die Branches anderer Hosts (`--remote`).
  - Die Fragezeile verträgt Fettdruck und fehlendes „wer".
  - `sessions` zeigt den Zustand (live/dead/gone/unknown).
- Train: Ein offener `DECISION NEEDED` hält den Branch vom Zug.
- `process_context.py` führt `open_questions` je Plan (`/prime` sieht, worauf gewartet wird).
- KPI `models`: Ein Issue ist eine Einheit, das zuletzt gemeldete Modell je Phase besitzt sie, Runden zählen einmal je Issue.
- Steward-Anleitung ohne Erfindungen: Takt per `/loop`, keine Dateiwache im Prozess; Antworten per `say` an den fragenden Worker, nie zwei Schreiber auf einem Plan.
- Trust-Grenze der Policy (`command` läuft auf dem Steward-Host, wie CI-Konfiguration zu prüfen) in `tower.md` und der Policy selbst.
- Hinweis auf Berechtigungen (`-p` braucht eine Freigabe, interaktiv ggf. Trust-Dialog).

## v2.19.0 — Sichtbare Worker und ein Frageprotokoll · 2026-09-22

**Warum.** Maintainer-Erfahrung mit dem ersten Steward: „ich sehe zu wenig, Fragen kommen spät und ohne Kontext". Zwei Entwurfslücken, jetzt geschlossen.

**Was sich ändert.**
- **Worker als tmux-Fenster.**
  - Policy `runner: tmux`, `tmux_session`. `dispatch.py` öffnet je Worker ein Fenster einer tmux-Session, interaktiv und vom Menschen zu öffnen.
  - Die Ausgabe geht per pipe-pane ins Log. Der Start läuft als Shell, Pipe, send-keys, damit die erste Sekunde nicht verloren geht und die TUI ihr tty behält.
  - `dispatch.py log <branch>`.
  - Der Tower führt `sessions` mit letzter Ausgabezeile und Alter je Worker.
- **Frageprotokoll.**
  - Eine Frage an den Owner ist eine Zeile im Plan: `DECISION NEEDED <Datum> <Worker>: <Frage> — options: …; recommendation: …` plus `blocked`.
  - Der Tower führt `questions` und meldet sie als hohen Befund.
  - Die Antwort wird als `DECISION`-Zeile zurückgeschrieben, der Worker liest den Plan. Notizen bis 1000 Zeichen.
- **Der Steward wacht statt zu ticken.** Dateiwache auf Meldungen und Pläne, der Takt nur als Rückfallebene. Fragen werden vollständig und sofort durchgereicht: Issue, Branch, Frage, Optionen, Empfehlung, Lage.

Details: SP75

## v2.18.0 — Dispatch und Modell-Policy · 2026-09-21

**Warum.** Zwei Maintainer-Fragen: „startet das System die Sessions selbst?" (nein, bis jetzt) und „je Phase ein anderes LLM?" (ja, weil die Phasen über Artefakte getrennt sind: Plan und Decisions-Ledger, dann das Bundle).

**Was sich ändert.**
- `docs/process/model-policy.json` ist die eine Stelle, an der man dreht. Sie enthält Tier × Phase → Modell, den projekteigenen Startbefehl als Vorlage (`{model}`, `{prompt}`; der Prompt ist EIN Argument, nie durch eine Shell) und `max_workers`. Sie ist projekteigen und gehört in `.process-owned`.
- `dispatch.py` startet je Phase eine abgesetzte Session im Worktree des Branches (`start --issue N --phase plan|execute|review`, findet den Branch des Issues wieder). Es führt Buch in `.git/process-dispatch/`, zeigt Liveness (`list`) und stoppt nur eigene Kinder und nur bei committetem Baum (`stop`, `--force`). Es weigert sich, wenn `max_workers` erreicht oder die Lane gehalten ist.
- Messen statt Bauchgefühl: `report.py --model` (oder `PROCESS_MODEL`/`PROCESS_PHASE` aus dispatch) hält fest, welches Modell welche Phase fuhr. `process_kpis.py models` (Telemetrie) schneidet Review-Runden bis zum Pass und Blocks nach Tier × Phase × Modell. Das ist ehrlich ein Proxy mit Konfidenz, die Zahl, an der die Policy gemessen wird.
- `/steward` teilt über dispatch zu und ändert Modelle nur über die Policy-Datei.

Details: SP74

## v2.17.3 — Unabhängiges Review von Tower, Zug, Report, Designvertrag und Ledger · 2026-09-21

**Warum.** Maintainer: „check nochmal alles durch, ohne Bias". Ein frischer Reviewer ohne Kontext fand 26 Befunde, sechs davon hoch, alle mit Repro.

**Was sich ändert.**
- Zug:
  - Das Tier aus dem Roh-Text las eingezäunte Beispiele als Deklaration (jetzt `_unfenced` wie im Review-Gate).
  - Ein de-datierter Slug ließ einen Januar-Pass einen September-Plan gleichen Namens klären (jetzt die Eindeutigkeitsregel des Gates).
  - Ein Push nach origin ohne Vorfahren-Prüfung konnte ein main ohne lokale Commits veröffentlichen (jetzt Abbruch).
  - Ein gescheitertes lokales `branch -d` löschte trotzdem auf origin (jetzt gekoppelt und gemeldet).
  - Die Bisektion beschuldigte bei rotem main den ersten Kandidaten (jetzt Basis-Check: rotes main beschuldigt niemanden).
  - Konflikt-Aussteiger blieben stumm (jetzt `blocked`-Meldung).
- Tower:
  - main und `.process-work/` erzeugten Überlappungs-Befunde.
  - Ein README zählte als Plan.
  - Ein lokal anders benannter Branch überlappte mit sich selbst auf origin.
  - Ein fehlgeschlagener Fetch war unsichtbar (jetzt Befund `remote-unreachable`, kein `--prune`).
- Report:
  - Hostnamen wurden am ersten Punkt gekappt (`build.eu`/`build.us` teilten einen Ref).
  - Timeouts blieben ungefangen.
- Designvertrag:
  - `Decision: GO/NO-GO meeting` galt als GO.
  - Eingezäunte Beispiele zählten.
  - Jede 64-Hex-Zahl im Review galt als Siegel (jetzt nur eine benannte `manifest.sha256:`-Zeile).
  - Eine Unterüberschrift mit ID zählte als zweite Definition.
- Siegel: Ein verschachteltes `manifest.json` war vom Siegel ausgenommen.
- Ledger: `--full` prüfte neu, schrieb aber nicht zurück, ein vergifteter Eintrag überlebte (jetzt baut `--full` den Ledger neu).
- Doku an den Code angeglichen, Bedrohungsmodell des Towers ehrlich benannt.

## v2.17.2 — Anleitung verdrahtet; der Steward hält das Repo sauber und die Issues geschlossen · 2026-09-20

**Warum.** Maintainer-Frage „ist die Anleitung angepasst?": Nein, war sie nicht. Tower, Report, Zug und Steward standen nur in ihren eigenen Docs.

**Was sich ändert.**
- workflow.md „Parallel agents" erklärt die vier und sagt ausdrücklich, dass ohne Steward jede Session autonom bleibt: Gates und /finish tragen weiter, der Tower macht nur sichtbar, der Zug nur billiger.
- /plan, /execute, /review und /finish nennen ihren `/report`-Zustandswechsel. Der Zug nennt den Weg am /finish-Merge vorbei.
- README-Commands-Liste.
- Steward, Housekeeping-Abschnitt: täglich `tidy.py --apply` für den sicheren Teil, Owner-Frage für das, was tidy nur listet, `remote-residue` aus dem Tower.
- Steward, Issues-Abschnitt: Worker besitzen ihre Claims und Closes. Der Steward schließt Nachzügler mit dem Merge-Ref, macht Befunde zu getypten Issues und gibt tote Claims nach zwei Stunden frei.
- Der Zug druckt je gemergtem Branch die referenzierten Issues.

## v2.17.1 — Rückstand ist kein Flug · 2026-09-20

**Warum.** Erster Remote-Lauf im Referenzprojekt: Juli-Branches, tausende Commits hinter main, erschienen als „anderswo in Flug".

**Was sich ändert.** Ein Branch ohne Commit seit 14 Tagen wird gezählt statt gelistet und als ein Befund `remote-residue` gemeldet.

## v2.17.0 — Tower über Hosts hinweg · 2026-09-20

**Warum.** Maintainer-Anforderung: Der Prozess bleibt host-agnostisch. Im Referenzprojekt läuft die Steuerung auf einem Host, ein abgesetzter Worker auf einem zweiten. Der einzige Kanal, den jeder Host schon hat, ist git, also ist git der Transport.

**Was sich ändert.**
- `report.py --sync` (oder `PROCESS_REPORT_SYNC=1`) veröffentlicht die Meldungen eines Hosts als Blob unter `refs/process/reports/<host>` auf origin. Kein ssh, nichts auf einem Branch committed.
- `tower.py --remote` (oder `PROCESS_TOWER_REMOTE=1`) holt origin und diese Refs.
- Branches anderer Hosts erscheinen als `elsewhere` mit Vorsprung, Pfaden in Flug und Alter. Sie nehmen an der Überlappungsprüfung teil und können stale sein wie ein lokaler Worker.
- Die Meldungen aller Hosts werden zusammengeführt; je Worker gewinnt die jüngste.
- Starten und Stoppen auf dem anderen Host bleibt dessen Mechanismus; die Steward-Regel ändert sich nicht.

## v2.16.1 — Zugplan ohne Reste · 2026-09-20

**Warum.** Erster Lauf im Referenzprojekt: 350 bereits gemergte Branches erschienen als „nothing ahead".

**Was sich ändert.** Rückstände sind Sache von `tidy.py`, keine Kandidaten. Der Plan zeigt nur Branches mit Vorsprung.

## v2.16.0 — Merge-Zug und Steward-Rolle · 2026-09-20

**Warum.** Maintainer-Wunsch: Aufträge sammeln und zu einem günstigen Zeitpunkt effizient mergen und deployen, statt dass dreizehn Agenten dreizehn Volläufe und Deploys zahlen.

**Was sich ändert.**
- Neuer Merge-Zug `train.py`. `plan` zeigt, wer einsteigen darf und warum nicht; das Ergebnis wird berechnet, nie behauptet.
- Einstieg nur mit archiviertem Plan auf dem Branch und klärendem REVIEW-Pass oder Waiver. Eine Worker-Meldung gilt nur als Zeiger, nie als Ersatz für einen fehlenden Pass.
- Einstieg außerdem nur ohne Datei-Überlappung mit einem bereits eingestiegenen Branch und ohne rotes Gate.
- Abfahrt bei `--min-candidates` oder `--max-wait-hours`, nur bei freien Lanes; `--force` fährt sofort.
- `run` legt einen Staging-Branch aus main im eigenen Worktree an und merged die Kandidaten in Wartereihenfolge (Konflikt = aussteigen). Prozess-Gates und die volle Suite laufen EINMAL auf dem kombinierten Baum.
- Bei Rot findet eine Präfix-Bisektion den ersten Verursacher; er steigt aus und wird als `blocked` gemeldet.
- Bei Grün folgen Fast-forward von main, `--push`, das Löschen der Branches, `done` je Worker und `--deploy` einmal.
- Neue Steward-Rolle (`/steward`): Tower lesen statt Sessions befragen, Befunde nach Schwere abarbeiten, zuteilen, umlenken. Nur eigene Kinder stoppen, und nur nach committed Plan und Decisions. Den Zug abfertigen und dem Owner nur bei Ereignis schreiben.
- Der Steward implementiert, reviewt und zertifiziert nie. Die Modellwahl richtet sich nach dem Tier, das Budget gilt je Issue.
- Doku: `docs/process/train.md`.

Details: SP73

## v2.15.0 — Tower: berechnete Lage für parallele Arbeit · 2026-09-20

**Warum.** Die Idee des Maintainers: ein Agent, der viele Worker koordiniert, mit ihm spricht, Probleme findet und Ressourcen steuert. Bevor ein Agent urteilt, braucht er eine Lage, die nicht erzählt, sondern berechnet ist. Dieser deterministische Kern des Steuermanns liefert sie.

**Was sich ändert.**
- Neu `tower.py`: eine Tabelle aus Zustand, den der Prozess schon führt. Sie enthält alle Worktrees des Klons mit Vorsprung/Rückstand, Pfaden in Flug, Dirty-Zahl und Minuten seit dem letzten Commit.
- Außerdem Überlappungen zweier Worktrees auf derselben Datei (hoch) oder demselben Verzeichnis (niedrig), aktive Pläne mit Tier, Issue, Decisions-Zahl und design-contract-Bindung, Reviews des Tages, rote Gates mit Alter, Lanes, wo es sie gibt, und Worker-Meldungen.
- Deterministische Befunde mit Begründung: Überlappung, Tier-2+-Plan ohne Issue, Plan ohne Decisions-Ledger, Plan ohne Tier, chronisch rotes Gate, stiller Worker ohne Commit und Meldung seit einer Stunde, blockierter Worker, Branch weit hinter main. Optionen: `--json`, `--min-severity`, `--stale-minutes`.
- Worker-Protokoll (`/report`, `report.py`): planned/pushed/review-pass/blocked/done/idle, eine Zeile je Zustandswechsel in das gemeinsame Git-Common-Dir des Klons, nie committed.
- Doku: `docs/process/tower.md`.

**Wirkung.** Der Tower entscheidet nichts und redet mit niemandem. Er ist die Eingabe des Steuermanns, damit dessen Tokens in Urteil fließen (zuteilen, umlenken, beenden) und nicht in Nachfragen bei dreizehn Workern.

Details: SP72

## v2.14.4 — Kein Push wartet blind · 2026-09-18

**Warum.** Befund 2026-09-18 im Referenzprojekt: Der pre-push-Hook stand hinter einem Volllauf an, und der Tool-Call des Agenten starb nach 40 Minuten bei 96 % der Scoped-Tests, fünfmal hintereinander.

**Was sich ändert.**
- Neue Regel in git-hooks.md und `/finish`: Ein Hook, der Minuten laufen kann, wartet begrenzt und bricht mit Halter und Ausweg ab.
- Die Evidenz entsteht entkoppelt im Hintergrund (Certify-Schritt, Baum-Zertifikat); der Push liest sie.
- Das Werkzeug bleibt projektspezifisch. Im Referenzprojekt sind es ein Lane-Skript mit zwei Lanes und ein Certify-Ziel.

## v2.14.3 — Integritäts-Ledger im Review-Gate · 2026-09-15

**Warum.** Befund im Referenzprojekt: 628 digest-gebundene REVIEW-Zeilen, je Zeile mehrere git-diffs, eine kanonische Diff großer Spannen ~3 s. Der pre-push-Gate wurde nie fertig. Die Eingaben einer Verifikation sind im Klon unveränderlich, also auch ihr Ergebnis.

**Was sich ändert.**
- Ein einmal geprüfter Record wird in `.git/process-review-integrity` gemerkt, „ok" wie Mismatch. Ein erfundener Digest bleibt bei jedem Lauf rot, ohne neu gerechnet zu werden.
- Shards, die der Push selbst ändert, werden immer frisch geprüft. Fehlende Commits werden jedes Mal neu gesucht.
- `--full` oder `PROCESS_REVIEW_INTEGRITY=all` prüft alles; `PROCESS_REVIEW_INTEGRITY=in-flight` prüft nur die geänderten Shards (CI-Schalter für riesige Journale).

## v2.14.2 — Plan-Bindung an den genannten Vertrag · 2026-09-15

**Warum.** Erster Lauf im Referenzprojekt: ID-Familien sind surface-übergreifend (E1 ist auf Web wie in der App eine Ebene). Ein App-Plan wurde gegen den Web-Vertrag geprüft, und `C8` galt nicht als `C08`.

**Was sich ändert.**
- Ein Plan wird nur gegen den Vertrag geprüft, den er nennt (Pfad oder `design-contract: <surface>`-Zeile).
- Ein Plan mit Familien-IDs ohne Nennung bekommt genau eine Note.
- Nullen sind keine Identität.

## v2.14.1 — Siegel-Interop mit Render-Kit-Freezern · 2026-09-15

**Warum.** Anlass: drei bereits gesiegelte Runden im Referenzprojekt.

**Was sich ändert.**
- `seal.py --verify` und das design-contracts-Gate lesen auch das Manifest eines projekteigenen Render-Kit-Freezers.
- Dabei gilt: `files` als Liste `{path, sha256}`, Abhängigkeiten als `externalDependencies` mit ordnerrelativen `../..`-Pfaden, `manifest.sha256` in sha256sum-Form `<hex>  manifest.json`.
- Es bleibt dieselbe Formel und ein Verifizierer.

## v2.14.0 — Design-Verträge als Modul · 2026-09-15

**Warum.** Generalisiert aus der Praxis im Referenzprojekt für Web und App: UI-Arbeit scheiterte wiederholt daran, dass jeder Agent etwas Plausibles rendert und niemand sagen kann, welches Bild *richtig* war. Im Referenzprojekt geheilt durch je Surface einen Designvertrag mit stabilen IDs, gesiegelte Render-Runden als Referenz, unabhängiges Review mit GO und Amend-before-Code.

**Was sich ändert.** Das Template macht daraus ein Modul im Standard-Set, inert bis zum ersten Registry-Eintrag:
- **Registry** (`docs/process/design-contracts/<surface>.json`): Vertrag, Status draft/accepted, sha256-Pin, ID-Familien, ADR, Review, gesiegelte Referenz, Code-Pfade.
- **Gate** `check_design_contracts.py`. Hart bei: Pin-Drift ohne Re-Pin, doppelt definierter ID, accepted ohne ADR oder ohne Review mit `Decision: GO`, Review mit anderem Siegel als die Referenz, Referenz mit gebrochenem Siegel, aktivem Plan, der eine ID zitiert, die der Vertrag nicht kennt. Note bei: opakem Pin, Draft, Boards aus älterem Vertrag, Surface-Push ohne zitierte ID.
- **`seal.py`**: Manifest und sha256 über Rundenordner und deklarierte Abhängigkeiten. `--verify` schlägt auf editierte, fehlende und undeklarierte Dateien fehl; Drift einer Abhängigkeit ist Exit 2.
- **Vorlagen**: Vertragsgerüst mit §-Blöcken und Amendment-Log, Review-Vorlage mit Rubrik/GO/Siegel-Hash, Runden-README mit Ablauf.
- **Bindung ohne neue Kettenglieder**: R5 nennt jetzt auch die Vertrags-IDs. D8 beurteilt das AFTER-Bild gegen das gesiegelte Board der zitierten IDs. Review-Checkliste „Surfaces" und Regel 3 entsprechend. Das Review-Bundle nennt den regierenden Vertrag und die zitierten IDs.

**Wirkung.** Die Gestaltung selbst bleibt Menschen- und Reviewer-Urteil gegen die Boards. Render-Kit, Export-QA und Token-Lints bleiben projektspezifisch; das Modul beschreibt nur das Muster.

Details: SP71

## v2.13.0 — Evidenz wird berechnet, Dauerrot bekommt ein Alter · 2026-09-10

**Warum.** Maintainer-Befund aus einem zweiten Einsatz: 15 von 16 Review-Digests wurden nie berechnet. Es war plausibles Hex, das kein Byte-Strom irgendeines Commits erzeugt. Das Gate meldete es bei jedem Lauf, bis es als Dauerrot niemand mehr las. Dritter Maintainer-Befund: Zwei Pläne ohne `tier:`-Zeile waren für jedes Gate unsichtbar, bis sie eine bekamen und sofort zwei Pflichten scharf wurden.

**Was sich ändert.**
- **Evidenz wird berechnet, nie getippt.** `attest.py` schreibt die REVIEW-Zeile: Der Digest wird aus base/head mit der Formel des Gates neu gerechnet, ein veraltetes Bundle wird verweigert, die Grammatik geprüft, die Zeile an den Tagesshard angehängt.
- Die Formel ist EIN Owner in check_review. `CANONICAL_DIFF` pinnt jede git-Config-Stellschraube (algorithm, renames, prefix, abbrev, ext-diff, textconv), damit ein Digest auf jedem Klon gleich verifiziert. Legacy-Digests bleiben gültig.
- Ein Wert, den keine Formel erzeugt, heißt im Gate jetzt FABRICATED und zählt als fehlendes Review.
- **Dauerrot bekommt ein Alter.** gate_runner merkt sich je Gate den ersten roten Tag in `.git/` und druckt das Alter mit jedem Fehlschlag. Digest Sektion 8 zeigt es dem Owner.
- **Abschalten durch Weglassen geschlossen.** Ein aktiver Plan und ein specs/*/plan.md ohne Tier sind jetzt hart; archivierte bleiben Note.

Details: SP70

## v2.12.0 — Entscheidungen im Plan sichern · 2026-09-10

**Warum.** Maintainer-Befund aus einem zweiten Prozess-Einsatz: Entscheidungen im Dialog landen nicht im Plan und gehen beim Kompaktieren verloren. Der Kernel schützt sich selbst, Entscheidungen nicht.

**Was sich ändert.**
- **`## Decisions`-Ledger im Plan**: eine Zeile `DECISION <Datum> <wer>: <was> — because <warum>` je Entscheidung, geschrieben vor dem nächsten Schritt. Plan-, Execute- und Prime-Command sowie workflow.md tragen die Pflicht.
- **Re-Hydration liest sie**: process_context.py gibt das Ledger je aktivem Plan aus, sodass /prime, /execute und /review es nach jeder Kompaktierung wieder sehen. Die Kernel-Direktive nennt den Abschnitt, byte-identisch in allen vier Kopien.
- **Sichtbare Lücke**: Review-Gate-Note für Tier-2+-Pläne ohne den Abschnitt, auch specs/*/plan.md.

**Wirkung.** Das Gate kennt keine fehlende Entscheidung, aber ein Reviewer fragt bei leerem Ledger nach.

Details: SP69

## v2.11.0 — tidy.py räumt Altlasten auf · 2026-09-08

**Warum.** Auf die Maintainer-Frage „räumt der Prozess ausreichend auf?". Gemessen am Referenzprojekt: 353 von 457 Remote-Branches bereits gemergt, 9 von 35 Spec-Verzeichnissen fertig, 5 aktive Pläne älter als zwei Wochen, alles ohne Rhythmus. Nur die Plan-Archiv-Retention funktionierte, weil sie hart im Hook sitzt und der Fix ein Kommando ist.

**Was sich ändert.**
- **`tidy.py`**: ein Report je Altlast mit dem Kommando. `--apply` erledigt den sicheren Teil: gemergte Remote-Branches, fertige Spec-Verzeichnisse via publish_and_prune, Journal falten, alte Archive, template-delta.
- Alte aktive Pläne und stille Issues werden nur gelistet (Owner-Entscheidung).
- **Digest Sektion 7**: dieselben Zahlen jede Woche vor dem Owner.

Details: SP68

## v2.10.1 — Evidenz-Verzeichnis für Spec-Kit-Pläne · 2026-09-08

**Was sich ändert.** Das Evidenz-Verzeichnis eines Spec-Kit-Plans (`specs/NNN-x/plan.md`) wird über das Verzeichnis gefunden, nicht über den Dateinamen `plan`.

## v2.10.0 — UI-Evidenz: Vorher-Nachher-Paare · 2026-09-08

**Warum.** Auf die Maintainer-Frage „sind Screenshots zum Abgleich und zur Erfolgskontrolle hinterlegt?". Sie waren Beweis an der Untergrenze, aber kein Abgleich mit der Absicht und für den Owner unsichtbar.

**Was sich ändert.**
- **DoD D8**: ein Vorher-Nachher-Paar je Viewport, Theme und Zustand unter `.process-work/reviews/<slug>/`, aus dem Review-Report verlinkt. Das Nachher-Bild wird gegen die Absicht beurteilt, nicht nur gegen die Untergrenze.
- **Review-Bundle „UI evidence"**: listet das Paar und jedes Bild, das der Diff berührt. Ein fehlendes Paar ist ein Befund, kein Skip. /review und Checkliste verlangen das Urteil „entspricht der Absicht".
- **Digest Sektion 6**: was sich auf dem Bildschirm geändert hat, mit Evidenzpaaren und geänderten Pixel-Baselines als Pfaden zum Öffnen.
- **`check_baseline_duplicates.py`**: byte-identische Screenshots unter verschiedenen Namen sind Beweis für nichts. Ratchet mit Baseline-Pin.

**Wirkung.** Erster Lauf am Referenzprojekt: 16 Gruppen, darunter „Fehler" identisch mit „teilweise geladen".

Details: SP67

## v2.9.4 — Test-Lanes als geteilte Ressource · 2026-09-07

**Warum.** Befund im Referenzprojekt: Vier Agenten in vier Worktrees ließen ihre gescopten Suiten gleichzeitig laufen, Load 6, alles kroch. Ein kriechendes Gate wird umgangen.

**Was sich ändert.** testing.md: Zertifikats-Transfer am Push und eine flock-Spur je Host. Anstellen statt drosseln, kein Bypass.

## v2.9.3 — Drei Befunde einer Worker-Session generisch geschlossen · 2026-09-07

**Warum.** Drei Befunde einer Worker-Session. Auf einem Worker-Host lief monatelang eine Juni-Kopie von pre-push aus `.git/hooks`, und ein geleaktes GIT_DIR schaltete darüber das echte Repo auf `core.bare=true`. `gh issue comment` läuft über GraphQL, dessen Sekundärlimit stundenlang blockte, während das REST-Budget unberührt war. Anlass für die Deny-Liste: projektinterne Bezeichner in einem Spec-Snapshot.

**Was sich ändert.**
- **Hook-Doktor für `.githooks/`**: Er prüft auch das andere Manager-Modell. Ein getracktes, befülltes Hook-Verzeichnis ohne passendes `core.hooksPath` liest git nie und ist hart, in gate_runner und in finish.
- **REST-Fallback beim Posten**: `publish_and_prune` fällt auf `gh api …/comments` zurück, wenn `gh issue comment` am GraphQL-Sekundärlimit scheitert. Die Verifikation liest zuerst per REST.
- **Deny-Liste vor dem Veröffentlichen**: `.publish-denylist` mit projekteigenen Regexes, die beide Publish-Skripte (publish_and_prune und publish_review.sh) prüfen, bevor etwas das Repo verlässt. Ein Treffer verweigert den Post und nennt die Zeile.

## v2.9.2 — Zertifikate nach dem Bezeugten verschlüsselt · 2026-09-07

**Warum.** Befund im Referenzprojekt: Parallele Worktrees zerhauten sich mit einer Slot-Datei „der zertifizierte Baum" gegenseitig die Zertifizierung.

**Was sich ändert.** Zertifikate sind nach dem verschlüsselt, was sie bezeugen: ein Eintrag je Tree-Hash, nie ein einzelner Slot. Zwischendateien pro Lauf entstehen per mktemp, nie über einen festen geteilten Pfad (testing.md).

## v2.9.1 — template_update.py setzt aufgezeichnete Antworten neu · 2026-09-07

**Warum.** Der erste echte Lauf von `template_update.py` am Referenzprojekt deckte einen Copier-Fallstrick auf: `modules` und `harnesses` sind abgeleitete (`when: false`) Antworten, die copier bei jedem Update aus dem Default neu berechnet. Die aufgezeichnete Antwort gewinnt NICHT, ein abgeschaltetes Modul kommt still zurück (beobachtet: git-hooks samt Anker-Konflikt).

**Was sich ändert.**
- Der Helfer setzt jetzt jede aufgezeichnete Antwort als `--data` neu.
- BOOTSTRAP korrigiert die frühere Behauptung „recorded modules dict wins".

## v2.9.0 — Token-Sparer: Kontextkosten, Journal-Kompaktion, Template-Update · 2026-09-07

**Warum.** Die restlichen drei Kandidaten aus der Maintainer-Frage „was lässt sich noch per Skript automatisieren". Aus der Stunde Hand-Konfliktlösung pro Release, gemessen am Referenzprojekt mit fünf Skripten, einem Doc und einem Command, wird ein mechanischer Port.

**Was sich ändert.**
- **Kontextkosten messen** (`process_context.py --cost`): Was ein Session-Start lädt, gruppiert nach Anker, Commands, Prozessdokus, Produktrahmen, aktive Pläne, State/Journal, alle Journal-Shards, Spec-Verzeichnisse. Dazu die Session-Start-Schätzung und die zehn größten Dateien. Gerechnet wird chars/4, also vergleichbar untereinander, nicht mit der Rechnung. Erst messen, dann kürzen.
- **Journal-Kompaktion** (`compact_journal.py`): Shards älter als N Wochen werden in ein Monatsarchiv gefaltet. Es behält exakt die maschinell gelesenen Records (REVIEW, GRADE) wörtlich und gibt die Prosa an git ab. Gates und trace globben das Archiv wie jeden Shard; gefenzte Zitate fallen mit der Prosa weg. Dry-Run per Default.
- **Template-Update mit Owner-Liste** (`template_update.py` + `.process-owned`): copier update wie gehabt, die Owner-Dateien bleiben wie committet. Das Template-eigene Delta je Owner-Datei (alter Release-Render gegen neuen) landet als Diff unter `.process-work/template-delta/<ref>/`.

Details: SP66

## v2.8.1 — Note-Ledger im gate_runner und finish.py --apply · 2026-09-07

**Warum.** Zwei Token- und Zeitsparer auf die Maintainer-Frage „was lässt sich noch per Skript automatisieren". Jede Gate-Note landet im Kontext des Agenten, und die Notes sind konstruktionsbedingt stabil (Pre-Adoption-Zustände, Platzhalter, Freshness-Hinweise). Also kostete jeder Push dieselben Zeilen und begrub die eine, die sich geändert hat. Der Tail-Checker druckte den deterministischen Teil zum Abtippen.

**Was sich ändert.**
- **Note-Ledger im gate_runner**: Der Runner merkt sich die Notes des letzten Laufs in `.git/`, druckt nur Neues und zählt das Unterdrückte. `--all-notes` zeigt alles. Ein frischer Checkout hat kein Ledger und druckt alles; CI erbt kein lokales Schweigen.
- **`finish.py --apply`**: Der Tail-Checker führt den deterministischen Teil selbst aus. Archiv-Commit und Rebase laufen immer; Merge, Push und Branch-Löschen nur hinter der vollen Suite des Pakets. `--tests CMD` läuft sie, `--tests-passed` behauptet sie.
- Jeder Schritt druckt sein Kommando, der erste Fehler stoppt in einem Zustand, den git erklärt.

## v2.8.0 — Vier Prozess-Erfindungen aus dem Referenzprojekt im Kern · 2026-09-07

**Warum.** Reference-upstreaming: Vier Prozess-Erfindungen aus dem Referenzprojekt, die generisch tragen, werden in den Kern gehoben. Ein Runner, der nicht anläuft, ist ein Launch-Problem mit anderem Owner als eine Regression. Die Registrierung war im Referenzprojekt 25 Tage lang unbemerkt stumm. Dort blockte ein fremdes Entscheidungspapier im Baum einen unbeteiligten Branch.

**Was sich ändert.**
- **Launch-Owner** (`gate_invoke.py`, reines stdlib): die eine Stelle, die entscheidet, womit ein PEP-723-deklarierendes Skript gestartet wird. Kinder des Runners, `finish.py` und das Review-Bundle laufen darüber. „Nicht startbar" wird getrennt von „rot" gemeldet.
- **Hook-Doktor** (dasselbe Modul): `.pre-commit-config.yaml` neben gesetztem `core.hooksPath` heißt, jede Registrierung ist stumm. gate_runner und finish blocken hart. Ein nie installierter Hook ist eine Note bzw. ein finish-Blocker: Ein fehlender Check ist ein Blocker, nie ein Skip.
- **Push-verankerte Presence** (check_review): Ein aktiver Tier-3-Plan, den DIESER Push trägt, braucht den clearing pass hart auf dem Push nach main/master, sonst als Note. „Trägt" heißt: Datei im gepushten Bereich oder Issue per Closing-Trailer/`(#N)`-Subject beansprucht. Das Ziel liest das Gate aus `PRE_COMMIT_REMOTE_BRANCH` des pre-commit-Frameworks oder `PROCESS_PUSH_TARGETS` eines eigenen Hooks. Bekannte Grenze: Ein serverseitig gemergter PR pusht main nie lokal; dort bleibt finish.py der Stop.
- **finish auf Branch-Besitz gescoped**: Nur Pläne, die der Branch trägt oder beansprucht, sind seine Review-Schuld und Archivierungspflicht.
- **UI-Wiederverwendungspflicht**: DoR R5 / DoD D7 verlangen eine Reuse-Map vor der Implementierung und einen Konsumenten-Nachweis danach. Review-checklist „Surfaces": nichts geclippt, 24-px-Ziele nach WCAG 2.5.8, zugänglicher Name auf jedem Button/Link, nichts verdeckt, vier Zustände, beide Themes. Stack-Guides schärfen, senken nie.
- **Ratchet-Muster** (testing.md): Die Baseline pinnt Legacy, neue Befunde und verwaiste Ausnahmen scheitern, die Baseline kann nur schrumpfen.
- **„Unmessbar ist nicht rot"**: Mess-Gates verweigern auf belastetem Host mit eigenem Exit-Code (EX_TEMPFAIL), statt zu scheitern.

Details: SP65

## v2.7.8 — Records sind Leitplanken, kein Beton · 2026-08-29

**Warum.** Auf Wunsch des Maintainers festgehalten.

**Was sich ändert.**
- ADRs und Contracts DÜRFEN geändert werden, wenn die Lösung dadurch dauerhaft tragfähiger, technisch besser oder klarer wird. Das allein ist ein hinreichender Grund.
- Die zwei Ehrlichkeitspflichten sind die ganze Latte. Benennen, was besser wird und warum es langfristig hält (nicht bloß „gerade bequemer"). Die Änderung im selben Aufwand machen wie der Code, der sie voraussetzt (Rule 4): Supersession bzw. versionierter Contract-Wechsel mit allen Konsumenten, nie stille Drift.
- `adr/README` und `contract-first.md` tragen den Grundsatz.

## v2.7.7 — Vier-Zustands-Pflicht für UI-Stories · 2026-08-28

**Warum.** Die Härtungswellen-Analyse zeigte: etwa ein Viertel der Fixes im Referenzprojekt waren Kalt-, Leer- oder Offline-Zustände („unknown stock als leer gerendert", Scope-Fallback beim Laden). „Unknown" ist der Zustand, der unbenannt kaputt ausgeliefert wird: not-yet-resolved ist weder leer noch Fehler.

**Was sich ändert.** Das Spec-Template verlangt pro berührter Oberfläche eine Tabelle mit den Zuständen loading / empty / error / **unknown**, je mit einem erwarteten Verhalten. Das sind die DoR-R2-Zwillinge, für UI konkretisiert.

## v2.7.6 — Die Test-Suite als gemanagtes Asset · 2026-08-27

**Warum.** Der Maintainer-Befund „immer noch extrem viel Zeit für Tests". Gemessen: Die Vitest-Suite wuchs in zwei Wochen um 43 %, es gab 69 E2E-Specs × 2 Plattformen, und Stabilitätsbeweise liefen als 5× Voll-Suite.

**Was sich ändert.**
- **E2E-Budget pro Feature = 1, Floor UND Ceiling.** Ein wachsendes Feature ersetzt seinen E2E-Beweis. Plattform-Varianten nur bei abweichendem Verhalten. Konsolidierungs-Pässe sind Wartung. Jeder pensionierte Test braucht einen benannten billigeren Ersatz.
- **Stabilitätsbeweise scoped × N, voll × 1** (`testing.md`).
- **Test-Estate-Trend im Owner-Digest.** Unit- und E2E-Dateizahlen jetzt vs. vor 14 Tagen, git-basiert, read-only.

**Wirkung.** Wachstum wird sichtbar, bevor es sich wieder wie heute anfühlt.

## v2.7.5 — Zertifikats-Transfer auch bergab · 2026-08-21

**Warum.** Ein Live-Befund des Maintainers: Das Push-Gate zieht die volle Suite, gleich danach läuft der Boundary-Lauf nochmal, ohne Änderung dazwischen.

**Was sich ändert.**
- **Stärkere Evidenz ersetzt schwächere.** Ein Voll-Lauf-Trigger am Push darf auf ein Zertifikat memoisieren, das denselben Baum in einer Obermengen-Konfiguration deckt (Coverage-Lauf ⊇ einfacher Lauf).
- Die Reihenfolge am Kohärenzpunkt ist damit Boundary-Lauf → Push → Review → Merge. Ein Voll-Lauf pro Batch; alle späteren Gates lesen das Zertifikat, statt es neu zu verdienen.
- Klarstellung: Der Review-Preflight fährt nur die Prozess-Gates, nie die Suite.

## v2.7.4 — Push- und Zertifikats-Ökonomie · 2026-08-20

**Warum.** Der Maintainer-Befund „Deploy 20 min, Push-Gate ähnlich".

**Was sich ändert.**
- **Push an Kohärenzpunkten, nicht pro Commit.** Die Push-Gates bepreisen die gepushte Spanne; fünf zusammengehörige Commits in einem Push kosten einen Gate-Lauf. Grenzen: vor Bundle-Bau, vor Session-Ende, oft genug für die Parallel-Sichtbarkeit (`commits.md`).
- **Bezahlte Vollständigkeit ist übertragbar.** Der Boundary-Volllauf schreibt die Zertifikate, auf die spätere Gates memoisieren (Coverage-Tree-Cert). Sie werden in der zertifizierenden Konfiguration verdient, nie behauptet. Ein Deploy-Gate auf demselben Baum wird zum Memo-Hit statt zur Doppelzahlung (`testing.md`).

## v2.7.3 — Test-Ökonomie als generisches Muster · 2026-08-18

**Warum.** Die Maintainer-Frage „voller Testlauf bei jeder Änderung?".

**Was sich ändert.**
- **Selektion nah am Edit, Vollständigkeit nah am Merge.** `testing.md` trägt die Staffel.
- Pro Task und Push läuft die gescopte Menge (Modul-Graph/`vitest related` oder auditierbare Modul-Karte). Ehrliche Voll-Lauf-Trigger gelten für alles, was nicht über Imports wirkt (Config, Tokens, globale Styles, Schema, DI, Fixtures).
- Am Merge-Boundary läuft die VOLLE Suite genau einmal für das ganze Batch. Mehrere Änderungen teilen sich einen Voll-Lauf; Selektion ist nie das letzte Netz.
- `finish.py` druckt den Voll-Suite-Schritt vor dem Merge.

## v2.7.2 — Zwei Gate-Defekte aus dem frischen Klon · 2026-08-17

**Warum.** Zwei Defekte aus dem frischen Klon des Referenzprojekts, dem ersten kalten Prüfstand nach Wochen warmer Sessions.

**Was sich ändert.**
- **Digest-Bindung ehrlich degradiert.** Nach Rebase-Merge und Branch-Löschung existieren die Pre-Merge-SHAs in keinem frischen Klon. Nicht auflösbare Artifact-Commits sind jetzt Note („unverifiable here") statt hartem Rot, das rückwirkend jeden Klon für jede korrekt gebundene historische Review röten würde. Ein Digest-MISMATCH bleibt hart.
- **Tier-Deckel in der Presence-Arithmetik.** Die REVIEW-Grammatik deckelt tier bei 3. Ein Plan auf erweiterter Downstream-Skala (`tier: 4/5`) cleart an der gegateten Decke (min(tier,3)) statt an einer unerfüllbaren Latte, Archiv- und Speckit-Pfad gleichermaßen.

## v2.7.1 — Speckit-Presence und Gate-Hygiene · 2026-08-17

**Warum.** Der Befund im Referenzprojekt: „Slices 009–016 liefen am stärksten Gate vorbei". Die Spec-Kit-Pläne leben in `specs/<dir>/plan.md` und werden nie archiviert. Das Review-Presence-Gate scannte nur `.process-work/plans/archive/` und konnte den Standardweg nicht sehen.

**Was sich ändert.**
- **Speckit-Presence** (`speckit_unreviewed` in check_review): Ein voll abgehaktes tasks.md plus ein Tier-2+-Plan ohne Waiver braucht den clearing pass. `finish.py` blockt hart am Merge-Ritus. Das Review-Gate meldet nur als Note: hart am Push würde jeden Push zwischen letztem Tick und Review röten. `commits.md` benennt die Speckit-Variante des Archiv-Schritts: publish_and_prune statt Archiv-Move; finish druckt die fertigen Verzeichnisse einzeln.
- **Owner-Brief-Note** (speckit-Gate): spec.md ohne Owner-brief-Sektion gibt eine Note. 2 von 6 neuen Specs im Referenzprojekt hatten den Brief vergessen.
- **Waiver-Ehrlichkeit:** Ein Plan mit `issue:`-Anker besitzt seine Waiver dort. Nur trackerlose Waiver werden geflaggt. Der Digest ist gleichgezogen.
- **ADR-Rauschen:** Die Intent-Note entfällt für rejected/superseded; historische Records haben keine Endorsement-Achse.

Details: SP64

## v2.7.0 — Owner-Loop: der Mensch als echter Knoten · 2026-08-13

**Warum.** Der Maintainer-Befund „ich reviewe die Slices kaum — und verstehe die Specs oft nicht". Der Mensch wird ein echter Knoten des Loop-Graphen, mit definierten Eingangs-Kanten statt Polling.

**Was sich ändert.**
- **Owner brief.** Pflicht-Vorspann jeder Spec: fünf Klartext-Sätze ohne Jargon und Dateinamen (Was / Warum / sichtbare Änderung / Risiko / „Your call"). Er führt den staged Issue-Kommentar an und macht das Einflussfenster benutzbar.
- **`human_digest.py`.** Die Eingangs-Kanten als EINE Seite: wartende Specs samt Brief und offenen Fragen, Merges der letzten N Tage, stehende Waiver-Schulden, Fix-Cluster. Read-only; fehlende Quellen werden benannt statt still leer gelassen.
- **Sampling-Audit.** Ein gemergtes Paket pro Woche, deterministisch per ISO-Woche gewählt (kein Re-Rollen). Review by exception statt Diff-Konkurrenz zum Modell-Reviewer (`verification-independence.md`).
- **owner-digest-Workflow.** Wöchentlich Mo plus Dispatch; der Digest geht in die Step-Summary.

Details: SP63

## v2.6.2 — [P]-Gruppen wirklich nutzen · 2026-08-13

**Was sich ändert.** „Parallel edit, serial commit":
- [P]-Tasks laufen als gleichzeitige Subagents im selben Worktree. Die Subagents editieren ihr disjunktes Datei-Paket und liefern Test-Evidenz; sie committen nie.
- Der Orchestrator serialisiert den Schwanz jedes Tasks (atomarer Commit, Checkbox, Gate) in Abhängigkeitsreihenfolge.
- `/plan` schärft [P] auf „kein geteilter Berührungspunkt", inklusive Barrel-Exports, Manifeste und generierte Indizes. Ein falscher Marker wäre eine Working-Tree-Kollision.

## v2.6.1 — Slice-Ökonomie nachgeschärft · 2026-08-13

**Warum.** Der #688-Befund „50 Tasks, extrem lang".

**Was sich ändert.**
- **Task-Korn.** Ein Task = ein Verhalten, Test UND Implementierung. Die TDD-Reihenfolge lebt IM Task, nie als Task-Paar. Der Task ist die Einheit von Planung, Checkbox, Gate-Lauf und Bericht: 50 Tasks, die 30 sein könnten, zahlen das Ritual zwanzigmal umsonst.
- **Tier pro Stage.** Bei Stage-Merges trägt jede Stage ihren eigenen Tier. Eine verhaltensneutrale Extraktions-Stage mit mechanischem Beweis ist Tier 2, auch wenn die verhaltensändernde Stage Tier 3 ist (`risk-tiers.md`).
- **Mechanik vor Urteil.** Alle mechanischen Detektoren laufen VOR dem Review-Bundle und ihre Ergebnisse wandern hinein. Der Modell-Reviewer verifiziert die Mechanik-Schicht, statt sie zu entdecken. Ein grep-barer Befund kostet mechanisch Cents, per Review eine Runde.

Details: #688

## v2.6.0 — Längsschnitt: Muster zwischen Paketen · 2026-08-13

**Warum.** Der Befund im Referenzprojekt: „53 fix-Commits in 5 Tagen, ein Scope-Cluster mit 13 Fixes, jeder einzeln durch alle Gates". Der Prozess regierte das einzelne Paket, hatte aber kein Organ für Muster ZWISCHEN Paketen.

**Was sich ändert.**
- **Fix-Cluster-Advisory** (`process_kpis clusters`): Rule 6 sessionübergreifend; der Zähler lebt in git. Debug-Command, `workflow.md` und Review-Checkliste tragen die Stopp-Regel „dritter Fix am selben Verhalten = fehlende Spezifikation".
- **Invarianten-Heimat.** Decision-Record-Typ `invariant` für featureübergreifende Verhaltensregeln. Eine `## Test`-Pflicht gilt als Enforcement-Zwilling ab Accepted; das decisions-Gate prüft sie.
- **Degradations-Schulden.** `review-waived:`/`spec-waived:` ohne Issue-Ref gibt eine Note „a debt with an owner".
- **KPI-Trigger.** Monatlicher process-kpis-Workflow: Ein KPI ohne Trigger existiert nicht.
- **`/finish`** (`finish.py`): der Merge-Schwanz als EIN Verdikt. Clearing pass, grüne Gates, sauberer Tree, dann der Rest-Ritus in Reihenfolge. Read-only; gebaut gegen die beobachteten Tail-Ausfälle #652/#653/#660.

Details: SP62, #652, #653, #660

## v2.5.2 — Runden-Ökonomie der Review-Schleife dokumentiert · 2026-08-12

**Warum.** Der Maintainer-Befund „bei jeder Abweichung läuft die gesamte Kette". Das `--since`-Delta-Bundle existierte seit v2.3.0, aber kein Dokument und kein Command lehrte es.

**Was sich ändert.** `/review`, `workflow.md` (Review) und `verification-independence.md` beschreiben jetzt die drei Preisregeln:
- Findings einer Runde bündeln: ein Fix-Pass, ein Push. Jeder zusätzliche Head-Commit bezahlt die Push-Gates und Tests erneut.
- Runde 2+ als Delta-Bundle über `--since`. Der Volldiff bleibt digest-gebunden; Tier 3 liest immer voll.
- Einmal rebasen, vor der ersten Runde. Jede spätere Rebase entwertet die Digests.

## v2.5.1 — Modell-Routing als Harness-Default · 2026-08-11

**Was sich ändert.**
- `model:`-Frontmatter auf den Phase-Commands: `/brainstorm` und `/plan` auf dem stärksten Modell (Urteilsdichte: ein Spec-/Plan-Fehler kostet sein Vielfaches stromabwärts), `/review` auf `opus`. Die Execution erbt das Sitzungs-Arbeitsmodell.
- Die `/speckit-*`-Commands bleiben unberührt, da ein Spec-Kit-Update sie überschreibt. Das Routing lebt in den Wrapper-Commands.
- Doku im speckit-Modul aktualisiert.
- Kein neues Gate, keine Config-Achse: Routing bleibt Engine-/Harness-Verhalten.

## v2.5.0 — Sichtbarkeits-Paket: Issue bei der Idee, Stage-Publishing, Review-Ökonomie · 2026-08-08

**Warum.** Aus dem Lebenszyklus-Review des Maintainers. Das Einflussfenster des Menschen ist die Spec-/Design-Phase.

**Was sich ändert.**
- **Issue bei der Idee statt beim Plan.** Das Tracking-Issue entsteht beim Brainstorm-Eintritt. Eine aktive `specs/*/spec.md` ohne `issue:`-Zeile ist hart (issue-before-spec im Issues-Gate).
- **Stage-Publishing.** `publish_and_prune --stage` postet die fertige Spec (und Design) als datierten Read-only-Snapshot-Kommentar ans Issue und prunt nichts. Neue Issue-Kommentare sind Clarify-Input vor `/plan`.
- **Review-Ökonomie für Subagent-Engines.** Task-Reviews nur für Owner-/Integrations-Tasks (Mechanik im Sammel-Checkpoint). Runde 2+ als `--since`-Delta. Die finale Whole-Branch-Review des Engines IST die attestierte Merge-Review: ein Deep-Review auf dem stärksten Modell statt zwei (~5 statt ~9 Läufe pro #651-großem Paket).

Details: SP61, #651

## v2.4.0 — Engine-Freiheit und Hygiene · 2026-08-08

**Warum.** Aus dem Live-Betrieb der SpecKit/Superpowers-Kombination im Referenzprojekt.

**Was sich ändert.**
- „The execute engine is free, the artifacts are not": Subagent-per-Task-Engines sind im Execute sanktioniert, solange die Artefakt-Invarianten halten und die Merge-Review die attestierte bleibt.
- Der **Prose-Tier-Detector** im Review-Gate macht den Drittskill-Fehlermodus laut: Ein Plan erwähnt „Tier N", deklariert aber keine `tier:`-Zeile, sodass alle tier-gekeyten Gates unbewaffnet sind (live auf #651 gefunden).
- **„Merge leaves no residue"** in `commits.md`: Branch löschen, `git worktree remove`/`prune`.
- Der dispatchbare **cleanup-branches-Workflow** (patch-identitäts-basiert, Dry-Run-Default, Open-PR-Schutz), im Repo und im Template.

Details: SP60, #651

## v2.3.0 — Downstream-Backflow aus dem DATEV-Fork · 2026-08-07

**Warum.** Die vier generalisierbaren Beiträge aus dem privaten DATEV-Fork, per Patch-Handoff übernommen (der Fork darf keine PRs stellen).

**Was sich ändert.**
- **Copier-Render-Cache in den Tests.** Jedes Answer-Set rendert einmal pro Session, jeder Test bekommt seine Kopie. Die volle Suite sinkt von ~4,5 min auf ~1,5 min.
- **Gate-Preflight vor dem Review-Bundle.** Rote Gates ergeben kein review-fertiges Bundle; `--skip-preflight` ist der bewusste Ausweg.
- **Begrenzte Delta-Re-Reviews.** `--since` mit Voll-Artefakt-Bindung, mitgeführten Vorbefunden und Tier-3-Ablehnung.
- **Advisory Finding-Ratchet.** `gate=judgement|possible|<rule>` an FINDING-Zeilen; `possible` markiert Automatisierungskandidaten als Note, nie blockierend.

Bewusst NICHT übernommen: Model-Routing, CODEOWNERS-Härtung, Pflicht-SBOM, Plattform-Fixierung (Fork-lokal, deckungsgleich mit dem Lean-Pass) und das decision-adoption-Modul (geparkt, bis Nutzungsevidenz vorliegt; die Intent-Achse trägt die leichte Version bereits).

Details: SP59

## v2.2.0 — Pläne haben genau ein Zuhause; Lizenzwechsel auf Apache-2.0 · 2026-08-07

**Warum.** Beobachtung im Referenzprojekt: Topic-getriggerte Dritt-Skills (Superpowers-Brainstorming/-Planning) mit eigenen Datei-Konventionen können die artefakt-präsenz-abhängigen Pflichten lautlos umgehen. Ein Plan, der nie in `.process-work/plans/` landet, löst weder Clarification- noch Review-Präsenz aus.

**Was sich ändert.**
- `journal-state-plans.md` schreibt „Plans have exactly one home" fest: Skills helfen *in* Phasen, das Artefakt hat genau ein Zuhause.
- Das Review-Gate bekommt den **Unhomed-Plan-Detector**. Eine `tier: 2+`-Deklaration außerhalb der sanktionierten Homes (`.process-work/`, `specs/`, `docs/process/`, Harness-Verzeichnisse) ist hart. Archive sind Historie; Tier 0/1 und gefencte Zitate bleiben außen vor.
- **Spec-before-plan** im Speckit-Gate: Ein aktiver Tier-2+-Plan referenziert sein `specs/`-Verzeichnis oder trägt eine begründete `spec-waived:`-Zeile. Die Spec-Kit-Interrogation zu überspringen ist eine dokumentierte Entscheidung, nie ein stilles Verhalten.
- Lizenzwechsel (2026-08-07, nach v2.1.0): von der Prosperity Public License 3.0.0 (nicht-kommerziell) zu **Apache-2.0**. Der Kern ist bewusst offen (Open-Core-Strategie: künftige kommerzielle Zusatzkomponenten bleiben separate Werke).
- Die MIT-Attribution für die zwei von GitHub Spec Kit abgeleiteten Templates ist nachgezogen (`THIRD-PARTY-NOTICES.md`, auch gerendert in Adopter-Repos; Provenienz-Kommentare in den Dateien).

Details: SP58

## v2.1.0 — Reference-Backflow: vier Prozess-Lektionen und zwei ADR-Gate-Fixes · 2026-08-07

**Warum.** Vier Prozess-Lektionen aus dem Live-Betrieb des Referenzprojekts, die dem generischen Kern nach der Adoption nachweislich noch fehlten. Dazu zwei Brownfield-Defekte am Decision-Records-Gate, die die ADR-Korpus-Übernahme im Referenzprojekt aufgedeckt hat.

**Was sich ändert.**
- **Regel 1 geschärft.** Sub-Agent-Summaries sind `[assumption]` bis zur Stichprobe. Das Stop-Wort „source?" heißt Tool-Beweis oder Rückzug.
- **Review-Runden-Cap im Workflow.** Nach zwei erfolglosen Review→Fix-Runden zurück in die Planung. Das ist das Review-Pendant zur Zwei-Versuche-Regel 6.
- **Bookkeeping-Disziplin in `commits.md`.** Journal, Plan und State fahren im Arbeits-Commit, keine `record`-Ketten. SSOT-lose Evidence kommt in den Issue-Kommentar.
- **Anchor-Budget-Check im doc-drift-gate.** Anchor > 200 Zeilen ergibt eine Note, nie einen Fail. Er ist der mechanische Wächter für den „driftet es beim Refactor?"-Diskriminator.
- **Status-Enum erweitert** um `Rejected` (Vorschlag, der nie galt) und `Deprecated` (galt einmal, jetzt abgeraten). Sonst bliebe ein toter Vorschlag ewig `proposed`.
- **Seed-Record umnummeriert** von `adr-0001` auf `adr-0000`, damit ein bestehender Korpus, der bei 0001 beginnt, kollisionsfrei einziehen kann.

Details: SP57

## v2.0.0 — Lean-Standard: Refactoring auf GitHub + Spec Kit + pre-commit + dev-process-Kernel · 2026-08-06

**Was sich ändert.**
- Das große Refactoring (SP56, lean-standard) stellt den Prozess auf den Standard-Stack GitHub + Spec Kit + pre-commit + dev-process-Kernel um, nach unabhängigem Design-Review (Report: `.process-work/reviews/2026-08-06-speckit-hybrid-design-review.md`).
- Abgebaut: GitLab-CI-Adapter, parity, `attention.py`/`who_is_working.py` (die GitHub-UI übernimmt), `story_order` und die Arbeits-Log-Achse der Registry, der eigene Hook-Installer, das artifact-v1-Zertifikatsritual. Die Telemetrie läuft nur noch auf den drei Ziel-KPIs (Konvergenz, Kosten, CFR). Profile und Toggles weichen dem Standard-Setup mit einzigem `regulated`-Schalter. contract-first und contracts-drift sind zu `contracts` verschmolzen.
- Umgebaut: feature-registry ist jetzt das Feature-Inventar (Capability → Akzeptanz → Test, hermetisch). Die Hooks laufen auf dem pre-commit-Framework. github-master ist registry-frei (Snapshot nach Issue-Nummer, DoR-at-rest, Board-Konsistenz). Das Review ist auf eine Attestierung mit opt-in Diff-Digest reduziert (verifiziert statt Ritual).
- Gebaut: das `speckit`-Modul als Standard-Spezifikationsweg — Constitution-Pointer mit Gate-Guard, EARS-/Test-Pflicht-Overrides, Command-Wrapper mit Kernel-Pflichten, clarification-Gate über `specs/`, `publish_and_prune`-Merge-Ritual mit verifiziertem Publish + SC-Accounting und Flow-Forward-Degradation.
- Der Produktrahmen-Wechsel ist im README dokumentiert, das Exit-Szenario (Pin einfrieren) festgehalten.
- Dazu der Token-Lean-Pass (`process_context.py`, Prime-Diät, analyze/converge nur noch Tier 3).
- Dazu der Windows-Pfad-Fix: kein `|` mehr in Template-Pfaden, die OS-Smoke-Matrix ist wieder grün.
- **Breaking**: Modul-Keys und Install-Dialog sind geändert.
- SP55 (spec-deepening) vertieft die Spezifikationsphase mit Anleihen aus GitHub Spec Kit, schema-erhaltend (Analyse: `docs/analysis/2026-08-06-speckit-comparison.md`):
  - `[NEEDS CLARIFICATION: …]`-Marker-Konvention im Brainstorm statt stiller Annahmen.
  - `design-template.md` als Core-Doc-Scaffold (Intent, Constraints, Touchpoints, nummerierte EARS-ACs, Alternativen, offene Fragen, Tier-3-Threat-Frage).
  - Die Review-Checkliste ist um „Specification quality" erweitert (testbare Kriterien, ehrlich aufgelöste Fragen, Was/Wie-Trennung, DoR-R2-Twins).
  - Fünftes **Core-Gate** (`check_clarification.py`): ein unaufgelöster Marker in einem *aktiven Plan* ist hart (der Plan setzt ein genehmigtes Design voraus), im aktiven Design nur eine Note (mid-flight bleibt grün), das Archiv ist Historie. Ein Fenced-Block gilt als Zitat wie beim Review-Gate.

**Update.** Bestehende Adopter migrieren über `copier update` mit explizitem `modules`-Dict (BOOTSTRAP, „Later").

Details: SP55, SP56

## v1.37.0 — Cross-Platform-Härtung: `git` + `uv` als Runtime-Vertrag · 2026-07-10

**Was sich ändert.**
- `git` + `uv` sind der einheitliche Runtime-Vertrag auf Linux, macOS und Windows.
- Der PEP-723-Gate-Runner braucht kein systemweites Python und kein PyYAML.
- Hook-Installation, Hook-Logik und Issue-Body-Erzeugung gibt es als portable Python-Implementierungen bei kompatiblen Shell-Launchern.
- Claude, Copilot und AGENTS.md sind unabhängig kombinierbar.
- Neu: OS-Smoke-Matrix.
- Manifestwerte werden fail-closed validiert.
- Der Release-Tag muss zur Projektversion passen.

Details: SP54

## v1.36.0 — Methodik-Eignungsprüfung: EARS-Musterkatalog und Spike-Pfad · 2026-07-10

**Warum.** Der Prinzipien-Check der Kette Brainstorm→EARS→Plan zeigte zwei Lücken.

**Was sich ändert.**
- Der **EARS-Musterkatalog** steht in der DoR-Doc: alle fünf Formen (ubiquitous/event/state/unwanted/optional), mit Unwanted-behaviour als natürlicher Form der von R2 geforderten Negativ-Fälle.
- Der **Spike-Pfad** in `workflow.md` gilt für ergebnisoffene Arbeit: timeboxed, der Output ist Wissen (Journal/Design/Decision Record), nie Produkt-Code. Ein Folge-Feature läuft durch den normalen Zyklus, der Prototyp wird nicht befördert. Ein Timebox-Stopp ist ein Erfolg.

Details: SP53

## v1.35.1 — Divers-Audit über v1.35.0: vier neue Blickwinkel, Fixes · 2026-07-10

**Was sich ändert.** SP52 ist ein Divers-Audit über v1.35.0 mit vier bewusst neuen Blickwinkeln:
- Pragmatiker/Ökonomie: Verdict „Prozess mit ungewöhnlich wenig Theater", ca. 5,4k Token Lese-Steuer pro Session, Gates 0,2–0,8 s, Over-Engineering-Kandidaten freigesprochen.
- Multi-Harness-Degradation: 9 Render-Kombinationen.
- Lebenszyklus: Upgrades v1.13.0→HEAD konfliktfrei und byte-identisch, 10x-Wachstum unter 0,9 s.
- Technical Writer über die SP48–51-Prosa.

Gefixt:
- Der Copilot-Anker erhält die Route zu workflow/commits.
- BOOTSTRAP-„Later" ohne `--skip` (stale Kernel nach Upgrade reproduziert) und Hooks-Neuinstallations-Hinweis.
- `trace` ohne Bare-Digit-Rauschen (#7 matchte 68/68 Pläne).
- Das Bundle hat einen `--plan`-Filter und einen harten Unknown-Flag-Fehler.
- Soft-Note für nicht archivierte Tier-2+-Pläne.
- doc-drift scannt die Copilot-instructions-Datei.
- `gate_runner` benennt die Hand-Edit-Ursache.
- No-CI-DoR ist erfüllbar (Hooks als Authority).
- Quick-Fragen mit einem Owner in `workflow.md`.
- Retention-Ehrlichkeit.
- R2 besitzt die vier Akzeptanz-Fälle.
- Etwa 15 Writer-Präzisionsfixes.

Report: `.process-work/reviews/2026-07-10-sp52-diverse-audit.md`.

Details: SP52

## v1.35.0 — State-of-the-art-Abgleich: sechs Lücken geschlossen

**Warum.** Die Recherche (DORA, Diátaxis/arc42, Supply-Chain, Diagrams-as-Code, KI-Guardrails) ergab sechs Lücken.

**Was sich ändert.**
- `testing.md` als Core-Doc: Suite-Form als Pyramiden-Heuristik, Property-based, Regression-Pins, Mutation-Testing auf kritischer Logik, ehrliche Coverage-Decke (Trend statt Schwellen-Gate). Über Regel 5 und die Review-Checkliste verdrahtet.
- `releases.md` als Core-Doc: SemVer, kuratiertes Changelog, Tag-Ritual mit Versions-Dreiklang-Invariante. Über `commits.md` verdrahtet.
- Threat-Frage für Tier 3 in Brainstorm und Review-Checkliste („Was könnte ein Angreifer mit dieser Änderung?" — Assets/Inputs/Trust-Boundaries).
- Diagrams-as-Code-Konvention (Mermaid im Markdown, diffbar im PR; das Gate parst weiterhin keine Diagramme) im arch-docs-Moduldoc und im Overview-Scaffold.
- Plattform-Hygiene im Onboarding-DoR (Secret Scanning + Push Protection, Dependabot/Renovate), ehrlich als Netz-Dienste gerahmt, kein hermetisches Gate.
- Branch-Lebensdauer „Tage, nicht Wochen" in `commits.md` (Small-Batch-Befund hinter Trunk-based).

Details: SP51

## v1.34.1 — Tiefenaudit: ein Blocker geschlossen, SP49-Regression gefixt · 2026-07-10

**Was sich ändert.** SP50 ist ein Tiefenaudit über den bereinigten Stand, mit vier unabhängigen Blickwinkeln mit Ausführungsmandat: adversarial, Kohärenz, Fresh-Adopter, Robustheit.
- 1 Blocker geschlossen: Das Fence-Tracking ist längenbewusst (gequotete Waiver in verschachtelten Fences clearten Review-/Issue-Gate).
- SP49-Regression gefixt: Nur echte Issue-Refs zählen als clearende work-ids; die Ref-Grammatik wanderte nach `check_review` (ein Owner).
- OSError-Diagnosen statt Tracebacks.
- security-floor mit Regex-Backtracking-Budget und Zero-in-Scope-Note.
- `gate_runner` mit Gate-Timeout und bytecode-frei.
- Die letzten `adr_exists`-/`_unfenced`-Kopien sind konsolidiert.
- `gh_board`-Argument-Hygiene.
- BOOTSTRAP-Update-Rezept für HEAD-Installs.
- `start-here`-Reihenfolge und `git init -b main`.
- Commit-Traceability-Konvention.

**Wirkung.** Adopter-Verdict: Ein Solo-Dev erreicht einen grünen Gate-Lauf und den ersten reviewten Change ohne Hilfe.

Report: `.process-work/reviews/2026-07-10-sp50-deep-audit.md`.

Details: SP50

## v1.34.0 — KISS-Cleanup: ein Owner je Verhalten

**Was sich ändert.** SP49 räumt auf Basis von drei parallelen Tiefen-Sweeps (Dead Code, Duplikate, Doku-vs-Code) auf.

Ein Owner je Verhalten:
- `check_review` besitzt die Plan-Feld-Grammatik und `_unfenced` (`check_issues`/`trace` importieren). Die Issue-Regex ist vereinheitlicht, Cross-Repo-Refs clearen jetzt auch das Review-Gate.
- `check_decisions` besitzt `adr_exists` (3 divergente Kopien ersetzt).
- Das Review-Bundle importiert die Kernel-Block-Extraktion (Zweitblock → ehrlich unavailable statt still der erste).
- `gh_json` hat einen Owner im github-issues-Modul.
- Nicht-importierbare Zwillinge (sbom/security-floor-Git-Helfer, EARS/Epic-Heuristik) sind per Template-Test gepinnt.

Funktional:
- Die sbom-Beispiel-Policy no-opte auf Root-Manifesten (bare+`**/`-Paare).
- Tote Manifest-Globs ohne Parser entfernt.
- `sbom` fehlte in allen drei Adapter-Modullisten (Test pinnt auf `copier.yml`).
- `gh_board --push`-No-op-Stub entfernt.
- github-master meldet einen leeren Mirror advisory statt still OK.
- Der `trace`-FINDING-Matcher verlangt `key=value`.

Dazu 12 Doku-Kohärenz-Fixes („one tier weaker" gestrichen, DoR/DoD-Abweichungskanäle getrennt, Copilot-Review-Prompt trägt die Grammatik, u. a.).

Details: SP49

## v1.33.0 — Telemetry-Ehrlichkeit: Individualität von Projekten als bindende Decke

**Was sich ändert.** SP48 dokumentiert die Individualität von Projekten als bindende Decke:
- Zahlen gelten nur projektintern gegen die eigene Baseline (Trends, Verhältnisse, Catch/Escape-Ereignisse als robusteste Klasse).
- Kein projektübergreifendes Benchmarking.
- Cockpit-Schwellen sind Startwerte zur Rekalibrierung.
- Goodhart-/Self-Grading-Vorbehalt.
- Moduldoc-Sektion „honest ceiling", Cockpit-Docstring und README tragen das.
- Moduldoc und Cockpit sind per Template-Test gepinnt.

Details: SP48

## v1.32.1 — Arc-Review über den Tiefe-Bogen: vier Defekte im Bundle-Tool geschlossen · 2026-07-10

**Was sich ändert.** Ein Arc-Review über den Tiefe-Bogen mit zwei unabhängigen Reviewern.
- Vier ausführbare Defekte im Bundle-Tool geschlossen: Fence-Korruption bei Markdown-Diffs, Non-UTF-8-Crash, IndexError bei fehlendem Options-Wert, Subdir-Aufruf verlor Root-Quellen.
- Der Grammatik-Claim ist ehrlich auf die REVIEW-Hälfte begrenzt; die FINDING-Tokens sind per Template-Test an `check_issues` gepinnt.
- Die adr-Auflösung sieht rohe Regeln, Deviation zählt nur als echte Überschrift, der dor-Slot hat ein exaktes Key-Set.
- Doku-Kohärenz: bedingter arch-onboarding-Verweis, Hard-Path-Klausel in github-issues.

## v1.32.0 — Tiefe II und III: Architektur-Grenzen als Floor-Regeln, Review-Bundle

**Was sich ändert.**
- SP46 (Tiefe II — Architektur-Grenzen als Floor-Regeln): Es gibt kein 14. Modul, sondern den bestehenden Owner. security-floor kann per `applies_to` gescopte Regeln schon. Neu: optionales `adr`-Feld je Regel (hängende Links hart), Arch-Beispielregel, Moduldoc-Sektion mit ehrlicher Decke (Regex-Floor, kein Architektur-Review), Ratchet-Trigger und arch-onboarding-Querverweis.
- SP47 (Tiefe III — Review-Bundle als portables Reviewer-Interface): `make_review_bundle.py` (Core) baut das eine self-contained Dokument aus Kernel, Checkliste, Produktrahmen, Plänen, Diff und REVIEW-Grammatik, die direkt aus `check_review` importiert wird. Die FINDING-Tokens sind per Template-Test an `check_issues` gepinnt. Dispatch-Rezepte je Harness stehen in verification-independence, `/review` zeigt auf das Tool.

Details: SP46, SP47

## v1.31.0 — Tiefe I: DoR als Gate

**Was sich ändert.** SP45 macht die Definition of Ready zum Gate.
- `gh_sync` leitet die Ready-Fakten aus dem Live-Issue ab (typed/EARS/`## Deviations`-Body-Note als benannter Escape) und legt sie als `dor`-Slot in den Snapshot.
- Das hermetische github-master-Gate failt hart, wenn eine in-progress-Story ein nicht-Ready-Issue ohne Deviation verlinkt. Proposed ist noch nicht gestartet, done ist Sache des Review-Gates.
- Ein alter Snapshot degradiert ehrlich zur Re-sync-Note.

Details: SP45

## v1.30.1 — Merge-Gate-Review über den v1.26–v1.30-Bogen · 2026-07-10

**Was sich ändert.** Merge-Gate-Review über den v1.26–v1.30-Bogen, zwei unabhängige Reviewer.
- Blocker im Branch-Protection-Skript geschlossen: Eine bestehende Regel wird nie mehr überschrieben (GET-404-Ambiguität).
- Das Kernel-Gate erzwingt exakt einen Block und lehnt einen leeren Kanon ab.
- `trace`-Präzision: kein Bare-Number-Grep, leere Query wird verweigert.
- Der Ratchet ist einziger Owner mit allen 13 Modulen.
- README-/Update-Semantik-Kohärenz.

## v1.30.0 — Nachvollziehbarkeit als Werkzeug: `trace.py`

**Was sich ändert.** SP44 liefert `trace.py`: die ganze Geschichte eines Arbeitsstücks in einem Kommando.
- Quellen: Story, Issue (Snapshot offline zuerst, dann `gh`, sonst nur Ref), aktive/archivierte Pläne, Commits, geparste `REVIEW work=`-Attestierungen, Reports samt FINDINGs.
- Read-only, Core.
- Unerreichbare Quellen werden benannt statt still übersprungen.

Details: SP44

## v1.29.0 — Quick Wins „verlässlich + lesbar": `setup_branch_protection.sh`

**Was sich ändert.** SP43:
- `setup_branch_protection.sh` ist der eine Schritt, der aus „Gate läuft" „Gate blockt" macht, als idempotenter Einzeiler (nicht-destruktiv, ehrliche Fehlermodi für Private-Repo/Free-Plan).
- Die Actions-Job-Id ist von `gates` auf `process-gates` angeglichen, damit der dokumentierte Required-Check-Kontext überhaupt erfüllbar ist.
- Die SP-Historie ist aus dem README in dieses CHANGELOG ausgelagert.

Details: SP43

## v1.28.0 — Profile statt 13 Modul-Booleans, Härtungs-Ratchet

**Was sich ändert.** SP42 (Meta-Review „Reichweite vor Tiefe" für Solo-Devs/kleine Teams):
- **Profile** statt 13 Modul-Booleans: Eine `profile`-Frage (minimal/solo/team/custom) leitet den Modul-Default ab; explizites `modules` überschreibt weiter.
- Der **Härtungs-Ratchet** in start-here: Ein Modul wird eingeschaltet, wenn sein Trigger eintritt — erste Persistenz → security_floor, zweite Surface → parity usw. Lockern ist eine dokumentierte Prozessentscheidung.

Details: SP42

## v1.27.0 — Kernel überlebt Compaction

**Was sich ändert.** SP41:
- Eine selbst-heilende Direktive *im* Kernel-Block: Bei Resume/Compaction werden Kernel und Regeln neu gelesen. Sie ist byte-identisch in allen vier Kopien und damit vom Kernel-Gate unentfernbar.
- Phasen-Re-Hydration in `/execute`, `/review`, `/prime`.
- Ehrliche Grenze und Pro-Harness-Realität in start-here dokumentiert — ein Gate sieht den Live-Kontext nicht.

Details: SP41

## v1.26.0 — Kernel-Integrität als viertes Core-Gate: `check_kernel.py`

**Warum.** Ein abgeleiteter Prozess machte die Lücke „Regeln vergessen, weil ungegatet" sichtbar.

**Was sich ändert.** Der immer-geladene Regel-Block muss in jedem vorhandenen Anker byte-identisch zu `kernel.md` sein.

**Wirkung.** Eine still gelöschte oder geänderte Regel blockt den Merge.

Details: SP40

## v1.25.0 — 4-Perspektiven-Funktionsaudit: sbom-Gate gehärtet

**Was sich ändert.** SP39 (4-Perspektiven-Funktionsaudit):
- sbom-Gate gehärtet: SPDX-`OR`/`AND`-Auswertung, nur die Root-Komponente ist exempt, Multi-License-Konjunktion, exakte Coverage-Namen, kein doc-drift-Rotlauf beim frischen Render.
- `attention` zählt nur existierende Tests.
- DoR/DoD- und Tier-Routen-Kohärenz.
- `ARCHITECTURE-OVERVIEW.md` ist `.jinja`.
- BOOTSTRAP-`github_master`-Key.
- Interne Sprint-Refs aus Adopter-Code entfernt.

Details: SP39

## v1.24.0 — Bindende Definition of Ready & Done

**Was sich ändert.** SP38:
- Die bindende **Definition of Ready & Done** als Core-Doc `definition-of-ready-and-done.md`: pro Arbeitseinheit, Enforcement an bestehende Mechanismen delegiert, lebende Checklisten.
- Die Namens-Kollision mit der Projekt-Onboarding-Reife in `start-here.md` ist aufgelöst.
- In Brainstorm/Review, Regel 7 und Review-Checkliste eingehängt.
- Konsolidierung von Backport-Patch 0013.

Details: SP38

## v1.23.0 — Backport-Batch 2: Koordinations-Dashboards

**Was sich ändert.** SP37 (Backport-Batch 2):
- Read-only Koordinations-Dashboards unter `github-issues`: `who_is_working.py` (Nebenläufigkeits-Preflight) und `attention.py` (wo ein Mensch hinschauen sollte, inkl. Issue-Hygiene).
- Parallel-agents-Workflow-Abschnitt.
- Die label-mutierenden Lifecycle-Tools und die `status:hold`-/`awaiting-ack`-Overlays sind bewusst ausgelassen.

Details: SP37, #22

## v1.22.0 — Backport-Batch 1: pre-push prüft gepushte Commits, `sbom`-Modul

**Was sich ändert.** SP36 (Backport-Batch 1 aus dem parallelen Prozess-Zweig):
- pre-push prüft die **gepushten Commits** statt des Working Tree (Wegwerf-Worktree).
- Neues opt-in **`sbom`**-Modul mit CycloneDX-Lizenz-Attestierung.
- feature-registry-Advisory für unter-granulare Akzeptanz.

Details: SP36

## v0.1.0 – v1.21.0 — Sub-projects SP1 to SP35 · 2026-07-01 – 2026-07-07

**Was sich ändert.** SP1 bis SP35 sind bis `v1.21.0` ausgeliefert:
- SP1 (Foundation).
- SP2 (Architektur-Onboarding).
- SP3 (feature-registry, github-issues, contracts-drift).
- SP4 (git-hooks, contract-first, parity, security-floor).
- Capstone (command-adapters, `v1.0.0`): das volle Command-Set des Referenzprojekts, harness-nativ.
- SP7 (ci-adapters): GitLab CI und Install-Fallbacks.
- SP8 (english-canon): English-Canon und ehrliche Ökonomie.
- SP9 (audit-fixes): False-Greens geschlossen, Failure-Modes sprechen.
- SP10 (telemetry): GRADE-Trace und KPI-Cockpit, Effizienz messbar.
- SP11: Re-Audit und Public-Readiness.
- SP12 (verification-independence): Verifikation unabhängig, tier-gestaffelt.
- SP13 (anchor-guidance).
- SP14 (junior-legibility): Review-Checkliste, Tier-Erkennung.
- SP15 (arch-docs): arc42/C4-lite Architektur-Doku-Modul.
- SP16 (review-breadth): Performance-/Observability-Dimensionen.
- SP17 (parallel-friction): Journal-Sharding, Parallel-efforts-Doku.
- SP18 (decision-records): getyptes Decision Record und Core-Integritäts-Gate.
- SP19 (review-enforcement): Review-Unabhängigkeit als gegatete Attestierung.
- SP20 (issue-centricity): Issue-before-code für Tier 3+, geschärfte Claim-Disziplin.
- SP21 (dependency-sequencing): `blocked_by`, Zyklus-Gate und ready-order-Tool.
- SP22 (github-master): Issues als SSOT über hermetischen Snapshot-Gate und Sync.
- SP23 (sub-issues): `parent`-Dekomposition, Zyklus-/Drift-Gate, Hierarchie-View.
- SP24 (project-board): hermetischer Spalten-Konsistenz-Gate und Board-Automation.
- SP25 (github-master honesty-pass): Freshness-Disclosure und ehrliche Doc-Fixes.
- SP26: Rule-5-Konsolidierung — increment-vs-rewrite-Entscheidung und Gate-Refactor.
- SP27 (story-lifecycle-closure): done braucht hart ein Issue, DoR/DoD-View, Discovered-work-Inbox.
- SP28 (audit-hardening): sechs Persona-Audits über zwei Modelle — zwei Live-Bugs gefixt, Konsens-Findings ausgeräumt, verifizierte Zweige regressionsgesichert.
- SP29 (tier-model): Die Skala ist von 0–4 auf zero-based **0–3** kollabiert. Das unter PR/Merge-Pflicht faktisch fiktive Tier 0 „direct commit" ist in Tier 1 gefaltet; jede verbleibende Grenze trägt Gewicht; Gate-Schwellen und Anchor/Doku sind remapped.
- SP30 (decision-flow-wiring): Decision Records sind in die Phasen eingehängt — Brainstorm liest sie als Constraints, Plan nennt seinen Decision-Kontext, Execute stoppt bei entdeckter Grundsatzentscheidung, die Review-Checkliste fragt nach fehlendem, widersprochenem oder still-obsoletem Record.
- SP31 (product-frame): `PRODUCT.md` als **Core**-Artefakt — Produktrahmen mit Goals/Non-Goals/Constraints, im Init-Dialog erstellt, von allen Phasen als Richtungs-Constraint gelesen, immer aktives Gate: fehlend hart, not-onboarded ehrliche Note, Platzhalter-nach-Onboarding und tote Refs hart.
- SP32 (review-visibility): Audits/Reviews samt Prompt, Verdikt und Findings als Report-Artefakt und GitHub-Issue — `FINDING`-Grammatik, `publish_review.sh` mit Kampagnen-Bündelung unter Parent-Issue, hermetische Bindung (unpubliziert ohne Waiver hart, Follow-up-Finding ohne Issue hart, gesplittete Kampagne hart). Entdeckte Arbeit in korrekter Form: `finding`-/`bug`-Templates mit EARS-AKs und Origin-Sektion, Rückverlinkung und Kommentar am Ausgangsitem als Konvention.
- SP33 (gate-hardening aus 4-Session-Audit): 8 reproduzierte Gate-Defekte geschlossen — Tier-Range-Validierung, Report-Header-Split auf jeder Ebene, geteilte Fence-/Bullet-Disziplin für REVIEW/GRADE, Decisions-Sektionsparser, github-master fail-clean, Kampagnen-Ref-Normalisierung, Symbol-Wortgrenze, code_roots-Skalar. Dazu der Patch `v1.20.1` aus dem SP33-Review: Unicode-Ziffer-Crash im Tier-Check, Header-Split auf jeden Überschriften-Stil, ehrliche Symbol-Grenze.
- SP34 (flow-closure): Plan-Archivierung als benannter Merge-Schritt, Baseline-Commit-Bypass, tracker-lose Waiver für done-Story und Follow-up-Finding, neutrale `kernel.md`, Reviewer-Grammatik im `/review`, geschärfte Tier-1/2-Grenze und Tier-0-1 als Self-Check-Band.
- SP35 (economics/discoverability): Der Anchor listet aktive Modul-Docs, `/quick` trägt eigene Schritte, `/prime` liest inbox, Which-artifact-when-Router, Multi-Agent-SSOT-Ehrlichkeit, Mid-Size-Trap benannt.

Details: SP1–SP35
