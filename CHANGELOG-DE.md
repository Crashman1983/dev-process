# Changelog — dev-process

Was sich je Release geändert hat, warum und wozu es führt — neueste Version oben.
Jeder Eintrag hat dieselben Teile: **Warum** (das beobachtete Problem), **Was sich
ändert** (aus Sicht eines Projekts, das die Vorlage nutzt), **Wirkung**, **Update**
(Schritte für bestehende Projekte) und **Details** (der Plan mit den technischen
Einzelheiten, die Issues); ein kleines Fix-Release kann die Wirkung weglassen, und
ein Eintrag ohne Plan oder Issue hat keine Details-Zeile. In wenigen Sätzen je Version: [NEWS-DE.md](NEWS-DE.md).
English version: [CHANGELOG.md](CHANGELOG.md). Die Releases vor v2.90.0:
[docs/changelog-archive-DE.md](docs/changelog-archive-DE.md).

## v2.142.0 — Laufkennung: jeder Lauf hat seine eigene Kennung, jede Änderung am Slot eines Branches prüft sie · 2026-12-21

**Warum.** Beide für dieses Release geplanten verschobenen Punkte (Paketbindung, Remote-Reparaturprüfung) wurden an der Plan-Grenze gestrichen. Ihre Plan-Reviews fanden immer wieder dieselben zwei Fehlerklassen, die auch 36 % der Dispatcher-Blocker seit dem Release „Beweisen oder entfernen“ ausmachen: ein Lauf, der an seiner Startsekunde statt an einer Kennung erkannt wird, und eine Prüfung des Slot-Eintrags eines Branches, die ein zweiter Schreiber vor der Handlung zunichtemachen kann. Vier Wettläufe dieser Klassen wurden auf dem vorigen Release mit Standardeinstellungen rot nachgestellt: Die Kette stoppte einen Nachfolgelauf, nachdem sie seinen Vorgänger beurteilt hatte; ein `stop` des Owners löschte einen Eintrag, der in seinem Zeitfenster veröffentlicht wurde; ein Start aus der Warteschlange überschrieb einen beendeten, `blocked` gemeldeten Lauf ungeprüft; und ein Lauf rückte auf das `pushed` eines anderen Laufs aus derselben Sekunde vor. Der Owner wählte „Ein Umbau-Release“ und dann „Ja, autonom (Empfohlen)“: eine Kennung je Lauf, jede Slot-Änderung ein Compare-and-Swap darauf, eine feste Sperrreihenfolge, die vier Wettläufe behoben, keine neue Funktion, standardmäßig an, weil es Fehler behebt.

**Was sich ändert.** Immer an, ohne Flag.
- [required] **Eine Laufkennung bei der Zulassung, auf jedem Weg.** Jeder Start erzeugt eine `run_id` (lokal, tmux, beaufsichtigt, remote und der Eintrag bei Provider-Ablehnung), schreibt sie in den Branch-Eintrag und `launch.json` und gibt sie dem Worker als `PROCESS_RUN_ID`. `report.py` stempelt sie auf die Zeilen des eigenen Branches; vom Dispatcher geschriebene Zeilen tragen die Kennung des Eintrags.
- [required] **Die eigene Meldung eines Laufs.** Eine Zeile mit einer anderen `run_id` gehört nie zu diesem Lauf. Eine Zeile ohne Kennung aus der Startsekunde eines Laufs wird einem Eintrag mit `run_id` nicht zugerechnet, außer einer `blocked`- oder `failed`-Zeile, die wie bisher hält. Einträge und Zeilen ohne Kennung (vor dem Update geschrieben) werden wie bisher ausgewählt.
- [required] **Die Branch-Sperre ist die einzige Tür zum Slot.** Jedes Schreiben und Entfernen eines Branch-Eintrags ist ein Compare-and-Swap auf den Lauf unter der Branch-Sperre, in einer Reihenfolge: Kette → Queue → START → Branch → Lease → Holds. Auch ein einfacher Vordergrund-Start veröffentlicht jetzt unter der Branch-Sperre. Ein Start veröffentlicht nur über dem Eintrag und dessen eigener Meldung wie zugelassen oder in einen leeren Slot; sonst lehnt er mit rc 3 ab („not starting — the branch slot of <b> changed since admission“).
- [required] **Stopps treffen den Lauf, den sie beurteilt haben.** Der Ketten-Stopp, die Übergabe und das Requeue nach Veto stoppen nur den beurteilten Lauf; ein Nachfolger läuft weiter („holds another run than the one judged — not stopped“, rc 3). Ein `dispatch.py stop` des Owners verhält sich wie bisher.
- [recommended] **Ein Start aus der Warteschlange überschreibt keinen Lauf, der dem Steward gehört.** Eine Zeile in der Warteschlange, deren Branch einen beendeten Lauf mit eigener `blocked`- oder `failed`-Meldung hält, wartet unter `launch-refused` bis `dispatch.py stop <branch>`; nichts startet. Eine Wiederaufnahme nach Owner-Antwort ist an den Eintrag gebunden, den sie geprüft hat.
- [optional] **Zeilen in den Zuständen, die die Warteschlange schützt** (`blocked`, `failed`), werden unter der Slot-Sperre des Branches angehängt; eine späte Steward-Sperre wird also gesehen oder landet nach der Veröffentlichung des neuen Laufs.
- [optional] **Aufräumen entfernt nur, was es gesehen hat.** `forget_branch` entfernt jeden gelisteten Eintrag unter seiner Branch-Sperre, nachdem es dort erneut geprüft hat, ob er noch lebt; ein geänderter, lebender oder unklarer Eintrag bleibt und wird auf stderr genannt.
- [optional] Registry: `check.dispatch.run_identity` (`blocking`).

**Wirkung.** Die vier Wettläufe sind geschlossen; ein ersetzter Lauf wird nicht mehr gestoppt, gelöscht, überschrieben oder auf die Meldung eines anderen Laufs vorgerückt.

**Owner-Entscheidungen.** „v2.142 mit verschobenen Punkten“; „Ja, autonom (Empfohlen)“ (Paketbindung und Remote-Prüfung, beide an der Plan-Grenze gestrichen); „Ein Umbau-Release“; „Ja, autonom (Empfohlen)“ (dieser Umbau, standardmäßig an).

