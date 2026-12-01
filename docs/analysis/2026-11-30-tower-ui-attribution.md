# Plan — tower_ui: Zeilen nur mit eigenem Plan, Worker getrennt von Worktrees

- **Issue:** #472 (Herkunft: Kenni #3166, Defekte 2 und 3; Defekt 1 ist mit v2.114.1 behoben, Defekte 4 und 5 → #473)
- **Tier:** 2 — ein opt-in-Modul, nur Lesesicht, kein Gate-Code, keine Format- oder Vertragsänderung
- **Zielversion:** v2.114.3 (`migration: false`)

## Anlass

Ein Projekt hatte etwa 10 Worktrees und über 50 aktive Pläne in `.process-work/plans/`. Dort zeigte `tower_ui.py` in jeder Zeile ohne Session dasselbe Issue mit demselben Fortschritt: `#1502 · T3 · 3/40`, also den ältesten Plan.

Die Ursache liegt in `_worktree_plans_and_tasks`:
- Die Funktion liest **alle** aktiven Pläne eines Worktrees. Das sind in jedem Checkout dieselben Dateien.
- Sie sammelt Tasks über alle Pläne bis `MAX_TASKS_PER_ITEM`.
- `build_ui_state` nimmt danach `wt_plans[0]` für Issue und Tier.
- `plan_paths` listet alle Pläne.

Dazu kommt die Überschrift „Active (N)“. Sie steht über allen Worktrees, auch über detached Service-Checkouts sowie leerlaufenden und verwaisten Worktrees.

## Decisions

- **DECISION (2026-11-30): Einen Worktree ordnet dieselbe Regel einem Plan zu wie `process_context._scope` (Plan-Review-Auflage 1). Es entsteht keine zweite Regel.**
  - **Scope-Issue:** Entspricht das Branch-Leaf einem Spec-Verzeichnis, ist die Scope-Issue dessen `spec_dir_issue`. Andernfalls ist sie `check_review.branch_issue(branch)`. Spec-Leaf vor führender Zahl, sonst wird `003-chat` zu Issue 3.
  - **Spec-Pläne:** Zum Branch gehört das Spec-Verzeichnis mit seinem Leaf. Dazu kommt jedes Spec-Verzeichnis, dessen `spec_dir_issue` gleich der Scope-Issue ist.
  - **Aktive Pläne:** Ein Plan zählt, wenn die Scope-Issue unter seinen `declared_issue_numbers` steht. `tower.plans()` liefert nur die erste Nummer, deshalb liest `tower_ui.py` den Text dafür selbst. `tower.py` bleibt unverändert.
  - **Design-Pläne:** `design-*` zählen nicht, wie in `process_context`.
  - **Sonst:** kein Plan.
  - **Wiederverwendung:** `_scope` wird importiert, wenn es sich sauber aufrufen lässt. Andernfalls werden seine Bausteine (`branch_issue`, `spec_dir_issue`, `declared_issue_numbers`) in derselben Reihenfolge aufgerufen.
- **DECISION (2026-11-30): Detached Worktrees bekommen keinen Plan.**
- **DECISION (2026-11-30): Die Ausblendung des Integrations-Branches bleibt im Wortlaut gleich.** Die Bedingung `sess is None and not wt_plans and Report done/idle` arbeitet jetzt aber mit der verengten Planmenge.
  - `main` ohne Session und ohne eigenen Plan verschwindet damit aus der Liste. Das ist gewollt: Er hätte nur fremde Pläne getragen.
  - Ein Test pinnt das.
- **DECISION (2026-11-30): Eine Zeile gilt als Worker, wenn mindestens eins davon zutrifft:**
  - Es gibt eine Session (lebend oder remote).
  - Es gibt einen Dispatch-Record.
  - Der Status ist einer von `prompt`, `failed`, `blocked`, `review-pass`, `running` oder `stale` (Auflage 5: ein stiller Worker ist ein Problemfall, kein Worktree).

  Tote Sessions zählen mit. Ebenso Records abgeschlossener Arbeit, solange `dispatch.py` sie führt: Der Worker existiert für die Steuerung noch, also bleiben `say` und `stop` an dieser Stelle. Alle anderen Zeilen sind Worktrees. Der State liefert dafür `group: "worker" | "worktree"`. Die Seite zeigt zwei Abschnitte, „Workers (n)“ und „Worktrees (m)“. Die UI-Texte des Templates bleiben englisch.
