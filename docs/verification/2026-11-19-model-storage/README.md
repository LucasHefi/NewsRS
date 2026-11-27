# Linux kandidát 20261119.7

Místní balíky vznikly ze [zmrazené kopie zdrojů](frozen-source-path). [Manifest zdrojů](source.sha256) a [otisky balíků](packages.sha256) umožňují znovu ověřit přesný vstup a výstup.

| Formát | Místní balík | Ověření |
| --- | --- | --- |
| DEB amd64 | [newsrs-prototype_20261119.7_amd64.deb](../../../data/build/newsrs-prototype_20261119.7_amd64.deb) | [Sestavení](logs/deb-final-build.log), [první spuštění](logs/deb-final-smoke.log), [aktualizace](logs/deb-final-upgrade.log) |
| Flatpak x86_64 | [newsrs-prototype_20261119.7_x86_64.flatpak](../../../data/build/newsrs-prototype_20261119.7_x86_64.flatpak) | [Sestavení](logs/flatpak-final-build.log), [první spuštění](logs/flatpak-final-smoke.log), [aktualizace](logs/flatpak-final-upgrade.log) |

Balíky prošly se samostatnými profily, databázemi a dočasnými složkami. Flatpak se nainstaloval, aktualizoval a odinstaloval v odděleném profilu. DEB prošel prvním spuštěním z rozbaleného balíku. Dodatečná zkouška v čerstvém kořeni dpkg použila evidenci závislostí z hostitele a ověřila konfiguraci .6, aktualizaci na .7 a purge. Při odebrání obou formátů zůstala zachována testovací data. [Konfigurace DEB](logs/deb-final-configure.log). Na stanici zůstala instalace s verzí `0.0.0~prototype20261119.9300`. Kandidát .7 je sestavený místně.

[Inventář balíků](final-package-inventory.json) eviduje 46 vložených distribucí Pythonu s verzemi, deklaracemi a otisky licenčních souborů, čtyři produkční komponenty JavaScriptu, závislosti systému a skutečné oprávnění Flatpaku ke čtení adresáře audio mostu. [SPDX soupis frontendu](frontend-runtime.spdx.json) vznikl z produkčního zámku offline a všechny čtyři verze odpovídají balíkům. Kořenovou verzi pro SPDX dostala pouze dočasná kopie manifestů. Pro distribuci externích komponent a externích dat platí samostatné podmínky.

Otisky lze před použitím z kořene projektu ověřit příkazem `sha256sum -c docs/verification/2026-11-19-model-storage/packages.sha256`. Návod pro úmyslnou instalaci obou formátů je v [předchozím protokolu](../2026-11-19-touch-candidate/README.md). Při použití dosaďte soubory .7 z tabulky. Nastavení hostitelského audio mostu a privátního OBS popisuje [návod pro Flatpak](../../spikes/2026-11-19-newsrs-054-flatpak-audio.md).

## Modely a úložiště

API hlásí skutečný nedostatek místa při přenosu nebo importu včetně vyčerpání kvóty. Nedokončený soubor zůstane dostupný pro bezpečné pokračování. Na soukromém 16MiB svazku odmítl systém další zápis u simulovaného HTTP stahování i místního importu. Obě operace zachovaly 7 340 032 bajtů a po uvolnění místa pokračovaly z uloženého posunu. Před zveřejněním prošel každý výsledný soubor kontrolou integrity. [Sonda svazku na přesné .7](logs/final-mounted-storage.log), [47 cílených testů z .6](logs/model-targeted-tests.log).

Chromium proti sestavenému DEB ověřilo zobrazení chyby během přenosu a následné pokračování, chybnou část souboru, obnovení stavu přípravy a publikaci existujícího souboru. Použilo malý syntetický katalog a řízený přenos. Rozlišení hlavního a pomocného modelu při skutečném generování patří integračnímu průchodu níže. [Prohlížeč](logs/deb-final-model-browser.log), [kontrola původu souborů v balíku](logs/deb-final-model-source.log).

