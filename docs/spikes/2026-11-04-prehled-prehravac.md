# Přehled: úprava přehrávače podle schváleného směru

NEWSRS-023 a dílčí kontrola NEWSRS-040 · 4. 11. 2026

Přehrávač v Přehledu i Playlistu má výrazné hlavní tlačítko, samostatně popsané ovladače předchozí a další skladby, zastavení, pozice a hlasitosti a barevné posuvníky. Pravidla opakování a přeskakování se rozbalují na vyžádání; jejich zapnutý stav je v souhrnu viditelný i po zavření. Chyba načtení nebo uložení pravidel zůstává viditelná mimo zavřený detail. Na úzké obrazovce dekorativní náhrada obalu ustoupí ovladačům a posuvníky se řadí pod sebe. Přehrávání ani pravidla se touto úpravou sama nespouštějí či nemění.

Snímky níže zachycují **fiktivní data v oddělené databázi**; hardware byl v prohlížeči záměrně označen jako nedostupný a testovací zvuk byl tichý. Nejde o schválení celého rozhraní ani provozní snímek uživatelova počítače:

- [Přehled 1920 × 1080](../design/verification/2026-11-04-prehled-player-1920.png)
- [Přehrávač během testovacího přehrávání](../design/verification/2026-11-04-prehled-player-playing.png)
- [Úzká obrazovka 390 px — tmavý motiv](../design/verification/2026-11-04-prehled-player-390.png)
- [Úzká obrazovka 390 px — světlý motiv](../design/verification/2026-11-04-prehled-player-light-390.png)

Skutečný prohlížeč ověřil přechod klávesnicí od spuštění přes hlasitost k pravidlům, jejich uložení a dostupnost po přepnutí stránky, jména ikonových tlačítek a zachování chybového hlášení při zavřeném detailu. Zkouška ztlumeně přehrála tichý syntetický WAV, pozastavila jej, pokračovala, přešla na předchozí a další skladbu a zastavila přehrávání. Ovladače nepřetékaly při šířce 390 px ani při simulaci zvětšení CSS na 200 %; nejde o zkoušku skutečného zoomu prohlížeče ani celé aplikace. Kontrast textu hlavního tlačítka z vypočtených barev byl přibližně 9,74:1 v tmavém a 4,91:1 ve světlém motivu; nezkoumal se kontrast všech prvků. Totéž funkční ověření prošlo se zdrojovou verzí, rozbaleným DEB a dočasným Flatpakem `.45`. Sestavení rozhraní a dvě související sady pravidel a oprávnění přehrávače prošly. [Výsledky a otisky](evidence/2026-11-04-overview-player.json).

Ověření nepoužilo skutečné uživatelské skladby ani slyšitelný výstup, OBS, stream, systémovou instalaci nebo Windows. Nepokrývá úplnou vizuální shodu, všechny stavy, celou klávesovou navigaci či audit přístupnosti. NEWSRS-023 i NEWSRS-040 zůstávají OPEN.

### 6. 11. 2026 — návrat do skryté karty

Souhrny průběhu tvorby, generování a playlistu při skrytí karty zneplatní dosud načtený stav. Po návratu zobrazují načítání a ihned vyžádají nové údaje; pozdní odpověď staršího požadavku nemá vrátit předchozí stav. Prohlížečová zkouška zdrojové verze zadržela novou odpověď souhrnu tvorby a ověřila, že staré doporučení během čekání zmizelo a po odpovědi se vrátilo. Sestavení rozhraní prošlo. Viditelnost karty byla simulována, nikoli skutečné uspání počítače; samostatně se zde netestovaly všechny souhrny, OBS, balíček ani Windows. NEWSRS-031 zůstává OPEN.

Navazující prohlížečová zkouška použila simulované odpovědi i pro souhrny generování a playlistu: při návratu do karty zmizely předchozí údaje a po uvolnění nových odpovědí se zobrazily nové hodnoty. Další scénář zadržel starší požadavek souhrnu tvorby, vyvolal novou kontrolu a po jejím dokončení uvolnil starou odpověď; stará hodnota novou nepřepsala. Starší požadavek mohl být mezitím zrušen. Šlo o simulovanou viditelnost a odpovědi ve zdrojové aplikaci, nikoli o skutečné uspání, OBS, balík nebo Windows. NEWSRS-031 zůstává OPEN.
