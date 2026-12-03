Alle drei Fixes der Runde 3 lassen sich umgehen. Die Auswahl- und Nightly-Ergebnisse unten habe ich mit den Fixtures aus `tests/test_train_select.py` außerhalb des Repos reproduziert. Die beiden Nightly-Angriffe liefen zusätzlich gegen `209d4da6~1`: Beide sind Regressionen.

## Angriff 1 (Fix 1): `conftest.py` wirkt auf Tests eines anderen Stacks, der leer bleibt

**Szenario:** Zwei Stacks teilen sich einen Testbaum.
- `app`: `paths: ["app/", "tests/"]`, `exclude: ["tests/api/"]`
- `api`: `paths: ["api/", "tests/api/"]`

Der Diff ändert nur `tests/conftest.py`. pytest lädt diese Datei auch für `tests/api/test_api.py`.

**Ergebnis:** `{'app': 'full', 'api': [], 'web': []}`. `exec --stack api` überspringt die Stage mit Exit 0. Eine Fixture, die nur die API-Tests bricht, geht grün durch den Train.

**Warum der Code es nicht stoppt:** `test_select.py:902-903` macht nur den Stack voll, dem die Datei gehört. Der eigene Kommentar sagt aber „a fixture reaches every test below it“. `_train_triggers` greift auch nicht, weil `exclude` genau einen Besitzer übrig lässt.

**Minimaler Fix:** Bei geändertem oder gelöschtem `conftest.py` jeden Stack voll machen, der einen getrackten Test unter `dirname(p)` hat, zusätzlich zum Besitzer. Ein `conftest.py` in der Wurzel trifft damit alle Stacks mit Tests.

## Angriff 2 (Fix 2): `test*.py` macht `testutils.py` weiterhin zum Ziel

**Szenario:** `tests: ["tests/app/**/test*.py"]`, also das Standardmuster von unittest und Django. Der Diff ändert `tests/app/testutils.py`, `app/pay/x.py` und `web/src/a/a.ts`.

**Ergebnis:** `{'app': ['tests/app/pay', 'tests/app/testutils.py'], 'web': ['web/tests/a']}`. `tests/app/core/test_core.py` importiert den Helper womöglich, läuft aber nicht. `pytest testutils.py test_a.py` endet mit Exit 0, obwohl `testutils.py` keinen Test enthält. Auch die Vorgabe „der Runner muss bei einem Ziel ohne Treffer fehlschlagen“ fängt das nicht, denn die Datei existiert.

**Warum der Code es nicht stoppt:** `test_select.py:835-838` lehnt nur Wildcards an beiden Enden ab. Der in Runde 3 benannte Helper `testutils.py` passt aber auch auf das einseitig verankerte `test*`.

**Minimaler Fix:** Zwischen Literal und Wildcard eine Wortgrenze verlangen:
- `test_*`, `*_test`, `*.test` und `*-test` bleiben gültig, ebenso `*Test` und `*Spec` über die Großschreibung.
- `test*` und `*test` gelten nicht als Testdatei-Muster, der Stack läuft voll.

**Hinweis, nicht mitgezählt:** Geprüft wird nur der Stamm, nicht die Endung. `web/tests/**/*.test.*` macht deshalb `__snapshots__/b.test.ts.snap` zum Ziel, nicht `b.test.ts` (Auswahl reproduziert). Ob daraus ein falsches Grün wird, hängt davon ab, ob der Runner das Ziel still verwirft. Das habe ich nicht getestet.

## Angriff 3 (Fix 3, Regression): veralteter lokaler Branch mit `/` im Namen

**Szenario:** Der Default-Branch ist `release/1.x`, also `origin/HEAD → origin/release/1.x`. Der lokale `release/1.x` liegt einen Commit zurück. Aufruf dort: `test_select.py nightly --ref release/1.x`.

**Ergebnis:**

| | Exit | Record |
|---|---|---|
| vor Runde 3 | 2 („origin/release/1.x is ahead“) | keiner |
| jetzt | 0 | grün auf dem alten Commit |

`nightly --status` meldet danach „healthy“. Trains wählen also aus, obwohl die neueren Commits nie voll liefen.

**Warum der Code es nicht stoppt:** `_branch_name` (`test_select.py:1198-1200`) schneidet bei jedem `/` ab.
- Aus dem lokalen `release/1.x` wird `1.x`, aus `origin/release/1.x` wird `release/1.x`.
- Der Vergleich in `:1209` überspringt deshalb genau die Remote-Ref, die den Stand überholt hat.

**Minimaler Fix:** Das Präfix nur abschneiden, wenn `refs/remotes/<ref>` auflöst. Sonst ist der ganze Name der Branchname.

## Angriff 4 (Fix 3, Regression): eingefrorener Alt-Branch nach `master → main`

**Szenario:** Der Default wurde auf `main` umgestellt, `origin/master` blieb auf dem alten Stand stehen. Der Cron-Checkout steht noch auf `master` und ruft `nightly --ref origin/master` auf. `git pull --ff-only` meldet dort nur „up to date“.

**Ergebnis:** Vor Runde 3 gab es Exit 2 („origin/main is ahead of origin/master“). Jetzt endet jeder Lauf mit Exit 0 und einem grünen Record auf dem alten Commit. Zwei Läufe nacheinander waren beide grün. `_record_health` mit `origin/main` als Basis findet kein Problem.

Der Record bleibt so jede Nacht frisch, während der volle Lauf den neuen Code nie sieht. Das gilt, solange kein neuerer Head im Record steht. Sonst lehnt `_green_refusal` ab.

**Warum der Code es nicht stoppt:** `test_select.py:1209` ignoriert jede Ref mit anderem Branchnamen, auch den aktuellen Remote-Default. `nightly` akzeptiert `origin/master` trotzdem, weil `INTEGRATION_REFS` den Namen fest enthält.

**Minimaler Fix:** Remote-Refs mit gleichem Branchnamen **und** die konfigurierten Remote-Defaults (`_remote_defaults`) vergleichen. Der Release-Merge-Fall bleibt erlaubt: Ist `develop` der Default, dann ist `origin/main` nur ein Legacy-Name und kein Default.

REFUTE: broken (4 attacks)
