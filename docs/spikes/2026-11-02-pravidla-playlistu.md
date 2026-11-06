# Pravidla playlistu a ochrana pokusů s OBS

## Přidání z knihovny — 3. 11. 2026

U schválené skladby s aktuálním zdrojem a textem a dostupným souborem přibylo tlačítko Přidat do playlistu. Při kliknutí se nejprve načte aktuální stav playlistu; pokud už položku obsahuje, zobrazí se informace bez dalšího zápisu. Jinak se odešle stávající požadavek s načtenou revizí. Server znovu ověří aktuální schválení, všechny zdroje a integritu souboru a při souběžné změně playlistu požadavek odmítne. Při nejisté odpovědi se žádost sama neopakuje a rozhraní žádá o kontrolu playlistu. Oprávnění a dosavadní pravidla se tím neobcházejí.

V místním prohlížeči s oddělenou databází a fiktivním WAV prošlo schválení návrhu, přidání přímo z knihovny, opakované kliknutí s oznámením existující skladby a zobrazení jediné položky v playlistu. Sestavení UI, 10 souvisejících backendových testů a 6 testů pravidel přehrávání prošlo. Nové místní DEB a Flatpak prototypy obsahují stejné sestavené rozhraní a prošly samostatným testem obsahu a spuštění s umělými daty. Dialogy a prohlížeč se při testu balíčků simulovaly, systémová instalace ani OBS nebo Windows se netestovaly. [Evidence](evidence/2026-11-03-library-playlist.json); NEWSRS-022 a 023 zůstávají OPEN.

NEWSRS-023 je dále **OPEN**. Přehrávač v prohlížeči má dvě volitelná pravidla: opakování playlistu a přeskočení položky, která při kontrole již nemá platné schválení, text, zdroj nebo soubor. Výchozí stav má obě volby vypnuté; od databázové revize 0028 se uživatelská změna trvale ukládá a ovlivní další výběr. Zkouší se vždy jen aktuální pořadí a nejvýše jeden průchod, včetně současné skladby při opakování. Pokud jsou všechny uvažované položky neplatné, přehrávání se zastaví s vysvětlením; prázdný playlist se zastaví také.

Před použitím každé další položky zůstává kontrola schválení a souboru na serveru. Přeskočí se jen známá neplatnost z načteného seznamu nebo odpovědi 404/409 při kontrole. Síťová chyba, jiná chyba serveru či chyba samotného přehrávání způsobí zastavení; po úspěšné kontrole se stav může ještě změnit a audio přehrávač může část obsahu přednačíst. Novější průběžná kontrola za přehrávání je popsána níže. Pokud prohlížeč zakáže automatické spuštění, vyžádá se přehrání tlačítkem. Opakování lze také kdykoli vypnout. Místní prohlížečový přehrávač se při prázdném playlistu zastaví; později doplněný samostatný průběžný most pro OBS během čekání připravuje ticho, jak popisuje [jeho dokumentace](2026-11-02-agent-audio-api.md).

### 6. 11. 2026 — souhrnná délka playlistu

Playlist zobrazuje počet všech položek, součet jejich evidované délky pro jeden průchod a počet položek vyžadujících kontrolu. Celkový čas zahrnuje i neaktuální položky, nepočítá opakování ani přestávky a není odhadem zbývajícího vysílání. Při výpadku průběžné kontroly jsou údaje označeny jako poslední známé. Prohlížeč s dočasnými daty ověřil prázdný a jednopoložkový playlist, simulovanou neplatnou položku, výpadek a zotavení; sestavení prošlo. OBS, reálné vysílání, Windows a balíky touto změnou ověřeny nebyly. NEWSRS-023 zůstává OPEN.

## Průběžná kontrola přehrávané skladby — 3. 11. 2026

Při obnovování oprávnění k přehrávání server nově kontroluje, zda hlášená položka zůstává v playlistu, zda je schválená skladba i aktuální text a zdroje a zda existuje běžný soubor očekávané velikosti. Při zjištěné neplatnosti klient přehrávání zastaví; změna se standardně zjistí při nejbližší kontrole přibližně po pěti sekundách. Odebrání staré položky ve chvíli přechodu nebo pauzy nesmí zbytečně zastavit nově hlášenou položku: při změně požadovaného stavu klient znovu ohlásí aktuální stav. Při chybě spojení se zastaví z důvodu nedostupné kontroly. Před pokračováním po pauze přehrávač znovu žádá o úplnou kontrolu souboru a schválení.

