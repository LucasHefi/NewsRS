---
title: "NewsRS — inventura implementace a zbývající práce"
date: 2026-11-18
status: audited
tags: [newsrs, inventory, graphic-refactor]
---
# Inventura implementace NewsRS — 18. 11. 2026

## Závěr a autorita zadání

Všech devět hlavních obrazovek má implementaci podle novějšího grafického směru. Zbývá konkrétní dokončení a ověření stavů, nikoli vytvoření celé aplikace znovu. Rozhodující vizuální zadání je [[Projects/NEWSRS-NewsRS/Plan-graficky-refaktoring-2026-11-14]]; plán dashboardu ze 13. 11. platí pro bezpečnost, přehrávání, RSS a stavové chování, ale jeho seznam nových RSS a proces tvorby na Přehledu jsou překonané. Roadmapa M0–M8 zůstává funkčním/release rámcem, nikoli devíti UI úkoly.

Před inventurou bylo 58 otevřených karet. Každá má nyní aktuální souhrn, zdroj v repozitáři, konkrétní zbytek a návaznost. Přibyly čtyři úkoly pro mezery ve vizuálním plánu: Texty, Generování, Stream a Modely, Statistiky a Nastavení. Celkem 62 karet: **42 In Progress, 15 Review, 5 To Do; 0 nově označených Done**. In Progress znamená doloženou dílčí implementaci; Review znamená, že hlavní implementace existuje a zbývá její kontrola nebo předání. Nejde o tvrzení, že na všech kartách současně probíhá práce.

## Rozsah a meze inventury

Prověřen místní pracovní strom nad `2861879` (main), existující nezakomitované změny, zdroje devíti stránek, jejich hlavní datové cesty, importní graf a definice ovládání, související backendové moduly, testy, balicí skripty a novější dokumentace z 14.–15. 11. Aktuální inventura je statická s cílenými automatickými kontrolami; neproběhl nový úplný vizuální průchod, skutečné generování, poslech, instalace, připojení OBS, veřejný přenos ani test Windows. Vizuální a uživatelské výsledky níže jsou připsané historickým protokolům, nikoli znovu provedené.

- Statický index `docs/plans/2026-11-18-ui-actions.md`: 753 řádků definic ovládání; nejsou to 753 samostatné funkce. Dynamické akce a podmínky oprávnění vyžadují scénáře.
- Importní graf: 135 modulů dosažitelných z main, všech 45 Agent komponent v grafu; import nedokazuje skutečnou dosažitelnost formuláře. `docs/verification/2026-11-18-inventory/ui-import-graph.json`.
- Otisky 989 souborů kódu/testů/konfigurací a licence: `docs/verification/2026-11-18-inventory/source-manifest.sha256`. Toto je důkaz lokálního stromu, nikoli instalovaného balíčku.
- Historická evidence: `docs/plans/2026-11-15-graficky-refaktoring-kontrola.md`, `docs/plans/2026-11-14-graficky-refaktoring-stav.md`, `docs/design/matice-ui-api-mcp.md`. Uživatelské „vše funguje“ po zkoušce Orcou 15. 11. je dílčí potvrzení bez podrobného protokolu; nesmí se dál popisovat jako žádná zkouška čtečkou, ani jako úplný audit.

## Devět kroků grafického plánu

| Krok | Implementace/důkaz | Vlastník zbývající práce | Zbývá |
|---|---|---|---|
| 1. Inventura | Mapa 9 stránek, 135 modulů v importním grafu, 45 agentních komponent a index 753 řádků definic ovládání. | Dashboard: inventura a vizuální cíl Dream Loop | Dynamické/podmíněné operace je třeba ověřit sémanticky; chybějící původní screenshoty nelze rekonstruovat. |
| 2. Vizuální systém | styles.css + studio.css, levá desktopová navigace, oba motivy, responzivní pravidla. | Dashboard: sjednocení všech stránek a nápovědy | Úplný kontrast focus/disabled/error, dlouhý obsah, zoom a kontextové nápovědy. |
| 3. Rámec a přehrávač | usePlaylistPlayback v App, trvalá lišta a fronta; historické scénáře navigace a 2 karet. | Dashboard: trvalý přehrávač a přístupná fronta | Všechny ovladače, náhledy/externí přehrávače, čtečka a poslech. |
| 4. Přehled | Monitorovací skladba/text/původ/fronta/souhrny/stav; tvorba jen malým vstupem. | Dashboard: přehled a dohled nad agenty | Kombinace prázdných, chybějících a zastaralých údajů, prokliky k problémům; nezavádět zpět RSS seznam ani tvorbu. |
| 5. Zprávy a Texty | Seznam/detail, historie, editor, verze, schvalování a zdroje existují. | Dashboard: zprávy jako e-mailový klient + nový úkol Texty | Filtry/hromadné akce, konflikty, odchod během zápisu a zachování práce; úplný fokus/čtečka. |
| 6. Generování a Playlist | Zadání/fronta/knihovna, styly/sady/VST3 a úplné pořadí s revizemi. | Nový úkol Generování + Dashboard: přesouvání skladeb a souběh změn | Běžící storno, nejisté rozhodnutí, duplicitní položka, dlouhé/filtrované pořadí, fyzický dotyk; reálné generování a poslech. |
| 7. Stream a Modely | Provoz/scény/profily; úložiště a příprava modelů s původními potvrzeními. | Nový úkol Stream a Modely | Skutečné oddělené OBS přes aktuální UI, read-back/reconnect a reálná příprava souborů; žádný veřejný stream touto inventurou. |
| 8. Statistiky a Nastavení | Reálné souhrny, hardware/historie, oblasti přístupu/záloh/historie a 7 skupin agentních žádostí. | Nový úkol Statistiky a Nastavení + Dashboard: metriky počítače a historie | Podmíněné agentní panely, restore chyby a reload, 24h provoz/uspání, přístupnost grafů a formulářů. |
| 9. Ověření a předání | Historické dílčí porovnání všech 9 stránek, nově 28 FE souborů + 2 buildy + 76 cílených BE testů. | Dashboard: integrační a přístupnostní testy Linux + NEWSRS-040 | Systematické snímky desktop/390 px a motivy, kritické scénáře, úplná přístupnost a konsolidovaná regrese jedné verze. |

Doplňkové dashboardové karty RSS, metrik a stabilních dat nejsou duplicitou vizuálních úkolů: vlastní technické chování používané více stránkami. Windows zůstává výslovně odložené. Historické důkazy se zachovávají; další test se provede pro konkrétní otevřené kritérium, nikoli automaticky znovu od začátku.

## Přehled současných obrazovek

