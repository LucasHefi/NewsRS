# Grafický refaktoring – průběžný stav 14. 11. 2026

Zadání: přiložený plán grafického refaktoringu a obrázkové návrhy v Obsidianu. Tento záznam není potvrzením dokončení ani nasazení.

## Provedeno

- Sdílený rámec: levá navigace na desktopu, vodorovně posuvná na úzkém displeji; jednotné barevné proměnné pro oba motivy. Přehrávač zůstává jedinou instancí připojenou k existujícímu hooku.
- Přehled: aktuální skladba a její dostupný původ, stav přehrávače, fronta, souhrn playlistu a knihovny, stav OBS a významná upozornění. RSS a proces tvorby z Přehledu odstraněny. Odpovídající verze textu není dosud ověřitelná, zobrazena je tato skutečnost.
- Dosavadní pracovní změny v repozitáři ponechány. Agentní žádosti a historie činností jsou i nadále dostupné v existujících obrazovkách.

## Ověření a omezení

- Frontend build, testy náhledu playlistu, priorit, lease přehrávače a pravidel playlistu prošly.
- Základní vizuální kontrola desktopu a šířky 390 px proběhla s nedostupným backendem. Ověřeny pouze chybové/prázdné stavy; skutečné přehrávání, návaznost při navigaci, data, čtečka, kontrast a interakční regrese ověřeny nebyly.
- Obrázkové návrhy jsou evidovány v Obsidianu, ale nebyly dostupné pro vizuální porovnání v tomto prostředí. Jednotlivé další stránky nebyly podle obrázků přepracovány ani otestovány. Zbývá inventura všech akcí a stavů, dokončení obrazovek, bezpečné načítání odpovídající verze textu a kompletní ověření dle plánu.

## Pokračování – 14. 11. 2026

Obrázky všech devíti návrhů byly nalezeny v trezoru a prohlédnuty. Texty nyní začínají knihovnou a ručním editorem vedle sebe; promptové nástroje a sady zůstaly dostupné dále na stránce. V Generování je zadání vedle fronty a knihovny, knihovna stylů a VST3 zůstaly dostupné níže. V Playlistu je pořadí před souhrnem a na desktopu vedle něj. Statistiky mají karty skutečně dostupných počtů. Výběrové prvky mají sjednocený vzhled a mobilní přehrávač má čitelnější rozložení.

Přehled nyní zobrazuje verzi textu navázanou na přehrávanou položku, pouze pokud server při kontrole potvrdí schválení skladby, daného textu a jeho zdrojů. Při chybě se text nezobrazuje jako ověřený; doba další kontroly může být až několik sekund. Text je podkladem generování, nikoli zárukou doslovného zpěvu ani časové synchronizace.

Ověření: build frontendu; 24 integračních testů playlistu a textů včetně nové kontroly odpovídající verze a zneplatnění po změně; testy náhledu Přehledu, priorit, playback lease, pravidel pořadí a validace seznamu zpráv. V prohlížeči proti oddělené dočasné databázi byla ověřena syntetická data, zobrazení textu, pokračování přehrávání při přechodu na Texty a přesun položky tlačítkem. Zkontrolováno základní desktopové zobrazení Textů a Generování a mobilní Playlist při šířce 390 px. Zvuk nebyl poslouchán.

Zbývá: dokončit přepracování a srovnání všech obrazovek s obrázky, zejména detailní editor textů a jeho zdrojů, Stream, Modely, Nastavení a Zprávy; úplná inventura dosažitelnosti operací včetně agentních panelů; funkční scénáře při konfliktech a výpadcích; systematické ověření klávesnice, čtečky, kontrastu, obou motivů, mobilního zobrazení a přehrávání na každé stránce. Kompletní přijetí ani nasazení nelze zatím tvrdit.

## Další pokračování – 14. 11. 2026

- Nastavení má samostatné oblasti přístupu, záloh, historie a agentních žádostí. Obsah oblastí i celé Nastavení po první návštěvě zůstává připojený při navigaci, aby se neztratil rozepsaný obsah a výsledky. Odkaz na konkrétní agentní žádost otevírá příslušnou oblast. Výběr částí jiných stránek nezahrnuje skryté sekce.
- Ve Streamu jsou dostupné připojení OBS a živá režie vedle sebe; detailní ovládání a další oblasti zůstávají dostupné. Modely mají přehled s odkazy na oba modely i agentní správu, bez změny licenčních či jiných potvrzení.
- Opraven posun hlavního panelu na začátek při změně stránky.
- Ověřeno v prohlížeči proti izolované testovací databázi: přepnutí nastavení klávesou Enter, zachování rozepsané cesty při změně oblasti a stránky, zachování rozepsaného profilu mezi oblastmi Streamu, viditelnost skupin agentních žádostí a obou modelů. Základní desktopový vzhled Streamu a Modelů a mobilní Nastavení ve světlém motivu. Bez připojení k OBS a bez zásahu do skutečných přístupových údajů.
- Build frontendu a testy skupin agentních požadavků, mapování cílů, OBS monitoru a dat grafu prošly. Výpočet základních deklarovaných barevných dvojic text/karta pro oba motivy: 6,07:1 až 14,30:1; nejde o audit všech vykreslených stavů a gradientů.

Zůstává dokončit další obrazovky podle návrhů, úplně ověřit přístupnost a dosah všech existujících funkcí včetně konkrétních agentních požadavků, chyb, souběhu a potvrzení. Zkouška se skutečným OBS ani audit se čtečkou nebyly provedeny.

## Texty a mobilní detail zprávy – 14. 11. 2026

- Knihovna textů nyní nabízí seznam s výběrem a samostatný detail zvolené položky, včetně stavu, zdroje, porovnání, historie, úpravy a samostatného schválení. Ruční vytvoření textu a ostatní nástroje zůstaly dostupné níže. Při editaci je změna výběru a filtru zablokovaná. Na úzkém displeji výběr přesune zaměření na detail; otevření a zrušení editoru vrací zaměření na odpovídající ovládací prvek.
- Mobilní detail zprávy zobrazuje chyby a nejistý výsledek i s možností znovu ověřit stav; dříve byla informace pouze v seznamu, který je při otevřeném detailu skrytý. Upravená je rovněž hierarchie nadpisů.
- V izolované testovací databázi ověřen výběr klávesnicí, editace schváleného textu do nového návrhu, blokování změny výběru při editaci a zaměření při otevření a zrušení editoru. Na šířce 390 px ověřeno předání zaměření na detail. Při odpojení testovacího backendu zobrazil mobilní detail nejistý výsledek a zablokoval další rozhodování; po obnovení připojení bylo možné stav načíst.
- Build frontendu, 21 integračních testů zpráv/textů a testy validace zpráv, historie a zadávání textu prošly. Neproběhl úplný audit čtečkou ani všechny scénáře konfliktů, filtrování a agentních změn.

## Poslechové náhledy – 14. 11. 2026

Spuštění nativního zvukového náhledu v jedné kartě pozastaví ostatní zvukové elementy, včetně playlistu. Pokračování playlistu naopak pozastaví náhled; při rozběhu playlistu jej náhled zastaví, aby rozpracované spuštění nepokračovalo na pozadí. Přehrávač si při běžném pozastavení ponechává pozici. Při opuštění Nastavení a zavření skupiny agentních žádostí se skryté náhledy pozastaví. Samostatné karty a externí přehrávače nejsou náhledovou koordinací zahrnuté.

V izolované databázi se syntetickým tónem bylo v prohlížeči ověřeno, že spuštění náhledu v knihovně pozastaví playlist a následné pokračování playlistu pozastaví náhled. Výstupní zvuk nebyl poslouchán; přechody náhledů v agentních skupinách, souběh mezi kartami a ztráta spojení při náhledu nebyly tímto scénářem ověřeny. Build a testy lease, watchdogu a pravidel playlistu a skupin agentních žádostí prošly.

## Orientační kontrola všech obrazovek – 14. 11. 2026

V prohlížeči s izolovaným backendem a syntetickou databází bylo postupně otevřeno všech devět hlavních stránek při šířce 390 px. Pro aktuálně zobrazený obsah kontrola porovnala šířku hlavního panelu a jeho obsahu, nadpis H1, přítomnost textu či přístupného názvu u tlačítek/odkazů a přidruženého štítku či názvu u formulářových prvků, duplicitní viditelná ID a odkazy `aria-*` na existující ID. V tomto omezeném průchodu nezjistila chybu. Výpočet kontrastu textu z deklarovaných barev a barevných pozadí v obou motivech nenašel u zobrazeného textu aktivních prvků hodnotu pod 4,5:1 (u velkého textu 3:1); výpočet nezahrnuje přechody, obrázky, průhlednost textu ani všechny interakční stavy a není úplným auditem kontrastu.

Při šířce 320 px původně přetékal nativní zvukový náhled v Generování. Nastavení jeho šířky bylo opraveno; po opravě žádná z devíti stránek v aktuálním stavu nepřesahovala šířku hlavního panelu. Build frontendu prošel.

Kontrola nepokrývala obsah všech rozbalených panelů, chyby, dlouhé názvy, všechny stavy přehrávače nebo úplnou práci s klávesnicí a čtečkou. Orca je v systému dostupná, ale tato kontrola nezahrnovala její spuštění ani poslech hlasového výstupu. Požadované úplné přístupnostní a funkční ověření zůstává otevřené.

## Agentní žádost a zaměření – 14. 11. 2026

Opraveno předání klávesnicového zaměření z Přehledu na konkrétní agentní žádost v Nastavení. Zaměření čeká na otevření správné oblasti a skupiny; při pozdějším ručním přepínání oblastí se znovu nevynucuje. V prohlížeči s izolovanou databází a syntetickou čekající žádostí byl ověřen přechod na nadpis příslušného panelu i po předchozí návštěvě Nastavení. Rozepsaná zkušební cesta k pluginu zůstala zachována po přepnutí oblasti i po přechodu přes Přehled. Toto ověření nezahrnovalo provedení žádosti ani čtečku obrazovky.

Další regresní průchod: všech 25 souborů frontendových jednotkových testů prošlo; 12 backendových integračních testů playlistu a souběžné úpravy zdroje prošlo. Tyto testy ověřují například odmítnutí zastaralé revize a souběžné změny na API; samy neověřují zobrazení konfliktu ani práci se čtečkou.

## Konflikt zdroje a ovládání editoru – 14. 11. 2026

V prohlížeči proti oddělené syntetické databázi byla při rozepsané úpravě zdroje provedena souběžná změna. Uložení zobrazilo konflikt, obnovení ukázalo aktuální název a adresu vedle zachovaného návrhu a po výslovném převzetí aktuální verze šlo návrh uložit. Zjištěnou ztrátu klávesnicového zaměření řeší návrat na ovládací prvek zdroje po uložení a zrušení a na název při otevření editoru a převzetí aktuální verze; tyto čtyři přechody byly ověřeny v prohlížeči. Návrat na pole po chybě byl doplněn následně a samostatně v prohlížeči ověřen nebyl. Build a test rozlišení výsledků změny zdroje prošly. Scénář nezahrnoval čtečku ani všechny druhy konfliktů.

## Statistiky – 14. 11. 2026

Sekce stavu počítače má nadpis druhé úrovně, přístupný název oblasti a položku v nabídce přechodu mezi částmi. Měření CPU, RAM a GPU jsou uspořádána do karet a ukazatele používají barvu motivu. Desktopová podoba byla porovnána s návrhem; naměřená data, více GPU, upozornění na stáří a vysvětlení zdrojů zůstávají dostupné místo ilustrativních údajů. V prohlížeči byl ověřen skok na nadpis, přístupné názvy ukazatelů a mobilní karty při šířce 390 px v obou motivech. Testovací backend se během kontroly ukončil; rozhraní následně zobrazilo nedostupnost a označilo poslední hodnoty jako neaktuální. Build a test segmentů historie prošly. Čtečka a všechny možné podoby zařízení ověřeny nebyly.

## Modely – 14. 11. 2026

Informace o YuE2 jsou rozdělené nadpisy na zdroj a engine, licenční podmínky, úložiště a přípravu. Odkazy v přehledu modelů vedou na zaměřitelné nadpisy obou modelů a agentní správy. Při porovnání s obrázkovým návrhem zůstaly zachovány skutečné informace a dosavadní potvrzení; ilustrační licenční tvrzení a neexistující typy zdrojů nebyly převzaty. Prohlížeč v izolované instanci potvrdil zaměření všech tří cílů, dostupnost formulářů, povolení tlačítka potvrzení pouze po zaškrtnutí a opětovné zablokování po jeho zrušení. Potvrzení ani příprava modelů nebyly spuštěny. Kontrola šířky 320 px nezjistila přetečení hlavního obsahu; vzhled byl prohlédnut na desktopu a při 390 px. Build prošel. Úplná funkční a čtečková regrese zůstává otevřená.

## Stream – 14. 11. 2026