Průběžná kontrola nedělá každých pět sekund nový výpočet otisku souboru, a proto nezachytí každou změnu obsahu stejné velikosti. Nejde o okamžité ani garantované odvolání už přednačtených dat: časovače se mohou zdržet, karta být uspána a další klienti nejsou řízeni tímto přehrávačem. M3U, samostatný poslech v knihovně a jiné externí přehrávače nejsou pokryty. Detekci změny aktuálního znění či rozhodnutí omezuje to, co už je uložené v NewsRS; neověřuje se průběžně původní web.

V prohlížeči nad dočasnou databází se dvěma tichými dvouminutovými WAV se přehrávaná skladba po zrušení schválení zastavila, stále platná pozastavená skladba pokračovala a po zrušení schválení během pauzy se další pokračování odmítlo. Automatické testy ověřují také změnu zdroje a textu, odebrání položky, chybějící soubor a souběh starého hlášení s pauzou či změnou skladby. Skutečný stream, OBS a Windows se nezkoušely; NEWSRS-023 zůstává OPEN.

## Uložení pravidel — 3. 11. 2026

Obě pravidla se ukládají do databáze knihovny; nová i převedená databáze začíná s oběma volbami vypnutými. Změna se projeví až po potvrzeném zápisu a uplatní se při dalším výběru skladby. Otevřené jiné okno si nastavení samo neobnovuje: použijte **Načíst pravidla znovu**. Každý zápis obsahuje číslo načtené verze; souběžnou změnu jiného okna server odmítne místo jejího přepsání. Při neúspěšném zápisu nebo nejasné odpovědi se zobrazí chyba a další změna vyžaduje nové načtení. Přehrávač do té doby používá poslední načtená pravidla, případně výchozí vypnuté volby, pokud se načíst nepodařilo.

Při vypnutí či restartu se neukládá aktuální skladba, pozice, hlasitost ani oprávnění k přehrávání a zvuk se sám nespouští. Pravidla platí pro prohlížečový přehrávač NewsRS, nikoli pro nezávislý M3U nebo jiný přehrávač. Jsou součástí běžné zálohy databáze. Převod starší podporované databáze nebo zálohy vytvoří bezpečné výchozí hodnoty; pokus o downgrade, který by uložená pravidla odstranil, se odmítne. Před převodem stávající databáze postupujte podle [potvrzené aktualizace](2026-11-03-desktop-upgrade.md).

Na dočasných datech se ověřila validace, souběžný zápis, zachování při záloze a obnově, aktualizace předchozího schématu i odmítnutí chybějící tabulky. Ve dvou kartách prohlížeče prošlo odmítnutí zastaralé změny a nové načtení. Samostatná zkouška aplikaci vypnula a znovu spustila s jiným místním portem: nastavení zůstalo zachováno a přehrávání se nespustilo. Výsledky a omezení jsou v [evidenci](evidence/2026-11-03-playlist-saved-rules.json). Nejde o obnovu vysílání po pádu nebo provozní plánování; NEWSRS-023 zůstává OPEN.

### 6. 11. 2026 — připravené položky playlistu

Playlist vedle délky všech položek zobrazuje počet a evidovanou délku položek, které byly při poslední kontrole schválené a měly dostupný soubor i aktuální text a zdroj. U ostatních vypisuje konkrétní nevyhovující podmínky. Jde o součet celé nabídky, nikoli zbývající čas ani záruku souvislého přehrávání; přehrávač se podle nastavení může zastavit před neplatnou položkou a stav se mezi kontrolami může změnit.

Sestavení UI a prohlížečový scénář se syntetickými daty a skutečným místním API prošly pro prázdný, připravený, neplatný i smíšený seznam a návrat po obnovení. Označení problémů a jeden ze smíšených seznamů poskytla simulovaná odpověď; kontrola neprokazuje fyzické audio, OBS, Windows ani instalační balíky. NEWSRS-023 zůstává OPEN.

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