| Stránka | Vlastníci v kódu | Data a operace |
|---|---|---|
| Rámec/přehrávač | main.tsx, PlaylistPlayback.tsx, studio.css | jeden hook v App, spodní ovládání, zásuvka, navigace, lease |
| Přehled | main.tsx, OverviewStatus.tsx | právě hraná položka, ověřená verze textu přes playlist/entries/.../lyric, playlist/preview, workflow/status, upozornění |
| Zprávy | main.tsx, ArticleSearch.tsx, FeedConflicts.tsx, FeedSelectionRule.tsx | articles, feeds, historie/revize, rozhodnutí, OPML, pravidla; zachovaná připojená stránka |
| Texty | PromptPanel.tsx, LyricsPanel.tsx, LocalTextGeneration.tsx, CreationSets.tsx | lyrics, prompty, zdroje, editace, návrhy, schválení, sady |
| Generování | MusicPanel.tsx, MusicStyles.tsx, Vst3*.tsx | music/jobs, runtime, tracks, storno, historie, rozhodnutí a efekty |
| Playlist | PlaylistPanel.tsx, PlaylistPlayback.tsx | pořadí/revize, schválené tracks, pravidla, preview, audio/M3U; backend již odmítá duplicitu skladby |
| Stream | StreamPanel.tsx, ObsStatus.tsx, StreamDashboard.tsx, StreamMetricsHistory.tsx | OBS/profily/scény/mosty/efekty, čtecí a potvrzované akce; stav není doručení |
| Modely | ModelsPanel.tsx a agentní panely | model_catalog, model_downloads, models_api, runtime, příprava/integrita a podmínky revize |
| Statistiky | StatisticsPanel.tsx, HardwareStatus.tsx, ActivityPanel.tsx | workflow/status, system/history a historie práce; publikum se nevymýšlí |
| Nastavení | SettingsPanel.tsx, settingsReviewGroups.ts | přístup, poskytovatelé/pluginy, zálohy/obnova, relace, historie, skupiny agentních žádostí |

## Přesný zbytek po jednotlivých kartách

### Dashboard: automatická obnova RSS

Stav: **Review** · návaznost: doplněk RSS · zdroj: `frontend/src/main.tsx`.

Nové zdroje z UI, OPML a agentních cest mají desetiminutový výchozí interval; staré ruční nastavení se zachovává.

**Zbývá:** Uzavřít aktuální integrační checklist včetně restartu a nezdvojení obnov; nejde o nový vizuální požadavek.

Karta: [[TaskNotes/Tasks/Dashboard- automatická obnova RSS.md]].

### Dashboard: integrační a přístupnostní testy Linux

Stav: **In Progress** · návaznost: UI-9 · zdroj: `docs/plans/2026-11-15-graficky-refaktoring-kontrola.md`.

Existují dílčí průchody devíti stránek, backendová regrese 2392/27 dle historického protokolu a uživatelské potvrzení Orcy z 15. 11. s omezeným rozsahem.

**Zbývá:** Zaznamenat aktuální desktopové/mobilní snímky, všechny kritické stavy, 200% zoom, kontrast, klávesnici a čtečku; konsolidovat funkční regresi a přijetí.

Karta: [[TaskNotes/Tasks/Dashboard- integrační a přístupnostní testy Linux.md]].

### Dashboard: inventura a vizuální cíl Dream Loop

Stav: **Review** · návaznost: UI-1 · zdroj: `docs/plans/2026-11-14-graficky-refaktoring-inventura.md`.

Aktualizovaná mapa devíti obrazovek, zdrojů dat, statických akcí, komponent a vazeb na úkoly je v inventuře 18. 11.

**Zbývá:** Zkontrolovat úplnost inventury proti dynamickým/podmíněným akcím; systematické aktuální snímky a funkční přijetí přebírá integrační karta. Původní snímky nelze zpětně rekonstruovat.

Karta: [[TaskNotes/Tasks/Dashboard- inventura a vizuální cíl Dream Loop.md]].

### Dashboard: metriky počítače a historie

Stav: **In Progress** · návaznost: doplněk metrik / UI-8 · zdroj: `backend/newsrs/system_history.py`.

Samostatný vzorkovač po 10 s, 24h retence, limit 8641 a textové alternativy grafů jsou implementované; historie je volatilní.

**Zbývá:** Reálný 24h běh, dopad vykreslení/performance, uspání/návrat a úplná přístupnost grafu.

Karta: [[TaskNotes/Tasks/Dashboard- metriky počítače a historie.md]].

### Dashboard: odložené testování Windows

Stav: **To Do** · návaznost: odloženo Windows · zdroj: `docs/plans/2026-11-15-manualni-overeni-grafickeho-refaktoringu.md`.

Windows zůstává dle rozhodnutí odložené; laboratorní Windows Server není důkaz Windows 11.

**Zbývá:** Po zpřístupnění cílového Windows prostředí samostatně projít UI, instalaci, GPU/OBS/VST. Nespouštět jen kvůli přesunu karty.

Karta: [[TaskNotes/Tasks/Dashboard- odložené testování Windows.md]].

### Dashboard: přehled a dohled nad agenty

Stav: **In Progress** · návaznost: UI-4 · zdroj: `frontend/src/OverviewStatus.tsx`.

Přehled již sleduje hudbu, odpovídající text, playlist, knihovnu, frontu a významné problémy; proces tvorby a seznam RSS jsou odstraněné.

**Zbývá:** Uzavřít kombinace chybějícího/zastaralého textu a zdroje, prázdné fronty a provozních upozornění; ověřit dosažitelnost agentního dohledu ve Statistikách/Nastavení bez vracení tvorby na Přehled.

Karta: [[TaskNotes/Tasks/Dashboard- přehled a dohled nad agenty.md]].

### Dashboard: přesouvání skladeb a souběh změn

Stav: **In Progress** · návaznost: UI-6 · zdroj: `frontend/src/PlaylistPanel.tsx`.

Přesuny myší/ukazatelem, klávesnicí a tlačítky, plné pořadí a revize existují; dřívější testy pokrývají filtrovanou frontu.

**Zbývá:** Uzavřít dlouhé seznamy, konflikt při zápisu, ztrátu odpovědi po zápisu a fokus; fyzický dotyk a čtečku ověřit samostatně. Prověřit hlášení při pokusu o duplicitní položku.

Karta: [[TaskNotes/Tasks/Dashboard- přesouvání skladeb a souběh změn.md]].

### Dashboard: sjednocení všech stránek a nápovědy

Stav: **In Progress** · návaznost: UI-2 · zdroj: `frontend/src/studio.css`.

Devět stránek už má společný vizuální systém, levé desktopové menu, oba motivy a kontextovou nápovědu.

**Zbývá:** Uzavřít úplnou dosažitelnost méně častých akcí, konzistenci stavů, focus/disabled/chybové kontrasty, dlouhý obsah a obě témata; nezpracovávat znovu vše od nuly.

Karta: [[TaskNotes/Tasks/Dashboard- sjednocení všech stránek a nápovědy.md]].

### Dashboard: stabilní živá data a animace

Stav: **In Progress** · návaznost: doplněk stavy · zdroj: `frontend/src/main.tsx`.

Zachovávání posledních dat, ochrany proti starým odpovědím, revize, dirty guards a reduced-motion CSS existují; Zprávy/Nastavení zůstávají připojené.

**Zbývá:** Prověřit všechny formuláře a rozbalené oblasti při pomalém spojení, odchodu, nejistém zápisu a souběhu agenta; runtime reduced-motion nezaměňovat za pouhou kontrolu CSS.