## Stream, OBS a integrovaný průchod

Na izolované instanci skutečného PipeWire s PulseAudio rozhraním se virtuální výstup pro OBS založil opakovaně se stejným výsledkem a výchozí systémový výstup zůstal nezměněn. Test přehrál a zachytil 400 ms PCM přes místní audio most. Po odebrání požadovaného výstupu API přehrávání odmítlo a výchozí výstup zůstal nedotčen. Zkouška proběhla bez fyzických zvukových zařízení. [PipeWire](logs/final-pipewire.log).

Chromium ověřilo ovládání audio panelu na šířce 390 px v tmavém motivu a na 1440 px ve světlém motivu. Klávesnicí šlo obnovit stav se zachováním fokusu. Výpadek virtuálního odposlechu zachoval hlavní výstup a zastaralý stav zabránil jeho změně. Prohlížeč v tomto testu dostával řízený stav zařízení. [Protokol](logs/audio-panel-browser.log), [390 px](visual/390-dark-audio.png), [1440 px](visual/1440-light-audio.png).

Integrační zkouška obou balíků prošla od syntetického RSS přes skutečný Qwen a YuE2 na RTX 3070, schválení, playlist a záznam v privátním OBS 33.0.1 až po místní zálohu a obnovu. V záznamu je 7,45 sekundy překryvu testovacího signálu s korelací 0,8575. Obnovený WAV má shodný SHA-256 `9fd19c8ecb9bc1b8547bd3f00e798565fcc7c1926b9fe5c8ce00e7553dc67df2`. Maximální naměřené využití GPU paměti bylo 3116 MiB. [Integrační protokol](logs/final-pipeline.log). Samostatné ověření reconnectu a patnáctiminutového běhu je v [dřívějším protokolu OBS](../2026-11-19-draft-candidate/README.md).

## Texty

Chromium na 390 px ověřilo předání dalšího zdroje ze Zpráv, filtr podle tohoto zdroje a zobrazení hlavní i další revize článku. Historie textu měla 24 revizí a dvě stránky s 20 a 4 řádky. Druhý editor zapsal revizi přes skutečné API. Původní klient zachoval rozepsanou úpravu i při přechodu do Playlistu a návratu. Po výslovné volbě použít uloženou verzi jako základ přesunul fokus do názvu a uložil vlastní text jako nový návrh se stejnými zdrojovými revizemi. [Protokol](logs/texts-revisions-browser.log), [sonda](texts-revisions-browser.cjs).

Skutečná Orca přes AT-SPI a Chromium v privátním Xvfb zaznamenala do výstupu čtečky Historii textu, oznámení konfliktu se zachováním úpravy, tlačítko k převzetí základu i Název textu po přesunu fokusu. Test použil izolovaný profil bez fyzického zvukového výstupu. [Výstup čtečky](logs/texts-orca-focused.log), [pracovní skript](texts-orca-worker.py).

## Generování, Nastavení a Statistiky

Generování našlo starší úlohu přes stránkování a filtr a po výpadku čtení zobrazilo poslední známé řádky bez akce, která vyžaduje čerstvý stav. Odpověď o stornu s cizím ID vedla po jediném zápisu k ověření skutečného stavu z backendu. Ukončení syntetického pracovního procesu změnilo skutečnou úlohu na přerušenou a nový požadavek vznikl až po výslovné volbě opakování. [Fronta](logs/final-music-queue.log), [storno](logs/final-music-cancel.log), [obnova pracovníka](logs/final-music-worker-recovery.log).

Nastavení při šířce 390 px zpřístupnilo všech sedm skupin agentních žádostí klávesnicí. Rozbalení provedlo příslušné požadavky a sbalení zachovalo rozpracovanou volbu i fokus. Zálohy prošly odmítnutím poškozeného archivu, obnovou do nové složky, dohledáním výsledku po reloadu bez opakování zápisu a stránkováním záloh i obnovených složek. Statistiky ukázaly reálné počty a historii z testovací databáze a při chybě správně označily poslední známé hodnoty. [Skupiny](logs/final-settings-groups.log), [zálohy](logs/final-backup_verification.log), [statistiky](logs/final-statistics.log).