## Volitelné přidávání po schválení — 3. 11. 2026

V Playlistu lze zapnout pravidlo, které při novém přechodu skladby do stavu „schváleno“ přidá skladbu na konec playlistu. Výchozí i migrovaný stav je vypnutý; pravidlo neschvaluje skladby ani nespouští přehrávání, nedoplňuje starší schválené skladby a již odebranou skladbu znovu nepřidá při opakovaném potvrzení téhož schváleného stavu. Pokud už skladba v playlistu je, nevznikne duplicita. Při přechodu ze zamítnutého stavu k novému schválení se pravidlo posuzuje znovu.

Schválení před zápisem kontroluje aktuálnost textu a zdrojů a integritu souboru. Rozhodnutí, přidání položky, změna verze playlistu a událost historie se ukládají v jedné databázové transakci. Historie označuje přidání provedené pravidlem; nejde o bezpečnostní audit ani identitu vykonavatele. Současná schválení se řadí podle pořadí dokončení transakcí. Při naplnění limitu 1 000 položek zůstane skladba schválená, ale nepřidá se a rozhraní to oznámí. Změněné schválení či zdroj stávající položku automaticky nemaže; před přehráním se ověřuje znovu.

Pravidlo se ukládá spolu s ostatními pravidly a obsahuje ho záloha. Starší klient, který novou položku při ukládání nezná, zachová její poslední hodnotu. Změny z jiného otevřeného okna je třeba znovu načíst; při souběhu se zastaralé uložení odmítá. Už spuštěný přehrávač používá aktuální pořadí při výběru další skladby, avšak přidání samo nespustí zastavený přehrávač. Externí M3U a již připravený zdroj OBS mohou pracovat se starým seznamem a pravidlo s nimi samo nesynchronizuje pořadí. Migrace databáze 0030 se před použitím stávajících dat nabídne se zálohou. Úplná automatika, bezpečná záložní scéna, Windows a provoz na platformních účtech zůstávají otevřené.

Ověření v prohlížeči na oddělených datech pokrylo zapnutí pravidla, schválení syntetické skladby, zobrazení playlistu a události v historii. Backendová sada prošla se 736 úspěšnými a 8 přeskočenými testy; dodatečně prošlo sedm cílených testů včetně souběhu, plného playlistu, obnovení nastavení a rollbacku při simulované chybě. Testy přehrávacích pravidel měly 9 a oprávnění přehrávače 10 úspěchů. Na dočasných datech prošla aktualizace databáze 0029 → 0030 z předchozího DEB do nového DEB i Flatpaku včetně odmítnutí, zálohy a zachování dřívější volby opakování; instalační dialogy a prohlížeč při balíčkové zkoušce byly simulované. [Evidence](evidence/2026-11-03-playlist-auto-approval.json).

## Vyhledání schválené skladby při sestavování playlistu — 4. 11. 2026

V části Playlist lze před ručním přidáním hledat mezi aktuálně schválenými skladbami podle uloženého názvu skladby, původní zprávy, zdroje nebo modelu. Filtr schválení a hledání se uplatní před stránkováním po 100; `%` a `_` se berou doslova a diakritika je významná. Rozhraní ukazuje skutečně použité hledání i před jeho opětovným odesláním. Změna hledání nebo stránky zruší dosavadní výběr. Položky již v playlistu a skladby se zjištěným chybějícím souborem nebo neaktuálním textem či zdrojem se ve výběru nenabízejí, ale mohou zabírat místa na stránce. Souběžné změny mohou posouvat skladby mezi stránkami.

Přidání nadále odešle revizi playlistu a server znovu ověří schválení, zdroje a integritu audia. Při neúspěchu změny se dosavadní výběr a načtená data vyřadí a rozhraní žádá o obnovení; při ztrátě odpovědi nebo vypršení limitu se příkaz automaticky neopakuje a výsledek je nutné nejdříve zkontrolovat. Neúspěšné načtení knihovny nebo playlistu neoznačí playlist za prázdný a nedovolí pokračovat se zastaralým výběrem.