Karta: [[TaskNotes/Tasks/Dashboard- stabilní živá data a animace.md]].

### Dashboard: trvalý přehrávač a přístupná fronta

Stav: **In Progress** · návaznost: UI-3 · zdroj: `frontend/src/PlaylistPlayback.tsx`.

Rámec vlastní jeden hook přehrávače, spodní lištu a frontu; historicky zkoušena navigace a souběh dvou karet na syntetickém zvuku.

**Zbývá:** Uzavřít poslech, souběh náhledů/externích přehrávačů, výpadky a všechny ovladače se čtečkou; fyzický dotyk zvlášť.

Karta: [[TaskNotes/Tasks/Dashboard- trvalý přehrávač a přístupná fronta.md]].

### Dashboard: zprávy jako e-mailový klient

Stav: **In Progress** · návaznost: UI-5 · zdroj: `frontend/src/main.tsx`.

Zprávy mají tři oblasti, bezpečný text, filtry, správu zdrojů, verze a mobilní seznam/detail.

**Zbývá:** Dokončit kombinace filtrů/hromadných akcí/konfliktů a nejasných výsledků, fokus a čtečku; zachovat zdroje, pravidla a OPML.

Karta: [[TaskNotes/Tasks/Dashboard- zprávy jako e-mailový klient.md]].

### NEWSRS-001 — Inventarizovat cílový hardware a runtime

Stav: **In Progress** · návaznost: M0 · zdroj: `docs/spikes/2026-11-02-integrace.md`.

Inventura cílového Linuxu a izolované GPU/OBS sondy jsou zdokumentované.

**Zbývá:** Aktualizovat reprodukovatelný HW/runtime protokol pro aktuální stroj; oddělit Linux, Flatpak a dosud nedoložený Windows 11.

Karta: [[TaskNotes/Tasks/NEWSRS-001 — Inventarizovat cílový hardware a runtime.md]].

### NEWSRS-002 — Změřit ACE-Step a český zpěv na 8 GB

Stav: **In Progress** · návaznost: M0 · zdroj: `docs/spikes/2026-11-02-acestep.md`.

Existují měření ACE-Step a sondy storna/OOM; nejde o chybějící implementaci od nuly.

**Zbývá:** Doplnit opakovatelný profil, měření souběhu OBS a poslech češtiny; dostupnost GPU/modelu ověřit před během.

Karta: [[TaskNotes/Tasks/NEWSRS-002 — Změřit ACE-Step a český zpěv na 8 GB.md]].

### NEWSRS-003 — Prověřit YuE2 a alternativní backend

Stav: **In Progress** · návaznost: M0 · zdroj: `docs/spikes/2026-11-02-yue2.md`.

Existuje YuE2/yue2.cpp integrace, měření i oddělené experimenty jiných backendů.

**Zbývá:** Uzavřít srovnání s ACE-Step a referenčním PyTorch na cílové GPU; doložit nepodporované varianty a poslech.

Karta: [[TaskNotes/Tasks/NEWSRS-003 — Prověřit YuE2 a alternativní backend.md]].

### NEWSRS-004 — Prověřit podmínky monetizace zdrojů a modelů

Stav: **In Progress** · návaznost: M0 · zdroj: `docs/spikes/2026-11-02-prava.md`.

Licenční rešerše existuje; licence vlastního NewsRS nově rozhodnuta MPL-2.0.

**Zbývá:** Prověřit přesné revize modelů, RSS, médií, SDK a pluginů pro konkrétního provozovatele a monetizaci. MPL-2.0 aplikace toto neřeší.

Karta: [[TaskNotes/Tasks/NEWSRS-004 — Prověřit podmínky monetizace zdrojů a modelů.md]].

### NEWSRS-005 — Ověřit Flatpak GPU worker a integraci OBS

Stav: **In Progress** · návaznost: M0 · zdroj: `docs/spikes/2026-11-02-integrace.md`.

DEB/Flatpak worker a izolované OBS/GPU cesty jsou implementované a dílčím způsobem zkoušené.

**Zbývá:** Doplnit běžný cílový provoz, delší souběh a balíkovou integraci; laboratorní OBS oddělit od uživatelova profilu.

Karta: [[TaskNotes/Tasks/NEWSRS-005 — Ověřit Flatpak GPU worker a integraci OBS.md]].

### NEWSRS-006 — Ověřit VST2 a VST3 host

Stav: **In Progress** · návaznost: M0 · zdroj: `native/vst3_host/README.md`.

Existuje vlastní VST3 hostitel a VST2/OBS sondy.

**Zbývá:** Uzavřít routing, latenci, obnovu a kompatibilitu konkrétních efektů v cílových prostředích; samostatně prověřit distribuci SDK a pluginů při MPL-2.0 NewsRS.

Karta: [[TaskNotes/Tasks/NEWSRS-006 — Ověřit VST2 a VST3 host.md]].

### NEWSRS-007 — Připravit soukromý repozitář a základ projektu

Stav: **Review** · návaznost: M1 · zdroj: `LICENSE`.

Místní main a origin LucasHefi/NewsRS existují; rozhodnutí vlastníka z 18. 11. 2026 zavedeno jako MPL-2.0 v LICENSE, NOTICE, metadatech a balicích skriptech.

**Zbývá:** Zkontrolovat a zahrnout nové licenční soubory do příštího schváleného commitu/publikace; aktuální soukromá viditelnost vzdáleného repozitáře nebyla v této inventuře znovu dotazována. Licence aplikace již není blocker.

Karta: [[TaskNotes/Tasks/NEWSRS-007 — Připravit soukromý repozitář a základ projektu.md]].

### NEWSRS-008 — Založit backend frontend a build pipeline

Stav: **In Progress** · návaznost: M1 · zdroj: `tools/build_linux_deb.py`.

FastAPI, React/TS, zámky závislostí, Linux balicí skripty a Windows pipeline existují; desktop používá launcher.

**Zbývá:** Zkontrolovat odchylku od původního požadavku Tauri shellu a odsouhlasit cílové balení; doložit build/instalaci aktuální verze v cílových OS.

Karta: [[TaskNotes/Tasks/NEWSRS-008 — Založit backend frontend a build pipeline.md]].

### NEWSRS-009 — Navrhnout schéma dat a migrace

Stav: **Review** · návaznost: M1 · zdroj: `backend/newsrs/migrate.py`.

SQLite schéma, verzované migrace a zálohové migrační testy existují.

**Zbývá:** Provést integritní a upgrade kontrolu aktuální verze z podporovaných starších schémat na oddělených datech; nepřepisovat uživatelskou DB.

Karta: [[TaskNotes/Tasks/NEWSRS-009 — Navrhnout schéma dat a migrace.md]].

### NEWSRS-010 — Implementovat správu RSS a Atom

Stav: **Review** · návaznost: M1 · zdroj: `backend/newsrs/feeds.py`.

RSS/Atom CRUD, plánovač, bezpečné načítání, OPML, konflikty a agentní cesty existují.