- **DECISION (2026-11-30): `MAX_TASKS_PER_ITEM` bleibt.** Es begrenzt nur noch die Tasks des eigenen Plans.

## Tasks

- [x] **T1 — Plan-Zuordnung je Worktree** (`template/scripts/process/{% if modules.tower_ui %}tower_ui.py{% endif %}`)
  - `_worktree_plans_and_tasks(wt_path, branch)` filtert `_tower.plans(wt_path)` vor der Task-Extraktion nach der Regel aus der ersten DECISION.
  - Detached oder ohne auflösbaren Branch: `([], [])`.
  - `issue` und `tier` kommen aus dem ersten eigenen Plan. Bleibt die Vorrangfolge Session → Plan → Report, wie sie ist.
  - `plan_paths` enthält nur eigene Pläne.
- [x] **T2 — Gruppierung und Überschriften**
  - `group` in jedem Item (Worktree-Schleife und Sessions ohne Worktree).
  - Das JS rendert zwei Abschnitte mit Zähler. Ein leerer Abschnitt zeigt eine neutrale Leerzeile.
  - Die Texte „Active“ und „No active worktrees or sessions.“ verschwinden.
  - Nur `textContent`, wie bisher kein `innerHTML`.
- [x] **T3 — Tests** (`tests/test_tower_ui.py`). Sie müssen gegen v2.114.2 fehlschlagen.
  - **Fremde Pläne:** ein Worktree auf Branch `feat/9-x` ohne eigenen Plan neben 50 fremden aktiven Plänen (Issues 1…50, mit Tasks). Erwartet: `issue is None`, `tier is None`, `tasks_total == 0`, `plan_paths == []`.
  - **Eigener aktiver Plan:** ein Worktree auf `feat/7-y` mit eigenem Plan `issue: #7` neben fremden Plänen. Erwartet: nur dessen Issue, Tier, Tasks und Pfad.
  - **Spec-Branch:** ein Spec-Branch, dessen Leaf einem `specs/<leaf>/` entspricht. Erwartet: Tasks aus dessen `tasks.md`.
  - **Detached Worktree:** Erwartet: kein Plan.
  - **Integrations-Branch:** ohne Session und mit fremden Plänen nicht in `items`. Mit einem ihm zugeordneten Plan erscheint er weiter.
  - **Red-first (Auflage 6):**
    - Fremde Pläne sortieren vor dem eigenen und liefern zuerst Tasks, damit die Tests „eigener Plan“ und „Spec-Branch“ gegen den alten Code fehlschlagen.
    - Der Test für einen Spec-Branch, dessen Leaf mit Ziffern beginnt (`003-chat`, Spec-Issue 42, aktiver Plan #42), pinnt die Reihenfolge aus Auflage 1.
    - Die Prüfung auf „Active“ zielt auf `items-heading` bzw. das JS-Literal, nicht auf das ganze HTML.
    - Der bestehende Aufruf `_worktree_plans_and_tasks(wt)` (`tests/test_tower_ui.py`, etwa Zeile 456) bekommt die neue Signatur.
    - `test_tower_ui_state_speckit_tasks_no_paths_and_log_bounds` läuft unverändert mit.
  - **Gruppierung:** eine Session ergibt `group == "worker"`, ein leerlaufender Worktree `group == "worktree"`. Im ausgelieferten HTML kommt `"Active"` nicht mehr vor, und das JS besteht weiter `node --check`.
- [x] **T4 — Release** — superseded: ships with v2.117 (plan `2026-12-01-v2.117-tower.md`, T0)
  - CHANGELOG, CHANGELOG-DE und NEWS(-DE) bekommen den Eintrag v2.114.3.
  - Die Versionsstellen folgen dem Muster von v2.114.1.

## Unabhängige Durchsetzung

- Die Tests aus T3 laufen in `tests/test_tower_ui.py` in der Repo-Suite.
- Plan-Review und Code-Review laufen in frischen Sitzungen.
- Die Release-Freigabe gibt der Owner.
- Zusätzlich gibt es einen Browser-Nachweis gegen einen echten Projekt-State: Die Seite rendert, keine Zeile trägt ein fremdes Issue, und es gibt zwei Abschnitte.

## Rückbau

Den Commit zurücknehmen. Es entsteht kein persistenter Zustand und es ändert sich kein Format. `group` ist ein zusätzliches Feld in `/api/state`.
