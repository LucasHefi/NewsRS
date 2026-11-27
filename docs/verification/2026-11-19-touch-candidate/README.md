# NewsRS 20261119.5 · místní Linux kandidát

Stavová hláška přetažení je nyní mimo tok seznamu. Před úpravou posunula cílový řádek po dotyku a puštění nad původním místem mohlo místo zápisu ukončit gesto. Chromium s emulací dotyku při 320 a 390 px potvrdil, že primární dotyk uloží přesné pořadí, druhý dotyk se ignoruje a zrušení gesta nezapisuje. Ve `visual/` je zachycen skutečný průběh emulovaného gesta. Fyzický dotyk je samostatná zkouška.

Backend, jeho testy a JavaScript jsou po bytech shodné s [20261119.4](../2026-11-19-draft-candidate/README.md). Oprava mění CSS a generované názvy souborů, na které odkazuje HTML. Obsah JavaScriptu se shoduje i přímo v rozbalených DEB. [Průchod RSS, místní modely, OBS a záloha](../2026-11-19-draft-candidate/README.md#ověření) proto má stejný backend a JavaScript a vlastní otisky balíků .4. Oba aktuální balíky mají navíc přímý test obsahu, prvního startu a izolované aktualizace z .4.

## Balíky

- DEB `data/build/newsrs-prototype_20261119.5_amd64.deb`
- Flatpak `data/build/newsrs-prototype_20261119.5_x86_64.flatpak`
- Otisky `packages.sha256`, zdrojové podklady `source.sha256`, dokumenty regrese `regression-docs.sha256` a [inventář licencí a závislostí](package-inventory.json).

Použijte [místní instalační postup se zálohou](../2026-11-18-linux-candidate/README.md) s názvy a otisky tohoto kandidáta. DEB cílí na Ubuntu 26.04 amd64, Flatpak na Freedesktop Platform 26.08 x86_64 s dostupným hostitelským procesem pro generování. Schéma je `0117_local_lyric_receipts`. Při ověřování balíků systém používal `0.0.0~prototype20261116.4`. Závěrečná kontrola 19. 11. ve 23:06 našla v systémové evidenci `0.0.0~prototype20261119.9300` mimo zde doložené balíky.

## Zvuk a průběžné ověření

- Skutečný VLC 3.0.23 otevřel místní M3U v očekávaném pořadí, přeskočil nedostupný soubor a přehrál dvě syntetické skladby do testovacího výstupu. Rozhraní zůstalo správně bez informace o poloze externího přehrávače.
- Nad Flatpakem 20261119.5 prošel stávající efekt LSP s nově sestaveným hostitelem, náhled, uložení kopie, druhý krok řetězce i průběžný test se syntetickým PCM výstupem. API zaznamenalo nedostupnost portálu v odpovídající zkoušce. Dřívější hostitel podporoval offline režim, ale pokus o průběžný režim skončil před předáním protokolu. Při zkouškách se používaly pouze dočasné složky a syntetický zvuk.
- Hostitel byl sestaven proti [Steinberg VST3 SDK 3.8.0 build 66](https://github.com/steinbergmedia/vst3sdk/tree/9fad9770f2ae8542ab1a548a68c1ad1ac690abe0). Hlavní revize `9fad9770f2ae8542ab1a548a68c1ad1ac690abe0`, podmoduly base `3d2e82f8e6bff59c1d8b7a27491a29c2286b5206`, pluginterfaces `31d6eeba6daaa3e2a8bfbe3e7a90ca0b7fbfbc1c`, public.sdk `a3911a4615dabbfdfd9d181ee26b05c70c289a95`. SHA-256 hostitele a efektu potvrzují strojové logy.
- Zbývající lidský poslech, ověření na skutečných zařízeních, externí účty a vydání jsou v [přehledu otevřených podmínek](../2026-11-19-draft-candidate/README.md#otevřené-podmínky). Celkový stav karet vede [repozitářová inventura](../../plans/2026-11-18-inventura-a-tasky.md).

Samostatný 24hodinový běh používá vlastní proces a databázi. Sběrné moduly systémových metrik jsou po bytech shodné s těmi v tomto kandidátu. Otisky jsou v `metrics-collector.sha256`. Výsledek je zaznamenán níže v protokolu 24hodinového měření.

## Úplná regrese

Zmrazený běh se shodným backendem kandidáta skončil **2394 úspěchy, 27 přeskočeními a jedním varováním** za 25 min 51 s. [Úplný log a důvody přeskočení](logs/backend-full.log). Přeskočené zkoušky vyžadují výslovně volitelné prostředí nebo zkompilované testovací podklady. Reálné Flatpak, FFmpeg, OBS a VST3 průchody jsou uvedeny u vlastních důkazů. Varování se týká opakovaného importu modulu při testu agentního vstupního bodu.

Nad zmrazenými zdroji prošlo také všech 28 frontendových testovacích souborů. Samostatný kompilovaný syntetický VST3 efekt ověřil zadanou nenulovou latenci, kontrolu vstupu a čistý výsledek aplikačního náhledu.

## Volitelné integrační zkoušky

V samostatných bězích se záměrně aktivovalo všech 27 případů přeskočených standardní regresí. Prošly šestice scénářů Flatpak s izolovanou sítí a zvukovým či obrazovým mostem, skutečné MCP s autentizovaným Chromiem, rozhraní VST3 pro náhled, render, sken a HLS a zkoušky s reálným hostitelským i Flatpak FFmpeg. Aktuální název karty v Nastavení byl doplněn do prohlížečové sondy, jejíž opakování prošlo.

První doplňkový výběr VST3 používal pro dvousekundový testovací efekt dělení zisku dvěma a vykázal pět selhání v očekáváních návazného PCM nebo přechodu. Po sestavení stejného syntetického efektu se zachováním vstupních hodnot prošlo všech 15 testů spravovaného průběžného VST3. Prvotní i opakované logy jsou přiložené. Výsledek 2394 / 27 zůstává číslem jednoho úplného běhu a doplňkové výsledky jsou vedené samostatně.

## 24hodinové systémové měření

Měření běželo v izolované instanci od 18. 11. 23:05:48 do 19. 11. 23:05:48 pražského času. Všech 289 čtecích kontrol historie prošlo. Úvodní kontrola byla před prvním vzorkem. Na konci bylo v paměti **8 419 vzorků CPU, RAM a GPU**, nejdelší mezera byla **14,33 s** a rozsah mezi prvním a posledním vzorkem byl 23 h 59 min 55 s. [Vyhodnocení](metrics-24h/summary.json), [kontrolní body](metrics-24h/measurements.jsonl) a [potvrzení konce](metrics-24h/completed.json).

Proces byl po finálním záznamu ukončen signálem. Služební log zaznamenal chybu SQLite při rekonciliaci hudebních úloh. Soubor logu se změnil krátce po zápisu potvrzení konce a následné `PRAGMA quick_check` oddělené databáze vrátilo `ok`. Příčina chyby nebyla potvrzena. Výsledek dokládá nepřerušené 24hodinové čtení paměťové historie v tomto prostředí. Uspání a probuzení, historie na Windows a provoz celé sestavy po stejnou dobu mají vlastní podmínky.

Při navazující kontrole se dočasná kopie téže databáze úspěšně převedla na schéma 0117. Shodný backend kandidáta zapsal vzorky, normálně se ukončil a kontrola SQLite opět vrátila `ok`. Chybu I/O se při tomto řízeném ukončení nepodařilo zopakovat. [Kontrolní bod](metrics-24h/controlled-shutdown-check.json).
