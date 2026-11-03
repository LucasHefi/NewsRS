# Pravidla playlistu a ochrana pokusů s OBS

## Přidání z knihovny — 3. 11. 2026

U schválené skladby s aktuálním zdrojem a textem a dostupným souborem přibylo tlačítko Přidat do playlistu. Při kliknutí se nejprve načte aktuální stav playlistu; pokud už položku obsahuje, zobrazí se informace bez dalšího zápisu. Jinak se odešle stávající požadavek s načtenou revizí. Server znovu ověří aktuální schválení, všechny zdroje a integritu souboru a při souběžné změně playlistu požadavek odmítne. Při nejisté odpovědi se žádost sama neopakuje a rozhraní žádá o kontrolu playlistu. Oprávnění a dosavadní pravidla se tím neobcházejí.

V místním prohlížeči s oddělenou databází a fiktivním WAV prošlo schválení návrhu, přidání přímo z knihovny, opakované kliknutí s oznámením existující skladby a zobrazení jediné položky v playlistu. Sestavení UI, 10 souvisejících backendových testů a 6 testů pravidel přehrávání prošlo. Nové místní DEB a Flatpak prototypy obsahují stejné sestavené rozhraní a prošly samostatným testem obsahu a spuštění s umělými daty. Dialogy a prohlížeč se při testu balíčků simulovaly, systémová instalace ani OBS nebo Windows se netestovaly. [Evidence](evidence/2026-11-03-library-playlist.json); NEWSRS-022 a 023 zůstávají OPEN.

NEWSRS-023 je dále **OPEN**. Přehrávač v prohlížeči má dvě volitelná pravidla: opakování playlistu a přeskočení položky, která při kontrole již nemá platné schválení, text, zdroj nebo soubor. Výchozí stav má obě volby vypnuté; od databázové revize 0028 se uživatelská změna trvale ukládá a ovlivní další výběr. Zkouší se vždy jen aktuální pořadí a nejvýše jeden průchod, včetně současné skladby při opakování. Pokud jsou všechny uvažované položky neplatné, přehrávání se zastaví s vysvětlením; prázdný playlist se zastaví také.

Před použitím každé další položky zůstává kontrola schválení a souboru na serveru. Přeskočí se jen známá neplatnost z načteného seznamu nebo odpovědi 404/409 při kontrole. Síťová chyba, jiná chyba serveru či chyba samotného přehrávání způsobí zastavení; po úspěšné kontrole se stav může ještě změnit a audio přehrávač může část obsahu přednačíst. Novější průběžná kontrola za přehrávání je popsána níže. Pokud prohlížeč zakáže automatické spuštění, vyžádá se přehrání tlačítkem. Opakování lze také kdykoli vypnout. Při prázdném playlistu a chybě se zatím nehraje náhradní zvuk ani ticho pro vysílání.

## Průběžná kontrola přehrávané skladby — 3. 11. 2026

Při obnovování oprávnění k přehrávání server nově kontroluje, zda hlášená položka zůstává v playlistu, zda je schválená skladba i aktuální text a zdroje a zda existuje běžný soubor očekávané velikosti. Při zjištěné neplatnosti klient přehrávání zastaví; změna se standardně zjistí při nejbližší kontrole přibližně po pěti sekundách. Odebrání staré položky ve chvíli přechodu nebo pauzy nesmí zbytečně zastavit nově hlášenou položku: při změně požadovaného stavu klient znovu ohlásí aktuální stav. Při chybě spojení se zastaví z důvodu nedostupné kontroly. Před pokračováním po pauze přehrávač znovu žádá o úplnou kontrolu souboru a schválení.

Průběžná kontrola nedělá každých pět sekund nový výpočet otisku souboru, a proto nezachytí každou změnu obsahu stejné velikosti. Nejde o okamžité ani garantované odvolání už přednačtených dat: časovače se mohou zdržet, karta být uspána a další klienti nejsou řízeni tímto přehrávačem. M3U, samostatný poslech v knihovně a jiné externí přehrávače nejsou pokryty. Detekci změny aktuálního znění či rozhodnutí omezuje to, co už je uložené v NewsRS; neověřuje se průběžně původní web.

V prohlížeči nad dočasnou databází se dvěma tichými dvouminutovými WAV se přehrávaná skladba po zrušení schválení zastavila, stále platná pozastavená skladba pokračovala a po zrušení schválení během pauzy se další pokračování odmítlo. Automatické testy ověřují také změnu zdroje a textu, odebrání položky, chybějící soubor a souběh starého hlášení s pauzou či změnou skladby. Skutečný stream, OBS a Windows se nezkoušely; NEWSRS-023 zůstává OPEN.

