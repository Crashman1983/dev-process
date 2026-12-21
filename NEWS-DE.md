# Was ist neu in dev-process

Für alle, die wissen wollen, was eine neue Version bringt, ohne die Technik
im Detail zu kennen. Je Version ein paar Sätze: was sich für ein Projekt
ändert, das die Vorlage nutzt, und was es davon hat. Die vollständigen
technischen Einzelheiten stehen im [CHANGELOG](CHANGELOG-DE.md).

English version: [NEWS.md](NEWS.md).

## v2.142.0 — Laufkennung: jeder Lauf hat seine eigene Kennung, jede Änderung am Slot eines Branches prüft sie

Ein Umbau ohne neue Funktion. Jeder Lauf bekommt beim Start seine eigene Kennung, und jede Änderung am Laufeintrag eines Branches zählt nur, wenn diese Kennung noch passt, unter einer Sperre in fester Reihenfolge. Das schließt vier nachgewiesene Wettläufe: Ein Lauf konnte gestoppt, gelöscht, überschrieben oder durch die Meldung eines anderen Laufs weitergeschoben werden. Ein Start aus der Warteschlange überschreibt keinen beendeten Lauf mehr, dessen Meldung blockiert oder fehlgeschlagen ist; er wartet, bis der Steward den Branch freigibt. Es ist standardmäßig an, weil es Fehler behebt.

Bekannte Grenzen: Paketbindung und Remote-Reparaturprüfung wurden an der Plan-Grenze gestrichen und erneut verschoben, und die geplanten Aufräum-Teile wurden im Code-Review gestrichen; Aufräumen verhält sich wie bisher. Das CHANGELOG nennt sie.

## v2.141.0 — Entscheiden nach Regel: fünf stille Messungen fallen weg, das Rote-Test-Feld bleibt Pflichtfeld

Es gab keine 14-Tage-Daten, also hat der Owner nach Regel entschieden. Was nicht bewiesen ist, bleibt aus und opt-in, und kein Schutz wird abgeschwächt. Fünf stille Messungen, die zu keiner offenen Entscheidung gehörten, sind entfernt; der Bericht wird kürzer und der Code kleiner. Ein Blocker nennt weiter einen roten Test oder eine Begründung, ohne harte Regel. Nichts, was blockiert, anhält oder stoppt, ändert sich.