V každé ze sedmi skupin prošla alespoň jedna změna od žádosti po výsledek. Fronty, revize, schválení a zamítnutí používaly místní API nebo MCP s dočasnými daty. Test se podle scénáře zaměřil na výpadek odpovědi, neplatné potvrzení, zastaralé revize nebo omezení úložiště prohlížeče. Původní sondy mířily rovnou na skryté skupiny. [Testovací adaptér](prepare-agent-review-probes.py) v dočasné kopii přidal otevření sekce Agentní žádosti a zachoval původní kontroly. [Zprávy](logs/review-agent_feed_update_review.log), [playlist](logs/review-agent_playlist_entry.log), [generování](logs/review-agent_music_start_review.log), [VST3](logs/review-agent_vst3_render_review.log), [OBS](logs/review-agent_obs_scene_create.log), [média](logs/review-agent_visual_delete_review.log), [zálohy](logs/review-agent_backup_cleanup.log).

## Regrese a zbývající ověření

Prošlo 28 frontendových testovacích souborů, [produkční sestavení](logs/frontend-build.log) a [sestavení pro vizuální ověření](logs/frontend-visual-build.log). [Protokol frontendu](logs/final-frontend-tests.log). [Úplná regrese backendu](logs/backend-full.log) proti přesnému zmrazenému zdroji .7 skončila s 2 402 úspěchy, 27 přeskočeními a dvěma varováními za 26 min 26 s. Varování se týkala opakovaného importu při testu vstupního bodu agenta a použití forkpty v testu CLI.

Všech 27 přeskočených případů prošlo po výslovném zapnutí a doplnění testovacích podkladů. Šest zkoušek Flatpaku a čtyři zkoušky zkompilovaného VST3 prošly už při prvním doplňku. Patnáct průběžných VST3 a FFmpeg vyžadovalo krátký dočasný adresář pro unixové sockety. Hostitelský FFmpeg z PATH ukazoval na nefunkční obal, opakování použilo dostupnou funkční místní binárku. [Autentizované MCP](logs/backend-optional-mcp.log), [Flatpak](logs/backend-optional-flatpak-ffmpeg.log), [kompilované VST3](logs/backend-optional-vst3.log), [průběžné VST3](logs/backend-optional-vst3-short-path.log), [FFmpeg Flatpak runtime](logs/backend-optional-ffmpeg-retry.log), [hostitelský FFmpeg](logs/backend-optional-host-ffmpeg-final.log).

Chromium s nativním zoomem 200 % a DPR 2 prošlo všech devět stránek v obou motivech. Při fyzické šířce okna 1440 px měl viewport 720 CSS px, hlavní oblast nepřetekla vodorovně a klávesnicová změna stránky přesunula fokus do hlavní oblasti. [Záznam 18 průchodů](logs/final-chrome-zoom.log).

První pokusy o regresi a Flatpak narazily na vyčerpanou kvótu hostitelského `/tmp`. Přerušený backendový běh se do regrese nepočítá. Flatpak a integrovaný průchod byly zopakovány s privátním dočasným svazkem, přesná regrese backendu používá samostatný dočasný adresář v uživatelském runtime. [Diagnostika prvního startu Flatpaku](logs/flatpak-smoke-seccomp-initial.log).

[24hodinová historie](../2026-11-19-touch-candidate/README.md) byla změřena na .5. Manifesty potvrzují shodu `system_history.py` a `system_metrics.py` mezi .5 a .7. Zbývá fyzický dotyk, sluchové ověření češtiny a hudby, uspání a obnovení na cílovém zařízení, cílová audio zařízení, Windows 11, ověření externích streamovacích služeb s příslušnými účty a otevřené licenční a vydávací podmínky z [inventury](../../plans/2026-11-18-inventura-a-tasky.md). Čtyři navazující grafické karty zůstávají otevřené pro případy uvedené u jejich kritérií.