Desktopový stav bez připojení k OBS byl porovnán s návrhem: připojení a živá režie jsou vedle sebe, zatímco místo ilustrativních scén a náhledu aplikace uvádí neznámý stav a nedostupné hodnoty. V prohlížeči proti izolované databázi bylo ověřeno přepnutí do scén a profilů a zachování rozepsaného názvu scény při návratu; v šířce 320 px aktuální hlavní obsah nepřetékal. Nadpisy jednotlivých grafů historie byly opraveny ze čtvrté na třetí úroveň pod nadpisem Historie provozu; dostupný strom je tak zobrazil. Build a testy monitoru, upozornění a dat grafů prošly. Skutečné připojení k OBS, změny scén a čtečka tímto ověřeny nebyly.

## Pořadí playlistu – 14. 11. 2026

Přístupné názvy ovládání přesunu a odebrání nyní uvádějí i pozici, aby šlo rozlišit skladby se stejným názvem. Po přesunu se oznamuje nová pozice a počet položek. Automatická kontrola změněné revize nahradí staré potvrzení předchozí akce oznámením o změně pořadí. V prohlížeči se dvěma syntetickými skladbami stejného názvu byl ověřen přesun šipkami, zachování zaměření a oznámení nové pozice; po souběžném přeuspořádání v testovacím backendu se aktualizovalo pořadí i oznámení. Tímto nebyl vyvolán konflikt zápisu ve chvíli mezi kontrolou a odesláním; ten pokrývají samostatné API testy revizí. Build a testy pravidel a délky playlistu prošly. Čtečka ani skutečný poslech nebyly součástí této kontroly.

## Generování – 14. 11. 2026

Volba schváleného textu zobrazuje vedle názvu hlavní zdroj a číslo položky na stránce. Vybraný text lze před zařazením rozbalit a přečíst včetně hlavního zdroje, čísla znění a případných dalších zdrojů; zobrazení výslovně uvádí, že aktuálnost se při zařazení znovu ověří. Skladby v knihovně jsou na stránce očíslované a jejich poslech a rozhodovací akce mají číslo i v přístupném názvu. V izolované instanci byl ověřen výběr syntetického schváleného textu, jeho znění a hlavní zdroj a rozlišení dvou skladeb stejného názvu ve stromu přístupnosti. Další zdroje nebyly tímto scénářem ověřeny. Generování ani schvalování skladeb nebylo spuštěno. Build a testy zařazení úloh a jejich průběhu prošly; čtečka a poslech nebyly součástí kontroly.

## Výběr stejnojmenných textů – 14. 11. 2026

Knihovna textů uvádí u položek pořadí na stránce, název hlavní zprávy a zdroj; oznámení výběru obsahuje stejné rozlišení. V izolované databázi vznikly dva schválené syntetické texty se shodným názvem. V prohlížeči byl klávesou Enter vybrán druhý text a zobrazeno jeho správné znění; při šířce 390 px výběr prvního předal zaměření na detail. Otevření editoru zablokovalo druhou položku, zrušení vrátilo zaměření na tlačítko úpravy a předání do Generování zobrazilo správný text a zdroj. Generování nebylo spuštěno. Build a testy validace zpráv, historie a zadání textového generování prošly. Kontrola nenahrazuje použití čtečky.

## Zprávy a mobilní rozhodnutí – 14. 11. 2026

Seznam uvádí datum i čas publikování místo samotného času; položky a jejich zaškrtávací pole mají v přístupných názvech pořadí a zdroj. Přístupný název zprávy obsahuje datum a stav i v kompaktním režimu, kde se datum vizuálně skrývá. V izolované databázi byly ověřeny dvě zprávy se stejným názvem, jedna s datem a druhá bez něj. Na šířce 390 px přešel výběr klávesnicí do detailu, uložil syntetické rozhodnutí a návrat umístil zaměření zpět na příslušný řádek. Odstraněna ztráta zaměření při ukládání rozhodnutí: dočasná nedostupnost používá `aria-disabled` a aplikační ochranu proti opakovanému spuštění; po úspěchu zůstalo zaměření na zvolené akci. Build a validační testy zpráv prošly. Tato kontrola nenahrazuje test čtečkou ani všechny chybové scénáře.

## Inventura agentních panelů v Nastavení – 14. 11. 2026

Zdrojové porovnání s verzí v HEAD našlo všech 38 původních komponent agentních panelů. V prohlížeči izolované instance bylo postupně rozbaleno všech sedm skupin a ověřeno vykreslení 37 panelů v nich; zbývající agentní nahrávání záloh je v oblasti Zálohy a obnova. Pro rozbalené skupiny je nyní k dispozici nabídka přechodu na konkrétní panel. Výběr ověřeně přesune zaměření na jeho nadpis a zavřením skupiny její položky z nabídky zmizí. Jde o inventuru komponent a základní dosažitelnost, nikoli funkční zkoušku všech akcí, jejich potvrzení nebo čtečky. Build a testy mapování a skupin prošly.

## Klávesnice a sdílený přehrávač – 14. 11. 2026

Otevření zásuvky fronty předá zaměření jejímu zavření; Escape vrací zaměření na tlačítko Fronta. Při přechodu na jinou stránku se zásuvka zavře. Na stránce Playlist tlačítko Fronta přesouvá zaměření na pořadí skladeb a nehlásí se jako rozbalovací prvek. Hlavní tlačítko přehrávače zůstává během přechodu mezi spuštěním a pauzou zachované; dočasná nedostupnost má `aria-disabled` a aplikační ochranu. Zastavení vrací zaměření na hlavní tlačítko.

V prohlížeči s izolovanou databází a syntetickou skladbou byly ověřeny otevření, Escape, zaměření při spuštění, pauze a zastavení, pokračující stav přehrávání po přechodu na Texty, zavření zásuvky při změně stránky a přechod na nadpis pořadí. Build a testy lease, watchdogu a pravidel playlistu prošly. Výstupní zvuk ani čtečka nebyly poslouchány; další souběžné a výpadkové scénáře zůstávají otevřené.

## Rozlišení zpráv při tvorbě textu – 14. 11. 2026

Nabídky hlavní zprávy pro ruční a AI text i náhled promptu, seznam dalších zdrojů a výsledky hledání uvádějí pořadí v aktuálním seznamu a dostupné datum. Tlačítka výsledků hledání mají přístupné názvy s odpovídající zprávou. Uložený text rozlišuje v detailu hlavní a další zdroje. V izolované databázi byl zvolen hlavní a další zdroj se stejným názvem, uložen syntetický návrh a přes API ověřeno, že obě vazby ukazují na skutečně vybraná ID zpráv a jejich revize. Prohlížeč zobrazil rozlišené možnosti ve všech třech nabídkách a oba zdroje uloženého návrhu. Výsledky hledání ani čtečka nebyly tímto scénářem samostatně ověřeny. Build a testy popisků a požadavku na text prošly.

Následně bylo v prohlížeči ověřeno také hledání dvou syntetických stejně pojmenovaných zpráv a výběr druhého výsledku jako hlavního zdroje. Opravená akce hledání si při načítání ponechává klávesnicové zaměření a během práce odmítá opakované spuštění. Build a testy popisků a validace zpráv prošly; čtečka ověřena nebyla.

## Přehled při výpadku – 14. 11. 2026

V izolované instanci byl během syntetického přehrávání s ověřeným textem zastaven backend. Přehrávač se zastavil s chybovým hlášením, text přestal být zobrazován jako aktuální, souhrn uvedl poslední známé počty a kontroly označily nedostupné či neověřené údaje. Po obnovení backendu se načetla fronta a souhrn; ruční obnova kontrol obnovila dostupné výsledky. Opětovné spuštění zobrazilo odpovídající verzi textu. Nejde o test skutečného poslechu, všech výpadků nebo čtečky.

## Záloha syntetických dat – 14. 11. 2026

V izolované instanci byly přes Nastavení vytvořeny zkušební zálohy a u jedné proběhla úspěšná kontrolní obnova do dočasné složky. Rozhraní informovalo o umístění, nešifrovaném obsahu a obnově do nové složky. Opravena ztráta klávesnicového zaměření při vytváření a kontrole: akce během práce používají `aria-disabled` a odmítají opakované spuštění; zaměření zůstalo při běhu i po dokončení na příslušném tlačítku. Samostatná obnova do nové datové složky, skutečná uživatelská data a čtečka nebyly součástí zkoušky. Build a test skupin Nastavení prošly.

## Konflikt podkladu rozepsaného textu – 14. 11. 2026

V izolované instanci bylo při rozepsaném názvu a těle textu souběžně změněno rozhodnutí o hlavní syntetické zprávě. Server zastaralé uložení odmítl; formulář obsah zachoval a po obnovení označil zprávu za nedostupnou a zablokoval uložení. Tlačítko uložení nyní při dočasné nedostupnosti zachovává zaměření a formulář samostatně ověřuje podmínky před odesláním. Opakovaný scénář potvrdil, že po odmítnutí zůstává zaměření na tlačítku a obsah zachován. Build a související frontendové testy prošly; čtečka ani všechny varianty konfliktů nebyly ověřeny.
## Kontrola Generování: náhled textu

V izolované testovací databázi byl vytvořen a schválen zkušební text. Na desktopu byla zkontrolována obrazovka Generování s frontou a knihovnou, na šířce 390 px výběr textu a rozbalení jeho náhledu. Náhled slučoval verše; nyní zachovává nové řádky a zalamuje i dlouhá slova. Oprava byla vizuálně ověřena v prohlížeči. Frontend build a testy `musicJobSubmission` a `musicProgress` prošly. Samotné generování, poslech a čtečka obrazovky při této kontrole spuštěny nebyly.

## Přetažení na stránce Playlist – 14. 11. 2026

Automatický posun při přetažení položky nyní používá posuvnou oblast hlavní stránky i zásuvku fronty. V prohlížeči s izolovanými daty bylo přetažením první ze dvou skladeb k dolnímu okraji ověřeno posunutí hlavního obsahu o 49 px, změna pořadí a oznámení nové pozice. Dlouhé seznamy, dotyk a přetahování mezi stránkami pořadí tímto ověřeny nebyly. Build a testy délky a pravidel playlistu prošly.

## Detail zprávy a související texty – 14. 11. 2026

Zprávy byly na desktopu porovnány s referencí. Informace o souvisejících textech v detailu nyní tvoří samostatnou kartu s čitelnějším řádkováním a rozestupy; také zprávy o načítání či nedostupnosti mají sjednocenou typografii. Desktopové zobrazení a mobilní detail při 390 px byly ověřeny v izolované instanci. Mobilní tlačítko otevřelo knihovnu filtrovanou na předanou zprávu, včetně textu se starším zdrojem. Build a validační testy zpráv a jejich historie prošly; čtečka a všechny stavy souvisejících textů nebyly součástí této kontroly.

## Zvýraznění rozhodnutí – 14. 11. 2026

V detailu zprávy bylo tlačítko Vybrat barevně zvýrazněné bez ohledu na uložené rozhodnutí. Zvýraznění nyní odpovídá atributu stisknutí aktuální volby. V prohlížeči s izolovanými daty bylo ověřeno odložení ve světlém a zamítnutí v tmavém motivu: odpovídající tlačítko bylo označené i barevně zvýrazněné a ostatní nikoliv. Build a test validace zpráv prošly. Nebyla tím pokryta všechna chybová nebo zastaralá rozhodnutí ani čtečka.

## Navigační oblast – 14. 11. 2026

Název Hlavní navigace je nyní přiřazen přímo navigační oblasti, nikoli okolnímu doplňkovému regionu. Prohlížeč ověřil jednu pojmenovanou navigační oblast a po přechodu z Přehledu na Playlist také přesun označení `aria-current="page"` na správné tlačítko. Build prošel. Ověření proběhlo bez backendu a nenahrazuje zkoušku s čtečkou obrazovky.

## Oblasti nastavení – 14. 11. 2026

Nabídka oblastí získala ikony přístupu, záloh, historie a agentních žádostí podle vizuálního směru; názvy a stavy zůstávají textově a programově dostupné. V prohlížeči bylo porovnáno desktopové a mobilní zobrazení a klávesou Enter otevřena oblast záloh se zachováním zaměření. Při nedostupném backendu se zobrazila chyba a pozastavení zálohových operací. Build a test skupin agentních žádostí prošly. Skutečné operace záloh ani čtečka nebyly při této kontrole spuštěny.

## Přeskočení na obsah – 14. 11. 2026

Odkaz pro přeskočení navigace měl nižší vrstvu než horní lišta; nyní se při zaměření zobrazuje nad ní. V prohlížeči byl klávesou Tab zobrazen na desktopu ve světlém motivu a klávesou Enter přesunul zaměření do hlavního obsahu. Při šířce 390 px byl viditelný i v tmavém motivu. Build prošel. Ověření proběhlo bez backendu a bez čtečky obrazovky.

## Stav tlačítek a zaškrtávací pole – 14. 11. 2026

Tlačítka s `aria-disabled` mají jednotný vizuální stav, i pokud zůstávají v pořadí klávesnice. U syntetického hudebního stylu bylo ověřeno, že nedostupné stránkování historie je vizuálně ztlumené, lze na něj přejít Tabem a Enter nezmění stránku. Formulářová zaškrtávací a přepínací pole se nyní nevytahují na celou šířku a zarovnávají se vedle popisku. Pole aktivity stylu bylo ověřeno na desktopu i při 390 px, změna byla zahozena. Build a testy historie a zadání hudební úlohy prošly; ostatní formuláře a čtečka nebyly tímto scénářem jednotlivě ověřeny.