## Uložení pravidel — 3. 11. 2026

Obě pravidla se ukládají do databáze knihovny; nová i převedená databáze začíná s oběma volbami vypnutými. Změna se projeví až po potvrzeném zápisu a uplatní se při dalším výběru skladby. Otevřené jiné okno si nastavení samo neobnovuje: použijte **Načíst pravidla znovu**. Každý zápis obsahuje číslo načtené verze; souběžnou změnu jiného okna server odmítne místo jejího přepsání. Při neúspěšném zápisu nebo nejasné odpovědi se zobrazí chyba a další změna vyžaduje nové načtení. Přehrávač do té doby používá poslední načtená pravidla, případně výchozí vypnuté volby, pokud se načíst nepodařilo.

Při vypnutí či restartu se neukládá aktuální skladba, pozice, hlasitost ani oprávnění k přehrávání a zvuk se sám nespouští. Pravidla platí pro prohlížečový přehrávač NewsRS, nikoli pro nezávislý M3U nebo jiný přehrávač. Jsou součástí běžné zálohy databáze. Převod starší podporované databáze nebo zálohy vytvoří bezpečné výchozí hodnoty; pokus o downgrade, který by uložená pravidla odstranil, se odmítne. Před převodem stávající databáze postupujte podle [potvrzené aktualizace](2026-11-03-desktop-upgrade.md).

Na dočasných datech se ověřila validace, souběžný zápis, zachování při záloze a obnově, aktualizace předchozího schématu i odmítnutí chybějící tabulky. Ve dvou kartách prohlížeče prošlo odmítnutí zastaralé změny a nové načtení. Samostatná zkouška aplikaci vypnula a znovu spustila s jiným místním portem: nastavení zůstalo zachováno a přehrávání se nespustilo. Výsledky a omezení jsou v [evidenci](evidence/2026-11-03-playlist-saved-rules.json). Nejde o obnovu vysílání po pádu nebo provozní plánování; NEWSRS-023 zůstává OPEN.

Playlist se nesynchronizuje s externím M3U přehrávačem ani s OBS. Web Locks brání souběhu mezi kartami stejného profilu a navíc místní aplikace koordinuje spolupracující přehrávače přes společnou databázi; externí klienti a jednotlivé poslechy v knihovně do toho nespadají. Samotné přehrávání se po restartu neobnovuje automaticky. Automatické rozvrhování, celosystémový zámek a úplná obnova po restartu zůstávají otevřené.

## Kontroly

Na oddělené testovací databázi a dvou umělých tichých WAV se v prohlížeči s hlasitostí nastavenou na nulu ověřilo výchozí zastavení u neschválené položky, zapnuté přeskočení na platnou skladbu, její opakované načítání i ruční zastavení. Další zkouška změnila jediný bajt první schválené testovací skladby bez změny velikosti; kontrola integrity ji odmítla a zapnuté pravidlo přešlo na druhou. Pět automatických testů pravidel kontroluje pořadí, vypnuté a zapnuté přeskočení, omezený průchod, chybu spojení, zastavení a prohlížečem pozastavené spuštění. Backendová sada má 179 úspěšných testů; sestavení rozhraní i šest dosavadních testů sledování OBS prošly.

Po dříve zaznamenaném nedostatečně izolovaném OBS testu se navíc zastavily přímé vstupní body tří starších spouštěcích sond; stará websocketová sonda odmítá požadavky na změnu scén, filtrů nebo záznam. Dva automatické testy potvrzují odmítnutí dříve, než sondy spustí proces nebo navážou spojení. Historický kód zůstává jako reference, nejde o ověření bezpečné izolace OBS. Viz `2026-11-02-integrace.md`. Skutečné OBS, stream, Flatpak a Windows se v této zkoušce nespouštěly.


## Koordinace přehrávačů přes databázi — 3. 11. 2026

Před spuštěním skladby přehrávač získá výhradní 20sekundové oprávnění ve společné SQLite databázi a přibližně každých pět sekund je obnovuje. Souběžné žádosti jsou transakčně oddělené; ztracené či prošlé oprávnění nelze prodloužit ani jím uvolnit nového vlastníka. Při selhání obnovy aplikace pozastaví audio a odstraní jeho zdroj. Běžné zastavení požádá o uvolnění; při výpadku se zámek uvolní vypršením. Pouze hash náhodného tokenu se ukládá do databáze; token zůstává v paměti přehrávače a neukládá se do zálohy. Obnova zálohy začíná bez aktivního oprávnění; migrace podporuje předchozí schéma 0016 a vyjmenované starší verze.

