# Audit der Agent-Anweisungen je Phase — 2026-12-01

Auftrag des Owners (2026-12-01): alle Agent-Anweisungen, auch die der Phasen,
auf Vollständigkeit, Generik und Angemessenheit prüfen. Durchgeführt als
read-only Audit in frischer Sitzung gegen `main` @ 2493b14f (previous release).
Zeilennummern beziehen sich auf diesen Stand unter `template/`.

## Befunde (nach Gewicht)

1. **Drei Regeln, wer eine Worker-Frage entscheidet.** `tower.md:197-201` und der Worker-Prompt (`dispatch.py:1630-1633`): der Steward, außer Produktprinzip/destruktiv. `plan.md:14` „for owner decisions“, `execute.md:9` „Blockers & owner questions“, `steward.md:22` „relay complete to the owner“. Fix: eine Definition in `tower.md`, alle anderen verweisen; „(mandatory rule 4)“ im Prompt ist das falsche Zitat. → v2.115.0 (#475).
2. **Dispatchte Brainstorm-Sitzung erreicht den Owner nicht** (`dispatch.py:1654` vs. `:1630`; headless Runner; kein Report-Zustand „wartet auf Freigabe“; Steward-Kommando nennt `--phase brainstorm`/`--owner-approved` nicht).
3. **Wann `pushed` gemeldet wird** — erster Push (`dispatch.py:1683`, `tower.md:221`) vs. nach Enddiff und grünen Gates (`execute.md:11-14`, Antigravity-Execute, `report.md:18-19`).
4. **Übergabe Review → Fix:** Review-Kommando meldet `blocked` bei Block nicht ausdrücklich; Steward-Loop kennt „Review-Block → Fix-Sitzung starten“ und die Rundengrenze nicht; die Fix-Sitzung erfährt nicht, wo die Befunde liegen (#480); `blocked` unterscheidet Frage und Review-Block nicht.
5. **Verständliche Sprache gegenüber dem Owner** fehlt fast überall (Brainstorm ohne Spec Kit, Onboarding in `start-here.md:134-152`, Ereignismeldungen des Stewards, Löschen, Template-Updates, Optimierung, Rundengrenze in `workflow.md:55`). Vorschlag: ein Satz in der Sprachzeile des Kernels, andere Stellen verweisen.
6. **Codex-Worker bekommt keine Anweisungen:** `PHASE_FILES` (`dispatch.py:513`) kennt nur claude/copilot; mit `harness: claude` gibt es weder AGENTS.md noch Skills. Der Codex-Review-Prompt (`_dispatch_codex.py:517-535`) nennt weder `review-checklist.md` noch die Blockschwelle.
7. **Antigravity-Skills haben Leitplanken verloren** (commit: kein direkter Commit auf main; brainstorm: Runden, Spike, Owner-Brief; debug: Zähler, dritter Fix; quick; steward: Issues, Weckmechanismus; execute: kein `pushed` mit offenem Widerspruch).
8. **Copilot-Prompts weit hinten** (kein finish/report/steward; plan ohne `## Decisions`/`DECISION NEEDED`; review-Bundle nach `/tmp`; brainstorm-Reihenfolge anders).
9. **AGENTS.md und workflow.md veraltet für Nicht-Claude** (Befehlsliste ohne finish/report/steward; `workflow.md` ohne Finish-Phase; Abschnitt „Parallel agents“ nur mit `modules.github_issues`; Grammatik `AGENTS.md:68`).
10. **Brainstorm bei Tier 2 Pflicht?** Kernel/AGENTS, `workflow.md:7/27`, `start-here.md:192`, Spec Kit und Steward-Kommando widersprechen sich. Fix: ein Satz in `risk-tiers.md`.
11. **`/plan` nennt die Eingaben der Vorphase nicht** (Issue-Kommentare, Steward-Brief, `--ref`, `specs/`).
12. **„Next: `/review`“** in execute lädt den Umsetzer zum Selbst-Review ein → „in einer frischen Sitzung“.
13. **`/finish` und Merge-Train** widersprechen sich (Archiv, `review-pass` als Ticket); Intro doppelt.
14. **Fünf Zähler für Versuche** mit verschiedenen Einheiten → eine Tabelle in `workflow.md`.
15. **Pflichtregel 4 ~350 Wörter**, Mechanik siebenfach wiederholt → kürzen (entfernt Text, freeze-konform).
16. **Template-Historie leckt in Projekte:** Issue-Nummern (#377, #323 …) lesen sich wie Projekt-Issues; „downstream“-Anekdoten; iOS-Simulator-Details in Kern-Docs.
17. **Frische Subagents als universell vorausgesetzt** — Fallback „dispatchte frische Sitzung“ fehlt.
18. **Befugnislücke Permission-Prompts:** Steward genehmigt „in session“ ohne Kriterium; destruktive Befehle gehören dem Owner.
19. **Steward-Kommando zu dicht** (48 Zeilen; Loop und Routinen gemischt; undefinierte Begriffe `steward_may`, „chronic-red“, „offender“).
20. **Maintainer-Material in Worker-Kommandos** (`prime.md:15-16`, `finish.md:35-63`).
21. **`start-here.md:28-32` „There is no module switch“** widerspricht `copier.yml`.
22. **Kleinigkeiten beim Melden:** `failed` fehlt in `/report`; `python3` vs. `uv run`; „who“ in `DECISION NEEDED`.
23. **Steward-Abschnitte je Harness verschieden** (Copilot ohne sentinel, `--wait`, `plan_drift`).
24. **Nicht prüfbare Regeln** („doppelte Kosten“, „fünf, sechs Reports“, „vor dem nächsten Tool-Aufruf“).

## Vorgeschlagene Pakete

- **P1 (v2.115.0, #475):** Befund 1 — eine Entscheidungsregel, Worker-Prompt und plan/execute verweisen.
- **P2 Verständliche Sprache:** Befund 5 (+ 18) — ein Satz im Kernel, Verweise.
- **P3 Verträge dispatchter Sitzungen:** Befunde 2, 3, 4, 6, 11, 12 (mit #480, #476).
- **P4 Eine Quelle je Kommando für alle Harnesses:** Befunde 7, 8, 9, 23 + Paritätstest.
- **P5 Entschlacken:** Befunde 10, 13, 14, 15, 16, 19, 20, 21, 22, 24 (entfernt Text; freeze-konform).
- Befund 17 mit P4.