## Formulář sady pro tvorbu – 14. 11. 2026

Při 390 px bylo ověřeno zarovnání a přepnutí obou zaškrtávacích voleb. Přepnutí z YuE2 na ACE-Step zrušilo a znepřístupnilo volbu potlačení předčasného ukončení. Po zahození rozepsané sady se dříve ztratilo zaměření; nyní přechází na název sady. Návrat klávesou Enter byl ověřen v prohlížeči nad izolovanými daty a změna zůstala neuložená. Build prošel; plné uložení sady ani čtečka nebyly součástí kontroly.

Stejný návrat zaměření byl doplněn i při zahození rozepsaného hudebního stylu. V prohlížeči se syntetickou uloženou verzí bylo klávesou Enter ověřeno obnovení jejího zadání a zaměření pole názvu. Build prošel; čtečka ani uložení změny nebyly součástí této kontroly.

## Přehled požadavků a důkazů

Tato tabulka shrnuje průběžné záznamy výše; jednotlivé scénáře nejsou úplnou regresí dané stránky.

| Oblast | Přímý dosavadní důkaz | Co ještě chybí |
| --- | --- | --- |
| Rámec a přehrávač | Jedna připojená instance; při syntetickém přehrávání ověřen přechod mezi stránkami, pozastavení, zastavení, fronta a vybraný výpadek. | Skutečný poslech, další souběhy a úplná klávesnicová a čtečková regrese. |
| Přehled | Syntetická aktuální skladba a odpovídající text; výpadek a obnovení backendu. | Další prázdné, chybové a časově zastaralé stavy v obou motivech. |
| Zprávy | Desktopové porovnání, mobilní seznam/detail, rozhodnutí, konflikt zdroje a související texty. | Všechny kombinace filtrů, hromadných akcí a konfliktních stavů; čtečka. |
| Texty | Syntetické texty, výběr, úprava a návaznost na generování; konflikt zdroje. | Další scénáře historie, AI a vícenásobných zdrojů; čtečka. |
| Generování | Zadání, fronta, knihovna, náhled textu a formulář stylu na syntetických datech. | Skutečná hudební úloha a poslech, další zdroje náhledu a scénáře chyb. |
| Playlist | Přesun klávesami i myší, zaměření, souběžné obnovení a syntetická koordinace přehrávání. | Dlouhé seznamy a dotyk, konflikt v okamžiku zápisu a další výpadky. |
| Stream | Seskupení, prázdný stav OBS, zachování rozepsané scény, grafy a mobilní šířka. | Ověření s připojeným OBS a reálnými oprávněními; čtečka. |
| Modely | Stavové informace, odkazy a zaškrtávací podmínka potvrzení, mobilní šířka. | Úplné postupy přípravy, nejisté výsledky a čtečka; žádné nové licenční potvrzení nebylo provedeno. |
| Statistiky | Desktopové porovnání, mobilní karty v obou motivech a nedostupnost zdroje dat. | Další konfigurace zařízení, prázdné a částečné hodnoty, čtečka. |
| Nastavení | Všech 38 původních agentních panelů nalezeno; základní dosažitelnost skupin, uchování vstupu a syntetická záloha. | Funkční regrese jednotlivých agentních akcí a obnovy do nové složky; čtečka. |
| Společná přístupnost | Základní kontrola 320/390 px, popisků a části kontrastu; vybrané klávesnicové scénáře. | Skutečná čtečka, všechny rozbalené a chybové stavy, interakční kontrast a úplná kontrola reduced motion. |

Srovnání s návrhy a kontroly jsou průběžné, nikoli dokladem kompletního přijetí; snímky pro každý stav a každou stránku nejsou součástí tohoto záznamu.

Regresní průchod po těchto úpravách: všech 26 frontendových testovacích souborů prošlo; 47 backendových integračních testů zpráv, textů, playlistu, sad a hudebních stylů prošlo s dočasnými testovacími daty. Backendové testy bylo nutné spustit mimo síťové omezení sandboxu, protože testovací klient se v něm nedokončil. Tyto testy samy neověřují grafiku ani přístupnost.

## Široký Přehled – 14. 11. 2026

Na šířkách od 1400 px jsou skladba, text a souhrn vedle sebe a fronta pod prvními dvěma kartami; stav studia zůstává napravo. Pořadí v dokumentu odpovídá vizuálnímu pořadí, na mobilu se karty řadí pod sebe. Prohlížeč ukázal tmavý stav bez backendu při 1600 px; při 390 px všech pět karet zůstalo v šířce hlavního obsahu. Build a testy náhledu a priorit prošly. Tento průchod neověřil novou širokou mřížku při přehrávání nebo se skutečným OBS ani čtečku.

Následně byla široká mřížka ověřena také ve světlém motivu při přehrávání minutového tichého syntetického souboru z oddělené databáze. Zobrazeny byly název skladby, odpovídající schválený text a jeho verze, souhrn, prázdný zbytek fronty a dostupný stav studia. Při přechodu na Texty a zpět pokračoval čas jednoho přehrávače a text se znovu ověřil; zastavení vrátilo prázdný stav. Jde o test stavu přehrávače, nikoli o poslech, skutečné OBS nebo test čtečkou.

## Dlouhý text v Přehledu – 14. 11. 2026

Posuvná oblast textu právě hrané skladby je nyní pojmenovaná a dosažitelná klávesnicí. Při přehrávání tichého souboru a syntetického textu o 60 řádcích bylo ověřeno zaměření oblasti a posun klávesou Page Down (z 0 na 99 px). Build a testy náhledu a priorit prošly. Nejde o zkoušku čtečkou ani poslech zvuku.

## Upozornění v playlistu – 14. 11. 2026

Obecné třířádkové oříznutí odstavců seznamu se už nepoužívá na zdroj a upozornění položky playlistu. Při šířce 320 px byl ověřen text se třemi souběžnými syntetickými problémy (neschválená skladba, chybějící soubor a neaktuální zdroj), dostupné vykreslení celého odstavce a klávesnicový přesun jiné položky se zachováním zaměření. Testovací soubor byl po zkoušce vrácen; testovací rozhodnutí zůstalo zamítnuté, protože opětovné schválení neaktuálního zdroje server odmítl. Build prošel. Dlouhé seznamy a čtečka zůstávají k ověření.

## Zaměření při kontrole OBS – 14. 11. 2026

Tlačítka spuštění a jednorázové kontroly zůstávají během práce přítomná a hlásí nedostupnost; opakování odmítá vlastní ochrana. Po zastavení sledování se zaměření vrací na spuštění. V prohlížeči bez backendu byla klávesnicí vybrána čtecí služba: po selhané jednorázové kontrole zůstalo zaměření na jejím tlačítku, opakované sledování oznámilo neznámý stav a po zastavení se zaměření vrátilo na spuštění. Build a testy monitoru, upozornění a grafových dat prošly. Skutečné OBS ani čtečka nebyly použity.

## Mobilní knihovna skladeb – 14. 11. 2026

Filtry se na šířce do 600 px řadí pod sebe. Texty a upozornění úloh i skladeb se neořezávají obecným omezením seznamu. Při načítání filtrů zůstávají jejich ovládací prvky zaměřitelné a další odeslání je blokované. V izolované instanci při 320 px byly ověřeny jednosloupcové filtry, vykreslení varování o neaktuálním zdroji a hledání i zrušení filtru; zaměření zůstalo na příslušném tlačítku i po Enteru v poli hledání. Build a testy zadávání a průběhu hudební úlohy prošly. Tyto testy nepokrývají všechna varování VST3 ani čtečku.

## Obnova syntetické zálohy – 14. 11. 2026

Rozhraní zobrazilo potvrzení obnovy do nové složky; potvrzení bylo zrušeno. Následná obnova téže syntetické zálohy byla provedena přes místní testovací API do nové složky pod `/tmp/newsrs-audio-check-CbxXnn/restores/`. Obnovená SQLite databáze prošla `integrity_check` a obsahovala dva WAV soubory; aplikace poté novou složku zobrazila v seznamu obnovených složek. Neověřuje to dokončení obnovy přes potvrzovací dialog ani spuštění aplikace z obnovených dat, skutečná uživatelská data nebo čtečku.

Následná kontrola porovnala SHA-256 obou obnovených WAV s archivem (shoda), načetla zprávy, texty, skladby a playlist přes API samostatné instance a zobrazila dvě připravené položky v UI. Přehrávač se ze zvolené syntetické položky rozběhl; zvuk nebyl poslouchán. Při spuštění z řádku docházelo ke ztrátě zaměření, protože se tlačítko nativně deaktivovalo. Nyní zůstává zaměřitelné, jeho nedostupnost je oznámena a opakované spuštění odmítá obsluha. Opakovaný Enter nepřerušil běžící přehrávání a zaměření zůstalo na tlačítku. Build a testy pravidel a řízení přehrávače prošly; čtečka ověřena nebyla.

## Nabídka Modelů a obnova stavu – 14. 11. 2026

Navigační odkazy YuE2, ACE-Step a agentní správy mají ikony odpovídající vizuálnímu směru. Tlačítko obnovy YuE2 během načítání zachovává zaměření a další spuštění je blokované. V prohlížeči bez backendu bylo ověřeno oznámení nedostupného stavu, zachování zaměření po obnovení a mobilní přechod klávesou Enter na nadpis ACE-Step. Build prošel. Stažení, licenční potvrzení a čtečka nebyly součástí zkoušky.

## Karty souhrnu Statistik – 14. 11. 2026

Pět skutečně dostupných počtů získalo rozlišovací ikony; textové názvy a sémantika definičního seznamu zůstaly zachované. V izolované instanci byl souhrn s daty zkontrolován na desktopu a jeho karty při šířce 320 px nepřetékaly. Rozbalená historie zobrazila textové souhrny i přístupné názvy grafů pro dostupné vzorky CPU, RAM a GPU. Build a testy segmentů historie a souhrnu prošly. Případ všech nedostupných vzorků a čtečka nebyly při této kontrole samostatně ověřeny.

## Přechody z historie – 14. 11. 2026

Historie ve Statistikách a Nastavení je propojena s navigací aplikace; událost zprávy může otevřít její aktuální detail, ostatní dostupné odkazy vedou na příslušnou stránku. Tlačítko rozbalení má jednoznačný přístupný název a vazbu na obsah. V izolované instanci byl klávesnicí ověřen přechod ze Statistik na konkrétní syntetickou zprávu a zaměření ovládání návratu. Rozbalení v Nastavení bylo ověřeno, ale testovací backend už při této kontrole nebyl dostupný, takže samotný přechod z Nastavení nebyl samostatně vyzkoušen. Build a tři související frontendové testovací soubory prošly; čtečka použita nebyla.

Po opětovném spuštění izolovaného backendu byl klávesou Enter ověřen také přechod z historie v Nastavení na aktuální detail téže syntetické zprávy; zaměření přešlo na tlačítko návratu. Po přechodu do Statistik a následném běžném otevření Zpráv se zobrazil seznam, nikoli dříve otevřený detail. Čtečka ani ostatní typy odkazů nebyly při této kontrole zkoušeny.

## Popisek hledání zpráv – 14. 11. 2026

Tlačítko hledání bylo přesunuto mimo popisek pole, aby jeho název nebyl součástí názvu pole. Strom přístupnosti nyní uvádí samostatně „Hledat ve zprávách“ a „Hledat“. Při šířce 320 px bylo ověřeno zobrazení pole a tlačítka vedle filtru, zadání textu, přechod Tabem na tlačítko a odeslání Enterem. Backend byl při tomto testu nedostupný, proto nebyly ověřeny výsledky hledání. Build prošel; skutečná čtečka nebyla použita.

S dostupným izolovaným backendem a jednou syntetickou zprávou bylo následně ověřeno hledání bez shody, nalezení zprávy tlačítkem, kombinace se stavem „Nerozhodnuté“ a vymazání filtrů. Při vymazání se dříve ztratilo zaměření, protože tlačítko zmizelo; nyní se vrací do pole hledání. Opakovaná zkouška Enterem potvrdila prázdné pole, návrat zprávy a zaměření pole. Build prošel; čtečka nebyla použita.

## Filtry knihovny textů – 14. 11. 2026

Tlačítka hledání a zrušení filtrů zůstávají při nedostupnosti zaměřitelná a hlásí svůj stav; obsluha i odeslání formuláře nedostupnou akci odmítnou. V izolované instanci bylo ověřeno hledání bez shody, zrušení filtru Enterem a návrat syntetického textu. Zaměření zůstalo na označeném nedostupném tlačítku a opakovaný Enter nic nezměnil. Build prošel; čtečka ani všechny kombinace filtrů nebyly ověřeny.

## Dostupnost čtečky – 14. 11. 2026

Mimo sandbox je dostupná Orca 50.3 a AT-SPI2 2.60.4. V sandboxu se Orca nepřipojila ke službě přístupnosti; mimo něj výpis aplikací fungoval, ale v daném okamžiku nezahrnoval testovací prohlížeč. Samotný výpis a strom přístupnosti nejsou zkouškou hlasového výstupu ani ovládání Orcou. Je stále nutné propojit čtečku s testovacím prohlížečem a provést požadované scénáře.