**Zbývá:** Uzavřít současný RSS checklist včetně restartu a všech cest automatické obnovy; dlouhodobý provoz vést zvlášť. Viz dashboardová RSS karta.

Karta: [[TaskNotes/Tasks/NEWSRS-010 — Implementovat správu RSS a Atom.md]].

### NEWSRS-011 — Vytvořit inbox a výběr zpráv

Stav: **Review** · návaznost: UI-5 · zdroj: `frontend/src/main.tsx`.

Inbox má seznam/detail, hledání, filtry, rozhodování, historii, hromadné akce a revizní ochrany.

**Zbývá:** Dokončit matici kombinací filtrů, konfliktů a návratu fokusu ve Zprávách v aktuálním rozložení; viz dashboardová karta Zprávy.

Karta: [[TaskNotes/Tasks/NEWSRS-011 — Vytvořit inbox a výběr zpráv.md]].

### NEWSRS-012 — Připravit české desktopové a webové UI

Stav: **In Progress** · návaznost: UI-2 · zdroj: `frontend/src/studio.css`.

Devět českých stránek, sdílený rámec a oba motivy jsou implementované podle novějšího grafického směru.

**Zbývá:** Uzavřít zbývající UI checklisty podle plánu 14. 11.; vzdálený přístup, desktopové balení a úplnou přístupnost doložit v příslušných kartách.

Karta: [[TaskNotes/Tasks/NEWSRS-012 — Připravit české desktopové a webové UI.md]].

### NEWSRS-013 — Definovat a testovat kontrakt LLM providerů

Stav: **Review** · návaznost: M2 · zdroj: `backend/newsrs/llm_contract.py`.

Kontrakt LLM, adaptéry, správa chyb a smluvní testy existují.

**Zbývá:** Zkontrolovat kompletní kontrakt timeout/rate-limit/usage/redakce a chybové scénáře na aktuálním kódu.

Karta: [[TaskNotes/Tasks/NEWSRS-013 — Definovat a testovat kontrakt LLM providerů.md]].

### NEWSRS-014 — Implementovat OpenAI a Anthropic adaptéry

Stav: **In Progress** · návaznost: M2 · zdroj: `backend/newsrs/llm_providers.py`.

OpenAI i Anthropic adaptéry a UI poskytovatelů existují.

**Zbývá:** Doplnit případné živé smoke testy s oprávněnými účty a rozpočtem; mocky nevydávat za ověření cloudových služeb.

Karta: [[TaskNotes/Tasks/NEWSRS-014 — Implementovat OpenAI a Anthropic adaptéry.md]].

### NEWSRS-015 — Přidat lokální OpenAI-compatible adaptér

Stav: **In Progress** · návaznost: M2 · zdroj: `backend/newsrs/llm_providers.py`.

Lokální OpenAI-compatible cesta a dřívější experimenty existují.

**Zbývá:** Zopakovat podporovaný lokální endpoint, timeout a offline/nezáměrný cloudový fallback; oddělit funkčnost adaptéru od kvality modelu.

Karta: [[TaskNotes/Tasks/NEWSRS-015 — Přidat lokální OpenAI-compatible adaptér.md]].

### NEWSRS-016 — Vytvořit knihovnu verzovaných promptů

Stav: **Review** · návaznost: UI-5 · zdroj: `frontend/src/PromptPanel.tsx`.

Verzované prompty, náhled, příklady, historie, přenos a sady jsou implementované.

**Zbývá:** Dokončit UI scénáře historie/verzí, souběhu a zachování práce v novém rozložení Textů.

Karta: [[TaskNotes/Tasks/NEWSRS-016 — Vytvořit knihovnu verzovaných promptů.md]].

### NEWSRS-017 — Připravit generování a kontrolu textů

Stav: **In Progress** · návaznost: UI-5 · zdroj: `frontend/src/LyricsPanel.tsx`.

Texty mají seznam/detail, editor, zdroje, historii, revize a samostatné schvalování.

**Zbývá:** Dokončit zdroje a hromadné varianty, chyby po odchodu z panelu, aktuálnost a kontrolu nedůvěryhodných podkladů; nový UI úkol Texty.

Karta: [[TaskNotes/Tasks/NEWSRS-017 — Připravit generování a kontrolu textů.md]].

### NEWSRS-018 — Navrhnout persistentní frontu generování

Stav: **Review** · návaznost: M3 · zdroj: `backend/newsrs/job_queue.py`.

Perzistentní fronta, lease, opakování, storno, události a zotavení existují.

**Zbývá:** Uzavřít restart/pád/idempotenci a souběžné pracovníky nad aktuální verzí; reálný GPU běh patří také k 019/020.

Karta: [[TaskNotes/Tasks/NEWSRS-018 — Navrhnout persistentní frontu generování.md]].

### NEWSRS-019 — Připojit ověřený hudební backend

Stav: **In Progress** · návaznost: M3 · zdroj: `backend/newsrs/music_runtime.py`.

Hudební runtime a pracovníci YuE2/ACE-Step existují s dílčími reálnými běhy.

**Zbývá:** Doložit aktuální end-to-end generování v cílovém balení, storno, OOM, poslech a skutečný profil GPU.

Karta: [[TaskNotes/Tasks/NEWSRS-019 — Připojit ověřený hudební backend.md]].

### NEWSRS-020 — Připravit YuE2 adaptér

Stav: **In Progress** · návaznost: M3 · zdroj: `backend/newsrs/yue_worker.py`.

Prioritní yue2.cpp adaptér, runtime, průběh a chybové cesty jsou implementované.

**Zbývá:** Uzavřít revize vah/VAE, varianty délky, souběhy, storno a cílové OS; nepřebírat Windows Server test jako Windows 11.

Karta: [[TaskNotes/Tasks/NEWSRS-020 — Připravit YuE2 adaptér.md]].

### NEWSRS-021 — Přidat katalog modelů a stahování

Stav: **In Progress** · návaznost: UI-7 · zdroj: `backend/newsrs/model_downloads.py`.

Katalog variant, licence, stažení/pokračování a ověřování souborů jsou implementované.

**Zbývá:** Ověřit skutečné váhy a dostupné varianty, přerušení, místo a integritu v aktuálních Linux baleních; sladit s UI Modely a 046.

Karta: [[TaskNotes/Tasks/NEWSRS-021 — Přidat katalog modelů a stahování.md]].

### NEWSRS-022 — Implementovat knihovnu skladeb a přehrávání

Stav: **Review** · návaznost: UI-6 · zdroj: `backend/newsrs/tracks.py`.

Knihovna skladeb, původ, náhledy, rozhodnutí, historie a zotavení existují.

**Zbývá:** Doplnit nejasný výsledek rozhodnutí po zápisu, chybějící/poškozené soubory a koordinaci náhledů v aktuálním UI; poslech zvlášť.

Karta: [[TaskNotes/Tasks/NEWSRS-022 — Implementovat knihovnu skladeb a přehrávání.md]].

### NEWSRS-023 — Implementovat playlist a automatická pravidla