Bekannte Grenzen: Gates nach Inhalt (#369) wurden erneut geplant und an der Plan-Grenze gestrichen; das Issue bleibt offen. Das CHANGELOG nennt, was erneut verschoben wurde.

## v2.140.0 — Kette schließen: Kaltstart startet selbst, Plan-Block plant die eigene Reparatur, Codex setzt seine Sitzung fort

Drei Stellen, an denen die automatische Pipeline noch auf einen Menschen gewartet hat, können jetzt selbst laufen. Jede wird pro Projekt einzeln eingeschaltet. Ein fälliger Kaltstart, auf den niemand antwortet, startet nach seiner Veto-Frist selbst, und das Board zeigt, wann er startet und wie man ihn per Veto stoppt. Blockiert der Plan-Review in Runde 1, plant das System genau eine Nachbesserung des Plans, und diese muss einen neuen Review desselben Plans bestehen. Ein Codex-Execute setzt die Sitzung des Plan-Autors fort, statt frisch zu starten, und das nur, wenn die Sitzung nachgewiesen ist. Ein Veto und ein Stopp gewinnen weiter überall.

Bekannte Grenzen: Die eingegrenzte Fehlersuche im Train und die Konflikt-Reparaturen sind ins spätere Release verschoben. Mit den ausgelieferten Modellen setzt Codex nur bei Tier 2 fort. Das CHANGELOG nennt sie.

## v2.139.0 — Gates und Belege: ein Tier-Boden aus den berührten Pfaden, sauberere Merges von main

Ein Projekt kann das Review-Gate jetzt einen Mindest-Tier aus den Pfaden verlangen lassen, die eine Änderung berührt. Gate-Code und vom Projekt gelistete Pfade brauchen den Tier, den sie verdienen. Ein Plan darunter wird abgelehnt, außer er nennt einen Grund. `finish` kann mergen statt anzuhalten, wenn ein Rebase Konflikte hat, ein Merge aber sauber durchgeht. Ein sauberer Merge von main kostet kein neues UI-Belegpaar mehr. Die Quarantäne nimmt außerdem `uv run python -m pytest` an. Jedes davon wird pro Projekt einzeln eingeschaltet.

Bekannte Grenzen: Ins spätere Release verschoben sind die inhaltsbezogenen Gates, die Bindung der Belege an die Umgebung, das `via=`-Token, die Gruppierung nach Work-ID und die Remote-Pin-Prüfung. Das CHANGELOG nennt sie.

## v2.138.0 — Codex fertig: die Wahl des Stewards reist mit, Codex gibt in schreibenden Phasen selbst frei

Wählt der Steward für eine Arbeit Harness, Modell oder Effort, kann diese Wahl jetzt mit der Arbeit durch alle späteren Phasen reisen und geht bei der nächsten Übergabe nicht mehr verloren. Ein einzelner Start kann Modell oder Effort einer Phase überschreiben. Ein überwachter Codex-Worker kann in einer schreibenden Phase seine Aktionen über die automatische Prüfung des CLI selbst freigeben. Beides wird pro Projekt einzeln eingeschaltet.

Bekannte Grenzen: Ins spätere Release verschoben sind das Fortsetzen einer Codex-Session, der Exit-Code-Bericht und die Paketbindung. Die Klasse wird nicht übertragen, und einige Übergaben starten wie bisher frisch. Das CHANGELOG nennt sie.

## v2.137.0 — Ein Startweg: jede Phase startet über eine Launch-Naht

Jede Modell-Session startet jetzt an einer Stelle im Dispatcher, und der Record nennt den Launcher, der sie gestartet hat. Ein Projekt kann pro Phase wählen, wie eine Session startet. Es kann per Konfiguration eigene Launcher ergänzen und eine Codex-Zelle per Namen unter dem Supervisor laufen lassen. Codex-Läufe zeigen ihre Aktivität aus jedem Ausgabestrom. Eine zuschaltbare Isolation hält die eigene Codex-Konfiguration des Nutzers aus einer Phase heraus und übernimmt den Effort des Projekts. Ebenfalls zuschaltbar: Nach einem bestandenen Plan-Review kann das Execute die Claude-Session des Plan-Autors fortsetzen, statt neu zu starten. Das Ergebnis wird für einen Vergleich protokolliert.

Bekannte Grenzen: Das Fortsetzen gilt nur für Claude. Codex und Antigravity starten frisch, und der Fix nach einem blockierten Code-Review startet immer frisch. Verschoben ins nächste Release wurden der Harness-Übertrag über Übergaben, die Paketbindung, die Codex-Freigabeauswahl und der Exit-Code-Bericht. Die Regel für das Blocker-Feld wartet auf ihr erstes Datenfenster.

## v2.136.0 — Beweisen oder abbauen: jeder Mechanismus zeigt, was er fängt und was er kostet

Ein neuer, nur lesender Bericht listet jedes Gate, jede Prüfung, jedes Flag, jeden Pflichtnachweis und jede Review-Regel des Prozesses mit dem, was sie gefangen und gekostet haben, und nennt, wo Daten fehlen, den noch fehlenden Schreiber, sodass Mechanismen anhand von Zahlen statt aus der Erinnerung behalten oder abgebaut werden können. Vier Punkte aus dem vorigen Release sind jetzt verfügbar und werden je Projekt einzeln eingeschaltet: eine Quarantäne für bekannte wackelige Tests beim Branch-Push, eine Controller-Lease, ein sichtbarer Kaltstart mit einem Befehl für eine unbeantwortete Frage und eine automatische Reparatur nach einem blockierten überwachten Review. Reviews können für Gate-Code eine zweite Modellfamilie und einen Mindest-Reviewer verlangen, und ein Blocker nennt jetzt einen roten Test oder sagt, warum es keinen gibt.

Bekannte Grenzen: Der durchgehende Worker, ein lokaler Runner je Phase, der Codex-Paket-Lebenszyklus und die Wiederholung nur der roten Tests im Zug sind vom Owner ins nächste Release verschoben; mehrere kleinere Punkte sind nach der Schnittregel verschoben und im CHANGELOG aufgeführt. Das Blocker-Feld wird dort durchgesetzt, wo der Bericht entsteht, nicht erst beim Attest.

## v2.135.0 — Autopilot: jeder Zustand hat einen nächsten Schritt, Prüfungen laufen einmal

Der Dispatcher kann freigegebene Arbeit jetzt weiter selbst tragen: Jeder Zustand, den er erreicht, geht weiter, wartet mit Absicht oder zeigt einen Halt mit Grund auf dem Tower-Board, sodass nichts mehr still endet. Jeder neue Schritt ist Opt-in und wird je Projekt einzeln eingeschaltet: eine Verweildauer je Zustand, eine automatische Reparatur nach einem roten Zug-Abwurf, die Veröffentlichung eines Execute aus der Sandbox durch den Controller, eine anpassbare Zuggröße, Belege, die spätere Stationen lesen, statt dieselben Tests erneut laufen zu lassen, und ein Schirm, der erst nach einem frischen Integrationslauf schließt. Pläne und Fixes werden an der Quelle geprüft: Ein Fix, der ein Akzeptanzkriterium fallen lässt, oder ein Akzeptanztest, der schon auf der Basis grün ist, wird vor dem Review gemeldet. Kein Weg liest mehr als vorher; Review-Wege tragen bis zu 32 Wörter mehr für die Planqualitäts-Hinweise.

Bekannte Grenzen: Flake-Quarantäne, die Attest-Ausnahme für einen nicht verfügbaren Reviewer, die Controller-Lease und der Kaltstart sind ins nächste Release verschoben; Budget und nächstes Paket werden angezeigt, nicht ausgeführt; die Reparatur handelt nur nach einem roten Zug-Abwurf und hält in jedem anderen Fall.

## v2.134.0 — Struktureller Umbau: eine Quelle je Regel, weniger Wörter

Jede Prozessregel steht jetzt an einer Stelle und erreicht jedes Werkzeug gleich, und jede Phase stellt ein paar konkrete Fragen statt langer Anweisungen. Fast jeder Weg gibt dem Modell weniger Wörter zu lesen als vorher; der Gewinn ist bescheiden, wenige Prozent beim Code-Review und etwa ein Zehntel beim Planreview. Reviews verlangen, jeden Blocker gegen den stärksten Beleg abzuwägen, dass er nicht hält. Das überwachte Review mit Codex und Antigravity behält genau die Eingabe des vorigen Releases, weil jede gemessene neue Formulierung dieses Review in irgendeiner Hinsicht schlechter machte. Ein Refute muss jetzt von einem separaten Refuter kommen; ein Gate-Code-Review, das schon unter dem vorigen Release lief, braucht deshalb eine frische Refute-Runde, bevor es bestehen kann.

Bekannte Grenzen: Die Rückgabe im Review, ihr Stopp-Feld und ein frischer zweiter Prüfer wurden gebaut und vor dem Release wieder gestrichen. Der Abwägungssatz ist auf den Wegen, die ihn tragen, nicht gemessen, und die Studie zur ersten Lösung konnte die Releases nicht unterscheiden.

## v2.133.1 — Abgesicherter Review-Push

Wenn der Dispatcher ein bestandenes Review veröffentlicht, verhindert ein bereits bestehender Stopp oder ein Veto des Owners jetzt den Push, und Erfolg wird erst gemeldet, wenn genau die geprüfte Attestierung auf dem Server liegt. Ein gestoppter Lauf hinterlässt keine Review-Zeile mehr.

Bekannte Grenzen: ein bereits laufender Push wird nicht zurückgeholt, und einen Worker, dessen eigener Push hängen blieb, pusht der Steward weiter von Hand.

## v2.133.0 — Klarere Anweisungen für die erste Lösung

Der Prozess sagt Modellen jetzt auf jedem Weg, welches Ergebnis sie zeigen sollen, statt wie sie arbeiten sollen, ohne dass ein Schutz wegfällt. Reviews prüfen zuerst Weg und Stufe, dann Wirkungen und Gegenbeispiele. Fix-Runden vergleichen, was sich vor und nach der Reparatur ändert. Invarianten-Entscheidungen bekommen ein Beispiel für ihre Wiederverwendung. UI-Arbeit nennt ihre beabsichtigte Hierarchie, und wer umsetzt, schaut früh auf das Rendering.

Bekannte Grenzen: Die neuen Formulierungen kommen ohne gemessenen Wirkungsnachweis. Die Lücke im kritischen Halt nach einem Squash (R9) und der Fix zum Aufheben eines stehenden Blocks (#551) wurden aus diesem Release gestrichen und kommen später, ebenso JSON-Reviews und Remote-Worker.

## v2.132.0 — Echte Welt: strengerer kritischer Halt, gemessene Review-Unabhängigkeit, gezählte Lanes und Nightlies

Eine kritische Story kommt nicht mehr über einen früher herabgestuften Entwurf, ein fehlendes Review oder einen gelöschten Plan am Owner vorbei; im Zweifel hält der Prozess an und fragt. Der Prozess misst jetzt, ob ein Review wirklich von einer zweiten Modellfamilie kam, wie lange der Zug braucht und was die nächtliche volle Suite findet, die Grundlage für schnellere Züge mit Testauswahl als Nächstes. Ist die zweite Modellfamilie nicht verfügbar, hält ein einziger Befehl den Grund fest und startet das Review mit derselben Familie, statt die Arbeit liegen zu lassen. Das zusätzliche dritte Planreview für große Stories entfällt standardmäßig.

Bekannte Grenzen: vollautomatische Reviews mit einer Familie, Remote-Worker und strukturierte Review-Ausgabe kommen im nächsten Release.

## v2.131.1 — Eine spätere Planreview-Runde senkt ein kritisches Risiko nicht mehr unbestätigt

Sah eine Planreview-Runde einen Plan als kritisch und eine spätere als niedrig, ließ der kritische Halt ihn ohne Bestätigung des Owners durch. Jetzt zählt das höchste Risiko, das irgendeine Runde gesehen hat, und eine Herabstufung braucht wieder die Bestätigung des Owners. Das Gate doc-drift wird wegen der optionalen Produktnachweis-Datei nicht mehr rot.

## v2.131.0 — Wahrheit: passive Messung, strenge Formulare im Schatten und ein Halt für kritische Stories

Das ist das erste Release der Roadmap in fünf Schritten. Ab dem Update misst der Prozess sich selbst und das Produkt mit festen Definitionen. Er zählt Ablehnungen beim Attest, Owner-Aufwand, ausgelieferte Defekte mit ihrer Schwere, den Ertrag von Reviews und verschwendete Testzeit. Die ersten 25 Produkt-Issues nach dem Update bilden die eingefrorene Ausgangsbasis, mit der spätere Releases verglichen werden. Ein Plan nennt jetzt sein Risiko. Eine kritische Story erreicht main erst, wenn der Owner zwei oder drei konkrete Beispiele bestätigt hat, was sie tun muss. Ältere Pläne sind davon nicht betroffen. Neue Pläne und Reviewberichte entstehen über Formulare. Die strenge Formprüfung läuft zuerst im Schattenbetrieb: Sie hält fest, was sie ablehnen würde, und lehnt noch nichts ab. Ein wöchentlicher Produktbericht fragt den Owner nach einem Urteil zu bis zu fünf gelandeten Funktionen. Das Sperren des Towers leert jetzt alle Zahlen sofort.

Bekannte Einschränkungen: Änderungen am Gate-Log und echte Geräteläufe kommen mit v2.132. Zielwerte aus den Daten eines Projekts bleiben Hypothesen für dieses Projekt.

## v2.130.0 — Status aus Fakten, Weiterarbeit nach Owner-Antwort und Formular-Helfer für Reviewberichte

Ein gelandeter Branch gibt seinen Arbeitsplatz jetzt selbst frei, auch wenn er auf origin schon gelöscht ist; die WIP-Diagnose sagt, warum ein Branch noch zählt. Eine `blocked`-Meldung, die neuere Fakten überholt haben, zeigt der Tower als veraltet an, mit Alter und Zuständigkeit; die Sperre bleibt aber wirksam, bis sie aufgehoben wird. Eine `blocked`-Meldung braucht jetzt eine Klasse und eine Notiz. Beantwortet der Owner eine Frage, auf die eine lokale Sitzung gewartet hat, und ist diese Sitzung beendet, startet der Controller dieselbe Phase von sich aus neu. Für Reviewberichte füllt und ersetzt `form.py` Nachweiszeilen, schreibt begründete Skip-Einträge und qualifiziert Planverweise; jede Attest-Ablehnung nennt den Befehl, der sie behebt, und `attest.py --dry-run` prüft einen Bericht vor dem Commit. Gate-Ereignisse halten die erste aussagekräftige Fehlerzeile fest statt einer pytest-Kopfzeile. Bekannte Einschränkungen: Handgeschriebene neue Berichte und Pläne werden noch nicht abgelehnt (das kommt in v2.131), und die Weiterarbeit nach einer Antwort gilt nur für lokale Sitzungen.

## v2.129.0 — Owner-Fragen mit Vetofrist, gestapelte Branches behalten ihr Review, docs-Konflikte ohne neues Review, D8 nach Plan und gerechtere Zugschuld

Eine Frage an den Owner, deren Antwort sich später umkehren lässt, hält die Arbeit nicht mehr an. Die Sitzung arbeitet mit ihrer Empfehlung weiter, der Tower listet, was so entschieden wurde, und innerhalb einer Vetofrist (standardmäßig 24 Stunden) kann der Owner die Arbeit mit eigenen Worten zurückschicken. Fragen zu Releases, Daten, Geheimnissen, Kosten oder Bereitstellung warten weiter auf den Owner. Ein auf einen anderen gestapelter Branch behält sein Review, wenn der andere vor dem Landen rebased oder gesquasht wurde, solange die gelandete Änderung dieselbe ist. Ein Merge-Konflikt, der nur Texte oder Bilder unter `docs/` betrifft, kostet das Code-Review nicht mehr; Projekte, die ihre Doku bauen oder testen, können das abschalten. Die Prüfung der UI-Nachweise verlangt keine Nachweise mehr für eine frühere, schon gemergte Phase desselben Issues. Ein roter Merge-Zug beschuldigt nur noch eine Änderung, die den roten Test wirklich erreicht, und sein Log behält den Fehlertext. Bekannte Einschränkungen: Nach der Antwort des Owners auf eine wartende Frage wird die Sitzung noch nicht automatisch fortgesetzt (v2.130), und einige seltene Fälle bei gestapelten Branches und im Zug brauchen weiter einen Rebase oder einen Plannamen in der REVIEW-Zeile.

## v2.128.0 — Eine Übergangstabelle für den Controller, Review-Freigaben über Origin, Haltegründe und ein aktivierbarer Merge-Zug

Die Regeln des Autopiloten stehen jetzt in einer Tabelle. Tower und Steward können je Sitzung ablesen, welche Regel gilt, wer als Nächstes handelt und was als Nächstes geprüft wird. Ein Start lässt sich einreihen und kehrt sofort zurück, statt auf die Gates zu warten. Ein auf einem anderen Rechner bestandenes Review erreicht den Merge-Zug über Origin, ohne dass jemand es weitergeben muss. Festgehaltene Arbeit nennt den Grund und den Zuständigen, ein Infrastrukturabbruch wird einmal wiederholt, und der Tower schlägt Alarm, wenn sich eine beendete Phase vier Stunden lang nicht bewegt hat. Nach der Vergleichswoche kann ein Projekt den Merge-Zug aktivieren: Ein geprüfter Branch wird dann automatisch gemergt, einer nach dem anderen, mit allen Prüfungen und ohne Bereitstellung. Migrationen, Daten und Geheimnisse warten weiter auf den Owner, ebenso die Bereitstellung. Bekannte Einschränkung: Bei aktiviertem Zug kann der Vier-Stunden-Alarm auch für einen bereits gemergten Branch auslösen.

## v2.127.0 — Geprüfte Formate, Zugvergleiche, Testauswahl und Zeit bis zur Produktion

Die Vorlage schreibt Akzeptanzkriterien, Nachweise und Berichtsköpfe in einem einheitlichen Format und kann sie beim Commit prüfen. Projekte können den Autopiloten regelmäßig laufen lassen und eine Woche lang aufzeichnen, wann der Merge-Zug abgefahren wäre. Die automatische Abfahrt ist für v2.128 vorgesehen. Für geeignete manuelle Abfahrten können Projekte schon jetzt eine Testauswahl aktivieren und nachts die vollständige Suite laufen lassen. Schlägt der Nachtlauf fehl, führt der nächste Zug mit testpflichtigen Änderungen alle Tests aus. Der Tower zeigt, wie lange Änderungen bis zur Produktion brauchen, wo sie warten und welche Zeiten geschätzt sind.

## v2.126.0 — Umbrella-Pakete, gezieltere Reviews und ein Prozess-Risikoregister

Projekte können zusammengehörige Änderungen in einem Umbrella-Paket bündeln. Jeder Teil hat eigene Dateipfade und lässt sich einzeln integrieren. Nach zwei qualifizierten Blockrunden in der ersten Review-Phase eines Plans kann die Umsetzung beginnen. Code-Review und Tests bleiben erforderlich. Nach einem bestandenen Tier-2-Review kann ein unabhängiger Reviewer nur die Korrektur prüfen, wenn sie klein ist und die Merge-Tests am korrigierten Stand bestanden sind. Das Risikoregister macht akzeptierte Risiken sichtbar, wenn dieselben Dateien erneut geändert werden oder eine Bereitstellung ansteht. Vor den ersten neuen Blockeinträgen aus Planreviews müssen die Checkouts für Gates, den Merge-Zug und Worker aktualisiert sein. Zur Auslagerung großer Prozessartefakte aus dem Produkt-Repository erscheint zunächst nur die Analyse. Die Umsetzung folgt in einem späteren Release.

## v2.125.0 — Live-Ausprobieren, eine Frontend-Lane und gezielte Push-Tests auf der Remote-Lane

Der Owner kann eine Frontend-Änderung in der laufenden Vorschau ausprobieren, mit einem Git-Stash zwischen Vorher und Jetzt wechseln und entscheiden, ob sie übernommen wird. Projekte können einen schnelleren Weg für Änderungen in ihren deklarierten Frontend-Pfaden einschalten, bei denen API, Abhängigkeiten und sicherheitsrelevante Bereiche unverändert bleiben. Nach der Live-Abnahme des Owners und einem schnellen Code-Review führt der Merge-Zug die Frontend-Prüfungen aus und beim Push auf die Hauptlinie laufen sie erneut. Die Bereitstellung übernimmt weiterhin das Projekt. Projekte mit einer unterstützten Remote-Warteschlange können außerdem die gezielten Tests beim Push eines Arbeitsbranches auf dem Testrechner ausführen lassen. Liefert der Lauf kein Ergebnis, erklärt der Push-Hook, wie sich der Push wiederholen lässt oder die Prüfungen lokal ausgeführt werden können.

## v2.124.0 — Ein gemeinsames Melderegister für den Merge-Zug, Live-Abnahme über Integrationsmerges hinweg und überwachte Live-Vorschauen

Projekte, die den Merge-Zug aus einer separaten Kopie starten, können ihn in einen verknüpften Projektordner umziehen, damit er dieselben Sperren und Freigaben wie die Hauptkopie sieht. Übernimmt ein Projekt Änderungen aus der Hauptlinie und bleiben Oberfläche und Bildbelege unverändert, kann die bisherige Abnahme des Owners weiter gelten. Unter Linux kann das Projekt seine Vorschau überwachen und bei Fristablauf automatisch beenden lassen. Die lokale Testauswahl erkennt jetzt auch Änderungen an eingebundenen Komponenten, die Git laut Konfiguration ignoriert, und kann so die passenden Tests auswählen. Die Prüfung beim Push auf einem anderen Rechner und das Review von Arbeit, die auf noch wartenden Änderungen aufbaut, sind für später vorgesehen.

## v2.123.0 — Ein Train, der richtig urteilt: Der Basiswächter lässt die Basis laufen, und strenge Aufnahme über Worker-Berichte

Schlagen Tests fehl, weil die Hauptlinie selbst kaputt ist, etwa nach einem Datumswechsel oder einem Rechner-Upgrade, beschuldigt der Merge-Train keine wartende Änderung mehr: Bevor er jemanden beschuldigt, testet er jetzt die Hauptlinie wirklich, und ist sie kaputt, hält er an und nennt die echte Ursache. Eine Änderung, die nur über den Bericht eines Workers in den Train kam, braucht jetzt ein eigenes, frisches Code-Review; ein altes oder schon gemergtes Review, ein noch stehendes „Block“ oder ein Branch, der auf einer gesperrten Änderung aufbaut, lässt sie warten, mit einer Meldung, was zu tun ist. Zwei Tests, die gelegentlich fehlschlugen, sind behoben. Dass ein Train in einer eigenen Kopie des Projekts die Sperren und Freigaben der Hauptkopie sieht, hat sich im Review nicht gesetzt und kommt in einem späteren Release mit einem einfacheren Ansatz. Kein Projekt muss nach dem Update etwas tun.

## v2.122.0 — Testauswahl im Probebetrieb, die Live-Abnahme des Owners als Usability-Urteil, ein Live-Preview-Modul, und Korrekturen an Train und Lanes

Ein Projekt kann den Merge-Train jetzt ausprobieren lassen, nur die Tests laufen zu lassen, die eine Änderung erreichen kann: Der Train lässt weiterhin alle Tests laufen, hält aber jedes Mal fest, ob die kürzere Liste jeden Fehler gefunden hätte. Hat das lange genug gehalten, kann der Owner entscheiden, es einzuschalten, und die Trains werden schneller. Hat der Owner eine Screen-Änderung in einer laufenden Instanz angesehen und abgenommen, kann diese Abnahme jetzt die eigene Usability-Runde im Code-Review ersetzen; ein Review, das den Screen für nicht benutzbar hielt, sperrt weiterhin. Ein neues optionales Modul beschreibt, wie man so eine Live-Prüfung startet, und trägt die Abnahme in den Plan ein. Ein Train verdeckt keine Review-Session mehr, die auf Hilfe wartet, und die Testmaschine warnt, wenn ihr Speicher aufgeräumt werden sollte. Kein Projekt muss nach dem Update etwas tun; der neue Probebetrieb und die Live-Abnahme werden pro Projekt eingeschaltet, jeweils in einem eigenen Commit.

## v2.121.0 — Grundlagen der Remote-Lanes, Review-Korrekturen für zwei Arbeiten auf einem Branch, und Gate-Abbrüche belasten niemanden

Testläufe auf einer entfernten Maschine halten den Start anderer Arbeit nicht mehr auf, lassen sich dort zeitlich begrenzen und sagen, was zu tun ist, wenn die Maschine belegt ist. Teilen sich zwei Arbeiten einen Branch, bekommt jede ihr eigenes Review, und ein altes Review kann nicht mehr für Screens bürgen, die es nicht beurteilt hat. Gibt eine Prüfung auf, weil die Testmaschine belegt ist, belastet der Train die wartende Änderung nicht mehr; er hält an, und der nächste Train kann die Änderung wieder mitnehmen. Dass der Train nur die Tests laufen lässt, die eine Änderung berührt, war für dieses Release geplant, braucht aber noch eine Korrektur und kommt im nächsten. Kein Projekt muss nach dem Update etwas tun.

## v2.120.0 — Ein schnellerer Merge-Train: Delta-Push zu Remote-Lanes, eine Testkonfiguration für Train und Push, und ein neuer roter Test belastet seinen Autor

Dieses Release macht den Merge-Train schneller. Laufen Tests auf einer entfernten Maschine, ist der Code in Sekunden statt in einer halben Minute dort, weil nur die Änderungen übertragen werden, und die entfernte Maschine füllt sich nicht mehr mit Kopien. Ein Train, der von einer veralteten Kopie des Projekts mit abweichenden Testeinstellungen startet, hält jetzt sofort an und sagt, wie man das behebt, statt beim Push alle Tests ein zweites Mal laufen zu lassen. Fügt eine Änderung einen Test hinzu, der scheitert, nimmt der Train diese Änderung sofort heraus, ohne lange Suche nach dem Verursacher. Der Train lässt weiterhin jedes Mal alle Tests laufen; dass er nur die Tests laufen lässt, die eine Änderung berührt, kommt in einem späteren Release. Kein Projekt muss nach dem Update etwas tun.

## v2.119.0 — Hostlast belastet keinen Kandidaten mehr, Attest-Pushes nutzen einen bestandenen Lauf, und eine UI-Änderung muss benutzbar sein

Scheitern Tests nur, weil die Maschine ausgelastet war, wirft der Merge-Train keine gute Änderung mehr hinaus und beschuldigt niemanden. Er wartet auf einen ruhigen Moment, lässt die Tests noch einmal laufen und merged, oder er versucht es mit dem nächsten Train. Ein Push, der nach einem bestandenen Lauf nur Review-Notizen oder eine Freigabe hinzufügt, lässt die Tests nicht noch einmal laufen; er dauert Sekunden und kann nicht an einer ausgelasteten Maschine scheitern. Eine Bildschirm-Änderung muss jetzt benutzbar sein, nicht nur korrekt: Der Reviewer beurteilt jeden Screenshot so, wie ihn jemand zum ersten Mal sieht, und ein Screen, der als nicht benutzbar gilt, lässt sich nicht mergen. Der Steward gibt bei jeder Frage zu einem Screen seine eigene Einschätzung und einen Vorschlag zur Behebung ab, und der Owner sieht ein Vorher und Nachher, bevor etwas vom vereinbarten Design abweicht. Screenshots lassen sich mit realistischen, aber erfundenen Daten machen, sodass lange Namen und volle Listen im Review sichtbar werden, ohne Kundendaten. Jedes Projekt prüft nach dem Update seine offenen Bildschirm-Änderungen einmal nach.

## v2.118.0 — Jede sichtbare UI-Änderung vor den Augen des Owners, eine Remote-Lane für geroutete Stages und das alte Steward-Overlay entfernt

Der Owner sieht jetzt jede UI-Änderung, die auf dem Bildschirm sichtbar ist. Die LAN-Ansicht des Towers hat einen Abschnitt „Screens changed“ mit Vorher- und Nachher-Bildern: Laufendes zuerst, dann Gemergtes nach Tag. Der Steward schickt einmal am Tag eine Zeile, wenn sich etwas geändert hat, und der Wochen-Digest verlinkt dieselben Bilder. Änderungen ohne sichtbaren Unterschied bleiben aus dem Weg. Eine UI-Änderung lässt sich nicht mehr ohne ihre Screenshots oder einen genannten Grund mergen, darum erklärt jedes Projekt einmal, wo seine Screens liegen. Eine Remote-Testlane ist jetzt bereit für einzelne Merge-Stages. Ein hängender Lauf endet als Abbruch, nie als rot. Der Host räumt alles ab, was die Tests zurückgelassen haben, und ein gescheitertes Aufräumen zeigt sich als Warnung, nie als Ergebnis. Die alte Steward-Notizdatei wird nicht mehr gelesen; ein Projekt, das sie noch hat, benennt sie um. Ein Projekt, das v2.117 übersprungen hat, macht zuerst die Schritte von v2.117; sie stehen im CHANGELOG-Eintrag noch einmal.

## v2.117.0 — Steward auf `/tower`, verständliche Owner-Fragen, schnellere rote Läufe, eine aktuelle Tower-Ansicht, Cross-Model-Reviews und entfernte Lanes

Dieses Release bündelt mehrere Verbesserungen in einem Update. Die Steward-Rolle startet jetzt mit `/tower`, weil Claude Code den Namen `/steward` für einen eigenen Befehl nutzt; ein Projekt mit eigenen Ergänzungen zum Steward-Befehl verschiebt eine Datei, und laufende Steward-Sitzungen werden mit `/tower` neu gestartet. Technische Fragen der Worker entscheidet der Steward selbst und fragt den Owner nur nach Zielen, Aussehen und Bedienung, Kosten und Risiken, in einfacher Sprache und bei Bildschirmen immer mit sichtbarem Entwurf. Ein Test, der nur manchmal scheitert, erzwingt keinen kompletten Testlauf mehr: Ein Projekt kann nur die gescheiterten Tests noch einmal laufen lassen, und der Test bleibt als zu behebender Fehler vermerkt. Ein Lauf, den die Maschine wegen Speichermangels abbricht, zählt gegen niemanden mehr, und ein neuer Aufräumbefehl entfernt liegengebliebene Kopien aus temporären Ordnern. Die Übersicht des Towers zeigt jetzt, was gerade arbeitet und wer auf wen wartet, Sekunden statt Minuten alt. Reviews gehen von selbst an eine andere KI-Modellfamilie, die Prüfung der Reviews verschwendet weniger Runden und stellt jetzt sicher, dass wirklich eine zweite Modellfamilie die Arbeit gelesen hat. Ein Testlauf kann auf einen stärkeren Rechner umziehen, und seine Ergebnisse zählen trotzdem.

## v2.114.3 — Review von v2.108–v2.114: Updates behalten, was ein Projekt hat

Ein unabhängiges Review der letzten zehn Releases fand Fehler, die die Tests nicht mehr abdeckten. Ein Update löscht oder friert keine Module und Adapter mehr ein, die ein Projekt schon hat, auch kein eingetragenes Inventar-Gate — auch nicht mit reinem `copier update`, das bisher bei jedem Update die Dateien aller optionalen Module löschte. Das Review-Gate prüft wieder, ob ein benannter Test existiert, statt einen Helper-Aufruf oder eine Logzeile gelten zu lassen, und hält nur fest, was es geprüft hat. Der Merge-Train unterscheidet bei gängigen Shell- und Python-Optionen wieder eine rote von einer fehlenden Suite, und mehrere Gates sowie die Tower-Webansicht lehnen jetzt ab, statt durchzulassen, wenn sie ihre Eingabe nicht lesen können.

## v2.114.2 — Opt-in-Module und `harnesses.antigravity` in `.copier-answers.yml` erhalten

Behebt einen Fehler in `template/.copier-answers.yml.jinja`, durch den `harnesses.antigravity` sowie die vier ab `v2.113.0` optionalen Module (`sim_pool`, `tower_ui`, `optimization`, `inventories`) nicht nach `.copier-answers.yml` zurückgeschrieben wurden und bei `copier update` / `template_update.py` wieder verloren gingen; abgesichert durch einen Paritätstest gegen `copier.yml`.

## v2.114.1 — JavaScript-Syntaxfehler in `tower_ui.py` behoben

Behebt einen Fehler in `scripts/process/tower_ui.py`, bei dem `split("\n")` im eingebetteten JavaScript durch einen fehlenden Raw-String zu einem echten Zeilenumbruch wurde und der Browser die Seite mit einem `SyntaxError` leer ließ; abgesichert durch einen automatischen `node --check`-Regressionstest.

## v2.114.0 — Antigravity-CLI-Harness (`agy`) & Gemini-4-Worker-/Review-Unterstützung

Die Antigravity CLI (`agy`) ist jetzt ein vollwertiges Harness neben Claude Code und Codex: Mit `harness: antigravity` (oder `claude+antigravity` für den Parallelbetrieb im selben Repo) werden `AGENTS.md` und alle 11 nativen `.agents/skills/<name>/SKILL.md`-Slash-Commands gerendert; `dispatch.py --harness antigravity` startet Gemini-4-Worker (`gemini-4-hydrogen`, `gemini-4-neon`, `gemini-4-carbon`, `gemini-4-argon`) über `docs/process/model-policy.antigravity.json`, und Gemini-Modelle zählen direkt als Cross-Model-Review-Familie.

## v2.113.1 — Operative Stolperfallen in den schlanken Agent-Commands nachgeschärft

Feinschliff zur Command-Diät aus `v2.111.0`: ergänzt rund 12 Netto-Zeilen gezielter Alltagshinweise direkt in `/steward`, `/plan`, `/review` und `/execute` — darunter der `ui-check:`-Formatblock, der Worktree-Hinweis für ungetrackte Drafts, `AskUserQuestion`-Bündelung, `FINDING`-Blocker-Felder, Skip-/Refute-Platzierung und Subagent-Eskalationsregeln — damit die Commands schlank bleiben, ohne operative Leitplanken einzubüßen.

## v2.113.0 — Schlankere Attestierung, einfacherer Train-Parser & optionale Spezial-Module

Vierte und letzte Welle der `dev-process`-Entschlackung: ersetzt ~900 Zeilen handgebautes `index.lock`/`commit-tree`-Git-Plumbing und Multi-Language-Skip-Lexer in `attest.py` und `attest_evidence.py` durch natives `git commit --only` und einen kompakten Test-Existenz-Check (inkl. −1.330 Zeilen überholter Seam-/Lexer-Tests), vereinfacht den Shell-Parser in `train.py`, lagert den kompakten Mandats-Reader `mandate.py` aus und zieht vier spezialisierte Toolsets (`sim_pool`, `tower_ui`, `optimization`, `inventories`) hinter optionale `copier.yml`-Module, sodass Standard-Installationen rund 4.300 Zeilen weniger ungenutzte Skripte mitbringen — bei vollem Erhalt aller Kern-Gates, Reviews und `process_kpis.py`.

## v2.112.0 — Gemeinsame Prozess-Primitive, gebündelte Journal-Reads & Schuldenabbau

Dritte Welle der `dev-process`-Entschlackung: bündelt plattformübergreifendes File-Locking, atomare JSON-/Text-Writes und Worktree-Parsing in `scripts/process/process_git.py` (und schließt dabei Windows- und Thread-Lücken in `_ChainLock` und `_TrainLock`), stellt `dispatch._plan_states()` von N einzelnen `git show`-Aufrufen auf ein gecachtes `cat-file --batch` um, entfernt überflüssige `.jinja`-Endungen von vier statischen Gate-Skripten, räumt toten Code sowie den pensionierten `v2.77`-Shim `attest --archive` auf und faltet zwei Sammel-Testdateien in ihre Besitzer-Suites ein.

## v2.111.0 — Schlanke Agent-Commands, gestraffte Prozess-Doku & Repo-Hausputz

Zweite Welle der `dev-process`-Entschlackung: kürzt `/plan`, `/execute`, `/review` und `/steward` um rund 75 % auf prägnante Checklisten mit klaren Single-Owner-Verweisen auf `docs/process/`, strafft zentrale Prozessdokumente um ~650 Zeilen ohne Verlust von Verträgen oder Abschnitten, verschlankt `tests/test_core_docs.py`, archiviert Changelogs vor `v2.90` und räumt 104 abgeschlossene Analyse-Dateien sowie veraltete `v2.69`-Übersichten aus dem Template-Repo.

## v2.110.0 — Schnellerer CI-Testunterbau, geteilter Render-/Git-Cache & Spec-Kit-Lint-Bereinigung

Erste Welle der `dev-process`-Entschlackung: behebt sechs `F541`-Lint-Fehler in `scripts/process/check_speckit.py` (jetzt zusammen mit `sbom` im gerenderten Lint-Test abgedeckt) und rüstet den Test-Unterbau des Template-Repos auf einen worker-übergreifenden Copier-/Git-Cache, In-Process-Prüfungen und `worksteal`-Parallelität um, damit die folgenden Aufräum-Wellen in wenigen Minuten statt 20–24 Minuten verifizieren.

## v2.109.0 — Komponenten-UI-Hygiene, `track_refs`, Consumer-Blast-Radius & Tier-2-Light-Abgleich

Frontend-Teams mit Single-Owner-Komponentenbibliotheken und Design-Tokens können über `docs/process/ui-hygiene.local.json` jetzt schlanke, deterministische Diff-Prüfungen hinzuschalten (ohne Datei völlig geräuschlos): selbst auf schnellen Tier-1-Branches meldet `ui-check` neue rohe Farbwerte außerhalb der Token-Dateien, stoppt ungeplante Raw-HTML-Sinks (`dangerouslySetInnerHTML`, `.innerHTML` usw.), prüft die Eintragung neuer Shared-Primitives im Komponentenkatalog und kann für Änderungen an Shared-Primitives/Tokens einen Tier-2+-Plan verlangen — gleichzeitig listet `make_review_bundle.py` automatisch den statischen Consumer-Blast-Radius geänderter Basis-Komponenten. Über `track_refs` in `model-policy.local.json` erhalten Nicht-Review-Worker pro Track automatisch ihre Design-Referenzen (niemals Reviewer), Tier-2-Light-Pläne mit `skipped plan-review work=<id>-plan: tier-2-light, ...` laufen endlich ohne Deadlock durch `dispatch.py chain` (bei unverändert strengen Schutzgrenzen für Tier 3, `REPLAN … rebuild` und Gate-Code), und die Abgrenzung Tier 0 vs. Tier 1 stellt klar, dass jede beobachtbare Verhaltensänderung einen Test bekommt.

## v2.108.0 — Minimalistisches LAN-Frontend (`tower_ui.py`) und race-sichere Queue-Operationen

Mit `uv run scripts/process/tower_ui.py` steht jetzt eine ruhige, minimalistische Single-Repo-Webansicht bereit, die laufende Worktrees und Worker (samt inline aufklappbarer Plan- und Spec-Kit-Checklisten sowie On-Demand-Log-Tail), `queue.json`, rote Gates und Overlaps auch von anderen Geräten im eigenen privaten LAN anzeigt — komplett ohne externe Abhängigkeiten oder CDN. Der Server bindet standardmäßig nur lokal, bleibt bis zum Entsperren mit einem Bearer-Token (`$TOWER_UI_TOKEN` oder beim Start generiert) im Read-only-Modus, schützt Logs und Live-Terminal-Snippets im LAN und führt ausschließlich sicher erlaubte `dispatch.py`-Aktionen aus (`drain`, `autopilot`, `say`, Codex-`handoff`, `stop` ohne `--force` sowie die neuen race-sicheren Befehle `queue move` und `queue drop`).

## v2.107.0 — Partner-Steward-Profil, Zero-LLM-Autopilot und schlanke Worker-Übergänge

Der Steward arbeitet jetzt als interaktiver Partner zum Ideenentwickeln, Parzellenschneiden und Zeigen schneller wegwerfbarer Frontend-Drafts (über kurze Research- und Draft-Subagents, damit sein Kontext schlank bleibt), ohne jemals Produktcode zu implementieren, zu reviewen oder zu attestieren. Mechanische Phasenübergänge, fertige Codex-Review-Handoffs, Queue-Nachrücken und sichere Host-only-Hygiene (`tidy.apply_host`) laufen über `dispatch.py autopilot --tidy` deterministisch mit 0 LLM-Tokens im Hintergrund weiter — so bleibt die Pipeline auch während eines Brainstormings in Bewegung und der Steward meldet sich nur bei Ausnahmen, Abstürzen (`failed`) und echten Entscheidungen. Kleine Tier-1- und Tier-2-Light-Parzellen lassen sich warm in einer Session planen und umsetzen (`--phase build` / `--warm`) samt `--brief`/`--ref`-Kontext, Fix-Runden nach Review-Blockern behalten über die optionale `fix`-Policy-Zelle automatisch Reviewer-Modellstärke, und `REPLAN … rebuild` erzwingt automatisch ein neues Plan-Review ohne Deadlock nach dem Abhaken der Tasks.

## v2.106.0 — Host-Hygiene, Simulator-Pool, Doku-Quietness, Parzellierung und Re-Review-Entlastung

Abgeschlossene Agent-Worktrees, tote tmux-Fenster, verwaiste Testprozesse, alte Merge-Train-Branches, veraltete Logs und überzählige macOS-Simulatoren müllen Rechner nicht mehr voll: Der Dispatch räumt saubere gemergte Worktrees automatisch weg, `tidy` löscht alte lokale Branches, Logs, Bundles und inaktive Build-Caches sicher, und macOS-Projekte können über Multi-Slot-Lanes einen festen Pool von Simulatoren (`sim_pool.py`) wiederverwenden, statt für jedes Issue einen neuen anzulegen. Reine Dokumentations-Änderungen überspringen jetzt zuverlässig unnötige Frontend- und Backend-Testläufe in `test_select`, `finish` und im Merge-Train (mit einem Einzeiler `"inert": "default"` als Opt-in), und lokale Gate-Caches bleiben über übersprungene Gates und Branch-Pushes hinweg stabil. Frontend- und UI-Überarbeitungen lassen sich durch Parzellierungs-Leitlinien, Tier-2-Light, einen unversiegelten `"iterating"`-Modus für Design-Contracts und ruhigere UI-Prüfungen deutlich schlanker bei Tier 1/2 halten; gleichzeitig lösen mehrphasige Issues, nachgezogene Task-/News-Einträge oder sauber rebasierte Force-Pushes keine unnötigen Re-Reviews mehr aus.

## v2.105.0 — Parallele Gates, schneller Merge-Train und ehrliche Telemetrie

Lokale Prozessprüfungen laufen jetzt parallel und merken sich einen sauberen grünen Commit, sodass Abschluss und Push dieselben Prüfungen nicht mehr zweimal fahren — bei jeder Änderung an Branch, Push-Ziel, lokaler Konfiguration oder lokalen Gate-Skripten prüfen sie weiterhin neu. Ein Stack mit eigenem Test-Selector führt seine ausgewählten Tests jetzt tatsächlich aus statt auf die volle Suite zurückzufallen, und der Merge-Train nutzt sein eigenes Staging-Worktree sicher wieder, schützt sich gegen parallele Doppelstarts, liest das Journal gebündelt und löscht gemergte Remote-Branches gemeinsam statt einzeln. Kosten- und Kontextberichte messen jetzt ehrlich über Claude- und OpenAI/Codex-Transkripte ohne Doppelzählung von Cache- oder Reasoning-Tokens, erfassen Kontext-Compactions und Cache-Trefferquoten, unterstützen optionale Modellpreise und zeigen realistische Phasen-Budgets samt Review-Größen und Ausnahmen.

## v2.104.0 — Weniger Review-Runden, schlankere Bundles und begrenzter Kontext

Ein Review hält jetzt nach drei blockierenden Runden an, bis der Owner entscheidet, wie es weitergeht, und ein Plan-Review kann keine spätere Runde mehr freigeben, ohne die Vorrunden festzuhalten. Spekulative Einwände über erdachte künftige Änderungen blockieren ein Review nicht mehr. Review-Pakete sind spürbar schlanker und fehlerfreier: Plan-Reviews enthalten nur noch, was ein Plan-Reviewer wirklich braucht, zugehörige Spezifikationen liegen automatisch bei, Binärdateien verdoppeln den Diff nicht mehr, und fehlende Fix-Notizen fallen schon vor dem erneuten Review auf. Auch langlebige Sitzungen bleiben leicht: Codex lädt die Kernregeln nicht mehr doppelt, die Übersicht blendet alte abgeschlossene Berichte und überlange Dateilisten standardmäßig aus, das Aufräumen entfernt alte Branch-Zustandsdateien sicher, und hängende Rückfragen werden schon nach drei statt zehn Minuten gemeldet.

## v2.103.0 — Der Zug mergt, was auf origin liegt; eine volle Platte warnt, bevor sie hält; eine Faltung trägt keine Arbeit

Der Merge-Zug meldet keinen Merge-Konflikt mehr und gibt keinem Worker die Schuld, wenn seine eigene Kopie eines Branches nur älter ist als die auf dem Server. Er nimmt dann die Kopie des Servers. Eine fast volle Platte bekommt jetzt eine Warnung; der Zug hält erst, wenn weniger als 2 GB frei sind. Das Aufräumen des Journals macht die Review-Prüfung nicht mehr rot für Arbeit, die längst gemergt ist. Ein Test, der mehrere Lanes ausprobiert und eine besetzt findet, macht nicht mehr jeden gescheiterten Lauf zum „Abbruch“, so dass eine kaputte Hauptlinie wieder als kaputt erkannt wird.

## v2.102.0 — Ein Leser für Markdown-Überschriften; ein Release-Lauf, der die Platte schont

Die Prüfungen lesen Markdown-Überschriften jetzt so, wie ein Leser sie sieht, alle mit einer Regel. Eine Zeile nur aus `##`, ein Code-Block, den eine Zeile mit zusätzlichem Text schließt, oder eine Code-Marke in einem Kommentar lassen keine Prüfung mehr eine Überschrift sehen, die das Dokument nicht zeigt. Lässt sich eine Datei zweifach lesen, sagt die Prüfung das und nennt die Zeile, statt zu raten. Das Release-Werkzeug des Templates füllt die Platte nicht mehr und verliert bei einem gescheiterten Lauf keine halb geschriebenen Release-Notizen.

## v2.101.0 — Ein Nutzerziel für Web und native Apps

Ein Team kann gemeinsames Verhalten auf mehreren Geräten in einer Story beschreiben. Pro Gerät lässt sich festhalten, welches Issue noch offen ist. Ein gemeinsamer Plan kann die Designregeln jeder Plattform gezielt zitieren. Im Review-Bericht wird sichtbar, wenn mehrere Urteile denselben Änderungsstand betreffen.

## v2.100.0 — Härtung hinter einem intakten Schutz; vier Review-Regeln; eine Regel für die Zugehörigkeit von Reports

Eine Härtung, die eine Sicherheitsgrenze nicht wieder öffnen kann, weil ein anderer Schutz in Kraft bleibt, darf jetzt mit Tier 2 statt dem schwersten Tier 3 geprüft werden. Dafür braucht sie eine Suche über jeden Pfad, zwei Tests und keine Änderung an der einzigen Prüfung der Grenze. Reviews nennen jetzt zuerst, wofür die Änderung da ist, melden ihre Prozessideen, ohne sie anzuwenden, verfolgen jedes neue Feld bis dorthin, wo es landet, und legen ein Folge-Issue pro Ursache an. Eine Prüfung, die Kenni kopieren musste, ist jetzt Teil des Templates, sodass Kennis nächstes Update dieser Datei kein Review braucht.

## v2.99.0 — Eine stillgelegte Story behält ihre ID; kein grünes Gate ohne git; eine Regel für Freigaben

Eine Story, deren Inhalt anderswo hin gewandert ist, kann jetzt als Grabstein liegen bleiben: leer, mit einem Verweis, wohin der Inhalt ging. Alte Pläne, die sie nennen, funktionieren weiter, und ihre Nummer wird nie wieder vergeben. Kann git auf einem Rechner nicht laufen, scheitern die Prüfungen jetzt, statt still durchzugehen. Das Werkzeug, das ein Review festhält, schreibt keine Freigaben mehr, die die Prüfung danach ablehnt. Ein frischer Branch vergleicht sich nicht mehr mit einer veralteten Kopie der Hauptlinie, attest versteht mehr davon, wie Pläne und Tests tatsächlich geschrieben werden, und ein kleiner Altbefund darf ein benannter Rest bleiben, statt ein Issue zu werden.

## v2.98.0 — Der Zug verliert keine Stunden mehr an fremde Gründe

Eine volle Platte auf der Maschine, die den Merge-Zug fährt, führt nicht mehr dazu, dass der Zug nach stundenlanger Suche eine unschuldige Arbeit beschuldigt und absetzt; er hält sofort an und sagt, dass die Platte voll ist. Der Planungsschritt des Zugs wird nicht mehr mit jedem alten Branch langsamer, und ein Commit, der ein anderes Issue nur erwähnt, bekommt eine klare Meldung, wie es zu beheben ist.

## v2.97.0 — Steuerung mit Grenzen: offene Arbeit gemessen und begrenzt, Lanes für schwere Läufe

Die Optimierungsschleife sieht jetzt offene Arbeit, nicht nur gemergte: wie viele Issues gleichzeitig in Arbeit sind, wie lange jedes schon läuft und wie stark es wächst, und ob neue Issues schneller kommen als geschlossene. Die Wert-Messung findet lange laufende Produkt-Epics, die sie bisher übersah. Die Startlast einer Sitzung wird je Harness gemessen, und ein Trockenlauf des Template-Updates sagt, welche Änderungen ein Projekt jetzt übernehmen muss; ab diesem Release ist jede Änderung in den Notes als verlangt, empfohlen oder optional markiert. Ein Projekt kann jetzt in seinem Mandat Grenzen setzen: wie viele Issues je Track gleichzeitig in Arbeit sein dürfen (der Steward startet dann nichts in einem vollen Track), wie groß der Anteil reiner Prozessarbeit werden darf und wie oft Template-Updates übernommen werden. Zwei schwere Testläufe auf einer Maschine kollidieren nicht mehr.

## v2.95.0 — Ein Abbruch durch Last ist kein Befund über einen Passagier

Bricht ein Testlauf ab, weil die Maschine überlastet ist oder eine Lane belegt bleibt, sucht der Merge-Zug nicht mehr unter den wartenden Arbeiten nach einem Schuldigen und setzt keine unschuldige mehr ab. Er wartet, bis die Last sinkt, läuft einmal neu, und erst wenn auch das abbricht, entscheidet ein frischer Lauf der Hauptlinie. Ein Test, der jedes Mal hängt, wird weiterhin gefunden und seine Arbeit vom Zug genommen. Ein eigener Watchdog des Projekts kann einen solchen Abbruch melden, indem er eine Zeile in eine Datei schreibt, die der Zug nennt.

## v2.94.0 — Weniger Wiederholung im Durchlauf; Messwerte, die Werkzeuge schreiben

Eine Arbeit fährt für ein Plan-Review nicht mehr die vollen Prüfungen, und `finish` spart einen Lauf. Prüfungen, die nur beim Merge zählen, halten eine Arbeit jetzt schon in `finish` und im Zug an, nicht erst beim Push. Texte, die nach einem sauberen Rebase ein neues Review verlangten, sind korrigiert. Zwei Spec-Kit-Schritte, die nichts verlangte, sind optional. Die Werkzeuge halten jetzt fest, ohne neue Zeile für einen Agenten, was jede Phase einer Arbeit gekostet hat, wie groß eine Arbeit beim Review war und welche Fixes eine Regression einer früheren Arbeit reparieren könnten. Für neue Regeln ist das Template bis zum 8. Dezember eingefroren.

## v2.93.0 — Stabile AC-Kennungen; ein Design-GO nur mit voller Abdeckung

Jedes Akzeptanzkriterium behält seine Kennung jetzt dauerhaft: Ein gelöschtes wird als zurückgezogen markiert, statt zu verschwinden, und die Prüfung vergleicht mit dem Stand, an dem der Branch begann. So wird ein Kriterium nicht mehr versehentlich umnummeriert. Ein Plan, der ein Kriterium aus der Liste des Produkts zitiert, gilt nicht mehr fälschlich als Träger eines eigenen Kriteriums. Eine Design-Runde listet jetzt ihre Ansichten, Zustände, Bildschirmgrößen und Themes in einer Datei, und ein GO verlangt, dass jedes Kriterium, das sie zeigt, durch einen Design-Zustand oder eine Owner-Entscheidung mit ID abgedeckt ist. Diese Tabelle berechnet die Prüfung selbst.

## v2.92.0 — Ein Registry-Checker für Template und Projekt; Tokens aus Claude-Code-Transkripten

Die Liste dessen, was das Produkt kann (die Feature-Registry), darf jetzt die Form eines Projekts annehmen: ein Ordner je Fähigkeit, Tests je Plattform, ein Story-Status. Das Template prüft sie, ein Projekt braucht keinen eigenen Checker mehr. Jedes Akzeptanzkriterium bekommt eine feste Kennung und kann sagen, ob es schon funktioniert oder noch ein Ziel ist, und auf welcher Plattform. Ein Befehl vergibt die Kennungen für eine bestehende Registry. Außerdem kann der Prozess jetzt zählen, wie viele Tokens die Claude-Code-Sitzungen eines Issues verbraucht haben, über alle seine Phasen.

## v2.91.0 — Der Zug plant schneller und sagt, wer warum zurückbleibt

Bevor der Merge-Zug losfährt, ermittelt er, welche Branches einsteigen dürfen. In einem großen Repo mit Hunderten alter Branches dauerte das über eine Viertelstunde. Jetzt liest er nur, was er braucht, und fragt git viel seltener: Auf einem Test-Repo mit 600 Branches sinkt die Planung von 44 auf 9 Sekunden, mit demselben Ergebnis. Außerdem sagt jeder Zuglauf für jeden Branch, der zurückbleibt, warum. Bisher tat das nur die getrennte Planungsansicht.

## v2.90.0 — Der Zug bleibt bei dem, was er geprüft hat

Der Merge-Zug merkt sich jetzt genau, welche Commits er beim Start geprüft hat, und merged diese. Ein Fix, den ein Worker während des Laufs pusht, wartet auf den nächsten Zug. Er verwirrt nicht mehr die Suche nach dem Branch, der die Tests gebrochen hat, sodass kein falscher Branch beschuldigt wird. Hält ein Worker seinen Branch an, während der Zug läuft, lässt der Zug ihn vor dem Push weg. Das Cockpit zeigt auch einen zurückgehaltenen Branch, wenn eine spätere Notiz das verdeckt. Nachrichten an laufende Sitzungen werden nur getippt, wenn das Eingabefeld lesbar und leer ist.

## v2.89.0 — Eine schnelle Prüfung je Kandidat, bevor der Zug boardet

Ein Projekt kann jetzt eine Prüfung nennen, die Sekunden dauert. Der Merge-Zug führt sie an jedem wartenden Branch aus, bevor der lange gemeinsame Testlauf beginnt. Ein Branch, der zweimal durchfällt, bleibt mit einer Notiz an seinen Worker zurück, statt einen Lauf von fünfzig Minuten rot zu machen. Scheitert die Prüfung am Hauptbranch selbst oder kann der Rechner sie nicht ausführen, wird niemand zurückgehalten. Das Cockpit zählt, wie oft die Prüfung lief, einen Branch zurückhielt oder nicht laufen konnte.

## v2.88.0 — Der rote Pfad des Zuges, gemessen

Wird der Merge-Zug rot, hält er jetzt fest, was ihn die Suche nach dem Grund kostet: jeden Retry, jede Basisprüfung und jeden Suchschritt, mit seiner Zeit. In Projekten, die ihre pytest-Ergebnisse benennen, hält er auch fest, welche Tests rot waren und ob es sie vor der Änderung schon gab. Das Cockpit macht daraus eine Zahl: in wie vielen roten Zügen es Zeit gespart hätte, nur die roten Tests zu wiederholen. Der Zug selbst läuft genau wie bisher. Die Idee, nur die roten Tests zu wiederholen, wartet auf diese Zahl, denn vier Planungsrunden konnten nicht zeigen, dass sie etwas spart.

## v2.87.0 — Weniger Leerlauf und Doppelarbeit im Zug

Vier Änderungen gegen Warten und doppelte Läufe. Ein kleiner Fix ohne eigenen Plan geht jetzt den kurzen statt des vollen Wegs und kommt trotzdem in den Merge-Zug. Eine Sitzung, die an einer Freigabe-Frage hängt, wird nach zehn Minuten gemeldet, statt stundenlang zu warten. Ein Branch, der nicht mehr auf den Hauptbranch passt, erfährt das vor seinem letzten Review und nicht erst danach im Zug. Und ein Zug mit eigenem Testbefehl lässt die Tests nicht mehr zweimal laufen.

## v2.86.0 — Wartung: nichts Fehlendes gilt als bestanden

Acht kleine Korrekturen, alle in dieselbe Richtung: Eine Prüfung, die nicht hinsehen konnte, lässt nicht mehr durch. Eine Kopie des Repositorys mit abgeschnittener Historie wird aufgefordert, den Rest zu holen, statt durchgewinkt zu werden; ein Test, den der Runner überspringt, gilt nicht mehr als Beleg; Zahlen, die das Cockpit nicht messen kann, heißen „unbekannt“ statt null; und eine Review-Runde übernimmt nicht mehr die Befunde einer Nachbar-Phase.

## v2.85.0 — Ein Host, der einen Stack nicht kann

Ein Rechner, der einen Teil der Tests eines Projekts nicht ausführen kann — etwa ein Mac ohne die Umgebung des Backends —, pusht seine Branches jetzt, ohne den Owner um das Abschalten der Tests zu bitten. Das Projekt hält in einer Prüfung, die schon auf dem Hauptbranch liegt, fest, welche Hosts diesen Teil nicht können; der Push nennt ihn dann als fällig und fährt den Rest, und nichts gilt als getestet, was nicht lief. Gemergt wird weiterhin nur, wo alles läuft. Jeder verbleibende Weg, eine Prüfung zu überspringen, muss jetzt seinen Grund nennen, und der steht im Protokoll.

## v2.84.0 — Bilder und Notizen ohne Software-Kette

Ein Bild, eine Aufnahme oder eine Notiz abzulegen, startet die Testsuite des Projekts nicht mehr. Die Prozessprüfungen laufen weiter, und als solche Ablage zählen nur Dateitypen, die kein Verhalten ändern können, an Orten, die der Hauptbranch dafür vorgesehen hat; eine Build-Datei oder eine Einstellung wird immer getestet. Pläne für die Benutzeroberfläche beantworten jetzt eine kurze Liste von Fragen: Größen, hell und dunkel, Zustände, der Weg hinein und zurück, extreme Inhalte, Barrierefreiheit und welche UI-Regeln des Projekts sie befolgt haben. Die Prüfung stellt sicher, dass die Fragen beantwortet sind, nicht wie gut; das bleibt Urteil des Reviewers und des Owners. Sie beobachtet zunächst nur und blockiert, sobald der Owner sie einschaltet.

## v2.83.0 — Gates nach dem Inhalt einer Änderung

Ein Projekt kann jetzt einmal festlegen, welche Teile seines Repositorys Benutzeroberfläche, iOS, Backend und so weiter sind, und seine eigenen Prüfungen daran binden. Eine Prüfung für die Oberfläche läuft dann nur, wenn eine Änderung die Oberfläche berührt, und die Ausgabe sagt klar, welche Prüfungen nicht liefen und warum, statt sie als bestanden zu melden. Ein Branch kann seine eigene Prüfung nicht abschalten, indem er diese Teile umdefiniert. Eine kleine Korrektur sorgt außerdem dafür, dass der Prozess keinen Test mehr für das Kriterium eines anderen Issues verlangt, das die Spezifikation nur zitiert.

## v2.82.0 — Läuft in einer abgeschotteten Sandbox

In einer Umgebung, die GitHub erreicht, aber keine Pakete herunterladen darf, blieb der Prozess an zwei Stellen stehen. Eine frische Kopie des Repositorys verlor die Spezifikationsbefehle, weil ihr Ordner von der Versionsverwaltung ausgeschlossen war. Und die Prozessprüfungen wollten eine Bibliothek herunterladen, die der Rechner schon hatte, scheiterten und blockierten jeden Upload, ohne zu sagen warum. Das Setup hält diese Befehle jetzt im Repository. Die Prüfungen nutzen, was schon installiert ist, und sagen klar, wenn etwas fehlt. Ein Test in genau so einer Umgebung läuft jetzt vollständig durch.

## v2.81.0 — Erst richtig messen

Das Prozess-Cockpit zählte in einem echten Projekt falsch: Nachdem main in einen Branch gemergt und auf ihn vorgespult worden war, fehlte der Großteil von drei Wochen Arbeit in seinen Zahlen, ohne Warnung. Es folgt dieser Historie jetzt, zählt keine Änderung doppelt und sagt, warum eine Spalte leer ist, statt einen Strich zu zeigen. Außerdem zeigt es, wie oft die vorgeschriebenen Review-Einträge tatsächlich geschrieben werden, welche wenigen Arbeiten die meisten Review-Runden tragen, und wie sich Zahlen vor und nach einer Prozessversion unterscheiden. Die Plan-Regel aus v2.80.1 erreicht jetzt jedes Agenten-Harness und blockiert nur, wenn das, worauf ein Plan baut, falsch ist. Keine neuen Gates.

## v2.80.1 — Ein Plan nennt, worauf er baut

Ein Plan nennt jetzt, woher jeder Fakt kommt, auf den er sich stützt — Datei und Zeile, Vertragsabschnitt, ein Befehl — oder markiert ihn als Annahme, und ein Plan, der von einer API abhängt, nennt die gelesene Stelle des Vertrags. Eine Nachricht einer anderen Agent-Session gilt als Annahme, bis jemand sie am Code oder Vertrag geprüft hat. Das Plan-Review wertet einen Fakt ohne Quelle als Befund. Anlass war ein Plan, der drei Endpunkte plante, die es schon gab. Keine neuen Gates.

## v2.80.0 — Messen, wo der Prozess wächst

Das KPI-Cockpit findet gemergte Arbeiten jetzt in Git und zählt damit auf jedem Klon, statt null zu zeigen. Neue Berichte zeigen, was jede Arbeit kostete, wie sich Prozess- und Produktzeilen Woche für Woche verhalten und wie die Review-Runden mit der Größe einer Arbeit und der Zahl ihrer Stacks steigen; bestehende Berichte ergänzen Zahlen je Runde und je Tier. Der Plan-Befehl empfiehlt, große oder stackübergreifende Arbeit zu teilen und eine offene Frage mit einem Wegwerf-Spike zu beginnen, und sagt, dass die eigenen Zahlen des Projekts entscheiden, ob sich eine Teilung lohnt. Erzeugte Review-Dateien werden nicht mehr versioniert, und eine neue Prüfung muss nennen, was sie fangen soll. Keine neuen Gates. `tidy --apply` kann die Spec-Verzeichnisse, die es veröffentlicht, wieder pushen, und ein erneuter Lauf postet ihre Pläne nicht doppelt.

## v2.79.0 — Gates, die im Alltag halten

Ein Branch, den der Steward mit einem `blocked`-Bericht anhält, bleibt jetzt aus dem Merge-Train, bis ein neuerer `pushed`- oder `review-pass`-Bericht ihn freigibt; das Stoppen einer Worker-Sitzung gibt ihn nicht frei. Ein Plan nennt den Test zu jedem Akzeptanzkriterium und jedem Zustandsübergang ab seinem ersten Push, und ein Plan mit Zustandstabelle nennt die Invariante, die über sie hält, mit Owner und Test. Das Review-Gate erkennt tabellengetriebene `it.each`-Tests und `*.vitest.*`-Dateien und hält eine Tabellenzelle nicht mehr für einen Test. Worker, die dispatch startet, werden angewiesen, Shell-Befehle zu nutzen, die die Berechtigungs-Allowlist zuordnen kann, und warten nicht mehr auf Rückfragen. `finish.py` funktioniert in einem Repository ohne Remote. Eine falsche Zahl im Plan ist ein Fix, kein Block. Die Korrektur für den Code von Mitfahrern im Train-Push (#322) kommt in einem eigenen Release.

## v2.78.1 — Ein Pass stützt sich nicht auf Belege, die nie ins Repository gelangen

Ein Review-Pass konnte durch einen Eintrag in einer uncommitteten Journal-Datei eines anderen Tages autorisiert werden; der Beleg blieb damit außerhalb des Repositorys. So ein Eintrag zählt jetzt nur, wenn er committet ist oder mit der Attestierung reist; sonst wird der Pass verweigert und nennt die Datei. Nur die gezählten Einträge dieser Arbeit können einen Pass blockieren; fremde Arbeit und Arten, die nur aus dem Plan zählen, bleiben unsichtbar. Die Attestierung verschiebt einen fertigen Plan nicht mehr selbst ins Archiv, weil das Verschieben einer Datei Änderungen eines anderen Programms verlieren kann; sie nennt stattdessen, wie man danach mit einem normalen Commit archiviert, so wie `/finish` es schon tut. Eine blockierende Review-Zeile, die nie committet wurde, wird verweigert statt gezählt, eine Datei, die jemand anders gestagt hat, wird nicht mehr überschrieben, und beim Schreiben hält die Attestierung die Index-Sperre von Git selbst, sodass ein paralleles `git add` scheitert, statt Bytes zu verlieren. Ein Symlink, der anstelle eines Records committet ist, wird verweigert. Die Plan-Prüfung lehnt außerdem eine Transitions-Tabelle ab, deren Kopf- und Trennzeile verschiedene Spaltenzahlen haben.

## v2.78.0 — Ein Review-Befund sagt, wo er liegt

Ein blockierender Review-Befund nennt jetzt seine Stelle im Code. Damit kann das Kennzahl-Cockpit zeigen, wie viele späte Blocks auf Code liegen, den die erste Review-Runde schon gesehen hat — ein Zeichen, dass Runde 1 etwas übersehen hat oder spätere Runden alten Code neu prüfen. Die Zahl beginnt mit dem ersten Review nach dem Update.

## v2.77.2 — Eine Klammer im Testparameter verdeckt keinen echten Fix mehr

Ein pytest-Test, dessen Parameterwert Klammern enthält, etwa `test_x[a[b]]`, wurde unter dem falschen Namen gelesen; ein echter Nachweis von Fehlschlag zu Bestehen konnte deshalb verweigert werden. Das Werkzeug, das den Nachweis misst, nutzt jetzt dieselbe Testnamen-Lesart wie das Review-Gate, und ein Parameter darf Klammern, `]`, Kommas, Unicode enthalten oder leer sein.

## v2.77.1 — Ein Fix ist erst belegt, wenn wirklich der Test grün wurde

Ein Testbericht konnte einen Fix als belegt erscheinen lassen, obwohl kein einzelner Test von Fehlschlag auf Bestehen gewechselt war: Zwei Tests mit gleichem Namen in einer Datei galten als einer. Testberichte werden jetzt nach Datei, Klasse und Name getrennt, und eine Testreferenz, die auch ein anderer Test beansprucht, wird verweigert. Der Telemetrie-Bericht stürzt nicht mehr an einer Befundzeile ab, ein Review-Bundle nennt die Runde, die ein anderer Reviewer bereits blockiert hat, und die Beschreibung der Plan-Prüfung entspricht der Regel, die sie durchsetzt.

## v2.77.0 — Pläne entscheiden mehr vorab, Fixes schließen die ganze Klasse

Die meisten zusätzlichen Review-Runden kamen aus Lücken im Plan oder aus dem vorherigen Fix. Ein Plan für Arbeit mit Zuständen, Lebenszyklen oder Parsern trägt jetzt eine Zustandstabelle mit einem Test je Zeile, und das Plan-Review fragt nach, was darin fehlt. Nach einem zweiten blockierten Durchgang hält der Plan fest, ob weiter geflickt oder neu gebaut wird, und jeder Fix nennt die Stellen, die er geprüft hat, und den Test, der sie abdeckt. Ein neuer Bericht zeigt, ob das die Runden je Arbeit senkt.

## v2.76.1 — Ein Codex-Review-Bericht besteht die Prüfung, ein zitiertes Kriterium ist keine Pflicht

Ein Review des Codex-Reviewers wird beim Push nicht mehr wegen eines fehlenden
Headers abgelehnt. Ein Plan, der das Kriterium eines anderen Issues als `#2659/AC-11` zitiert,
muss es nicht mehr mit einem eigenen Test belegen. Ein Codex-Review eines Issues mit
mehreren Plänen attestiert jetzt den Plan, den es geprüft hat.

## v2.76.0 — Prüfungen fangen vor dem Review, was eine Regel fangen kann

Pläne, Reviews und Testläufe eines Projekts werden auf das geprüft, was eine Regel oder ein Test selbst entscheiden kann: Die Kriterien eines Plans werden schon beim Schreiben geprüft, Warnungen, denen niemand folgen musste, wurden Pflichten mit einem klaren Ausweg, und die Review-Liste zeigt nur, was die Änderung berührt. Ein neuer Bericht zeigt, ob das wirklich Review-Runden und Kosten je Arbeit spart, mit den Fehlern, die trotzdem durchrutschen, als Wächter. Ein Reviewer aus einer anderen Modellfamilie bekommt jetzt Lesezugriff auf den Code, nicht nur auf die Änderung: Damit hielten neun von zehn seiner Befunde statt einem von sechs.

## v2.75.0 — Ein Template-Update wird einmal geprüft, auch wenn dazwischen anderes gemergt wird

Ein Projekt, das die Vorlage aktualisiert, quittiert und prüft das Update
einmal; andere Arbeit, die in der Zwischenzeit gemergt wird, zwingt es nicht
mehr zum Neuanfang. Ein in einem Plan zitiertes Beispiel kann die
Review-Einträge nicht mehr täuschen, die Zeilen, die einen Angriff auf eine
Änderung zusammenfassen, und der Beweis, dass ein Fix einen Test grün gemacht
hat, schreiben Werkzeuge aus dem, was wirklich lief, und ein neuer Bericht
zeigt, wie viel der Arbeit auf welchem Modell läuft.

## v2.74.2 — Eine Suite, die nach einem Fehler weiterläuft, zählt wieder

Ein Projekt, dessen Testsuite auch nach einem Fehler alle Stufen weiterfährt,
bekommt wieder sein Testzertifikat. Seit 2.74.0 hielt diese Betriebsart den
Merge auf, obwohl sie keinen Fehler verdeckt.

## v2.74.1 — Ein Review mit dem Familiennamen zählt wieder

Ein Projekt, das ab einer bestimmten Stufe nur die eigene Modellfamilie
freigeben lässt, nimmt jetzt auch Reviews an, die nur den Familiennamen
tragen. So schreibt es der Review-Befehl vor. Bisher fielen solche Reviews
stillschweigend heraus und hielten den Merge auf.

## v2.74.0 — Ein Projekt passt die Vorlage über Antworten an statt über eigene Dateien

Ein Projekt kann jetzt bei der Einrichtung wählen, ob seine Pläne, Journale und
Notizen Englisch oder in der Gesprächssprache geschrieben werden. Weitere
Wünsche, die ein Projekt bisher nur mit eigenen Fassungen von Vorlagedateien
umsetzen konnte, sind jetzt Einstellungen: dass ab einer Risikostufe ein Prüfer
der eigenen Modellfamilie zustimmen muss, dass jeder Plan sein Design-Regelwerk
nennt, und welche Messungen zu welchem Datum fällig sind. Bei der Übergabe an
Hilfsmodelle ist klarer geregelt, was mitgeht und was zurückkommt. Mehrere
Fehler aus dem Betrieb sind behoben. Der CHANGELOG erklärt je Version, warum
sich etwas geändert hat und wozu es führt, auf Deutsch und Englisch.

## v2.73.0 — Ein zweites Modell prüft mit, und Projekte ohne bezahltes CI sind vorgesehen

Ist auf dem Rechner die Codex CLI installiert, kann die Vorlage Arbeit und
Prüfungen jetzt auch an Codex-Modelle geben. Eine solche Prüfung zählt
vollwertig: Sie wird gegen den geprüften Stand abgeglichen und erst dann
festgehalten. Ein Modell einer anderen Familie gilt nur dann als
unabhängiger Prüfer, wenn feststeht, dass es nicht auch den Code geschrieben
hat. Ist Codex einmal nicht erreichbar, nennt die Vorlage den Ausweg und
hält fest, warum er nötig war. Pläne sagen außerdem je Arbeitspaket, ob ein
kleineres Hilfsmodell es übernimmt, und die Vorlage misst, ob sich das
lohnt. Projekte ohne bezahltes GitHub-CI wählen jetzt `manual`: Die
Prüfschritte bleiben als Knopf zum Selbststarten, und verlässlich prüft der
Push.
Eigene Regeln eines Projekts zu den Prozess-Dokumenten stehen jetzt in
eigenen Ergänzungsdateien statt in den Dokumenten der Vorlage. Ändert eine
neue Version eine Stelle, auf die so eine Ergänzung aufbaut, meldet die
Prüfung das, bis jemand nachgesehen hat, ob beides noch zusammenpasst.

## v2.72.0 — Was ein Projekt gelernt hat, kommt zurück in die Vorlage

Kenni, das erste Projekt auf dieser Vorlage, hatte in den letzten Wochen
einiges selbst verbessert. Vieles davon steckt jetzt in der Vorlage, damit
das Projekt nicht davonläuft und andere Projekte es auch haben. Dazu gehört
eine Bestätigung, dass Tests gelaufen sind, die bei Projekten mit
Testgruppen genau sagt, welche liefen; dazu Zeitmessungen je Testgruppe, Pläne, die jeder
Aufgabe die genaue Fundstelle mitgeben, sodass ein kleines Modell weniger
sucht (gemessen: rund ein Drittel der Schritte), und Lehren aus dem Betrieb.
Nach dem Update laufen die Tests vor dem ersten Push einmal neu. Zwei
größere Teile warten noch auf eine Entscheidung des Owners.

## v2.71.0 — Eine Prüfung zählt nur mit Beleg

Eine Prüfung gilt jetzt erst als bestanden, wenn ihre Belege vorliegen. Zu
jeder Anforderung muss ein Test genannt sein, der fehlschlagen würde, wenn
das Verhalten kaputtgeht. Änderungen an den Prüfwerkzeugen selbst müssen
vorher gezielt angegriffen worden sein. Wo ein zweites KI-Modell als
Gegenleser vorgesehen ist, muss es gelaufen sein. Einen Plan prüft kein
kleineres Modell als das, das ihn geschrieben hat. Wer bewusst
darauf verzichtet, schreibt einen Satz mit Grund dazu; so bleibt sichtbar
und zählbar, wo abgekürzt wurde. Anlass war eine Nacht, in der sechs
Änderungen glatt durchgingen und eine Nachprüfung sechs schwere Fehler fand.

## v2.70.0 — Wissen, das schon da ist, wird gefunden

Viele Prüfrunden scheitern, weil ein Agent etwas Bestehendes nicht kannte:
eine Einstellung, einen Hintergrunddienst, eine Stelle, die dieselben Daten
liest. Projekte können solche Dinge jetzt automatisch aus ihrem Code
auflisten lassen, und jeder Plan bekommt die Einträge, die ihn betreffen,
gleich mitgeliefert. Wer etwas ändert, das andere lesen, muss nachweisen,
dass er alle Leser gesucht hat. Und es gibt ein Protokoll wie dieses hier
auch für Projekte: Jede Änderung, die ein Nutzer bemerkt, bekommt ein paar
verständliche Sätze, gesammelt in einer Datei „Was ist neu“.

## v2.69.0 — Veraltete Pläne fallen auf

Bevor ein Agent mit der Umsetzung beginnt, prüft der Prozess jetzt, wie alt
der Plan ist: Wie weit ist der Code seitdem gelaufen, und wie viele dieser
Änderungen betreffen genau die Dateien, die der Plan nennt? Anlass war ein
Plan, der über 1000 Änderungen alt war. Vorerst wird nur gemessen; später
kann der Prozess warnen oder anhalten. Außerdem werden Umstellungen vorher in
einer frischen Umgebung durchgespielt, Releases unterscheiden reine Updates
von Umstellungen mit Projektschritten, und ein Arbeiter, der lange stumm
bleibt, weckt den Koordinator.

## v2.68.0 — Jede Prüfung wird gemessen

Jede automatische Prüfung schreibt jetzt auf, was sie kostet und was sie
findet. So lässt sich belegen, welche Prüfungen sich lohnen. Eine Prüfung
kann zur Probe nur beobachten, statt zu blockieren — aber nur mit Zustimmung
des Owners und nie bei den Kernprüfungen. Ein Wächter macht eine Lockerung
selbständig rückgängig, sobald sie Schaden anrichtet. Dazu kommen eine
wöchentliche und eine monatliche Auswertung.

## v2.67.0 — Der Prozess kann sich selbst verbessern

Wiederkehrende Engpässe werden zu begrenzten Versuchen: eine Annahme, vorher
festgelegte Erfolgskriterien, ein Probelauf mit Ablaufdatum und eine
Entscheidung, die nicht trifft, wer die Änderung gebaut hat. Gleichzeitig
misst der Prozess jede Arbeit vom Start bis zur Auslieferung: wie lange daran
gearbeitet und wie lange gewartet wurde und was sie gekostet hat.

## v2.66.0 — Weniger Verwechslungen bei Plänen

Koordinator und Merge-Zug erkennen jetzt nach derselben Regel, welche Pläne
zu einer Arbeit gehören. Vorher konnte eine Arbeit an einer fremden Prüfung
hängenbleiben oder eine nötige Prüfung übersehen. Fällt eine Planprüfung
durch oder ist sie unklar, beginnt die Umsetzung nicht.

## v2.65.0 — Ein kaputter Rechner wird erkannt

Vor jedem Testlauf prüft der Prozess, ob der Rechner bereit ist. Ein
defekter Rechner meldet sich dann als solcher, statt als scheinbar
fehlgeschlagene Tests, die niemand verursacht hat.

## v2.64.0 — Ein einheitlicher Testablauf

Welche Tests eine Änderung braucht, folgt aus einer Zuordnung im Projekt
statt aus Handarbeit. Schwere Testläufe kommen sich nicht mehr in die Quere,
und ein Stand, der schon geprüft wurde, wird nicht noch einmal getestet. Das
spart Wartezeit bei jedem Push und jedem Merge.

## v2.63.0 — Weniger unnötige Prüfrunden

Der Prozess erkennt selbst, wann ein Plan geprüft werden muss, statt
versehentlich eine Codeprüfung ohne Code zu starten. Ein Einwand eines
zweiten Modells hält die Arbeit nur noch auf, wenn er ernst genug ist.

## v2.62.0 — Vier Lücken aus dem Alltag geschlossen

Vier Fehler in den automatischen Prüfungen, die im täglichen Betrieb eines
Projekts aufgefallen waren, sind behoben. Unter anderem blieben gültige
Prüfungen nicht mehr wegen einer alten Zeile hängen, und Sicherheitsscanner
schlagen beim Abschluss einer Arbeit nicht mehr an.

## v2.61.0 — Die Einstufung wird nachgerechnet

Die Prüfung fragt zuerst, ob eine Änderung wirklich so harmlos ist, wie
angegeben. Wird ein Wert geändert, etwa eine Version oder ein Pfad, muss
jede Stelle, die ihn verwendet, nachweislich gefunden werden. Die
Update-Hilfe startet bei `--help` nicht mehr versehentlich ein Update.

## v2.60.0 — Einfache Aufgaben auf dem kleinen Modell

Genau beschriebene Aufgaben ohne eigene Entscheidung erledigt jetzt ein
kleines, günstiges Modell. Aufgaben, die ein Urteil brauchen, bleiben beim
großen Modell. Das senkt die Kosten, ohne die Qualität der Entscheidungen
anzutasten.