Následně byla otevřena izolovaná aplikace ve vestavěném prohlížeči Codexu a výpis AT-SPI opakován. Výpis uváděl aplikaci Codex, ale samostatný prohlížeč ne; v této relaci nebyl k ovládání nabídnut jiný prohlížeč. Toto samo neprokazuje, zda je obsah vestavěného prohlížeče dostupný přes strom Codexu, ani nezaznamenává žádný výstup Orcy. Testovací servery byly ukončeny.

Při další diagnostice byla testovací stránka otevřena a strom aplikace Codex prohledán systémovým AT-SPI: zpřístupněno bylo sedm uzlů, žádný s názvem NewsRS. Služba současně vypsala varování o dvou nedostupných soketech. To omezuje průkaznost zjištění; hlasový výstup Orcy ani jednotlivé scénáře tím ověřeny nejsou.

## Vybrané páry kontrastu – 14. 11. 2026

Výpočtem relativní luminance z aktuálních neprůhledných CSS proměnných byly zkontrolovány texty na stavovém tyrkysovém pozadí: tmavý motiv 5,46:1 a světlý 5,29:1. Tlumený text na sekundárním panelu vychází 7,49:1 a 5,58:1. Tyto čtyři dvojice překračují 4,5:1; výpočet nezahrnuje průhlednost, přechody, interakční stavy, všechny součásti ani vizuální kontrolu indikátoru zaměření. Aktivní stránka v navigaci má kromě vzhledu také `aria-current="page"`.

## Dlouhé údaje v seznamech – 14. 11. 2026

Odstraněno společné třířádkové oříznutí odstavců `.article-list`, které se vztahovalo i na seznamy agentních žádostí, modelů a dalších provozních údajů. Dlouhá slova se mohou zalomit. Build prošel; jednotlivé seznamy a jejich mobilní rozložení nebyly po této globální změně všechny znovu vizuálně zkontrolovány. U některých seznamů proto může přibýt svislé posouvání.

Na kopii syntetické databáze byla následně zobrazena žádost o načtení VST3 s dlouhou fiktivní cestou. Při šířce 320 px měl odstavec přibližně 14 řádků bez ořezu a hlavní oblast nepřetékala vodorovně; snímek ukázal konec cesty a tlačítka žádosti. Žádost nebyla potvrzena ani spuštěna. Ostatní seznamy tím nejsou pokryté.

Po posledních změnách filtrů a společných stylů znovu prošlo všech 26 frontendových testovacích souborů a samostatný build obrazového výstupu. Tyto testy neověřují vykreslení všech seznamů, chování čtečky ani skutečný výstup do OBS.

## Nedostupná historie počítače – 14. 11. 2026

První neúspěšné načtení historie se nyní rozlišuje od úspěšně načtené prázdné historie. Po předchozím úspěšném načtení zůstávají při chybě zobrazené vzorky s upozorněním na jejich původ. V prohlížeči byl ověřen první výpadek po návratu na Statistiky: historie uvedla nedostupnost bez tvrzení o prázdných či dříve načtených vzorcích. Build a test segmentů historie prošly. Samostatná prohlížečová zkouška následného výpadku po úspěšném načtení a čtečka zůstávají otevřené.

Následná zkouška načetla vzorky, zastavila izolovaný backend a po pravidelném obnovení ukázala upozornění „Historii nyní nelze načíst. Zobrazeny jsou poslední načtené vzorky.“ s původními grafy. Po opětovném spuštění backendu upozornění zmizelo a zobrazily se nově načtené vzorky; protože historie je v paměti backendu, po restartu začala znovu. Čtečka nebyla použita.

Při další zkoušce vracela izolovaná testovací odpověď dva časové vzorky s nedostupnými hodnotami CPU, RAM i GPU. U všech tří grafů se zobrazilo „Žádná hodnota v této historii není dostupná“ a grafy neobsahovaly vymyšlené číselné hodnoty; jejich přístupné názvy uváděly časový rozsah a význam mezer. Šlo o syntetickou odpověď, nikoli měření zařízení nebo zkoušku čtečkou.

## Návrat z historie ke zdrojům – 14. 11. 2026

V izolované instanci zůstal rozepsaný název a adresa zdroje zachován při přechodu do Statistik, otevření konkrétní zprávy z historie a návratu do správy zdrojů. Správa se mezi tím skryje a znovu otevře; zkušební zdroj nebyl uložen. Opraveno ztracené zaměření při otevření a zavření správy: Enter nyní přesune zaměření na její nadpis a tlačítko návratu je vrátí na „Spravovat zdroje“. Oba přechody byly samostatně ověřeny; build prošel. Čtečka ani další rozepsané typy formulářů tím ověřeny nejsou.

Potvrzení odstranění zdroje nově přesouvá zaměření na zrušení jen při otevření, nikoli při každém překreslení. Po zrušení se zaměření vrací na původní tlačítko odstranění, případně na nadpis správy, pokud tlačítko není dostupné. V izolované instanci byl ověřen přesun na zrušení, Tab na potvrzení a návrat po zrušení. Odstranění nebylo provedeno; překreslení při otevřeném potvrzení ani čtečka nebyly samostatně zkoušeny. Build prošel.

Při další zkoušce zůstalo zaměření na potvrzovacím tlačítku i po více než 30 sekundách otevřeného dialogu; Shift+Tab a Enter následně potvrzení zrušily a vrátily zaměření na odstranění zdroje. Nebylo prokázáno, že během intervalu nastalo překreslení samotné položky, proto nejde o úplné ověření souběžné změny zdroje. Odstranění nebylo provedeno.

Na samostatné kopii testovací databáze byl poté během otevřeného potvrzení přímo změněn název zdroje. Po pravidelném načtení se nový název objevil i v potvrzovací skupině a zaměření zůstalo na potvrzovacím tlačítku; zrušení jej vrátilo na akci zdroje s novým názvem. Přímá testovací úprava databáze neověřuje verzování API ani výsledek pokusu o odstranění; zdroj nebyl odstraněn.

Pokus o navazující UI zkoušku verzovaného konfliktu nebyl dokončen: backend odmítl vytvoření testovacího zdroje z vývojového původu na portu 5182 a otevření výchozího povoleného portu 5173 ve vestavěném prohlížeči skončilo chybou. Zkušební zdroj nebyl vytvořen ani odstraněn. Konflikt odstranění zůstává k ověření v dostupném povoleném původu.

Zkouška byla následně provedena na kopii dat s testovacím backendem výslovně nastaveným na místní původ portu 5182. Po otevření potvrzení byl zdroj změněn verzovaným API a zastaralé odstranění server odmítl s pokynem obnovit seznam. Zjištěná ztráta zaměření při chybě byla opravena: opakovaný konflikt vrátil zaměření na „Zrušit“. Po obnovení stavu byl syntetický zdroj úspěšně odstraněn a zaměření přešlo na hledání zdrojů. Build prošel. Nejde o test produkční konfigurace ani čtečky.

Po odeslání formuláře přidání zdroje se nyní zaměření vrací na název zdroje. V izolované instanci bylo ověřeno úspěšné přidání syntetického zdroje i odmítnutí duplicitní adresy: při chybě se zadání zachovalo a zaměření vrátilo do formuláře. Build prošel. Chybové hlášení se stále nachází v sousedním panelu uložených zdrojů; jeho umístění a oznámení čtečkou vyžaduje další kontrolu.

Chyba přidání byla následně přesunuta přímo do formuláře a propojena s polem názvu pomocí `aria-describedby`; chyby dalších operací zůstávají v panelu seznamu. Při opakované syntetické duplicitě se hlášení zobrazilo ve formuláři jako `role="alert"`, zadání i zaměření zůstaly zachované a vazba pole na hlášení byla ověřena v DOM. Build prošel; oznámení skutečnou čtečkou nebylo ověřeno.

## Rozestupy playlistu – 14. 11. 2026

Při porovnání desktopu se schváleným konceptem byla zachována struktura pořadí a souhrnu vedle sebe s reálnými údaji a pravidly. Odstraněna zbytečná výška prázdného oznámení přesunu a zvýrazněny a odděleny nadpisy pořadí a přidání skladby. Při 320 px hlavní obsah nepřetékal vodorovně a ovládání přidání zůstalo dostupné posunem. Build prošel. Porovnání použilo jednu syntetickou položku a nezahrnuje dlouhý seznam, poslech ani čtečku.

Hledání skladeb k přidání nyní zachovává zaměření tlačítek při načítání a po zrušení filtru; nepovolené opakování odmítá obsluha včetně odeslání formuláře. V izolované instanci bylo ověřeno hledání bez shody, zrušení Enterem a neúčinné opakování na označeném nedostupném tlačítku. Build prošel; zkouška nepokrývala zpomalené načítání ani čtečku.

Při následné zkoušce testovací backend zdržel konkrétní hledání o tři sekundy. Dva rychlé Entery na tlačítku vytvořily podle testovacího záznamu jediný požadavek; během čekání bylo tlačítko označené jako nedostupné a zůstalo zaměřené i po dokončení. Čtečka nebyla použita.

Se syntetickou odpovědí obsahující 55 položek byla ověřena druhá stránka pořadí. Původně se zaměření ztratilo na nativně deaktivovaném tlačítku; po úpravě zůstává na označeném nedostupném tlačítku a opakovaná krajní akce je blokována. Klávesnicí byly ověřeny přechody na první a poslední stránku. Při 320 px druhá stránka obsahovala pět položek a hlavní obsah nepřetékal vodorovně. Build prošel. Zkouška nepokrývala přesun mezi stránkami, skutečné soubory ani čtečku.

Následně byl na syntetickém verzovaném backendu ověřen přesun 50. položky tlačítkem dolů na pozici 51: aplikace přešla na druhou stránku, ohlásila pozici a zachovala zaměření na přesunuté položce. Přesunem nahoru se položka vrátila na pozici 50, stránka i zaměření se vrátily odpovídajícím způsobem. Testovací backend uchovával pořadí jen v paměti; nejde o ověření skutečných zvukových souborů, produkčního úložiště ani čtečky.

Na syntetickém backendu byl také vyvolán konflikt pořadí změnou revize mezi načtením a přesunem. Zastaralý přesun byl odmítnut a aplikace vyzvala k obnovení; zaměření se nyní při chybě přesunu vrací na tlačítko obnovy. Po obnovení se načetlo aktuální pořadí. Tlačítko obnovy zůstává během načítání zaměřitelné a opakování je blokované; samostatný Enter po úpravě zachoval zaměření. Build prošel. Backendová souběžnost skutečného úložiště ani čtečka nebyly touto syntetickou zkouškou ověřeny.

Po úpravách prošlo pět frontendových testovacích souborů pro pravidla, délku, koordinaci přehrávání a náhled a všech 10 integračních testů `test_playlist.py` s dočasnou databází. Backendové testy zahrnují revize, úpravy pořadí, souběžné přidání a konzistentní čtení při souběhu. Neověřují samotné grafické rozhraní ani poslech.

Při synteticky prázdném playlistu dostupný backend zobrazil prázdný stav, nulový souhrn a formulář pro přidání. Text prázdné nabídky byl zpřesněn tak, aby při prázdném playlistu nenaznačoval, že skladby již mohou být v něm; upravené znění bylo ověřeno v prohlížeči a build prošel. Přidání skutečné skladby ani čtečka nebyly součástí této zkoušky.

## Odkazy v modelech – 14. 11. 2026

Při opětovném srovnání s návrhem zůstaly dostupné zdroje modelů, skutečné licenční informace i agentní správa. Odkazy v obsahu karet nyní používají barvu motivu a jsou podtržené místo výchozích barev prohlížeče. Barva byla ověřena v obou motivech; při 320 px hlavní obsah nepřetékal vodorovně. Build prošel. Licenční potvrzení ani příprava modelu nebyly spuštěny a čtečka nebyla použita.

## Úvod Streamu – 14. 11. 2026

Desktopové zobrazení bez backendu bylo znovu porovnáno s konceptem: stav OBS je výslovně neznámý a jednotlivé hodnoty nedostupné. Úvodní popis nově zmiňuje sledování OBS vedle návrhů kvality. Při 320 px se text zalomil a hlavní obsah nepřetékal vodorovně. Build prošel; neproběhlo spojení s OBS ani ověření čtečkou.

## Struktura popisků – 14. 11. 2026

Po opravě hledání zpráv prošla zdrojové TSX soubory omezená textová kontrola doslovně zapsaných prvků `label`: nenašla popisek obsahující tlačítko ani více vstupních prvků. Nejde o plnohodnotný parser JSX ani o audit přístupných názvů; dynamicky sestavené komponenty, vazby přes `htmlFor`, čtečku a další typy chyb tato kontrola nepokrývá.

Po pozdějších změnách ovládání playlistu, formulářů a stylů znovu prošlo všech 26 frontendových testovacích souborů a `git diff --check` pro sledované soubory. Testy samy neprokazují vizuální ani čtečkovou regresi; kontrola diffu nezahrnuje nesledované soubory.

