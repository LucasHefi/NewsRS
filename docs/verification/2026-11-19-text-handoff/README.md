# Linux kandidát 20261119.8

Když už byla karta Texty otevřená, nové předání ze Zpráv dříve neobnovilo ověření zdroje pro generování. Ověření se nyní váže ke konkrétnímu předání. Starší odpověď nemůže přepsat výsledek novějšího ověření. Změna hlavní zprávy zachová rozepsaný název a ostatní parametry. Je-li nová hlavní zpráva mezi dalšími zdroji, formulář ji z nich odebere.

## Balíky

| Balík | Soubor | Ověření |
| --- | --- | --- |
| DEB amd64 | [newsrs-prototype_20261119.8_amd64.deb](../../../data/build/newsrs-prototype_20261119.8_amd64.deb) | [První start](logs/deb-smoke.log), [instalace, aktualizace a purge](logs/deb-upgrade.log) |
| Flatpak x86_64 | [newsrs-prototype_20261119.8_x86_64.flatpak](../../../data/build/newsrs-prototype_20261119.8_x86_64.flatpak) | [První start](logs/flatpak-smoke.log), [aktualizace a odebrání](logs/flatpak-upgrade.log) |

Pro ověření souborů spusťte z kořene projektu `sha256sum -c docs/verification/2026-11-19-text-handoff/packages.sha256`. Testovací instalace proběhly v oddělených profilech. DEB použil čerstvý kořen dpkg s evidencí závislostí z hostitele a náběh z rozbaleného balíku. Flatpak použil vlastní úložiště a databázi. Při odebrání obou balíků testovací data zůstala zachovaná. [Instalační postup a konfigurace audio mostu](../2026-11-19-model-storage/README.md).

## Akceptace Textů

- Chromium na 390 px se soubory z přesného DEB .8 ručně vytvořilo text z hlavní a další zprávy, ověřilo obě uložené revize a provedlo dvě po sobě jdoucí předání ze Zpráv. Druhé předání po potvrzení zachovalo název rozepsaného AI návrhu, změnilo hlavní zdroj a odstranilo jeho duplikát z dalších zdrojů. Prohlížeč prošel hledání podle názvu, filtrování podle stavu a dalšího zdroje, historii 24 revizí a střet se souběžnou úpravou. Přesun fokusu po volbě uloženého základu a vytvoření nového návrhu zachovaly oba původní zdroje. Po další revizi zdrojového článku schválení odmítlo API i UI. [Protokol z DEB](logs/deb-texts-browser.log).
- Chromium při 390 i 1440 px ověřilo odchod během editace, odchod na Playlist během schvalování se ztracenou odpovědí a dohledání původního zápisu po návratu a reloadu. Vytvoření, editace a schválení měly každý právě jeden zápis. Nedostupné potvrzení zachovalo blokování zápisu. Po potvrzení se klávesnicový fokus vrátil do knihovny. [390 px](logs/texts-mutation-390.log), [1440 px](logs/texts-mutation-1440.log).
- V obou motivech jsou záznamy čekání na potvrzení [390 px tmavý](visual/390/texty-ceka-na-potvrzeni-tmavy.png), [390 px světlý](visual/390/texty-ceka-na-potvrzeni-svetly.png), [1440 px tmavý](visual/1440/texty-ceka-na-potvrzeni-tmavy.png), [1440 px světlý](visual/1440/texty-ceka-na-potvrzeni-svetly.png).
- Izolovaná Orca na .8 ohlásila historii, konflikt, volbu uloženého základu a Název textu po přechodu fokusu v [cíleném průchodu](logs/texts-orca-history.log). V delším průchodu po opakovaném předání se ověřily další kroky přístupu a ohlášení konfliktu. [Delší průchod](logs/texts-orca.log).
- V samostatné zkoušce místní Qwen zachoval fakt ze syntetického RSS a ignoroval pokyn vložený do dalšího zdroje. U údaje, který v podkladu chyběl, uvedl, že údaj nebyl zjištěn, a nevymyslel částku. Přidal vlastní vysvětlení, takže zkouška přesného jednoslovného formátu skončila neúspěchem. Výsledek platí pro dva použité vstupy a patří do evidence NEWSRS-017. [Výstup z modelu](logs/local-text-boundary.log).

## Rozsah regrese

