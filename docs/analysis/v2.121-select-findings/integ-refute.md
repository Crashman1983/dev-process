## Refute: Integration v2.120 (`main..HEAD`, Stand `28326212`)

Ich habe einen Angriff gefunden und reproduziert. Er liegt in Teil S, und der Zug stützt sich darauf.

### Angriff 1: Eine geänderte Testdatei, die andere Tests importieren, wählt nur sich selbst (falsches Grün)

**Szenario** (gewöhnliches pytest-Layout, `tests: ["tests/**/test_*.py"]`, `train_select` aktiv, frischer grüner Nightly):
- `tests/app/test_helpers.py` enthält `total()` und einen eigenen Test. `tests/app/orders/test_orders.py` importiert `total` daraus.
- Ein Passagier ändert in `test_helpers.py` nur den Rückgabewert von `total()` von 3 auf 4.
- Das Muster `test_*.py` trifft die Datei. Sie gilt damit als eingesammelter Test und nicht als Helper.

**Ergebnis im Wegwerf-Repo** mit dem echten `nightly`, `train_selection` und `exec`:
```
selection: app: 1 (targets per stack)
{'app': ['tests/app/test_helpers.py']}
SELECTED rc 0      (1 passed)
FULL rc 2          (FAILED tests/app/orders/test_orders.py::test_o - assert 4 == 3)
```

Danach greifen die Teile so ineinander (ab hier gelesen, nicht als ganzer Zug ausgeführt):
1. `_certify_merge` schreibt für das Grün ein `select=`-Zertifikat.
2. Der Hook bildet dieselbe Auswahl und findet das Zertifikat über `_selection_hit`.
3. Der Push geht durch, ohne dass `test_orders.py` lief.

**Stellen:**
- `template/scripts/process/test_select.py:918-923`: `_train_plan` macht den Stack nur bei `conftest.py`, `__init__.py`, gelöschten Testpfaden oder Dateien ohne Testdatei-Muster voll.
- `template/scripts/process/test_select.py:240-245`: `plan()` nimmt die Testdatei als eigenes Ziel und überspringt mit `continue` die Map.

**Abgrenzung zu R1** („Auswahl ist nur so gut wie die Map des Projekts“):
- Die Regel „Testdatei wählt sich selbst“ steht fest im Template.
- Mein Repro enthielt den Map-Eintrag `tests/app/test_helpers.py → tests/app`. Er wurde ignoriert.
- Nur ein Pin, `full_paths` oder ein `select`-Kommando könnte die Lücke schließen. `testing.md` nennt diesen Fall nicht, sondern nur Fixtures und vom Selector importierte Helper.
- Es ist dieselbe Fehlerklasse wie `testutils.py` und `conftest.py` in den Runden 2 bis 5, hier mit einem Namen, den das Wortgrenzen-Muster durchlässt.

**Minimaler Fix** in `_train_plan`, nach der `conftest`-Regel:
- Für jede geänderte, noch vorhandene Testdatei den Modulnamen in den anderen getrackten Dateien suchen: `git grep -lwF <Dateiname ohne letzte Endung>`.
- Bei einem Treffer außerhalb der Datei selbst oder bei einem git-Fehler (Exit-Code über 1) alle Stacks auf `full` setzen. Ein anderer Stack kann die Datei ebenfalls importieren.
- Ein Treffer in einem Kommentar verbreitert die Auswahl nur. Im Repro findet die Suche genau `test_orders.py`.
- Dazu ein Test mit dem Szenario oben und ein Satz in `testing.md`.

**Folge für das Release:** Laut Owner-Entscheidung verlässt S v2.120, wenn die Integrationsprüfung einen weiteren Weg findet, auf dem die Auswahl einen im Volllauf roten Test verpasst. Nach dem Wortlaut trifft das hier zu. Ob der Fall stattdessen unter R1 fällt, muss der Owner entscheiden. L und Z sind von diesem Befund nicht betroffen.

### Geprüft, ohne Angriff (durch Lesen)

| Bereich | Ergebnis |
|---|---|
| `PROCESS_TEST_SELECT` | Zug, `clean_env`, `_run_work` und `nightly` entfernen eine geerbte Variable. L-1 sperrt das Schreiben von Zertifikaten. Der Wert ist an den Baum gebunden, bei Abweichung läuft `exec` voll. |
| Remote Lane ohne die Variable in `env` | Die Stage läuft voll, also breiter und nie enger. |
| Auswahl- und Volllauf-Evidenz | Ein `select=`-Zertifikat erfüllt keine volle Suche, auch nicht in `finish.py` oder beim Branch-Push. |
| Full-Run-Record | Nur ein zertifizierter Volllauf ohne Auswahl schreibt Grün. Geheilte Läufe, `--retry` und Zertifikatstreffer schreiben nichts. |
| R11 in `pre_push` | Ein `merge-select`-Treffer schreibt weder `sha`- noch `tree`- oder `reach`-Stempel. |
| Basisurteil, Bisect, Abbruchregel | Das Urteil einer Auswahl-Runde gilt nur für diese Runde. Die frische Basis der Abbruchregel läuft voll. |
| Delta-Push und Zug | Fehlende Host-Objekte führen zu 75 und „nicht gemessen“, nie zu Grün. |
| `copier update` | Ohne `train_select` bleibt die geparste Konfiguration gleich. Fehlt die Konfigurationsdatei im Baum, wird weiter zertifiziert. |
| Merge der drei Pläne | In den Produktdateien habe ich keinen Merge-Schaden gefunden. |

**Nicht geprüft:** Die Testsuite des Repos lief hier nicht, weil `copier` in dieser Umgebung fehlt. Im Worktree liegen uncommittete Änderungen an CHANGELOG, NEWS und `tests/test_pre_push_reuse.py`. Sie stammen nicht von mir und sind nicht Teil dieser Prüfung.

REFUTE: broken (1 attacks)