Skutečný prohlížeč nad oddělenou knihovnou s 102 schválenými a 105 neschválenými fiktivními skladbami ověřil vyhledání starší skladby, stránkování, českou diakritiku a doslovné `%_`, odvolání a opětovné schválení, přidání, výpadek načtení i české hlášení neplatné odpovědi. Při simulované ztrátě odpovědi po skutečném testovacím zápisu ověřil jednu uloženou položku a opětovné načtení bez automatického opakování. Stejný scénář prošel ve zdrojové verzi, rozbaleném DEB a dočasném Flatpaku `.42`; prvky formuláře se vešly do šířky 390 px. Prošlo 22 souvisejících backendových testů, sestavení rozhraní a testy pravidel playlistu a oprávnění přehrávače. [Evidence](evidence/2026-11-04-playlist-search.json).

Zkouška nepoužila skutečná uživatelská data, audio zařízení, OBS, vysílání, systémovou instalaci ani Windows. Samotný seznam dostupnost a práva neprokazuje; důkladné kontroly při přidání a přehrávání zůstávají rozhodující. NEWSRS-023 zůstává OPEN.

## Zastavený čas místního přehrávače — 4. 11. 2026

Ve viditelné kartě se při běžícím místním přehrávači přibližně po pěti sekundách kontroluje postup času zvukového prvku. Pokud se během alespoň 20 sekund spolehlivých kontrol neposune, přehrávání se zastaví, uvolní přehrávací oprávnění a zobrazí důvod. Přehrávač sám nepřeskakuje ani znovu nespouští skladbu; uživatel jej může po kontrole spustit znovu. Pauza, skrytá karta, změna pozice, nepoužitelný údaj nebo výrazně opožděný časovač sledování resetují, aby samy nezpůsobily falešnou detekci.

Nejde o měření slyšitelného zvuku: běžící čas může doprovázet ticho nebo chybný výstup. Tato kontrola času nezahrnuje skrytou kartu, zaseknutí před zahájením přehrávání, samostatný zvukový most ani OBS. Prohlížečové zkoušky zdrojové verze, rozbaleného DEB a dočasného Flatpaku `.86` použily tichou fiktivní skladbu a uměle zastavenou hodnotu času; ověřily zastavení, uvolnění oprávnění a následné nové spuštění. Samostatné testy ověřily také běžný postup, pauzu, skrytí, posun a opožděné časovače. Nešlo o skutečný zvukový výpadek, poslech, systémovou instalaci, OBS ani Windows. [Strojová evidence](evidence/2026-11-04-playback-watchdog.json); NEWSRS-022 a 023 zůstávají otevřené.

### Příliš dlouhá příprava přehrávání

Příprava spuštění, přechodu na další či předchozí skladbu nebo pokračování po pauze se při trvání přibližně 20 sekund zastaví s upozorněním. Přehrávač zruší vlastní síťové požadavky, ukončí čekání na odpověď zvukového prvku a pokusí se uvolnit místní i serverové oprávnění; skladbu automaticky nepřeskakuje. Pozdější odpověď starého požadavku nesmí měnit nově spuštěné přehrávání. Při chybě spojení se serverové oprávnění nemusí uvolnit ihned a může zůstat obsazené do vypršení. Časovač závisí na běhu prohlížeče, při uspání či omezení karty proto může zasáhnout později.

Samostatné prohlížečové testy se skutečným backendem a tichou fiktivní skladbou uměle zadržely odpověď kontroly souboru a odpověď prvku `play`, včetně pokračování po pauze. Ověřily ukončení, uvolnění oprávnění, nové spuštění a ignorování opožděné odpovědi starého požadavku. Scénáře prošly ve zdrojové verzi, rozbaleném DEB a dočasném Flatpaku `.87`. První rozšířený zdrojový test nedočkal očekávané odpovědi; následně byla v testu zpřesněna kontrola načtení pravidel a opakování prošlo. Testy manipulovaly s odpověďmi a zvukovým prvkem, neprokazují chování každé chyby prohlížeče, skutečného zvukového zařízení, OBS ani Windows. [Strojová evidence](evidence/2026-11-04-playback-start-timeout.json).