Omezená kontrola viditelných `aria-labelledby`, `aria-describedby` a `aria-controls` v Přehledu bez backendu nenašla odkazy na neexistující ID. Průchod ostatními stránkami přerušilo časové vypršení ovládání prohlížeče; výsledky těchto stránek nejsou doloženy. Kontrola sama neověřuje správnost textů, skryté stavy ani čtečku.

Následný průchod s dostupným izolovaným backendem zkontroloval viditelné vazby těchto tří atributů na všech devíti hlavních stránkách v jejich výchozích stavech; chybějící ID nenalezl. Výsledek nezahrnuje všechny rozbalené oblasti, chybové a potvrzovací stavy, duplicity ID ani správnost oznámení skutečnou čtečkou.

Samostatná kontrola všech ID v DOM při postupném otevření osmi dalších hlavních stránek po Přehledu nenašla duplicity, a to ani se zachovanými skrytými částmi Zpráv a Nastavení. Duplicity nebyly nalezeny ani při současně otevřené frontě a historii v Nastavení. Jde o konkrétní výchozí a dva rozbalené stavy; další kombinace a skutečná čtečka zůstávají mimo rozsah.

V další izolované zkoušce byl po předchozím otevření Zpráv vyvolán přímý detail syntetické zprávy z historie Statistik. V tomto stavu nebyla nalezena duplicitní ID ani chybějící cíle viditelných vazeb `aria-labelledby`, `aria-describedby` a `aria-controls`. Po rozbalení historie znění zůstala ID jedinečná. Správnost výstupu skutečné čtečky tím ověřena není.

Průchod stromem přístupnosti devíti hlavních stránek ve výchozích stavech nenašel viditelné tlačítko bez uvedeného názvu. Jde o omezené vyhledání prázdných názvů ve výpisu prohlížeče; neověřuje výstižnost názvů, rozbalené či chybové stavy ani skutečné hlášení čtečkou.

Obdobná kontrola výpisu prohlížeče pro viditelná textová pole, výběry, posuvníky a zaškrtávací či přepínací prvky ve výchozích stavech devíti stránek nenašla prázdný název. Neověřuje výstižnost názvů, všechny rozbalené stavy ani skutečnou čtečku.

## Ochrana rozepsaného textu – 14. 11. 2026

V izolované instanci byl vyplněn syntetický název a text písně a vyvolán přechod na Playlist. Aplikace zobrazila potvrzení upozorňující na neuložený text; po jeho zrušení zůstala stránka Texty otevřená a obě hodnoty zachované. Uložení, přijetí odchodu ani čtečka nebyly součástí zkoušky.

## Nastavení – kontrola záloh a historie

Desktopová oblast záloh byla znovu porovnána s návrhem. Při dostupném izolovaném backendu zobrazila prázdný seznam a akci vytvoření zálohy; při nedostupném backendu upozornila na nedostupný stav a vytvoření zablokovala. Při šířce 320 px hlavní obsah nepřetékal a přes vodorovnou nabídku bylo možné otevřít historii. Vytvoření ani obnova zálohy a práce se čtečkou nebyly v této kontrole provedeny.

Další pokus o dokončení obnovy přes rozhraní použil oddělenou kopii syntetické databáze a dvou testovacích záloh. Po aktivaci obnovy přestalo ovládání vestavěného prohlížeče odpovídat; potvrzovací dialog nebylo možné jeho dostupným rozhraním převzít. V záznamu backendu nebyl požadavek na obnovu a v testovací složce nepřibyla nová obnovená složka. Dokončení obnovy přes uživatelské rozhraní tím zůstává neověřené; neprokazuje to samo o sobě chybu aplikace.

Tlačítko obnovy místní zálohy zůstává při zaneprázdnění nebo výpadku zaměřitelné, oznamuje nedostupnost a obsluha takové spuštění odmítá. V izolované instanci bylo tlačítko zaměřeno klávesnicí, backend zastaven a po oznámení výpadku zůstalo zaměření zachováno. Enter při nedostupném stavu neotevřel potvrzení a zaměření neztratil. Build prošel. Samotný průběh obnovy ani výstup skutečné čtečky tato zkouška neověřila.

## Historie rozhodnutí skladeb

Tlačítka historie mají nyní přístupný název s pořadím a názvem skladby; při načítání zůstávají zaměřitelná a souběžné načtení téže historie je blokováno. V izolované instanci se dvěma stejnojmennými syntetickými skladbami bylo ověřeno rozlišení v přístupném stromu, otevření historie druhé skladby Enterem a zachování zaměření. Zavření Enterem bylo ověřeno při 320 px bez vodorovného přetečení hlavního obsahu. Build prošel. Zpožděné načítání a skutečná čtečka při této zkoušce ověřeny nebyly.

Také stránkování historie uvádí v přístupném názvu příslušnou skladbu a zachovává zaměření během načítání i na krajní stránce. V kopii syntetické databáze s doplněnými rozhodnutími byly klávesnicí ověřeny přechody na druhou stránku a zpět, označení krajních tlačítek jako nedostupných a odmítnutí dalšího Enteru na poslední stránce. Build prošel; skutečná čtečka a uměle zpomalené načítání ověřeny nebyly.

Při změně rozhodnutí během načítání historie se nyní nedostupnost tlačítka zachová až do dokončení původního požadavku; zastaralá odpověď historii neotevře. Na izolované kopii dat se záměrně dvanáctisekundovým zdržením byla změna syntetického rozhodnutí načtena během požadavku: tlačítko zůstalo nedostupné, stará odpověď neotevřela historii a po dokončení šlo historii znovu otevřít. Build prošel. Změna byla pro účely zkoušky zapsána přímo do testovací databáze; čtečka ani souběžná rozhodnutí přes API nebyly součástí testu.

## Omezení pohybu – zdrojová kontrola

Ve zdrojích CSS je nalezena jediná pojmenovaná animace, prolínání snímku scény; `styles.css` ji při `prefers-reduced-motion: reduce` vypíná a načítá se také pro samostatný vizuální výstup. `studio.css` pro hlavní aplikaci navíc při stejné volbě zkracuje animace a přechody a vypíná plynulé posouvání. Nalezená volání `scrollIntoView` a `scrollTo` nevynucují chování `smooth`; posouvání při přetahování playlistu je přímo řízeno pohybem ukazatele. Jde o textovou kontrolu zdrojů, nikoli o praktický test systémové preference, videoobsahu nebo všech stavů. Dostupné ovládání testovacího prohlížeče nenabídlo změnu preference pohybu, proto její reálné vykreslení zůstává ověřit.

## Rozhodování o skladbě a zaměření

Akce schválení, zamítnutí a návratu mezi návrhy zůstávají při dočasné nedostupnosti zaměřitelné, oznamují ji a nedostupné spuštění je odmítnuto. Pokud úspěšné rozhodnutí odstraní zaměřené tlačítko, zaměření přejde na historii dané skladby, případně na knihovnu, pokud skladba zmizí vlivem filtru; při jiném uživatelském zaměření se nepřebírá. V izolované instanci bylo klávesnicí ověřeno vrácení syntetické skladby mezi návrhy, zamítnutí při filtru návrhů a oba uvedené cíle zaměření. Po výpadku backendu zůstalo nedostupné tlačítko zaměřitelné a Enter jej nespustil. Build prošel. Chyba vzniklá až po odeslání, souběžný konflikt a skutečná čtečka nebyly touto zkouškou ověřeny.

Výsledek rozhodnutí a případná chyba jsou nyní přímo u knihovny. Po chybě je zde také obnovení stavu; úspěšné načtení nahradí chybu zprávou vyzývající ke kontrole a zachová zaměření na tlačítku. Na izolované kopii databáze vyvolala souběžná změna rozhodnutí odmítnutí zastaralé revize; hlášení bylo v knihovně a následné obnovení zobrazilo nový stav. Souběh byl pro opakovanou zkoušku vyvolán pomocným testovacím middlewarem a přímým zápisem do testovací databáze. Build prošel; přerušení spojení po zápisu a skutečná čtečka zůstávají neověřeny.

Po chybě odpovědi rozhodnutí jsou další akce u skladeb pozastavené do výslovného úspěšného obnovení knihovny; zpráva navádí také ke kontrole playlistu. Pomocný testovací middleware po skutečném uložení syntetického rozhodnutí nahradil úspěšnou odpověď chybou 503. Rozhraní zobrazilo pokyn, další Enter odmítlo a po obnovení ukázalo uložený návrh; databáze obsahovala jedno nové rozhodnutí. Build prošel. Šlo o simulaci chybové odpovědi po zápisu, nikoli skutečné přerušení sítě ani test čtečkou.

Potřeba ověřit nejisté rozhodnutí nyní zůstává ve společném rámci aplikace i po přechodu z Generování na jinou stránku a zpět. V izolované instanci po simulované chybě odpovědi přechod přes Playlist zachoval upozornění i blokování rozhodnutí; výslovné obnovení knihovny načetlo stav a blokování uvolnilo. Build prošel. Stav se uchovává pouze v paměti této otevřené aplikace, nikoli po opětovném načtení nebo zavření karty; skutečná čtečka nebyla použita.

Následně byl doplněn příznak v `sessionStorage` ještě před odesláním rozhodnutí. V izolované instanci po simulované chybné odpovědi zůstalo po znovunačtení stránky upozornění i blokování dalších rozhodnutí; po úspěšném obnovení knihovny se příznak odstranil a nevrátil se ani po dalším znovunačtení. Build prošel. Uložení je omezené na relaci dané karty; při nedostupném úložišti zůstává ochrana pouze v paměti a zavření karty či jiná karta nejsou pokryté. Přerušení přímo během probíhajícího požadavku a čtečka nebyly tímto testem ověřeny.

Zpráva po obnovení knihovny výslovně upozorňuje, že předchozí požadavek může ještě dobíhat, a doporučuje zkontrolovat historii skladby a playlist. Sestavení prošlo. Pokus o znovunačtení během uměle zpožděného požadavku se nepodařilo dokončit jako zamýšlený souběh; tímto zůstává chování v uvedeném okamžiku neověřené.

Opakovaný pokus s třicetisekundovým zpožděním zobrazil probíhající ukládání. Vyvolané znovunačtení ve vestavěném prohlížeči nevedlo k prokazatelnému novému načtení stránky; původní stránka po doběhnutí zobrazila úspěšné rozhodnutí. Neprokazuje to chování po vynuceném přerušení karty ani příčinu, proč se načtení neuskutečnilo.

Tlačítko přidání schválené skladby do playlistu nyní při dočasné nedostupnosti zůstává zaměřitelné a obsluha kontroluje podmínky před spuštěním. Na oddělených obnovených syntetických datech byla dvakrát klávesnicí zvolena skladba již přítomná v playlistu: aplikace to oznámila a zaměření zůstalo na tlačítku. Build prošel. Zkouška nepřidala novou skladbu a neověřila zpoždění, výpadek při zápisu ani čtečku; při nejisté odpovědi existující hlášení vyzývá ke kontrole playlistu.

V navazující zkoušce byl na oddělené kopii syntetických dat vyprázdněn playlist a schválená skladba přidána klávesou Enter. Rozhraní ohlásilo přidání, zaměření zůstalo na tlačítku a položka byla vidět na stránce Playlist. Po dalším Enteru obsahovala testovací databáze jednu položku s jedním unikátním ID skladby. Zkouška nepokrývala zpoždění či výpadek během zápisu, poslech ani čtečku.

V další izolované zkoušce pomocný middleware nahradil úspěšnou odpověď přidání chybou 503 po skutečném zápisu. Rozhraní vyzvalo ke kontrole playlistu; opakovaný Enter znovu načetl playlist a oznámil, že skladba již existuje. Testovací databáze obsahovala jedinou položku. Zkouška simuluje chybnou odpověď po zápisu, nikoli skutečné přerušení sítě nebo čtečku.

## Řádky fronty v Přehledu

Po porovnání se schváleným návrhem má náhled fronty oddělené řádky se zvýrazněným názvem, délkou a případným textovým upozorněním. Zachované zůstává číslování seznamu i informace o stáří a původu údajů. Desktopový vzhled byl zkontrolován se syntetickou položkou; při 320 px v obou motivech hlavní obsah nepřetékal vodorovně. Build a test validace náhledu prošly. Dlouhé názvy, všechny stavy upozornění a skutečná čtečka nebyly v této kontrole samostatně zkoušeny.

Další kontrola při 320 px použila syntetickou odpověď s 208 znaky bez mezer a současně čtyřmi nevyhovujícími příznaky položky. V obou motivech se název vešel bez vodorovného přetečení řádku i hlavního obsahu a bylo přítomné textové „Vyžaduje kontrolu“. Strom přístupnosti obsahoval celý název, délku a upozornění. Nejde o ověření hlasového výstupu čtečky ani všech kombinací stavů.

## Typografie detailu textu

Po opětovném porovnání s návrhem má detail výraznější název a samotné znění používá základní velikost písma a hlavní barvu textu; zdrojová metadata zůstávají vizuálně podřízená. Desktop byl zkontrolován se syntetickým textem, na šířce 320 px hlavní obsah v obou motivech nepřetékal. Build prošel. Dlouhé texty, editor a čtečka nebyly touto dílčí kontrolou samostatně ověřeny.

