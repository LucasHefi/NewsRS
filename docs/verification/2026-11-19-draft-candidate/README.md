# NewsRS 20261119.4 · místní Linux kandidát

Generování zachová rozepsané parametry při navigaci mezi stránkami. Při návratu ověří přesnou revizi vybraného textu, schválení i zdroj. Po výpadku lze načtení zopakovat. Jestliže mezitím vznikla jiná revize, je potřeba vybrat text znovu. Jednorázová úprava parametrů připravené sady se při návratu nepřepíše hodnotami sady. Zadání je v paměti otevřené aplikace. Obnovení nebo zavření okna vyvolá upozornění prohlížeče při rozepsaném zadání.

Kandidát přebírá [schválení s dohledatelným výsledkem](../2026-11-19-track-decision/README.md), [společné sledování playlistu](../2026-11-19-playlist-from-generation/README.md) a [oznámení potvrzení v Orca](../2026-11-19-linux-candidate/README.md).

## Balíky a instalace

- DEB `data/build/newsrs-prototype_20261119.4_amd64.deb`
- Flatpak `data/build/newsrs-prototype_20261119.4_x86_64.flatpak`
- Otisky `packages.sha256` a `source.sha256`. [Seznam skutečně přiložených knihoven a licenční metadata](package-inventory.json).

[Instalační a zálohovací postup](../2026-11-18-linux-candidate/README.md) použijte s názvy a otisky této verze. DEB cílí na Ubuntu 26.04 amd64. Flatpak používá Freedesktop Platform 26.08 x86_64 a hostitelský proces pro místní YuE2. Databáze má schéma `0117_local_lyric_receipts`. Před aktualizací uchovejte zálohu vytvořenou aktuální instalací. Při zkoušce hostitelská instalace používala `0.0.0~prototype20261116.4`.

## Ověření

- Oba balíky prošly prvním startem a kontrolou otisků JS a backendu. Izolované rozbalení aktualizace DEB z 20261119.3, skutečná aktualizace dočasného Flatpaku a odebrání zachovaly syntetická data. Flatpak ověřil integritu SQLite a shodu LICENSE a NOTICE.
- Chromium nad přesnými zmrazenými podklady použitémi pro balíky potvrdil uchování zadání při navigaci, ochranu při zavření, návrat po výpadku a skutečnou souběžnou změnu revize. Samostatné prohlížečové scénáře ověřily odmítnutí zastaralé sady, zachování jednorázové úpravy, fokus neplatného skrytého pole a dohledání zařazení i opakování po ztracené odpovědi. Model se v těchto sondách nespouštěl. Prošlo 28 frontendových testovacích souborů.
- Samostatný 900sekundový běh skutečného OBS 32.1.0 pozoroval privátní syntetickou RTMP relaci, 87 aktivních vzorků s kladným tokem a FPS, ztrátu brokeru, obnovu a restart výstupu. Při výpadku nebo změně segmentu ověřil neznámé veličiny a při obnově nové vzorky. Log `logs/newsrs-20261119-obs-dashboard-900.log`. Jde o jiné měření než samostatný 24hodinový běh systémových metrik.
- Úplná regrese s aktualizovaným generovaným indexem MCP proběhla v odděleném zmrazeném adresáři uvedeném v `/tmp/newsrs-20261118-soak/final-regression-path`. Balíky používají shodný backend a testovací kód. Cílená sada indexu a politiky MCP vykázala 11 úspěchů. Otisky dokumentů testovaných v sadě jsou v `regression-docs.sha256`.

- Při druhém průchodu obou balíků proběhl celý místní řetězec od syntetických RSS přes skutečný Ollama `qwen2.5:7b-instruct` a YuE2 na RTX 3070 až k privátnímu OBS 33.0.1 a záloze. Využití paměti GPU vrcholilo na 3113 MiB. Záznam dosáhl korelace 0,9884 při překryvu 7,5 s a obnovený WAV měl stejný SHA-256 jako originál. První pokus skončil chybou generování textu bez zaznamenaného důvodu. Při druhém pokusu se zvýšil limit výstupu z 150 na 256 tokenů. Oba protokoly jsou přiložené. Příčina prvního neúspěchu zůstává neověřená.
- Chromium prošel všech 72 kombinací stránky, motivu a šířky, bez vodorovného přetečení, ztráty fokusu po navigaci nebo zachycené chyby JavaScriptu. Snímky Generování a Playlistu jsou ve `visual/`. Další scénáře ověřily všech sedm skupin agentních žádostí a obnovu testovací zálohy po reloadu bez opakovaného zápisu.
- Předchozí zmrazený backendový běh vykázal 2393 úspěchů, 27 přeskočení a selhání kontroly zastaralého generovaného rejstříku MCP. Rejstřík se přegeneroval a prošel cíleným opakováním. [První log](../2026-11-19-track-decision/logs/backend-frozen-first-run.log) je zachován pro porovnání.

## Otevřené podmínky

- 24hodinová historie systémových metrik má [závěrečný protokol](../2026-11-19-touch-candidate/README.md#24hodinové-systémové-měření). Ke skutečnému uspání a probuzení je potřeba samostatná zkouška.
- Poslech českého textu a výsledného zpěvu, fyzický dotyk a zkoušky s cílovými audio/video zařízeními vyžadují lidské a hardwarové ověření. Korelace dokládá přenos zvuku a má vlastní protokol.
- Pro vybrané cloudové poskytovatele a YouTube, Twitch či Kick jsou potřeba odpovídající účty, práva a výslovný souhlas. Kontrola vzdáleného OAuth, provozní izolace pluginů, bezpečné aktualizace a distribuční práva jsou vedeny po kartách. Windows 11 čeká na cílové prostředí.
- Aktuální postup a vlastníci zbývajících scénářů jsou v [repozitářové inventuře](../../plans/2026-11-18-inventura-a-tasky.md) a projektu NewsRS v Obsidianu.

Navazující sonda fronty pokryla položku starší než první strana, filtr a storno, vyvolanou chybu fronty s ponecháním posledních řádků pouze ke čtení, výpadek runtime, kontrolu původního zadání a původ agentních událostí. Použila skutečný místní backend, simulované spuštění workeru a přesný web kandidáta. Protokol `logs/newsrs-20261119-draft-queue-visibility.log` a otisk aktualizované sondy `follow-up-probe.sha256`.