### 4. 11. 2026 — stránkování skladeb dostupných pro přidání

Oproti starší části o hledání výše se nyní neaktuální, chybějící a již zařazené skladby vyřazují **před** stránkováním nabídky. Kontroluje se aktuální schválení, dostupnost souboru, platnost textu a zdrojů včetně návaznosti efektů; před samotným přidáním se provede stávající opakované ověření. Po úspěšném přidání, odebrání i změně pořadí se nabídka znovu načte. V ostatních pohledech na knihovnu zůstávají historické skladby dohledatelné.

Automatické testy pokryly filtrování a stránkování i opětovnou dostupnost po odebrání. Prohlížečová zkouška nad zdrojovou verzí a rozbaleným DEB obsahovala přes sto novějších schválených záznamů s chybějícími soubory a více než sto dostupných skladeb. Dostupné skladby zaplnily první stránku, další strana fungovala a po odebrání se skladba v nabídce znovu objevila. Data byla syntetická; nešlo o instalaci, přehrávání, OBS ani Windows. Při velké knihovně může načítání zpomalit postupné ověřování souborů a návazností. Souběžné změny mohou mezi stránkami posouvat položky; při přidání se proto stav ověřuje znovu. [Strojová evidence](evidence/2026-11-04-playlist-eligible-pagination.json). NEWSRS-023 zůstává OPEN.

## 5. 11. 2026 — výpadek nabídky skladeb

Obrazovka playlistu nyní odděluje chybu načtení playlistu od chyby načtení nabídky skladeb. Pokud je playlist dostupný, ale knihovna vrátí chybu nebo neplatnou odpověď, zůstává existující pořadí viditelné a lze s ním pracovat; nabídka pro přidání je vypnutá a zobrazuje vysvětlení. Po obnovení knihovny se nabídka znovu načte. Pokud selže samotný playlist, zůstává úprava vypnutá.

Prohlížečová zkouška `tools/probes/playlist_search_browser.cjs` na místním backendu a syntetické knihovně ověřila konkrétně odebrání skladby při simulované chybě knihovny a zachování dostupného playlistu i při neplatné odpovědi knihovny. Ověřila také zotavení po obnovení knihovny a předchozí vyhledávací a editační scénáře. Sestavení frontendu prošlo. Jde o místní test; balíky Flatpak ani Windows se touto změnou netestovaly.

