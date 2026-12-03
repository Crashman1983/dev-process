# REFUTE v2.120 S, Code-Review Runde 3 (HEAD `f770ab84`)

Zwei Angriffe gelingen. Beide habe ich in Wegwerf-Repos gegen den echten Code nachgestellt, der Worktree ist unverändert. Beide zeigen, dass der Fix zu Refute 1 aus Runde 2 zu eng ist. Die zugehörige Zusage steht in `testing.md:190-191`: „a changed helper … makes its stack full“.

## Angriff 1: Ein `conftest.py`, das die Map erreicht, aber kein `tests`-Glob trifft, gilt als normale Quelle (mittel)

**Szenario**
- Die Tests liegen neben dem Code, und der Glob ist der empfohlene enge: `paths: ["app/"]`, `tests: ["app/**/test_*.py"]`.
- Die Map ist für jede Quelldatei richtig: `app/{m}/{sub}/**` → `app/{m}/{sub}/tests` und `app/{m}/*.py` → `app/{m}/tests`.
- `app/pay/api/tests/test_q.py` nutzt eine Fixture aus `app/pay/conftest.py`. `full_paths` nennt `conftest.py` nicht.
- Das Nightly ist grün. Der Zug ändert nur den Wert der Fixture in `app/pay/conftest.py`.

**Gemessen**

| Lauf | Ergebnis |
|---|---|
| Auswahl | `{'app': ['app/pay/tests'], 'web': []}` |
| `exec --stack app … pytest {paths}` mit dieser Auswahl | Exit 0, „1 passed“ |
| derselbe Baum ohne Auswahl (`pytest app`) | Exit 1, `app/pay/api/tests/test_q.py` ist rot |

Der Zug könnte diesen Baum also mit `select=` zertifizieren, und der Push fände das Zertifikat.

**Warum der Code es nicht stoppt**
- `test_select.py:899-900`: `_helper(p)` wird nur innerhalb von `if _owners([s], p) and _is_test(s, p)` gefragt. `test_*.py` trifft `conftest.py` nicht, also greift die Regel gerade beim engen Glob nicht.
- `plan()` ordnet die Datei dann über die Map zu. Sie ist nicht `unmapped`, und der Stack wird nicht `"full"`.
- Das ist mehr als R1 (schlechte Map): Eine Fixture wirkt auf den ganzen Ordnerbaum darunter. Eine Map von Quelle zu Test bildet das nicht ab.

**Minimaler Fix**
- In der Schleife vor `:899` macht jedes nicht stille `conftest.py`, das dem Stack gehört, ihn `"full"`, unabhängig von `_is_test`.
- `__init__.py` bleibt an `_is_test` gebunden. Sonst liefe jede Änderung an einem Quellpaket-`__init__` voll.
- Test: Das Szenario oben muss `app: "full"` ergeben.

## Angriff 2: Andere Hilfsdateien unter `*test*.py` gelten weiter als eigenes Testziel (niedrig bis mittel)

**Szenario**
- `tests: ["tests/app/**/*test*.py"]`, also genau der Glob, den Runde 2 als realistisch bestätigt hat.
- `tests/app/testutils.py` enthält eine Konstante, die `tests/app/core/test_core2.py` importiert.
- Der Zug ändert `testutils.py` und `app/pay/x.py`.

**Gemessen**

| Lauf | Ergebnis |
|---|---|
| Auswahl | `{'app': ['tests/app/pay', 'tests/app/testutils.py'], 'web': []}` |
| `exec` mit dieser Auswahl | Exit 0, „1 passed“ |
| derselbe Baum ohne Auswahl (`pytest tests/app`) | Exit 1, `test_core2.py` ist rot |

**Warum der Code es nicht stoppt**
- `test_select.py:819`: `HELPER_NAMES` kennt nur zwei Dateinamen.
- `test_select.py:826-835`: `_test_file_pattern` akzeptiert `*test*`, weil ein wörtlicher Rest bleibt. pytest sammelt `testutils.py` in einem Ordnerlauf aber nicht ein.
- Als ausdrücklich genanntes Ziel liefert die Datei null Tests. Neben einem anderen Ziel bleibt der Lauf grün, deshalb greift R5 (Exit 5) nicht.

**Einwand:** Das Projekt erklärt die Datei mit seinem Glob selbst zum Test. Der Plan verlangt aber „only a file the runner itself collects“, und `*test*` belegt das nicht.

**Minimaler Fix**
- `_test_file_pattern` lehnt einen Stamm ab, der an beiden Enden einen Platzhalter hat (`*test*`). Dann läuft der Stack voll. `test_*`, `*_test` und `*.test` bleiben gültig.
- Folge: Ein Stack, der nur diesen Glob hat, spart im Zug nichts. Das gehört als ein Satz in `testing.md`.

## Nicht gezählt: Regression durch den Fix zu Refute 2 (kein falsches Grün)

`_overtaken_by` (`test_select.py:1193`) vergleicht mit allen Namen aus `integration_refs`, auch mit `origin/main` als Altname, obwohl der Default-Branch `develop` ist.

- **Wann:** Die Spitze von `develop` liegt als echter Vorfahre in `origin/main`, etwa nach einem Release-Merge mit `--no-ff`, bis `develop` weiterläuft.
- **Gemessen:** `nightly` auf `develop` endet mit Exit 2, ohne `--ref` und mit `--ref origin/develop`. Der Rat „fetch and fast-forward first“ ist dort falsch.
- **Wirkung:** Der grüne Eintrag altert aus, und die Züge laufen voll. Das ist sichtbar und sicher, kostet aber die Ersparnis.
- **Fix:** Nur Remote-Refs mit demselben Branchnamen vergleichen.

## Geprüft, hält

- **Bestehende Tests:** Alle 147 Tests aus `test_train_select.py` sind grün. Sie liefen in einer Kopie außerhalb des Repos, weil hier `copier` für `tests/conftest.py` fehlt.
- **Zweites Remote, das hinterherhängt:** Die echte Spitze wird angenommen, die veraltete abgelehnt (durch den vorhandenen Test belegt).
- **Auseinandergelaufene Refs (nur gelesen):** Ein Grün auf einem solchen Commit scheitert an der Vorfahrenprüfung in `_record_health`. Der Zug läuft dann voll.
- **Ordner nur mit `conftest.py` oder `__init__.py`:** Als Map-Ziel verliert er gegen den breiteren Ersatz (durch den vorhandenen Test belegt). Selector-Antworten kommen nur zu bereits zugeordneten Pfaden hinzu und verengen nichts (nur gelesen).
- **Neon 1:** Falsch getypte `baseline`- und `ended`-Werte ergeben „kein Eintrag“, und ein enger Zug-Lauf löscht damit kein Rot (durch die vorhandenen Tests belegt).
- **Neon 2:** „not recorded“ erscheint nur, wenn der Schreibvorgang übersprungen wurde. Rot wird weiter immer geschrieben (Meldung durch den vorhandenen Test belegt, Rest gelesen).

REFUTE: broken (2 attacks)