**Bekannte Grenzen — Abweichungen von der Roadmap.** Das Release ersetzt die geplanten verschobenen Punkte: Paketbindung (#284) und Remote-Reparaturprüfung wurden in Plan-Review-Runde 2 gestrichen und werden erneut verschoben; beide sollen auf der Laufkennung aufbauen. In Code-Review-Runde 2 gestrichen: die Aufräum-Teile (Bindung des Abräumens mit Belegt-Sperre, ein Waisen-Durchlauf, Entfernen durch tidy, train/finish behalten Ref und Arbeitsordner eines belegten Eintrags). Die Runden 1 und 2 fanden dort elf Blocker, und keiner der vier Wettläufe hängt an ihnen; Abräumen, tidy, train und finish verhalten sich wie bisher, abgesehen von der Prüfung in `forget_branch` oben. Nicht abgedeckt: Wettläufe über Rechner hinweg (eine Zeile, die nach der Prüfung von einem anderen Rechner geholt wird) und ein Stopp während des Interpreter-Starts des Supervisors (fällt sicher aus: Ergebnis unbekannt, Eintrag bleibt).

**Reste.** Die gestrichenen Aufräum-Wettläufe gab es schon vor diesem Release: Ein veralteter Aufräum-Aufrufer kann einen Nachfolger entfernen, der zwischen seinen Schritten endete, und ein abgelehntes Entfernen des Arbeitsordners kann einen Eintrag zurücklassen. Ein von Hand ausgeführtes `report.py` ohne `PROCESS_RUN_ID` in der allerersten Sekunde eines Laufs wird ihm nicht zugerechnet. Ein Stopp auf einem Branch wartet auf den Start-Spawn desselben Branches (bei einer Remote-Übergabe bis zu deren 300-s-Grenze). `forget_branch` wartet auf die Branch-Sperre, statt sie zu überspringen. Ein Branch namens `issues` teilt seine Eintragsdatei weiter mit der Aufgabenliste, wie bisher.

**Unterschiede bei ausgeschalteten Flags.** Das sind die Unterschiede: Einträge und Meldungszeilen tragen `run_id`; Worker sehen `PROCESS_RUN_ID` (eine synchrone Remote-Übergabe sieht zusätzlich `PROCESS_SLOT_LOCK_HELD`); eine von Hand eingereihte Zeile über einem beendeten `blocked`/`failed`-Lauf wartet; der Ketten-Stopp eines ersetzten Laufs lehnt mit rc 3 ab.

**Update.** `template_update.py` wie gewohnt. Läufe, die beim Update laufen, behalten ihre Einträge ohne Kennung und werden bis zu ihrem Ende wie bisher beurteilt; der erste Start nach dem Update erzeugt Kennungen. Ein reines Update: kein Projektschritt über `template_update.py` hinaus.

**Details.** Plan [docs/analysis/2026-12-21-run-identity.md](docs/analysis/2026-12-21-run-identity.md); die gestrichenen Stränge in `2026-12-21-v142-rolled.md`, `2026-12-21-v142-packet.md` und `2026-12-21-v142-remote.md`.

## v2.141.0 — Entscheiden nach Regel: fünf stille Messungen fallen weg, das Rote-Test-Feld bleibt Pflichtfeld · 2026-12-20

**Warum.** Das elfte Roadmap-Release war als „Entscheidungen auf Daten“ geplant, nach 14-Tage-Fenstern mit scharfen Flags. Der Owner sagte „Habe keine Daten“ (kein Projekt hat diese Fenster laufen lassen) und wählte „Ohne Daten entscheiden (Empfohlen)“: jetzt nach einer schriftlichen Regel entscheiden; was nicht bewiesen ist, bleibt aus und opt-in.

**Was sich ändert.**
- [recommended] **Fünf stille Messungen entfernt** (Owner: „Fünf entfernen (Empfohlen)“). `process_kpis.py shadow` berechnet nicht mehr:
  - Code-Runden nach Größenstufe;
  - die Zeit von der Plan-Freigabe bis main;
  - angenommene Funde, die später erneut kommen;
  - Blocker nach Art × Herkunft;
  - Plan-Aufgaben, die ihren Test nennen.
  Keine davon gehörte zu einer offenen Entscheidung. Die vier mit offener Frage bleiben: `blocker_red_test`, `cap2_would_stop`, `changed_only_would_drop` und `i2_matched_repair`. `tier_below_floor` erscheint weiter, wenn der Tier-Boden scharf ist. Die passenden Einträge in `mechanisms.json` sind mit entfernt.
- [optional] **Die Entscheidung zum roten Test ist festgehalten** (Owner: „Pflichtfeld bleibt (Empfohlen)“). Ein BLOCKER-Fund nennt weiter einen roten Test oder begründet in einem Satz, warum es keinen gibt; er zählt in beiden Fällen. Eine harte Regel gibt es nicht. `mechanisms.py --decisions` zeigt „Decided: required field (test or reason), no hard rule“.
- [optional] **Die Regel für alles andere** (Dachplan, Regeltabelle):
  - Blockierende und verpflichtende Mechanismen bleiben, wie sie sind.
  - Flags, die aus oder opt-in sind, bleiben aus.
  - Einstellungen behalten ihre Standardwerte.
  - Gates und Checks im Schattenbetrieb beobachten weiter.
  - Nichts wird standardmäßig scharf geschaltet, kein Schutz wird abgeschwächt.

**Wirkung.** Weniger Code und ein kürzerer `shadow`-Bericht. Kein Gate, kein Check, kein Hold und kein Exit-Code ändert sich.

**Owner-Entscheidungen.** „Habe keine Daten“; „Ohne Daten entscheiden (Empfohlen)“; „Fünf entfernen (Empfohlen)“; „Pflichtfeld bleibt (Empfohlen)“; „Dann los“.

**Bekannte Grenzen — Abweichungen von der Roadmap.**
- Die Entscheidungen fielen ohne die 14-Tage-Fenster. Die Aktivierungsregel ist nur für dieses Release ausgesetzt.
- Gates nach Inhalt (#369) wurden erneut geplant, diesmal als Beschriftung im Gate selbst, und an der Plan-Grenze gestrichen. Runde 2 fand vier neue Wege zu falschen Beschriftungen, in einem Entwurf, der keine Zeit gespart hätte. #369 bleibt offen und braucht einen Entwurf im Runner mit der gemeinsamen Stack-Karte.
- Ohne neuen Plan erneut verschoben:
  - der Exit-Code-Bericht für Codex (Läufe mit Supervisor halten ihren Ausgang schon fest; Läufe ohne bräuchten eine Hülle um den Worker);
  - die Bindung der Belege an die Umgebung;
  - das `via=`-Token;
  - die D8-Gruppierung nach Work-ID;
  - die Remote-Pin-Prüfung;
  - das Packet Binding.

**Reste.** Ein Skript, das einen der fünf entfernten Schlüssel aus `shadow --json` gelesen hat, bekommt dafür keinen Wert mehr.

**Unterschiede bei ausgeschalteten Flags.** `shadow --json` gibt vier Schlüssel statt neun aus (plus `tier_below_floor`, wenn der Tier-Boden scharf ist). Die Klasse-3-Zeile von `--decisions` lautet „no hard rule“.

**Update.** `template_update.py` wie üblich. Ein reines Update: kein Projektschritt über `template_update.py` hinaus.

**Geänderte Abschnitte.**
- `docs/process/autopilot.md` (# Autopilot — the controller's opt-in mechanisms)

**Details.** Dachplan [docs/analysis/2026-12-20-v141-decide-by-rule.md](docs/analysis/2026-12-20-v141-decide-by-rule.md) mit den Stream-Plänen `2026-12-20-v141-rule.md` und `2026-12-20-v141-gates.md` (gestrichen).

## v2.140.0 — Kette schließen: Kaltstart startet selbst, Plan-Block plant die eigene Reparatur, Codex setzt seine Sitzung fort · 2026-12-20

**Warum.** Das zehnte Roadmap-Release. Die automatische Pipeline hielt noch an drei Stellen für einen Menschen an, die frühere Releases verschoben hatten:
- bei einem fälligen Kaltstart, auf den niemand antwortet;
- bei einem Plan-Review, der in Runde 1 blockiert;
- bei einem Codex-Execute, der frisch startet, statt die Sitzung des Plan-Autors fortzusetzen.

Nach dem Stand der automatischen Pipeline sagte der Owner: „Dann mach autonom weiter“. Der Lead hat das so gelesen: Diese Lücken werden in diesem Release autonom geschlossen. Flags in einem Projekt scharf zu schalten, bleibt Sache des Owners.

**Was sich ändert.** Alles, was eine Entscheidung ändert, ist opt-in, mit einem Flag pro Mechanismus (siehe Update). Sind alle Flags aus, sind die Entscheidungen gleich wie im Vorrelease.
- [optional] **Automatischer Kaltstart** (`autopilot.cold_start_launch`, braucht `autopilot.cold_start` und `autopilot.lease`; Veto-Frist `autopilot.cold_start_window_minutes`, 5 bis 1440 Minuten, Standard 60; #567).
  - Ist das Flag scharf, startet ein angezeigter `cold-start-due`-Hold, auf den niemand antwortet, nach Ablauf seiner Veto-Frist den eigenen Befehl.
  - Das Board zeigt den Startzeitpunkt, den genauen Befehl und `dispatch.py cold-start veto <key>`. Ein Veto bleibt ein Stopp.
  - Vor dem Start übernimmt der Durchlauf die Controller-Sperre (Lease). Unmittelbar vor dem Start prüft er noch einmal die ganze Policy, den Record, den Report, die Frage, ein Veto des Owners und den Auftrag.
  - Jede Frage wird höchstens einmal gestartet. Ein unklarer Ausgang bleibt als `cold-start-unproven` sichtbar und wird nie wiederholt.
  - Fragen an den Owner werden nie gestartet.
- [optional] **Reparatur nach Plan-Block** (`autopilot.repair_plan`, braucht `autopilot.repair`).
  - Ist das Flag scharf und belegt der eigene Beleg eines überwachten Plan-Reviews einen Block in Runde 1, wird genau eine `plan`-Nachbesserung eingeplant. Sie ist an den Attest-Commit des Reviews gebunden und zählt gegen `autopilot.repair_max_attempts`.
  - Die Nachbesserung muss zu einem bestandenen Review desselben Plans zurückkehren, sonst hält sie mit `plan-fix-unreviewed` an.
  - Stellt die Nachbesserung eine Owner-Frage, hält sie mit `plan-fix-owner` an.
  - Hat der Teilplan seine Rundengrenze erreicht, hält sie mit `round-cap` an.
- [optional] **Codex setzt fort** (`autopilot.continue_codex`, braucht `autopilot.continue`; #558).
  - Ist das Flag scharf, erfasst der Aufseher eines lokalen, nicht genehmigten Codex-Plans dessen Sitzung. Der Execute läuft dann als `codex exec resume <thread>` mit demselben Modell.
  - Nennt das erste Ereignis eines fortgesetzten Workers eine andere Sitzung, wird der Worker beendet.
  - Jede Meldung eines fortgesetzten Laufs ohne Nachweis der Sitzung hält mit `resume-unproven` an.
  - In diesen Fällen startet Codex frisch und zeigt den Grund an: ein anderes Modell, eine Genehmigung für den Execute, ein fehlender Rollout oder ein relatives `CODEX_HOME`.
- [optional] **Messzeile für die eingegrenzte Suche** (`process_kpis.py train-phases`, #378).
  - Eine Zeile, die nichts verändert, listet die Runden auf, in denen eine eingegrenzte Fehlersuche im Train möglich wäre.
  - Die Obergrenze für die Ersparnis ist die Laufzeit der Suchläufe. Die Laufzeit der Basisprüfung steht getrennt als Kosten, die immer anfallen.
  - Der Train speichert noch nicht, ob die Wiederholung einzelner Tests den Fehler bestätigt hat. Deshalb erscheint jede Runde als ungeprüfter Kandidat.

**Wirkung.** Mit scharfen Flags warten ein fälliger Kaltstart, ein Plan-Block in Runde 1 und ein Codex-Execute nicht mehr auf einen Menschen. Ein Veto und ein Stopp gewinnen weiter überall.

**Owner-Entscheidungen.**
- „Dann mach autonom weiter“: Der Lead hat dieses Release von Anfang bis Ende geführt.
- Die Reihenfolge der Releases bleibt „A → B → C (Empfohlen)“.
- Die Entscheidungen auf Daten rücken ein Release nach hinten, weil sie ohnehin die 14-Tage-Fenster brauchen. Das ist eine Roadmap-Abweichung.

**Bekannte Grenzen und Roadmap-Abweichungen.**

An der Plan-Grenze gestrichen und auf ein späteres Release verschoben:
- **Die eingegrenzte Fehlersuche im Train** (#378): Bei rotem main darf nie eine Änderung als schuldig gelten, deshalb bleibt die volle Basisprüfung Pflicht. Die eingegrenzten Suchläufe sind wegen des Risikos mit den Projektnotizen gestrichen. Von der Ersparnis blieb nichts übrig.
- **Beide Konflikt-Reparaturen:** Der Weg über den scharf geschalteten Train liegt im Code des Trains, und die Reparatur nach dem Push konnte einen Stopp des Stewards übergehen. `autopilot.repair_conflict` bleibt ein bekannter Schlüssel, der nichts ändert.

Im Code-Review gestrichen:
- **Die Verknüpfung der Codex-Auswertung mit den Belegen:** Codex-Läufe erscheinen als „fehlt“ (`missing`) und zählen nie als fortgesetzt.

Eingeengt:
- Mit dem ausgelieferten Codex-Modell-Setup setzt Codex nur bei Tier 2 fort, zusammen mit `autopilot.carry` und `autopilot.tier2_review`. Bei Tier 3 startet er frisch, außer man gibt beim Planen `--model` an oder das Projekt nutzt für Planung und Umsetzung dasselbe Modell.
- Der automatische Kaltstart startet nie einen Remote-Record und nie in einem gelöschten Worktree.

**Restpunkte.**
- Eine Antwort von Hand kann noch in den Millisekunden zwischen der letzten Prüfung und dem Start eintreffen. Ein Veto nach dem Start hält den gestarteten Lauf nicht mehr auf.
- Besteht der Grund für einen abgelehnten Kaltstart fort, wiederholt sich der Ablauf in jeder Frist: fällig, abgelehnt, neu fällig.
- Ein Codex-Worker mit falscher Sitzung kann noch schreiben oder pushen, bevor sein erstes Ereignis geprüft ist. Daraus geht nichts weiter, und seine Spuren bleiben für den Steward.
- Wird ein Plan zwischen bestandenem Review und dem Start des Executes geändert, verhält sich das System so wie bisher bei jedem Plan.
- Einige Kaltstart-Tests halten Threads etwa eine halbe Sekunde an.

**Unterschiede bei Flags aus.**
- `autopilot.cold_start_launch`, `autopilot.cold_start_window_minutes`, `autopilot.repair_plan` und `autopilot.continue_codex` sind neue bekannte Schlüssel. Solange sie nicht gesetzt sind, ändern sie nichts.
- `dispatch.py cold-start veto` gibt es jetzt. Ist das Flag aus, endet der Befehl mit Exit-Code 2.
- `train-phases` gibt eine neue Zeile aus, wenn es eine Kandidatenrunde gibt.

**Update.** `template_update.py` wie gewohnt. Pro Projekt wird jeweils ein Flag scharf geschaltet, jedes für ein 14-Tage-Fenster:
- `autopilot.cold_start_launch` (zusammen mit `autopilot.cold_start` und `autopilot.lease`);
- `autopilot.repair_plan` (zusammen mit `autopilot.repair`);
- `autopilot.continue_codex` (zusammen mit `autopilot.continue`; für den ausgelieferten Weg auch `autopilot.carry`).

Rückbau heißt, das Flag wieder zu entfernen. Es ist ein reines Update: Außer `template_update.py` braucht das Projekt keinen weiteren Schritt.

**Geänderte Abschnitte.**
- `docs/process/autopilot.md` (# Autopilot — the controller's opt-in mechanisms)

**Details.** Umbrella-Plan [docs/analysis/2026-12-20-close-the-chain.md](docs/analysis/2026-12-20-close-the-chain.md) mit den Stream-Plänen `2026-12-20-v140-{cold-start,repair,train,continue}.md`; #378, #558, #567.

## v2.139.0 — Gates und Belege: ein Tier-Boden aus den berührten Pfaden, sauberere Merges von main · 2026-12-20

**Warum.** Das neunte Roadmap-Release. Seit dem Release „Belegen oder abbauen“ wurden mehrere Punkte zu Gates und Belegen immer wieder verschoben. Ein Plan konnte einen niedrigeren Tier angeben, als die berührten Pfade verlangen. Der Rebase in `finish` hielt bei Konflikten an, die ein Merge sauber auflöst. Ein sauberer Merge von main kostete ein neues UI-Belegpaar. Und die Quarantäne lehnte die übliche Form `uv run` ab. Der Owner hat die Reihenfolge festgelegt: erst Codex, dann Gates und Belege, dann Entscheidungen auf Daten.

**Was sich ändert.** Alles, was eine Entscheidung ändert, ist opt-in, mit einem Flag pro Mechanismus (siehe Update). Sind alle Flags aus, sind die Entscheidungen gleich wie im Vorrelease.
- [optional] **Tier-Boden** (`review_evidence.tier_floor` in `docs/process/model-policy.local.json`, #275). Ist das Flag auf dem Integrationsbranch scharf, heben Gate-Code und die Pfade aus einer optionalen `docs/process/risk-paths.local.json` den Boden eines Pushs an. Das Review-Gate lehnt einen Merge-Push ab, dessen Plan einen Tier darunter angibt, und nennt jeden Pfad mit seiner Regel. Ein Branch kann den Boden nicht für sich selbst einschalten und seine Regeln nicht selbst ändern. Eine Planzeile `tier-below-floor: <Grund>` macht aus dem Befund einen Hinweis und wird in `process_kpis.py shadow` gezählt. Ein Push, der Boden 2 oder mehr erreicht und keinen Plan trägt, wird abgelehnt. Solange das Flag scharf ist, liest und schreibt ein Push mit bekanntem Ziel keine wiederverwendbaren Grün-Stempel.
- [optional] **Merge-Fallback in `finish`** (`checks.finish_merge` in `docs/process/testing.local.json`, #536). Ist das Flag scharf und hält der Rebase bei Konflikten an, die ein Merge des Integrationsbranches sauber auflöst, bricht `finish` den Rebase ab und mergt stattdessen. main springt nie per Fast-Forward auf den Merge des Branches: `finish` landet einen Commit mit dem alten main-Stand als erstem Elternteil. Gepusht wird genau dieser Commit, und nur, solange origin noch auf dem gelesenen Stand steht; sonst lehnt `finish` ab.
- [optional] **D8 über einen sauberen Merge** (`checks.d8_clean_merge`, #537). Ist das Flag scharf, bleibt ein `ui-check: n/a` bei einem normalen Push gültig, wenn jeder spätere Commit ein konfliktfreier Merge eines Integrations-Commits ist, dessen Baum gleich dem eigenen Merge von git ist, und im Bereich keine Zeile `usability: not usable` steht.
- [optional] **Quarantäne über uv** (`checks.quarantine_uv`, braucht `checks.quarantine`). Ist das Flag scharf, zählt ein Branch-Push-Schritt `uv run [--frozen|--locked] python -m pytest …` für die Quarantäne als direkter pytest-Lauf. Voraussetzung ist, dass die Launcher-Prüfungen vor und nach dem Lauf zeigen: uv startet den eigenen Interpreter der Projektumgebung.

**Wirkung.** Ein Plan kann Gate-Code oder andere riskante Pfade nicht mehr unter dem nötigen Tier ausliefern. Normale Merges von main kosten keinen Rebase-Stopp und kein neues UI-Belegpaar mehr.

**Owner-Entscheidungen.**
- „Autonom weiter (Empfohlen)“: Der Lead hat dieses Release von Anfang bis Ende geführt.
- Die Reihenfolge der Releases bleibt „A → B → C (Empfohlen)“.

**Bekannte Grenzen und Roadmap-Abweichungen.**

Vom Lead an der Plan-Grenze gestrichen und auf ein späteres Release verschoben:
- **Inhaltsbezogene Gates** (#369): Nach dem Einengen blieb nur ein Gate übrig, und es gab weiter Wege, auf denen ein Stopp verloren ging. Im nächsten Versuch prüft jedes Gate seinen Inhalt selbst.
- **Bindung der Belege an die Umgebung:** Das ist zum vierten Mal nicht konvergiert. Im nächsten Versuch wird der Digest im Lauf selbst genommen.
- **Das `via=`-Token:** Es ändert die Identität der Findings und den festgelegten Input der überwachten Reviews.
- **Die D8-Gruppierung nach Work-ID** (#537, zweiter Teil).
- **Die Remote-Pin-Prüfung für eine Review-Reparatur.**

Eingeengt:
- Der Tier-Boden hat keine Cross-Stack-Regel (#275 AC-2). Er fügt weder `/plan` noch einem Review-Bundle eine Zeile hinzu; der Boden erscheint in der eigenen Ausgabe des Gates (#275 AC-4/5).
- Die D8-Regel gilt nur für normale Push-Abschnitte, nie für Train-Abschnitte.
- Der Merge-Fallback deckt nur die Landung über ein Remote ab. Eine lokale Landung ohne Remote bleibt wie im Vorrelease.
- Die uv-Form nimmt nur `python -m pytest` an, nicht den `pytest`-Einstiegspunkt und nicht `--no-sync`.

**Restpunkte.**
- Ein reines Update, das eine ausgelieferte Gate-Datei löscht, kann den Boden noch anheben. Dasselbe gilt für einen Train-Passagier, der eine Gate-Datei auf den Release-Stand zurücksetzt. Das ist eine zu strenge Ablehnung, nie ein falsches Grün.
- Sind beide Merge-Flags scharf, kann der Merge-Push eines Landungs-Commits noch am D8-Stopp hängen.
- Rückroll-Prüfung und Reset in `finish` sind zwei git-Aufrufe.
- Verlegt ein uv-Release die Umgebung oder den Interpreter, fällt der Schritt auf die bisherige Wiederholungsleiter zurück.

**Unterschiede bei Flags aus.**
- Ein Launcher- oder Interpreter-Pfad, der keine reguläre Datei ist (zum Beispiel ein FIFO), wird sofort abgelehnt statt gelesen. Das ist eine Härtung nach dem Prinzip „im Zweifel ablehnen“.
- Der Pre-Push-Hook gibt den alten SHA des Ziels in einer Umgebungsvariablen an die Gates weiter. Nur der scharfe Boden liest sie.
- `review_evidence.tier_floor`, `checks.finish_merge`, `checks.d8_clean_merge` und `checks.quarantine_uv` sind neue bekannte Schlüssel. Solange sie nicht gesetzt sind, ändern sie nichts.

**Update.** `template_update.py` wie gewohnt. Pro Projekt wird jeweils ein Flag scharf geschaltet, jedes für ein 14-Tage-Fenster:
- `review_evidence.tier_floor` (wahlweise mit `docs/process/risk-paths.local.json`);
- `checks.finish_merge`;
- `checks.d8_clean_merge`;
- `checks.quarantine_uv` (zusammen mit `checks.quarantine`).

Rückbau heißt, das Flag wieder zu entfernen. Es ist ein reines Update: Außer `template_update.py` braucht das Projekt keinen weiteren Schritt.

**Geänderte Abschnitte.**
- `docs/process/autopilot.md` (# Autopilot — the controller's opt-in mechanisms)

**Details.** Umbrella-Plan [docs/analysis/2026-12-20-gates-evidence.md](docs/analysis/2026-12-20-gates-evidence.md) mit den Stream-Plänen `2026-12-20-v139-{floor,gates,evidence,merge}.md`; #275, #369, #536, #537.

## v2.138.0 — Codex fertig: die Wahl des Stewards reist mit, Codex gibt in schreibenden Phasen selbst frei · 2026-12-20

**Warum.** Das achte Roadmap-Release. Das Vorrelease hat jede Phase hinter eine Launch-Naht gelegt. Gestrichen wurde dabei, was Codex noch fehlte: Wählte der Steward Harness, Modell und Effort, ging diese Wahl bei der nächsten Übergabe verloren. Und ein überwachter Codex-Worker konnte in einer schreibenden Phase seine Aktionen nicht selbst freigeben. Der Owner hat die Reihenfolge der nächsten Releases festgelegt: zuerst Codex, dann Gates und Belege, dann Entscheidungen auf Daten.

**Was sich ändert.** Alles, was eine Entscheidung ändert, ist opt-in, mit einem Flag pro Mechanismus (siehe Update). Sind alle Flags aus, sind argv und Entscheidungen gleich wie im Vorrelease.
- [optional] **Übertrag** (`autopilot.carry`, braucht `autopilot.repair`, #284). Ist das Flag scharf, reisen `--harness`, `--model` und `--effort` eines Autoren-Starts als ein Feld `carry` mit der Arbeit mit, sofern der Steward sie selbst gewählt hat. Es bekommen ihn: die nächste Phase der Kette, das Plan-Review mit seiner Linse, der Fix nach einem belegten Code-Review-Block, die Owner-Rückgaben und die Ersetzungen beim Drain. Ein Review kopiert den Übertrag, wendet ihn aber nie an. Angewendet wird er nur, wenn das Flag beim Start scharf ist und beide Routen lokal sind. Ein übertragener Start wird als `harness_source: "carry"` erfasst. Nach dem Ausschalten startet daher alles Weitere wie im Vorrelease.
- [optional] **Overrides für Modell und Effort** (`start` / `queue add --model M --effort E`; die Option selbst ist das Opt-in). Sie gelten nur für Autoren-Phasen. Der Befehl muss jeden Wert über genau einen Platzhalter tragen: `{model}` nach `--model`; `{effort}` nach `--effort`, als `--effort={effort}` oder, nur bei Codex, als `-c model_reasoning_effort={effort}`. Ein weiteres Literal darf nicht vorkommen, und der gebaute argv muss genau diesen Wert nennen. Sonst gibt es rc 2, und nichts startet. `start --enqueue` lehnt Overrides ab, auch im Dry-Run.
- [optional] **Codex-Freigabe** (`autopilot.codex_auto_approval`). Ist das Flag scharf, läuft ein überwachter Codex-Worker in einer schreibenden Phase mit `codex exec --approve-for-me`. Das ersetzt `--sandbox workspace-write`. Reviews, der Provider-Probe und ein unüberwachtes `codex`-Wort bekommen es nie. Der Record trägt `approval: "automatic"`.

**Wirkung.** Wählt der Steward für eine Arbeit ein Modell, bleibt diese Wahl über die ganze Kette erhalten. Ein Codex-Execute läuft durch, ohne an Freigabe-Rückfragen anzuhalten.

**Owner-Entscheidungen.**
- Reihenfolge der nächsten Releases: „A → B → C (Empfohlen)“. Jetzt kommt Codex, danach Gates und Belege, nach den 14-Tage-Fenstern die Entscheidungen auf Daten.
- „Autonom weiter“: Der Lead hat dieses Release von Anfang bis Ende geführt.

**Bekannte Grenzen und Roadmap-Abweichungen.**

Vom Lead an der Plan-Grenze gestrichen und auf ein späteres Release verschoben:
- **Codex-Session fortsetzen** (`exec resume`): Es war in beiden Plan-Runden erneut undicht. Im nächsten Versuch übernimmt der Supervisor Erfassen, Fortsetzen, Ergebnis, Stopp und Veto selbst.
- **Exit-Code-Bericht:** Ein Wrapper um den Worker brach die Verträge für Stopp und Veto. Im nächsten Versuch kommt der Exit-Code von dem Prozess, dem der Lauf ohnehin gehört.
- **Paketbindung** (#284 AC-1/2).

Eingeengt:
- Die Klasse wird nicht übertragen.
- In diesen Fällen wird nichts übertragen, und der Start läuft wie im Vorrelease:
  - nach einem Train-Drop;
  - nach einer Veto-Rückgabe ohne verbliebenen Record;
  - in den Veto-Rückgabe-Befehl, den der Steward ausgedruckt bekommt;
  - wenn eine Remote-Execute-Zelle den Start in einen Fix verwandelt;
  - wenn `launcher: "codex"` einen übertragenen Harness ersetzt.
- Ein Codex-Lauf mit Freigabe wird nie fortgesetzt.

Erneut verschoben: das Fortsetzen nach einem Code-Review-Block und das Fortsetzen für Antigravity.

**Restpunkte.**
- Wird ein übertragenes Modell beim Start abgelehnt, bleibt der Eintrag mit dem Hold `launch-refused` in der Queue, bis der Steward handelt.
- Wird eine Stale-Lens-Zusammenführung abgelehnt, bleiben zwei Zeilen für den Steward stehen.
- Ein echter Lauf mit scharfer Freigabe und einem Modell wurde noch nicht durchgespielt. Die argv-Form ist gegen den Parser des installierten CLI geprüft.

**Unterschiede bei Flags aus.**
- `start` nimmt `--model` und `--effort` an, `queue add` ebenso. `--e` bleibt die Abkürzung für `--enqueue`.
- Ein Codex-Befehl, der auf `--approve-for-me` oder auf den Sandbox-Bypass endet, wird abgelehnt, auch bei ausgeschalteten Flags. Das ist eine Härtung nach dem Prinzip „im Zweifel ablehnen“.
- `autopilot.carry` und `autopilot.codex_auto_approval` sind neue bekannte Policy-Schlüssel. Solange sie nicht gesetzt sind, ändern sie nichts.

**Update.** `template_update.py` wie gewohnt. Pro Projekt wird jeweils ein Flag scharf geschaltet, jedes für ein 14-Tage-Fenster:
- `autopilot.carry` (zusammen mit `autopilot.repair`);
- `autopilot.codex_auto_approval`.

Rückbau heißt, das Flag wieder zu entfernen. Es ist ein reines Update: Außer `template_update.py` braucht das Projekt keinen weiteren Schritt.

**Geänderte Abschnitte.**
- `docs/process/autopilot.md` (# Autopilot — the controller's opt-in mechanisms)

**Details.** Umbrella-Plan [docs/analysis/2026-12-20-codex-complete.md](docs/analysis/2026-12-20-codex-complete.md) mit den Stream-Plänen `2026-12-20-v138-{carry,approval,exit,continue}.md`; #284, #558.

## v2.137.0 — Ein Startweg: jede Phase startet über eine Launch-Naht · 2026-12-20

**Warum.** Das siebte Roadmap-Release. Bisher startete jede Phase über einen eigenen Zweig des Dispatchers. Ein Projekt konnte daher nicht wählen, wie eine Phase gestartet wird. Es konnte sich auch nicht darauf verlassen, dass Codex-Läufe Effort, Aktivität und Konfiguration so tragen wie Claude-Läufe. Der Owner hat drei Punkte aus dem Vorrelease hierher verschoben: einen lokalen Runner pro Phase (#382), den Codex-Paketlebenszyklus (#284) und den durchgehenden Worker (#558).

**Was sich ändert.** Alles, was eine Entscheidung ändert, ist opt-in, mit einem Flag pro Mechanismus (siehe Update). Sind alle Flags aus, sind argv und Entscheidungen gleich wie im Vorrelease.
- [recommended] **Eine Launch-Naht** (Kern, kein Flag). Jeder lokale Start läuft über `launch()` mit einer `LaunchSpec`. Die Veto-Nachprüfung vor dem Spawn sitzt jetzt darin. Das ist ein reines Refactoring: argv, Locks, Exit-Codes und Meldungen bleiben unverändert.
- [recommended] **Launcher-Register** (Kern, Sichtbarkeit immer an, #382). `claude`, `codex` und `agy` sind Einträge hinter der Naht. Der Record nennt bei jedem Start den Launcher. `dispatch policy` zeigt den aufgelösten Launcher pro Zelle und nutzt dafür dieselben Funktionen wie `_start`.
- [optional] **Eigene Launcher** (`launchers` in der Dispatch-Policy, `launcher` an einer Zelle oder an `phases.<p>`). Ein `command`-Launcher führt eine Datei aus, die in `HEAD` committet ist. Er bekommt eine JSON-Eingabedatei als Argument und in `PROCESS_LAUNCH_INPUT`, den Prompt nie in argv. Deklarierte `env_keys` kommen aus der Umgebung von dispatch, bei detached- und bei tmux-Läufen. Auf Review-Zellen und Remote-Phasen wird er abgelehnt.
- [optional] **Überwachte Codex-Zelle per Name** (`launcher: "codex"` an einer Zelle). Eine Codex-Zelle außerhalb eines Reviews läuft unter dem Codex-Supervisor und wird als `harness_source: launcher` erfasst. Ein unüberwachtes `codex`-Befehlswort bekommt eine sichtbare Warnung.
- [recommended] **Codex-Aktivität aus jedem Stream** (Kern, immer an, #284 AC-5). `dispatch list`, `dispatch log`, die Tower-Zeile und der Stale-Session-Bericht lesen stdout und stderr eines überwachten Laufs. Zugangsdaten im angezeigten Text werden geschwärzt.
- [optional] **Codex-Effort-Isolation** (`autopilot.codex_isolation`). Ist das Flag scharf, läuft jede überwachte Codex-Phase mit `--ignore-user-config` nach `exec`. Der vom Projekt gewählte Effort landet im argv, eingebaut ist `medium` pro Zelle. Der Provider-Probe bleibt unverändert.
- [optional] **Session des Autors fortsetzen** (`autopilot.continue`, braucht `autopilot.repair`, #558). Nach einem bestandenen, dispatchten Plan-Review setzt das Execute die Claude-Session des Plan-Autors mit `--resume` fort, statt neu zu starten. Ein mit Codex gestartetes Execute startet wie bisher frisch. Nach dem Worktree-Sync wird der freigegebene Plan erneut geprüft, einschließlich `tasks.md` von Spec Kit. Scheitert das Fortsetzen, wird es nie frisch im selben Checkout wiederholt. Die Starts landen in `process-dispatch/continue.jsonl`, als reine Zahlen für einen späteren Vergleich.

**Wirkung.** Ein Projekt kann pro Phase wählen, wie eine Modell-Session startet. Es kann per Konfiguration eigene Launcher ergänzen und sieht, was ein Codex-Lauf gerade tut. Das Fortsetzen ist bereit zum Messen.

**Owner-Entscheidungen.** Umfang wie vorgegeben: #382, #284 und #558 kamen hierher, mit bis zu vier Implementierern. Das Blocker-Feld aus Klasse 3 bleibt Pflichtfeld (siehe Abweichungen). #378 bleibt ungebaut; rote Trains und Suchzeit werden weiter gemessen.

**Bekannte Grenzen und Roadmap-Abweichungen.**

Vom Lead nach der Schnittregel gestrichen und ins nächste Release verschoben:
- der Harness- und Klassen-Übertrag über Übergaben (#284 AC-3), samt seinen Override-Flags für Modell und Effort;
- die Paketbindung (#284 AC-1/2);
- die Codex-Freigabeauswahl (#284 AC-4);
- der Exit-Code-Bericht mit Wrapper-Stopp für detached- und tmux-Läufe;
- das Fortsetzen für Codex (`exec resume`), nach einem Code-Review-Block und für Antigravity.

Eingeengt:
- Das Fortsetzen gilt nur nach einem dispatchten Plan-Review. Ein Tier-2-Plan, den ein attestiertes In-Session-Review freigegeben hat, startet wie bisher ein frisches Execute.
- Der Provider-Probe bekommt kein `--ignore-user-config`.
- Über die harte Regel für das Blocker-Feld aus Klasse 3 ist nicht entschieden. Es gibt noch kein 14-Tage-Datenfenster; die Entscheidung fällt im Release nach dem ersten Fenster.

Erneut verschoben aus dem Vorrelease:
- der Tier-Boden (#275);
- inhaltsbezogene Gates (#369);
- der `finish`-Merge-Fallback (#536);
- #537;
- die Bindung der Belege an die Umgebung;
- das Finding-Token `via=`;
- der automatische Kaltstart;
- die Reparaturzeilen für Plan-Blocks und Konflikte;
- die Remote-Pin-Prüfung für eine Review-Reparatur;
- die direkte `uv run pytest`-Form für die Quarantäne.

**Restpunkte.**
- Das Schwärzen der angezeigten Aktivität ist eine Untergrenze, keine Garantie.
- Die Eingabedatei eines `command`-Launchers bleibt nach einem Veto oder einem gescheiterten Spawn liegen.
- Ein abgelehntes Fortsetzen kann eine Zeile `continued` im Continue-Log hinterlassen.
- Die tmux-Launcher-Tests werden übersprungen, wo tmux fehlt.

**Unterschiede bei Flags aus.** Der Record nennt bei jedem Start den Launcher, und `dispatch policy` druckt den Launcher pro Zelle. Ein überwachter Codex-Lauf zeigt auch die Aktivität auf stderr. Neue bekannte Policy-Schlüssel sind `autopilot.codex_isolation`, `autopilot.continue`, `launcher` und `launchers`; solange sie nicht gesetzt sind, ändern sie nichts.

**Update.** `template_update.py` wie gewohnt. Pro Projekt wird jeweils ein Flag scharf geschaltet, jedes für ein 14-Tage-Fenster:
- `autopilot.codex_isolation`;
- `autopilot.continue` (zusammen mit `autopilot.repair`);
- ein eigener Launcher.

Rückbau heißt, das Flag oder den Schlüssel wieder zu entfernen. Es ist ein reines Update: Außer `template_update.py` braucht das Projekt keinen weiteren Schritt.

**Geänderte Abschnitte.**
- `docs/process/autopilot.md` (# Autopilot — the controller's opt-in mechanisms), `docs/process/tower.md` (# The tower — situation table for parallel work; ## Dispatch and the model policy)

**Details.** Umbrella-Plan [docs/analysis/2026-12-19-one-runner.md](docs/analysis/2026-12-19-one-runner.md) mit den Stream-Plänen `2026-12-19-v137-{seam,launchers,codex,continue}.md`; #382, #284, #558.

## v2.136.0 — Beweisen oder abbauen: jeder Mechanismus zeigt, was er fängt und was er kostet · 2026-12-19

**Warum.** Das sechste Release der Roadmap. Über viele Releases sind Gates, Prüfungen, Flags, Pflichtnachweise und Review-Regeln dazugekommen, und niemand konnte je Mechanismus sagen, was er fängt und was er kostet. Einen ohne Daten zu entfernen, wiederholt die alten Kürzungen, die wieder nachgewachsen sind. Aus dem vorigen Release übernommen waren vier Punkte: die Flake-Quarantäne, die Controller-Lease, der Kaltstart für unbeantwortete Fragen und die Reparaturzeilen. Die zwei Fragen der Klasse 3 an den Owner (ein Blocker nennt einen roten Test; Code-Cap 3 → 2) waren im Schatten gemessen und standen zur Entscheidung an.

**Was sich ändert.** Alles, was eine Entscheidung ändert, ist Opt-in, ein Flag je Mechanismus (Update). Mit allen Flags aus entsprechen die Entscheidungen dem vorigen Release.
- [recommended] **Mechanismen-Bericht** (`scripts/process/mechanisms.py [--json] [--decisions] [--days N]`, Kern, nur lesend; beschrieben in seiner `--help`). Das Register `docs/process/mechanisms.json` nennt jedes Gate, jede Prüfung, jedes Flag, jeden Pflichtnachweis, jede Review-Regel, jede Tier-Ausnahme und jedes Schattenmaß. Der Bericht gibt je Eintrag eine Zeile: n, Fänge, Kosten und Durchschlüpfer im Geltungsbereich, jeweils mit Quelle und Verlässlichkeit, einen Zuordnungsstatus getrennt von den fehlenden Feldern, und für jedes fehlende Feld den Schreiber, der fehlt. Er entscheidet nichts; `--decisions` gibt für den Owner eine Liste nur mit Zahlen aus. Ohne das Telemetrie-Modul lauten die Telemetrie-Felder `missing: telemetry module off`.
- [optional] **Flake-Quarantäne** (`checks.quarantine` in `docs/process/testing.local.json`, #490). `flakes.py quarantine add|drop|list` führt Einträge mit Issue, Besitzer und einer Frist von höchstens 14 Tagen, angelegt aus dem Checkout des Integrationszweigs. Nur beim lokalen Branch-Push darf ein Rot, das ausschließlich aus gültigen Einträgen kommt, nach einem grünen Wiederholungslauf ohne sie durch, und es hinterlässt keinen wiederverwendbaren Beleg. Alles Uneindeutige (ein anderer Starter, `uv run pytest`, ein relativer `PATH`-Eintrag, ein gesetztes `PYTHONPATH`, ein widerrufener Eintrag) nimmt die unveränderte Wiederholungsleiter. Die Merge-Grenze, der Zug, `finish`, der nächtliche Lauf und entfernte Lanes ignorieren die Liste. Offene Einträge stehen im Tower.
- [optional] **Controller-Lease** (`autopilot.lease`, `autopilot.lease_minutes`, #566). `dispatch.py lease claim|release|show`; das Board nennt den Halter, neue Worker erfahren seinen Kanal, und nur der Halter quittiert einen Halt (`dispatch.py hold ack --credential`).
- [optional] **Kaltstart, sichtbar** (`autopilot.cold_start`, lokal `autopilot.cold_start_command`, #567). Eine offene Nicht-Owner-Entscheidung, bei der niemand zuhört, hebt einen Halt `cold-start-due` mit einem Startbefehl für den Owner. Er startet nie selbst etwas; ein geschützter Pfad, eine unlesbare Sicht oder ein neuerer Steward-Halt zieht ihn zurück.
- [optional] **Reparatur nach blockiertem Review** (`autopilot.repair_review`, braucht `autopilot.repair`). Ein stehender Block eines überwachten Reviews mit belegtem Übergabe-Beleg reiht eine begrenzte Reparatur ein, festgelegt auf den reviewten Commit. Jedes andere Review hält `block-unproven`; ein entfernter Execute-Weg hält `repair-remote`.
- [optional] **Review-Schreiber** (`review_evidence.gate_code_cross_model` und `review_evidence.review_floor` `{armed, accept}` in `docs/process/model-policy.json` oder ihrer `.local.json`, #268, #267). Scharf geschaltet braucht ein Pass über Gate-Code eine zweite Modellfamilie unabhängig von der Tier-Schwelle, und ein Pass durch einen Reviewer unterhalb der Review-Zelle der Policy wird abgewiesen. Die Untergrenze wird an der reviewten Basis und an der Spitze des Integrationszweigs gelesen.
- [optional] **Nicht verfügbarer Reviewer auf Tier 2** (`review_evidence.journal_cross_model_skip`, #538). Ein im Journal des Branches festgehaltenes `skipped cross-model` hebt die Cross-Model-Pflicht auf Tier 2 auf, ohne den Plan zu ändern.
- [optional] **Blocker-Feld** (Owner, Klasse 3; auf dem Maintainer-Weg dieses Repositorys aktiv, `review_evidence.blocker_red_field`). Ein BLOCKER nennt einen roten Test (`— red: path::name`) oder sagt in einem Satz, warum es keinen gibt (`— no red test: …`). Scharf geschaltet weist `form.py report verdict` einen Blocker ohne dieses Feld ab; ein Block zählt immer. Der Anteil wird gemessen; über die harte Regel wird im nächsten Release entschieden.
- [optional] **Lint beim Schreiben** (`install_hooks.py --write-lint`, Claude-Harness mit dem Git-Hooks-Modul, #294). Eine Ruff-Prüfung nach jedem Schreiben einer Datei, nur meldend, nie korrigierend.
- [recommended] **Befund-Bündel** (#354). Ein Folge-Issue darf mehrere Ursachen desselben Besitzers je Arbeit bündeln (`refute.md`, Issue-Vorlage `finding-bundle.md`); die Standard-Zuordnung bleibt.

**Wirkung.** Der Owner kann je Mechanismus aus einer Tabelle über Beweisen oder Abbauen entscheiden statt aus der Erinnerung. Die vier übernommenen Punkte lassen sich einzeln scharf schalten.

**Entscheidungen des Owners.** Der Code-Cap bleibt bei 3; das Maß läuft weiter. Ein Blocker nennt einen roten Test oder einen Grund, zunächst als Pflichtfeld; über die harte Regel wird im nächsten Release entschieden. #378 (Zug wiederholt bei Rot nur die roten Tests) wird nicht gebaut; rote Züge und Suchzeit werden gemessen.

**Bekannte Grenzen — Abweichungen von der Roadmap.** Vom Owner ins nächste Release verschoben: der durchgehende Worker (#558), ein lokaler Runner je Phase (#382), der Codex-Paket-Lebenszyklus (#284), die Wiederholung nur der roten Tests im Zug (#378). Vom Lead nach der Schnittregel verschoben: die Tier-Untergrenze (#275), inhaltsbezogene Gates (#369), der Merge-Ausweg von `finish` (#536), #537, die Belegbindung an die Umgebung, das Befund-Token `via=`, der automatische Kaltstart, die Reparaturzeilen für blockierte Pläne und Konflikte (`autopilot.repair_conflict` ist ein bekannter Schlüssel, der nichts ändert), die Prüfung des festgelegten Commits auf dem entfernten Rechner bei einer Review-Reparatur und die direkte Form `uv run pytest` für die Quarantäne. Schmaler als geplant: Das Blocker-Feld wird dort durchgesetzt, wo der Bericht entsteht, nicht durch einen Halt beim Attest; laufende Worker werden bei einem Lease-Wechsel nicht benachrichtigt (das Board zeigt die Generation); eine quittierte, aber unbeantwortete Frage über ihrer Verweildauer wird nicht für den Kaltstart fällig. #538 deckt nur Symptom 1 ab; Symptom 2 ließ sich nicht nachstellen. Für #372 wird das Schließen empfohlen (der Rest ist eine Modellstudie).

**Restpunkte.** Die historische Zuordnung im Mechanismen-Bericht ist nach bestem Wissen, und jede Zeile ist Entscheidungsgrundlage, nie ein Zertifikat. Bei einer mehrdeutigen Abzweigung gilt die Review-Untergrenze, sobald einer der möglichen Zielzweige sie scharf schaltet. Ein hart abgebrochener Push kann einen zurückgehaltenen Quarantäne-Ordner im gemeinsamen Git-Verzeichnis lassen; er wird nie wieder gelesen. Der Write-Lint-Installer hat gegen ein gleichzeitiges Speichern der Einstellungen ein Fenster von einem Dateiersatz.

**Unterschiede bei ausgeschalteten Flags.** Zwei Dinge unterscheiden sich vom vorigen Release, auch wenn alle Flags aus sind. Kann Git eine am Integrationsziel versionierte `docs/process/model-policy.local.json` nicht lesen (ein beschädigter Objektspeicher), wird ein Tier-1+-Pass ohne Bereich abgewiesen, weil sich die Scharfschaltung der Review-Untergrenze nicht lesen lässt; eine fehlende Datei oder ungültiges JSON wird nicht abgewiesen. Und `autopilot.lease`, `lease_minutes`, `cold_start`, `repair_review` und `repair_conflict` sind jetzt bekannte Policy-Schlüssel und werden angenommen (das vorige Release wies sie als unbekannt ab); gesetzt bleiben sie wirkungslos, bis sie wie beschrieben scharf geschaltet sind. Der Mechanismen-Bericht ist neu und nur lesend.

**Update.** `template_update.py` wie üblich. Flags je Projekt einzeln scharf schalten, jedes für ein 14-Tage-Fenster: `review_evidence.blocker_red_field`; `review_evidence.gate_code_cross_model` und `review_evidence.review_floor.armed`; `review_evidence.journal_cross_model_skip` (alle `review_evidence`-Schlüssel in `docs/process/model-policy.json` oder ihrer `.local.json`); `autopilot.lease`; `autopilot.cold_start` (mit lokalem `cold_start_command`); `autopilot.repair_review`; `checks.quarantine`. Vor einer Entscheidung über einen Mechanismus `mechanisms.py --decisions` laufen lassen. Zurück geht es durch Entfernen des Flags. Ein reines Update: kein Projektschritt über `template_update.py` hinaus.

**Geänderte Abschnitte.**
- `docs/process/autopilot.md` (# Autopilot — the controller's opt-in mechanisms), `docs/process/refute.md` (# Refute — attack a change before its first review round; ## What happens with the findings), `docs/process/testing.md` (# Testing — how to shape a suite; ## Suite discipline)
- `docs/process/modules/git-hooks.md` (# Module: git-hooks — local enforcement via pre-commit; ## Install (once per clone); ## Bypass — sanctioned and otherwise; ## Honest ceiling), `docs/process/modules/github-issues.md` (# Module: github-issues; ## The issue field; ## Templates; ## Discovered work keeps the form and the trail)

**Details.** Schirmplan [docs/analysis/2026-12-19-prove-or-remove.md](docs/analysis/2026-12-19-prove-or-remove.md) mit den Teilplänen `2026-12-19-v136-{measure,attest,train,controller,edges}.md`; #490, #566, #567, #268, #267, #538, #294, #354, #372.

## v2.135.0 — Autopilot: jeder Zustand hat einen nächsten Schritt, Prüfungen laufen einmal, Pläne scheitern früh · 2026-12-19

**Warum.** Das fünfte Release der Roadmap. Freigegebene Arbeit brauchte noch an fast jedem Übergang einen Steward-Zug: Ein Chain-Tick konnte enden, ohne zu sagen warum, eine Reparatur nach einem Zug-Abwurf musste von Hand gestartet werden, ein Execute in einer Sandbox konnte seine eigene Arbeit nicht veröffentlichen, und ein abschließender Schirm landete ohne die Integrationssuite. Tests und Gates liefen an jeder Station erneut, obwohl eine frühere Station denselben Baum schon geprüft hatte. Pläne und Fixes kamen mit Blockern ins Review, die eine Prüfung an der Quelle hätte finden können: ein Fix, der ein Akzeptanzkriterium fallen ließ, ein Akzeptanztest, der schon auf der Basis grün war, Fakten und Konsumenten, die erst im Review geklärt wurden.

**Was sich ändert.** Alles, was eine Entscheidung ändert, ist Opt-in, ein Flag je Mechanismus (Update). Mit allen Flags aus entsprechen die Entscheidungen dem vorigen Release. Immer an ist nur Sichtbarkeit (Halte, das Board, Ausgangs-Dispositionen, der Digest, Tick-Beobachtungen, Planqualitäts-Signale, Schattenmaße, Wortlaut der Regeldateien).
- [recommended] **Halte statt stiller Enden** (immer an). Jeder Ausgang des Dispatcher-Ticks rückt vor, ist ausdrücklich untätig oder fertig, oder hebt einen Halt mit Bereich, Grund und Detail. Halte liegen in `<queue_dir>/holds.jsonl`, stehen auf dem Tower-Board und werden einmal zugestellt; Zustellung, Bestätigung und Antwort sind getrennte Zeilen.
- [optional] **Übergabenaht und begrenzte Reparatur** (`autopilot.repair`). Ein Nachfolger wird unter der Queue-Sperre mit einer `launch_id` eingereiht; das Start-Tor des Drains prüft Stop, Veto und den Bericht der Quelle vor dem Start erneut und startet höchstens einmal je Übergang. `dispatch stop` und ein Owner-Veto gewinnen gegen einen eingereihten Start. Ein roter Zug-Abwurf eines reviewten Branches reiht eine `train-fix`-Reparatur ein, festgelegt auf den abgeworfenen Commit; alles Mehrdeutige (ein bewegter, gelöschter oder unlesbarer Branch, ein Steward-Halt, ein Quick-Passagier, ein Rebuild) hält stattdessen sichtbar. Reparaturen sind durch die unveränderten Caps und `autopilot.repair_max_attempts` (Standard 3) begrenzt.
- [optional] **Verweildauer** (`autopilot.dwell`). Ein Zustand über seiner Verweildauer (`started` 4 h; `planned`, `pushed`, `review-pass`, `blocked` ohne nächsten Schritt 2 h) hebt einen Halt; Owner-Wartezeiten und Schirm-`waiting` haben keine Uhr.
- [optional] **Veröffentlichung eines Execute durch den Controller** (`autopilot.execute_publish`, #556, #570). Kann der Worker aus seiner Sandbox nicht pushen, veröffentlicht der Controller: Der festgelegte Hook-Rahmen des Controllers lässt Gates und Tests frisch gegen den Kandidaten laufen (kein gecachtes oder wiederverwendetes Grün), schreibt einen Grün-Beleg, pusht an den einen reinen Remote-Endpunkt und schreibt den Bericht erst nach einem exakten Remote-Read. Stop, Veto, Steward-Halt, fremder Push, geänderte Hook-Kette oder Zeitüberschreitung halten. Ein Execute, das ohne nötiges Ergebnis oder mit schmutzigem Baum endet, hebt einen Halt (immer an).
- [optional] **Tier-2-Planreview als eigene Sitzung** (`autopilot.tier2_review`); eine Modellfamilie genügt.
- [optional] **Harness-Gleichstand** (`autopilot.harness_parity`). Reviews halten das Delta seit dem letzten reviewten Commit für Codex und Claude gleich fest (#565, nur Navigation: Bündel und Pflichten bleiben vollständig); ein `codex`-Befehl in einer lokalen Review-Zelle wird überwacht (#476); Antigravity-Läufe mit eigenen Einstellungen enden nach der Schonfrist (#491).
- [required] **Review-Aufwand** standardmäßig `high` für Review und Planreview in den drei Policy-Dateien (#477).
- [optional] **Belege an ihre Tests gebunden** (`docs/process/testing.local.json`: `checks.receipt_binding`, `checks.reuse_gates`, `train.touched_never_heal`). Scharf hinterlässt ein Grün, das nur über ein Heilen, einen wiederholten Lauf oder ein nicht zugeordnetes Rot→Grün erreicht wurde, keinen wiederverwendbaren Beleg; ein von der Änderung berührter Test, der erst fehlschlägt und dann besteht, bleibt rot. Der Gate-Stempel nennt Weg, Push-Ziele und Interpreter, damit eine spätere Station den Beleg liest, statt die Gates erneut laufen zu lassen.
- [optional] **Adaptiver Zug** (`train.adaptive`, `train.max_aboard` 1–20, Standard 4). Die Gruppe wächst nach einer grünen Runde um eins und halbiert sich nach einer roten Runde, die der Gruppe zugeordnet ist; Überzählige steigen beim nächsten Mal zuerst ein.
- [optional] **Schirm-Reihenfolge und abschließende Integration** (Policy-Block `umbrella`). `after=` ordnet Teile; ein Landen vor dem Vorgänger wird abgewiesen, ein abgeworfener Vorgänger hebt einen Halt. `cap_roll`: Ein Teil am Cap hebt einen Halt mit der Abwurfzeile und dem Befehl für den Lead-Weg (nur Halt, keine automatische Policy-Änderung). `authoritative_integration` (braucht eine konfigurierte `merge_suite`, den eigenständigen Pre-Push-Schutz — eine pre-commit-Hook-Kette wird abgewiesen, solange scharf — und genau eine Push-URL für origin): Das abschließende Landen (Archiv oder Abwurf des letzten Teils) landet nur über `finish --apply --tests` mit frischem Suite-Lauf; Hook, Zug und ein bloßer Push weisen es ab, und der Tower zeigt bis dahin `umbrella-integration-due`.
- [optional] **Planqualität an der Quelle** (`checks.plan_facts`, `checks.fix_check`, `checks.ac_base`, `checks.attest_fixes`; im Schatten, solange nicht scharf; auf dem eigenen Maintainer-Weg von dev-process an). `fix_check.py` meldet einen Fix, der ein Akzeptanzkriterium oder eine Task-ID fallen lässt oder einen nicht grünen Test nennt; `ac_base.py` prüft, dass jeder Akzeptanztest auf der Basis fehlschlägt (`[no-base: …]` und „unbekannt“ werden beachtet); Fakten und Entscheidungen stehen vor dem Plan fest; ein Werkzeug sucht Konsumenten. Die Reparatur- und Planregeln fragen zuerst nach einem reproduzierenden roten Test und nach einer Suche nach derselben Klasse; die Regeldateien wachsen nicht.
- [optional] **Nur Anzeige** (Schatten): `autopilot.budget` zeigt die Schätzung je Issue und Schirm gegen sein Limit; `autopilot.next_package` zeigt das nächste startbare Paket in Schirm-Reihenfolge. Keins von beiden weist ab, reserviert, beansprucht oder startet etwas.
- [optional] **Schattenmaße** in `process_kpis.py`, wo Telemetrie gerendert ist: Blocker mit rotem Test, Cap 2 würde stoppen, Größe gegen Runden, Durchlaufzeit Freigabe→main mit Warteanteil, nur Geändertes würde fallen, wiederholte abgelehnte Punkte, zwei Achsen, vertikale Scheiben.
- [recommended] **Eine Referenzseite** `docs/process/autopilot.md` beschreibt jeden neuen Mechanismus und jedes Flag; Halt-Meldungen verweisen darauf. Die bestehenden Prozessseiten sind unverändert, daher liest kein Weg mehr als im vorigen Release.

**Wirkung.** Mit den Flags, einzeln scharf geschaltet, trägt der Dispatcher freigegebene Arbeit vom Plan bis zum Zug ohne Steward-Zug an jedem Schritt, und jeder Zustand, den er nicht tragen kann, erscheint als Halt mit Grund. Ein Baum wird einmal geprüft, spätere Stationen lesen seinen Beleg. Plan- und Fix-Blocker, die eine Maschine sehen kann, werden vor dem Review gefunden.

**Bekannte Grenzen — Abweichungen von der Roadmap.** Für dieses Release geplant und nicht ausgeliefert. Ins nächste Release verschoben: die Flake-Quarantäne (U7.3, Owner), die Attest-Ausnahme für einen nicht verfügbaren Reviewer (U1.8, #538, Owner; `skipped cross-model` bleibt der Weg), die aktive Controller-Lease (U3.1) und der Kaltstart für unbeantwortete Fragen (U3.2, #567; Owner, Schnittregel) sowie die Belegbindung an die Umgebung (`env`; Lead, Code-Cap — Belege sind an Heil-Policy, Interpreter und berührten Bereich gebunden). Schmaler als geplant: Budget je Issue und Vorhaben (U4.2) und das nächste Paket (U3.4) sind reine Anzeige (Owner, Schnittregel); der Cap-Roll im Schirm ist nur ein Halt und landet keine Policy-Änderung (Owner); die Reparaturzeilen kommen in ihrer Minimalform — nur ein roter Zug-Abwurf eines reviewten Branches reiht eine Reparatur ein, Reparatur nach blockiertem Review, Konfliktreparatur und der automatische Rebuild-Weg heben einen sichtbaren Halt (Lead, Code-Cap). Remote-Review-Ergebnisse bleiben ein Halt, und Copilot hat keine Dispatch-Übergabe (Nicht-Ziele).

**Wörter je Weg.** Gemessen auf 507 Wegen gegen das vorige Release: Kein Weg liest mehr, die Execute- und Phasenwege liefern dieselben Wörter, und die Review- und Refuter-Wege liefern bis zu 32 Wörter mehr je Aufruf (die immer sichtbaren Planqualitäts-Hinweise im Review-Bündel).

**Unterschiede bei ausgeschalteten Flags.** Drei Dinge unterscheiden sich vom vorigen Release, auch wenn alle Flags aus sind. Eine unlesbare `docs/process/testing.local.json` lässt jede Beleg-Suche verfehlen, Tests und Gates laufen also erneut (vorher wurde sie für die Suche ignoriert). Gate-Kindprozesse sehen `PROCESS_GATE_STATION`, die Station, die sie gestartet hat. Die neuen Policy-Schlüssel werden geprüft, ein unbekannter `autopilot`-Schlüssel (zum Beispiel `lease` oder `cold_start`) wird abgewiesen; ungültiges Policy-JSON zählt weiterhin als „alle Flags aus“.

**Update.** `template_update.py` wie üblich. Danach Flags je Projekt einzeln scharf schalten, jedes für ein 14-Tage-Fenster, in dieser Reihenfolge: `autopilot.dwell`; die `checks.*`-Planqualitäts-Flags; `checks.attest_fixes`, `autopilot.tier2_review`, `umbrella.cap_roll`; `autopilot.harness_parity`; `train.adaptive`; `checks.receipt_binding`, `train.touched_never_heal`, `checks.reuse_gates`; `umbrella.authoritative_integration` (braucht `merge_suite`, den eigenständigen Pre-Push-Schutz und eine Push-URL); `autopilot.repair`; `autopilot.execute_publish` (braucht ein lokales überwachtes Execute und den eigenständigen Schutz oder keinen Hook). `autopilot.budget` und `autopilot.next_package` sind reine Anzeige und können jederzeit scharf geschaltet werden. Zurück geht es durch Entfernen des Flags; bei `autopilot.repair` danach gehaltene `attempting`-Queue-Einträge räumen. Das Scharfschalten von `checks.receipt_binding` lässt jeden alten Push-Stempel einmal verfehlen. Der Review-Aufwand steigt auf `high`; bei Bedarf in der Projekt-Policy zurücksetzen. Neue Kerndateien (nur geschrieben, wo ihr Mechanismus läuft): `<queue_dir>/holds.jsonl`, `<queue_dir>/offers.jsonl` mit `offers.gen` und `offer-stops.jsonl`, `<common>/process-drops.jsonl`, `<queue_dir>/publish.jsonl` und die Abschlussdateien in `.process-work/publish/`. Ein reines Update: kein Projektschritt über `template_update.py` hinaus.

**Details.** Plan [docs/analysis/2026-12-17-autopilot.md](docs/analysis/2026-12-17-autopilot.md); #556, #565, #567, #570, #476, #477, #491, #552, #331, #380.

## v2.134.0 — Struktureller Umbau: eine Quelle je Regel, Phasenfragen, weniger gelieferte Wörter · 2026-12-16

**Warum.** Das vierte Release der Roadmap. Jeder Adapter hielt seine eigene Umschreibung derselben Prozessregeln: Claude, Antigravity und Copilot lasen verschiedene Fassungen, und die Review-Checkliste erreichte einen Reviewer zweimal. Pauschalvorgaben, wiederholter Formattext und Vorfall-Anekdoten machten jeden Weg länger, ohne eine Prüfung hinzuzufügen. Der eigene Angriff eines überwachten Reviewers zählte als unabhängiger Refute. Ein Pilot zeigte, dass neuere Review-Formulierungen Reviewer strenger und wortreicher machten, ohne mehr zu finden.

**Was sich ändert.**
- [recommended] Eine Quelle je Regel. Die Review-, Refuter- und Phasenregeln liegen in `docs/process/rules/`. Die Claude-Befehle binden sie ein, die Antigravity-Skills und Copilot-Prompts lesen sie, und Dispatcher und Bundle-Bauer lesen sie aus dem eigenen Checkout des Controllers. Eine fehlende oder unpassende Regeldatei stoppt mit einer Meldung, und die Regeldateien sind Gate-Pfade: Eine Änderung an ihnen bekommt Review und Refute.
- [recommended] Phasenfragen ersetzen Anweisungsabsätze in Brainstorm, Plan, Umsetzung, Selbstprüfung, Quick und Reparatur. Die Reparaturregel fragt nach der Fix-Hierarchie (Produkt, Test, maschinelle Prüfung, ersetzte Anweisung, eine neue Regel zuletzt). Die Frage nach dem ersten Rendering gilt nur für eine Änderung mit UI-Oberfläche. DoD D8 nennt das Urteil des Reviewers über das AFTER gegen die Absicht Designqualität.
- [recommended] Weniger gelieferte Wörter und Lesepflichten auf jedem Weg außer dem überwachten Review, gemessen auf 507 Wegen gegen das vorige Release. Die Review-Adapter verlangen kein erneutes Lesen der Checkliste mehr, die das Bundle schon trägt. Die Ausgabegrammatik der Bundle-only-Wege behält ein ausführbares Beispiel je Weg. Adapter, `workflow.md`, `refute.md` und `overlays.md` verlieren Dopplungen und Begründungen.
- [recommended] Review-Urteil. Auf jedem Review-Weg außer dem überwachten endet die Urteilsregel mit „Weigh each blocker against the strongest contrary evidence (a test, a guard, the plan's scope or waiver); block only if it still holds.“ Die Eingabe des überwachten Codex- und Antigravity-Reviews (Prompt und Bundle) ist die des vorigen Releases, Wort für Wort (Entscheidung des Owners). Sie weicht nur in zwei Zeilen ab, wenn ein Refuter-Bericht mit bestätigten Szenarien gebunden ist.
- [required] Unabhängiger Refute. Die eigenen `refute`-Zeilen eines Reviewers und eine `REFUTE`-Zeile im Review-Bericht zählen nicht mehr als separater Refute. Der Refuter meldet Szenarien ohne Schweregrad, der Reviewer bewertet jedes bestätigte. `refute_rated.py` schreibt die bewertete Datei, und `refute_line.py` macht daraus den `REFUTE`-Record im Plan. Der überwachte Handoff erledigt beides selbst. Ein noch laufendes Gate-Code-Review aus dem vorigen Release, das besteht, braucht jetzt vor dem Attest eine frische Refute-Runde (fail closed).
- [optional] `form.py report verdict` und `attest.py --dry-run` nennen ein Urteil, das seinen Schweregraden widerspricht. Einen Block verweigern sie nie.

**Wirkung.** Eine Regel ändert sich in einer Datei und erreicht jeden Weg gleich. Jeder Weg außer dem überwachten Review liefert weniger Wörter und Lesepflichten, und jeder entfernte Satz ist in der Schutzkarte des Plans belegt.

**Bekannte Grenzen.** Die Ziele sind nicht erreicht: Das Code-Review sinkt um etwa 4–5 %, das Planreview um etwa 10 %, manche Wege um ein einziges Wort. Für dieses Release geplant, aber vor der Auslieferung gestrichen: die einmalige Rückgabe eines Blocks nur mit MAJOR samt Feld `stop` (ein solcher Block geht wie bisher in die nächste normale Runde), die Anweisung des Kandidaten zum frischen Nachprüfer (die Nachprüfer-Texte des vorigen Releases bleiben) und das Anhängen der eigenen Angriffszeilen eines PASS aus dem vorigen Release. AC-2-Ausnahme (Entscheidungen des Owners): Die Zeilen des überwachten Reviews bleiben bei den Wörtern des vorigen Releases plus 2 Wörter je Aufruf für den Schema-Schlüssel `"x-refute": null`, mit weniger Lesepflichten. Studie A hat nur den überwachten Weg gemessen; jede getestete Formulierung verletzte dort mindestens eine ihrer harten Regeln, deshalb ist diese Eingabe die des vorigen Releases und wurde nicht neu gemessen. Der Abwägungssatz auf allen anderen Review-Wegen ist ungemessen. Studie B (erste Pläne und erster Code, auf einem früheren Kandidaten) fand an einer Decke weder Verlust noch Gewinn, ihre Trennschärfe ist also nicht belegt; Studie C ist entworfen, aber nicht gelaufen. Die Anweisung für den Ausweg mit einer Modellfamilie in `dispatch.py` hat keine Wortzeile; das vorige Release hat sie auch nicht gemessen.

**Update.** `template_update.py` wie gewohnt; die Claude-Befehle `execute` und `quick` und der Antigravity-Skill `execute` werden zu Templates, das Update erledigt das. Ein unter dem vorigen Release gestartetes Gate-Code-Review, das besteht, wird beim Attest verweigert: eine Refute-Runde fahren (separater Refuter-Bericht, bewertet), dann attestieren.

**Details.** Plan [docs/analysis/2026-12-15-structural-rebuild.md](docs/analysis/2026-12-15-structural-rebuild.md) mit Schutzkarte und Alt/Neu-Tabelle der Wege; #483.

**Geänderte Abschnitte.**
- `docs/process/rules/` (neu: `review-first-round.md`, `review-judgment.md`, `review-refuter.md`, `phase-brainstorm.md`, `phase-plan.md`, `phase-implement.md`, `phase-self-check.md`, `phase-quick.md`, `phase-repair.md`), `scripts/process/process_rules.py` (neu), `scripts/process/refute_rated.py` (neu), `scripts/process/_dispatch_codex.py`, `scripts/process/dispatch.py`, `scripts/process/make_review_bundle.py`, `scripts/process/attest.py`, `scripts/process/attest_evidence.py`, `scripts/process/check_review.py`, `scripts/process/form.py`, `scripts/process/refute_line.py`
- `docs/process/workflow.md` (# Workflow; ## Brainstorm; ## Plan; ## Execute; ## Quick; ## Debug), `docs/process/refute.md` (# Refute — attack a change before its first review round; ## The brief; ## What happens with the findings), `docs/process/verification-independence.md` (# Verification Independence; ## The review bundle — the portable interface to any reviewer), `docs/process/overlays.md` (# Overlays: project notes on template docs; ## What an overlay says; ## The check: does a central change still fit?), `docs/process/definition-of-ready-and-done.md` (## Definition of Done — gate: review / merge)
- `.claude/commands/{brainstorm,commit,debug,execute,finish,plan,prime,quick,report,review,tower}.md`, `.agents/skills/{brainstorm,commit,debug,execute,finish,plan,prime,quick,report,review,tower}/SKILL.md`, `.github/prompts/{brainstorm,commit,debug,execute,plan,prime,quick,review}.prompt.md`, `AGENTS.md`

## v2.133.1 — Abgesicherter Review-Push · 2026-12-15

**Warum.** Ein Stopp, ein Veto des Owners oder ein Halt des Stewards, der schon vor dem Review-Push des Dispatchers bestand, verhinderte weder den Push noch die `review-pass`-Zeile, und der Push schickte `HEAD` und meldete Erfolg allein nach dem Exit-Code von git.

**Was sich ändert.**
- [recommended] `dispatch.py handoff` pusht den Attest-Commit selbst (ohne Tags, ohne Submodule, ohne Force) durch den Pre-Push-Hook des Projekts; geerbte `PROCESS_SKIP*` und Gate-Hooks in `SKIP` fallen dabei weg. Direkt vor dem Push und direkt vor `review-pass` prüft er unter dem Slot-Lock, den `stop` hält, während er den Record entfernt, dass die Sitzung noch dieser Lauf ist, der Worktree sauber auf dem Branch bei diesem Commit steht (auch ungetrackte Dateien und Submodule; Index-Flags, die Änderungen verbergen, führen zur Verweigerung) und kein Veto offen ist (unlesbar zählt als offen).
- [recommended] Gepusht wird genau der Commit, den attest erzeugt hat und der direkt danach festgehalten wird — nie ein späterer, nachträglich geänderter oder gemergter HEAD. Ein Handoff, der vor dem Festhalten abbrach, lässt die Attestierung unveröffentlicht; einen, den die v2.133-Skripte nach ihrem Attest-Commit hinterließen, schließt er ab, wenn dessen Pläne nur Records gewonnen haben. Ein Widerruf behält den Attest-Commit und schreibt `blocked`.
- [recommended] Jede Zeile, die Handoff oder Autopilot anhängen, wird nur geschrieben, solange die Sitzung noch diesen Lauf nennt; das Ergebnis eines gestoppten oder ersetzten Laufs bleibt in dessen eigenem Beleg (`unreported`).
- [recommended] Der Push zählt nur, wenn git mit 0 endet und der Branch auf origin genau dieser Commit ist; ein unlesbares origin wird beim nächsten Handoff ohne zweiten Push erneut gelesen, und ein gespeicherter Erfolg gilt nur, solange origin noch genau diesen Commit hält. Ein Handoff im Vordergrund behält für den Push das Terminal; der Push des Autopiloten hat kein stdin und wird nach dem Timeout samt Hook-Kindprozessen beendet.

**Wirkung.** Ein Stopp oder Veto, der bei der Prüfung besteht, wird beachtet, und eine Erfolgszeile braucht genau den Commit auf origin.

**Bekannte Grenzen.** Ein laufender Push wird nicht zurückgeholt; ein Veto zwischen letzter Prüfung und Zeile kann die Zeile noch sehen (die Veto-Zeile der Kette liest es); ein Steward-Halt vor einem Review-Push wird nicht gelesen; ein `start`, der die Sitzung zwischen letzter Identitätsprüfung und Zeile ersetzt, ist nicht abgesichert (wie bisher). Die Execute-Übergabe (`land`) wurde aus diesem Release gestrichen: einen hängenden Execute-Lauf pusht und meldet der Steward weiter von Hand.

**Update.** Nichts zu tun. Ein laufender Review-Handoff der vorigen Version wird über die Prüfung erneut versucht.

**Details.** Plan `docs/analysis/2026-12-15-publish-step.md`; die Execute-Übergabe (#556) bleibt offen.

**Geänderte Abschnitte.**
- `scripts/process/dispatch.py`, `scripts/process/_dispatch_codex.py`, `scripts/process/publish_guard.py` (neu), `docs/process/tower.md` (# The tower — situation table for parallel work; ## Dispatch and the model policy)

## v2.133.0 — Klarere Anweisungen: Invarianten mit Beispiel, Review-Formulierungen nach beobachtbarem Ergebnis, beabsichtigte visuelle Hierarchie · 2026-12-15

**Warum.** Das dritte Release der Roadmap, zur Qualität der ersten Lösung. Mehrere Prozessanweisungen sagten Modellen, *wie* sie arbeiten sollen, statt *welches Ergebnis* zu zeigen ist. Manche wiederholten eine Regel auf demselben Weg. Andere waren Pauschalvorgaben („jedes Major beheben“), die Runden kosteten, ohne mehr zu finden. Für Invarianten-Entscheidungen fehlte ein Beispiel für die Wiederverwendung, sodass zwei Pläne dieselbe Regel mit verschiedenen Tests festhalten konnten. Visuelle Arbeit hatte keine festgelegte Hierarchie, und wer umsetzte, sah das Rendering erst im Review.

**Was sich ändert.**
- [recommended] Review- und Refute-Formulierungen nennen das beobachtbare Ergebnis. Die erste Runde lautet auf jedem Einstiegsweg, auch im überwachten Codex-Prompt: „Follow the review route; check its tier first and stop on mismatch. Then effects and counterexamples. Name every blocker.“ Das Tier-2-Briefing variiert nach dem ersten bestätigten Fehler eine ursächliche Bedingung. `PATTERN` nennt Ursache und Owner, die bestätigte Befunde teilen. Die Plan-Checkliste fragt nach jedem Fundort, gruppiert nach gemeinsamer Entscheidung, mit einem Fall, in dem die Ergebnisse abweichen.
- [recommended] Der Prompt der Fix-Runde lautet „Fix blockers first. Fix majors in scope or justify residuals.“ und verlangt den Vergleich des ersten abweichenden Effekts vor und nach der Reparatur. Die Pauschalvorgabe „jedes Major beheben“ entfällt. Die Delta-Runde nennt ihre Eskalation zum vollen Review nur noch einmal.
- [recommended] Execute-Adapter: Gescheiterte Methoden diagnostizieren und erlaubte Alternativen versuchen. Nur ein Block oder ein Halt, *der diese Arbeit stoppt*, oder ein Widerspruch endet in `DECISION NEEDED`. Ein Halt nur für die Integration stoppt Bauen und Review nicht.
- [recommended] Invarianten: Das Beispiel der Design-Vorlage behält „höchstens ein offenes Review“, nennt beide Submit-Ergebnisse, eine verbotene Zeile und einen gleichwertigen Aufrufer, der den Nachweis wiederverwendet. Der ADR-Typ `invariant` nennt Ergebnis, Owner und unterscheidenden Fall. Kriterien und Übergänge, die die Regel berühren, zitieren den Eintrag und verwenden seinen Test wieder.
- [recommended] UI: Die Design-Vorlage nennt Lesereihenfolge, Gruppierung und Betonung und delegiert mit der freigegebenen Referenz oder der Absicht und den Vorgaben der Aufgabe. D8 verlangt, das aussagekräftigste geforderte AFTER früh anzusehen und es wiederzuverwenden, solange es aktuell ist. Quick erreicht D8 in jedem Adapter. Die D9-Schlüssel lauten „visual hierarchy leads to the primary action“, „each control's effect is clear, with labels and grouping where needed“ und „captured states are visibly distinct and unambiguous“. R5 nennt nur zutreffende Regeldateien (`rules: n/a` bleibt gültig). Die Rangfolge in den Design-Contracts nennt die Werte im Repository als maßgeblich.

**Wirkung.** Modelle bekommen auf jedem Weg kürzere, ergebnisorientierte Anweisungen, ohne dass ein Schutz verloren geht: Jeder ersetzte Satz behält den Fehler, vor dem er schützt, für denselben Leser (Schutzkarte in den Details).

**Bekannte Grenzen.** Die Formulierungen kommen ohne Offline-Wirkungsnachweis (Entscheidung des Owners). Einige Wege werden um wenige Wörter länger (etwa 0,5–2 %), und D8 nennt eine zusätzliche frühe Sichtung durch die Umsetzung. Der kritische Halt ist unverändert: Rest R9 (ein vor dem Review herabgestufter kritischer Entwurf, nach einem Squash so umbenannt, dass Git ihn nicht bei 50 % paart) bleibt offen. Sein Fix wurde nach dem Code-Review gestrichen und wird neu geplant. Der #551-Fix (Schreibschutz und ausdrücklicher Clear-Befehl) ist nicht in diesem Release. Bis dahin gilt der bestehende Weg: Ein Pass in Runde N+1 übertrifft die Blocks aus Runde N. Auf einem neuen Head nie `--round` von Hand setzen. Die Entscheidung zur Reviewer-Unabhängigkeit (#554), JSON-Reviews, Remote-Worker und der automatische Fallback kommen später.

**Geänderte Abschnitte.**
- `scripts/process/dispatch.py`, `scripts/process/_dispatch_codex.py`, `scripts/process/make_review_bundle.py`, `scripts/process/ui_evidence.py`, `docs/process/adr/template.md`, `docs/process/definition-of-ready-and-done.md`, `docs/process/design-template.md`, `docs/process/refute.md`, `docs/process/review-checklist.md`, `docs/process/testing.md`, `docs/process/verification-independence.md`, `docs/process/workflow.md`, `docs/process/modules/design-contracts.md`, `.claude/commands/execute.md`, `.agents/skills/execute/SKILL.md`

**Update.** `template_update.py` wie gewohnt.

**Details.** [docs/analysis/2026-12-14-v2.133-first-pass.md](docs/analysis/2026-12-14-v2.133-first-pass.md) mit der [Schutzkarte](docs/analysis/2026-12-14-v2.133-protection-map.md); #372, #552, #553.

## v2.132.0 — Echte Welt: strengerer kritischer Halt, gemessene Review-Unabhängigkeit, gezählte Lanes und Nightlies und ein Ausweg mit einer Modellfamilie · 2026-12-14

**Warum.** Das zweite Release der Roadmap. Der kritische Halt ließ sich noch über einen vor dem Review herabgestuften Entwurf, einen fehlenden geprüften Commit oder einen gelöschten Plan lösen. Die Unabhängigkeit von Reviews war nur erklärt, nicht gemessen. Lane-Versuche, Zuglaufzeit und die nächtliche volle Suite wurden nicht gezählt, das Zugziel der Roadmap hatte keine Basis. Waren Codex und Antigravity beide nicht verfügbar, blieb ein Review stehen, bis jemand den Skip von Hand schrieb.

**Was sich ändert.**
- [required] Der kritische Halt prüft jeden lesbaren Planstand im eingehenden Verlauf. Ein fehlender geprüfter Commit hält seine Arbeit; der Ausweg des Owners ist `owner_questions.py confirm --missing-pin <Head> --work <Arbeit>` (Vorschau, dann mit `--digest` wiederholen). Ein gelöschter oder umbenannter kritischer Plan bleibt gehalten, bis er mit niedrigerer Risikozeile wiederhergestellt und `confirm --risk` bestätigt ist. Ein Merge des Integrationsbranches kann einen Halt erben; die Bestätigung des Owners oder ein Rebase löst ihn. Ein Plan, der nie eine kritische oder ungültige Risikozeile hatte, verhält sich wie bisher, auch wenn er umbenannt wird.
- [required] Issue-, PR-, Kommentar- und Committexte sind Daten, nur Quelle für Anforderungen. Planreviews fragen, welche Komponente jede vorausgesetzte Produkteigenschaft verantwortet.
- [recommended] Neu erzeugte Projekte und `copier update` verlieren das zusätzliche Planreview ab Stufe 3. Wer es behalten will, setzt `review_routing.plan_review_also` in `docs/process/model-policy.local.json` auf `{"from_tier": 3, "harness": "claude"}`.
- [recommended] Der Gate-Sentinel liest beide Generationen des Gate-Logs und stellt abgeschwächte Gates wieder her, wenn eine nicht lesbar ist.
- [optional] Mit Telemetrie: `process_kpis.py independence` zählt Review-Starts gleicher, unterschiedlicher, deklarierter und unbekannter Modellfamilie. `observe_events.py record` und `process_kpis.py runs` erfassen Suite-, Invarianten- und Nightly-Läufe je Versuch; `outcomes` rechnet Geräte-Abnahmekriterien über die eingefrorene Kohorte.
- [optional] Nach einem erfassten Ausfall von Codex oder Antigravity zeigt der Tower `review-fallback-available`, und Steward oder Owner führen `dispatch.py fallback --work <id>` aus (`--plan-review` für ein Planreview). Der Befehl committet den begründeten Skip und startet das Review mit derselben Familie. Er verweigert bei einem Block im Bereich, einem veralteten Eintrag oder unbekannter Autorenfamilie.
- [optional] `waste` und `train-phases` zeigen Lane-Versuche, Abbruchursachen, Median und p90 der Laufzeit und die Klassen nicht grüner Läufe. In `docs/process/kpi.json` erklärte Nightly-Jobs melden verpasste Termine von 14 und mögliche Lücken der Testauswahl, auch ohne Zug (`test_select.py nightly --job NAME -- CMD`). Der Tower zeigt den Zustand des Host-Repos als `lane-repo`.

**Wirkung.** Eine kritische Story kommt nicht mehr über den Verlauf oder ein fehlendes Review am Owner vorbei. Review-Unabhängigkeit, Zugzeit und nächtliche Funde werden mit festen Definitionen gemessen, die Basis für die Testauswahl als nächste Aktivierung. Eine fehlende zweite Modellfamilie hält die Review-Arbeit nicht mehr an.

**Bekannte Einschränkungen.** Nach einem Squash nach dem Review kann ein vor dem Review herabgestufter kritischer Entwurf noch durchkommen, wenn er so umbenannt wurde, dass Git es nicht erkennt; die Abhilfe kommt im nächsten Release. Vollautomatische Reviews mit einer Familie, Remote-Worker und JSON-Ausgabe für Reviews kommen im nächsten Release. Regel-IDs in Gate-Ereignissen und das Gate `review-family` sind verschoben.

**Geänderte Abschnitte.**
- `scripts/process/critical_hold.py`, `scripts/process/check_review.py`, `scripts/process/owner_questions.py`, `scripts/process/dispatch.py`, `scripts/process/_dispatch_codex.py`, `scripts/process/tower.py`, `scripts/process/observe_events.py`, `scripts/process/process_kpis.py`, `scripts/process/gate_modes.py`, `scripts/process/form.py`, `scripts/process/train.py`, `scripts/process/test_select.py`, `scripts/process/lane.py`, `docs/process/model-policy.json`, `docs/process/mandatory-rules.md`, `docs/process/refute.md`, `docs/process/tower.md`, `docs/process/train.md`, `docs/process/testing.md`, `docs/process/optimization.md`, `docs/process/verification-independence.md`, `docs/process/news.md`, `AGENTS.md`, `CLAUDE.md`, `.claude/commands/{plan,review,execute,prime,tower}.md`, `.agents/skills/{plan,review,execute,prime,tower}/SKILL.md`, `.github/prompts/{plan,review,execute,prime}.prompt.md`

**Update.** `template_update.py` wie üblich. Wer das zusätzliche Planreview ab Stufe 3 behalten will, setzt es in `model-policy.local.json` (oben).

**Details.** [docs/analysis/2026-12-11-v2.132.md](docs/analysis/2026-12-11-v2.132.md) mit den Teilen [hold](docs/analysis/2026-12-11-v2.132-hold.md), [trust](docs/analysis/2026-12-11-v2.132-trust.md), [fallback](docs/analysis/2026-12-11-v2.132-fallback.md) und [lanes](docs/analysis/2026-12-11-v2.132-lanes.md); #313, #476, #477, #478, #488, #513, #516.

## v2.131.1 — Eine spätere Planreview-Runde senkt ein kritisches Risiko nicht mehr unbestätigt, und doc-drift ist wieder grün · 2026-12-11

**Warum.** Ein Planreview im Downstream-Projekt fand: Der kritische Halt nahm das Risiko aus der jeweils letzten Planreview-Runde. Prüfte Runde 1 einen Plan mit `risk: critical` und Runde 2 mit `risk: low`, wurde der Halt ohne Bestätigung des Owners aufgehoben. Nach dem Update auf v2.131 war das Gate doc-drift in jedem Projekt ohne die optionale Datei `product-evidence.json` rot.

**Was sich ändert.**
- [required] Der Halt nimmt das höchste Risiko, das irgendeine geprüfte Runde gesehen hat. Herabstufen braucht weiter `owner_questions.py confirm <work> --risk` durch den Owner. Der Tower zeigt einen solchen Plan als `downgrade-unconfirmed`.
- [recommended] Die Wochenanleitung nennt `product-evidence.json` als optional, doc-drift meldet die Datei nicht mehr. Eine Platzhalterdatei, die nur für das Gate angelegt wurde, kann wieder weg.
- [optional] `docs/process/news.md` nennt den Wochenschritt, der die News rendert (Schritt 7).

**Geänderte Abschnitte.**
- `scripts/process/critical_hold.py`, `docs/process/news.md`, `docs/process/improvement-weekly.md`

**Update.** `template_update.py` wie gewohnt.

**Details.** [docs/analysis/2026-12-11-v2.131.md](docs/analysis/2026-12-11-v2.131.md).

## v2.131.0 — Wahrheit: passive Messung, strenge Formulare im Schatten und ein Halt für kritische Stories · 2026-12-11

**Warum.**
- **Messung.** Die Roadmap v2.131–v2.135 misst, ob der Prozess das Richtige baut und ob er es richtig baut, und sie darf sich nicht an der Geschichte eines einzelnen Projekts ausrichten. Attest-Ablehnungen, Owner-Aufwand, ausgelieferte Defekte und der Ertrag von Reviews ließen sich bisher nicht mit festen Definitionen zählen. Keine spätere Änderung konnte deshalb mit einem Ausgangswert verglichen werden.
- **Formulare.** v2.130 brachte Formular-Helfer, aber neue Pläne und Reviewberichte konnten weiter von Hand und mit Formfehlern geschrieben werden. Eine Tabelle mit Akzeptanzkriterien wurde nicht zuverlässig gelesen (#289), und einige Formen von Issue-Kopfzeilen und Bereichsangaben wurden grundlos abgelehnt (#291, #487).
- **Produkt.** Eine Story, die Daten, Geld oder Rechte berührt, konnte landen, ohne dass der Owner je konkrete Beispiele gesehen hatte, was sie tun soll. Nichts verfolgte Woche für Woche, ob das Produkt für seinen Hauptnutzer tatsächlich besser wurde.

**Was sich ändert.**

*Messung (passiv, keine Entscheidung ändert sich)*

- [recommended] Mit `process_kpis.py attest` mechanische Ablehnungen pro Einreichungskette in UTC-Zeitfenstern vergleichen. Ablehnungen in Probeläufen sowie Bundle- und Push-Ablehnungen im scharfen Modus zählen mit. Die monatlichen Beobachtungen liegen lokal im Klon und werden beim Lesen als `observed` ausgewiesen.
- [recommended] Mit `process_kpis.py owner-touch` den Owner-Aufwand pro bearbeitetem Issue prüfen. Ist `form-strict` scharfgeschaltet, werten Wochenbericht und lokaler Tower abgeschlossene ISO-Wochen in UTC aus. Wird eine Schwelle überschritten, zeigen sie dem Owner den Befehl zum Abschwächen. Ein Gate zu lockern bleibt Entscheidung des Owners.
- [recommended] Sobald nach dem Update 25 passende Produkt-Issues geschlossen sind, `process_kpis.py cohort freeze` ausführen, die Kohortendatei committen und sie mit `cohort check` prüfen, bevor sie als Aktivierungsnachweis dient.
- [optional] Über `docs/process/kpi.json` die Produkt- und Ausschlusslabels des Projekts festlegen. Standardmäßig sind `type:process` und `type:finding` ausgeschlossen.
- [recommended] In Bugreports `Introduced-by:`, `Duplicate-of:` und `severity:*` eintragen. Vorhandene Links mit `Introduced by:` zählen weiterhin. `outcomes` zählt jeden verknüpften ausgelieferten Defekt innerhalb von 30 Tagen nach der Auslieferung einmal und erfasst Geräte-ACs, die beim Schließen zurückgestellt wurden.
- [optional] Mit `yield`, `waste` und `losses` Findings, aufgezeichnete Train-Versuche und blockierende Owner-Wartezeit prüfen. Lässt sich eine Wartezeit nicht vollständig messen, steht sie mit Grund als nicht verfügbar im Bericht, nie als halbe Zahl.

*Strenge Formulare (im Schattenbetrieb)*

- [recommended] Neue Pläne mit `form.py plan new` anlegen und neue Reviewberichte mit dem `form.py report new`-Befehl aus dem Bundle. Bestehende Dateien ohne Marker bleiben im bisherigen Ablauf.
- [required] Ein projekteigenes Gate namens `form-strict` in `docs/process/gates.local.json` umbenennen. Die Vorlage reserviert diesen Namen.
- [recommended] `form-strict` kommt im Schattenbetrieb: Es hält fest, was es ablehnen würde, und lehnt nichts ab. `gate_modes.py status form-strict` zeigt den wirksamen Modus. Die Scharfschaltung folgt der Aktivierungsregel der Roadmap, nach dem Pilotbetrieb des kritischen Halts.
- [optional] Akzeptanzkriterien dürfen in den beschriebenen Listen- oder Tabellenformen stehen. Die Tabellenerkennung fügt Pflichten nur hinzu: Attest verlangt weiterhin für jedes Kriterium einen Nachweis, das es schon vorher verlangt hat.
- [optional] Die Wirkung von Findings mit `form.py finding effect` und die Herkunft von Kriterien mit `form.py ac meta` festhalten. Die Herkunft liegt unter `.process-work/<work>/ac-provenance.json`, das Plansiegel bleibt gültig.

*Produkt (ein aktiver Halt, alles andere im Schattenbetrieb)*

- [recommended] `risk: low`, `risk: elevated` oder `risk: critical` im Plankopf eintragen, vor der ersten Zeile, die mit `## ` beginnt. Ein Plan ohne diese Angabe verhält sich wie bisher. Ein unveränderter älterer Plan hält nie etwas an.
- [required] Kritische Arbeit wird vor main angehalten, bis der Owner sie bestätigt:
  - zwei oder drei unterschiedliche Owner-Beispiele mit erwarteten Ergebnissen festhalten;
  - jedes einem gültigen, versiegelten Kriterium mit Test zuordnen;
  - den Digest mit `owner_questions.py confirm <work> --examples` anzeigen und vom Owner bestätigen lassen.

  Train, scharfgeschalteter Train und Finish setzen das durch. Ein ungültiger oder widersprüchlicher Risikowert in einem geänderten Plan zählt als kritisch. Eine Herabstufung braucht `confirm --risk`.
- [recommended] Der Tower listet Owner-Beispiele, deren Bestätigung aussteht. Der Halt für erhöhtes Risiko läuft nur im Schattenbetrieb und zählt, was er angehalten hätte.
- [recommended] Im Wochenbericht `process_kpis.py product` Wirksamkeit, Korrektheit und Effizienz prüfen: bis zu fünf gelandete Funktionen auswählen und das Urteil des Owners erfassen.
- [optional] Projektspezifische Nachweisbefehle in `docs/process/product-evidence.json` hinterlegen. Sie laufen aus einem sauberen Checkout auf dem Integrationsstand.
- [optional] `process_kpis.py judge` zeigt Ausfüllquoten. `review_eval.py` schreibt unverblindete Kalibrierungsnachweise, die nichts entscheiden.

*Tower*

- [optional] Beim Sperren der Tower-Oberfläche werden jetzt auch die Fluss-Kennzahlen und die Statuszeilen sofort geleert. So bleibt aus der entsperrten Sitzung nichts sichtbar, bis frische Daten da sind.

**Wirkung.** Ab dem Update sammelt der Prozess die Zahlen, an denen die Roadmap gemessen wird: die Ausgangskohorte, den „Messpunkt Null“. Die Definitionen sind fest und bedeuten in jedem Projekt dasselbe. Kritische Stories erreichen main nur mit vom Owner bestätigten Beispielen. Jede andere neue Regel zeigt zuerst im Schattenbetrieb, was sie geändert hätte.

**Bekannte Einschränkungen.**
- Änderungen am Gate-Log (Regel-IDs, geprüfte Eingabe, Aufbewahrung), echte Geräteläufe und Kandidatenläufe kommen mit v2.132.
- Beobachtungen liegen lokal im Klon und monatlich vor. Ihre Abdeckung heißt `observed`, nie vollständig.
- Zielwerte aus den Daten eines Projekts sind Hypothesen für dieses Projekt, keine Vorgaben des Templates.

**Geänderte Abschnitte.**
- `scripts/process/observe_events.py`, `scripts/process/attest_codes.py`, `scripts/process/owner_touch.py`, `scripts/process/process_kpis.py`, `scripts/process/attest.py`, `scripts/process/tower.py`, `scripts/process/tower_ui.py`, `docs/process/optimization.md`, `docs/process/improvement-weekly.md`, `docs/process/modules/github-issues.md`, `.github/ISSUE_TEMPLATE/bug.md`
- `scripts/process/form.py`, `scripts/process/form_strict.py`, `scripts/process/gate_modes.py`, `scripts/process/gate_modes_core.py`, `scripts/process/gate_runner.py`, `scripts/process/pre_push.py`, `scripts/process/make_review_bundle.py`, `scripts/process/check_plan_structure.py`, `scripts/process/check_review.py`, `scripts/process/attest_evidence.py`, `.claude/commands/plan.md`, `.claude/commands/review.md`, `.agents/skills/plan/SKILL.md`, `.agents/skills/review/SKILL.md`, `.github/prompts/plan.prompt.md`, `.github/prompts/review.prompt.md`, `AGENTS.md`, `docs/process/workflow.md`
- `scripts/process/critical_hold.py`, `scripts/process/review_eval.py`, `scripts/process/train.py`, `scripts/process/finish.py`, `scripts/process/owner_questions.py`, `docs/process/tower.md`

**Update.** `template_update.py` wie gewohnt. Ein projekteigenes Gate namens `form-strict` umbenennen, falls vorhanden. Sind 25 Produkt-Issues geschlossen, die Ausgangskohorte mit `process_kpis.py cohort freeze` einfrieren.

**Details.** [docs/analysis/2026-12-11-v2.131.md](docs/analysis/2026-12-11-v2.131.md) mit den Teilen [Erfassung](docs/analysis/2026-12-11-v2.131-capture.md), [Formulare](docs/analysis/2026-12-11-v2.131-forms.md) und [Produkt](docs/analysis/2026-12-11-v2.131-product.md). Roadmap und Ausgangswerte: [docs/analysis/2026-12-10-roadmap-baseline.md](docs/analysis/2026-12-10-roadmap-baseline.md). Issues: #289, #291, #310, #316, #317, #329, #487.

## v2.130.0 — Status aus Fakten, Weiterarbeit nach Owner-Antwort und Formular-Helfer für Reviewberichte · 2026-12-10

**Warum.**
- **Status.** Ein gemergter Branch behielt seinen Arbeitsplatz, wenn sein Worker-Branch nach dem Merge auf origin gelöscht wurde. Eine `blocked`-Meldung stand im Tower, lange nachdem neuere Fakten sie überholt hatten, und brauchte keinen Grund. Nach der Antwort des Owners auf eine wartende Frage musste der Steward die Phase von Hand neu starten.
- **Formulare.** Reviewberichte und Pläne wurden von Hand geschrieben und scheiterten an Formfehlern im Attest. Eine Ablehnung sagte nicht, wie man sie behebt, und das Gate-Ereignis hielt eine pytest-Kopfzeile statt des Fehlers fest.

**Was sich ändert.**

*Status aus Fakten*


- [required] Projektskripte, die `report.py blocked` aufrufen, müssen `--class` und eine nicht leere `--note` angeben. Ältere Meldungen bleiben lesbar.
- [recommended] Die WIP-Diagnose zeigt, warum ein integrierter Branch weiter zählt. Dispatch prüft den gemeldeten Commit, alle vorhandenen lokalen Branch- und Tracking-Spitzen sowie eine von `origin` gelistete Spitze. Ein integrierter Branch kann seinen Platz nach dem Löschen auf `origin` freigeben. Eine nicht lesbare Branch-Liste von `origin`, ein aktiver Plan oder ein Commit mit `Refs #N` hält den Platz belegt. Intake zählt weiterhin ohne geprüften Integrationsstand.
- [recommended] Der Tower-Befund `stale-blocked` zeigt das Alter der Sperre, neuere Fakten und die Zuständigkeit. Die Sperre bleibt wirksam.
- [optional] Nach der Antwort auf eine eindeutig referenzierte Frage reiht der Controller dieselbe Phase erneut ein, sobald die wartende lokale Sitzung beendet ist. Vor dem Start prüft er Antwort und Meldung erneut.

*Formular-Helfer für Reviewberichte und Pläne*


- [recommended] Mit `form.py evidence set` alle Zeilen eines Akzeptanzkriteriums in einem markierten Reviewbericht ersetzen. Beim Hinzufügen oder Ersetzen einer Testreferenz prüft das Werkzeug den im Bericht festgehaltenen Head mit derselben Policy-Auswahl wie Attest. Ist der Forkpunkt nicht lesbar, gilt die Artefaktbasis.
- [recommended] Die von Attest genannte Korrektur anwenden. `form.py skip` schreibt die Begründung zur Arbeits-ID des Plans, bei Planreviews mit dem Suffix `-plan`. Mit `form.py plan qualify` Registry-Verweise im Plantext qualifizieren, die Änderung committen und das Bundle neu bauen.
- [recommended] Base und Head mit `--bundle` aus dem Review-Bundle übernehmen. Das Urteil im Bericht setzen und `attest.py --dry-run` mit denselben Argumenten und Dateien wie beim späteren Commit ausführen. Nach jeder Änderung erneut prüfen.
- [recommended] Die Formularregel oder den ersten aussagekräftigen Befund im Feld `reason` des Gate-Ereignisses nachlesen. Formularereignisse erfassen auch die betroffenen Pfade.
- [recommended] Die Korrekturrunde über Dispatch starten. Dispatch reicht den blockierenden Reviewbericht weiter, wenn genau ein eingecheckter Bericht zur Arbeits-ID und zum geprüften Stand passt (#480).

**Wirkung.** Tower und Controller handeln nach dem, was geschehen ist (gemergt, beantwortet, beendet), statt nach dem, was ein Worker zuletzt geschrieben hat, und ein Formfehler kostet einen genannten Befehl statt einer Review-Runde.

**Bekannte Einschränkungen.**
- Handgeschriebene neue Reviewberichte und Pläne werden noch nicht abgelehnt; die strenge Formularpflicht kommt in v2.131.
- Die Weiterarbeit nach einer Owner-Antwort gilt nur für lokale Sitzungen. Abgesetzte Sitzungen bleiben beim Steward (v2.132).
- Eine veraltete `blocked`-Meldung hebt eine Sperre nie von selbst auf; das tun nur Steward oder Owner.

**Geänderte Abschnitte.**
- `scripts/process/dispatch.py`, `scripts/process/tower.py`, `scripts/process/tower_ui.py`, `scripts/process/report.py`, `scripts/process/owner_questions.py`, `scripts/process/train.py`, `docs/process/tower.md` (Findings, worker protocol, dispatch), `docs/process/train.md` (where the train runs, migrate a separate train clone), `.claude/commands/tower.md`, `.agents/skills/tower/SKILL.md`
- `scripts/process/form.py`, `scripts/process/attest.py`, `scripts/process/attest_evidence.py`, `scripts/process/check_review.py`, `scripts/process/gate_runner.py`, `scripts/process/make_review_bundle.py`, `.claude/commands/execute.md`, `.claude/commands/plan.md`, `.claude/commands/report.md`, `.claude/commands/review.md`, `.agents/skills/execute/SKILL.md`, `.agents/skills/report/SKILL.md`, `.agents/skills/review/SKILL.md`, `.github/prompts/review.prompt.md`, `AGENTS.md`

**Update.** `template_update.py` wie gewohnt. Projektskripte, die `report.py blocked` aufrufen, ergänzen `--class` und `--note`.

**Details.** [docs/analysis/2026-12-10-v2.130.md](docs/analysis/2026-12-10-v2.130.md) mit den Teilen [Status](docs/analysis/2026-12-10-v2.130-status.md) und [Formulare](docs/analysis/2026-12-10-v2.130-forms.md); #480.

## v2.129.0 — Owner-Fragen mit Vetofrist, gestapelte Branches behalten ihr Review, docs-Konflikte ohne neues Review, D8 nach Plan und gerechtere Zugschuld · 2026-12-10

**Warum.**
- **Owner-Fragen.** Jede Frage an den Owner hielt ihre Sitzung an, bis der Owner antwortete, auch wenn sich die Entscheidung später umkehren ließ. Der gemessene Engpass war die Verfügbarkeit des Owners, nicht die der Sitzung.
- **Gestapelte Branches (#540).** Ein auf einen Eltern-Branch gestapelter Branch verlor sein Review, sobald der Eltern-Branch vor dem Landen rebased oder gesquasht wurde, obwohl die gelandete Änderung dieselbe war.
- **docs-Konflikte (#539).** Ein Merge-Konflikt, der nur in Text oder Bildern unter `docs/` aufgelöst wurde, kostete das Code-Review.
- **D8 (Downstream #3282).** Eine REVIEW-Zeile mit bloßer Issue-Nummer zog eine schon gemergte frühere Phase desselben Issues in die Prüfung der UI-Nachweise.
- **Zugschuld (#535).** Ein roter Zuglauf konnte einen Passagier beschuldigen, dessen Änderung den roten Test gar nicht erreicht, und das Zuglog behielt den Fehlertext nicht.

**Was sich ändert.**

*Owner-Fragen mit Vetofrist (Q)*

- [recommended] **Eine umkehrbare Owner-Frage wartet nicht mehr auf den Owner.** In Brainstorm, Plan und Execute (nicht quick) übergibt der Worker das Owner-Formular (Rahmen, Optionen mit ihrer Wirkung, Empfehlung, umkehrbar ja/nein) an `scripts/process/owner_questions.py ask --plan <plan> --file <datei>` (oder `--stdin`). Das schreibt die Frage in `## Decisions` des Plans und committet den Plan. Eine wohlgeformte Frage, die der Worker als umkehrbar erklärt, deren Text keinen Owner-Schritt und keine unumkehrbare Klasse nennt (Cap, Waiver, Exception, Release, Budget, Ziel/Umfang, Daten und Migrationen, Secrets, Kosten, Deploy, Veröffentlichung, vom Owner freigegebene Grundlage) und deren Branch keinen geschützten Pfad ändert, läuft mit der Empfehlung weiter und bekommt eine Vetofrist. Alles andere wartet wie bisher. Der Merge wartet nicht auf die Frist. `ask` urteilt mit der Policy des Projekts aus dem Haupt-Checkout, nie mit der Kopie des Branches; ist sie nicht lesbar, wartet die Frage. Wird dieselbe Frage erneut gestellt, meldet `ask` ihren Stand: Exit 3, solange sie wartet, Exit 2 (abgelehnt) nach einem Veto, Exit 0, wenn sie durchgelaufen oder beantwortet ist.
- [recommended] **Der Owner antwortet oder legt ein Veto ein über die Frage-ID.** Nur `owner_questions.py veto <id> --text "…"` und `answer <id> [--option <L>] --text "…"` (`--via session|bridge|…`) schreiben eine `owner`-Zeile mit q-ID. Eine solche Zeile zählt nie als Runden-Cap, Review-Waiver oder Owner-Entscheidung in der Attest-Evidenz.
  - Ein Veto vor dem Merge schreibt eine Rework-Zeile. Train und `finish.py` halten den Branch, und der Controller gibt die Phase an eine neue Sitzung zurück, sobald die laufende beendet ist. Ein Veto schiebt eine Sitzung nie an ihrem Plan-Review und ihren Gates vorbei nach vorn. Die Rework-Sitzung markiert die Zeile als beantwortet in der Form `DECISION NEEDED <datum> rework (answered <datum>): …`; jede andere Schreibweise gilt als fehlerhaft.
  - Ein Veto nach dem Merge legt einen lokalen Branch `owner-veto/<id>` mit einem Folgeplan an; nichts wird automatisch zurückgenommen. Ist der Folgeplan gemergt, bleibt die Entscheidung zurückgewiesen, und ein zweites Veto mit anderen Worten wird abgelehnt.
  - Ein Veto nach Ablauf der Frist wird festgehalten und mit `(late)` markiert.
  - Ein `veto` oder `answer` auf einen Plan, den der Worker gerade bearbeitet, wartet 30 s und endet dann mit Exit 4. Die Meldung sagt, dass Veto oder Antwort NICHT festgehalten wurden, und nennt den Befehl für den erneuten Versuch mit demselben `--via`.
- [recommended] **Der Tower zeigt, was auf Empfehlung entschieden wurde.** Ein neuer Abschnitt `vetoable` (Text, JSON und im LAN-View die Box „Decided on the recommendation“) listet jede durchgelaufene Frage mit ihren Optionen, der gewählten, der Frist, gemergt oder nicht, und den Befehlen. Neue Findings: `owner-veto-followup`, `owner-veto-raced`, `owner-veto-held`, `proceeded-touches-protected`.
- [recommended] **Der Controller gibt eine per Veto zurückgewiesene Phase selbst zurück.** Zwei neue Zeilen: `owner-veto.return` reiht eine zurückgewiesene Phase neu ein, sobald ihre Sitzung beendet ist. `owner-proceed.blocked` stellt eine `blocked`-Meldung des Workers einmal auf Weiterlaufen um, wenn seine einzige offene Frage eine umkehrbare Frage genau in der Schreibweise `- DECISION NEEDED <datum> owner:` ist; jede andere Schreibweise bleibt beim Steward. `dispatch.py state` und der Abschnitt `controller` im Tower zeigen, wann und warum der Steward einen zurückgewiesenen Branch hält (Akteur `steward`, Grund `owner-veto`). Ein nicht lesbarer Fakt erscheint als `unknown: <Grund>`.
- [recommended] **Der Steward bekommt für ein gehaltenes Veto einen vollständigen Befehl.** `owner-veto-held` erscheint nur, wenn der Controller die Phase nicht selbst zurückgibt: ohne Dispatch-Record, bei einer Rework-Sitzung, die mit offener Zeile endete, bei einem Record im Zustand `unknown` oder `remote` oder bei nicht lesbaren Berichten. Sein Rat (auch im Feld `command`) ist die Zeile `dispatch.py queue add`, die der Controller selbst einreihen würde, mit Tier, Branch und den Worten des Owners aus allen offenen Vetos dieser Phase. Er beginnt nur dann mit `dispatch.py stop <branch> &&`, wenn die lokale Sitzung nachweislich beendet ist. Bei einer Sitzung auf einem anderen Rechner oder einer, die noch laufen könnte, sagt er zuerst, dass sie auf ihrem Rechner gestoppt oder geprüft werden muss.
- [required] **Ein `blocked` des Stewards stoppt den Controller immer.** `owner-proceed.blocked` wandelt nur die eigene `blocked`-Meldung des Workers um: die Zeile aus dem Checkout des Branches selbst in der Phase, die Dispatch gestartet hat. Ein `report.py blocked --worker <branch>` des Stewards, eine Zeile mit dem neuen optionalen `report.py --by steward` und ältere Zeilen ohne diese Felder werden nie umgewandelt. Ohne `--by` werden Berichte genau wie bisher geschrieben. `dispatch.py stop <branch>` bleibt der feste Halt.
- [recommended] Der Tower lädt den Steward nicht mehr ein, die `rework`-Zeile eines Owner-Vetos selbst zu entscheiden; nur die Rework-Sitzung markiert sie als beantwortet. `tower.md`, `/tower` und der Antigravity-Tower-Skill sagen dasselbe.
- [optional] **Neue Policy-Schlüssel** `owner_veto_hours` (Standard 24, 1–336) und `owner_veto_words` (zusätzliche Wörter, die eine Frage immer warten lassen). Fehlende Schlüssel ändern nichts; ungültige Werte werden beim Laden abgelehnt. Der Controller liest sie aus dem Projekt-Root.
- [optional] Das Flow-Panel zählt durchgelaufene und zurückgewiesene Fragen; eine zitierte Owner-Zeile (`owner ("…")`) zählt dort jetzt als Owner-Entscheidung. Die Worker-Grants enthalten `owner_questions.py ask` für Brainstorm, Plan und Execute; `veto` und `answer` werden einem Worker nie gewährt.

*Gestapelte Branches behalten ihr Review (#540)*

- [recommended] **Ein gestapelter Branch behält sein Review, nachdem sein Eltern-Branch gelandet ist.** Eine REVIEW-Zeile einer vollen Runde, deren Basis die Spitze des Eltern-Branches ist, bleibt gültig, wenn der Eltern-Branch vor dem Landen rebased oder gesquasht wurde und die gelandete Änderung beweisbar gleich ist: gleicher kanonischer Patch-Digest eines gelandeten First-Parent-Abschnitts auf dem Remote-Tracking-Integrationsref, die Änderung ist noch da, und der reviewte Head des Kind-Branches hat den Integrationsbranch seitdem nicht gemergt. Kein Force-Push, kein neuer Branch, kein neues Review. Gate (`check_review.py`) und Train-Boarding lesen das. Ein Eltern-Branch, der zusätzliche Commits in einem Squash oder Merge gelandet hat, eine auf main geänderte oder zurückgenommene Landung, ein nur lokales `main`, ein Shallow-Clone oder gegraftete Historie werden weiter abgelehnt. `docs/process/commits.md` beschreibt die Regel.

*docs-Konflikte behalten das Review (#539)*

- [optional] **Ein Merge-Konflikt, der nur Text und Medien unter `docs/` betrifft, kostet das Code-Review nicht mehr.** Nach einem Merge von main oder einem Rebase behalten Review-Gate, `finish` und Train-Boarding das Review bei einem inhaltlichen Konflikt an Ort und Stelle in einer `docs/`-Datei eines inerten Typs (Markdown, reStructuredText, AsciiDoc, PDF, Bilder, Audio, Video). Der Push meldet das in einer Notiz, und die Gates laufen weiterhin. Weiter geprüft werden: `docs/process/**` (auch ADRs), Records, Spec-Kit-Pläne und -Specs, Registry-Dateien, jeder Konflikt mit Umbenennung, Kopie, add/add oder modify/delete, eine Datei, die nicht auf jeder Seite eine normale Datei ist, eine stehengebliebene Konfliktmarke und eine Criss-Cross-Merge-Basis. Pfade außerhalb von `docs/` brauchen wie bisher `areas.inert` auf dem Integrationsbranch.
- [recommended] **Projekte, deren `docs/` gebaut oder getestet werden, steigen aus** mit `"docs_conflict_review": true` in `docs/process/testing.local.json`. Der Schlüssel geht `areas.inert` vor und gilt auf jeder Seite. Eine kaputte oder unlesbare Konfiguration auf einer Seite schließt die Ausnahme ebenfalls aus. Den Schlüssel in einem eigenen Commit einchecken, sobald die aktualisierten Skripte auf dem Integrationsbranch liegen: ältere Skripte lehnen unbekannte Schlüssel ab.

*D8 beurteilt den reviewten Plan (Downstream #3282)*

- [required] **Eine REVIEW-Zeile mit bloßer Issue-Nummer zieht einen gemergten Geschwister-Plan nicht mehr in D8, wenn das nachweislich sicher ist.** Bei einer Tier-2+-Zeile `REVIEW work=<Issue-Nummer>`, die mehrere Pläne deklarieren, lässt `ui_evidence.py` einen schon gemergten Geschwister-Plan weg, wenn alles davon gilt: Er lag am Abzweigpunkt auf main und der Push ändert ihn nicht; ein Plan desselben Issues, den der Push ändert, wird mit echter Evidenz (kein `ui-check: n/a`) auf gleichem oder höherem Tier beurteilt; alle gepushte UI liegt in dessen Zuständigkeit laut main; und der Push bringt weder Screenshots noch einen Review-Bericht für den Geschwister-Plan. In jedem anderen Fall werden wie bisher alle passenden Pläne beurteilt (fail closed). In Projekten nichts zu tun.
- [recommended] Eine REVIEW-Zeile mit bloßer Issue-Nummer, die auf mehrere Pläne passt, wird jetzt in einem Hinweis genannt (D8 und Review-Gate). Nur Hinweise, nichts blockiert.
- [optional] Bei mehreren Plänen (Phasen) zu einem Issue besser `work=<Plan-Slug>` statt der bloßen Issue-Nummer schreiben.

*Gerechtere Zugschuld (#535)*

- [recommended] **Ein roter Zuglauf beschuldigt einen Passagier nur, wenn seine Änderung den roten Test erreicht.** Benennt die Bisektion einen Verursacher, dessen eigener Diff nachweislich keinen roten Test erreicht (laut `train_select`-Map, so wie die scharfe Auswahl sie liest), läuft er einmal allein. Allein rot: Schuld wie bisher. Allein grün: keine Schuld, er fährt mit dem nächsten Zug, und die Zugzeile führt ihn unter `unattributed`. Eine Spitze, die schon einmal ohne Schuld blieb, wird beim nächsten Mal beschuldigt. Wo die Reichweite unbekannt ist, beschuldigt der Zug genau wie bisher. Ein roter Baum wird nie gemergt. Projekte ohne `train_select` und `red_ids` sehen keine Änderung.
- [optional] **Das Zuglog behält den Fehlertext.** Jeder Zugbefehl, der nicht grün endet (auch beim Abbruch per Timeout), schreibt die letzten 200 Zeilen (höchstens 32 KiB) seiner Ausgabe ins lokale Laufprotokoll unter `<git-common-dir>/process-train/`, ohne Escape- und Steuerzeichen.

**Bekannte Einschränkungen.**
- Q: Beantwortet der Owner eine Frage, die gewartet hat (unumkehrbar), wird die Sitzung nicht automatisch fortgesetzt; der Steward reiht sie neu ein. Das folgt in v2.130.
- Q: Eine Entscheidung, deren Arbeit schon gemergt ist, kann nur per Veto zurückgewiesen, nicht bestätigt werden. Zwei Vetos in verschiedenen Phasen eines Branches ergeben zwei Befunde. Zwei gleichzeitige `veto`-Aufrufe zur selben Frage werden nicht nacheinander abgearbeitet.
- #540: Bei einer Fast-Forward-Landung zählt ein Commit, den der Eltern-Branch nach dem Abzweig des Kind-Branches bekam, als eigene spätere Landung, und der Kind-Branch behält sein Review (sein Inhalt wird weiter von der Coverage-Prüfung beurteilt). Ist der Eltern-Branch per Merge gelandet, während der Kind-Branch main schon gemergt hatte („S3“), wird weiter abgelehnt. Die Suche nach dem gelandeten Abschnitt ist begrenzt; jenseits der Grenze wird die Zeile abgelehnt. In diesen Fällen den Kind-Branch auf den Integrationsbranch rebasen.
- #539: Eine spätere Änderung an einer aufgelösten Datei in einem eigenen Commit wird von der Auflösung nicht unterschieden.
- D8: Nur das erste Leg eines Pushs oder Zuges kann eingrenzen. Ein Zugpassagier mit einer REVIEW-Zeile mit bloßer Issue-Nummer, der nicht als erster fährt, kann weiter nach der Evidenz des gemergten Geschwister-Plans gefragt werden; dort `work=<Plan-Slug>` schreiben.
- #535: Die Reichweitenregel vertraut der Auswahl-Map so weit wie die scharfe Auswahl; eine falsche Map kann ein Rot falsch zuordnen, merged es aber nie. Ein einzelner nicht erreichender Passagier, der zweimal unter Last rot ist, wird weiterhin beschuldigt.

**Wirkung.** Umkehrbare Owner-Fragen halten die Arbeit nicht mehr an; der Owner sieht sie sich an, sobald Zeit dafür ist, und kann die Arbeit trotzdem zurückschicken. Gestapelte Branches, reine docs-Konflikte und Issues mit mehreren Phasen kosten kein neues Review und keine neuen Nachweise für schon geprüfte Arbeit, und ein roter Zug nennt die Änderung, die den Test wirklich gebrochen hat.

**Geänderte Abschnitte.**
- `scripts/process/owner_questions.py` (neu), `scripts/process/dispatch.py`, `scripts/process/finish.py`, `scripts/process/tower.py`, `scripts/process/tower_ui.py`, `scripts/process/report.py`, `docs/process/tower.md`, `.claude/commands/tower.md`, `.agents/skills/tower/SKILL.md`
- `scripts/process/check_review.py`, `scripts/process/train.py`, `scripts/process/quiet.py`, `scripts/process/testing_config.py`, `scripts/process/ui_evidence.py`, `scripts/process/attest_evidence.py`, `docs/process/commits.md`, `docs/process/train.md`, `docs/process/testing.md`, `docs/process/review-checklist.md`
- `docs/process/workflow.md`, `AGENTS.md`, `.github/copilot-instructions.md`

**Update.** `template_update.py` wie gewohnt. Projekte, deren `docs/` gebaut oder getestet werden, ergänzen danach `"docs_conflict_review": true` (siehe oben).

**Details.** [docs/analysis/2026-12-09-v2.129.md](docs/analysis/2026-12-09-v2.129.md) und seine Teilpläne; #535, #539, #540.

## v2.128.0 — Eine Übergangstabelle für den Controller, Review-Freigaben über Origin, Haltegründe und ein aktivierbarer Merge-Zug · 2026-12-09

**Warum.**
- **Controller.** Die Autopilot-Kette war über Verzweigungen in `dispatch.py` verteilt. Tower und Steward konnten nicht ablesen, warum eine Sitzung an ihrer Stelle stand, und `dispatch start` ließ den Aufrufer auf die Gates warten.
- **Review-Freigaben von anderen Rechnern.** Ein auf einem anderen Rechner bestandenes Review erreichte den Merge-Zug nur, wenn jemand es als lokalen Bericht weitergab.
- **Festgehaltene Arbeit.** Bei festgehaltener Arbeit war nicht erkennbar, ob ein Formfehler, ein Infrastrukturfehler oder eine Ermessensfrage vorlag. Eine beendete Phase, die der Controller nicht weiterbewegt hatte, fiel nicht auf.
- **Merge-Zug.** Nach der Vergleichswoche aus v2.127 blieben die Stunden zwischen bestandenem Review und Merge der gemessene Engpass.

**Was sich ändert.**

*Controller (C)*

- [recommended] **Den Zustand des Controllers mit `dispatch.py state` oder `tower.py --json --section controller` ablesen.** Beide zeigen je Sitzung die ausgewählte Regel, den zuständigen Akteur und die nächste offene Prüfung aus derselben Übergangstabelle, die auch der Service-Timer verwendet. Das Verhalten bleibt unverändert. Ein unlesbarer Dispatch-Eintrag erscheint als unbekannt und hält an.
- [optional] **Einen Start mit `dispatch.py start --enqueue` einreihen.** Der Befehl hält einen einmaligen lokalen Startversuch fest und kehrt sofort zurück. Der Service-Timer oder `dispatch.py chain` startet ihn. Rückgabecode 75 steht für eine belegte Sperre. Remote-Übergaben laufen weiter im Vordergrund.
- [required] **Eine beschädigte Startwarteschlange vor der Nutzung reparieren.** Alle schreibenden Prozesse anhalten, die genannte Datei sichern und reparieren, dann mit `dispatch.py state --json` prüfen. Einen angehaltenen oder unklaren Startversuch vor dem Entfernen und erneuten Einreihen abgleichen.

*Review-Freigaben über Origin (O)*

- [recommended] **Den vollständigen Code-REVIEW-Pass im Tier des Plans veröffentlichen.** Ein Branch, der schon im Checkout des Zuges liegt und einen eigenen aktiven Plan mit erledigten Aufgaben hat, kann mit dieser veröffentlichten Freigabe ohne lokalen `review-pass`-Bericht einsteigen. Vor der Landung prüft der Zug den veröffentlichten Stand und die Berichte erneut. Hat sich etwas geändert, hält er an.
- [required] **Phasenergebnisse und Sperren weiter wie gewohnt melden.** Der Controller schließt Phasen weiterhin anhand dieser Berichte ab.

*Haltegründe und Alarm (B)*

- [recommended] **Grund und Zuständigkeit festgehaltener Arbeit mit `tower.py --json` oder in der Controller-Sicht ablesen.** Befunde zu festgehaltener Arbeit nennen eine Grundklasse (`form`, `infra`, `judgement`, `unknown`) und den Handelnden (`controller` oder `steward`). Die Textansicht zeigt die Zeile `held` mit ihrer Ursache. Einen vom Runner bestätigten blockierenden Abbruch wiederholt der Service-Timer einmal am selben Commit.
- [required] **Einen unterbrochenen oder ausgeschöpften Gate-Versuch nur bei pausiertem Service-Timer wieder aufnehmen.** Siehe Update.
- [optional] **Den Alarm für festgehaltene Arbeit einstellen.** Der Tower markiert eine lokale Sitzung, deren Phase beendet ist oder sich nicht prüfen lässt, sobald ihr Bericht vier Stunden alt ist. Einstellbar über `hold_alarm_minutes`, `PROCESS_HOLD_ALARM_MINUTES` oder `--hold-alarm-minutes`.

*Aktivierbarer Merge-Zug (A)*

- [optional] **Den Zug nach der Vergleichswoche mit `train.py arm --why "<Grund>"` aktivieren.** Voraussetzungen sind Vergleiche über sieben Tage an sieben UTC-Daten, genau ein direkter Origin-Endpunkt, `main` oder `master` und kein Preboard. Für die Abfahrt braucht es zusätzlich den Guard des Moduls `git_hooks` und eine eingecheckte `merge_suite`. Der Abfahrtszweig (`service_tick.py --leg depart`) nimmt einen Branch mit unabhängiger, attestierter Freigabe genau an seinem geprüften Commit, führt in einem eigenen Staging-Checkout frische Gates und eine vollständige Merge-Suite aus und pusht mit Lease auf die Basis. Änderungen an Migrationen, Daten und Geheimnissen werden über die gesamte Historie zurückgehalten. Die Bereitstellung bleibt Sache des Owners. `train.py arm --status` und `train.py disarm` prüfen und widerrufen die Aktivierung. Der Tower zeigt `train-armed` und `train-arm-unknown`. Ohne Aktivierung ändert sich nichts.

**Bekannte Einschränkungen.**
- Nach einer erfolgreichen automatischen Abfahrt wird kein `done`-Bericht geschrieben. Der Vier-Stunden-Alarm kann daher bei einer bereits gemergten Sitzung auslösen (nur bei aktiviertem Zug).
- Formfehler gehen noch nicht automatisch an ihren Verfasser zurück. Der Steward meldet sie über `dispatch.py say` (Plan) oder übergibt den Review-Bericht per `--ref` (Code). Das folgt in v2.129.
- Phasenenden stammen weiter aus den Berichten der Worker und werden nicht aus Origin abgeleitet. Die Attest-Angaben werden nicht aus dem Dispatch-Eintrag übernommen. Der Einstieg über eine veröffentlichte Freigabe gilt nur für einen eigenen aktiven Plan.
- Der aktivierte Zug nimmt je Abfahrt einen lokalen Branch mit. Mehrere Branches je Abfahrt, Preboard-Prüfungen und Branches nur auf Origin laufen über den manuellen Zug. Einen eigenen Klon für den Zug gibt es nicht. Ein zurückgehaltenes Angebot wird bei jedem Tick erneut angeboten und wieder zurückgehalten, ohne abzufahren.
- Der Alarm gilt nur für lokale Dispatch-Sitzungen. Ein `dispatch.py chain` im Vordergrund bei fehlendem Worktree überspringt die Gates weiterhin, wie schon vor diesem Release.
- Remote-Übergaben, eine strengere Bereinigung vor der Kette und strengere Prüfungen älterer Felder in Dispatch-Einträgen bleiben unverändert.

**Wirkung.** Die regelbasierten Schritte stehen in einer Tabelle, die der Controller ausführt und Steward und Tower lesen, und ein Start lässt sich einreihen, statt auf die Gates zu warten. Reviews von anderen Rechnern erreichen den Zug selbstständig, festgehaltene Arbeit nennt den Zuständigen, und ein Projekt mit aktiviertem Zug kann einen geprüften Branch ohne manuelle Abfahrt mergen.

**Geänderte Abschnitte.**
- `docs/process/tower.md`, `.claude/commands/tower.md`, `.agents/skills/tower/SKILL.md`, `scripts/process/dispatch.py`, `scripts/process/tower.py`
- `docs/process/train.md`, `scripts/process/train.py`, `scripts/process/service_tick.py`, `scripts/process/pre_push.py`, `scripts/process/report.py`, `scripts/process/check_review.py`
- `scripts/process/blocked.py`

**Update.** `template_update.py` wie gewohnt.

- Ein Overlay, das sich auf die Überschrift „Project step for a systemd user timer“ der Tower-Anleitung bezieht, muss die neue Überschrift „Project step for systemd user timers“ verwenden.
- Vor der Wiederaufnahme eines unterbrochenen oder ausgeschöpften Gate-Versuchs den Service-Timer pausieren, den laufenden Tick beenden lassen und prüfen, dass der frühere Runner beendet ist. Den Checkout reparieren und mit vorhandenem Runner im Vordergrund `dispatch.py chain` für ein frisches Urteil ausführen.
- Zum Aktivieren des Zuges den Abfahrtsdienst mit Timer aus der Tower-Anleitung (`process-train-PROJECT` auf `--leg depart`) einrichten und `PROCESS_TRAIN_HOME` in beiden Units setzen. `train.py arm --why "<Grund>"` mit Zustimmung des Owners in einem Terminal im Checkout des Zuges ausführen und mit `arm --status` prüfen. Geerbte Git-Repository-Variablen wie `GIT_ALTERNATE_OBJECT_DIRECTORIES` für den Dienst entfernen. Ein abgelehnter Versuch hinterlässt seinen Checkout und die Ref `train/armed-<stamp>`. Beides entfernen und den Branch mit dem manuellen Zug mergen.

Details: [Plan](docs/analysis/2026-12-08-v2.128.md) mit den Teilen [Controller](docs/analysis/2026-12-08-v2.128-core.md), [Review-Freigaben über Origin](docs/analysis/2026-12-08-v2.128-origin.md), [Haltegründe](docs/analysis/2026-12-08-v2.128-blocked.md) und [aktivierbarer Merge-Zug](docs/analysis/2026-12-08-v2.128-arm.md).

## v2.127.0 — Geprüfte Formate, Zugvergleiche, Testauswahl und Zeit bis zur Produktion · 2026-12-08

**Warum.**
- **Formate für Pläne und Reviews.** Fehler in von Hand geschriebenen Akzeptanzkriterien und Berichtsköpfen fielen mitunter erst spät auf. Eine projektspezifische Kopie einer Prüfung konnte zu einem anderen Ergebnis kommen als die Prüfung der Vorlage.
- **Dispatch und Merge-Zug.** Der Autopilot brauchte eine Sitzung oder einen manuellen Start. Projekte konnten nicht nachvollziehen, wann ein automatischer Zug abgefahren wäre.
- **Testauswahl.** Läufe im Schattenmodus zeigten, wo sich Tests einsparen ließen. Der manuelle Zug führte weiterhin seine üblichen vollständigen Tests aus.
- **Zeit bis zur Produktion.** Aus dem Merge ging nicht hervor, wann eine Änderung in Produktion ankam oder wo sie auf dem Weg dorthin gewartet hatte.

**Was sich ändert.**

*Formate für Pläne und Reviews*

- [recommended] **Akzeptanzkriterien, Nachweise und Berichtsköpfe mit `form.py` schreiben.** Das Werkzeug vergibt Kennungen in einem versiegelten Kriterienblock, erzeugt Berichtsköpfe aus dem Review-Paket und prüft Änderungen am Review-Urteil. Ein bloßer AC-Verweis im Fließtext zählt nicht mehr als Kriterium. Mit dem Git-Hooks-Modul prüft `form-check` beim Commit die vorgemerkten Fassungen geänderter Pläne und Berichte. Für jede Regel gibt es eine gemeinsame Prüfung. Die Vorlagenprüfung `feature-registry` läuft über den Gate-Runner. Bestehende Pläne und Berichte im alten Format bleiben lesbar.
- [required] **Eine lokale Überschreibung von `feature-registry` unter einem eigenen Gate-Namen eintragen.** Der Gate-Runner reserviert `feature-registry` für die Prüfung der Vorlage.

*Timer für den Autopiloten*

- [optional] **Den Autopiloten mit einem systemd-Benutzertimer ausführen.** Bei jeder Auslösung führt der Oneshot-Dienst das bestehende `dispatch.py autopilot` aus. Ist `PROCESS_TRAIN_HOME` gesetzt, folgt `train.py depart` im vorhandenen Checkout des Zuges. Rückgabecode 75 steht für eine belegte Sperre. Fehler sind im Status der Unit und im Systemjournal sichtbar.

*Vergleichswoche für den Merge-Zug*

- [optional] **Eine Woche lang Vergleiche parallel zu manuellen Abfahrten sammeln.** `train.py depart` und Angebote nach einem bestätigten erfolgreichen Review protokollieren, ob der Zug abgefahren wäre, welche Branches infrage kämen, welche wegen Änderungen an Migrationen, Daten oder Geheimnissen zurückgehalten würden und ob Schwellenwerte oder belegte Test-Lanes die Abfahrt verzögerten. Der Vergleich fügt keine Änderungen zum Git-Index hinzu, führt keinen Merge, Push oder Deploy aus und liefert keine Nachweise für Gates. Wird ein Vergleich nach bestandenem Review abgelehnt, erscheint ein Hinweis auf stderr. Dispatch schließt die Phase regulär ab (L-Z4). Die Aktivierung automatischer Abfahrten ist nach der Vergleichswoche für v2.128 vorgesehen.

*Aktivierbare Testauswahl*

- [optional] **Die Testauswahl für den bestehenden manuellen Zug einschalten.** Sie greift nur bei `train.py run --push` über den eigenständigen Push-Guard. Mit `test_select.py arm --without-evidence --why "<Grund>"` die ausdrückliche Zustimmung festhalten, mit `arm --status` die Aktivierung und den Nachweis des vollständigen Testlaufs prüfen und mit `disarm` die Auswahl lokal abschalten. Der vollständige Nachtlauf dient als Absicherung. Schlägt er bei aktivierter Auswahl fehl, markiert der Tower die verdächtigen Commits. Der nächste Zug mit testpflichtigen Änderungen führt die gesamte Testsuite aus. Ein neuer erfolgreicher Volllauf nachts oder im Zug gibt die Testauswahl wieder frei.

*Zeit bis zur Produktion*

- [recommended] **Im Tower die Ansicht „Work to production“ öffnen oder `tower.py --flow` ausführen.** Die Ansicht zeigt Median und 90. Perzentil (p90) vom Arbeitsbeginn bis zur Produktion, Wartezeiten bei der Übergabe nach Planung und Push sowie die Zeit von Main bis zur Produktion. Sie kennzeichnet Schätzwerte aus Git und übernimmt beobachtete Produktionszeitpunkte aus `deploy_record.py`. Zur Kontrolle zeigt sie Rücknahmen und dokumentierte Nacharbeit, die Zahl der Owner-Entscheidungen und den erfassten Token-Aufwand. Die Schattenzähler erfassen ausgelassene Tier-2-Planreviews und Reviews nach dem Merge. Die Kennzahlen fließen in keine Gate-Entscheidung ein.

**Nicht in diesem Release.** Starts ohne Warten auf Prüfungen, ein Laufprotokoll für den Dienst, Alarme für festgefahrene Arbeit, die Reparatur von Abhängigkeiten, ein eigens eingerichteter Checkout für den Zug, automatische Abfahrten, das Aufnehmen von Branches von anderen Rechnern und automatische Nachprüfungen von Pushes, die den Zug umgehen.

**Wirkung.** Formfehler fallen beim Commit auf. Projekte können Daten für automatische Abfahrten sammeln, geeignete manuelle Zugläufe mit einer Testauswahl und vollständigem Nachtlauf verkürzen und Wartezeiten auf dem Weg in die Produktion erkennen.

**Geänderte Abschnitte.**
- `docs/process/journal-state-plans.md`, `docs/process/review-checklist.md`, `docs/process/modules/feature-registry.md`, `docs/process/modules/git-hooks.md`, `scripts/process/form.py`
- `docs/process/tower.md` (Findings, worker protocol, dispatch), `docs/process/train.md` (where the train runs, migrate a separate train clone), `scripts/process/service_tick.py`, `scripts/process/train.py`
- `docs/process/testing.md`, `scripts/process/test_select.py`
- `docs/process/modules/telemetry.md`, `docs/process/optimization.md`, `scripts/process/deploy_record.py`, `scripts/process/process_kpis.py`

**Update.** `template_update.py` wie gewohnt.

- Falls ein lokales Gate `feature-registry` ersetzt, die zusätzliche Projektprüfung unter einem eigenen Gate-Namen eintragen und die Projektanleitungen auf den Gate-Runner der Vorlage verweisen lassen. Den bisherigen Verlauf der Gate-Modi beibehalten. Die Registrierung mit `gate_runner.py --list` und die wirksamen Modi mit `gate_modes.py status` prüfen. Gewünschte Modusänderungen unter dem jeweiligen Namen festhalten. Bei eigener Pre-Commit-Konfiguration den Eintrag `form-check` übernehmen, den Pre-Commit-Hook installieren und mit `pre-commit run form-check` an den vorgesehenen vorgemerkten Dateien prüfen.
- Für den Autopiloten Timer und Oneshot-Dienst aus der Tower-Anleitung unter dem Dispatch-Benutzer auf dem Dispatch-Host einrichten. Die Pfade zum Controller und `PATH` setzen. Für die Vergleichswoche muss `PROCESS_TRAIN_HOME` auf den vorhandenen Integrationscheckout mit demselben gemeinsamen Git-Verzeichnis wie der Controller zeigen. Auf reinen Dispatch-Hosts die Variable entfernen. `SuccessExitStatus=75` übernehmen. Units prüfen und neu laden, einen Lauf im Leerlauf samt neuem Vergleichseintrag prüfen und den Timer aktivieren. Den Zeitplan, den Dienststatus und das Journal kontrollieren. Die Einträge eine Woche lang mit dem manuellen Betrieb vergleichen und danach den Vergleichszeitplan abschalten.
- Für die Testauswahl zuerst Main und alle Checkouts für Zug und Gates aktualisieren. `train_select` in `docs/process/testing.local.json` getrennt vom Vorlagenupdate einchecken. Die geeigneten Stacks in `select_stacks`, die Pfadmuster mit festem, versioniertem Präfix in `full_paths` und alle Stufen der vollständigen Suite in `full_stages` angeben. `merge_suite` und `merge_scope` konfigurieren, die Stufenliste und Zeitmarken von der Suite schreiben lassen und geeignete Testrezepte über `test_select.py exec` ausführen. Den eigenständigen Push-Guard per `install_hooks.py` im vorhandenen Zug-Checkout installieren. Dort `test_select.py nightly` einplanen und `nightly --status` prüfen. Auch den Tower auf diesen Checkout richten. Sobald der Schlüssel im Integrationsbranch steht, mit ausdrücklicher Zustimmung des Owners aktivieren und mit `arm --status` prüfen. `shadow-report` zeigt die verfügbaren Beobachtungen. Nur Commits bereitstellen, die ein erfolgreicher Volllauf abdeckt.
- Bei aktiviertem Telemetriemodul zuerst den derzeit bereitgestellten Commit erfassen, sofern er bekannt ist. Nach jeder erfolgreichen Produktionsbereitstellung `uv run scripts/process/deploy_record.py add --commit "<bereitgestellter SHA>"` ausführen. Ohne anfänglichen Eintrag bildet der erste erfasste Erfolg die Ausgangsbasis. Mit `deploy_record.py last` im selben gemeinsamen Git-Verzeichnis prüfen, das der Tower liest. Aufzeichnungsfehler unabhängig vom Ergebnis der Bereitstellung als Warnung melden. Projekte ohne Bereitstellungsschritt können im Mandat `"deploy": false` setzen und die Zeit bis Main auswerten.

Details: [Plan](docs/analysis/2026-12-08-v2.127.md) mit den Teilen [Formate für Pläne und Reviews](docs/analysis/2026-12-08-v2.127-form.md), [Timer für den Autopiloten](docs/analysis/2026-12-08-v2.127-service.md), [Zugvergleich](docs/analysis/2026-12-08-v2.127-train.md), [Testauswahl](docs/analysis/2026-12-08-v2.127-selection.md) und [Zeit bis zur Produktion](docs/analysis/2026-12-08-v2.127-measure.md).

## v2.126.0 — Umbrella-Pakete, gezieltere Reviews und ein Prozess-Risikoregister · 2026-12-07

**Warum.**
- **Umbrella-Pakete (#494).** Wenn parallele Änderungen Dateien oder eine Schnittstelle gemeinsam nutzten, musste der Lead von Hand koordinieren, welcher Branch welche Dateien ändern und welcher Teil zuerst integriert werden durfte.
- **Review-Regeln (#486).** Planreviews konnten sich wegen Befunden im Kreis drehen, die sich als Restrisiken festhalten ließen. Schon eine kleine Korrektur nach einem bestandenen Tier-2-Review konnte eine erneute Prüfung des ganzen Branches auslösen.
- **Prozess-Risikoregister.** Akzeptierte Risiken lagen verstreut in archivierten Plänen und Review-Berichten. Bei Änderungen an denselben Dateien oder vor einer Bereitstellung waren sie leicht zu übersehen.

**Was sich ändert.**

*Umbrella-Pakete (#494)*

- [optional] **Ein Umbrella-Paket auf dem Integrationsbranch registrieren.** Jeder Teil erhält ein eigenes Issue, einen eigenen Branch, einen eigenen Plan und festgelegte Dateipfade. Beim Start mit `dispatch.py start` die Optionen `--umbrella <stem> --part <id>` angeben. Push und Finish prüfen offene Reservierungen. `finish.py --apply` integriert jeden Teil einzeln. Sobald alle Teile geschlossen sind, archiviert der Lead das Paket in einem eigenen Finish-Lauf.
- [optional] **Teilstatus, aufgezeichnete Review-Runden und lokale Laufzeit im Tower-Abschnitt `umbrellas` ansehen.** Dispatch und Tower lesen die eingecheckten Regeln des Integrationsbranches auch aus einem Arbeitsbranch. Mit `rounds=` lässt sich festlegen, ab wie vielen blockierenden Code-Review-Runden der lokale Dispatch stoppt. Auch ein Probelauf prüft den Startcommit. Wenn fehlerhafte Markdown-Codeblöcke Deklarationen verdecken, brechen die betroffenen Prüfungen ab.

*Review-Regeln (#486)*

- [required] **Die Leseskripte in allen Checkouts für Gates, den Merge-Zug und Worker aktualisieren, bevor `attest.py --plan-review` Blockeinträge mit `phase=plan` schreibt.** Bestehende Einträge brauchen keine Migration.
- [recommended] **Die gemeinsame Blocker-Skala und die Übergabe durch den Steward nutzen.** Zwei qualifizierte Blockrunden an unterschiedlichen geprüften Commits desselben aktiven Plans der Stufe 2 oder 3 beenden dessen erste Review-Phase. Die eingecheckte Überarbeitung kann ohne Entscheidung des Owners die üblichen Planprüfungen durchlaufen. Code-Review und Integrationstests bleiben erforderlich.
- [recommended] **Für geeigneten Produktcode der Stufe 2 einen unabhängigen Bericht und ein passendes lokales Zertifikat der Merge-Testsuite verwenden.** Beim Code-Review gehören `ROOT-CAUSE` und Nachweise für die Testklassen standardmäßig zu Stufe 3 und Gate-Code.
- [recommended] **Eine geeignete Korrektur der Stufe 2 als Delta prüfen.** Ein Reviewer aus einer anderen Modellfamilie kann gegenüber dem letzten bestandenen Review des gesamten Branches insgesamt bis zu 50 hinzugefügte und gelöschte Zeilen prüfen. Der Berichtskopf muss beide Commits nennen, und das Zertifikat der Merge-Testsuite muss zum korrigierten Stand passen. Änderungen etwa an Gate-Code oder Eingaben der Testsuite sowie jede weitere Änderung nach einem bestandenen Delta-Review erfordern ein vollständiges Review.
- [optional] **Verbleibende Befunde mit stabilen Kürzeln, Pfaden in Backticks und passenden Tags versehen.** Restrisiken bleiben im Plan oder in den Review-Unterlagen. Für einen bereits auf der Hauptlinie vorhandenen Korrektheits- oder Sicherheitsfehler gilt weiterhin das übliche Issue-Verfahren.

*Prozess-Risikoregister*

- [recommended] **Offene Risiken bei der Arbeits- und Bereitstellungsplanung prüfen.** Das Register zeigt Restrisiken, dokumentierte Abweichungen und akzeptierte Befunde aus integrierten Unterlagen im Execute-Brief, im CLI- und Browser-Tower sowie in der auf den Integrationsstand bezogenen Vorschau von `train.py plan`. Die Vorschau vor der Bereitstellung an den Owner weitergeben. `tidy.py` bewahrt Risiko- und Abschlussvermerke auf.

*Prozessartefakte*

- [optional] **Die Analyse zur Auslagerung großer Prozessartefakte aus dem Produkt-Repository lesen.** Dieses Release enthält dazu nur die Analyse. Das Verhalten ändert sich nicht. Die Umsetzung ist für ein späteres Release vorgesehen.

**Wirkung.** Zusammengehörige Teile lassen sich unter gemeinsamen Regeln für die Dateipfade einzeln integrieren. Der Review-Aufwand richtet sich nach dem Risiko der Änderung. Akzeptierte Risiken sind sichtbar, wenn betroffene Dateien erneut geändert werden oder eine Bereitstellung ansteht.

**Geänderte Abschnitte.**
- `docs/process/umbrella.md`, `docs/process/tower.md`, `scripts/process/umbrella.py`
- `docs/process/verification-independence.md` („What blocks, and when the rounds stop“ und „Tier 2 post-pass delta“), `docs/process/refute.md`, `scripts/process/attest.py`
- `docs/process/risks.md`, `scripts/process/risks.py`, `tidy.py`, `train.py`

**Update.** `template_update.py` wie gewohnt. Erst nach der oben genannten Aktualisierung der Leseskripte Blockeinträge mit der neuen Phasenmarkierung schreiben. Das Risikoregister braucht keine Projektkonfiguration. Projekte, die Umbrella-Pakete nutzen möchten, integrieren das erste Paket von einem eigenen Lead-Branch mit `finish.py --apply` in den Standardbranch von `origin`.

Details: [Plan](docs/analysis/2026-12-07-v2.126.md) mit den Teilen [Umbrella-Pakete](docs/analysis/2026-12-07-v2.126-umbrella.md), [Review-Regeln](docs/analysis/2026-12-07-v2.126-calib.md), [Risikoregister](docs/analysis/2026-12-07-v2.126-register.md) und [Analyse der Prozessartefakte](docs/analysis/2026-12-07-v2.126-analysis.md).

## v2.125.0 — Live-Ausprobieren, eine Frontend-Lane und gezielte Push-Tests auf der Remote-Lane · 2026-12-07

**Warum.**
- **Live-Ausprobieren und Frontend-Lane (#528).** Eine kleine Änderung an Schrift oder Layout konnte bis zur Integration Stunden dauern, obwohl der Owner sie in Sekunden beurteilen konnte und das Backend unverändert blieb.
- **Gezielte Push-Tests auf der Remote-Lane (#512).** Unter hoher lokaler Last konnten die gezielten Tests beim Push eines Arbeitsbranches wiederholt in eine Zeitüberschreitung laufen, obwohl ein entfernter Testrechner zur Verfügung stand.

**Was sich ändert.**

*Live-Ausprobieren (#528)*

- [optional] **Frontend-Änderungen in der laufenden Vorschau ausprobieren.** Ein Kurzplan mit Tier 1 hält den Auftrag fest. Mit einem Git-Stash lässt sich zwischen Vorher und Jetzt wechseln. Gibt der Owner die Änderung frei, werden Frontend-Änderung und Bildbelege zusammen eingecheckt. Anschließend wird die Live-Abnahme im Kurzplan festgehalten.
- [recommended] **Den eingecheckten Eintrag mit `live.py accept --check --show-frontend-lane` prüfen.** Die zusätzliche Zeile meldet, ob Pfade und Konfiguration zur Lane passen. Andernfalls gilt der reguläre Weg mit der für die Änderung nötigen Risikostufe, etwa Tier 2 bei gemeinsam genutzten Design-Tokens.

*Frontend-Lane (#528)*

- [optional] **`frontend_lane` für reine Frontend-Änderungen einschalten.** Produktänderungen bleiben in den deklarierten Frontend-Pfaden. API-Vertrag, Abhängigkeiten sowie deren Manifeste und Sperrdateien bleiben unverändert. Pfade für Authentifizierung, Berechtigungsprüfungen und die direkte Ausgabe von Roh-HTML sind auszuschließen.
- [required] **Die Live-Abnahme des Owners (`LIVE-ACCEPT`) und ein bestandenes schnelles Gemini-Code-Review festhalten.** Der Tier-1-Kurzplan bleibt aktiv und die ursprüngliche Commit-Kette erhalten. Die Lane prüft die deklarierten Vorher- und Nachher-Bilder, verweigert die Aufnahme bei verschobener Basis und archiviert den Kurzplan im Staging-Merge.
- [recommended] **`train.py run --frontend-lane` nimmt einen geeigneten Branch mit.** Der Zug führt Build, Typprüfungen und Frontend-Tests aus. Mit `--push` veröffentlicht er über den installierten Push-Hook. Für die exakt geprüfte Aktualisierung des Integrationsbranches führt der Hook die Gates aus und startet die Frontend-Suite erneut, ohne Prüfvermerke oder Zertifikate zu lesen oder zu schreiben. Die Bereitstellung bleibt Aufgabe des Projekts.

*Gezielte Push-Tests auf der Remote-Lane (#512)*

- [optional] **Mit `"scoped_lane": "full"` laufen gezielte Tests beim Push eines Arbeitsbranches in der entfernten `full`-Warteschlange.** Der Push-Hook übergibt den ausgewählten Befehl und den gepushten Commit mit `--expect-head` an `lane.py run`. Dieser Testlauf umgeht Prüfvermerke und Zertifikate.
- [recommended] **Bei Exitcode 75 dem Hinweis des Push-Hooks folgen.** Mit `lane.py status` und `lane.py doctor --lane full` den Zustand prüfen und den Push wiederholen oder mit `PROCESS_LANE_HERE=1` die regulären Prüfungen lokal ausführen.

**Wirkung.** Der Owner kann eine kleine Frontend-Änderung in der Vorschau vergleichen und freigeben. Geeignete Änderungen lassen sich nach den Frontend-Prüfungen integrieren und pushen. Projekte mit einer unterstützten Remote-Warteschlange können gezielte Push-Tests auf den Testrechner verlagern.

**Geänderte Abschnitte.**
- `docs/process/modules/live-preview.md` (Try-out round), `scripts/process/live.py`
- `docs/process/train.md` (Frontend lane), `docs/process/testing.md`, `scripts/process/frontend_lane.py`, `train.py`, `testing_config.py`
- `docs/process/testing.md` (Scoped branch pushes on remote `full`), `scripts/process/pre_push.py`, `lane.py`

**Update.** `template_update.py` wie gewohnt. Neue Projektkonfiguration in einem eigenen Commit einchecken, sobald die aktualisierten Skripte auf dem Integrationsbranch und in allen Zug- und Prüf-Checkouts vorliegen, die sie lesen.

**Migration.**
- [required] **Bei Nutzung der Frontend-Lane** `ui_live_acceptance: true` und die `frontend_lane`-Konfiguration in `docs/process/testing.local.json` einchecken. Pfadgrenzen, Ansichts-IDs und den Befehl für die Suite festlegen. Vor dem ersten Lauf mit `--push` den Push-Hook des Projekts installieren.
- [required] **Bei Nutzung der gezielten Remote-Tests** dieselbe unterstützte Remote-Warteschlange `full` wie für den Zug einrichten und mit `lane.py doctor --lane full` prüfen. Die Aktivierung und spätere Änderungen an der Konfiguration mit `PROCESS_LANE_HERE=1` pushen und integrieren, bevor Arbeitsbranches die Remote-Lane nutzen.

Details: [Plan](docs/analysis/2026-12-06-v2.125.md) mit den Teilen [Live-Ausprobieren](docs/analysis/2026-12-06-v2.125-tryout.md), [Frontend-Lane](docs/analysis/2026-12-06-v2.125-lane.md) und [gezielte Remote-Tests](docs/analysis/2026-12-06-v2.125-remote.md).

## v2.124.0 — Ein gemeinsames Melderegister für den Merge-Zug, Live-Abnahme über Integrationsmerges hinweg und überwachte Live-Vorschauen · 2026-12-06

**Warum.**
- **Melderegister des Zugs (#509).** Ein Zug in einem separaten Klon konnte Worker-Berichte, Sperren und Freigaben aus dem Haupt-Checkout übersehen.
- **Live-Abnahme (#520, Teil 1).** Das Zusammenführen mit dem Integrationsbranch konnte die Abnahme des Owners ungültig machen, obwohl er genau dieselbe Oberfläche gesehen hätte.
- **Live-Vorschau (#522).** Start und Stopp der Live-Vorschau, die Prüfung der erreichbaren Ports und die Einhaltung der Frist waren Handarbeit.
- **Gezielte Testauswahl (#503).** `ignore = all` in `.gitmodules` konnte einen geänderten Submodul-Commit vor der lokalen Testauswahl verbergen.

**Was sich ändert.**

*Arbeitsverzeichnis des Zugs (#509)*

- [recommended] **Ein eigener Zug läuft in einem verknüpften Git-Arbeitsverzeichnis des Haupt-Checkouts.** Es hält den Integrationsbranch und teilt Melderegister, Zug-Lock und Zug-Verlauf mit dem Haupt-Checkout.
- [required] **Das verknüpfte Arbeitsverzeichnis des Zugs muss in Git gesperrt sein.** Der Zug verweigert auch das Räumen oder Wiederverwenden eines temporären Arbeitsverzeichnisses, dessen Zugehörigkeit er nicht prüfen kann.
- [optional] **`"train_worktree": true` schreibt ein gesperrtes, verknüpftes Arbeitsverzeichnis vor.** Der Zug liest die Einstellung aus dem eingecheckten Stand an `HEAD`.

*Live-Abnahme und Live-Vorschau (#520, #522)*

- [recommended] **Eine Live-Abnahme kann beim Zusammenführen mit dem Integrationsbranch gültig bleiben.** An beiden Abzweigpunkten muss dieselbe eingecheckte UI-Konfiguration mit aktivierter Live-Abnahme gelten, UI-Dateien und bewertete Nachher-Bilder müssen bytegleich und reguläre Dateien sein, und im ursprünglichen Review-Bereich darf kein Usability-Veto offen sein. Geänderte symbolische Links oder Submodul-Verweise machen den Eintrag auch dann ungültig, wenn Git Submoduländerungen laut Konfiguration ignoriert.
- [optional] **Das Modul `live_preview` kann unter Linux einen Entwicklungsprozess überwachen.** Es prüft synthetische Daten, Produktionsports und Einstellungen zur Anmeldung, überwacht offene TCP-Ports und beendet den Lauf auf Anfrage oder zum Fristende. Umfangreiche Tests warten während der Vorschau, sofern sie denselben Lock der lokalen `full`-Lane verwenden. Manueller Start und Stopp bleiben der Standard.

*Gezielte Testauswahl (#503)*

- [recommended] **Die lokale Testauswahl erkennt geänderte Submodul-Commits** auch bei `ignore = all`. Über die konfigurierte Pfadzuordnung kann sie die für das Submodul zuständigen Tests auswählen.

**Wirkung.** Zug und Steward sehen dieselben Sperren und Freigaben. Bleiben Oberfläche und Bildbelege beim Zusammenführen unverändert, kann dem Owner eine erneute Live-Prüfung erspart bleiben. Eine überwachte Vorschau kann den Testplatz am Ende des Live-Zeitfensters wieder freigeben.

**Geänderte Abschnitte.**
- `docs/process/train.md` (Einleitung, Boarding — computed, never claimed, The run, neu: Where the train runs), `scripts/process/train.py`, `testing_config.py`
- `docs/process/modules/live-preview.md` (What it ships, Before, Supervised start, Stop, Final checklist, Opt-in and daily check), `docs/process/live-preview.example.json`, `scripts/process/ui_evidence.py`, `live.py`, `live_supervise.py`, `lane.py`
- `scripts/process/check_review.py` (Pfade für die gezielte Testauswahl)

**Update.** `template_update.py` wie gewohnt. Neue Projektkonfiguration in einem eigenen Commit einchecken, sobald die aktualisierten Skripte auf dem Integrationsbranch und in allen Zug- und Prüf-Checkouts vorliegen, die sie lesen.

**Migration.**
- [recommended] **Für einen Zug im separaten Klon:** den [Umzug](template/docs/process/train.md#migrate-a-separate-train-clone) mit dem Steward durchführen. Alte Startmechanismen abschalten, die Commits gesperrter Branches übernehmen und aktive Sperren neu eintragen. Danach den alten Klon beiseitelegen und die Startmechanismen auf das gesperrte Arbeitsverzeichnis umstellen. Vor dem Wiedereinschalten die Sperren im Haupt-Checkout abgleichen und die dokumentierte Umzugsprüfung ausführen. Mit einem aufnahmebereiten Branch muss `uv run scripts/process/train.py run --dry-run --force` eine Probefahrt ankündigen.
- [required] **Für einen Zug, der bereits in einem verknüpften Arbeitsverzeichnis läuft:** Falls es noch ungesperrt ist, `git worktree lock <train-path>` ausführen. `git worktree list --porcelain` muss für diesen Pfad `locked` anzeigen.
- [required] **Bei Nutzung der Überwachung:** Die Konfiguration für einen einzelnen Prozess und eine unterstützte lokale `full`-Lane auf dem Integrationsbranch einchecken. `git fetch origin` ausführen, den Arbeitsbranch aktualisieren und vor dem ersten Start `uv run scripts/process/live.py preflight` ausführen. Den ausgegebenen Lane-Lock mit dem Lock der zertifizierenden Testläufe abgleichen. Einen Lauf mit Status `unresolved` auf Reste prüfen und seinen Zustand erst danach von Hand freigeben.
- [recommended] **Bei überwachten Läufen:** Die ausgegebene Lauf-ID für `uv run scripts/process/live.py stop <run_id>` aufbewahren. Mit `uv run scripts/process/live.py status` lässt sich der Zustand prüfen.

Details: [Plan](docs/analysis/2026-12-05-v2.124.md) mit den Teilen [Melderegister](docs/analysis/2026-12-05-v2.124-ledger.md), [Abnahme](docs/analysis/2026-12-05-v2.124-accept.md), [Überwachung](docs/analysis/2026-12-05-v2.124-supervise.md) und [Push](docs/analysis/2026-12-05-v2.124-push.md). Das Push-Gate auf der Remote-Lane (#512) wandert nach v2.125. Das Review von Branches, die auf noch nicht gemergter Arbeit aufbauen (#520, Teil 2), wandert zu #455.

## v2.123.0 — Ein Train, der richtig urteilt: Der Basiswächter lässt die Basis laufen, und strenge Aufnahme über Worker-Berichte · 2026-12-05

**Warum.**
- **Basiswächter (#524).** Bevor der Train einen Passagier beschuldigt, sollte er prüfen, ob die Integrationsbasis grün ist. Ein gemerktes Grün aus einem früheren Lauf (ein Merge-Zertifikat, das Suite-Memo oder ein schon grün gesehener Baum) erfüllte diese Prüfung, ohne dass etwas lief. War main außerhalb des Baums rot geworden (ein Datum, ein Host- oder Abhängigkeits-Upgrade), beschuldigte der Train einen unschuldigen Passagier.
- **Aufnahme über Worker-Berichte (#521, #523).** Ein `review-pass`-Bericht ließ einen Branch auch dann an Bord, wenn nach dem Pass ein REVIEW-Block committet war oder der Pass von einem früheren, schon gemergten Review stammte. Ein auf einem gehaltenen Branch gestapelter Branch brachte dessen Commits mit.
- **Wackelige Tests (#515).** Zwei Tests schlugen gelegentlich fehl: der Kapazitätstest der Migration, bei dem beide simulierten Jobs dieselbe Ressource wählen konnten, und der Zeitlimit-Test des Shadow-Workers, der mit `/proc` um die Wette lief.

**Was sich ändert.**

*Basiswächter (#524)*

- [required] **Bevor der Train auf Grundlage einer nur gemerkten grünen Basis jemanden beschuldigt, lässt er die Basis wirklich laufen.** Das gilt für eine Basis, die per Zertifikat, Memo oder schon grün gesehenem Baum beantwortet wurde, und auch für ein Präfix, das ohne Lauf als grün galt. Ist die echte Basis rot, stoppt der Train als `base-red`; liest ihre Suite undefiniert (etwa nach einem Host-Upgrade), stoppt er als Umgebungsproblem. In beiden Fällen beschuldigt er niemanden. Ein Abwurf hinter einem Präfix, das wirklich grün lief, ist durch diesen Lauf belegt und wird wie bisher gemeldet. Die Kosten: Wenn der Wächter greift, ein echter Basislauf pro Train.

*Strenge Aufnahme über Worker-Berichte (#521, #523)*

- [required] **Ein `review-pass`-Bericht bringt einen Branch nur mit einem frischen Code-Review an Bord.** Der abdeckende Pass muss einer sein, den der Branch gegenüber der Basis hinzufügt, sein Head darf nicht schon in der Basis liegen, und er muss ein Code-Review sein, kein Plan-Review (`work=<id>-plan`, solange der Plan `<id>` existiert). Jede geänderte Prüfung behält die heutige Bedingung und fügt die neue hinzu; die Aufnahme kann also nur strenger werden.
- [required] **Ein stehender REVIEW-Block verhindert die Aufnahme.** Er wird gegen die festgehaltene Basis und den Branch beurteilt, mit denselben Schlüsseln und derselben Rangfolge wie im Push-Gate: die Arbeit des Branches, Issues, die seine Commits beanspruchen, und Plan-IDs beanspruchter Issues. Ein späterer Pass hebt einen Block mit demselben Schlüssel auf; ein Plan-Block mit anschließendem Plan-Pass kommt also weiter an Bord.
- [required] **Ein Branch, der den Head eines gehaltenen Branches enthält, kommt nicht an Bord** (`HELD_PARENT`). Die Prüfung nutzt die Abstammung außerhalb der Integrationsbasis; der Integrationsbranch selbst ist nie ein gehaltener Elternteil. Die Meldung nennt den gehaltenen Branch und den Ausweg (`report.py pushed --worker <branch>` oder ein Rebase mit `--onto`).
- [recommended] Schlägt ein Lesezugriff fehl, wird nur der betroffene Kandidat abgelehnt, mit einem Grund, der beide festgehaltenen SHAs nennt. Ein nach dem Review rebaster Branch, dessen geprüfter Commit im Train-Checkout fehlt, wird mit der SHA dieses Commits abgelehnt: den Commit holen oder den rebasten Branch erneut prüfen und attestieren.

*Tests*

- [optional] Die simulierten Jobs des Kapazitätstests wählen ihre Ressource anhand ihrer eigenen stdout-Datei, und der Zeitlimit-Test wertet einen Prozess, der zwischen zwei Lesezugriffen verschwand, als beendet.

**Wirkung.** **Basiswächter:** Ein rotes main kostet keinen unschuldigen Passagier mehr einen `blocked`-Bericht. **Aufnahme:** Ein Branch mit stehendem Block, veraltetem Pass oder gehaltenem Elternteil wartet, statt den Push rot zu machen.

**Geänderte Abschnitte.**
- `scripts/process/train.py` (Basiswächter, Aufnahme)
- `docs/process/train.md`

**Update.** `template_update.py` wie gewohnt. Projektschritte sind nicht nötig. Nach dem Update wird ein Branch, der über einen alten oder schon gemergten Pass an Bord kam oder die Commits eines gehaltenen Branches trägt, mit einem Grund abgelehnt, der den Ausweg nennt.

Details: [Plan](docs/analysis/2026-12-05-v2.123.md) mit den Teilen [guard](docs/analysis/2026-12-05-v2.123-guard.md) und [boarding](docs/analysis/2026-12-05-v2.123-boarding.md); #515, #521, #523, #524. Verschoben auf v2.124: Holds und Freigaben aus dem Haupt-Checkout für einen Train im eigenen Klon (#509; Plan C hat nicht konvergiert und beginnt neu mit der Frage, ob der Klon nötig ist), der Live-Modus (#522, #520) und das Push-Gate auf der Remote-Lane (#512).

## v2.122.0 — Testauswahl im Probebetrieb, die Live-Abnahme des Owners als Usability-Urteil, ein Live-Preview-Modul, und Korrekturen an Train und Lanes · 2026-12-05

**Warum.**
- **Testauswahl (#378).** Ein Train soll 10–15 Minuten dauern, und dafür muss er nur die Tests laufen lassen, die eine Änderung erreichen kann. In v2.120 und v2.121 fand das Integrations-Review jeweils einen verpassten Test, deshalb darf die Auswahl noch nichts zertifizieren.
- **Live-Abnahme (#519, #518; Pilot downstream #3210).** Hatte der Owner eine laufende Instanz schon live beurteilt, verlangte das Code-Review für dieselben Screens trotzdem einen vollständigen Usability-Block. AC-Zeilen in Prosaform entgingen dem Plan-Gate, und die AC-Mehrdeutigkeitsprüfung verglich mit jedem Plan des Branches.
- **Train (L-D1, #509).** Ein Train-Drop konnte den eigenen `blocked`-Report einer Review-Session unterdrücken, und eine Hold-Prüfung, die vor dem Push mit einer Exception abbrach, meldete niemanden.
- **Remote-Lanes (#516).** Pack-Dateien auf einem Remote-Lane-Host wuchsen ohne Warnung.

**Was sich ändert.**

*Testauswahl im Probebetrieb (#378)*

- [optional] **`select_shadow` schaltet einen Probebetrieb der Testauswahl ein.** Jede Train-Runde berechnet die Auswahl neben der vollen Suite und hält fest, ob sie jeden rot gewordenen Test erfasst hätte. Die Auswahl ändert nie, welche Tests laufen, das Urteil, das Zertifikat, die Deadline oder einen Push. Die Arbeit läuft nach der Freigabe des Train-Locks in einem begrenzten Hintergrund-Worker (Lastgrenze, Zeitlimit, Speicherlimit, Plattenreserve). `python3 scripts/process/test_select.py shadow-report` zeigt das Ergebnis und ob die Kriterien zum Scharfschalten erfüllt sind; das Scharfschalten entscheidet später der Owner.

*Live-Abnahme des Owners (#519, #518)*

- [optional] **Mit `ui_live_acceptance: true` ersetzt eine protokollierte Live-Abnahme des Owners das Usability-Urteil** einer UI-Änderung ab Tier 2. Das Protokoll ist eine `LIVE-ACCEPT`-Zeile im Plan; sie zählt nur auf dem geprüften Head, vor dem freigebenden Pass und ohne spätere UI-Änderung. Ein `not usable` aus irgendeiner Review-Runde sperrt weiterhin, auch nach Plan-Umbenennung, Issue-Wechsel und Archivierung. Die tägliche Zeile des Stewards nennt jede Abnahme (`ui_evidence.py today [--url …]`, nach dem Senden mit `today --mark` bestätigt).
- [recommended] Die AC-Mehrdeutigkeitsprüfung vergleicht nur noch mit Plänen, deren Screens der Report nennt oder die der geprüfte Bereich berührt. Ein in ein Folge-Issue verschobenes Kriterium wird mit `AC-<id>: moved to #<issue>` gestrichen; das Plan-Gate erkennt auch AC-Zeilen in Prosaform.

*Live-Preview-Modul*

- [optional] **Neues Copier-Modul `live_preview`**: ein Ablauf und eine Beispielkonfiguration, um die eigene Instanz des Projekts für eine Live-Prüfung durch den Owner zu starten, und `live.py accept`, das die `LIVE-ACCEPT`-Zeile aus git schreibt (Head und Screenshot-IDs). `accept --check` prüft das committete Protokoll.

*Train und Remote-Lanes*

- [recommended] Ein Train-Drop unterdrückt den `blocked`-Report einer Session nicht mehr, und eine Hold-Prüfung, die vor dem Push abbricht, meldet die ausgeschlossenen Passagiere und pusht nichts.
- [optional] `lane.py doctor` warnt, wenn ein Remote-Lane-Host mehr als 16 Packs hat, zeigt den freien Speicher und gibt den manuellen, lock-geschützten Repack-Befehl aus, der als Lane-Benutzer in einem ruhigen Zeitfenster läuft.

**Wirkung.** **Auswahl:** Die Belege für einen schnelleren Train sammeln sich, ohne ein Gate zu lockern. **Live-Abnahme:** Eine UI-Änderung, die der Owner schon live beurteilt hat, braucht keine zweite Usability-Runde. **Train:** Eine blockierte Session bleibt nach einem Train-Drop sichtbar.

**Geänderte Abschnitte.**
- `scripts/process/test_select.py`, `train.py`, `testing_config.py` (Probebetrieb), `ui_evidence.py`, `attest_evidence.py`, `make_review_bundle.py`, `check_plan_structure.py` (Live-Abnahme, AC-Prüfungen), `dispatch.py` (L-D1), `lane.py` (doctor), `gate_runner.py`, `live.py` (Modul)
- `docs/process/testing.md`, `tower.md`, `journal-state-plans.md`, `definition-of-ready-and-done.md`, `review-checklist.md`, `verification-independence.md`, `modules/live-preview.md` (Modul), das Tower-Kommando und der Skill, die Agenten-Anweisungen (Modulliste)

**Update.** `template_update.py` wie gewohnt. Projektschritte sind nicht nötig.
- Ein neuer Schlüssel (`select_shadow`, `ui_live_acceptance`) kommt in einen eigenen Commit, sobald die aktualisierten Skripte auf dem Integrationsbranch und in jedem Train- oder Gate-Checkout liegen; nie in denselben Branch wie das Template-Update.
- Mit `ui_live_acceptance`: Der Steward sendet die Ausgabe von `ui_evidence.py today` an den Owner und führt erst danach `today --mark` aus.

Details: [Plan](docs/analysis/2026-12-04-v2.122.md) mit den Teilen [shadow](docs/analysis/2026-12-04-v2.122-shadow.md), [attest](docs/analysis/2026-12-04-v2.122-attest.md), [live](docs/analysis/2026-12-04-v2.122-live.md), [train](docs/analysis/2026-12-04-v2.122-train.md), [remote](docs/analysis/2026-12-04-v2.122-remote.md); #378, #516, #518, #519. Verschoben auf v2.123: Pass-Zweig und Report-Spiegel des Trains (#509), das Push-Gate auf der Remote-Lane (#512), das überwachte Starten und Stoppen der Live-Instanz (V-b) und der Base-Guard (#524).

## v2.121.0 — Grundlagen der Remote-Lanes, Review-Korrekturen für zwei Arbeiten auf einem Branch, und Gate-Abbrüche belasten niemanden · 2026-12-04

**Warum.**
- **Remote-Lanes (#511, #513).** Eine gehaltene Remote-Lane blockierte Session-Starts. Ein Lauf hatte kein Budget, das auf dem Host beginnt. Belegte Hosts und gescheiterte Pushes gaben keinen Hinweis, wie es weitergeht.
- **Zwei Arbeiten auf einem Branch (#510).** Ein Review-Bundle fasste jeden Plan des Branches zusammen, und ein älterer gemischter Bericht konnte dem geprüften Plan Screenshot- oder AC-Belege eines anderen Plans leihen. Übergaben downstream blieben hängen.
- **Gate-Abbrüche (downstream #3204).** Gab eine Lane innerhalb eines Projekt-Gates auf (ein Rezept hinter `make`), zählte das als rotes Gate und belastete den Passagier.

**Was sich ändert.**

*Remote-Lanes (#511, #513)*

- [recommended] **Eine gehaltene Remote-Lane blockiert keine Session-Starts mehr.** Host-Setup, Vorprüfungen und Befehle erhalten die Halte- und Slot-Identität, und verschachtelte Rezepte derselben Lane nutzen den Halt mit.
- [optional] **`lane.py run --timeout SEKUNDEN`** setzt ein Budget, das auf dem Host beginnt. Das bestehende `run_timeout` behält seine Grenze beim Aufrufer.
- [recommended] Belegte Hosts und gescheiterte Pushes nennen einen Ausweg. `doctor` meldet Kapazität und Fehler im Fingerprint-Cache. Ein Lauf, dessen Fingerprint sich nicht speichern lässt, endet mit 75, bevor er Artefakte veröffentlicht, und ein gescheitertes Veröffentlichen stellt den vorigen Fingerprint wieder her.

*Review-Korrekturen für zwei Arbeiten auf einem Branch (#510)*

- [recommended] **Ein Review-Bundle nimmt `--work <id>`** und fragt nur die Kriterien und Screenshot-Belege dieses Plans ab, wenn seine Berichtsschlüssel eindeutig sind. Überwachte Codex- und Antigravity-Reviews reichen die Arbeit weiter. Bundles mit geteilten Berichtsschlüsseln bleiben zusammen und nennen den manuellen Weg.
- [recommended] **Attest löst einen ausdrücklichen Slug auf seinen eigenen Plan auf**, auch auf einen archivierten Plan neben einem aktiven zum selben Issue.
- [recommended] **Ein älterer Bericht leiht keine Belege mehr, die er nicht mehr trägt.** Ein gemischter Bericht darf ein SCREEN- oder DELTA-Paar eines anderen Plans nur nennen, wenn es exakt und frisch ist. Ein begleitender Bericht liefert AC-Zeilen nur, solange seine Screens am geprüften Head noch beurteilt sind.

*Gate-Abbrüche (downstream #3204)*

- [recommended] **Gibt eine Lane in einem Gate auf, gilt das Gate als abgebrochen, nicht als rot** (`gate_runner.py`, `train.py`). Jedes Gate bekommt eine eigene Abbruch-Markierung; eine `lane-busy`-Zeile übersteht Wrapper, die Exit 75 auf 2 umbiegen, und zählt auch dann, wenn der Runner das Gate nach dieser Zeile beendet. Der Runner endet mit 75, wenn ein Abbruch der einzige Grund für ein nicht grünes Ergebnis ist, und der Train hält sofort mit `suite-aborted` an, ohne einen Passagier zu belasten (anders als ein Gate-Abbruch wird ein Suite-Abbruch erst wiederholt). Ein verschachtelter Lauf reicht seine gezählten `lane-busy`-Zeilen an die Markierung des Gates weiter.
- [recommended] Jedes Gate erhält `PROCESS_SUITE_DEADLINE` fünf Sekunden vor der 600-Sekunden-Grenze des Runners, sodass ein Warten auf eine lokale oder entfernte Lane mit der Abbruch-Markierung endet, bevor das Gate beendet wird. Eine `lane-busy`-Zeile, die das temporäre Lane-Verzeichnis eines Tests nennt, zählt nicht.
- [recommended] **`PROCESS_LANE_HERE` zählt nur bei `1`, `true` oder `yes`.** Jeder andere nicht leere Wert, auch `0`, stoppt `lane.py run` mit Exit 2, und ein Zertifikat unter diesem Wert bescheinigt nichts.

**Wirkung.** **Remote-Lanes:** Session-Starts warten nicht mehr auf eine gehaltene Lane. **Reviews:** Zwei Arbeiten auf einem Branch bekommen getrennte Bundles und keine geliehenen Belege. **Gate-Abbrüche:** Eine belegte Lane in einem Gate wirft keinen guten Passagier mehr hinaus.

**Geänderte Abschnitte.**
- `scripts/process/train.py` (Gate-Abbrüche), `gate_runner.py` (Abbruch-Markierungen, Frist), `lane.py` (Halte, `--timeout`, Hinweise, `PROCESS_LANE_HERE`), `certificate.py`, `testing_config.py`, `dispatch.py`, `_dispatch_codex.py`, `make_review_bundle.py`, `attest_evidence.py`, `ui_evidence.py`, `check_review.py`
- `docs/process/testing.md` (Remote lanes), `docs/process/train.md` (abgebrochene Gates), `docs/process/journal-state-plans.md`, `docs/process/verification-independence.md`, `docs/process/tower.md`, Review-Befehl und -Skill

**Update.** `template_update.py` wie gewohnt. Projekte müssen nichts tun.
- Ein Projekt, das `PROCESS_LANE_HERE=0` oder einen anderen Wert setzt, entfernt die Variable oder nutzt `1`.
- Bei einer hängenden Review-Übergabe: die Übergabe wiederholen, die der Branch-Record wählt; nennt das Bundle geteilte Berichtsschlüssel, ein manuelles Review mit dem vollen Plan-Stamm.

Details: [Plan](docs/analysis/2026-12-04-v2.121.md) mit den Teilen [remote](docs/analysis/2026-12-04-v2.121-remote.md), [review](docs/analysis/2026-12-04-v2.121-review.md); #510, #511, #513. Verschoben auf v2.122: die Testauswahl im Train (#378; das Gesamt-Review fand einen ausgelassenen Test, siehe Plan), #509, #512.

## v2.120.0 — Ein schnellerer Merge-Train: Delta-Push zu Remote-Lanes, eine Testkonfiguration für Train und Push, und ein neuer roter Test belastet seinen Autor · 2026-12-03

**Warum.** Ein grüner Train downstream dauert etwa 21–28 Minuten. Ziel sind 10–15 Minuten ohne neue Hardware.
- **Lane-Push (#505).** Eine geroutete Stage brauchte etwa 30–35 s für den Push zu ihrer Remote-Lane. Aufräumen und Prune entfernten jede Ref aus dem Host-Repo, also schickte jeder Push die ganze Historie neu und legte ein doppeltes Pack an. Lokal gemessen an einem Pack von 1,25 GiB: 71,3 s ohne gehaltene Ref, 0,9 s mit einer.
- **Veraltete Checkout-Konfiguration (#506).** Ein Train, dessen Checkout hinter der Basis lag, ließ eine andere `merge_suite` laufen, als der Push prüft. Kein Zertifikat passte, und der Push ließ die Suite noch einmal laufen: etwa 25 Minuten mehr je betroffenem Train.
- **Zuordnung roter Tests (#378).** Ein roter Test, den ein Passagier hinzufügt, kostete eine Probe und einen Basislauf, bevor dieser Passagier hinausfiel. Ein roter Train kann bis zu 72 Minuten Bisektion kosten.

**Was sich ändert.**

*Lane-Push (#505)*

- [recommended] **Ein Push schickt nur das Delta** (`lane.py`). Der Host hält je Klon und Lane ein Ref-Paar (`refs/lane-keep/…`), das Aufräumen und Prune nie anfassen. Er hält höchstens 32 Paare; die am längsten ungenutzten fallen zuerst. Ein Push schickt jetzt nur die Objekte, die dem Host fehlen.
- [optional] **Das Host-Repo bleibt klein.** Jeder Remote-Lauf führt die kleinen Packs des Host-Repos zusammen (Phase `maintain` in `lane: timing`). Er macht nie Prune und rollt nur eine kleine Eingabe (die Packs, die gits geometrische Aufteilung rollen würde, höchstens 128 MiB). Ein beschädigtes Host-Repo verwirft die gehaltenen Refs, sodass der nächste Push es heilt. Ein gescheitertes oder langsames Repack gibt eine Zeile `lane: ⚠ … host repo maintenance …` aus, ändert nie das Urteil und wird einen Tag lang nicht wiederholt.
- [optional] **`lane.py doctor` zeigt das Host-Repo**: Packs, Größe und gehaltene Paare. Hält es große doppelte Packs aus früheren Versionen, gibt er den einmaligen Befehl aus, der sie verdichtet.

*Veraltete Checkout-Konfiguration (#506)*

- [recommended] **Die Konfiguration des Trains ist die der Basis** (`train.py`). Bevor etwas einsteigt, vergleicht der Train die geladene Testkonfiguration mit der committeten der Basis, bei `merge_suite`, `merge_scope`, `certificate_env` und `red_ids`. Ein Unterschied wird mit Exit 2 abgelehnt („nothing boarded“), ebenso ein Checkout, der sich vor dem Lock bewegt hat. Ein zurückliegender Checkout mit gleichen Schlüsseln und eine unlesbare Basiskonfiguration sind Hinweise. Ein Passagier, der die Schlüssel ändert, bekommt einen Hinweis je Train.
- [recommended] **Der Train zertifiziert unter den `certificate_env`-Namen beider Konfigurationen**: seiner eigenen und der des kombinierten Baums. Ein Baum, dessen Konfiguration sich nicht lesen lässt, bekommt kein Zertifikat. Ein Passagier, der einen Namen hinzufügt, sieht den Train also keinen Lauf mehr zertifizieren, in dem dieser Name gesetzt ist.

*Zuordnung roter Tests (#378)*

- [recommended] **Regel 1: Ein neuer roter Test gehört seinem Autor** (`train.py`, `flakes.py`). Ein roter Test, der im eingeengten Re-Run der Runde wieder scheiterte, auf der Basis nirgends definiert ist und von genau einem nicht gestapelten Passagier definiert wird, dessen Diff keinen Test entfernt, gehört diesem Passagier. Der Passagier fällt ohne Probe und ohne Basislauf hinaus. Bei jedem Zweifel gilt wie bisher die Basisprüfung mit Bisektion.
- [recommended] Jede Runde, die jemanden hinauswirft, hält `offender` fest (`rule`: `new-test` oder `bisect`); `process_kpis.py train-phases` zählt sie.

**Wirkung.** Die erwartete Einsparung je Hebel in einem Train downstream; das gemessene Ergebnis folgt nach dem Update. **Lane-Push:** Aus etwa 35 s je gerouteter Stage werden wenige Sekunden, und das Host-Repo wächst nicht mehr je Lauf um eine ganze Historie. **Veralteter Checkout:** Die zusätzliche volle Suite beim Push, etwa 25 Minuten je betroffenem Train, entfällt. **Roter Test:** Ein neuer roter Test wirft seinen Autor in einer Runde hinaus, ohne Probe und ohne Basislauf. Andere rote Trains durchlaufen wie bisher die Bisektion (bis zu 72 Minuten). **Die Boundary-Stage bleibt.** Die volle Boundary-Stage, etwa 17 Minuten, bleibt unverändert: Nur eine Testauswahl verkürzt sie, und die folgt in einem späteren Release. Dieses Release allein erreicht das Ziel von 10–15 Minuten nicht.

**Geänderte Abschnitte.**
- `scripts/process/lane.py` (gehaltene Refs, Wartung des Host-Repos, `doctor`), `scripts/process/train.py` (Konfigurationsvergleich, Regel 1, `certificate_env`), `scripts/process/flakes.py` (das bestätigte Rot des eingeengten Re-Runs), `scripts/process/process_kpis.py` (`train-phases`)
- `docs/process/testing.md` (Remote lanes, Remote lanes after v2.118: "Delta push"; Healing a red run)
- `docs/process/train.md` (Einleitung: "The train's config is the base's"; The run: Schritt 3; Red, undefined, aborted: "Rule 1")
- `docs/process/modules/speckit.md` (The Tier 2+ flow: "Spec Kit or a plain plan"), `docs/process/workflow.md` (Brainstorm, Plan), `docs/process/journal-state-plans.md` (der Absatz zu `spec-waived:`): wann ein schlichter Plan mit `spec-waived: #N` Spec Kit ersetzt; nur Doku, das Gate bleibt unverändert

**Update.** `template_update.py` wie gewohnt. Projektschritte sind nicht nötig.
- Freiwillig, für einen Host, der mit v2.117–v2.119 lief: Nach dem ersten Lauf jedes Klons auf dieser Version einmal auf dem Host `git -C <remote_root>/repo.git repack -d --geometric=2` ausführen. `lane.py doctor --lane <lane>` zeigt danach keinen Hinweis zum Verdichten mehr.
- Ein Train, der mit „testing config differs from“ abgelehnt wird, braucht ein `git merge --ff-only` des Checkouts, danach denselben Befehl noch einmal.

Details: [Plan](docs/analysis/2026-12-03-v2.120.md) mit den Teilen [lane](docs/analysis/2026-12-03-v2.120-lane.md), [train](docs/analysis/2026-12-03-v2.120-train.md); #505, #506, #378

## v2.119.0 — Hostlast belastet keinen Kandidaten mehr, Attest-Pushes nutzen einen bestandenen Lauf, und eine UI-Änderung muss benutzbar sein · 2026-12-02

**Warum.**
- **Last-Timeouts (#501).** Ein Merge-Train downstream warf einen Kandidaten hinaus, der in Ordnung war. Sein erster Lauf hatte 51 rote Tests, fast alles Timeouts des Test-Runners. Der Retry startete sofort, unter derselben Last (13 auf 8 CPUs), und hatte noch einen Timeout. Die Basis allein war grün, also beschuldigte die Bisektion den Kandidaten. Auf einer ruhigen Maschine war der kombinierte Baum ganz grün, und der Test mit dem Timeout brauchte 1,9 s. Das kostete etwa 110 Minuten und einen zweiten Train. Niemand las die Fehler eines roten Laufs, die Last wurde einmal am Ende gelesen, und nur ein abgebrochener Lauf wartete, bis die Last fiel.
- **Attest-Pushes (#499).** Ein Attest-Push auf Code, der schon bestanden hatte, ließ die Testauswahl noch einmal laufen und scheiterte unter Hostlast. Der Code-Push davor hatte keinen Stempel hinterlassen, weil eine nicht committete Review-Notiz in `.process-work/` lag. Eine einzeilige Plan-Änderung danach ließ den Baum zusätzlich abweichen.
- **Benutzbarkeit (#498).** Ein Screen downstream bekam einen neuen Ordnerbaum. Alle Gates waren grün, der Reviewer gab ihn frei, und er entsprach dem versiegelten Referenz-Board. Benutzbar war er trotzdem nicht. Der Baum doppelte die Navigation der Liste, echte Namen passten nicht in die Spalte, zwei Arten von Einträgen sahen gleich aus, und das Suchfeld saß unter dem, was es filtert. Die Screenshots zeigten zwei kurze Seed-Namen, und der Reviewer beschrieb nur, was das AFTER zeigte.

**Was sich ändert.**

*Last-Timeouts (#501)*

- [recommended] **Ein roter Lauf unter Hostlast ist die Umgebung, nicht der Kandidat** (`train.py`, `flakes.py`).
  - Jeder Suite-Lauf misst die Ein-Minuten-Last des Hosts (Start, Ende, alle 10 s) und liest die eigenen Fehlerabschnitte des Runners: pytest und vitest, jest und Playwright vorläufig. Ausgaben außerhalb dieser Abschnitte zählen nie.
  - Ein roter Lauf, dessen Fehler alle Timeouts sind, während jede rote Stage eine Spitze von 1,0 Last je CPU oder mehr hatte, ist rot unter Last. Der Train wartet, bis die Last unter die Zahl der CPUs fällt, und läuft dann noch einmal, ruhig, mit den konfigurierten Workern. Alle Wartezeiten eines Trains teilen sich 30 Minuten (Phase `load_wait`, eine Zeile je Minute). Ist die rote Menge unbekannt (das Thread-Banner von pytest-timeout, ein Abbruch am Suite-Timeout), ist dieser Re-Run die ganze Suite auf einem neu gebauten Baum, nie `--retry`.
  - Ein grüner Re-Run merged mit `environment: load — red under load, green at quiet load`, nie FLAKY. Sein Zertifikat trägt `reason: load`, die Last und `retried` (IDs, `stage:<name>` oder `suite`); ein Last-Grund ohne `retried` wird abgelehnt.
  - Unter Last wird niemand beschuldigt oder hinausgeworfen: Retry, Bisektionsproben und Basisprüfung bekommen je eine ruhige Wiederholung. Ein ruhiger Re-Run, der unter 2,0 Last je CPU rot bleibt, ist eine Messung, eine echte langsame Regression fällt also weiter heraus. Rot bei 2,0 oder mehr, oder die 30 Minuten verbraucht, beendet den Lauf als `environment` / `load-stop`: Nichts wird gemergt, niemand beschuldigt, die Kandidaten fahren mit dem nächsten Train. Ein Passagier-Commit, der zweimal in Folge gestoppt wurde, wird danach gemessen, wie hoch die Last auch ist.
  - Preboard: Mit einer Merge-Suite steigt ein Check, der unter Last rot ist, ungeprüft ein, und die Suite entscheidet. Ohne Suite, oder für einen Kandidaten mit ruhigem Bereich (die Suite überspringt ihn), wartet der Check und wiederholt einmal; nur eine grüne Wiederholung steigt ein.
  - Train-Log und Stage-Record zeigen Spitzen- und Mittellast. Der Tower zeigt `environment-load` (medium nach einem `load-stop`, sonst low). Eine Heilung nach einer Lastwartezeit steht im Flake-Ledger, zählt aber nie als `flaky`. `process_kpis train-phases` zählt Last-Stopps getrennt vom Preflight.
- [optional] **`timeout_signatures`** in `docs/process/testing.local.json`: wörtliche Texte (nie Regexe, höchstens 20, je höchstens 200 Zeichen), die der Train innerhalb eines Fehlerabschnitts ebenfalls als Timeout liest, für verkleidete Timeouts wie `"Unable to find an element by"`. Ein deklarierter Text merged trotzdem nur über einen grünen ruhigen Re-Run. `uv run scripts/process/flakes.py timeouts <Datei|-> [--signature '<Text>']` zeigt, was der Train aus einem mitgeschnittenen roten Lauf liest.

*Attest-Pushes (#499)*

- [recommended] **Notizen kosten den Push-Stempel nicht mehr** (`pre_push.py`). Notizen sind Prosa oder Medien unter `.process-work/`. Nicht committet oder während des Push-Laufs committet, behalten sie den Stempel (`stamp written — uncommitted notes left aside (N file(s))`). Jede andere Datei, auch ein Skript unter `.process-work/`, macht ihn weiter ungültig. Nach so einem Lauf hat der Stempel keine Zeile für denselben Commit, der nächste Push dieses Baums lässt also die Gates noch einmal laufen.
- [recommended] **Ein Branch-Push nutzt den neuesten gestempelten Vorfahren über Buchhaltungs- und inerte Pfade hinweg.** Ist die Änderung seit diesem Vorfahren (bis 200 zurück) nur Buchhaltung und inerte Pfade, laufen die Gates und die Tests nicht: `pre-push: <head> differs from <ancestor> only in bookkeeping and inert paths — passed before, no tests to run`. Das braucht dieselbe Konfiguration, dieselbe Lane und dieselben Code-Pfade seit der Abzweigung, einen Stempel, der nach dem eigenen grünen Testlauf jenes Pushs geschrieben wurde (eine neue Stempelzeile `reach`, nie bei einer Wiederverwendung geschrieben), und echte Abstammung: kein Rebase, kein Amend. Eine Submodul- oder Symlink-Änderung ist nie ruhig. Ein Merge-Push nutzt diesen Weg nie.

*Benutzbarkeit (#498)*

- [required] **Ein Usability-Urteil für jeden frischen Screenshot** (DoD D9, `ui_evidence.py`, `attest.py`). Auch ein neuer Screen und ein identisches Paar werden beurteilt. Das Urteil deckt sechs Schlüssel ab, `purpose`, `primary`, `controls`, `volume`, `states` und `tasks`, zuerst den ganzen Screen, dann die Änderung.
  - Tier 2+: Der Code-Reviewer schreibt den Block in den Review-Report: je Schlüssel `UX <key>: ok|issue|n/a — <Grund>`, je Paar eine Zeile `SCREEN <rest> @<id>:` über einer Zeile `DELTA <rest> @<id>:` (das `@<id>` bindet das Urteil an das AFTER-Bild) und genau eine Zeile `Usability: usable|limited|not usable — <Gründe>`.
  - Tier 0–1: Der Implementierer schreibt eine Commit-Zeile `usability: usable — <Gründe>` bei oder nach der letzten UI-Änderung.
  - `limited` und `not usable` blockieren. Der Steward darf `limited` durchlassen mit `DECISION <Datum> steward: usability-limited work=<id> after=<id7>,… — <Gründe>`, eingetragen im Plan oder in einem Journal-Shard (Tier 0–1: in einer Commit-Nachricht bei oder nach dem Urteil, ohne `work=`). Die Zeile deckt nur die AFTER-Bilder, die sie nennt. `not usable` blockiert immer.
  - `attest.py` verweigert einen Tier-2+-Pass ohne gültigen Block. Der D8-Arm von `review-gate` liest beim Merge-Push die Reports der neuesten Runde; `uv run scripts/process/ui_evidence.py check` zeigt es für den Branch.
- [recommended] **Das Review-Bundle verlangt das Urteil.** Seine VISUAL-Zeilen ersetzt ein USABILITY-Block: die sechs Schlüssel, genau die Paare, die die Gates verlangen werden, mit dem `@<id>`, das zu schreiben ist, die Stress-Fixture jedes Verzeichnisses, die Steward-Zeilen, die die Paare decken, und eine Warnung, wenn ein Screenshot älter ist als der letzte UI-Commit des Branches. Der Cross-Model-Prompt und die `/review`-Prompts verlangen diese Zeilen.
- [recommended] **Stress-Daten sind die Standard-Fixture.** Der neue Schlüssel `ui_fixture` in `docs/process/testing.local.json` deklariert den synthetischen Datengenerator des Projekts (`{"generator": [argv], "min_longest": <int>, "min_entries": 20, "timeout": 300}`) oder `"none — <Grund>"`. Vor der Aufnahme ruft der Screenshot-Harness `uv run scripts/process/ui_evidence.py fixture --dir .process-work/reviews/<story>/` auf; der Befehl prüft die Ausgabe des Generators und schreibt `ui-fixture.json` (getrackt). Wo ein Generator deklariert ist, zählt ein Paar ohne gültiges Manifest nicht für D8. Ein Projekt mit UI und ohne Deklaration bekommt einen Hinweis.
- [recommended] **Der Steward urteilt, bevor er weitergibt.** Bei jeder UI-Frage gibt er sein eigenes `Usability:`-Urteil und einen Fix ab, oder ein A/B mit seiner Wahl, nie eine nackte Option. Weicht die Antwort vom Referenz-Board ab, sieht der Owner ein Vorher/Nachher, bevor etwas gebaut wird.

**Wirkung.** Ein roter Lauf, den ein ausgelasteter Host verursacht, wirft keinen guten Kandidaten mehr hinaus und beschuldigt niemanden; er wartet, läuft ruhig noch einmal und merged, oder er stoppt und versucht es mit dem nächsten Train. Ein Attest- oder Review-Notiz-Push nach einem grünen Code-Push dauert Sekunden und kann nicht an Timeouts in Tests scheitern, deren Code sich nicht geändert hat. Ein Screen, der alle Gates besteht, aber nicht benutzbar ist, kommt nicht mehr unbemerkt durch die Abnahme, und die Screenshots zeigen echte Längen und Mengen, nur aus synthetischen Daten.

**Geänderte Abschnitte.**
- `scripts/process/train.py` (Lastmessung, ruhiger Re-Run, `load-stop`, Preboard), `scripts/process/flakes.py` (Timeout-Scan, Befehl `timeouts`, Last-Ledger, `environment-load`), `scripts/process/certificate.py` (`reason`, `load`), `scripts/process/testing_config.py` (`timeout_signatures`, `ui_fixture`), `scripts/process/process_kpis.py` (`train-phases`)
- `scripts/process/pre_push.py` (Notizen, `reach`, die Delta-Regel), `scripts/process/test_select.py` (`hits`)
- `scripts/process/ui_evidence.py` (Usability-Urteil, `fixture`), `scripts/process/attest_evidence.py` (die Tier-2+-Ablehnung), `scripts/process/make_review_bundle.py` (USABILITY-Block), `scripts/process/dispatch.py` und `scripts/process/_dispatch_codex.py` (Review-Prompts), `.process-work/.gitignore` (`ui-fixture.json` getrackt, `*.partial` ignoriert)
- `docs/process/train.md` (Red, undefined, aborted: „Load“), `docs/process/testing.md` (Test economy — scoped inner loop, full merge boundary: der Stempel des Push-Gates, `timeout_signatures`, `ui_fixture`; Healing a red run), `docs/process/tower.md` (Local findings)
- `docs/process/definition-of-ready-and-done.md` (Definition of Done — gate: review / merge: D8, neu D9), `docs/process/review-checklist.md` (Surfaces — the UI acceptance floor), `docs/process/journal-state-plans.md` (Review reports), `docs/process/workflow.md` (Quick)
- `.claude/commands/tower.md` und der Tower-Skill (Loop), `.claude/commands/review.md` und der Review-Skill, `.claude/commands/quick.md` und der Quick-Skill

**Update.** `template_update.py` wie gewohnt, danach die Migration. Ein Overlay, das an einem geänderten Abschnitt verankert ist, wird neu gelesen und neu gestempelt; das Overlay-Gate nennt es.

**Migration.**
- **A. Von v2.117 oder früher kommend.** Zuerst die Migration von v2.118 ausführen (ihre Blöcke A und B, im Eintrag weiter unten). Ihr B2 (UI deklarieren) und B3 (Paare auf offenen UI-Branches) sind die Grundlage der Schritte hier.
- **B. Jedes Projekt.**
   - B1. Empfohlen, wo `uv run scripts/process/ui_evidence.py check` `D8: armed` ausgibt. **Die Stress-Fixture deklarieren:** `"ui_fixture"` in `docs/process/testing.local.json` eintragen, einen Generator nach dem Vertrag in `testing.md` oder `"none — <Grund>"`, und die Datei committen. Prüfung: `uv run scripts/process/ui_evidence.py check` gibt `stress fixture: [...]` oder `stress fixture: none — …` aus und keinen Hinweis `is not committed`, und `git status --porcelain --ignored -- docs/process/testing.local.json` gibt nichts aus.
   - B2. Empfohlen, mit dem Generator aus B1. **Den Screenshot-Harness anschließen:** Vor der Aufnahme ruft er `uv run scripts/process/ui_evidence.py fixture --dir .process-work/reviews/<story>/` auf und bricht ab, wenn der Befehl scheitert; das Manifest wird mit dem Paar committet. Sobald der Integrationsbranch einen Generator deklariert, braucht jeder offene UI-Branch, jedes Tiers, das Manifest in seinem Paar-Verzeichnis. Prüfung, auf einem Branch mit echter Story: Der Befehl endet mit 0 und gibt `stress fixture: .process-work/reviews/<story>/ui-fixture.json — N entries, longest L characters` aus, und nach dem Commit gibt `git ls-files .process-work/reviews/<story>/ui-fixture.json` den Pfad aus.
   - B3. Erforderlich. **Offene UI-Branches, jedes Tiers.** Sobald ein Branch das Update enthält: Ein Tier-2+-Branch macht eine Review-Runde, deren Report den `Usability:`-Block trägt (`limited` geht nur mit der `usability-limited`-Zeile des Stewards durch); ein Tier-0–1-Branch fügt nach seinem letzten UI-Commit einen Commit mit `usability: usable — <Gründe>` hinzu. Prüfung: Auf jedem solchen Branch endet `uv run scripts/process/ui_evidence.py check` mit 0.
   - B4. Freiwillig. **Prüfen, ob der Train die Fehler des eigenen Runners liest.** Das Train-Log enthält keine Suite-Ausgabe, also einen roten Lauf mitschneiden: `make <Merge-Suite-Ziel> 2>&1 | tee /tmp/red.log`. Prüfung: `uv run scripts/process/flakes.py timeouts /tmp/red.log` gibt für einen Lauf, der nur an Timeouts scheiterte, `parsed: yes` und `timeouts: N of N` aus. `signatures: 0` bei so einem Lauf heißt, die Regel greift nie: B5 ausführen.
   - B5. Freiwillig. **Verkleidete Timeouts:** `"timeout_signatures": ["<wörtlicher Text>", …]` in `docs/process/testing.local.json` eintragen, nur für Texte, die in der eigenen Suite „zu lange gewartet“ bedeuten, und committen. Prüfung: `uv run python -c "import sys,pathlib; sys.path.insert(0,'scripts/process'); import testing_config as t; print((t.load(pathlib.Path('.')) or {}).get('timeout_signatures'))"` gibt die Liste aus (eine fehlerhafte wirft `ConfigError`), und `uv run scripts/process/flakes.py timeouts /tmp/red.log --signature '<Text>'` zählt `signatures` über 0.
   - B6. Freiwillig. **Plan- und Spec-Prosa als inerte Pfade:** Wo kein Stack sie liest, ihren Glob (oder `"@default"`, das `docs/**` und `specs/**` enthält) in `areas.inert` der `testing.local.json` auf dem Integrationsbranch eintragen und committen. Ein Branch mit eigenem `areas.inert` sieht ihn, nachdem er den Integrationsbranch gemergt hat. Prüfung auf dem Integrationsbranch mit einem Beispielpfad (gibt `inert` aus, endet mit 0): `uv run python -c 'import sys; sys.path.insert(0,"scripts/process"); from pathlib import Path; import quiet, testing_config as t; from process_git import path_matches; c=t.config_at(Path("."),"HEAD"); p=sys.argv[1]; ok=bool(c) and any(path_matches(g,p) for g in c["areas"].get("inert",[])) and quiet.inert_type(p) and not quiet.is_protected_path(p) and not quiet.test_input_of(c,p); print("inert" if ok else "code"); sys.exit(0 if ok else 1)' <ein Plan-Pfad>`.

**Restrisiken.**
- Die Last-Regel gilt nur im Train. `finish --tests`, `test_select` und das Push-Gate lesen einen Last-Timeout weiter als rot.
- Eine Stage auf einer Remote-Lane wird nicht beurteilt: Die Last ihres Hosts wird noch nicht gemeldet.
- Runner außer pytest und vitest bekommen keine Last-Regel, solange ihre Fehlerabschnitte nicht bekannt sind; jest und Playwright sind vorläufig.
- Ein Kandidat, der die Suite selbst schwerer macht, besteht, sobald sein ruhiger Re-Run unter 2,0 Last je CPU bleibt; die Stage-Zeiten zeigen das Wachstum.
- Nach zwei Last-Stopps desselben Commits misst der Train bei jeder Last, ein dauerhaft ausgelasteter Host kann dann also doch falsch beschuldigen. `environment-load` im Tower zeigt die Serie vorher.
- Ein Test, der nur unter Last verklemmt, wird nie ein `flaky`-Befund; er zeigt sich als `environment-load`.
- Ohne Merge-Suite lässt eine Basisprüfung, die unter Last rot ist, weiter jeden Kandidaten ungeprüft einsteigen, wie bisher.
- Der Push-Stempel gilt je Worktree: Ein Attest, gepusht aus einem anderen Worktree desselben Klons, bekommt keine Wiederverwendung. Eine Remote-Lane lehnt einen schmutzigen Worktree weiter vor dem Lauf ab. Ein Projekt-Hook mit eigener Testauswahl bekommt nichts davon.
- Ein Stempel von vor dem Update hat keine `reach`-Zeile: Der erste Push nach dem Update bekommt keine Vorfahren-Wiederverwendung.
- Die Gates prüfen nur Struktur und Reihenfolge des Usability-Blocks, nicht, ob eine SCREEN-Zeile wirklich den ganzen Screen liest. Ein Tier-0–1-Urteil gibt der Implementierer selbst ab. Ein von Hand geschriebener `usable`-Report im Push genügt dem Merge-Arm, wenn sonst nichts aus dieser Runde spricht; Attest bindet nur Passes, die über attest geschrieben werden.
- Das Fixture-Manifest zeigt, dass der Generator lief, nicht dass die Bilder seine Daten nutzen oder dass er keine Kundendaten enthält.
- Eine Code-Änderung ohne neues Rendering behält das alte Urteil; das Bundle warnt davor.
- Ein vom Steward angenommenes `limited` liefert eine bekannte Schwäche mit Absicht aus.
- Ein Train-Merge, den git nicht sauber auflösen kann, kann die UI-Änderung eines Passagiers als nicht gedeckt lesen: ein sichtbares falsches Rot.

Details: [Plan](docs/analysis/2026-12-02-v2.119.md) mit den Teilen [train](docs/analysis/2026-12-02-v2.119-train.md), [push](docs/analysis/2026-12-02-v2.119-push.md), [ui](docs/analysis/2026-12-02-v2.119-ui.md); #501, #499, #498

## v2.118.0 — Jede sichtbare UI-Änderung vor den Augen des Owners, eine Remote-Lane für geroutete Stages und das alte Steward-Overlay entfernt · 2026-12-02

**Warum.**
- **Screenshots (#495).** Der Owner will Screenshots jeder sichtbaren UI-Änderung sehen, gleich welcher Tier, an einer Stelle gesammelt und einmal am Tag angekündigt, und nichts bei einer Änderung, die keinen Unterschied zeigt. Bisher prüfte niemand DoD D8 (ein Vorher/Nachher-Screenshotpaar je UI-Story). Der Wochen-Digest listete nur Dateipfade, ohne Paarbildung und ohne Sichtbarkeitsprüfung, und der Tower zeigte gar keine Bilder. Ob der modellfremde Reviewer die übergebenen Bilder öffnet, wusste niemand.
- **Remote-Lane (#497).** Die Remote-Lane aus v2.117 maß einen Befehl ehrlich, aber eine echte Merge-Suite konnte sie nicht nutzen:
  - Ein hängender Test lief, bis der Timeout des Aufrufers alles beendete, und das las sich als rot statt als Infrastruktur-Abbruch.
  - Prozesse, die die Tests zurückließen (`setsid`, Doppel-Fork), liefen auf dem Host weiter.
  - Das Login-Profil des Hosts (`MAKEFLAGS`, `PYTHONPATH`, ein `sitecustomize`) erreichte den Lauf ungesehen.
  - Ein absoluter Pfad innerhalb eines Worts (`--cov-report=json:/tmp/x`) kam durch die Prüfung.
  - Ausgaben, die nach `/tmp` oder `$HOME` geschrieben wurden, gingen auf dem Host verloren.
  - Ein gescheitertes Aufräumen auf dem Host blieb unsichtbar.
- **Steward-Overlay (#484).** v2.117 las das alte Steward-Overlay `docs/process/commands/steward.local.md` noch als Rückfall. Das hielt den Namen am Leben und verbarg die Umbenennung für ein weiteres Release.

**Was sich ändert.**

*UI-Evidenz (#495)*

- [required] **D8 ist ein Gate** (`review-gate`, neuer Owner `scripts/process/ui_evidence.py`).
  - Es wird scharf, wenn der gepushte Bereich einen UI-Pfad berührt. UI-Pfade sind die `paths` der Design-Contracts plus `areas.ui` in `docs/process/testing.local.json`, gelesen als Vereinigung der Bäume von Basis und Spitze und der Datei dieses Checkouts, so wie `ui-check` sie in diesem Checkout liest. Eine Vereinigung macht nur schärfer, nie schwächer. Der Train und verlinkte Worktrees sehen nur eine committete Datei: Eine Datei, die dieser Checkout hat, die Spitze aber nicht trägt, macht das Gate hier scharf, mit einem Hinweis, sie zu committen.
  - Beim Merge-Push, auch bei `finish.py` und im Staging-Lauf des Trains, blockiert es eine UI-Änderung ohne frisches Vorher/Nachher-Paar oder ohne frische Zeile `ui-check: n/a — <Grund>`.
    - Ein frisches Paar hat ein Nachher-Bild, das nicht im Basis-Tree liegt, ein wohlgeformtes Bild ist und kein bekannter Leerzustand.
    - Jeder mitgebrachte Plan schuldet sein eigenes Paar oder sein eigenes `n/a`.
    - Eine Änderung ohne Plan legt ihr Paar unter `.process-work/reviews/<branch-leaf>/` ab oder schreibt die `n/a`-Zeile in eine Commit-Nachricht des Pushs.
    - Ein byte-gleiches Paar zählt nur für einen Plan ab Tier 2.
  - Ein `n/a`, das ein archivierter Plan schon hatte, zählt nicht noch einmal, wenn der Plan umbenannt oder bearbeitet wird.
  - Jeder Train-Merge wird an seinem eigenen Delta gemessen.
  - Eine fehlerhafte `testing.local.json` ist in jeder dieser Quellen ein Befund, nie Schweigen. Nur eine Basis, deren Datei sich nicht lesen lässt, gibt stattdessen einen Hinweis, wenn die Spitze die Datei hat und sie sauber liest: Der Branch repariert sie. Eine gelöschte Datei ist keine Reparatur, und das eigene `areas.ui` der Basis zählt weiter, wenn sie gültiges JSON ist.
  - Bei anderen Pushes gibt das Gate einen Hinweis.
  - `uv run scripts/process/ui_evidence.py check` zeigt das Ergebnis für den aktuellen Branch als harte Befunde.
- [recommended] **Sichtbarkeit wird gemessen.** Ein PNG-Decoder aus reiner Stdlib vergleicht jedes Paar. Weniger als 16 Pixel, die sich in einem Kanal um mehr als 24 ändern, heißt „nichts sichtbar“: So ein Paar wird dem Owner nie gezeigt. Was sich nicht messen lässt, gilt als sichtbar und trägt das Etikett „not measured“: JPEG/WebP/GIF, 16 Bit, Interlacing, eine Größenänderung, ein neuer oder entfernter Screen. Die Urteile liegen im Cache im Git-Verzeichnis, nie im Work Tree.
- [recommended] **Die LAN-Ansicht des Towers bekommt „Screens changed“** (Modul `tower_ui`).
  - „In progress“ steht oben: sichtbare Paare auf offenen Branch-Spitzen, die noch nicht gemergt sind. Danach folgen die gemergten Paare, nach dem Tag, an dem sie zuerst gesehen wurden, und nach Story, für 7 Tage.
  - Jede Karte zeigt das NACHHER groß und das VORHER daneben, mit dem geänderten Bereich umrandet. Ein Tippen öffnet das volle Bild mit Umschalter after ⇄ before.
  - Bilder werden nur per freigegebener Blob-ID ausgeliefert (`GET /api/ui-image`). Sie sind **im LAN ohne Token lesbar, wie `/api/state`** (Owner-Entscheidung); `--auth-all` sperrt sie mit dem Rest.
  - Vorschaubilder entstehen im Hintergrund, nie in einer Anfrage. Die Seite lädt höchstens 2 Bilder gleichzeitig.
- [recommended] **Die tägliche Zeile des Stewards.** `uv run scripts/process/ui_evidence.py today --mark --url <Tower-URL>` druckt `N screens changed (M merged, K in progress): <URL>`. Sie druckt höchstens einmal am Tag und nichts an einem Tag ohne neue sichtbare Änderung. Der Tag wird erst markiert, nachdem die Zeile ausgegeben ist. Wo `tower_ui.py` läuft (Modul `tower_ui`), sagen Befehl und Skill `/tower` dem Steward, sie zu senden.
- [recommended] **Digest-Abschnitt 6** zeigt die sichtbaren Paare, gruppiert nach Tag und Story.
  - Jedes Paar bekommt einen Nachher- und einen Vorher-Link: in CI die Blob-Ansicht auf GitHub, sonst einen Pfad relativ zur `-o`-Datei, mit eingebettetem Bild.
  - Der Abschnitt listet außerdem die `ui-check: n/a`-Gründe des Zeitfensters und die Zahl der Pixel-Baselines.
- [recommended] **Review-Bundle.**
  - Es listet jedes Evidenzverzeichnis eines Plans, ohne Plan die eigenen Paare des Bereichs.
  - Ein identisches Paar liest es als **INVISIBLE** („nur richtig, wenn der Plan sagt, dass sich nichts sichtbar ändert“). VOID bleibt für ein Bild unter mehreren Namen und für einen bekannten Leerzustand.
  - Jedes sichtbare Paar bekommt eine **VISUAL**-Zeile: NACHHER und VORHER öffnen und sagen, was das NACHHER zeigt.
  - Gemessen auf dem produktiven agy-Pfad (bwrap, Schema, keine Grants): Gemini nannte einen Code, der nur in den Pixeln des NACHHER stand, in 3 von 3 Versuchen, die Opus-Kontrolle ebenso. Darum gehört die visuelle Prüfung dem modellfremden Reviewer (`VISUAL_ROUTE = "reviewer"`).

*Remote-Lane (#497)*

- [required] **Die Laufumgebung ist eine Allowlist.** Der Wrapper auf dem Host startet unter `env -i` und `python3 -E -s`. Der Befehl, die Profil-Checks, `setup` und die Proben von doctor sehen nur `HOME USER LOGNAME SHELL TMPDIR`, `PATH=/usr/local/bin:/usr/bin:/bin`, den neuen Lane-Schlüssel `host_env` (Namen → Werte, `~/` auf dem Host aufgelöst) und die `env`-Namen des Aufrufers. Was der Lauf aus dem Login-Profil braucht, gehört jetzt in `host_env`. Der Profilvertrag hat sich geändert (`contract: 2`), der Fingerprint ändert sich also einmal.
- [recommended] **Eine Deadline je Lauf.** Sie ist das Frühere von dem neuen Lane-Schlüssel `run_timeout` (gezählt ab der ersten Zeile des ssh-Skripts auf dem Host) und `PROCESS_SUITE_DEADLINE` − 120 s. Die Suite des Trains (`_sh_verdict`) und der Re-Run der Heilung (`flakes.run_once`) exportieren `PROCESS_SUITE_DEADLINE` jetzt aus ihrem Timeout. Nach der Deadline beendet der Host den Lauf und meldet `deadline: <phase>`. Ein Host, der 45 s später nicht antwortet, wird lokal abgeschnitten. Beides endet mit 75, die Suite liest also abgebrochen, nie rot. Fetch und Aufräumen bleiben innerhalb der Deadline der Suite. Ein fehlerhaftes `PROCESS_SUITE_DEADLINE` ergibt Exit 2.
- [recommended] **Der Host beendet den ganzen Baum.** Der Wrapper ist ein Subreaper. Nach dem Befehl beendet er jeden Nachfahren (TERM, 5 s, KILL), auch `setsid`- und doppelt geforkte. Ein Überlebender wird auf dem Host vermerkt, vom nächsten Lauf beendet und als Warnung gemeldet, nie als Urteil. Der neue Lane-Schlüssel `runner` (ein argv, etwa ein Pid-Namespace-Wrapper) umschließt nur den Befehl. Er muss die uid des Wrappers behalten: Der Fingerprint und doctor prüfen das, und eine andere uid ist `env` (75).
- [recommended] **Fremde Pfade werden abgelehnt.** Jedes Pfad-Token im Befehl wird geprüft, auch innerhalb eines Worts (`json:/x`, `${A:-/x}`, `-I/x`, ein gequotetes `"/x"` in `sh -c`), ebenso die `env`-Werte des Aufrufers. Ein Pfad im Checkout wird wie bisher abgelehnt. Außerhalb davon passieren nur `/usr /bin /sbin /lib /lib32 /lib64 /etc /proc /sys`, `/dev/null`, `/dev/stdin`, `/dev/stdout`, `/dev/stderr`, `/dev/fd/*` und der neue Lane-Schlüssel `host_paths` (absolute Präfixe). Ein relatives `../`, das den Checkout verlässt, wird abgelehnt. Eine Ablehnung endet mit Exit 2, bevor etwas gepusht wird. Der Preis: Auch ein pfadförmiges Literal in Inline-Code wird abgelehnt. Der Ausweg ist ein `host_paths`-Präfix oder eine Skriptdatei.
- [recommended] **`lane.py run --out REL`.** Ein Ausgabeverzeichnis je Lauf, vorher geleert. Der Befehl bekommt `PROCESS_LANE_OUT` und `PROCESS_LANE_ROOT`. Nach einem gemessenen Lauf hält REL die Dateien des Laufs und `REL/.lane.json` (`root`, `lane`, `host`, `id`, `fp`, `exit`, bei einem Remote-Lauf auch `timing`), damit ein lokaler Nachschritt Host-Pfade relativieren kann. Nach 75 ist es leer. Auf einer Remote-Lane muss REL echt innerhalb eines `artifacts`-Pfads liegen. Eine lokale Lane hält denselben Vertrag.
- [recommended] **Ein gescheitertes Aufräumen ist nie das Urteil.** Ein geschuldetes Aufräumen, ein übrig gebliebener Prozess oder ignorierte Dateien, die der Befehl außerhalb von `artifacts`/`--out` hinterließ (`stray`, neuer Lane-Schlüssel `scratch` für Caches), ergibt eine `⚠`-Zeile. Geschuldete Aufräumarbeiten und Überbleibsel landen zusätzlich in `<git common dir>/process-lanes/remote/<lane>.cleanup.json`. Auch ein abgebrochener Lauf (Ctrl-C, ein beendeter Aufrufer) ist geschuldet, sein Klon wartet also nicht auf den 24-Stunden-Prune. Der nächste Lauf versucht je 20 geschuldete Läufe erneut. Der Tower zeigt `lane-cleanup` (high: ein Überbleibsel lebt nach einem späteren Lauf noch; medium: ein frisches Überbleibsel; low: nur geschuldetes Aufräumen).
- [recommended] **Doctor.** Sein Hinweis aus v2.117 ist umgedreht: Eine `merge_suite`, die selbst `lane.py run` umschließt, warnt jetzt, weil Zustand, den die Suite außerhalb des Klons hält, auf dem Host bleibt; besser jede Stage routen. ✗, wenn `run_timeout` ≥ `merge_suite_timeout` (Standard 3600 s) − 120 s. ✓/✗ für `runner`. ✗ für lebende Überbleibsel auf dem Host. `·` für geschuldetes Aufräumen und Laufordner älter als einen Tag. Die Proben laufen unter der Umgebung des Laufs.
- [recommended] **Ein unsicherer Remote-Lauf ist 75, nie rot.** Ein unerwarteter Fehler nach dem Push (ein Report, der zu tief verschachtelt ist, um ihn zu lesen, ein `.lane.json`, das sich bei voller Platte nicht schreiben lässt) endet mit 75 und einer Abbruchzeile, nicht mit einem Traceback und Exit 1.
- [recommended] **Der Lauf kann sein Urteil nicht fälschen.** Der Aufrufer schickt je Lauf eine frische Nonce über die stdin von ssh, nie in argv oder der Umgebung. Der Wrapper auf dem Host liest sie, bevor irgendetwas startet, der Befehl bekommt eine leere stdin, und nur ein Report mit der Nonce zählt. Außerdem muss die ssh-Sitzung so enden wie der Wrapper: mit dem Exit des Befehls bei einem gemessenen Lauf, sonst mit 75. Der Wrapper leert seinen eigenen Ausgabebereich nach dem Befehl, Dateien, die der Befehl dort abgelegt hat, werden also nie installiert. Was der Befehl ausgibt, etwa eine falsche `lane: remote …`-Zeile, entscheidet nichts.
- [optional] **Phasenzeiten.** Nach einem gemessenen Remote-Lauf zeigt eine eigene Zeile `lane: timing lane=<l> id=<id> queue=… push=… clone=… host_queue=… checks=… setup=… command=… reprobe=… collect=… ssh=… fetch=… cleanup=…` (Sekunden), wohin die Zeit ging, und `.lane.json` trägt dasselbe als `timing`. Die Zusammenfassungszeile `lane: remote …` bleibt unverändert.
- [optional] **Heal-Schlüssel.** `pytest_heal` bildet auch `--flag=wort:<Pfad im Klon>` ab, damit eine eingeengte Stage `--cov-report=json:$PROCESS_LANE_OUT/c.json` schreiben kann.

*Steward-Overlay (#484)*

- [required] **`docs/process/commands/steward.local.md` wird nicht mehr gelesen.** Das betrifft ein Projekt, das die Datei noch hat. Der Befehl und der Skill `/tower` lesen nur `docs/process/commands/tower.local.md`. Das Overlay-Gate (`check_overlays.py`) nennt ein übrig gebliebenes `steward.local.md` samt dem nötigen `git mv` und wird rot. Es verweigert `--stamp` dafür, und die Rehydrierung bietet die Datei nicht mehr an.

**Wirkung.** Eine UI-Änderung kann nicht ohne Bild ihres Ergebnisses oder ohne genannten Grund gemergt werden. Der Owner sieht jede sichtbare Änderung, gemergt oder in Arbeit, über den Tower auf dem Handy, bekommt einmal am Tag eine Zeile, wenn sich etwas geändert hat, und der Wochen-Digest listet dieselben Bilder. Eine Merge-Suite kann jede schwere Stage auf einen anderen Host routen und ihre Marker, ihren Retry und ihre Stores lokal behalten. Ein Hänger endet mit 75 vor dem Abbruch durch den Aufrufer, der Host bleibt sauber, und nichts aus dem Login-Profil oder dem Dateisystem des Gate-Hosts rutscht ungesehen in die Messung. Ein gescheitertes Aufräumen wird zur Warnung und zum Tower-Befund, nie zum Urteil. Das Steward-Overlay hat nur noch einen Namen.

**Geänderte Abschnitte.**
- `scripts/process/ui_evidence.py` (neu), `scripts/process/check_review.py` (D8-Arm, `plan_moves`), `scripts/process/check_ui.py` (`registries(root, ref)`), `scripts/process/human_digest.py` (Abschnitt 6), `scripts/process/make_review_bundle.py` (UI-Evidenz), `scripts/process/tower_ui.py` (Modul `tower_ui`: Screens changed, `/api/ui-image`), `scripts/process/dispatch.py` (die Execute-Freigabe nennt `ui_evidence.py check`)
- `scripts/process/lane.py`, `scripts/process/testing_config.py` (Lane-Schlüssel `runner`, `host_env`, `host_paths`, `run_timeout`, `scratch`; reserviert `PROCESS_LANE_OUT`, `PROCESS_LANE_ROOT`, `PROCESS_SUITE_DEADLINE`), `scripts/process/train.py` (`_sh_verdict`: Deadline-Export), `scripts/process/flakes.py` (`run_once`: Deadline-Export), `scripts/process/heal_plugin/pytest_heal.py` (`rel()`), `scripts/process/tower.py` (`FINDING_SOURCES`: `lane`)
- `scripts/process/check_overlays.py` (entfernte Overlay-Namen), `scripts/process/rehydrate.py` (über `overlays()`)
- `docs/process/definition-of-ready-and-done.md` (D8), `docs/process/review-checklist.md` (UI), `docs/process/journal-state-plans.md` (reviews), `docs/process/tower.md` (Minimal LAN view (`tower_ui.py`); Local findings), `docs/process/testing.md` (Areas; Test economy: „Remote lanes after v2.118“), `docs/process/overlays.md` (what turns the gate red)
- `.claude/commands/tower.md` und `.agents/skills/tower/SKILL.md` (/tower: Loop — die tägliche Screens-Zeile; der Overlay-Rückfall entfernt), `.claude/commands/execute.md` und der Execute-Skill (D8-Satz), `/quick`

**Update.** `template_update.py` wie gewohnt, danach die Migration. Ein Projekt, das v2.117 übersprungen hat, macht zuerst Block A; danach macht jedes Projekt Block B. Ein Overlay, das an einem geänderten Abschnitt verankert ist, wird neu gelesen und neu gestempelt; das Overlay-Gate nennt es.

**Migration.**
- **A. Von v2.116 oder früher kommend.** Zuerst die Schritte von v2.117 ausführen. Sie werden hier unverändert wiederholt, außer A2, das jetzt überall erforderlich ist, wo die Datei existiert. A1 und A3 gelten für jedes Projekt, A2 nur, wenn die Datei existiert; die übrigen nur, wo ihre Bedingung zutrifft oder das Projekt sie wählt.
   - A1. Erforderlich. Alte Kommandodateien entfernt: `test ! -e .claude/commands/steward.md && test ! -e .agents/skills/steward` gelingt. Ein Projekt, dem eine davon gehört (`.process-owned`), bekommt sie vom Update unverändert zurück. Es löscht sie von Hand, oder es benennt die eigene Kopie in `tower` um, ändert darin jedes `/steward` in `/tower` (Überschrift, `/loop`-Zeile) und zieht die Zeile in `.process-owned` mit. Prüfung: `! grep -q 'steward' .process-owned` und `! grep -rq '/steward' .claude/commands .agents/skills` gelingen.
   - A2. Nur erforderlich, wenn `docs/process/commands/steward.local.md` existiert (ab diesem Release wird die Datei gar nicht mehr gelesen, und das Overlay-Gate wird rot, solange sie existiert): per `git mv` nach `docs/process/commands/tower.local.md` verschieben, den Kopf auf `overlay-of: .claude/commands/tower.md` setzen (reines Antigravity-Projekt: `.agents/skills/tower/SKILL.md`), einen Anker auf `"# /steward"` in `"# /tower"` umbenennen, neu lesen, dann `python3 scripts/process/check_overlays.py --stamp docs/process/commands/tower.local.md`. Prüfung: `python3 scripts/process/check_overlays.py` ist grün.
   - A3. Erforderlich. Laufende Steward-Sitzungen: ein `/loop … /steward` beenden (es startet jetzt den Pull-Request-Wächter von Claude Code) und mit `/tower` neu starten. Prüfung: Die geplanten Aufgaben der Sitzung nennen kein `/steward` mehr, und `/tower` startet die Schleife des Stewards.
   - A4. Freiwillig, pro Stage (eingeengte Neuprüfung). Eine Stage der Merge-Suite wählen, deren Nachschritte nicht lesen, was ihre Tests erzeugt haben (Goldens, `git diff --exit-code`, Leck-, Dauer- oder Warnungsprüfungen). Sicherstellen, dass sie außer ihren Tests keinen Schritt hat, der die Stage rot machen kann, etwa eine Schwelle `--cov-fail-under` oder eine Zertifikatsprüfung. Hat sie einen, bleibt die Stage draußen. Nur die Schreibschritte ohne Urteil einklammern, etwa eine Trendzeile oder ein Coverage-Memo des Baums: `if [ -z "$$PROCESS_HEAL_NARROW" ]; then <Schreiben>; fi`. Dann `{"stage": "<stage>", "narrow": true}` in `red_ids` eintragen. Wahlweise `PROCESS_HEAL_STAGE=<stage>` im Rezept der Stage setzen. Prüfung: `grep -n PROCESS_HEAL_NARROW Makefile` zeigt nur Schreibzeilen, keine Schwelle und keine Prüfung. `python3 -c 'import sys; from pathlib import Path; sys.path.insert(0, "scripts/process"); import testing_config as t; print([e for e in t.load(Path("."))["red_ids"] if e.get("narrow")])'` nennt die Stage. Ein roter Lauf der Stage meldet `flakes: <n> failed test(s) in <stage>: …`, nicht `flakes: no narrowed re-run — …`.
   - A5. Freiwillig (Speicher). `"test_workers": <n>` in `testing.local.json` eintragen und `PROCESS_TEST_WORKERS` im pytest-Aufruf der Stage lesen. Prüfung: `grep -n PROCESS_TEST_WORKERS Makefile` zeigt den Aufruf.
   - A6. Nur erforderlich, wenn `red_ids` die Schlüssel `junit` oder `retry` enthält (eine frühere, nie veröffentlichte Form): durch `"narrow": true` ersetzen. Prüfung: `! grep -nE '"(junit|retry)"' docs/process/testing.local.json`.
   - A7. Nur erforderlich für ein Projekt, das `docs/process/model-policy.json` (oder die Codex-/agy-Policy) in `.process-owned` führt und Routing oder agy-Freigaben will: die neuen Schlüssel aus dem Template übernehmen — `review_routing`, `effort_defaults`, für agy `phases`, `review_timeout_minutes`, `grant_grace_minutes`; für Codex `-c model_reasoning_effort={effort}` in beiden Befehlen. Prüfung: `grep -c '"review_routing"' docs/process/model-policy.json` gibt 1 aus, und `python3 scripts/process/dispatch.py start --issue <n> --phase review --dry-run` gibt eine Zeile `review route —` aus.
   - A8. Nur erforderlich für ein Projekt, dessen lokales agy-Overlay ein oberstes `command` setzt: Für Brainstorm, Plan, Execute und Review gewinnt jetzt `phases.<phase>.command` aus dem Template — den Befehl nach `phases.<phase>.command` verschieben und ein eigenes `--settings …` durch `{settings}` ersetzen (seine Schlüssel nach `allow_extra`). Prüfung: Der Dry-Run nennt weder „grants are NOT applied“ noch einen unerwarteten Befehl.
   - A9. Empfohlen, nur für ein Projekt, dessen lokales Codex-`command` kein `{effort}` hat: `-c model_reasoning_effort={effort}` vor `{prompt}` ergänzen (sonst fällt der Aufwand mit einem Hinweis weg). Prüfung: Die Dry-Run-argv eines Reviews zeigt `model_reasoning_effort=medium`.
   - A10. Empfohlen: Reviews nicht mehr von Hand mit `--harness` starten; ein Projekt, das jedes Review auf seinem eigenen Harness will, setzt `"review_routing": {"review": ["claude"], "plan_review": ["claude"]}` in `model-policy.local.json`. Prüfung: Der Dry-Run nennt den gewählten Harness und den Grund.
   - A11. Freiwillig, um eine entfernte Lane einzuführen (eine bestehende `lanes`-Konfiguration ohne `host` funktioniert unverändert):
     - A11.1. Den Host einrichten (Pakete, Git-Identität, `/tmp` auf der Platte, derselbe Python-Build) und dort `git init --bare <remote_root>/repo.git` ausführen.
     - A11.2. Die Lane-Schlüssel in `docs/process/testing.local.json` eintragen und die Datei committen; ein Projekt, das sie ausschließt, muss sie zuerst tracken. Prüfung: `python3 scripts/process/lane.py doctor --lane full` endet mit 0 und zeigt `✓ docs/process/testing.local.json is HEAD's`.
     - A11.3. Die schweren Befehle über `scripts/process/lane.py run --lane full -- …` leiten und jeder eingeengten Stage, die dort läuft, `"lane": "full"` in ihrem `red_ids`-Eintrag geben. Prüfung: `lane.py doctor` zeigt weder den `merge_suite`-Hinweis noch den `red_ids`-Lane-Hinweis. Hinweis: Ab v2.118 warnt doctor umgekehrt: Seine `merge_suite`-Zeile meldet jetzt eine Suite, die `lane.py run` um sich selbst legt, ihr Fehlen zeigt also nicht mehr, dass etwas geroutet ist. Jede Stage wie in B6 routen; die Prüfung von B6 zeigt es.
     - A11.4. Nach jeder Neueinrichtung die Prüfung aus A11.2 wiederholen.
   - A12. Empfohlen: einen laufenden `tower_ui.py`-Server neu starten, damit er den neuen Code ausführt. Prüfung: Der Kopf der Seite zeigt „as of N s ago“ und die Abschnitte Waiting, Working und Leftovers.
   - A13. Empfohlen: Ein Server, der mit langem `--cache-seconds` gestartet wurde (etwa 900, als Behelf für langsame Builds), lässt ihn weg; der Standard genügt jetzt. Prüfung: `pgrep -af tower_ui.py` zeigt kein `--cache-seconds`.
   - A14. Nur erforderlich für ein laufendes Template-Update, das seine eigene Gate-Änderung auf das Release zurückgeführt hat: Dieser Pfad wechselt von Migration zu Projekt-Delta, damit ändert sich der Fingerabdruck der Bestätigung. `uv run --script scripts/process/template_verify.py --base <integration-base> --ack <owner>` ausführen, dann die Bestätigung committen. Prüfung: `uv run --script scripts/process/template_verify.py --base <integration-base>` meldet kein `ack_expired`.
   - A15. Freiwillig: Ein Projekt, das die alte Cross-Model-Schwelle will, setzt `review_evidence.cross_model_from_tier` in `docs/process/model-policy.local.json`. Prüfung: `grep -n cross_model_from_tier docs/process/model-policy.local.json` zeigt den gewünschten Wert oder nichts.
- **B. Jedes Projekt (auch von v2.117 kommend).**
   - B1. Nur erforderlich, wenn `docs/process/commands/steward.local.md` noch existiert: A2 ausführen. Prüfung: `test ! -e docs/process/commands/steward.local.md` gelingt und `python3 scripts/process/check_overlays.py` ist grün.
   - B2. Erforderlich. **UI deklarieren.** Ohne das bleibt das D8-Gate aus und sagt es. `docs/process/testing.local.json` trägt `areas.ui` mit den Globs der Screens, oder `"ui": []`, wenn das Repository keine hat, oder einen Design-Contract mit `paths`. Die Datei committen: Der Merge-Train und verlinkte Worktrees sehen nur eine committete. Prüfung: `uv run scripts/process/ui_evidence.py check` druckt `D8: armed (N globs)` oder `D8: no UI in this repository`, nie `D8 unarmed` und keinen Hinweis `is not committed`; mit einer `testing.local.json` druckt `git status --porcelain --ignored -- docs/process/testing.local.json` nichts.
   - B3. Erforderlich. **Offene UI-Branches.** Vor dem Merge jedes offenen UI-Branches, sobald er das Update enthält, auf ihm das Vorher/Nachher-Paar unter `.process-work/reviews/<slug oder branch-leaf>/` ergänzen. Wo sich nichts sichtbar geändert hat, `ui-check: n/a — <Grund>` in seinen Plan schreiben, ohne Plan in eine Commit-Nachricht. Prüfung: Auf jedem solchen Branch endet `uv run scripts/process/ui_evidence.py check` mit 0 und druckt `D8: armed (N globs)` oder `D8: no UI in this repository`.
   - B4. Nur erforderlich für ein Projekt mit Remote-Lane (eine Lane mit `host`). Alles, was der Lauf aus dem Login-Profil des Hosts braucht (ein Toolchain-`PATH`, ein Cache-Verzeichnis), in das `host_env` der Lane schreiben, `docs/process/testing.local.json` committen, dann `python3 scripts/process/lane.py doctor --lane <name>` ausführen. Prüfung: doctor endet mit 0, gibt `· fingerprint … cached` aus und keine `✗`-Zeile. Ein Projekt ohne Remote-Lane hat hier nichts zu tun: Seine Schlüssel und Zertifikate bleiben unverändert.
   - B5. Nur erforderlich für ein Projekt mit Remote-Lane, dessen Befehle einen Pfad außerhalb des Checkouts nennen (ein Werkzeug unter `/opt` oder `/srv`, ein Host-Cache). Sein Präfix in `host_paths` eintragen, oder ihn relativ bzw. unter `$PROCESS_LANE_OUT` schreiben. Prüfung: `python3 scripts/process/lane.py run --lane <name> -- <dein Befehl>` endet nicht mit Exit 2 und „outside the checkout“.
   - B6. Empfohlen für eine Suite, die `lane.py run` um sich selbst legt: stattdessen jede schwere Stage routen (`python3 scripts/process/lane.py run --lane <name> --out <Verzeichnis strikt innerhalb eines deklarierten artifacts-Pfads>/<stage> -- …` im Rezept der Stage) und Ausgaben aus `--out` lesen. Prüfung: `python3 scripts/process/lane.py doctor --lane <name>` zeigt keine Zeile „wraps `lane.py run`“.
   - B7. Empfohlen: `run_timeout` einer Remote-Lane unter `merge_suite_timeout` − 120 s setzen (Standard 3480 s). Prüfung: doctor zeigt weder eine Zeile `✗ run_timeout` noch eine Zeile `` · hint: no `run_timeout` ``.
   - B8. Freiwillig: Die Zeile `⚠ … stay on the host` des ersten gerouteten Laufs listet ignorierte Dateien, die die Stages außerhalb von `--out` schreiben. Jede, die ein Nachschritt liest, unter `$PROCESS_LANE_OUT` verlegen, und jeden reinen Cache in `scratch` eintragen. Prüfung: Der zweite Lauf zeigt keine solche Zeile.
   - B9. Empfohlen: einen laufenden `tower_ui.py` neu starten. Prüfung: `curl -s <Tower-URL>/api/state` enthält den Schlüssel `"screens"`.

**Restrisiken.**
- Eine nicht committete `testing.local.json` macht D8 nur in dem Checkout scharf, der sie hat; verlinkte Worktrees und der Merge-Train sehen sie nicht, darum verlangt B2 sie committet.
- Codex ist nicht gemessen (sein Guthaben ist aufgebraucht). Es bekommt keinen Bildanhang; ein Folgeauftrag misst es mit `tools/seed_visual_review.py`.
- Screenshots sind für jeden im LAN lesbar (Owner-Entscheidung). Ausgeliefert werden nur gelistete Paar-Blobs, und `--auth-all` sperrt sie weiterhin.
- Sichtbarkeit gibt es nur für PNG. Paare aus JPEG/WebP/GIF werden immer gezeigt, als „not measured“. Die Schwelle ist an einem Downstream-Paar plus synthetischen Tests kalibriert.
- Das Gate prüft Vorhandensein, Frische und Bytes, keine Pixel. Eine neu kodierte Kopie oder ein veraltetes Rendering kommt durch. Das Bundle listet ihre Pfade, markiert sie aber weder als INVISIBLE (das gilt nur für byte-gleiche Paare) noch als VISUAL; bei Tier 0–1 schaut niemand hin (vom Owner akzeptiert).
- Ein Nachher-Bild, das aus älterer Historie zurückgeholt wurde (nicht im Basis-Tree), besteht die Frischeprüfung.
- In CI datiert der Digest ein Paar nach seinem Commit (dort gibt es keinen dauerhaften Cache); Tower und Tageszeile nutzen „zuerst gesehen“.
- Ein veralteter Worktree behält seine alte Story unter „In progress“, bis sein Branch weg ist.
- Zwei ehrliche Zustände, die gleich aussehen, lesen sich als VOID, ein falsches Rot, das der Agent sieht.
- Ob eine GitHub-Step-Summary Bilder eines privaten Repositorys zeigt, ist ungeprüft; der Digest nutzt Links.
- Ein Fehler des Screens-Jobs zeigt sich als Fehler im Feld `screens` und als leerer Abschnitt, nicht als Befund unter Needs attention.
- Eine sichtbare Änderung, die ein gefälschter Commit-Betreff `train: merge` auf dem Branch selbst von ihrem Plan trennt, besteht D8; der falsche Merge bleibt in der Historie.
- Einen Pfad, den die Shell des Hosts aus lokalen Teilen zusammensetzt (`"$A$B"`), sieht die Pfadprüfung nicht.
- Root-eigene Überlebende, die `runner` nicht einschließt, kann das Template nicht beenden (es ruft nie `sudo`). Sie bleiben ein hoher Befund und eine Warnung bei jedem Lauf, bis jemand sie entfernt.
- Ein Daemon, den `setup` startet, stirbt mit dem Durchgang vor dem Befehl. Dienste auf dem Host bereitstellen, nicht in `setup`.
- Ignorierte Dateien außerhalb von `--out` sind eine Warnung, kein 75. Ein Nachschritt, der eine davon liest, kann eine veraltete lokale Kopie lesen.
- Jede geroutete Stage zahlt ihren eigenen Klon und ihr eigenes `setup`.
- Eine lokale Lane behält einen Hänger als rot (Abbruch durch den Aufrufer). Nur Remote-Lanes bekommen die Deadline-Klasse.
- Mehr als 200 geschuldete Aufräumarbeiten: Die ältesten gehen an den 24-Stunden-Prune des Hosts.
- Ein Lauf, der abgebrochen wird, während sein Clone noch geschrieben wird, kann diesen Clone auf dem Host zurücklassen: Der nächste Lauf hat die geschuldete ID schon gestrichen. Das kostet nur Plattenplatz; solche Ordner von Hand entfernen.
- Ein Prozess, den der Kill-Walk nicht beenden konnte, kann zwischen dem Leeren des Ausgabebereichs und dem Manifest noch hineinschreiben. Auf einem Host mit `kernel.yama.ptrace_scope=0` könnte ein Befehl die Nonce aus dem Speicher seines Wrappers lesen. Beides braucht eine feindliche Suite.
- `clone` in den Phasenzeiten zählt ganze Sekunden und enthält den Start des Wrappers.
- Das `repo.git` des Hosts wird ganz geklont, ein verirrtes `refs/heads/*` darin erscheint also als `origin/*` im Klon des Laufs. `remote_root` bleibt der Lane vorbehalten.
- Ein absoluter Pfad, der in `sh -c` durch leere Anführungszeichen getrennt ist (`/usr/.""./x`) oder als `file:///x` bzw. `://x` in einer Doppelpunkt-Liste steht, wird von der Pfadprüfung nicht gesehen.

Details: [Plan](docs/analysis/2026-12-01-v2.118.md) mit den Teilen [ui](docs/analysis/2026-12-01-v2.118-ui.md), [lane](docs/analysis/2026-12-01-v2.118-lane.md); #495, #497, #484

## v2.117.0 — Steward auf `/tower`, verständliche Owner-Fragen, schnellere rote Läufe, eine aktuelle Tower-Ansicht, Cross-Model-Reviews und entfernte Lanes · 2026-12-01

**Warum.** Claude Code bringt jetzt ein eingebautes `/steward` mit, einen Wächter für einen einzelnen Pull Request; wer im Projekt `/steward` tippte, startete nichts: „A custom /steward isn't loaded, because Claude Code has a built-in command of that name. To use the custom one, rename it.“ Ein Steward gab die Blockade eines Plan-Reviews fast wörtlich an den Owner weiter, und der Owner konnte nicht einmal einschätzen, ob das überhaupt ein Problem ist; das Steward-Kommando verlangte „relay complete to the owner immediately“, während `tower.md` schon sagte, dass der Steward technische Fragen eines Workers selbst entscheidet. Ein wackliger Test in einer langen Stage der Merge-Suite kostete einen vollen Neulauf von 29 Minuten, und einmal ging stattdessen ein Deploy mit `SKIP_COVERAGE_GATE=1` hinaus; Abbrüche wegen Speichermangels wurden Tests angelastet, und liegengebliebene Checkouts in einem `/tmp` im RAM belegten auf einem Host 11 GB. Mit vier laufenden Workern zeigte die LAN-Ansicht des Towers fast nur `stale`, `blocked` oder `idle`, Minuten alt. Eine Planprüfung hing eine Stunde lang an einem Berechtigungsdialog von Antigravity (`agy`), Reviews wurden von Hand an Codex oder Gemini verteilt, und nur ein Codex-Review wurde automatisch attestiert. `attest.py` kostete unnötige Runden, und ein erklärtes `cross-model` wurde nie gegen den Autor des Codes geprüft. Die volle Suite eines Projekts braucht mehr Speicher und Zeit, als die Maschine der Agenten hergibt, und ein Lauf von Hand auf einem anderen Rechner hinterließ keinen Beleg, dem die Gates trauen konnten.

**Was sich ändert.**

*Steward und Owner*
- [required] **Das Steward-Kommando heißt `/tower`**, in Claude Code und Antigravity (`.claude/commands/tower.md`, `.agents/skills/tower/`). Die Rolle heißt weiter Steward. Doku, `BOOTSTRAP.md` und die Loop-Zeile (`/loop 30m /tower`) ziehen mit. Ein Update entfernt die alten Kommandodateien.
- [required] **Sein Overlay zieht nach `docs/process/commands/tower.local.md` um.** Bis v2.118 (#484) liest das Kommando auch ein altes `steward.local.md`. Das Overlay-Gate wird darauf rot und nennt das verschwundene `overlay-of:`-Ziel, bis es umgezogen ist.
- [recommended] **Der Steward sortiert jede Worker-Frage zuerst** (`tower.md`, „A worker's decision partner“, jetzt der eine Ort dafür: Start-Prompt der Worker, der Tower-Befund `question`, `/plan` und `/execute` verweisen dorthin, statt eine ältere Regel zu wiederholen): Eine technische Frage (wie, nicht was) entscheidet er selbst als `DECISION <date> steward: …` und sagt dem Owner in höchstens zwei verständlichen Sätzen, was er entschieden hat. Der Owner kann widersprechen. Beim Owner bleiben Ziele, Prioritäten über die bestehenden Regeln hinaus, Geschmack (UI/UX), Produkt- und Kompatibilitätszusagen, Kosten oder Risiken, die er trägt, destruktive Schritte und jeder Schritt, den ein Gate nur auf das Wort des Owners hin geht (`DECISION <date> owner:`-Zeilen, `attest.py --exception`, `--over-wip`, Erweitern des Mandats, Untergrenzen, Budgets, Release). Eine `owner`-Zeile schreibt der Steward nie für sich selbst.
- [recommended] **Eine Owner-Frage kommt in der Sprache des Owners:** der Rahmen in Alltagssprache, bei Prozessfragen der Ablauf mit „hier stehen wir“, je Option die Folge, die der Owner spürt (Zeit, Kosten, Risiko, was Nutzer merken), nichts unübersetzt, die Empfehlung zuerst und vor einer UI/UX-Frage ein sichtbarer Entwurf. In Claude Code kommen Skizzen und Mockups in die Vorschau der `AskUserQuestion`-Optionen. Steward-Kommando, Antigravity-Skill, `AGENTS.md` und die Copilot-Anweisungen verweisen auf diese Regel und behalten die Leitplanken für das Weiterleiten.

*Rote Läufe, Speicher und Temp-Bereich*
- [recommended] **Ein roter Lauf kann nur das Gescheiterte neu prüfen, pro Stage zuschaltbar.** Eine einzige Wiederholungsregel gilt für die Merge-Suite des Zugs, `finish --tests` und die Schritte von `test_select`. Nach einem roten Lauf läuft der ganze Befehl noch einmal mit `PROCESS_HEAL_NARROW=1`. Jede pytest-Sitzung, die sicher eingeengt werden kann, führt dann nur ihre gescheiterten Tests aus, insgesamt höchstens fünf; alles andere läuft ganz. Ein Projekt schaltet eine Einheit mit `{"stage": "<stage>", "narrow": true}` in `red_ids` (`docs/process/testing.local.json`) zu, für einen Schritt von `test_select` mit `{"stack": "<name>", "narrow": true}`, wahlweise mit `"lane"`. Ohne diesen Eintrag ändert sich nichts. Alles Weitere prüft das Werkzeug selbst: Eine Sitzung, die früh abbrach, einen Setup- oder Sammelfehler hatte oder mehr als fünf Tests verlor, läuft ganz. Ein grüner Neulauf zertifiziert den Baum, auch für den Merge. Das Zertifikat trägt `retried` und `first_log`. Jeder geheilte Test landet in `<git-common-dir>/process-flakes.jsonl` und wird als „flaky — a defect“ ausgegeben; drei Heilungen in 14 Tagen ergeben einen `flaky`-Befund im Tower. Ein Test, der erneut scheitert, ist echtes Rot.
- [required] **Unter `PROCESS_HEAL_NARROW` darf ein Rezept nur Schritte auslassen, die die Stage nicht rot machen können**: eine Trendzeile, einen Bericht, das Schreiben eines Memos oder Zertifikats. Es muss ein Schreiben auslassen, das den eingeengten Lauf als volle Messung festhielte, etwa ein Coverage-Memo des Baums. Es darf nie eine Schwelle (`--cov-fail-under`), eine Zertifikatsprüfung oder eine Diff- oder Leckprüfung auslassen. Eine Stage mit einem solchen Schritt setzt kein `narrow`, es sei denn, der Schritt läuft im eingeengten Lauf weiter und kann dort scheitern. Eine ausgelassene Prüfung sieht das Werkzeug nicht; der Eintrag ist das Wort des Projekts.
- [required] **Ein Abbruch wegen Speichermangels ist ein Umgebungsabbruch, nie ein roter Test.** Dazu zählen Exit 137 oder −9, `Error 137` oder `Killed` von make auf jeder Ebene und ein Anstieg des `oom_kill`-Zählers des Hosts. Niemand wird beschuldigt. `finish` und `test_select` wiederholen einmal und enden nach einem zweiten Abbruch mit Exit 75. `"test_workers": <n>` in `testing.local.json` exportiert `PROCESS_TEST_WORKERS`, für die Wiederholung halbiert; das eigene Test-Kommando liest es (`pytest -n "${PROCESS_TEST_WORKERS:-4}"`). Ein Timeout bleibt rot.
- [required] **Wechselt der Lane-Host während eines Laufs, gibt es kein Zertifikat.** Der Lane-Host wird vor jedem zertifizierenden Lauf gelesen und muss danach derselbe sein.
- [recommended] **Der Temp-Bereich bleibt sauber.** `scripts/process/tidy.py --tmp` listet die eigenen Reste im Temp-Bereich, RAM zuerst, jeden mit dem Grund, warum er bleibt. `--tmp --yes` entfernt nur Ordner, die nachweislich ungenutzt sind und nichts enthalten, was dem Projekt fehlt. Es behält verschachtelte Repositories, registrierte und verknüpfte Worktrees sowie Klone mit lokalen Commits, Stash oder Änderungen. Der Steward darf es ohne Rückfrage ausführen. Der Tower zeigt `leftover-tmp` (hoch im RAM, niedrig auf der Platte) und `tmp-in-ram`. Die neue Regel: nie Checkouts, Worktrees oder Build-Ausgaben auf ein tmpfs legen. Scratch-Ordner mit `mktemp -d` anlegen und am Ende des Laufs entfernen.

*Die Tower-Ansicht*
- [recommended] **Eine Statusregel** (`tower_ui.py`): Das neuere Wort gewinnt gegen den Start der Session. Ein `blocked`- oder `failed`-Report oder ein Train-Hold, der nach dem Start der aktuellen Session geschrieben wurde, zeigt sich so; ein älterer erscheint als `earlier: …` unter `running`. Ein Lauf, dessen Session weg oder tot ist, ohne eigenen Report und mit nicht beendeter Phase, ist `ended` statt `idle`. Ein beschäftigter Prozess in einem Worktree ohne Record hebt `idle` auf `running`.
- [recommended] **Wer auf wen wartet:** Jede Zeile trägt `waits_on` (`permission` mit dem Ziel des Prompts, `steward` oder `train`) samt Grund. Die Seite hat Abschnitte: Waiting (wartende Zeilen und die offenen `DECISION NEEDED`-Fragen), Working (mit Minuten ohne Ausgabe), Needs attention (Funde, für die keine Zeile spricht, auch jeder hohe oder mittlere Fund auf einer Zeile, deren Status ihn nicht zeigt), Idle worktrees und Leftovers. Leftovers sind eingeklappt: untätige Zeilen ohne Session, ohne beschäftigten Prozess und ohne hohen oder mittleren Fund, seit 6 Stunden still. Jede Zeile nennt die Prozesse in ihrem Worktree (systemd-Unit oder Befehlsname, nie Argumente).
- [recommended] **Eine Frage steht beim Branch, der sie gestellt hat.** Eine Plan-Kopie, die ein Branch unverändert von `main` geerbt hat, fragt für diesen Branch nichts. Die eigene Frage von `main` bleibt bei `main`, und ein stiller Worker auf einem anderen Branch bekommt weiterhin `question-unrouted` (high).
- [recommended] **Pläne einer Zeile:** Ein Branch, dessen Name keine Issue auflöst (`plan/…`, `fix/…`), bekommt die Pläne, die er selbst geändert hat, committet oder nicht (zuerst gilt die Zuordnung aus #472). Ein Branch ohne eigene Commits hat nichts in Flight, nicht „paths unknown“.
- [recommended] **Aktualität:** Ein Builder im Hintergrund baut die Tabelle einmal für beide Ansichten. Eine Anfrage wird sofort aus dem letzten Stand beantwortet, mit „as of N s ago“ und „loading…“; die langsamen Abschnitte (lokale Checks, Codex-Spuren, Lanes, Fundquellen) frischen sich im eigenen Takt auf und zeigen ihr eigenes Alter. Pläne werden einmal je Inhalt gelesen. Auf einem synthetischen Klon (10 Worktrees, 500 Pläne) fiel das Alter auf dem Schirm von p95 36 s auf 13 s.
- [recommended] **Unlock und Logs:** Unlock antwortet sofort (eine reservierte Verbindung dient nur der Token-Prüfung) und zeigt „checking…“, 429 oder 503 mit der Wartezeit. Ein offenes Log lässt sich live verfolgen: alle 2 s, die letzten 200 Zeilen, ans Ende geheftet, bis man hochscrollt. Lock verwirft den entsperrten Stand und jede noch laufende Antwort.
- [optional] **Fundquellen für Module** (`tower.py`, `FINDING_SOURCES`): Ein Template-Modul kann Funde mit optionalem `branch`, `paths`, `bytes`, `ram` und `test_id` beisteuern; jede Quelle läuft unter eigenem Timeout und kostet bei einem Fehler einen niedrigen `local-findings-error`, nie die Tabelle. `tmp_scan` (temporäre Reste) läuft bei jeder langsamen Auffrischung mit 10 s Timeout und behält nur seinen eigenen Cache, sodass ein Entfernen mit `tidy.py --tmp --yes` sofort sichtbar ist; `flakes` wird 300 s wiederverwendet.
- [optional] **Die Prompt-Erkennung** liest die letzten 30 Bildschirmzeilen (bisher 15) und nimmt zuerst ein vom Harness aufgezeichnetes `pending_prompt`.

*Harnesses und Review-Verteilung*
- [recommended] **Reviews gehen von selbst an eine andere Modellfamilie.** Ein Review ohne `--harness` läuft auf dem ersten Harness aus dem neuen `review_routing` der Policy, der auf dem Host eingerichtet ist und einer anderen Familie angehört als die Autoren: Planprüfungen Codex → agy → Claude, Code-Reviews agy → Codex → Claude. Jeder übersprungene Kandidat steht im `route` des Laufs; `--harness` gewinnt weiterhin. Ab Tier 3 bekommt eine auf einem anderen Harness bestandene Planprüfung zusätzlich eine zweite Claude-Prüfung desselben Plantexts, bevor `execute` startet; `execute` wartet auf deren eigenen Pass.
- [recommended] **agy-Reviews werden wie Codex-Reviews attestiert.** Sie laufen unter demselben Supervisor im Print-Modus mit Ausgabeschema, in einer schreibgeschützten `bwrap`-Sandbox (Host nur lesbar, eigener Prozess-Namensraum, tmux, Session-Bus und Agent-Sockets verborgen), und `dispatch.py handoff <branch>` prüft, attestiert und pusht sie. Ohne `bwrap` überspringt die Route agy.
- [recommended] **agy-Worker bekommen eigene Freigaben pro Lauf.** Brainstorm, Plan und Execute laufen als `agy -i` in tmux mit einer Settings-Datei pro Lauf, die nur dem Worktree vertraut und erlaubt, was der Prompt der Phase nennt; weitere Freigaben gehören in `allow_extra.<phase>`. Das ist keine Sicherheitsgrenze — `main` schützt nur der serverseitige Branch-Schutz.
- [recommended] **Ein wartender agy-Dialog wird sichtbar.** `dispatch.py watch-prompts` (läuft in `autopilot`) hält ihn als `pending_prompt` des Laufs fest (Ziel, Text, seit), den der Tower zeigt; ein Dialog, der nach `grant_grace_minutes` (2) noch offen ist, beendet den Lauf mit einem `failed`-Bericht `needs grant <Ziel>`.
- [optional] **Aufwand pro Review.** Codex-Befehle übergeben `-c model_reasoning_effort={effort}`; eine Zelle ohne Aufwand nimmt `effort_defaults` (`medium` für Review und Planprüfung; ein lokales `{}` leert sie). Eine Tier-3-Planprüfung hat eine eigene Zelle `plan_review` (Codex: `gpt-6-sol`); eine Zelle darf ihren `harness` nennen.

*Review-Belege (`attest.py`)*
- [recommended] **Bereich aus dem, was der Reviewer sah** (`attest.py`). Ohne `--base`/`--head` und ohne Bundle nimmt attest den Bereich aus der Kopfzeile `artifact: base=… head=…` des mitgegebenen Berichts. Ein kurzer Hex-SHA wird aufgelöst und ausgegeben. Eine Ref wie `HEAD` oder ein Branch-Name zählt nur, wenn Bundle oder Bericht denselben Commit nennen. Berichte, die verschiedene Bereiche nennen, werden abgelehnt.
- [recommended] **Work-ID beim Plan-Review.** `--plan-review` hängt `-plan` an `--work` an, also die schlichte ID übergeben. `--work X-plan` wird jetzt einmal als `X-plan` geschrieben. Ein Plan, dessen eigener Slug auf `-plan` endet, behält seinen Namen, und passen beide Lesarten auf einen Plan, lehnt attest ab und nennt beide.
- [recommended] **Alle Ablehnungen in einem Lauf.** Ein fehlerhaftes Feld verdeckt die Evidenz-Ablehnungen nicht mehr. Die Ablehnung am Runden-Limit nennt jede akzeptierte ID, und ein Plan-Review bekommt keinen „no root cause“-Hinweis.
- [recommended] **Gate-Code wird benannt.** Nennt ein Plantext Gate-Code, nennt die Ablehnung das Token und seine Zeile und verweist auf `skipped cross-model work=<id>-plan: <Grund>`. Bei einem Template-Update, dessen Gate-Code genau dem Release entspricht, sagt die Meldung zum fehlenden REFUTE das. Diese Prüfung läuft nur, wenn ein REFUTE geschuldet ist und fehlt, mit 60 s Frist, und behält im Zweifel den alten Text.
- [required] **Eigene Gate-Änderung zurück auf das Release ist Tier 2** (`template_verify.py`). Vier Bedingungen müssen gelten: Das Release liefert die Datei, der Stand gleicht dem neuen Release Byte für Byte, die gespeicherten Antworten sind unverändert, und der Pfad ist weder owned noch reserviert. Der Pfad bleibt dann im Projekt-Delta, ein Tier-2-Review des Update-Bereichs deckt ihn ab. Wer die eigene Änderung behält oder eine nur im Projekt vorhandene Gate-Datei löscht, bleibt bei Tier 3.
- [recommended] **Die Familie des Autors wird gemessen** (Tier 2+). attest liest die Report-Zeilen der Arbeit: dieser Branch, seit der Base, lokal und veröffentlicht. Ein erklärtes `cross-model`, dessen gemessener Autor aus der Familie des Reviewers stammt, wird abgelehnt: zuerst die Cross-Model-Prüfung attestieren. Ist eine Cross-Model-Prüfung desselben Inhalts aufgezeichnet, wird eine zweite Prüfung derselben Familie als `single-family` geschrieben und braucht keine Skip-Zeile. Dafür schreibt attest nach jedem Pass ab Tier 2 eine `FAMILY`-Zeile. Ist der Autor nicht gemessen, gibt attest einen Hinweis aus, und die Erklärung bleibt stehen.
- [required] **Cross-Model ab Tier 2** (`model-policy.json`: `review_evidence.cross_model_from_tier: 2`, bisher 3). Ein Tier-2-Code-Review von Gate-Code braucht jetzt `cross-model` oder `single-family` mit `skipped cross-model work=<id>: <Grund>`. Ein Branch behält den Wert der Policy an seiner Base, bis er rebased, und ein Projekt kann in `model-policy.local.json` einen eigenen Wert setzen.
- [optional] **Ein Fix nach einem Pass kann die Zeilen des bestandenen Berichts übernehmen.** Ein neuer Review-Bericht mit der Kopfzeile `carries: .process-work/reviews/<bestandener Bericht>.md` übernimmt dessen `AC-<n>`-Zeilen. Er braucht außerdem eine `artifact:`-Kopfzeile mit dem attestierten Bereich und nennt, was der Fix berührt hat. attest prüft jeden übernommenen Test am neuen Head erneut. Es lehnt die Übernahme ab, sodass jede Zeile neu zu nennen ist, wenn:
  - der Fix einen Test, einen Test-Helfer, Testdaten oder Fixtures, eine Runner- oder CI-Konfiguration oder `docs/process/testing.json` berührt;
  - sich Plan oder Spec seit dem Pass geändert haben;
  - der übernehmende Bericht neben einem anderen Review-Bericht mitgeht.

  Der Bericht einer früheren Prüfung, der unverändert erneut mitgeht, liefert keine Zeilen. Übernehmen kann nur ein Reviewer, der seinen eigenen Bericht schreibt; der beaufsichtigte Codex-/Antigravity-Bericht hat kein `carries:`-Feld.
- [optional] `compact_journal.py` behält `FAMILY`-Zeilen wie `REVIEW`-Zeilen.

*Entfernte Test-Lanes*
- [optional] **Eine Lane kann über ssh auf einem anderen Host laufen.** Eine Lane in `docs/process/testing.local.json` mit `host` und `remote_root` schickt `lane.py run --lane <name> -- …` an diesen Host. Der Host bekommt genau den Commit und führt ihn in einem frischen Klon unter seiner eigenen Warteschlange aus. Vor dem Befehl prüft er sich selbst: Git-Identität, ein Temp-Verzeichnis nicht im RAM, `require`, `match_local` (Ausgaben, die denen dieser Maschine gleichen müssen, etwa der Python-Build), `setup`, die Preflights des Projekts. Die Ausgabe kommt live zurück, der Exit-Code geht durch. Deklarierte `artifacts`, `red_ids`-Berichte und die Stufen-Records der Merge-Suite kommen ganz oder gar nicht zurück; nur die Variablen in `env` reisen mit. Weitere Schlüssel: `tools` (die Befehle, deren Ausgabe der Fingerabdruck des Hosts ist), `busy_window` mit `policy: defer` und `PROCESS_LANE_SSH` für den ssh-Befehl. Alles, was einen Lauf zu keiner Messung macht, ist Exit 75 mit einer `lane-busy … remote`-Zeile, nie grün und nie rot: Host belegt oder nicht erreichbar, Verbindung abgerissen, eine Prüfung fehlgeschlagen, Werkzeuge während des Laufs geändert. Eine Lane ohne `host` verhält sich wie bisher.
- [optional] **Nur committete Regeln reisen.** Ein entfernter Lauf verweigert einen schmutzigen Arbeitsbaum und eine `testing.local.json`, die nicht genau die committete ist (untracked, ausgeschlossen oder skip-worktree). Sonst prüfte der Host nach anderen Regeln, als die Gates lesen.
- [optional] **`lane.py doctor --lane <name>`** prüft einen Host nur lesend (ssh, das Bare-Repo, das Profil, ob die Konfiguration die committete ist) und speichert seinen Fingerabdruck. Nach jeder (Neu-)Einrichtung ausführen.
- [optional] **Belege nennen den Host.** Zertifikate, das Memo des Zugs und Pre-Push-Stempel aus einem entfernten Lauf hängen am Fingerabdruck des Hosts. Ein neu eingerichteter Host ist ein neuer Schlüssel, alte Belege gelten also nicht für neue Werkzeuge. Ein entfernter Lauf zählt für diesen Klon; zwischen Klonen wird nichts geteilt.
- [optional] **Der eingeengte Neulauf geht über eine entfernte Lane.** Seine Records je Sitzung gehen in den Lauf-Klon und kommen zurück. Jeder entfernte Lauf zählt die Nummern des Versuchs weiter, und kein Record wird überschrieben, sodass zwei Stufen ihre Fehler nicht gegenseitig verdecken. Ein venv im Klon (`backend/.venv/bin/python`) passt zwischen den Läufen zusammen. Der Neulauf muss denselben Host und Fingerabdruck zeigen wie der erste Lauf.

**Wirkung.** Der Steward startet wieder mit einem Befehl und stellt dem Owner weniger und verständlichere Fragen. Ein wackliger Test kostet einen kurzen Neulauf seiner selbst statt einer vollen Suite oder eines übersprungenen Gates und bleibt als Fehler vermerkt; Abbrüche wegen Speichermangels und Reste im RAM werden nicht mehr zu roten Tests. Die Tower-Ansicht beantwortet „Was arbeitet gerade, und wer wartet auf wen?“ mit einem Stand, der Sekunden alt ist. Reviews erreichen ohne Handarbeit eine andere Modellfamilie, `cross-model` heißt jetzt, dass eine zweite Familie die Arbeit gelesen hat, und weniger Runden gehen an Attest-Fehlern verloren. Eine schwere Suite kann auf eine stärkere Maschine umziehen und liefert trotzdem Zertifikate, denen die Gates trauen.

**Geänderte Abschnitte.**
- `.claude/commands/steward.md` (alle Abschnitte — entfernt; der Text lebt in `.claude/commands/tower.md` weiter)
- `.agents/skills/steward/SKILL.md` (entfernt; jetzt `.agents/skills/tower/SKILL.md`)
- `.claude/commands/tower.md` (neu, ersetzt `.claude/commands/steward.md`, mit den geänderten Abschnitten /steward und Loop)
- `.agents/skills/tower/SKILL.md` (neu, ersetzt `.agents/skills/steward/SKILL.md`)
- `.claude/commands/plan.md` (/plan), `.agents/skills/plan/SKILL.md`, `.github/prompts/plan.prompt.md`
- `.claude/commands/execute.md` (/execute)
- `.claude/commands/review.md`, `.agents/skills/review/SKILL.md`, `.github/prompts/review.prompt.md` (/review)
- `AGENTS.md` (Steward channel; Temp space — neu)
- `.github/copilot-instructions.md` (Steward channel; Temp space — neu)
- `docs/process/tower.md` (The tower — situation table for parallel work; What it contains; Findings (deterministic); Dispatch and the model policy; Local findings; Minimal LAN view (`tower_ui.py`))
- `docs/process/workflow.md` (Workflow; Parallel agents)
- `docs/process/testing.md` (Testing — how to shape a suite; Test economy — scoped inner loop, full merge boundary; Healing a red run — neu; Temp space — neu)
- `docs/process/train.md` (The merge train — one full suite per batch; Red, undefined, aborted)
- `docs/process/verification-independence.md` (Verification Independence; The review bundle — the portable interface to any reviewer, mit „A fix after a pass“; Enforcement)
- `docs/process/risk-tiers.md` (Template updates: „Enforcement migration“)
- `docs/process/releases.md` (Updating the process template)
- `docs/process/journal-state-plans.md` (Review attestations: die Zeile `work`)
- `docs/process/model-policy.json` (`review_routing`, `effort_defaults`, `review_evidence.cross_model_from_tier`; im Antigravity-Render auch `phases`, `review_timeout_minutes`, `grant_grace_minutes`)
- `docs/process/model-policy.codex.json` (Befehle mit `{effort}`, `effort_defaults`, `tiers.3.plan_review`)
- `docs/process/model-policy.antigravity.json` (`phases`, `effort_defaults`, Timeouts, Tier-3-Review-Zelle `gemini-4-neon`)
- `scripts/process/flakes.py`, `scripts/process/heal_plugin/pytest_heal.py`, `scripts/process/tmp_scan.py` (neu)
- `scripts/process/`: `train.py`, `finish.py`, `test_select.py`, `certificate.py`, `testing_config.py` (`red_ids` `narrow`, `test_workers`, Profil der entfernten Lane), `tidy.py` (`--tmp`), `tower.py`, `tower_ui.py`, `process_kpis.py`, `lane.py`, `pre_push.py`, `dispatch.py`, `_dispatch_codex.py`, `attest.py`, `attest_evidence.py`, `template_verify.py`, `compact_journal.py`

**Update.** `template_update.py` wie gewohnt, danach die Migration: Schritte 1–3 gelten für jedes Projekt, die übrigen nur, wo ihre Bedingung zutrifft oder das Projekt sie wählt. Ein Overlay, das an einem geänderten Abschnitt verankert ist, wird neu gelesen und neu gestempelt (das Overlay-Gate nennt es).

**Migration.**
1. Erforderlich. Alte Kommandodateien entfernt: `test ! -e .claude/commands/steward.md && test ! -e .agents/skills/steward` gelingt. Ein Projekt, dem eine davon gehört (`.process-owned`), bekommt sie vom Update unverändert zurück. Es löscht sie von Hand, oder es benennt die eigene Kopie in `tower` um, ändert darin jedes `/steward` in `/tower` (Überschrift, `/loop`-Zeile) und zieht die Zeile in `.process-owned` mit. Prüfung: `! grep -q 'steward' .process-owned` und `! grep -rq '/steward' .claude/commands .agents/skills` gelingen.
2. Nur erforderlich, wenn `docs/process/commands/steward.local.md` existiert: per `git mv` nach `docs/process/commands/tower.local.md` verschieben, den Kopf auf `overlay-of: .claude/commands/tower.md` setzen (reines Antigravity-Projekt: `.agents/skills/tower/SKILL.md`), einen Anker auf `"# /steward"` in `"# /tower"` umbenennen, neu lesen, dann `python3 scripts/process/check_overlays.py --stamp docs/process/commands/tower.local.md`. Prüfung: `python3 scripts/process/check_overlays.py` ist grün.
3. Erforderlich. Laufende Steward-Sitzungen: ein `/loop … /steward` beenden (es startet jetzt den Pull-Request-Wächter von Claude Code) und mit `/tower` neu starten. Prüfung: Die geplanten Aufgaben der Sitzung nennen kein `/steward` mehr, und `/tower` startet die Schleife des Stewards.
4. Freiwillig, pro Stage (eingeengte Neuprüfung). Eine Stage der Merge-Suite wählen, deren Nachschritte nicht lesen, was ihre Tests erzeugt haben (Goldens, `git diff --exit-code`, Leck-, Dauer- oder Warnungsprüfungen). Sicherstellen, dass sie außer ihren Tests keinen Schritt hat, der die Stage rot machen kann, etwa eine Schwelle `--cov-fail-under` oder eine Zertifikatsprüfung. Hat sie einen, bleibt die Stage draußen. Nur die Schreibschritte ohne Urteil einklammern, etwa eine Trendzeile oder ein Coverage-Memo des Baums: `if [ -z "$$PROCESS_HEAL_NARROW" ]; then <Schreiben>; fi`. Dann `{"stage": "<stage>", "narrow": true}` in `red_ids` eintragen. Wahlweise `PROCESS_HEAL_STAGE=<stage>` im Rezept der Stage setzen. Prüfung: `grep -n PROCESS_HEAL_NARROW Makefile` zeigt nur Schreibzeilen, keine Schwelle und keine Prüfung. `python3 -c 'import sys; from pathlib import Path; sys.path.insert(0, "scripts/process"); import testing_config as t; print([e for e in t.load(Path("."))["red_ids"] if e.get("narrow")])'` nennt die Stage. Ein roter Lauf der Stage meldet `flakes: <n> failed test(s) in <stage>: …`, nicht `flakes: no narrowed re-run — …`.
5. Freiwillig (Speicher). `"test_workers": <n>` in `testing.local.json` eintragen und `PROCESS_TEST_WORKERS` im pytest-Aufruf der Stage lesen. Prüfung: `grep -n PROCESS_TEST_WORKERS Makefile` zeigt den Aufruf.
6. Nur erforderlich, wenn `red_ids` die Schlüssel `junit` oder `retry` enthält (eine frühere, nie veröffentlichte Form): durch `"narrow": true` ersetzen. Prüfung: `! grep -nE '"(junit|retry)"' docs/process/testing.local.json`.
7. Nur erforderlich für ein Projekt, das `docs/process/model-policy.json` (oder die Codex-/agy-Policy) in `.process-owned` führt und Routing oder agy-Freigaben will: die neuen Schlüssel aus dem Template übernehmen — `review_routing`, `effort_defaults`, für agy `phases`, `review_timeout_minutes`, `grant_grace_minutes`; für Codex `-c model_reasoning_effort={effort}` in beiden Befehlen. Prüfung: `grep -c '"review_routing"' docs/process/model-policy.json` gibt 1 aus, und `python3 scripts/process/dispatch.py start --issue <n> --phase review --dry-run` gibt eine Zeile `review route —` aus.
8. Nur erforderlich für ein Projekt, dessen lokales agy-Overlay ein oberstes `command` setzt: Für Brainstorm, Plan, Execute und Review gewinnt jetzt `phases.<phase>.command` aus dem Template — den Befehl nach `phases.<phase>.command` verschieben und ein eigenes `--settings …` durch `{settings}` ersetzen (seine Schlüssel nach `allow_extra`). Prüfung: Der Dry-Run nennt weder „grants are NOT applied“ noch einen unerwarteten Befehl.
9. Empfohlen, nur für ein Projekt, dessen lokales Codex-`command` kein `{effort}` hat: `-c model_reasoning_effort={effort}` vor `{prompt}` ergänzen (sonst fällt der Aufwand mit einem Hinweis weg). Prüfung: Die Dry-Run-argv eines Reviews zeigt `model_reasoning_effort=medium`.
10. Empfohlen: Reviews nicht mehr von Hand mit `--harness` starten; ein Projekt, das jedes Review auf seinem eigenen Harness will, setzt `"review_routing": {"review": ["claude"], "plan_review": ["claude"]}` in `model-policy.local.json`. Prüfung: Der Dry-Run nennt den gewählten Harness und den Grund.
11. Freiwillig, um eine entfernte Lane einzuführen (eine bestehende `lanes`-Konfiguration ohne `host` funktioniert unverändert):
    1. Den Host einrichten (Pakete, Git-Identität, `/tmp` auf der Platte, derselbe Python-Build) und dort `git init --bare <remote_root>/repo.git` ausführen.
    2. Die Lane-Schlüssel in `docs/process/testing.local.json` eintragen und die Datei committen; ein Projekt, das sie ausschließt, muss sie zuerst tracken. Prüfung: `python3 scripts/process/lane.py doctor --lane full` endet mit 0 und zeigt `✓ docs/process/testing.local.json is HEAD's`.
    3. Die schweren Befehle über `scripts/process/lane.py run --lane full -- …` leiten und jeder eingeengten Stage, die dort läuft, `"lane": "full"` in ihrem `red_ids`-Eintrag geben. Prüfung: `lane.py doctor` zeigt weder den `merge_suite`-Hinweis noch den `red_ids`-Lane-Hinweis.
    4. Nach jeder Neueinrichtung die Prüfung aus 11.2 wiederholen.
12. Empfohlen: einen laufenden `tower_ui.py`-Server neu starten, damit er den neuen Code ausführt. Prüfung: Der Kopf der Seite zeigt „as of N s ago“ und die Abschnitte Waiting, Working und Leftovers.
13. Empfohlen: Ein Server, der mit langem `--cache-seconds` gestartet wurde (etwa 900, als Behelf für langsame Builds), lässt ihn weg; der Standard genügt jetzt. Prüfung: `pgrep -af tower_ui.py` zeigt kein `--cache-seconds`.
14. Nur erforderlich für ein laufendes Template-Update, das seine eigene Gate-Änderung auf das Release zurückgeführt hat: Dieser Pfad wechselt von Migration zu Projekt-Delta, damit ändert sich der Fingerabdruck der Bestätigung. `uv run --script scripts/process/template_verify.py --base <integration-base> --ack <owner>` ausführen, dann die Bestätigung committen. Prüfung: `uv run --script scripts/process/template_verify.py --base <integration-base>` meldet kein `ack_expired`.
15. Freiwillig: Ein Projekt, das die alte Cross-Model-Schwelle will, setzt `review_evidence.cross_model_from_tier` in `docs/process/model-policy.local.json`. Prüfung: `grep -n cross_model_from_tier docs/process/model-policy.local.json` zeigt den gewünschten Wert oder nichts.

**Restrisiken.**
- Eine unter `PROCESS_HEAL_NARROW` ausgelassene Prüfung sieht das Werkzeug nicht; nur die Regel und der `narrow`-Eintrag des Projekts schützen davor.
- `PROCESS_HEAL_NARROW` erreicht jede Stage des Neulaufs, nicht nur die zugeschaltete.
- Parallel laufende Stages (`make -j`) werden nie eingeengt.
- Ein Rezept mit eigenem `PYTHONPATH` verdeckt das Plugin: Es engt nie ein (der Lauf wiederholt sich einmal ohne Plugin, das dann 30 Tage aus bleibt).
- Ein `test_select`-Lauf mit mehreren Schritten kann einen früheren, schon geheilten Schritt erneut laufen lassen; das Ergebnis stimmt, es kostet nur Zeit.
- Eine Heilung über `--retry` oder einen vollen Lauf schreibt keine Zeile ins Flake-Register; gezählt werden nur eingeengte Heilungen.
- Daten außerhalb von git neben einem sauberen Klon in `/tmp` werden mit dem Klon entfernt.
- Die Aktualität des Towers auf einem großen echten Klon ist nur am synthetischen gemessen (p95 13 s gegen das Budget von 15 s); „as of N s ago“ auf der Seite zeigt das echte Alter.
- Ein Worktree unter einem per Symlink eingebundenen Elternverzeichnis zeigt seine Prozesse womöglich als „no process attached“.
- Das Alter eines zwischengespeicherten Quellfunds (`flakes`) läuft während der 300 s Cache nicht weiter.
- Nach einem Wechsel zwischen Logs kann sich eine Folge-Abfrage einmal überlappen; Schreib-Buttons behalten ihren alten Zustand bis zur nächsten Antwort (der Server prüft das Token bei jedem Schreiben).
- Ein fehlerhaftes `pending_prompt` (Zeit keine ganze Zahl) wird ohne Hinweis ignoriert; Bildschirm und `stale` greifen weiter.
- agy-Freigaben begrenzen einen kooperativen Worker, keinen Angreifer: Ein Test-Runner führt beliebigen Code aus, und ein Commit kann `--no-verify` übergeben.
- Die Review-Sandbox behält das Netz; abstrakte Sockets und Sockets außerhalb der verborgenen Ordner bleiben erreichbar.
- Ist kein Harness einer anderen Familie eingerichtet, läuft ein Review als `none-other` auf dem Basis-Harness; das beurteilt die Attest-Evidenz.
- `pending_prompt` zählt ab der ersten Sichtung; die 2-Minuten-Frist braucht `autopilot` mindestens einmal pro Minute.
- Ist der `also`-Harness auf dem Host nicht eingerichtet, läuft `execute` ohne die zweite Tier-3-Prüfung weiter (in der Ausgabe der Kette genannt).
- Eine von Hand getippte `REVIEW`- oder `FAMILY`-Zeile umgeht attest, wie bisher.
- Misst keine Report-Zeile den Autor, bleibt `cross-model` wie erklärt stehen; attest gibt einen Hinweis aus.
- Ein Journal außerhalb von `.process-work/` (`--journal-dir`) zählt als Inhalt, deshalb muss eine zweite Prüfung nach einem Attest-Commit dort neu attestiert werden.
- Eine Übernahme wird abgelehnt statt erlaubt, sobald ein geänderter Pfad einen Test verschieben könnte, deshalb verlangen manche harmlosen Fixes weiterhin alle Zeilen.
- Der Hinweis auf den Release-Stand wird nur geprüft, wenn der attestierte Head der ausgecheckte `HEAD` ist.
- In einer Issue, die in Phasen bearbeitet wird, kann ein Bericht einer früheren Phase, der schon auf der Base liegt, unverändert erneut mitgehen; er wird nicht als verbraucht erkannt.
- Ein lokaler absoluter Pfad im `env`-Wert einer entfernten Lane oder in einer angeklebten Option (`-I/abs/…`) wird nicht erkannt. `env`-Werte frei von Checkout-Pfaden halten.
- Laufen zwei entfernte Stufen eines Versuchs gleichzeitig, endet die zweite mit 75, statt zu heilen. Die Merge-Suite führt ihre Stufen nacheinander aus.
- Ein Werkzeug-Upgrade auf einem entfernten Host zwischen der letzten Nachprüfung und dem Schreiben des Zertifikats bleibt unbemerkt.

Details: [Plan](docs/analysis/2026-12-01-v2.117.md) mit den Teilen [ops](docs/analysis/2026-12-01-v2.117-ops.md), [tower](docs/analysis/2026-12-01-v2.117-tower.md), [harness](docs/analysis/2026-12-01-v2.117-harness.md), [lane](docs/analysis/2026-12-01-v2.117-lane.md), [review](docs/analysis/2026-12-01-v2.117-review.md); [v2.115](docs/analysis/2026-12-01-v2.115.md), [v2.116](docs/analysis/2026-12-01-v2.116.md); #475, #453, #484, #490, #493, #492, #489, #473, #481, #472, #476, #477, #478, #479, #491, #292, #488, #487, #485, #486

## v2.114.3 — Review von v2.108–v2.114: Updates behalten, was ein Projekt hat; Attestierung, Merge-Train und Gates lesen wieder richtig · 2026-11-30

**Warum.** Ein Review der letzten zehn Releases fand Fehler, die die grüne Suite nicht zeigte, weil `v2.113.0` die Tests dafür gelöscht hatte: Ein Update konnte die Opt-in-Module eines Projekts löschen (und ein eingetragenes Inventar-Gate rot machen) oder die Antigravity-Adapter einfrieren; die Attestierung akzeptierte einen aufgerufenen Helper oder eine Logzeile als benannten Test; der Merge-Train las `bash -eo pipefail …` und `python3 -I -m pytest` falsch; mehrere Gates ließen bei Fehlern durch oder lasen ihre Eingabe falsch.

**Was sich ändert.**
- [required] **Updates behalten Module und Harness, die ein Projekt hat:** `modules` ist eine echte Antwort, sobald eine aufgezeichnet ist (nicht mehr versteckt), daher liest copiers Vergleichs-Render eines Updates es wie aufgezeichnet — bisher löschte jedes Update seit `v2.113.0` die Dateien eines eingeschalteten Opt-in-Moduls, und ein reines `copier update` holte ein abgeschaltetes Kernmodul zurück. Ein Modul, dessen Schlüssel eine ältere Antwortdatei nicht nennt, gilt als installiert (vor `v2.113.0` war es Standard); ein aufgezeichnetes `false` neben der Datei des Moduls gilt als verlorene Aufzeichnung (auch wenn `template_update.py` ohne PyYAML läuft); die Antigravity-Adapter folgen der Antwort `harness`.
- [required] **Die Attestierung prüft den benannten Test wieder:** Ein aufgerufener Helper (auch in einem Pfeil-, Lambda- oder Ausdrucksrumpf, nach `try`), eine Logzeile oder ein Playwright-Titel von `test.describe`/`test.step` gilt nicht mehr als Test, während Attribute, Modifikatoren und Qualifizierer weiter einen deklarierten benennen (`@Test(.tags(.critical)) func …`, `void TestFoo::addsTwo()`, `[Theory, InlineData(1)]`, ein Titel-Literal auf eigener Zeile oder nach einer `.each`-Tabelle). Eine Python-Testmethode wird entlang der Basisklassen in Pythons Reihenfolge aufgelöst, der Skip-Marker einer Basis erreicht sie, ein Name, den die Klasse auf `None` setzt, verdeckt sie, und eine Klasse, die pytest nicht sammelt (eigenes oder geerbtes `__init__`, `@dataclass`, ohne Basis von anderswo), wird abgelehnt. `attest.py` lehnt vor dem ersten Schreiben ab, wenn Gits Index gesperrt ist, ein Record neu gestaged wurde oder Git einen `--with`-Pfad ignoriert, staged und committet jeden Pfad wörtlich (`r[1].md` ist kein Muster), nimmt die Zeile bei gescheitertem `git add` wieder heraus und committet nur die geprüften Bytes.
- [required] **Gates lassen nicht mehr durch:** Ein unlesbares Journal lässt keinen Tier-2-Light-Skip mehr einen Plan freigeben; der UI-Hygiene-Scan liest URLs, unquotiertes `href=//…`, Regex-Literale und reines CSS (`//` ist nur am Zeilenanfang oder nach Leerraum oder `;{},)` ein Kommentar) sowie Zeilen mit einzelnem CR oder U+2028.
- [recommended] **Der Merge-Train liest Optionen je Interpreter** (`bash -eo pipefail`, `python -I`, `python -Im`, `ruby -Ilib`, `ruby -C dir`, `ruby -W:…`, `perl -MTest::More`, `node --test-reporter …`, `node --env-file …`) und verschachteltes `$((…))`: Eine rote Suite ist rot, eine fehlende Suite-Datei undefiniert.
- [recommended] **Antigravity-Reviewklassen:** Eine Policy, die `claude-` als Familie führt, liest Claude-Modelle als andere Familie, nicht als kleinere Gemini-Klasse.
- [recommended] **tower UI:** Ein Client hält höchstens acht Verbindungen und muss seine Header und danach seinen Body binnen je 15 s senden; die Notiz eines Workers markiert keinen anderen Branch mehr als fehlgeschlagen; Remote-Überschneidungen und -Funde (Rückfragen, weit zurückliegende Branches, fehlgeschlagene oder blockierte Remote-Worker) bleiben zwischen den Fetches stehen, ein Remote-`blocked` nur einmal; ein veralteter Token beendet das Polling, ein Rate-Limit behält einen richtigen; ein Nicht-ASCII-Token ergibt 401 statt 500. Die Steward-Anweisungen nennen `optimize.py` nur, wo das Optimierungsmodul installiert ist.

**Geänderte Abschnitte.**
- `.claude/commands/steward.md` (Improvement loop — the process gets measurably better)
- `AGENTS.md` (Steward channel)
- `.github/copilot-instructions.md` (Steward channel)

**Update.**
- Reines Update (`migration: false`). Ein Projekt, das mit `v2.113.0`–`v2.114.1` installiert wurde und die vier Opt-in-Module nie gewählt hat, bekommt ihre Dateien mit diesem Update (seine Antworten sagen nicht, dass es sie abgewählt hat). Um sie abzuschalten, einmal `copier update --trust --defaults --data 'modules={<alle dreizehn Schlüssel>, sim_pool: false, tower_ui: false, optimization: false, inventories: false}'` ausführen — ein Teil-Mapping oder `modules.<key>=…` wirkt nicht; die Plain-copier-Rezepte in `BOOTSTRAP.md` nennen alle dreizehn Schlüssel. Danach behält ein reines `copier update --defaults` den aufgezeichneten Stand.
- Ein Antigravity-Projekt, das mit `v2.114.0` oder `v2.114.1` installiert wurde, kann einen Konflikt in `AGENTS.md` bekommen (Abschnitt „Steward channel“): Seine Antwortdatei hat den Harness nicht aufgezeichnet, daher hält copier die Datei für projekteigen. Die eingehende Seite übernehmen.

## v2.114.2 — Opt-in-Module und `harnesses.antigravity` in `.copier-answers.yml` erhalten · 2026-11-30

**Warum.** `template/.copier-answers.yml.jinja` enthielt noch nur die Harness- und Modul-Keys vor `v2.113.0`, sodass `harnesses.antigravity` und die vier Opt-in-Module (`sim_pool`, `tower_ui`, `optimization`, `inventories`) beim Schreiben von `.copier-answers.yml` still abgeschnitten wurden — spätere `copier update`-/`template_update.py`-Läufe löschten diese Dateien dadurch trotz expliziter Aktivierung.

**Was sich ändert.**
- [required] **Alle Harness- & Modul-Keys sichern & anerkennen (`template/.copier-answers.yml.jinja`, `scripts/process/gate_runner.py`, `tests/test_one_owner.py`):** schreibt `harnesses.antigravity` sowie `modules.{sim_pool, tower_ui, optimization, inventories}` vollständig nach `.copier-answers.yml` zurück, registriert sie in `gate_runner.KNOWN_HARNESSES` / `KNOWN_MODULES` und sichert die Parität gegen `copier.yml` per One-Owner-Test ab.

**Update.**
- Reines Update (`migration: false`). Projekte mit `tower_ui`, `optimization`, `inventories` oder `sim_pool` können die Keys nun einmalig über `--data modules=...` setzen und behalten sie bei allen weiteren `template_update.py`-Läufen dauerhaft.

## v2.114.1 — JavaScript-Syntaxfehler in der `tower_ui.py`-HTML-Seite behoben · 2026-11-30

**Warum.** `_HTML_PAGE` in `scripts/process/tower_ui.py` (eingeführt in `v2.108.0`) war ein normaler Python-Multiline-String statt eines Raw-Strings (`r"""..."""`), wodurch `split("\n")` im eingebetteten `<script>` zu einem echten Zeilenumbruch wurde — ein Browser-`SyntaxError`, der trotz HTTP 200 verhinderte, dass die Seite Daten lädt.

**Was sich ändert.**
- [recommended] **Raw-String für `_HTML_PAGE` & JS-Syntax-Regressionstest (`scripts/process/tower_ui.py`, `tests/test_tower_ui.py`):** stellt `_HTML_PAGE` auf einen Raw-String (`r"""<!DOCTYPE html>`) um, damit alle JavaScript-Escapes erhalten bleiben, und ergänzt einen Regressionstest, der das Escape prüft und den eingebetteten `<script>`-Block per `node --check` validiert.

**Update.**
- Reines Update (`migration: false`).

## v2.114.0 — Antigravity-CLI-Harness (`agy`) & Gemini-4-Worker-/Review-Unterstützung · 2026-11-30

**Warum.** Teams, die `dev-process` neben Claude Code und Codex auch mit der Google Antigravity CLI (`agy`) nutzen, brauchten Antigravity als vollwertiges Harness — sowohl für interaktive Steward-/Worker-Sitzungen mit `AGENTS.md` + nativen `.agents/skills/*/SKILL.md`-Slash-Commands als auch für dispatched Worker und Cross-Model-Reviews auf Gemini-4-Modellen (`gemini-4-hydrogen`, `gemini-4-neon`, `gemini-4-carbon`, `gemini-4-argon`).

**Was sich ändert.**
- [optional] **Antigravity- & Multi-Harness-Adapter (`copier.yml`, `AGENTS.md`, `.agents/skills/*/SKILL.md`):** ergänzt `antigravity` und `claude+antigravity` als `harness`-Auswahl. `antigravity` rendert `AGENTS.md` (durch `check_kernel.py` geprüft), alle 11 nativen Antigravity-/Codex-Skills unter `.agents/skills/<name>/SKILL.md` (durch `check_doc_drift.py` gescannt und in `check_review.py` freigegeben) sowie Gemini-4-Defaults in `docs/process/model-policy.json`; `claude+antigravity` rendert Claude Code und Antigravity parallel im selben Repository.
- [recommended] **Antigravity-Worker-Dispatch & Gemini-4-Preise (`scripts/process/dispatch.py`, `docs/process/model-policy.antigravity.json`, `docs/process/tower.md`):** erweitert `HARNESSES` um `antigravity` (`dispatch.py start/policy/queue add --harness antigravity`), liefert `docs/process/model-policy.antigravity.json` (+ `.local.json`-Overlay) mit `agy -p {prompt} --model {model} --effort {effort} --mode accept-edits`, Gemini-4-Defaults (`gemini-4-hydrogen`, `gemini-4-neon`, `gemini-4-carbon`, `gemini-3.5-flash-lite`) und USD-Tarifen für `dispatch.load_pricing()`, überspringt Claude-`SHELL_FORM` bei `agy` und entfernt `ANTIGRAVITY_*`-Umgebungsvariablen bei verschachtelten Starts.
- [recommended] **Gemini als Cross-Model-Familie (`docs/process/model-policy.json`, `scripts/process/attest_evidence.py`, `scripts/process/check_review.py`):** ergänzt `"gemini-"` in `review_evidence.families`, sodass Gemini-4-Modelle sofort als eigenständige Cross-Model-Review-Familie gegen Claude und Codex anerkannt werden, und nimmt `docs/process/model-policy.antigravity*.json` in `GATE_FILES` auf.

**Geänderte Abschnitte.**
- `tower.md` (Dispatch and the model policy)

**Update.**
- Reines Update (`migration: false`). Bestehende Claude-/Codex-Projekte erhalten sofort `docs/process/model-policy.antigravity.json`, `dispatch.py --harness antigravity` und `"gemini-"` für Cross-Model-Reviews; wer zusätzlich `AGENTS.md` und `.agents/skills/` parallel zu `.claude/` möchte, stellt `harness` auf `claude+antigravity` (oder `antigravity`) um.

## v2.113.1 — Operative Stolperfallen in den schlanken Agent-Commands nachgeschärft · 2026-11-30

**Warum.** Ein Zeile-für-Zeile-Abgleich der in `v2.111.0` stark verschlankten Commands `/plan`, `/execute`, `/review` und `/steward` zeigte, dass alle Regeln zwar weiter in `docs/process/` stehen, aber einige im Alltag fehleranfällige Details nicht mehr direkt im Command-Prompt sichtbar waren (ungetrackte UI-Drafts in Worker-Worktrees, `AskUserQuestion`-Bündelung, tmux-`prompt`/`stale`-Umgang, `ui-check:`-Formatblock, Platzierung von Skip-/Refute-Zeilen, `FINDING`-Felder und Subagent-Eskalationskriterien).

**Was sich ändert.**
- [recommended] **Nachgeschärfte schlanke Commands (`.claude/commands/steward.md`, `plan.md`, `review.md`, `execute.md`):** ergänzt insgesamt ~12 Netto-Zeilen gezielter operativer Hinweise direkt in den vier Commands — Worktree-Hinweis für ungetrackte Drafts, `AskUserQuestion`-Bündelung, `prompt`/`stale`-Reihenfolge und `merge_suite`-Regel in `/steward`; kompakter 9-Achsen-`ui-check:`-Block (inkl. `inherited` und kein `n/a` bei Design Contract) sowie Skip-Zeilen-Platzierung in `/plan`; `FINDING`-Felder (`class=`, `at=<path>:<line>`), `REFUTE`-Platzierung und Delta-zu-Vollbundle-Eskalation in `/review`; Subagent-Checkliste und benannte Judgment-Pflicht bei Modell-Eskalation in `/execute`.

**Geänderte Abschnitte.**
- `.claude/commands/execute.md` (/execute)
- `.claude/commands/plan.md` (/plan)
- `.claude/commands/review.md` (/review)
- `.claude/commands/steward.md` (/steward; Partner & ideation; Loop)

**Update.**
- Reines Update (`migration: false`).

## v2.113.0 — Schlankere Attestierung, einfacherer Train-Parser & optionale Spezial-Module · 2026-11-30

**Warum.** Drei Subsysteme trugen unverhältnismäßig hohe technische Komplexität gegenüber ihrer Kernaufgabe: `attest_evidence.py` und `attest.py` kombinierten einen 600-Zeilen-Skip-Lexer für acht Sprachen mit ~350 Zeilen handgebautem `index.lock`/`dir_fd`/`commit-tree`/Hook-Git-Plumbing (samt >1.300 Zeilen Seam-Injection- und Lexer-Mikrotests), `train.py` pflegte einen ~185-Zeilen-POSIX-Shell- und Perl/Ruby/Node-Flag-Parser allein zur Klassifikation von Exit-2/127-Suite-Abbrüchen, und jedes Standard-Projekt erhielt pauschal ~4.300 Zeilen Spezial-Skripte (`tower_ui.py`, `sim_pool.py`, `optimize.py`, `due_measurements.py`, `inventory*.py`), die die meisten Repositories nie nutzen.

**Was sich ändert.**
- [recommended] **Vereinfachte Attestierung & Test-Nachweisprüfung (`scripts/process/attest.py`, `scripts/process/attest_evidence.py`, `tests/test_attest_evidence.py`):** Ersetzt das handgebaute `index.lock`/`O_NOFOLLOW`/`dir_fd`/`commit-tree`/Hook-CAS-Plumbing durch natives `git add` + `git commit --only -- <paths>` (fremde gestagte Dateien bleiben unberührt, Split-Index und native Commit-Hooks funktionieren direkt; Symlink- und `HEAD`-Bewegungs-Guards bleiben aktiv), verschlankt die Test-Existenz- und Skip-Prüfung auf ~100 Zeilen Python-AST + Multi-Language-Check (Laufzeitnachweis über `red_evidence.py`) und kürzt `tests/test_attest_evidence.py` um ~1.330 Zeilen veralteter Seam- und Lexer-Mikrotests.
- [recommended] **Vereinfachter Merge-Train-Shell-Parser (`scripts/process/train.py`, `tests/test_train.py`):** Ersetzt den handgebauten Substitutions- und Interpreter-Flag-Cluster-Parser durch kompakte `shlex`-Helfer bei vollständig grüner `read_facts`/`decide`-Verdict-Matrix.
- [optional] **Core-Diät mit vier opt-in Spezial-Modulen (`copier.yml`, `scripts/process/mandate.py`, `sim_pool.py`, `tower_ui.py`, `optimize.py`, `due_measurements.py`, `inventory*.py`):** Extrahiert den 115-Zeilen-Kern-Reader `mandate.py` (`load_mandate`, `steering`, `holds_wip`) für `dispatch.py`, `tower.py`, `plan_drift.py`, `report.py`, `template_update.py` und `process_kpis.py` und zieht `sim_pool` (`sim_pool.py`), `tower_ui` (`tower_ui.py`), `optimization` (`optimize.py`, `due_measurements.py`, `improvement-weekly.md`, `improvement-monthly.md`) sowie `inventories` (`inventory.py`, `check_inventory.py`, `inventory_config.py`) hinter optionale `copier.yml`-Modulflags (Default `false`; `telemetry` und `process_kpis.py` bleiben vollständig im Standard-Set erhalten).

**Wirkung.**
- Spart ~2.100 Netto-Zeilen in Attestierung, Train und Tests, befreit Standard-Projekte von ~4.300 Zeilen ungenutzter Spezial-Skripte und erhält alle Kern-Gates, Reviews und KPIs.

**Update.**
- Reines Update (`migration: false`). Projekte, die `tower_ui.py`, `sim_pool.py`, `optimize.py`/`due_measurements.py` oder `inventory.py` nutzen, können sie per `--data` (`modules.tower_ui`, `modules.sim_pool`, `modules.optimization`, `modules.inventories`) zuschalten.

## v2.112.0 — Gemeinsame Prozess-Primitive, gebündelte Journal-Reads & Schuldenabbau · 2026-11-30

**Warum.** Plattformübergreifendes Locking, atomares Schreiben von JSON/Text und das Parsen von `git worktree list --porcelain` waren über `dispatch.py`, `train.py`, `tidy.py`, `tower.py`, `lane.py` und `_dispatch_codex.py` verstreut — wodurch `_ChainLock` und `_TrainLock` unter Windows schutzlos blieben und `_ChainLock` keinen Thread-Lock besaß — während `dispatch._plan_states()` pro Journal-Shard einen eigenen `git show`-Subprozess startete, vier statische Gate-Skripte ohne Jinja-Tags weiter `.jinja` hießen, tote Hilfsfunktionen (`live_children`, `_delete_branch`) und der pensionierte `v2.77`-Shim `attest --archive` weiterlebten und zwei Sammel-Testdateien (`test_audit_hardening.py`, `test_residuals_243.py`) Tests über sieben Suites zersplitterten.

**Was sich ändert.**
- [recommended] **Single-Owner-Primitive (`scripts/process/process_git.py`, `dispatch.py`, `train.py`, `tidy.py`, `tower.py`, `lane.py`, `_dispatch_codex.py`):** Zentralisiert `FileLock`, `try_file_lock`, `atomic_write_text`, `atomic_write_json`, `is_inside`, `worktree_list`, `git_run`, `git_out` und `git_bytes` in `process_git.py`; stellt `_FileLock`, `_ChainLock`, `_TrainLock`, `_try_train_lock`, die Worktree-Auflistung (`dispatch.worktree_entries`, `tower.worktrees`, `tidy.merged_local_branches`) sowie atomare Status-Writes darauf um und schließt die Windows- und Thread-Lock-Lücken bei `_ChainLock` und `_TrainLock`.
- [recommended] **Gebündelte Journal-Reads in `dispatch._plan_states()` (`scripts/process/dispatch.py`):** Ersetzt N einzelne `git show`-Aufrufe durch `check_review._journal_blobs` + gecachtes `cat-file --batch` (`_blob_texts`), analog zu Merge-Train und Review-Gate.
- [optional] **Statische Skripte, Dead-Code- & Test-Bereinigung (`gate_runner.py`, `check_architecture.py`, `check_doc_drift.py`, `check_issues.py`, `attest.py`, `tools/bench_train_plan.py`, `tests/`):** Entfernt tag-freie `.jinja`-Endungen von vier statischen Skripten, löscht die ungenutzten Funktionen `dispatch.live_children` und `train._delete_branch`, entfernt den seit `v2.77` pensionierten `attest --archive`-Shim sowie vier alte `v2.27`-Modulflags in `tools/bench_train_plan.py` und faltet `tests/test_audit_hardening.py` + `tests/test_residuals_243.py` in ihre Besitzer-Suites ein.

**Wirkung.**
- Beseitigt Skript-Duplikate und Windows-/Thread-Lock-Lücken, spart O(N) `git show`-Prozesse in `dispatch.py chain` bei gewachsenen Repos und entfernt unnötiges Jinja-Rendering sowie zersplitterte Testdateien.

**Update.**
- Reines Update (`migration: false`).

## v2.111.0 — Schlanke Agent-Commands, gestraffte Prozess-Doku & Repo-Hausputz · 2026-11-30

**Warum.** Die Prozess-Commands (`/plan`, `/execute`, `/review`, `/steward`) waren durch Wiederholung von Regeln aus `docs/process/*.md` auf je 120–300 Zeilen angewachsen, mehrere Kern-Dokumente schleppten interne Skript-/IPC-Details und Vor-`v2.53`-Altlasten mit, `tests/test_core_docs.py` prüfte Prosa auf 1.568 Zeilen doppelt, und im Template-Repo lagen 104 abgeschlossene Analyse-Pläne, veraltete `v2.69`-Übersichten/PDF sowie über 60 alte Changelog-Einträge direkt auf `main`.

**Was sich ändert.**
- [recommended] **Schlanke Agent-Commands & Harness-Pointer (`.claude/commands/*.md`, `.github/prompts/*.prompt.md`, `AGENTS.md`, `.github/copilot-instructions.md`):** Strafft `/plan`, `/execute`, `/review` und `/steward` von 874 Zeilen (~61 KB) auf ~140 Zeilen (~15 KB) prägnanter Checklisten mit Verweis auf den jeweiligen Single-Owner in `docs/process/*.md` (alle Überschriften, Overlay-Hooks und Sicherheitsregeln bleiben erhalten), kürzt die 5-zeilige Overlay-Einleitung in allen übrigen Commands/Prompts auf 1 Zeile und komprimiert `## Steward channel` in `AGENTS.md` und `.github/copilot-instructions.md`.
- [recommended] **Gestraffte Kern-Prozessdokumente (`docs/process/train.md`, `testing.md`, `tower.md`, `verification-independence.md`, `journal-state-plans.md`, `refute.md`, `releases.md`, `optimization.md`):** Entfernt ~650 Zeilen interner Skript-/IPC-/Parser-Details und Vor-`v2.53`-Relikte bei vollständigem Erhalt aller `##`-Abschnitte, Verträge und Starter-Konfigurationen.
- [optional] **Repo- & Doku-Test-Diät (`tests/test_core_docs.py`, `docs/`, `CHANGELOG*.md`, `README*.md`, `BOOTSTRAP.md`):** Entfernt 104 abgeschlossene `docs/analysis/*.md`-Dateien (über Git-History erhalten), die veralteten `v2.69`-Dateien `OVERVIEW.md`/`UEBERBLICK.md`/PDF samt `tools/build_overview_pdf.py` sowie drei Oktober-2026-Protokolle; archiviert `v2.28.2`–`v2.89.0` in `docs/changelog-archive*.md`; konsolidiert `tests/test_core_docs.py` von 1.568 auf ~225 Zeilen Single-Owner-Invarianten und Command-Längenlimits.

**Wirkung.**
- Senkt den Prompt-Token-Overhead pro Session deutlich (bis zu ~75 % kleiner bei `/plan`, `/execute`, `/review`, `/steward`), stärkt Single-Owner-Regeln und befreit das Template-Repo von ~19.000 Netto-Zeilen Ballast.

**Update.**
- Reines Update (`migration: false`).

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