[Windows instalační běh 41979714421](https://github.com/LucasHefi/NewsRS/actions/runs/41979714421) následně ověřil tutéž úpravu v sestaveném a nainstalovaném prototypu na jednorázovém Windows Serveru 2025. V prohlížeči test uměle vrátil chybu pouze požadavkům na nabídku skladeb; playlist zůstal viditelný, testovací skladba se přehrávala a po zastavení ji šlo odebrat. Po obnovení skutečného načítání se nabídka zpřístupnila. Test používal syntetická data a simulovanou chybu v prohlížeči; neověřil Windows 11 ani Flatpak.

### Ověření ve Flatpaku

Na Linuxu byl z aktuálního zdroje sestaven dočasný prototyp Flatpaku SHA-256 `af53a20470e09b08e6088e0e0d510e44230dc873a2f9b1da1e55721ffe01d7b2`. `tools/probes/flatpak_bundle_smoke.py --playlist-search-browser` jej nainstaloval do oddělené uživatelské instalace a se syntetickou knihovnou provedl prohlížečový scénář. Při simulované chybě nabídky skladeb ověřil viditelný playlist a odebrání položky, poté obnovení nabídky; při neplatné odpovědi nabídky playlist rovněž zůstal upravitelný. Prošly i původní kontroly vyhledávání, stránkování, opětovného schválení a zacházení s nejistou odpovědí po změně. Běh neověřoval OBS, GPU ani skutečný stream; nešlo o instalaci do běžného profilu uživatele ani o vydání balíku.

## 5. 11. 2026 — pomalá odpověď pravidel přehrávání

Načtení i uložení pravidel má desetisekundový limit. Po vypršení načtení lze stav znovu vyžádat. Pokud vyprší čekání na uložení, rozhraní výslovně označí výsledek za neznámý, změnu automaticky neopakuje a před další úpravou vyžaduje znovunačtení; přehrávač do té doby používá poslední načtená pravidla. Pozdní odpověď se po vypršení nemá použít jako aktuální stav.

Prohlížečová zkouška `tools/probes/playlist_rules_timeout_browser.cjs` s oddělenou databází zpozdila první načtení a potvrdila obnovu. U změny pravidla propustila zápis na skutečný místní backend a zdržela pouze odpověď: rozhraní oznámilo nejistý výsledek, neodeslalo další zápis a po opětovném načtení zobrazilo uložený stav. První verze sondy chybně očekávala okamžité zaškrtnutí řízeného políčka; po úpravě ovládání prošla. Sestavení rozhraní a devět existujících testů pravidel prošly; tyto testy samy časový limit nepokrývají. Flatpak, Windows, OBS a stream se novou změnou neověřovaly. NEWSRS-023 zůstává OPEN.

## 5. 11. 2026 — výběr skladby po obnovení nabídky

Při obnovení nabídky pro přidání do playlistu se zachová zvolená skladba jen tehdy, pokud je stále na načtené stránce, je schválená, její soubor i zdroje jsou aktuální a ještě není v playlistu. Pokud tyto podmínky přestane splňovat, výběr se zruší a pozdější návrat skladby do nabídky jej automaticky neobnoví. Při samotném přidání backend podmínky nadále kontroluje znovu. Celý výpis playlistu nyní označuje odpověď `private, no-store` a obrazovka žádá čerstvá data playlistu i knihovny.

Prohlížeč se zdrojovou verzí a oddělenou fiktivní knihovnou ověřil výběr skladby, její zamítnutí ve druhé kartě, obnovení nabídky, opětovné schválení a to, že se výběr sám neobnovil. Sestavení UI a čtyři cílené backendové testy prošly. Automatická prohlížečová sonda byla rozšířena o obdobný scénář, ale nyní nebyla spuštěna; instalátory, OBS a skutečné vysílání nebyly tímto testem ověřeny.

## 6. 11. 2026 — dostupnost souboru v knihovně a playlistu

Seznam knihovny, nabídka skladeb pro playlist i náhled a seznam playlistu používají společnou kontrolu dostupnosti. Na Linuxu ověřuje soukromou složku bez následování odkazu a umožnění otevření běžného souboru očekávané velikosti; na Windows kontroluje chráněnou složku a otevření běžného souboru bez dalších pevných odkazů. Nevyhovující soubor se označí jako nedostupný. Kontrola není průběžným ověřením obsahu ani kontrolního součtu: poškození se stejnou velikostí může zůstat neviditelné až do ověření při přehrání. Stav se může mezi kontrolou a použitím změnit.

Lokálních souvisejících testů playlistu, viditelnosti fronty a agentního API prošlo 17, jeden byl přeskočen. Nový test pokryl běžný soubor, nesoukromou složku, složku nahrazenou odkazem a návrat do normálu v knihovně, seznamu a náhledu playlistu. Prohlížeč na Linuxu se syntetickým tichým zvukem ověřil běžné spuštění, pauzu, pokračování a zastavení. [Windows Server běh 42153187319](https://github.com/LucasHefi/NewsRS/actions/runs/42153187319) samostatně ověřil dostupný, chybějící a velikostně chybný soubor i odmítnutí pevného odkazu; prošla i existující Windows UI zkouška. Netestoval se konkrétní scénář nedostupné složky ve Windows UI, Windows 11, skutečná skladba, instalátor ani dlouhodobé přehrávání. NEWSRS-022 a 023 zůstávají otevřené.

Navazující prohlížečový test zdrojové verze na Linuxu změnil oprávnění výhradně dočasné složky se syntetickým zvukem. Přehled poté označil položku jako vyžadující kontrolu, v playlistu se zobrazilo upozornění a spuštění od této položky bylo vypnuté. Po navrácení oprávnění a ručním obnovení playlistu upozornění zmizelo a tlačítko se zpřístupnilo. Celá stávající sonda přehrávače prošla. Ověření se netýká nainstalovaného balíku ani Windows a neprokazuje okamžitou aktualizaci již otevřeného playlistu bez obnovení.

### Průběžná kontrola otevřeného playlistu

Otevřená stránka playlistu nyní přibližně každých deset sekund znovu načítá jeho stav, pokud je karta viditelná; při návratu ke kartě se pokusí o kontrolu také. Změní-li se schválení nebo dostupnost položky, aktualizuje upozornění a dostupnost přehrání. Při chybě kontroly zachová poslední seznam a upozorní, že jeho aktuálnost nebyla ověřena; po úspěšné kontrole hlášení zmizí. Kontrola nepřepisuje probíhající změnu a starší odpověď před ruční obnovou či úpravou se nepoužije. Nabídka skladeb k přidání se tímto samostatným dotazem neobnovuje; při přidání stav kontroluje backend.

Na Linuxu prošlo sestavení rozhraní a prohlížečová sonda se zdrojovou verzí a dočasnými syntetickými daty. V již otevřeném playlistu ověřila označení složky s nedostatečně soukromými oprávněními, zablokování položky a opětovné zpřístupnění po nápravě bez ručního obnovení. Při simulované chybě dotazu zůstal seznam viditelný s upozorněním a po obnovení spojení upozornění zmizelo. Prošla i ostatní kontrola přehrávače. Kontrola nižší revize byla po načtení stránky doplněna před sestavením, ale tento konkrétní případ se v prohlížeči netestoval. Nejde o ověření Flatpaku, Windows ani okamžitou detekci změn; NEWSRS-023 zůstává otevřený.

Navazující test v oddělené uživatelské instalaci místního Flatpaku `data/build/newsrs-prototype_20261106.4_x86_64.flatpak` (SHA-256 `ec26ab66d2fe0ebe36b50a5763865cc8b12f41713ab9f65f8f59d147dabd4498`) ověřil stejnou změnu oprávnění, zotavení a simulovaný výpadek se syntetickým tichým zvukem. Při dalším scénáři byla stará odpověď na průběžné načtení záměrně pozdržena, zatímco uživatel testovací položku odebral; po doručení staré odpovědi zůstal playlist prázdný. Sonda ověřila otisky rozhraní a backendu a další funkce přehrávače. První běh spouštěče neprošel závěrečnou kontrolou, protože argument pro novou zkoušku předával nesprávnému scénáři; po opravě opakovaný běh prošel. Nešlo o systémovou instalaci, Windows, skutečnou skladbu, OBS ani vysílání. Kontrola nižší revize nebyla samostatně simulována; NEWSRS-023 zůstává otevřený.
# 6. 11. 2026 — průběžná obnova nabídky skladeb

Při viditelném otevřeném playlistu se spolu se stavem playlistu kontroluje také aktuální stránka nabídky skladeb podle použitého hledání. Pokud skladba přestane splňovat podmínky nebo ji jiná karta přidá do playlistu, výběr se zruší; po jejím pozdějším návratu se sám neobnoví. Při chybě nabídky se její výběr zablokuje a zobrazí se chyba, dostupný playlist zůstává upravitelný. Při změně stránky, hledání nebo vlastním zápisu se starší odpověď nesmí použít. Tato kontrola nenahrazuje ověření na serveru při přidání a mezi kontrolami se stav může změnit.

Prohlížeč nad skutečným místním backendem a dočasnými syntetickými skladbami ověřil automatické zrušení výběru po odebrání schválení při běžném desetisekundovém intervalu, opětovné zobrazení po schválení bez automatického výběru a výpadek nabídky při simulovaném návratu do viditelné karty. Ověřil také pokračující úpravy playlistu a zotavení. Sestavení rozhraní a sedm souvisejících backendových testů prošlo; první pokus o backendovou sadu obsahoval neexistující název souboru, opravené spuštění prošlo. Skutečný model, OBS, Windows a nové instalační balíky se touto změnou neověřovaly. NEWSRS-023 zůstává otevřený.

### 6. 11. 2026 — ověření odpovědi po změně playlistu

Rozhraní před potvrzením změny kontroluje strukturu playlistu, jeho verzi a požadovaný výsledek přidání, odebrání či přeřazení. Pokud odpověď neodpovídá žádosti, výsledek označí za nejistý, změnu neopakuje a vyžádá obnovení. Prohlížečová sonda na Linuxu nad dočasnými syntetickými daty ověřila odebrání skutečně uložené na serveru s chybnou odpovědí: nezobrazilo se falešné potvrzení a po obnovení se ukázal skutečný stav. Prošlo sestavení rozhraní; balíčky, Windows a OBS se touto změnou neověřovaly.

### 6. 11. 2026 — neplatné položky nabídky skladeb

Při načítání i průběžné obnově nabídky playlist kontroluje údaje každé vrácené skladby. Neplatný seznam zobrazí jako nedostupnou nabídku a ponechá existující playlist upravitelný; po platné odpovědi se nabídka obnoví. Prohlížečová zkouška na Linuxu s dočasnou knihovnou ověřila platný JSON obsahující neplatnou položku, upozornění, dostupnost odebrání a následné obnovení. Sestavení UI prošlo; balíčky, Windows a OBS se neověřovaly.

### 6. 11. 2026 — odvolání zdrojové zprávy během přehrávání

Prohlížeč zdrojové aplikace v dočasné databázi spustil ztlumený syntetický WAV a ověřil postup času. Po odvolání jeho zdrojové zprávy přehrávač při další kontrole zastavil audio, zobrazil vysvětlení a další požadavek na soubor vrátil 409; položka playlistu označila zdroj jako neaktuální. První dva pokusy skončily před samotnou změnou, protože sonda spustila přehrávání před načtením pravidel. Po doplnění čekání prošla. Kontrola nemusí být okamžitá a nejde o fyzický zvuk, OBS, skutečnou skladbu, Windows či veřejný stream. NEWSRS-022 a 023 zůstávají OPEN; sonda `tools/probes/playback_source_revocation_browser.cjs`.

### 6. 11. 2026 — kontrola odpovědi playlistu při přehrávání

Samotný přehrávač nyní používá stejnou kontrolu struktury playlistu jako obrazovka jeho správy: ověřuje verzi, identifikátory, duplicity, údaje o skladbě i skutečné logické hodnoty stavů. Neplatnou odpověď odmítne a přehrávání zastaví; po obnovení platné odpovědi je možné jej spustit znovu. Při kontrole jednotlivé skladby nadále rozhoduje také backend.

Prohlížečový test na dočasné databázi a ztlumeném syntetickém zvuku změnil příznak schválení v jinak platné odpovědi na řetězec. Při spuštění se neodeslal požadavek na audio a oprávnění přehrávače se uvolnilo. Stejná chyba při požadavku na další skladbu přehrávání zastavila a oprávnění uvolnila; následné přehrání a dosavadní kontrola odvolání zdroje prošly. Prošla také prohlížečová zkouška správy playlistu a sestavení UI. Simulovala se poškozená odpověď, nikoli závada skutečného serveru; OBS, fyzický zvuk, Windows ani nové balíky nebyly testovány. NEWSRS-023 zůstává OPEN.

### 6. 11. 2026 — kontrola oprávnění po návratu ke kartě

Když prohlížeč oznámí přechod karty do viditelného stavu, místní přehrávač bez čekání na pravidelný interval znovu ověří své oprávnění a právě hlášenou skladbu. Pokud už ověřování probíhá, zařadí ještě jednu kontrolu po jeho dokončení; opakované oznámení během téhož požadavku nesouběží. Při odmítnutí nebo výpadku se přehrávání zastaví obvyklým způsobem.

Prošlo 12 testů oprávnění a 9 testů pravidel přehrávání a sestavení rozhraní. Prohlížeč se skutečným místním backendem a ztlumeným syntetickým zvukem po odvolání zdroje dostal uměle vyvolanou událost viditelnosti; ověření bylo odmítnuto a přehrávač se zastavil. První spuštění sondy nemělo nastavenou cestu k dostupnému Playwrightu; druhé prošlo. Skutečné uspání počítače, chování prohlížečů na pozadí, fyzický zvuk, OBS, Windows a balíky se nezkoušely. Opatření nezabraňuje souběhu, který by nastal během uspání nebo než se výsledek kontroly vrátí. NEWSRS-023 zůstává OPEN.
