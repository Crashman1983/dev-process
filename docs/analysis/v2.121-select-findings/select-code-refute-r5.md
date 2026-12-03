## Angriff 1: Eine geänderte `conftest.py` überspringt einen Stack, dessen Tests kein `tests`-Glob trifft (false green, reproduziert)

**Szenario**
- Stack `app` besitzt `app/` und `tests/`, mit `exclude: ["tests/api/"]` und `tests: ["tests/app/**/test_*.py"]`.
- Stack `api` besitzt `api/` und `tests/api/`. Er hat einen `runner` und ein `full`-Kommando, aber keinen `tests`-Key.
- Diese Konfiguration ist gültig: `tests` ist optional und wird zu `[]` (`testing_config.py`, `_stack`). Ein solcher Stack läuft bei eigenen Änderungen immer voll.
- `tests/api/test_api.py` nutzt die Fixture `rate` aus `tests/conftest.py`.
- Ablauf: Der Nightly ist grün. Danach ändert ein Branch nur `tests/conftest.py`, und zwar `rate` von 1 auf 2.

**Ergebnis mit echtem pytest und `exec`-Stages**

| Lauf | Ergebnis |
|---|---|
| Auswahl | `{'app': 'full', 'api': []}` |
| Volle Suite auf dem kombinierten Baum | rc 1, `test_api` ist rot |
| Dieselbe Suite mit der Auswahl | rc 0, `api: no test selected for this tree — skipped` |

Dasselbe passiert mit `"tests": ["tests/api"]` ohne Schrägstrich am Ende, weil dieses Muster keine Datei darunter trifft. Mit `tests/api/**/test_*.py` als Kontrolle läuft korrekt die volle Suite.

**Warum der Code es nicht stoppt**
- `template/scripts/process/test_select.py:916` setzt nur Stacks auf `full`, für die `any(_is_test(s, t) for t in tracked)` gilt. „Hat Tests“ wird also allein aus den `tests`-Globs abgeleitet. Ein leerer oder nicht treffender Glob heißt aber nicht, dass der Stack keine Tests hat.
- Das Sicherheitsnetz `"full" if mine and not picked` am Ende von `_train_plan` greift nicht, weil `api` selbst keine geänderten Pfade hat.
- Es ist dieselbe Lücke wie Angriff 1 aus Runde 4, nur für Stacks ohne treffenden Glob. R17 deckt sie nicht ab: Dort steht, dass jeder Stack mit Tests voll läuft.

**Minimaler Fix**, Zeile 916 ohne Filter:

```python
full.update(s["name"] for s in stacks)
```

An einer Kopie geprüft: Beide Varianten fahren danach die volle Suite, und `tests/test_train_select.py` bleibt grün (169 passed). Als Regressionstest fehlt ein Stack ohne `tests` neben einer fremden `conftest.py`. Der Satz in `testing.md` sollte dann „makes every stack full“ lauten.

## Geprüft, ohne weiteren Angriff

- **Testdatei-Muster:** Beim Durchgehen des Codes fand ich mit Klassen, Klammern, Wildcards an den Enden und Endungen keine realistische Umgehung der neuen Regel. Dass `test_*.py` auch `test_utils.py` trifft, galt schon vor Runde 4 und fällt unter R1. Ich zähle es nicht.
- **Rücknahme in `_overtaken_by`:** Alle Aufrufer sind angepasst, und `_branch_name` hat keine Reste hinterlassen. Einen neuen Weg zu einem veralteten grünen Nightly fand ich nicht.
- **Testlauf:** `tests/test_train_select.py` ist auf HEAD grün (169 passed). Ich habe mit `--noconftest` getestet, weil `copier` in dieser Umgebung fehlt. Das Repo ist unverändert.

REFUTE: broken (1 attacks)