Stav: **Review** · návaznost: UI-6 · zdroj: `frontend/src/PlaylistPanel.tsx`.

Playlist, pravidla, revize, přesuny a sdílený přehrávač jsou implementované.

**Zbývá:** Uzavřít dlouhé a filtrované pořadí, souběh klientů, nejasný výsledek, obnovu a duplicity: ověřit odmítnutí backendem i srozumitelné hlášení UI.

Karta: [[TaskNotes/Tasks/NEWSRS-023 — Implementovat playlist a automatická pravidla.md]].

### NEWSRS-024 — Připojit OBS a řízení streamu

Stav: **In Progress** · návaznost: UI-7 · zdroj: `frontend/src/StreamPanel.tsx`.

Připojení OBS, čtení stavu, scény a řízené akce s potvrzováním existují.

**Zbývá:** Projít skutečné oddělené OBS přes současné UI, reconnect a read-back; nativní Windows a skutečný stream zůstávají samostatné.

Karta: [[TaskNotes/Tasks/NEWSRS-024 — Připojit OBS a řízení streamu.md]].

### NEWSRS-025 — Implementovat slideshow a mediální scény

Stav: **In Progress** · návaznost: M4 · zdroj: `backend/newsrs/visual_media.py`.

Mediální knihovna, vrstvy, verze scén, vizuální výstup a mosty existují.

**Zbývá:** Doplnit úplné fit/fill, přechody, chybějící média a aktuální scénář se skutečným OBS; ověřit synchronizaci a práva médií.

Karta: [[TaskNotes/Tasks/NEWSRS-025 — Implementovat slideshow a mediální scény.md]].

### NEWSRS-026 — Ověřit YouTube stream

Stav: **To Do** · návaznost: M4 · zdroj: `docs/spikes/2026-11-02-stream-profily.md`.

Existují obecné profily a OBS infrastruktura; tato inventura neprokazuje živý YouTube přenos.

**Zbývá:** Vyžaduje účet/přístupy, aktuální pravidla a výslovně zadaný testovací přenos včetně read-back; předtím uzavřít 024/025/045.

Karta: [[TaskNotes/Tasks/NEWSRS-026 — Ověřit YouTube stream.md]].

### NEWSRS-027 — Ověřit Twitch stream

Stav: **To Do** · návaznost: M4 · zdroj: `docs/spikes/2026-11-02-stream-profily.md`.

Existují obecné profily a OBS infrastruktura; tato inventura neprokazuje živý Twitch přenos.

**Zbývá:** Vyžaduje účet/přístupy, aktuální pravidla a výslovně zadaný testovací přenos včetně výpadku/read-back.

Karta: [[TaskNotes/Tasks/NEWSRS-027 — Ověřit Twitch stream.md]].

### NEWSRS-028 — Ověřit Kick stream

Stav: **To Do** · návaznost: M4 · zdroj: `docs/spikes/2026-11-02-stream-profily.md`.

Existují obecné profily a OBS infrastruktura; tato inventura neprokazuje živý Kick přenos.

**Zbývá:** Ověřit oficiální ingest/API a účet, poté výslovně zadaný testovací přenos; simulátor není platformní důkaz.

Karta: [[TaskNotes/Tasks/NEWSRS-028 — Ověřit Kick stream.md]].

### NEWSRS-029 — Napojit VST2 audio efekty v OBS

Stav: **In Progress** · návaznost: M5 · zdroj: `backend/newsrs/obs_vst.py`.

Ovládání existujících VST2 filtrů v OBS a agentní cesty jsou implementované.

**Zbývá:** Doplnit podporované parametry/presety nebo výslovná omezení, reálný bypass/pád a Windows; poslech a latenci doložit zvlášť.

Karta: [[TaskNotes/Tasks/NEWSRS-029 — Napojit VST2 audio efekty v OBS.md]].

### NEWSRS-030 — Implementovat izolovaný VST3 host

Stav: **In Progress** · návaznost: M5 · zdroj: `backend/newsrs/vst3_api.py`.

Izolovaný VST3 host, náhled/render a experimentální průběžný efekt existují.

**Zbývá:** Uzavřít podporovaný řetězec/presety, latenci, zotavení, Flatpak/Windows a podmínky distribuce; původní požadavek je širší než jedna laboratorní cesta.

Karta: [[TaskNotes/Tasks/NEWSRS-030 — Implementovat izolovaný VST3 host.md]].

### NEWSRS-031 — Vybudovat dashboard stavu streamu

Stav: **In Progress** · návaznost: UI-7 · zdroj: `frontend/src/StreamDashboard.tsx`.

Dashboard OBS, historie, odhady toku a neznámé stavy jsou implementované.

**Zbývá:** Ověřit aktuální UI se skutečným OBS, reset čítačů a reconnect; neodvozovat doručení ani publikum.

Karta: [[TaskNotes/Tasks/NEWSRS-031 — Vybudovat dashboard stavu streamu.md]].

### NEWSRS-032 — Doplnit systémové a GPU metriky

Stav: **In Progress** · návaznost: UI-8 · zdroj: `backend/newsrs/system_history.py`.

Sběr CPU/RAM/GPU a volatilní historie nezávislá na OBS existují.

**Zbývá:** Doplnit reálný 24hodinový běh, uspání/návrat, čidla, dlouhodobý výkon a rozdíly Flatpak/Windows; historie po restartu záměrně mizí.

Karta: [[TaskNotes/Tasks/NEWSRS-032 — Doplnit systémové a GPU metriky.md]].

### NEWSRS-033 — Doplnit centrum upozornění

Stav: **Review** · návaznost: M6 · zdroj: `backend/newsrs/alerts.py`.

Upozornění, historie, prahy a lokální notifikace jsou implementované.

**Zbývá:** Uzavřít deduplikaci a zotavení všech zdrojů chyb, notifikace v baleních a diagnostiku bez tajemství.

Karta: [[TaskNotes/Tasks/NEWSRS-033 — Doplnit centrum upozornění.md]].

### NEWSRS-034 — Prověřit zálohování a obnovu

Stav: **Review** · návaznost: UI-8 · zdroj: `backend/newsrs/backup.py`.

Zálohy, kontrola, obnova do nové složky a UI řešení nejistoty existují.

**Zbývá:** Uzavřít aktuální restore scénáře včetně vadného archivu, chybějících médií, nejasného zápisu a secretů; historická syntetická obnova není obnova uživatelských dat.

Karta: [[TaskNotes/Tasks/NEWSRS-034 — Prověřit zálohování a obnovu.md]].

### NEWSRS-035 — Dokončit verzi REST API a streamování audia

Stav: **Review** · návaznost: M7 · zdroj: `backend/newsrs/agent_tracks.py`.

Agentní REST cesty, scopes, revize a audio/Range existují.

**Zbývá:** Zkontrolovat úplnost veřejného kontraktu, Range/416/traversal a revokaci na aktuální verzi; vzdálenou infrastrukturu řeší 038.

Karta: [[TaskNotes/Tasks/NEWSRS-035 — Dokončit verzi REST API a streamování audia.md]].