Následně byl v oddělené testovací databázi připraven syntetický návrh s dlouhým názvem bez mezer a textem o 3 480 znacích s dlouhými slovy a novými řádky. Při 320 px detail ani editor nepřetékaly vodorovně, editor obsahoval všech 3 480 znaků a po zrušení zůstal text zachovaný a zaměření se vrátilo na Upravit. Nešlo o zkoušku uložení ani čtečkou; data byla upravena přímo pouze v testovací kopii.

Na další oddělené kopii byl tentýž dlouhý návrh při 320 px doplněn a uložen přes rozhraní. Oznámení potvrdilo uložení, detail obsahoval 3 492 znaků včetně doplněného konce a zaměření se vrátilo na Upravit; hlavní obsah nepřetékal. Testovací databáze obsahovala druhou verzi ve stavu návrhu se stejnou délkou a koncem. Čtečka a uložení schváleného textu nebyly v této zkoušce použity.

Při samostatném schválení syntetického návrhu se po obnovení detailu původně ztratilo zaměření. Schvalovací tlačítko nyní během práce zůstává zaměřitelné a po jeho odstranění se zaměření vrací k detailu textu. Opakovaná zkouška Enterem potvrdila oznámení schválení a zaměření na Upravit. Build a testy zadání textového generování prošly; chybový a filtrovaný stav ani čtečka nebyly v této zkoušce samostatně ověřeny.

Pokud schválený text zmizí z filtru návrhů, zaměření se nově vrací na knihovnu místo případně jiného vybraného textu. V oddělené instanci zůstala po schválení jediného syntetického návrhu filtrovaná knihovna prázdná, zobrazila oznámení a dostala zaměření. Build prošel. Varianta s dalšími návrhy ani čtečka nebyly touto zkouškou samostatně ověřeny.

Při navazující zkoušce s dvěma syntetickými návrhy po schválení prvního zůstal ve filtru druhý a detail jej zobrazil; zaměření přesto přešlo na knihovnu, nikoli na akci druhého textu. Druhý návrh byl připraven přímou změnou pouze v oddělené testovací databázi. Čtečka nebyla použita.

Chyba výslovného schválení se nyní zobrazuje u odpovídajícího textu v detailu a schvalovací tlačítko na ni odkazuje pomocí `aria-describedby`. Simulovaný konflikt 409 při 320 px zachoval zaměření tlačítka, zobrazil hlášení v detailu a hlavní obsah nepřetékal. Build a testy zadání textového generování prošly. Šlo o syntetickou chybovou odpověď; skutečná čtečka nebyla použita.

K chybě schválení přibylo místní tlačítko pro obnovení textů. Při syntetickém konfliktu 409 Enter na této akci znovu načetl detail a předal zaměření knihovně; původní chybové hlášení se odstranilo. Build prošel. Selhání samotného obnovení ani čtečka nebyly v této zkoušce samostatně ověřeny.

Při následné zkoušce byl po syntetickém konfliktu testovací backend zastaven a obnova spuštěna Enterem. Knihovna oznámila, že seznam není dostupný, detail uvedl nedostupnost a zaměření přešlo na knihovnu. Skutečná čtečka ani obnovení po návratu spojení nebyly součástí této zkoušky.

K chybě nedostupného seznamu bylo doplněno přímé tlačítko obnovy. Po zastavení a opětovném spuštění izolovaného backendu Enter na tlačítku načetl seznam i detail a vrátil zaměření knihovně. Build prošel. Čtečka a všechny kombinace rozpracovaných formulářů nebyly touto zkouškou ověřeny.

Skutečná kontrola verze na testovacím backendu byla následně vyvolána vložením novější syntetické revize do oddělené databáze po načtení detailu. Zastaralé schválení bylo odmítnuto, chyba se zobrazila u textu a místní obnova načetla nové znění; zaměření přešlo na knihovnu. Obě testovací revize zůstaly návrhy. Souběžná změna byla vytvořena přímo v testovací databázi, nikoli druhým klientem přes API; čtečka nebyla použita.

Stav nejistého výsledku textové změny nyní zůstává při navigaci mezi stránkami v paměti společného rámce. Při simulované chybě odpovědi po schválení syntetického textu zůstalo po přechodu přes Playlist a zpět upozornění i blokování schvalování; po obnovení seznamu bylo nabídnuto výslovné potvrzení kontroly. Build prošel. Stav není uchován po znovunačtení či zavření karty; rozepsaný obsah se při výslovně potvrzeném opuštění stránky může ztratit. Čtečka nebyla použita.

Při zkoušce přechodu během zpomaleného schvalování byl nalezen zastaralý seznam po návratu: dokončení požadavku jej neobnovilo. Probíhající změna je nyní sdílena rámcem, nelze během ní potvrdit dokončenou kontrolu a po známém výsledku se nově připojený panel znovu načte. Opakovaný scénář s osmivteřinovým zpožděním zobrazil při návratu blokování a po dokončení aktuální schválenou verzi. Build a všech 26 frontendových testovacích souborů prošly. Chyba potvrzená po odpojení původního panelu a čtečka nebyly tímto scénářem ověřeny.

## Ikony provozu Streamu

Karty Stav OBS a Živá režie mají ikony sjednocené s ostatními obrazovkami; nadpisy a skutečné stavové údaje zůstávají zachované. Při 320 px nebylo zjištěno vodorovné přetečení hlavního obsahu. Build, testy monitoru OBS a grafových dat prošly. Připojené OBS ani čtečka nebyly součástí této kontroly.

## Regrese po dalších úpravách

Po úpravách historie a rozhodování o skladbách, náhledu fronty, typografie textu a ikon Streamu znovu prošlo všech 26 frontendových testovacích souborů. `git diff --check` nenašel chyby ve sledovaných změnách. Pracovní strom obsahuje i nesledované soubory, které tato kontrola diffu nepokrývá. Testy samy nedokládají úplnou vizuální, klávesnicovou ani čtečkovou regresi.

Po dalších úpravách textů a generování prošel omezený mobilní průchod všech devíti hlavních stránek při 320 px: každá měla jeden viditelný H1 a hlavní oblast nepřetékala vodorovně. Použita byla izolovaná testovací databáze a výchozí stavy stránek; detailní interakce a čtečka tím ověřeny nejsou.

Cílený serverový průchod `test_playlist.py`, `test_system_history.py`, `test_lyrics.py` a `test_music_queue_visibility.py` prošel 28 testy. Testovací klient vyžadoval spuštění mimo síťové omezení sandboxu. Výsledek pokrývá uvedené testy, nikoli celou backendovou sadu nebo grafické rozhraní.

Po následných úpravách schvalování a obnovy textů znovu prošlo 26 frontendových testovacích souborů, 14 serverových testů `test_lyrics.py` a `git diff --check` pro sledované soubory. Tyto výsledky nejsou testem čtečkou ani úplnou vizuální regresí.

Statistiky byly znovu porovnány s návrhem v dostupném stavu: karty používají skutečné počty a uvádějí čas načtení, stav počítače i historie mají samostatné nadpisy. Při 320 px hlavní obsah nepřetékal a strom přístupnosti obsahoval názvy měření. Počty pocházely z izolované testovací databáze; stav počítače pocházel ze skutečného prostředí běhu. Tato kontrola nepokrývala čtečku, další konfigurace zařízení ani všechny stavy historie.

Zprávy byly znovu porovnány s návrhem se dvěma syntetickými položkami. Desktop zobrazil vedle sebe zdroje, seznam a detail s rozhodnutími; na šířce 320 px hlavní obsah nepřetékal a přístupné názvy položek rozlišovaly pořadí, zdroj a datum nebo jeho nedostupnost. Tato kontrola zahrnovala dostupný stav a nenahrazuje test všech akcí ani čtečky.

## Původ obrazových prvků

Zdrojová kontrola TSX a CSS nenašla načítání fotografií z RSS ani libovolných vzdálených obrázkových adres v hlavních stránkách. Zástupné prvky používají ikony a CSS; obrazové scény používají místní `/api/v1/visual/assets/.../content` a při chybě zobrazují textovou náhradu. Samostatný obrazový most omezuje `img-src` a `media-src` na vlastní původ. Jde o kontrolu zdrojů, nikoli právní posouzení uživatelem importovaných médií nebo úplný audit síťové komunikace.

Modely byly znovu porovnány s návrhem v dostupném stavu. Přehled obsahuje YuE2, ACE-Step i agentní správu; ve stromu přístupnosti jsou samostatné nadpisy zdrojů, licence a přípravy. Při 320 px hlavní obsah nepřetékal. Testovací backend použil oddělenou databázi, ale informace o prostředí modelů pocházely ze skutečného prostředí běhu; žádný import, stažení ani potvrzení licence nebyly spuštěny. Čtečka a všechny stavy operací nebyly ověřeny.

## Řádky fronty generování

Po dalším porovnání s návrhem jsou jednotlivé úlohy ve frontě vizuálně oddělené a jejich názvy výraznější. Stav a parametry zůstávají převzaté z dostupných údajů aplikace. Desktopový vzhled byl ověřen se dvěma dokončenými syntetickými úlohami; při 320 px hlavní obsah nepřetékal v žádném z obou motivů. Build a testy zadávání hudební úlohy prošly. Ostatní stavy úloh a čtečka nebyly v této kontrole samostatně ověřeny.

Úlohy jsou nyní označeny pořadím na aktuální stránce a přístupné názvy zobrazení zadání, opakování a zrušení zahrnují pořadí i název. U dvou stejnojmenných dokončených syntetických úloh byl ve stromu přístupnosti ověřen rozdílný název tlačítek; Enter otevřel zadání druhé a ponechal na něm zaměření. Při 320 px hlavní obsah nepřetékal. Build prošel. Zrušení a opakování úloh ani skutečná čtečka nebyly v této zkoušce spuštěny.

Při zrušení čekající syntetické úlohy byla následně zjištěna ztráta zaměření. Tlačítko zrušení nyní během požadavku zůstává zaměřitelné a po odstranění tlačítka se zaměření přesune na ovládání téže úlohy, případně na frontu. Opakovaná zkouška Enterem potvrdila stav Zrušeno, oznámení výsledku a zaměření na zadání dané úlohy. Build a testy zadávání hudební úlohy prošly. Běžící úloha, odstranění položky filtrem, chyba požadavku a čtečka nebyly samostatně ověřeny.

Při navazující zkoušce byl zapnut filtr čekajících úloh a syntetická čekající úloha zrušena. Po změně stavu zmizela z filtru, zobrazilo se oznámení a prázdný stav a zaměření přešlo na sekci fronty. Čtečka ani běžící úloha nebyly součástí scénáře.

Další izolovaná zkouška nahradila odpověď po skutečném zrušení syntetické čekající úlohy chybou 503. Rozhraní vyzvalo ke kontrole fronty, automaticky načetlo stav Zrušeno a zaměření přešlo na zadání příslušné úlohy. Šlo o simulaci chybové odpovědi po zápisu; skutečná síťová porucha a čtečka nebyly ověřeny.

Samostatná syntetická chyba 503 před zrušením ponechala úlohu ve stavu Čeká ve frontě; rozhraní oznámilo chybu a po obnovení stavu zůstalo zaměření na tlačítku zrušení. Šlo o simulaci chyby služby, nikoli zkoušku čtečkou.

Tlačítko opětovného ověření zadání má nyní v přístupném názvu pořadí a název úlohy. Při současném otevření dvou stejnojmenných syntetických úloh byly názvy odlišné a Enter na druhém tlačítku zachoval jeho zaměření. Build prošel; chybová odpověď načtení ani čtečka nebyly touto zkouškou ověřeny.

Při současném otevření zadání obou syntetických úloh a historie obou skladeb omezený průchod nenašel duplicitní ID ani viditelné vazby `aria-controls`, `aria-describedby` a `aria-labelledby` na chybějící ID. Ve výpisu přístupnosti nebyly nalezeny ovládací prvky uvedených rolí s prázdným názvem. Kontrola nepokrývá správnost všech názvů, další rozbalené stavy ani hlasový výstup čtečky.


Při opožděném schvalování textu zůstává informace o probíhající změně zachována i po přechodu mezi stránkami. Izolovaná zkouška opožděné odpovědi 409 potvrdila zablokování změn během čekání, zobrazení odmítnutí po návratu a odstranění oznámení po obnovení seznamu; návrh zůstal neschválený. Produkční build, cílené testy požadavků na text a `git diff --check` prošly. Jde o simulaci odpovědi serveru, nikoli zkoušku čtečky nebo skutečného výpadku sítě.

Příznak nepotvrzené změny textu se zapisuje do `sessionStorage` aktuální karty ještě před odesláním. Při izolované zkoušce s osmivteřinovým zpožděním schvalování byla stránka během čekání znovu načtena: Texty zobrazily upozornění a zablokovaly další změny. Po obnovení seznamu a výslovném potvrzení kontroly upozornění zmizelo i po dalším načtení. Build, cílené testy zadání textu a `git diff --check` prošly. Při zavření karty nebo nedostupném úložišti není ochrana trvalá; po obnovení karty již aplikace nezná skutečný stav běžícího požadavku, který tak může ještě doběhnout. Uživatel je na to upozorněn. Čtečka nebyla zkoušena.