Zkoušky s dočasnými databázemi ověřily současné žádosti, expiraci, odmítnutí starého tokenu i zálohu a obnovu. V prohlížeči hrála umělá tichá skladba, další nezávislý místní klient byl odmítnut a po odebrání testovacího oprávnění se přehrávání zastavilo. Jde o spolupracující přehrávače NewsRS nad stejnou databází, ne o systémový zámek audia. Externí M3U, samostatné poslechy v knihovně a jiná databáze jej obcházejí. Oprávnění závisí na systémových hodinách a JavaScriptových časovačích; dlouhé uspání či pozastavení karty může dovolit vypršení, zatímco již načtené audio ještě hraje. Během výpadku sítě se může token získaný po ztracené odpovědi uvolnit až expirací. Proto toto opatření nedokazuje absolutní zamezení souběhu, zejména při uspání, změně hodin nebo pádu. OBS a Windows nebyly ověřeny.


## Spuštění od zvolené skladby a posun — 3. 11. 2026

Je-li přehrávač zastavený, lze v playlistu spustit přehrávání od libovolné zobrazené platné položky. Před spuštěním se získá stejné oprávnění a načte aktuální playlist; položka se vyhledá podle identifikátoru, takže přesunutí mezitím nezmění její výběr. Pokud byla odebrána, přehrávání se zastaví s vysvětlením. Po ní pokračuje pořadí stejně jako při běžném přehrávání; volitelné opakování a přeskočení neplatných položek se řídí existujícími pravidly, nejvýše jedním průchodem. Položky vyžadující kontrolu mají přímé spuštění vypnuté; před zvukem se znovu kontroluje aktuální stav a integrita. Je-li přehrávač aktivní, musí se před volbou jiného začátku zastavit.

Posuvník umožňuje změnit čas v načteném zvuku, včetně pozastaveného přehrávání; bez známé délky nebo při přípravě je vypnutý. Nejde o střih zvuku ani o nastavení externího M3U. Na Linuxu s místním prohlížečem a oddělenou databází byly pomocí tří tichých 30s WAV ověřeny spuštění od druhé položky, posun na 15 s, pokračování třetí položkou a zastavení. Testy pravidel dále ověřují výběr, jednorázové obtočení a neplatné indexy. Skutečné OBS, Windows, zotavení po restartu a úplné zabránění souběžnému přehrávání zůstávají otevřené; NEWSRS-023 zůstává OPEN.


## Předchozí skladba — 3. 11. 2026

Přehrávač na Přehledu i v části Playlist nabízí tlačítko **Předchozí skladba**. Vybere položku podle právě načteného aktuálního pořadí, nikoli podle samostatné historie poslechu. U první položky bez opakování ji přehraje znovu od začátku; s opakováním přejde na poslední. Stejně jako **Další skladba** spustí vybranou položku i z pozastaveného stavu. Jestliže aktuální položka mezitím z playlistu zmizela, přehrávání se zastaví.

Předchozí položky procházejí stejnou kontrolou schválení, zdroje, textu a souboru jako při přehrání vpřed. Výchozí chování je zastavit se na položce vyžadující kontrolu; výslovně zapnuté přeskočení ji přeskočí zpět a vypíše počet. Při opakování se kontroluje nejvýše jeden průchod, síťová chyba se nepřeskakuje a zrušený požadavek nesmí spustit další položku. Jde o ovládání místního přehrávače, nikoli externího M3U nebo OBS.

V prohlížeči s dočasnou databází a třemi tichými skladbami prošel návrat z druhé na první, opakování první od začátku, přechod z první na poslední při opakování, návrat z pauzy a také přeskakování či zastavení u záměrně zamítnuté skladby. Devět testů pravidel a devět testů oprávnění přehrávače prošlo; sestavení rozhraní a základní oddělené kontroly místních balíků prošly. Test balíků ověřil totožné rozhraní, nikoli jeho ovládání ve skutečně nainstalované aplikaci. OBS, stream a Windows nebyly touto změnou ověřeny. [Evidence](evidence/2026-11-03-playlist-previous.json); NEWSRS-022 a 023 zůstávají OPEN.

Nové neinstalované prototypy jsou `data/build/newsrs-prototype_20261103.33_amd64.deb` (SHA-256 `dbb0de07c046663cf604b0ffe1ed8acedef139306933ffd10f06badde03ed845`) a `data/build/newsrs-prototype_20261103.31_x86_64.flatpak` (SHA-256 `3c08bd236b9519974095fe359796dd3f04557b4de534e1b8827a5addf5bd90be`).