### NEWSRS-036 — Implementovat MCP server

Stav: **In Progress** · návaznost: M7 · zdroj: `backend/newsrs/mcp_audio_server.py`.

Stdio MCP a experimentální vzdálené HTTP/OAuth cesty existují; bohatý katalog je v matici UI/API/MCP.

**Zbývá:** Uzavřít chybějící kontrakty a kompletní scope/revokaci/původ, remote HTTP s reálným ověřovatelem a skutečným klientem; nepovažovat dřívější jeden úspěch nástroje za úplné ověření.

Karta: [[TaskNotes/Tasks/NEWSRS-036 — Implementovat MCP server.md]].

### NEWSRS-037 — Navrhnout a zavést plugin kontrakt

Stav: **In Progress** · návaznost: M7 · zdroj: `backend/newsrs/plugin_registry.py`.

Plugin manifest, host, registr a agentní správa již existují.

**Zbývá:** Prověřit původní požadavek lifecycle/capability grants/izolace a kompatibility verzí proti současnému kontraktu, doplnit chybějící scénáře.

Karta: [[TaskNotes/Tasks/NEWSRS-037 — Navrhnout a zavést plugin kontrakt.md]].

### NEWSRS-038 — Zabezpečit vzdálený přístup a audit

Stav: **In Progress** · návaznost: M7 · zdroj: `backend/newsrs/local_access.py`.

Lokální přihlášení, session, scopes, audit a experimentální remote MCP jsou implementované.

**Zbývá:** Doložit produkční TLS/proxy nebo VPN, skutečný OAuth, revokaci a bezpečnostní průchod CSRF/SSRF/origin v cílovém prostředí.

Karta: [[TaskNotes/Tasks/NEWSRS-038 — Zabezpečit vzdálený přístup a audit.md]].

### NEWSRS-039 — Dokončit DEB Flatpak a Windows instalátor

Stav: **In Progress** · návaznost: M8 · zdroj: `tools/build_linux_deb.py`.

DEB/Flatpak/Windows balicí skripty a dřívější prototypy existují; skripty nyní přikládají MPL-2.0 a NOTICE.

**Zbývá:** Sestavit nového kandidáta s licencí, ověřit čistou instalaci/update/uninstall a perzistenci v cílových OS; stávající instalace se touto inventurou nemění.

Karta: [[TaskNotes/Tasks/NEWSRS-039 — Dokončit DEB Flatpak a Windows instalátor.md]].

### NEWSRS-040 — Provést integrovanou QA a přístupnost

Stav: **In Progress** · návaznost: UI-9 · zdroj: `docs/plans/2026-11-15-graficky-refaktoring-kontrola.md`.

Dílčí E2E, frontendové testy, backendové regrese a uživatelské potvrzení Orcy jsou zaznamenané.

**Zbývá:** Dokončit integrovanou QA podle skutečných bran obou OS/balení; nové UI-úkoly zpřesňují grafický rozsah, nenahrazují celý release checklist.

Karta: [[TaskNotes/Tasks/NEWSRS-040 — Provést integrovanou QA a přístupnost.md]].

### NEWSRS-041 — Provést bezpečnostní a licenční kontrolu

Stav: **In Progress** · návaznost: M8 · zdroj: `NOTICE`.

Volba licence vlastního kódu vyřešena MPL-2.0; dílčí bezpečnostní a licenční podklady existují.

**Zbývá:** Dokončit SBOM a distribuci závislostí, modelů, SDK/pluginů, médií a bezpečné aktualizace; odlišit rozhodnutí licence aplikace od kontroly celého balíku.

Karta: [[TaskNotes/Tasks/NEWSRS-041 — Provést bezpečnostní a licenční kontrolu.md]].

### NEWSRS-042 — Připravit interní release 1.0.0

Stav: **To Do** · návaznost: M8 · zdroj: `docs/plans/2026-11-14-graficky-refaktoring-predani.md`.

Existuje prototyp a dokumentace; splnění bran interní 1.0 tím není doloženo.

**Zbývá:** Nejdříve 034/040/041 a požadovaný reálný stream; poté konkrétní release kandidát, poznámky a schválené vydání. Licence již není nerozhodnutá.

Karta: [[TaskNotes/Tasks/NEWSRS-042 — Připravit interní release 1.0.0.md]].

### NEWSRS-043 — Profily kvality a validace streamu

Stav: **Review** · návaznost: M4 · zdroj: `backend/newsrs/stream_profiles.py`.

Verzované profily, validace a odhad uploadu existují.

**Zbývá:** Aktualizovat datované oficiální limity všech tří platforem a pokrytí neznámých schopností; oddělit profil od skutečně použité konfigurace OBS.

Karta: [[TaskNotes/Tasks/NEWSRS-043 — Profily kvality a validace streamu.md]].

### NEWSRS-044 — Nastavení streamu a bezpečná aplikace v OBS

Stav: **In Progress** · návaznost: UI-7 · zdroj: `backend/newsrs/obs_video_apply.py`.

Náhled, porovnání a bezpečné dílčí aplikování videa v OBS existují.

**Zbývá:** Zmapovat podporované vs manuální audio/video položky, read-back, obnovu a restart/mimoaplikové změny; Linux/Windows doložit odděleně.

Karta: [[TaskNotes/Tasks/NEWSRS-044 — Nastavení streamu a bezpečná aplikace v OBS.md]].

### NEWSRS-045 — API a testy profilů streamu

Stav: **In Progress** · návaznost: M4 · zdroj: `backend/newsrs/agent_obs_video.py`.

API profilů, konflikty a agentní/MCP cesty již existují.

**Zbývá:** Uzavřít úplnou matici capabilities/apply/scope/audit a reálné chyby OBS; platformní přenosy zůstávají 026–028.

Karta: [[TaskNotes/Tasks/NEWSRS-045 — API a testy profilů streamu.md]].

### NEWSRS-046 — Obrazovka nastavení hudebního modelu

Stav: **In Progress** · návaznost: UI-7 · zdroj: `frontend/src/ModelsPanel.tsx`.

Modely mají obě úložiště, varianty, informace o licenci, integritu a agentní správu.

**Zbývá:** Doplnit reálné přípravy/stahování a chybové stavy po posledním přeskupení; nevkládat fiktivní údaje z návrhu. Viz nový UI úkol Stream a Modely.

Karta: [[TaskNotes/Tasks/NEWSRS-046 — Obrazovka nastavení hudebního modelu.md]].

### NEWSRS-047 — Ověřit yue2.cpp na cílovém systému

Stav: **In Progress** · návaznost: M0 · zdroj: `backend/newsrs/yue_worker.py`.

yue2.cpp runtime a dřívější měření na cílové GPU jsou doložené v místních záznamech.

**Zbývá:** Uzavřít aktuální reprodukovatelnost, další délky/seedy, zotavení, souběh OBS a rozdíly balení/OS; hodnocení češtiny vyžaduje poslech.

Karta: [[TaskNotes/Tasks/NEWSRS-047 — Ověřit yue2.cpp na cílovém systému.md]].