V izolované databázi byl upraven a uložen syntetický text s názvem o 190 znacích a řádkem o 1 400 znacích bez mezery. Při 320 × 700 px nepřetékal hlavní obsah, seznam ani detail v tmavém motivu; hlavní obsah a detail nepřetékaly ani ve světlém motivu a otevřeném editoru. Ověřeno uložení nové verze a zobrazení jejího obsahu. Zkouška nepokrývá všechny maximální délky, čtečku ani systémovou preferenci omezení pohybu.

V izolované databázi byly ve filtru návrhů dva syntetické texty. Po schválení druhého klávesou Enter tento návrh z filtru zmizel, druhý zůstal, oznámil se výsledek a zaměření přešlo na knihovnu, nikoli na tlačítko zbývajícího textu. Detail a oznámení výběru ukázaly zbývající text. Odpověď schválení byla záměrně zpožděna o osm sekund. Jde o jeden scénář filtru, nikoli ověření skutečnou čtečkou ani všech souběhů.

Rozšířená regrese po posledních úpravách: všech 26 frontendových testovacích souborů prošlo příkazem `node --experimental-transform-types --test tests/*.test.mjs`. Samostatně prošlo 90 backendových testů ve 14 souborech pro zprávy, zdroje a plánovač, souběh ve správě zdrojů, OPML, texty, playlist, systémovou historii, viditelnost hudební fronty a související agentní funkce a MCP oprávnění. Testy používaly dočasná data a vyžadovaly místní síť pro testovacího klienta. Nejde o úplnou backendovou sadu ani o test vizuálního výstupu, skutečné čtečky, poslechu či připojeného OBS.

Odpovědi vytváření, úpravy a schvalování textů se nově před oznámením úspěchu kontrolují na identitu dokumentu nebo zdrojového znění, stav a základní údaje vrácené revize. Neúplná či chybná úspěšná odpověď a HTTP 408 znamenají neznámý výsledek a vyžadují kontrolu. Při neznámém výsledku prázdný dočasný seznam již netvrdí, že žádné texty neexistují. V izolované instanci byla úspěšná odpověď schválení po skutečném zápisu nahrazena neúplným JSON: rozhraní zobrazilo nejistotu a blokovalo změny; po načtení zobrazilo schválenou verzi. Stejná instance ověřila platné vytvoření i úpravu. Prošly cílené testy validace, build a `git diff --check`. Test nepokrývá všechny podoby porušených odpovědí ani čtečku.

Na šířce 320 px byl v izolované instanci vyzkoušen simulovaný čtecí broker OBS: po aktivaci sledování se zobrazil stav „OBS hlásí vysílání“, testovací scéna, rozlišení a čas kontroly. Následná syntetická chyba služby odstranila aktuální hodnoty a změnila stav na neznámý s informací o dalším pokusu. Enter na zastavení vrátil zaměření na spuštění. Hlavní obsah v obou stavech nepřetékal; rozhraní výslovně uvádělo, že údaj OBS nepotvrzuje doručení ani poslech. Šlo o simulaci API, nikoli připojení ke skutečnému OBS nebo test čtečkou.

Další pokus o dokončení obnovy místní syntetické zálohy použil čistou kopii testovacích dat a dostupné rozhraní prohlížeče pro JavaScriptové dialogy. Po aktivaci obnovy dialog nebyl přes toto rozhraní dostupný a další čtení stránky vypršelo. Backend nezaznamenal požadavek na obnovu a v testovací složce nevznikla obnovená složka. Potvrzení a celý průchod uživatelským rozhraním proto nadále nejsou ověřeny; nejde o důkaz selhání samotné obnovy.

Potvrzení obnovy místní zálohy je nyní pojmenovaný modální dialog aplikace s označením vybrané zálohy a vysvětlením nové složky. Po otevření se zaměří Zrušit; Escape zavře dialog a vrátí zaměření na původní akci. Potvrzení znovu kontroluje dostupnost akce a přítomnost dané zálohy. V izolované instanci byla po potvrzení klávesou Enter syntetická záloha obnovena přes rozhraní, zobrazil se úspěch a dvě skladby. Nová databáze prošla `integrity_check` a obnovená složka obsahovala dva WAV soubory. Build, test skupin nastavení a `git diff --check` prošly. Test nepoužil čtečku, skutečná uživatelská data ani přepnutí běžící aplikace na obnovenou složku.

Při syntetické chybě místní obnovy bylo zjištěno, že automatické načtení seznamu mohlo znovu povolit akce dříve, než uživatel zkontroloval výsledek. Nejistota obnovy má nyní samostatný stav: automatické načítání ji nemaže, po ručním načtení a výslovném potvrzení kontroly se akce znovu povolí. Při 320 px dialog nepřetékal; odmítnutí zobrazilo upozornění a po čtyřech sekundách byla obnova stále blokovaná. Po ručním načtení a potvrzení se akce uvolnila a zaměření se vrátilo na obnovení seznamu. Build a test skupin nastavení prošly. Stav kontroly je zatím jen v paměti stránky a po jejím úplném obnovení se ztratí; čtečka ani skutečná síťová porucha nebyly zkoušeny.

Příznak potřeby kontroly obnovy se nyní ukládá do `sessionStorage` před odesláním požadavku a po potvrzené odpovědi nebo výslovné kontrole se odstraní. V oddělené instanci se záměrně zpožděnou obnovou přetrvalo upozornění i blokování po znovunačtení karty; po načtení stavu a potvrzení kontroly zmizelo i po dalším načtení. Build a test skupin nastavení prošly. Ochrana je omezena na relaci karty a při nedostupném úložišti zůstává jen v paměti; po reloadu nelze zjistit, zda starý požadavek stále běží, na což upozorňuje text. Skutečná čtečka ani všechny scénáře selhání nebyly ověřeny.

Kontrola nejisté obnovy nyní umožňuje stránkovat obnovené složky, i když je změna aktivní datové sady blokovaná; stránkování se zobrazuje i v konfiguraci bez přepínání datových sad. Se syntetickým seznamem 201 složek a simulovanou chybou obnovy bylo v obou konfiguracích možné zobrazit druhou stránku. V konfiguraci bez přepínání byla ověřena cesta tam i zpět klávesou Enter a zachování zaměření i při nedostupnosti krajního tlačítka. Obnova zůstala během kontroly blokovaná. Build a test skupin nastavení prošly. Nešlo o 201 skutečně obnovených složek ani test čtečkou; zaměření v druhé konfiguraci po úpravě nebylo samostatně ověřeno.

Při dalším porovnání Playlistu s návrhem byl zvětšen název skladby v pořadí z 13 px na základní velikost 16 px, aby byl výraznější než doprovodné údaje. Desktop byl zkontrolován se dvěma syntetickými položkami vyžadujícími kontrolu; při šířce 320 px hlavní obsah v obou motivech nepřetékal. Build a devět testů pravidel playlistu prošly. Kontrola nepokrývá všechny délky názvů, čtečku ani skutečný poslech.

Při porovnání Textů s návrhem byly v knihovně zvětšeny názvy, údaje o zdroji a stavové štítky; stavový štítek v detailu má stejnou čitelnější velikost. V izolované instanci byly použity tři syntetické texty. Při šířce 320 px nepřetékal hlavní obsah ani položky v tmavém a světlém motivu. Build a `git diff --check` prošly. Tato kontrola nezahrnuje všechny délky názvů ani čtečku.

Po úpravách Nastavení prošlo všech 27 frontendových testovacích souborů a dalších 54 backendových testů zálohového balíčku, přerušeného nahrávání obnovy, výběru dat a agentní obnovy a kontroly záloh. Backendové testy běžely s dočasnými daty a místním testovacím klientem. Tyto testy nepředstavují úplnou backendovou regresi ani neověřují skutečnou čtečku nebo všechna chování grafického rozhraní.

Souvislý průchod devíti položek hlavní navigace klávesou Enter byl zopakován na desktopu a při 320 × 700 px v izolované instanci. Na každé stránce byla správně označena aktuální navigační položka, zaměření přešlo na hlavní obsah a zůstal jeden viditelný region přehrávače; desktop měl právě jeden viditelný H1. Na mobilu hlavní obsah v tomto stavu vodorovně nepřetékal. Test nepokrývá běžící přehrávání, všechny ovládací prvky jednotlivých stránek ani čtečku.

Při přehrávání minutového syntetického souboru z kopie obnovené testovací databáze byly postupně navštíveny všechny hlavní stránky klávesou Enter. Na každé zůstal jeden viditelný přehrávač a ovládání nabízelo pozastavení; poloha při průchodu postoupila a přehrávání šlo následně zastavit. Jde o kontrolu stavu a návaznosti v jedné kartě, nikoli o poslech zvuku, čtečku, více karet nebo vysílání.

V izolované instanci se syntetickým zvukem bylo přehrávání spuštěno v první ze dvou karet téhož prohlížeče. Druhá karta současné spuštění odmítla s upozorněním, že playlist hraje v jiné kartě. Po zastavení první karty se přehrávání ve druhé spustilo a bylo následně zastaveno. Ověřen je tento souběh a předání v jednom prohlížeči, nikoli poslech, externí přehrávač, více prohlížečů nebo čtečka.

V izolované instanci bylo současně klávesou Enter rozbaleno všech sedm skupin agentních žádostí. Omezená kontrola DOM nenašla duplicitní ID, chybějící cíle viditelných `aria-labelledby`, `aria-describedby` a `aria-controls` ani jeden ze 42 viditelných formulářových prvků bez štítku, `aria-label`, `aria-labelledby` či titulku. Při 320 px hlavní obsah nepřetékal. Kontrola neověřuje správnost nebo výstižnost názvů, všechny případné podřízené rozbalené stavy, funkci žádostí ani skutečný hlasový výstup čtečky.

Další izolovaná serverová regrese prošla 43 testy osmi souborů pro agentní rozhodování o zprávách a textech, pravidla zdrojů, zápisy a pravidla playlistu, čtení stavu OBS, modelové licence a datové sady. Testy používaly dočasná data a testovací klienty. Nepokrývají grafické zobrazení všech panelů, skutečné licence ani připojené OBS; úplná funkční regrese všech agentních akcí zůstává širší než tento výběr.

Odpověď obnovy se nyní před oznámením úspěchu ověřuje: musí obsahovat identifikátor odpovídající názvu cílové složky a platné nezáporné počty. V izolované instanci byla odpověď po skutečné obnově syntetické zálohy nahrazena neúplným JSON; rozhraní neoznámilo úspěch a vyžádalo kontrolu obnovených složek. Po kontrole byla ověřena další obnova s platnou odpovědí a zobrazením dvou skladeb. Prošly build, cílené testy validace a `git diff --check`. Skutečná čtečka ani všechny druhy porušené komunikace nebyly ověřeny.

Na klávesnicí zaměřené položce Zprávy v hlavní navigaci byl v obou motivech ověřen viditelný 2px obrys s odstupem 3 px. Výpočet proti krajním barvám přechodu boční navigace vyšel přibližně 10,23–10,71:1 v tmavém a 5,42–5,72:1 ve světlém motivu. Jde o jeden ovládací prvek a jeho okolí, nikoli úplný audit indikátorů, překryvů nebo skutečné čtečky.

Uložení profilu Streamu nyní považuje HTTP 408 za neznámý výsledek. Při syntetické odpovědi 408 zůstalo opakované uložení blokované a zobrazila se výzva k obnovení a kontrole seznamu; po načtení byla dostupná akce potvrzení kontroly. Build, test dat grafu Streamu a `git diff --check` prošly. Chyba byla simulována před zápisem, nikoli skutečným síťovým výpadkem po zápisu; čtečka nebyla ověřena.

Při syntetické chybě 408 ukládání profilu zůstaly po přepnutí z oblasti Profily do Provozu a zpět zachovány rozepsaný název, výzva ke kontrole a blokování opakovaného uložení. Po načtení seznamu šlo kontrolu výslovně potvrdit. Použita byla izolovaná instance a simulovaná chyba před zápisem; přechod mimo celou stránku a skutečná čtečka v tomto scénáři ověřeny nebyly.

Omezené zdrojové porovnání použitých komponent proti HEAD identifikovalo odstraněnou nabídku přechodu mezi částmi správy zdrojů. Byla vrácena do této nově samostatné oblasti a omezena na její viditelné části. V izolované instanci zobrazila přidání, uložené zdroje a přenos; volba přenosu přesunula zaměření na odpovídající nadpis. Při 320 px hlavní obsah nepřetékal. Build a test řešení změn zdroje prošly. Porovnání názvů komponent není úplnou inventurou akcí ani testem čtečky.

Omezené textové porovnání doslovných popisků tlačítek v devíti změněných hlavních komponentách proti HEAD ukázalo rozdíly u hledání a obnovy zpráv, přidání zdroje, obnovení modelů, rozhodování o skladbě a ovládání playlistu či textů. Zdrojovou kontrolou bylo ověřeno, že uvedené akce zůstaly dostupné: část nyní používá přístupný název místo viditelného textu nebo upravenou obsluhu; přidání zdroje je ve správě zdrojů a v prázdném stavu. Porovnání je pouze orientační textová kontrola JSX, nezahrnuje dynamické popisky a neprokazuje funkčnost všech stavů ani čtečku.