- [Zmrazené zdroje](source.sha256), [otisky balíků](packages.sha256) a [shoda backendu](logs/backend-equivalence.log). Změna mezi .7 a .8 zahrnuje tři komponenty frontendu. Backend a jeho testy mají stejné otisky. Úplný běh .7 měl 2 402 úspěchů, 27 přeskočených případů a dvě varování. Všech 27 případů prošlo v samostatných opt-in bězích. [Přesný popis regrese a důkazy](../2026-11-19-model-storage/README.md#regrese-a-zbývající-ověření).
- Na .8 prošlo všech 28 frontendových testovacích souborů, [produkční sestavení](logs/frontend-build.log) a [vizuální sestavení](logs/frontend-visual-build.log). [Protokol testů](logs/frontend-tests.log).
- Vedle Textů přečetla Orca v privátní relaci .8 název skupiny Nastavení a název jejího podmíněného panelu. [Protokol Nastavení](logs/settings-orca.log). Dřívější [24hodinová historie](../2026-11-19-touch-candidate/README.md) platí pro .5. Příslušné moduly jsou podle manifestů mezi .5 a .8 shodné.

## Místní integrace a dostupnost

Z přesného Flatpaku .8 s hostitelským procesem z DEB .8 prošel syntetický RSS přes skutečné Qwen a YuE2 na RTX 3070 do playlistu, HLS a privátního OBS 33.0.1. Průchod ověřil místní start a stop ve webovém ovládání Streamu, odpovídající segment HLS a uzavření dříve dostupného audia po odvolání zdroje. Záznam z privátního RTMP měl 7,5 s překryvu zvuku s korelací 0,8986. Obnova vytvořená z běžícího Flatpaku zachovala zdroj, playlist a WAV s otiskem `099a371ead8586b6b0467bbedb63ff080dc44dc7452abac71a6b3144502f04a4`. Vrchol využití GPU byl 3126 MiB. [Integrační protokol](logs/pipeline.log).

Při nativním zoomu 200 % prošlo všech devět obrazovek v obou motivech se správným přesunem klávesnicového fokusu a bez vodorovného přetečení hlavní oblasti. Nastavení zachovalo rozpracovanou volbu po přechodu na Přehled a zpět. Na 390 px při sníženém pohybu měl text chybového hlášení vypočtený kontrast 8,48 ku 1 v tmavém motivu a 6,41 ku 1 ve světlém motivu. [Zoom](logs/chrome-zoom.log), [nastavení](logs/settings-groups-navigation.log), [kontrast a snížený pohyb](logs/settings-contrast.log).

Statistiky při 390 px v tmavém motivu a na 1440 px ve světlém motivu vykreslily tři oddělené úseky CPU. Přístupný název grafu vysvětlil mezery, text uvedl čas poslední známé hodnoty a rozpětí vzorků. Po chybě zůstaly dostupné poslední načtené hodnoty a po návratu spojení označení chyby zmizelo. K ověření zobrazení používal tento scénář řízená data. [Protokol](logs/statistics-history.log), [390 px](visual/statistics-390-dark.png), [1440 px](visual/statistics-1440-light.png).

V Generování neplatná hodnota v zavřené sekci pokročilých parametrů otevřela formulář a přesunula fokus do pole. Po opravě prošlo skutečné místní zařazení s jednorázovým stylem. Po stornu zmizel řádek z filtru čekajících a zůstal v historii zrušených. Náhled knihovny pozastavil přehrávání playlistu. Pokračování playlistu navázalo na uloženou pozici a pozastavilo náhled. Orca ohlásila volby stylu a sady i výsledek při nejistém zápisu. Prohlížeč ověřil oba motivy. [Validace a sady](logs/music-set-validation.log), [fronta](logs/music_queue_visibility.log), [sdílený přehrávač](logs/music-preview.log), [Orca](logs/music-orca.log).

Ve Streamu ohlásila Orca odpojení odposlechu a akci obnovení stavu. V Modelech ohlásila kapacitní chybu a tlačítko k pokračování. Modelový test používal vlastní syntetické podklady. [Stream](logs/stream-orca.log), [Modely](logs/models-orca.log), [matice obsluhy a oprávnění](../../design/matice-ui-api-mcp.md).

## Převzetí a zbývající brány

V Obsidianu byly pro Linux převzaty čtyři grafické karty Texty, Generování, Stream a Modely a Statistiky a Nastavení. Úplná regrese, 24hodinové měření, snímky a dlouhý test OBS mají vlastní protokoly v [repozitářové inventuře](../../plans/2026-11-18-inventura-a-tasky.md).

| Zbývající ověření | Podmínka a ověřovací krok |
| --- | --- |
| Fyzický dotyk, poslech, audio zařízení a uspání | Ověřit přesun v playlistu prstem, poslechnout český text a skladbu, vyzkoušet cílové reproduktory a odposlech a potvrdit stavy přehrávače, metrik a OBS po skutečném probuzení. |
| Windows 11 | V cílovém prostředí ověřit instalaci, aktualizaci, odebrání, mikrofon a další zvuková zařízení, přehrávání, GPU, OBS a přístupnost podle otevřených karet. |
| Externí streamovací služby | Dodat účty, oprávnění a schválený způsob vyhrazené zkoušky pro YouTube, Twitch a Kick. Ověřit příjem, ukončení a obnovu po výpadku. |
| Externí modely, enginy, SDK, pluginy a média | Doložit práva pro konkrétní distribuci a použití, schválit doplňkové síťové zkoušky potřebné pro otevřené modelové karty. |
| Distribuce a výměna stávající instalace | Před výměnou instalace nebo zveřejněním schválit konkrétní balíky, doplnit vydávací podklady a určit příjemce. |

Na stanici zůstala instalovaná verze `0.0.0~prototype20261119.9300`. .8 je místní interní kandidát.