### Grafický refaktoring: dokončit ověření Textů

Done pro Linux · UI-5 · zdroj `frontend/src/LyricsPanel.tsx`.

Seznam/detail, editor, zdroje, historie a schvalování existují; prompty, sady a ruční tvorba zůstávají dostupné.

- [x] Propojit hlavní i další zdroje, ruční text, schválený text a vytvoření návrhu po editaci; ověřit správné revize.
- [x] Projít hledání, filtry, historii a souběžnou změnu článku/textu; při konfliktu zachovat rozepsanou práci.
- [x] Zopakovat odchod během ukládání/schvalování a návrat včetně chyby po odpojení původního panelu.
- [x] Doložit desktop/390 px, oba motivy, klávesnici a čtečku; snímky a výsledek zapsat do integrační karty.

Převzetí a snímky jsou v [protokolu .8](../verification/2026-11-19-text-handoff/README.md#akceptace-textů).

Karta: [[TaskNotes/Tasks/Grafický refaktoring- ověření Texty.md]].

### Grafický refaktoring: dokončit ověření Generování

Done pro Linux · UI-6 · zdroj `frontend/src/MusicPanel.tsx`.

Zadání, fronta, knihovna, styly, sady a VST3 nástroje jsou implementované; dříve ověřena nativní validace skrytých pokročilých polí.

- [x] Projít výběr schváleného textu, kontrolu zdrojů a jednorázových parametrů sad; neplatné skryté pole má otevřít pokročilé nastavení a získat fokus.
- [x] Ověřit čekající i běžící úlohu, storno, filtr a odstranění řádku, chybu a nejistý výsledek bez duplicitního zařazení.
- [x] Prověřit historii a rozhodování o skladbě, nejasný zápis po odchodu a koordinaci náhledů s playlistem.
- [x] Doložit krátkou reálnou úlohu ve schváleném testovacím prostředí; poslech evidovat samostatně. Zapsat oba motivy, desktop/390 px a čtečku.

Zkoušky formulářů, fronty, přehrávače a Orcy jsou v [protokolu .8](../verification/2026-11-19-text-handoff/README.md#místní-integrace-a-dostupnost). Poslech se vede samostatně.

Karta: [[TaskNotes/Tasks/Grafický refaktoring- ověření Generování.md]].

### Grafický refaktoring: dokončit ověření Streamu a Modelů

Done pro Linux · UI-7 · zdroj `frontend/src/StreamPanel.tsx`.

Stream má provoz/scény/profily, Modely obě úložiště a licenční/přípravné operace; dostupné akce nebyly nahrazeny ilustrativními údaji.

- [x] Ověřit čtení stavu, scénu, read-back, výpadek a reconnect se skutečným odděleným OBS bez veřejného přenosu.
- [x] Porovnat běžné a pokročilé akce s maticí UI/API/MCP; náhled, oprávnění a potvrzení mají zůstat dosažitelné.
- [x] U Modelů projít chybějící/poškozené soubory, nedostatek místa, přerušení přípravy a obnovení stavu; reálný download pouze v oprávněném rozsahu.
- [x] Potvrzení podmínek modelu nevytvářet jen na základě MPL-2.0 aplikace. Ověřit čtečku, oba motivy a desktop/390 px.

[PipeWire a Modely](../verification/2026-11-19-model-storage/README.md), [OBS a čtečka](../verification/2026-11-19-text-handoff/README.md#místní-integrace-a-dostupnost) a [matice obsluhy](../design/matice-ui-api-mcp.md). Související validační a distribuční požadavky drží NEWSRS-021, NEWSRS-024 a NEWSRS-046.

Karta: [[TaskNotes/Tasks/Grafický refaktoring- ověření Stream a Modely.md]].

### Grafický refaktoring: dokončit ověření Statistik a Nastavení

Done pro Linux · UI-8 · zdroj `frontend/src/SettingsPanel.tsx`.

Statistiky mají skutečné počty, hardware a historii; Nastavení oblasti přístupu/záloh/historie/agentů se zachováním vybraných formulářů.

- [x] Projít všechny skupiny agentních žádostí a jejich podmíněné akce: otevření, revize, potvrzení/zamítnutí, nejistý výsledek a dohledání; statická přítomnost komponent nestačí.
- [x] Ověřit zálohu a obnovu do nové testovací složky včetně chyby, reloadu během požadavku, sessionStorage a stránkování obnovených sad.
- [x] Zkontrolovat poslední známé hodnoty, mezery a textové alternativy historie; nevydávat souhrny za publikum nebo celý workflow.
- [x] Doložit zachování formulářů a výsledků při navigaci, kontrast/zoom, desktop/390 px, oba motivy, klávesnici a čtečku.

Protokoly [sedmi skupin a záloh](../verification/2026-11-19-model-storage/README.md#generování-nastavení-a-statistiky) a [dostupnosti .8](../verification/2026-11-19-text-handoff/README.md#místní-integrace-a-dostupnost).

Karta: [[TaskNotes/Tasks/Grafický refaktoring- ověření Statistiky a Nastavení.md]].


## Licence a release brány

Vlastník 18. 11. 2026 výslovně zvolil **Mozilla Public License 2.0 / MPL-2.0**. Oficiální nezměněný text je v `LICENSE` (https://www.mozilla.org/media/MPL/2.0/index.txt), rozsah vlastního kódu v `NOTICE`, odkaz v README a identifikátor ve frontendových metadatech. DEB, Flatpak a Windows build skripty nově kopírují LICENSE i NOTICE. Žádný existující balík ani instalace nebyly touto změnou přestavěny nebo nahrazeny.

Rozhodnutí řeší dosavadní blokaci licence aplikace (NEWSRS-007), nikoli práva vah, enginů, RSS, médií, SDK či pluginů ani podmínky distribuce výsledné kombinace (NEWSRS-004/006/030/039/041). Pro budoucí binární distribuci doložit odpovídající zdroj a způsob jeho získání; soukromý origin sám není veřejně dostupný zdroj pro libovolného příjemce.

## Nové ověření při této inventuře

- 28/28 frontendových souborů `frontend/tests/*.test.mjs` prošlo; přesný seznam a návratové kódy v `frontend-tests.json`.
- `npm run build` a `npm run build:visual` prošly; běžný build hlásí větší JS chunk nad 500 kB. Nejde o změřený problém výkonu ani o uzavřenou vizuální akceptaci.
- 76 cílených backendových testů v 10 souborech prošlo za 49,56 s: souběh zdrojů, system history, RSS scheduler, agentní vytvoření zdrojů/OPML, ruční OPML, playlist/texty a ochrany balicích skriptů. Testy používají dočasná data; nebyla spuštěna úplná backendová regrese ani zhotoven nový balík.
- Sandboxový pokus uvázl v AnyIO/Starlette TestClientu (diagnostika s časovým limitem); širší první pokus byl přerušen (130), diagnostické pokusy skončily 124. Stejný cílený výběr mimo omezení sandboxu prošel (0). Původní pokusy nejsou počítané jako úspěch ani jako prokázaná aplikační chyba.
- Syntaxe tří upravených Python balicích skriptů ověřena pomocí AST. Jejich testy nejsou důkazem přiložení licence do již existujících binárních balíků.

Logy jsou v `docs/verification/2026-11-18-inventory/`. Nedocházelo ke změně provozních dat, přijetí podmínek modelů, commitu, pushi ani vydání.

## Doporučené pořadí další práce

1. Dokončit čtyři konkrétní UI úkoly a technické mezery (nejisté zápisy, duplicity, podmíněné agentní panely); průběžně zachytit důkazy na jedné verzi.
2. Uzavřít systematické scénáře všech devíti stránek, motivů, šířek, zoomu a přístupnosti v integrační kartě. Dlouhodobé metriky vést odděleně.
3. Navázat skutečným generováním/poslechem a izolovaným OBS v oprávněném rozsahu; zvlášť Linux balení.
4. Zpřístupnit a otestovat cílové Windows, platformní účty a práva pro konkrétní použití; až následně hodnotit interní 1.0.



## Navazující Linux kandidát

Výstupy místního DEB a Flatpaku `20261118.2`, stav instalace, důkazy a konkrétní zbývající brány jsou v [protokolu kandidáta](../verification/2026-11-18-linux-candidate/README.md). Z původních 62 karet byly po ověření uzavřeny **Dashboard: automatická obnova RSS, NEWSRS-013, NEWSRS-015, NEWSRS-018, NEWSRS-023 a NEWSRS-034**. Aktuální stav těchto 62 karet po ověření je 41 In Progress, 10 Review, 5 To Do a 6 Done. Tabulky inventury výše zachovávají výchozí stav.

Navazující průchod doložil zachování práce v Textech při navigaci a souběžné revizi, ověření identity odpovědi při stornu, čtecí dohledání posledního přesunu playlistu po výpadku a viditelnou mobilní navigaci Nastavení. Čtyři grafické karty dále vlastní zbývající komplexní scénáře a úplnou čtečkovou přístupnost. Samostatné Linuxové zkoušky potvrdily reálný OBS a soukromé lokální nahrávání, skutečné generování YuE2 a syntetickou obnovu po reloadu. Původní evidence, Windows a ostatní release brány zůstávají dohledatelné u vlastníků.

Po zmrazení kandidáta 20261118.2 byla dokončena [obnova ručního zápisu playlistu po reloadu](../verification/2026-11-18-playlist-reload/README.md). Prohlížeč potvrdil jak dohledání uloženého pořadí při ztracené odpovědi, tak ruční kontrolu před dalším zásahem, pokud výsledek z pořadí ověřit nelze.

Další místní [kandidát 20261118.3](../verification/2026-11-18-receipts-candidate/README.md) ukládá atomické potvrzení ručního vytvoření, úpravy i schválení textu. Všechny tři výsledky se v prohlížeči po ztrátě odpovědi a reloadu ověřily bez nového zápisu. Balíky prošly prvním spuštěním v izolaci a Flatpak migrací dat z .2. Výsledky nové regrese se vedou samostatně.

Nad oběma balíky 20261118.3 prošla sestava Flatpak + hostitelský proces DEB od syntetického RSS přes skutečné místní generování textu a hudby po privátní OBS, zálohu a shodný obnovený WAV. Navazující změna [fokusu po dohledání textu](../verification/2026-11-18-lyric-receipt-focus/README.md) má vlastní otisk mimo balíky .3.

U [kandidáta 20261119.1](../verification/2026-11-19-track-decision/README.md) prošlo dohledání přesného ručního rozhodnutí o skladbě po výpadku odpovědi, reloadu a souběžné změně. Potvrzení se opírá o původní transakční zápis. Stav grafické karty Generování zůstává In Progress kvůli dalším kombinacím a úplnému čtečkovému průchodu.

[Navazující testy přidání z Generování](../verification/2026-11-19-playlist-from-generation/README.md) ověřily společné sledování zápisu v Generování a Playlistu, výpadek před i po zápisu, zákaz automatického opakování, klávesnicový fokus po konfliktu a přesné pořadí v dlouhém seznamu. Karty Generování a playlistových scénářů dále vlastní zbývající komplexní ověření.

[Kandidát 20261119.4](../verification/2026-11-19-draft-candidate/README.md) zachovává rozpracované zadání při navigaci a po výpadku znovu ověří původní revizi textu. Prošlo také čtečkové ohlášení potvrzeného playlistu, patnáctiminutové měření skutečného OBS a izolovaná aktualizace obou formátů. Kód backendu v kandidátech 20261119.1 až 20261119.4 je shodný. Úplná regrese nové sady probíhá s aktualizovaným generovaným indexem MCP.

Nejnovější [místní kandidát 20261119.5](../verification/2026-11-19-touch-candidate/README.md) obsahuje opravu přesunu pod emulovaným dotykem při 320 a 390 px. Na skutečném Flatpaku prošly dvě místní sondy VST3 s hostitelem sestaveným proti přesné revizi SDK. Fyzický dotyk, lidský poslech a cílová zvuková zařízení se vedou samostatně.

[Úplná backendová regrese a 24hodinové měření](../verification/2026-11-19-touch-candidate/README.md) jsou uzavřené jako důkazy. Zmrazená sada měla 2394 úspěchů, 27 případů prošlo ve volitelných doplňcích, všech 28 frontendových souborů prošlo. Skutečný běh historie CPU, RAM a GPU měl 8419 vzorků s největší mezerou 14,33 s. Karty metrik a integrace dál zahrnují uspání, fyzická zařízení, Windows a zbývající externí ověření.

[Místní kandidát 20261119.7](../verification/2026-11-19-model-storage/README.md) hlásí zaplnění úložiště během stahování a importu. Ověřený místní svazek potvrdil zachování rozpracovaných dat a pokračování obou operací. Chromium na 390 px prošlo filtrem podle dalšího zdroje textu, historií 24 revizí a zachováním úpravy při konfliktu. DEB a Flatpak prošly prvním spuštěním a aktualizací v izolaci. Integrovaný průchod končil skutečným privátním OBS a integritní kontrolou obnoveného WAV. Oddělená zkouška virtuálních výstupů ověřila skutečný PipeWire a místní audio most s testovacím signálem. Vlastníky otevřených kritérií zůstávají NEWSRS-021, NEWSRS-024, NEWSRS-039, NEWSRS-040, NEWSRS-046 a příslušné grafické karty.

[Kandidát 20261119.8](../verification/2026-11-19-text-handoff/README.md) obnovuje ověření zdroje po každém předání ze Zpráv do otevřených Textů a zachovává rozpracované zadání. Přesné balíky prošly místní integrací až po privátní OBS a obnovu WAV. Backend má shodné otisky s úplnou regresí .7 včetně 2 402 standardních a 27 samostatně zapnutých případů. Pro Linux byly převzaty všechny čtyři navazující grafické karty. Windows, fyzická přijímací ověření a související vydávací požadavky se nadále vedou u jejich vlastníků.