Doplňující strukturální porovnání JSX pomocí parseru Babel zahrnulo devět hlavních změněných komponent a všechny staticky zapsané názvy a texty tlačítek. Jediný nenalezený přesný popisek byl původní „+ Přidat zdroj“; současné rozhraní nabízí „Přidat zdroj“ v prázdném stavu zpráv a formulář ve správě zdrojů. Dynamické výrazy, interakce a stavová dostupnost tato kontrola neprokazuje a nejde o úplnou inventuru funkcí.

Strukturální porovnání přímých volání v obsluhách `onClick`, `onSubmit` a `onChange` devíti hlavních komponent proti HEAD našlo jediný rozdíl v Generování: rozhodnutí o skladbě a sestavení adresy jsou nově delegovány pomocným funkcím. Zdrojová kontrola dohledala rozhodovací akce, historii i odeslání příslušných požadavků. Nejde o porovnání celé sémantiky obsluh, všech vnořených komponent ani funkční test.

Po posledních úpravách prošlo sestavení samostatného obrazového výstupu `build:visual`, všech 28 frontendových testovacích souborů a `git diff --check` pro sledované změny. Sestavení samo neprokazuje zobrazení výstupu v OBS ani skutečné vysílání; kontrola diffu nezahrnuje nesledované soubory.

Na každé z devíti hlavních stránek byl v obou motivech po přechodu do hlavního obsahu klávesou Tab zaměřen první dostupný prvek. Prohlížeč u všech 18 případů vykázal `:focus-visible` a plný 2px obrys; šlo o tlačítka, nabídky nebo odkaz podle stránky. Tato kontrola ověřuje vypočtený styl, nikoli kontrast vůči každému pozadí, překrytí, další prvky ani hlasový výstup čtečky.

Úplný běh `PYTHONPATH=backend:tools/probes NEWSRS_DATA_DIR=/tmp/newsrs-refactor-full-regression .venv/bin/python -m pytest -q backend/tests --disable-warnings` skončil výsledkem **2 392 prošlo, 27 přeskočeno, 1 upozornění** za 25 minut 16 sekund. Otisk sledovaného diffu a vybraných nesledovaných zdrojů a testů byl na začátku a na konci stejný. Výpis neobsahoval důvody přeskočení ani text potlačeného upozornění. Běh s testovacími daty neověřuje grafiku, čtečku, poslech ani skutečné připojení OBS.

Obrazovka Generování byla znovu porovnána s návrhem se dvěma dokončenými syntetickými úlohami: zadání je vlevo, fronta a knihovna vpravo. Stavové štítky úloh a skladeb v tomto rozložení byly zvětšeny na 12 px. Při 320 px nepřetékal hlavní obsah ani dvě položky fronty v obou motivech. Build a čtyři testy zadávání hudební úlohy prošly. Ostatní stavy úloh, čtečka a skutečné generování nebyly touto kontrolou ověřeny.

## Pokračování vizuálního porovnání 15. 11.

Podle návrhů byly dále upraveny Zprávy, Texty, Generování, Playlist, Stream, Modely, Statistiky a Nastavení. Generování má výběr textu, stylu, modelu a délky výše ve formuláři; vyhledávání textů a pokročilé parametry zůstávají dostupné v rozbalovacích částech a upozornění k modelu před spuštěním. Playlist používá společný přehrávač i v souhrnu a nabízí tam skutečná pravidla přehrávání. Stream a Modely zobrazují skutečně dostupné stavy, nikoli ukázková data z obrázků.

V izolované instanci byly ověřeny mimo jiné přesun a návrat položky playlistu, spuštění a pozastavení syntetické skladby, přepnutí pravidla a jeho vrácení, návrat zaměření ze správy zdrojů, zachování rozepsané hodnoty při přepínání částí Nastavení a zachování rozepsaného profilu při přepínání částí Streamu. Při šířce 320 px nepřetékal hlavní obsah kontrolovaných obrazovek Nastavení, Modely, Stream a Generování. Prošlo sestavení frontendu, cílené testy OBS, pravidel playlistu, zadávání hudební úlohy, seznamu a historie článků a skupin Nastavení; `git diff --check` prošel pro sledované soubory.

Nezávislé vizuální posouzení zatím nedosáhlo hranice 8/10 u všech obrazovek: mimo jiné Generování 7,85, Playlist 7,8 a Stream 7,85 v naposledy hodnocených stavech. Poslední drobné úpravy některých obrazovek ještě samostatně posouzené nejsou. Nejde o potvrzení úplné shody všech stavů s návrhy. Skutečný poslech, připojení OBS a výstup čtečky Orca nebyly ověřeny; uživatel nabídl pozdější test Orcou.

Další porovnání posunulo výběr varianty modelu do záhlaví a obsah o souborech, zdroji a licenci výše. U experimentální varianty zůstává upozornění přímo viditelné; v izolované instanci byl ověřen přechod na Q5 a návrat na Q8. Statistiky mají čtyři širší karty a obě skutečné hodnoty textů sdílejí jednu kartu. Nezávislý hodnotitel při porovnání desktopového stavu přidělil Statistikám 8,05/10 a Modelům 7,8/10; stále upozornil na rozdíly v rozložení a detailech. Při 320 px hlavní obsah obou obrazovek nepřetékal, světlý motiv Statistik byl vizuálně zkontrolován. Build, cílené testy zadávání hudby a skupin Nastavení i `git diff --check` prošly; kontrola diffu nezahrnuje nesledované soubory. Čtečka ani jiné stavy modelů nebyly tímto během ověřeny.

Na Modelách následně vzniklo uspořádání skutečných úložišť vedle licenčních podmínek, vyšší navigační panel a výraznější řádky souborů. Detailní výpis jednotlivého úložiště se rozbaluje samostatně; v izolované instanci bylo rozbalení a zobrazení obou souborů ověřeno. Skutečná tlačítka ověření a výběru zůstala u příslušného zdroje. Nezávislé porovnání dalo 7,9/10; oba zdroje a příprava souborů stále nejsou současně viditelné v první obrazovce jako na návrhu. Při 320 px hlavní obsah nepřetékal a build i `git diff --check` prošly. Skutečné ověřování souborů, změna zdroje, stahování a čtečka nebyly v tomto průchodu spuštěny.

V Nastavení byla zkrácena karta vytvoření zálohy a zvýrazněn prázdný seznam. Místo uložení, nešifrovaný obsah a vyloučení klíčenky, modelů, enginu a rozpracovaných souborů zůstávají viditelné; úplnější popis se rozbaluje. Ověřeno rozbalení a při 320 px nepřetékající hlavní obsah; záloha ani obnova spuštěny nebyly. Vizuální porovnání před posledním doplněním místa uložení dosáhlo 7,95/10; výška upozornění ke kontrole záloh zůstává od návrhu odlišná. Build, test skupin Nastavení a `git diff --check` prošly; čtečka nebyla zkoušena.

V Playlistu bylo automatické přidávání přesunuto pod pořadí skladeb a pět skutečných údajů souhrnu seskupeno do dvou sloupců. Nezávislé porovnání se posunulo z 7,8 na 7,95/10; karta pravidel zůstává oproti návrhu příliš nízko. V izolované instanci byl ověřen přesun jedné syntetické skladby a návrat, zachování zaměření a zapnutí a vrácení opakování včetně synchronizace se spodním přehrávačem. Při 320 px hlavní obsah nepřetékal. Build, devět testů pravidel playlistu a `git diff --check` prošly. Nešlo o poslech zvuku ani kontrolu čtečkou.

Ve Streamu jsou port a heslo vedle sebe a obě akce sledování výše. Popis životnosti sledování je rozbalovací; upozornění na experiment, předání hesla místnímu backendu a ověření portu zůstává před akcemi. Nezávislé porovnání před drobným zkrácením viditelných popisků polí dosáhlo 8,05/10. V izolované instanci bylo ověřeno přepnutí způsobu připojení a rozbalení nápovědy; při 320 px hlavní obsah nepřetékal. Build, testy sledování a upozornění OBS a `git diff --check` prošly. Skutečné připojení k OBS ani čtečka ověřeny nebyly.

V Generování je podle návrhu délka před modelem a běžná vysvětlení jsou stručnější; výstrahy experimentální varianty, dostupnosti a licence zůstávají viditelné. Informace o zachování varianty při opakování je v pokročilém nastavení. Nezávislé porovnání dalo 7,9/10; pokročilé volby a zařazení stále leží pod přehrávačem. V izolované instanci byl vybrán schválený text, experimentální varianta Q5 a rozbaleny pokročilé volby; generování ani potvrzení licence nebylo spuštěno. Při 320 px hlavní obsah nepřetékal. Build, čtyři testy zadávání hudební úlohy a `git diff --check` prošly; čtečka a nativní validace skrytých pokročilých polí při skutečném odeslání ověřeny nebyly.

Další úprava Generování přesunula rozbalovací hledání k popisku výběru textu a zkrátila záhlaví. Pokročilé nastavení je nyní v porovnávaném desktopovém zobrazení vidět; tlačítko zařazení zůstává při nepotvrzené licenci pod přehrávačem. Nezávislé porovnání před úpravou pořadí otevřeného hledání dosáhlo 8,05/10. Rozbalení hledání a výběr textu byly ověřeny v izolované instanci; při 320 px hlavní obsah nepřetékal. Build, test zadávání hudebních úloh a `git diff --check` prošly. Skutečné generování, hlasový výstup čtečky a všechny stavy formuláře nebyly ověřeny.

Souhrn Playlistu byl dále zkrácen přesunem doplňujících údajů do podrobností; počet položek vyžadujících kontrolu zůstává viditelný a zbývající čas při aktivním místním přehrávání zůstává v souhrnu. Pravidla jsou tak výše; nezávislé porovnání dalo 8,05/10. V izolované instanci bylo ověřeno rozbalení souhrnu a nepřetékající hlavní obsah při 320 px. Nový pokus spustit syntetické přehrávání aplikace odmítla, protože playlist již používal jiný přehrávač nebo zvukový tok; zobrazení zbývajícího času za běhu tímto průchodem ověřeno nebylo. Build, devět testů pravidel playlistu a `git diff --check` prošly; čtečka ani poslech nebyly ověřeny.

U Modelů byly dále seskupeny akce jednotlivých zdrojů a zkráceno jejich stavové sdělení. V izolované instanci bylo ověřeno zobrazení chybějící Q5, rozbalení seznamu souborů a návrat na Q8; při 320 px hlavní obsah nepřetékal. Build a `git diff --check` prošly. Nezávislé porovnání zůstalo na 7,9/10, proto byl uživatel požádán o prioritu mezi vyšším umístěním zdrojů a přípravy souborů. Změna zdroje, stažení a čtečka nebyly v tomto průchodu zkoušeny.

Místní zálohy v Nastavení mají nyní samostatný blok, včetně upozornění před akcemi kontroly. Nezávislé porovnání prázdného desktopového stavu dosáhlo 8,0/10. V izolované instanci s daty `/tmp/newsrs-orca-manual-test` byla vytvořena testovací záloha, ověřeno její zobrazení v seznamu a otevření a zrušení dialogu obnovy; zaměření se vrátilo na příslušné tlačítko. Obnova ani kontrola archivu nebyly spuštěny. Při 320 px hlavní obsah nepřetékal; build, test skupin Nastavení a `git diff --check` prošly. Čtečka nebyla ověřena.

Po přání uživatele zobrazit oba zdroje výše jsou na Modelách v desktopovém rozložení zdroje vedle sebe před soubory a licencí. Odhad volného a potřebného místa s rezervou je viditelný, jeho předpoklady jsou rozbalovací; varování o nedostatku místa zůstává samostatné. Nezávislé porovnání tohoto desktopového stavu dalo 8,05/10; licence a výpis souborů jsou při této výšce částečně níže. Ověřeno rozbalení souborů a odhadu a hlavní obsah při 320 px; změna zdroje ani potvrzení licence nebyly spuštěny. Build a `git diff --check` prošly.

Po předchozích úpravách prošlo všech 28 frontendových testovacích souborů a sestavení `build:visual`. V izolované instanci byl zopakován průchod všech devíti hlavních stránek klávesou Enter při 320 × 700 px v obou motivech: hlavní obsah nepřetékal a zaměření přešlo na hlavní oblast; v tmavém motivu byl na každé stránce jeden viditelný region přehrávače. Kontrola se týká těchto výchozích stavů, nikoli všech formulářů, skutečného poslechu ani hlasového výstupu čtečky.

Při doplňující kontrole Generování klávesa Enter rozbalila hledání textů a následující Tab přesunul zaměření do popsaného vyhledávacího pole. Jde o jednotlivý klávesový průchod, nikoli test hlasového výstupu. Uživateli, který nabídl ověření Orcou, byla předána adresa izolovaného náhledu a návrh konkrétních scénářů; výsledek zatím nebyl dodán.
