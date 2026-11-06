# Centrum upozornění – dílčí výsledek, 2. 11. 2026

NEWSRS-033 zůstává **OPEN**. Zvonek v horní liště původně otevíral přehled tří sledovaných stavů; rozšíření o GPU a OBS je popsáno níže. Počítají se zapnuté RSS zdroje s chybou poslední automatické obnovy a hudební úlohy, které jsou nyní selhané nebo přerušené a byly aktualizovány během posledních 24 hodin. Bezpečně dostupné volné místo na úložišti dat aplikace pod 1 GiB znamená varování, pod 256 MiB kritický stav. Jsou to pevné předběžné prahy, nikoli záruka, že je místa dost na požadovaný model, zálohu nebo jinou operaci.

Každá sledovaná oblast vytváří nejvýše jedno upozornění s počtem zasažených záznamů; číslo u zvonku proto označuje počet druhů. Stav vychází z posledního kontrolovaného snímku, který se v otevřené aplikaci obnovuje přibližně každých 30 sekund. Úspěšná obnova zdroje, pozastavení zdroje či zvýšení volného místa odpovídající upozornění odstraní. U hudebních úloh se starší záznam po uplynutí 24 hodin přestane počítat, což samo o sobě neznamená opravu. Při nedostupnosti backendu nebo zjišťování místa se stav uvádí jako neznámý, nikoli jako bezchybný. Přehled nezobrazuje texty chyb, názvy, adresy zdrojů, prompty ani jiné vstupy.

Tato část nezahrnuje samostatně ukládanou historii, potvrzování či ztlumení upozornění, nastavení prahů ani hlídání na pozadí po zavření aplikace. Volitelné systémové notifikace pro otevřenou kartu jsou popsány níže. Náhlý výpadek mezi kontrolami nemusí zachytit a časové okno závisí na správných systémových hodinách. Windows a dlouhodobý provoz zatím nejsou ověřeny. Počet upozornění ani prázdný přehled nejsou celkovým hodnocením zdraví počítače či streamu.

## Ověření

Automatické testy používají oddělenou databázi a simulují chyby několika zdrojů včetně pozastaveného, selhanou úlohu, změnu stavu, příliš starý a budoucí čas, hranice volného místa, nedostupné měření a nepřítomnost testovacího tajného řetězce či URL ve výsledku. V místním prohlížeči se simulovaným kriticky nízkým místem a chybou zdroje prošlo otevření panelu, označení závažnosti a zavření klávesou Escape s návratem fokusu. Po ukončení testovacího backendu se zobrazil neznámý stav. Tyto hodnoty nepopisovaly skutečný stav disku uživatele. Systémové notifikace, GPU a OBS se v této zkoušce netestovaly.

## Teplota GPU a stav sledování OBS — 3. 11. 2026

Centrum nově využívá již existující snímek `nvidia-smi`: u dostupných teplot NVIDIA GPU hlásí varování od 85 °C a kritický stav od 95 °C. Víc karet se slučuje do jednoho druhu upozornění s počtem a nejvyšší naměřenou teplotou; centrum zobrazuje i čas snímku. Jde o pevné orientační prahy, nikoli teplotní meze výrobce, měření konkrétní úlohy nebo záruku bezpečného provozu. GPU jiných výrobců nejsou podporovány. Pokud chybí všechna čidla, stav je neznámý; pokud chybí některá, stav je částečný a dostupné vysoké teploty se přesto zobrazí. Chyba měření neskryje ostatní upozornění. Při další úspěšné kontrole pod prahem upozornění zmizí; historii ani nastavitelný hysterézní práh systém zatím nemá.

Pro OBS centrum pouze přebírá stav sledování, které uživatel výslovně spustil ve Streamu. Přerušené spojení či chyba sledování znamená **neznámý stav vysílání**, nikoli prokázaný výpadek streamu. Pokud poslední odpověď OBS hlásí opětovné připojování, je upozornění označeno jako údaj z poslední kontroly. Při opakovaném sledování se také ukáže přechod z dříve aktivního výstupu na neaktivní; jeho příčinu systém nezná a může jít i o úmyslné zastavení. Toto upozornění zůstává do dalšího zjištěného spuštění nebo ukončení sledování. Po dobu chyby se místo něho uvádí neznámý stav. Centrum samo nepřipojuje OBS a stav není nezávislým potvrzením provozu platformy. Po zavření karty sledování končí.

Automatické testy pokrývají prahy, více karet, částečné i chybějící teploty, chybu sběru a obnovu; samostatné testy přechodů OBS rozlišují nezapnuté sledování, chybu, opětovné připojování, změnu aktivity i obnovení. V prohlížeči s oddělenou databází a simulovanými hodnotami se zobrazila kritická teplota, přerušení sledování OBS s neznámým stavem, následné znovupřipojování a odstranění OBS upozornění po zotavení. Přechod na neaktivní výstup byl ověřen automatickými testy, nikoli prohlížečem. Skutečné OBS ani platformní přenos se nespouštěly a výsledky fiktivních hodnot nepopisují skutečnou teplotu uživatelova GPU. NEWSRS-033 zůstává OPEN.

## Volitelná systémová upozornění — 3. 11. 2026

V centru lze výslovně zapnout oznámení prohlížeče. Prohlížeč může požádat o povolení; při zamítnutí nebo nepodporovaném prostředí aplikace oznámí chybu. Zapnutí platí pouze pro danou otevřenou kartu, po jejím zavření či obnovení je opět vypnuté. Při zapnutí se dosavadní stav považuje za výchozí a sám se neoznamuje. Další nové upozornění, zvýšení či snížení závažnosti a vymizení z poslední kontroly vyvolá oznámení; opakovaná stejná kontrola další neposílá. Při výpadku backendu se oznámí nedostupnost spojení, nikoli uzdravení jednotlivých oblastí. Neznámé čidlo nemaže poslední známou závažnost; částečná dostupnost GPU zejména nesnižuje dříve kritický stav pouze na základě zbývajících čidel. OBS je sledováno jen při výslovně zapnutém sledování.

Oznámení obsahuje pouze pevně dané názvy druhů a případnou kritickou závažnost, nikoli názvy zdrojů, scény, chybové zprávy, adresy nebo obsah zpráv. Jedno oznámení může shrnout více současných změn. „Již není hlášeno“ označuje pouze výsledek poslední kontroly: například u hudební úlohy může znamenat i uplynutí 24hodinového okna. Prohlížeč a operační systém určují, zda a jak oznámení zobrazí; uspání karty a výpadky mezi kontrolami mohou upozornění odložit či vynechat. Další karta se zapíná samostatně a může oznamovat stejné změny; již doručené oznámení nelze spolehlivě odvolat. Nejde o službu běžící na pozadí ani o historii či audit.

V dočasném Chromium se simulovanými stavy prošlo výslovné zapnutí a vypnutí, zamítnutí oprávnění, tichý výchozí stav, druhá karta, deduplikace, eskalace, neznámý disk, částečné GPU a výpadek/obnovení backendu a sledování OBS. [Evidence simulovaného API](evidence/2026-11-03-notification-browser.json). Druhý běh použil skutečný konstruktor Notification a dočasně povolená oprávnění v bezhlavém Chromium; vzniklo deset událostí `show` ([evidence](evidence/2026-11-03-notification-native-browser.json)). Neověřovalo se doručení na skutečnou plochu ani chování po zavření karty nebo na Windows. Opakovací skript `tools/probes/local_notifications_browser.cjs` potřebuje Playwright a Chromium; pro skutečné API přijímá `--real-notification-api`. NEWSRS-033 zůstává OPEN.

Stejný scénář se skutečným rozhraním prohlížeče prošel také s backendem a rozhraním rozbaleného zkušebního DEB ([evidence](evidence/2026-11-03-notification-deb-browser.json)). Samostatné zkoušky [DEB](evidence/2026-11-03-notification-deb.json) a [Flatpaku](evidence/2026-11-03-notification-flatpak.json) ověřily spuštění, API a shodu sestaveného rozhraní; Flatpak použil dočasnou instalaci, samotné oznamování v něm samostatně ověřeno nebylo. Šest sad frontendových testů prošlo (36 testů) a rozhraní bylo sestaveno; backend se touto změnou neupravoval.

### 4. 11. 2026 — uživatelské prahy disku a NVIDIA GPU

V centru upozornění lze nastavit varovnou a kritickou hranici volného místa (v celých MiB) a teploty NVIDIA GPU (v celých °C). Výchozí hodnoty zůstávají 1 024/256 MiB a 85/95 °C. Kritická hranice místa musí být nižší než varovná, kritická teplota vyšší; rozsahy jsou 1 až 1 048 576 MiB a 30 až 120 °C. Hodnoty jsou orientační, nejde o mez výrobce ani automatické doporučení. Změna prahů může změnit vyhodnocení a oznámení, přestože se samotné měření nezměnilo. Neznámá a částečná čidla se nadále nepovažují za zdravá.

Nastavení má vlastní verzi: uložením ze zastaralé karty nelze přepsat novější změnu. Je součástí databáze a záloh; obnova starší verze bez nastavení používá výchozí hodnoty. Migrace `0041 → 0042` nemění historické události přístupu. Odmítnutí aktualizace zachovává původní data; zkušební potvrzení v DEB a Flatpaku připravilo zálohu, zachovalo fiktivní zdroj i událost přístupu a dovolilo uložit prahy. Dialogy byly simulovány.

V samostatném prohlížeči nad syntetickou databází a podruhé v rozbaleném DEB prošlo nastavení, obnovení stránky a odmítnutí souběžného zastaralého zápisu. Zobrazení 72 °C pod původním pevným prahem bylo testováno simulovaným měřením. Automatické testy ověřily limity, změnu vyhodnocení, souběh, odmítnutí neplatných hodnot a zachování po záloze; 43 a dalších 81 cílených backendových testů prošlo, stejně jako 7 frontendových testů notifikací a OBS. Stávající chování notifikací bylo znovu ověřeno v prohlížeči se simulovanými daty. Zkušební Flatpak `20261104.20` prošel spuštěním a kontrolou shody souborů rozhraní. [Evidence](evidence/2026-11-04-alert-thresholds.json).

Nejde o skutečné přehřátí, doručení na plochu, systémovou instalaci, prohlížečový průchod přímo z Flatpaku ani Windows 11. Historie upozornění, potvrzování a sledování při zavřené aplikaci nejsou touto změnou doplněny. NEWSRS-033 a související úkoly zůstávají OPEN.

Úplná backendová regrese měla 1 063 úspěšných a 8 přeskočených testů. Po jejím zahájení přidaná kontrola samostatně potvrdila, že zapnuté přihlášení chrání čtení i změnu prahů.

### 4. 11. 2026 — historie změn a dohled během běhu aplikace

Historie nově ukládá počáteční stav a následné změny čtyř oblastí: úložiště, zdrojů RSS, nedávných selhaných nebo přerušených hudebních úloh a teploty NVIDIA GPU. Ověření běží v samostatném vlákně přibližně každých 30 sekund po dobu běhu backendu, i bez otevřené stránky; po ukončení backendu neběží. Ukládá se pouze druh, závažnost, dostupnost a čas, nikoli názvy, URL, text chyb či obsah zpráv. Počty a naměřené hodnoty se do historie neukládají. Maximálně se uchovává 2 000 nejnovějších změn. Změny závažnosti a dostupnosti tvoří samostatný záznam; částečné a neznámé měření se nepovažuje za potvrzený normální stav.

Rozhraní ukazuje čas poslední úspěšně zapsané kontroly, starší události a upozornění, pokud kontrola zestárla o více než 90 sekund nebo má čas výrazně v budoucnosti. První stránku otevřené historie obnovuje přibližně po 30 sekundách; starší stránku lze obnovit ručně. Výpadek backendu či měření, zpomalení kontroly nebo krátká změna mezi vzorky mohou zůstat nezachycené. Při chybě celého vyhodnocení se čas posledního zápisu neposune; záznam „bez aktuálního upozornění“ není potvrzením opravy, například hudební úloha vypadne z přehledu také po 24 hodinách. Úprava prahu může vyvolat přechod i bez změny naměřené hodnoty. OBS a jeho stav zůstávají mimo tuto historii; potvrzování, ztlumení a automatické doručení mimo otevřený prohlížeč se nepřidávají. Záznamy nemají prokazovat nepřetržité sledování, kvalitu služby ani příčinu události.

Nová migrace `0043 → 0044` přidává dvě tabulky a běžné zálohy zahrnují historii. Starší zálohy se obnovují s prázdnou historií; návrat na starší schéma se zaznamenanou historií je odmítnut. Zdrojová a rozbalená DEB verze prošly prohlížečovým testem s umělým nízkým místem, návratem na normální hodnotu, neznámou teplotou, zobrazením zastaralé kontroly a výpadkem načtení. Syntetická aktualizace DEB i Flatpaku `.36 → .39` ověřila odmítnutí, zálohu, potvrzenou migraci, zachování zdroje a prahů i spuštění monitoru; dialogy byly simulovány. Prohlížeč načetl rozhraní a skutečnou historii z dočasného Flatpaku a ověřil varování při simulovaně zastaralé odpovědi i výpadek načtení. Nebylo testováno skutečné zaplnění disku, doručení na plochu, dlouhodobý běh, systémová instalace ani Windows. [Strojová evidence](evidence/2026-11-04-alert-history.json). NEWSRS-033 zůstává OPEN.

Úplná backendová regrese prošla s výsledkem **1 111 úspěšných a 8 přeskočených testů**. Po přidání dalšího ověření, že se citlivý detail neuloží, prošly znovu 4 testy historie. Při načítání nové stránky se předchozí stránka skryje; při obnově stejné stránky zůstává seznam čitelný, dokud se výsledek nenačte nebo neohlásí chyba.

## Historie sledování OBS — 4. 11. 2026

V centru upozornění lze výslovně zapnout samostatné pozorování přes již nastavenou [místní čtecí službu OBS](2026-11-02-obs-broker.md). Výchozí stav je vypnutý. Backend při běhu aplikace přibližně po deseti sekundách zjišťuje stav; zaznamenává pouze změny hrubého stavu a čas, nejvýše 2 000 záznamů. Heslo, cesta socketu, názvy scén ani adresa vysílání se do historie neukládají. Bez běžící a dostupné služby je stav neznámý, nikoli zdravý. Změnu nastavení chrání číslo verze a výsledek starší rozpracované kontroly nesmí přepsat vypnutí.

Historie rozlišuje aktivní a neaktivní výstup hlášený OBS, opětovné připojování, nedostupnost a neaktivitu po dříve zaznamenané aktivitě v témže běhu monitoru. Neaktivitu mohl uživatel způsobit úmyslně. Po restartu aplikace se předchozí aktivita pro toto porovnání nepřebírá; totožnost OBS na portu služba neověřuje. Stará nebo chybějící kontrola neprokazuje současný stav. Historie nedokazuje stav platformy ani doručení systémové notifikace a krátké přechody mohou mezi kontrolami uniknout. Nastavení a historie jsou součástí nešifrované zálohy; obnovení zachová také volbu zapnutí, takže při dalším běhu s nastavenou službou může sledování pokračovat. Migrace `0048_obs_alert_history` se záznamy nepovolí ztrátový návrat na předchozí verzi.

Přímé sledování OBS z karty Stream je samostatné a používá vlastní dočasné údaje; neukládá se do této historie. Nastavení socketu se provádí při spuštění backendu, neznamená vzdálený přístup ani úplný audit. Bez běžící aplikace, služby nebo platformního účtu nelze slibovat upozornění na vysílání.

Stav zaznamenávaný tímto pozadím je přístupný v samostatně rozbalované historii OBS a v centru upozornění. Přerušení sledování, neaktuální kontrola, opětovné připojování nebo neaktivní výstup po aktivitě přidá jeden druh upozornění také ke zvonku. Pokud současně upozorňuje sledování v kartě Stream, stále jde o jeden druh. Při zapnutých systémových oznámeních pro otevřenou kartu se oznamují změny souhrnného stavu; počáteční stav se neoznamuje. Neaktuální nebo nedostupné sledování neprokazuje výpadek vysílání. Prohlížečový test použil simulovaný stav OBS a skutečný backend; jiný cílený test použil skutečnou místní čtecí službu proti simulovanému OBS. Nejde o ověření se skutečným OBS ani o systémovou instalaci.

Prohlížečové ověření zdrojové i rozbalené DEB verze zahrnulo zapnutí, ztrátu spojení, obnovení stránky, vypnutí a viditelnou chybu při nepotvrzené změně nastavení. Syntetická aktualizace z `.77` na `.79` u DEB i Flatpaku ověřila odmítnutí a potvrzení aktualizace, dostupnost zálohy, zachování testovacího zdroje a novou prázdnou historii; dialogy byly simulovány. [Strojová evidence](evidence/2026-11-04-obs-alert-history.json). Jde o lokální neinstalované prototypy, nikoli schválené vydání.

Úplná backendová regrese po této změně: **1 268 úspěšných a 22 přeskočených testů**.

Následné propojení se zvonkem bylo ověřeno v prohlížeči se simulovaným OBS: při nedostupnosti služby se zobrazilo upozornění a po vypnutí sledování zmizelo. Ověření také zachytilo předání změny simulovanému oznamovacímu rozhraní prohlížeče; skutečné doručení na plochu tím není prokázáno. Upozornění fungují jen při otevřené kartě a s uděleným oprávněním. Neaktuální první kontrola se rovněž považuje za neznámý stav.

Výsledné rozhraní ze zdrojů i rozbaleného DEB prošlo také zkouškou neúspěšného prvního načtení. Zdrojový test ověřil zastaralou první kontrolu. Zkušební převod `.77 → .81` prošel pro DEB a Flatpak s umělými dialogy a daty. [Evidence](evidence/2026-11-04-obs-alert-bell.json).

## 4. 11. 2026 — zastaralé měření po uspání a návratu do aplikace

Sběr stavových metrik nově kromě monotónních hodin sleduje i čas systému. Po dlouhém uspání či větším skoku systémového času zahodí vyrovnávací vzorek a provede nové měření; samotné hodiny operačního systému nemění. Vyhodnocení teploty NVIDIA odmítne jako neznámý také starý či výrazně budoucí přímý vzorek, nejen údaj hostitelského dohledu. Selhání měření GPU stále neskrývá ostatní upozornění.

Centrum upozornění označí výsledek starší než 90 sekund nebo výrazně v budoucnosti jako neaktuální a nepředstavuje ho jako současný stav. Při návratu do viditelného okna žádá nové načtení. Poslední přímá kontrola OBS se po 35 sekundách nebo při nesouhlasu hodin také označí za neaktuální; údaj se vztahuje k předchozí kontrole, nikoli ke stavu streamovací platformy. Prahy závisejí na systémových hodinách počítače a prohlížeče. Při úplném pozastavení prohlížeče se zobrazení ani oznámení během pozastavení neaktualizují.

Časový skok a uspání byly simulovány v testech, nikoli skutečným uspáním počítače. Prohlížeč se syntetickou zastaralou odpovědí ověřil neznámý stav a obnovení po návratu okna ve zdrojové aplikaci, rozbaleném DEB a dočasném Flatpaku `.95`. V testech prošlo 45 backendových kontrol metrik, upozornění a historie, testy upozornění OBS, sledování OBS a prohlížečových oznámení i sestavení rozhraní. Není tím ověřeno skutečné systémové uspání, fyzické čidlo ani doručení oznámení operačním systémem, dlouhodobý provoz, běžná instalace nebo Windows. [Evidence](evidence/2026-11-04-alert-freshness.json); NEWSRS-031 a 033 zůstávají otevřené.

Úplná backendová regrese po úpravě prošla: 1 290 úspěšných a 22 přeskočených testů.

### 5. 11. 2026 — kontrola úložiště a historie na Windows

[Běh 42017108268](https://github.com/LucasHefi/NewsRS/actions/runs/42017108268) na jednorázovém Windows Serveru 2025 spustil zdrojovou aplikaci a sestavené rozhraní s novou dočasnou databází. Volné místo na jejím úložišti ověřil samostatným voláním Windows `GetDiskFreeSpaceExW`; údaj upozornění se shodoval v toleranci 128 MiB pro průběžné změny. Zkušební práh nastavený vysoko pouze v dočasné databázi vyvolal kritické upozornění, které se zobrazilo v prohlížeči a zaznamenalo do historie. Disk se nezaplňoval. Na serveru nebyla zjištěna NVIDIA GPU a upozornění její teplotu označilo jako neznámou. V tomtéž běhu prošlo i načtení veřejného RSS a výběr zprávy. Lokálně prošlo 16 souvisejících kontrol.

Zkouška neověřuje skutečně plný disk, fyzické doručení systémového oznámení, GPU s dostupnou teplotou, instalátor ani Windows 11. NEWSRS-033 zůstává otevřený.

## 6. 11. 2026 — obnova sledování po posunu hodin zpět

Historie sledovaných stavů běžně odmítá vzorek starší než poslední zapsané měření. Pokud se systémové hodiny posunou zpět o více než 30 sekund a poslední záznam se tím ocitne v budoucnosti, může nyní stav obnovit nové měření, jehož čas odpovídá aktuálním hodinám s tolerancí 30 sekund. Opožděný vzorek vzdálenější než 30 sekund v budoucnosti se odmítne i po obnovení. Záznamy se nemažou; pořadí historie určuje pořadové číslo, časy jednotlivých událostí tak po posunu nemusí stoupat. Výsledek stále závisí na systémových hodinách a při výrazně dlouhém měření může být jeho vzorek odmítnut.

Řízený test simuloval hodinový posun zpět, nový neznámý stav, opožděný původní vzorek a následující varování; ověřil i čas posledního měření přes API. Včetně souvisejících kontrol upozornění a OBS prošlo 18 testů. Skutečná změna hodin, pozastavení počítače, prohlížeč, instalátor a dlouhodobý provoz se netestovaly. NEWSRS-033 zůstává otevřený.

## 6. 11. 2026 — nejistý výsledek uložení prahů

Uložení prahů má desetisekundový limit. Pokud odpověď nepřijde, je neplatná nebo server vrátí chybu, formulář další pokus zablokuje a vyžádá opětovné načtení; rozepsané hodnoty zatím zůstávají viditelné. Po zavření formuláře se starý stav skryje a načtou se aktuální prahy. Souběžná starší kontrola je nesmí přepsat. Formulář zůstává zachován i při dočasném zavření centra upozornění nebo výpadku průběžné kontroly.

Prohlížečová zkouška nad zdrojovou verzí a oddělenou databází propustila změnu na skutečný backend, ale zadržela odpověď. Po vypršení se zobrazila nejistota a další zápis byl vypnutý; nezávislé čtení potvrdilo jediné uložení. Test také zavřel a znovu otevřel panel během čekání, pozdržel starou kontrolu, vyvolal její časový limit a ověřil návrat uložených hodnot po obnovení bez přepsání starou odpovědí. Před opravou tento souběh odhalil, že formulář při výpadku kontroly zmizel. Prošlo sestavení rozhraní a deset backendových testů upozornění. Balíky, Windows, skutečné systémové oznámení a dlouhodobý provoz nebyly touto změnou ověřeny. NEWSRS-033 zůstává otevřený.

## 6. 11. 2026 — oddělená oznámení sledování OBS

Oznámení nyní samostatně sledují stav kontroly OBS v otevřené kartě a kontroly na pozadí. Jejich přerušení nebo vypnutí představuje neznámý stav; běžný stav druhého sledování sám nevyvolá oznámení o odeznění prvního. Oznámení výslovně rozlišují sledování v kartě a na pozadí. Stav je nadále pouze v paměti dané karty a obnovení stránky začíná novým tichým výchozím stavem.

Prohlížečová zkouška nad zdrojovou verzí s dočasnými daty, simulovaným OBS a simulovanými oznámeními ověřila výpadek a zastavení sledování v kartě při současném aktivním sledování na pozadí: nepravdivé oznámení o zotavení nevzniklo. Po opětovném spuštění a úspěšné kontrole přišlo oznámení o odeznění. Prošlo devět souvisejících kontrol oznámení a OBS a sestavení rozhraní. Zkouška neověřuje skutečné doručení systémového oznámení, OBS, Windows ani zabalenou aplikaci. NEWSRS-031 a 033 zůstávají otevřené.

## 6. 11. 2026 — přechod z upozornění k řešení

Centrum upozornění nabízí přímý přechod ke zdrojům při chybě RSS, k hudebním úlohám při jejich selhání a ke stavu OBS při upozornění sledování. Při přechodu se používá stejná ochrana neuloženého návrhu streamu jako u hlavní navigace. Po úspěšném přechodu se centrum zavře a zaměření přejde do hlavního obsahu; funguje i při přechodu na již otevřenou obrazovku. Pokud uživatel odchod odmítne, centrum i rozpracované hodnoty zůstanou zachované.

Prohlížečová zkouška zdrojové verze s dočasnou databází a fiktivním RSS ověřila přechod ke zdrojům a při již otevřených zdrojích, dále se simulovaným upozorněním na úlohu přechod na Generování a odmítnutý i potvrzený odchod od upraveného návrhu streamu. Sestavení rozhraní prošlo. Přechod z upozornění OBS, skutečné OBS, zabalená aplikace a Windows se tímto během samostatně neověřily. NEWSRS-033 zůstává otevřený.

### 6. 11. 2026 — samostatná čerstvost GPU vzorku

Centrum upozornění dosud mohlo zobrazovat měření GPU jako aktuální po celou platnost 90sekundového souhrnu, přestože vzorek GPU má v backendu kratší platnost. Nově v otevřené kartě vyhodnocuje také jeho vlastní čas: při stáří nad 12 sekund nebo času více než dvě sekundy v budoucnosti se teplota označí jako neznámá a staré varování se nepředstavuje jako současné. Ostatní upozornění zůstávají viditelná. Neznámý stav se při porovnání systémových oznámení nepovažuje za odeznění dřívějšího varování. Celková kontrola se obnovuje přibližně každých osm sekund; hodiny UI se kontrolují po pěti sekundách, takže změna může být zpožděna a závisí na systémovém čase a aktivitě prohlížeče.

Prohlížeč se simulovaným vzorkem a posunem hodin ověřil čerstvé varování, přechod na neznámý stav a návrat po novém vzorku. Prošlo 15 backendových testů, čtyři testy oznámení a sestavení UI. Nešlo o skutečné teplotní čidlo, skutečné uspání, doručení systémové notifikace, Windows ani nainstalované balíky. Sonda `tools/probes/alert_thresholds_browser.cjs`.

### 6. 11. 2026 — skutečné čidlo NVIDIA

Zdrojová aplikace a prohlížeč s dočasnou databází načetly skutečnou teplotu NVIDIA RTX 3070. Nezávislé čtení před zkouškou i po ní, API a zobrazení v centru upozornění ukázaly 44 °C. K vyvolání varování byl pouze v dočasné databázi uložen práh 41 °C; teplota nebyla záměrně zvyšována. Zkouška kontrolovala odchylku do 5 °C a proběhla dvakrát, podruhé i s kontrolou číselné hodnoty v rozhraní. Nejde o přehřátí, provoz po delší dobu, skutečné doručení systémové notifikace, Flatpak, Windows nebo test uspání. Sonda `tools/probes/gpu_alert_real_browser.cjs`.

### 6. 11. 2026 — potvrzení uložených prahů

Rozhraní po uložení porovnává kromě nové verze také všechny čtyři vrácené hodnoty prahů se zadáním. Při nesouladu ponechá formulář otevřený, zablokuje další uložení a vyžádá nové načtení. Prohlížeč se skutečným lokálním API a dočasnými daty nechal změnu zapsat, ale upravil jednu hodnotu v odpovědi: rozhraní nezobrazilo potvrzení, zachovalo zadání a po obnovení načetlo skutečně uložené hodnoty; zápis se neopakoval. Sestavení prošlo. Nejde o skutečný výpadek, balíky, Windows ani fyzická čidla. NEWSRS-033 zůstává OPEN.

### 6. 11. 2026 — upozornění na průběžný VST3 efekt

Centrum upozornění přibližně po osmi sekundách čte existující stav průběžného efektu i mimo obrazovku Stream. Upozorní na hlášené selhání toku s VST3, přepnutí na záložní přímý zvuk nebo zaznamenané přebuzené vzorky a nabídne přechod do Streamu. Při nedostupné či zastaralé kontrole dříve aktivního efektu uvádí neznámý stav. Volitelná systémová upozornění mohou hlásit změnu této kategorie, při ztrátě kontroly ji nepovažují za zotavenou; obsahují jen název kategorie. Hlášené ořezání může zahrnovat i dobu s vyřazeným účinkem.

Sestavení a pět testů změn upozornění prošly. Prohlížeč nad dočasným backendem ověřil simulovaný přímý záložní zvuk, nedostupnost, přebuzení, selhání a zastavení. Sledování vyžaduje otevřenou kartu a běžící časovače; může minout krátký stav a nepotvrzuje slyšitelnost ani doručení do OBS. Nejde o zkoušku skutečného pádu efektu, systémového doručení notifikace, Windows či instalačních balíků. NEWSRS-033 a 030 zůstávají OPEN.

### 6. 11. 2026 — upozornění na průběžný zvuk

Centrum samostatně kontroluje také stav průběžného zvukového mostu. Zobrazuje hlášené selhání, obsazení playlistu jiným přehrávačem, čekání v tichu, nedostupné položky a přeskočené položky při přehrávání. Upozornění nabízí přechod do Streamu; kategorie pro volitelná systémová oznámení je oddělena od VST3. Pokud nelze po předchozí aktivní kontrole stav zjistit nebo vzorek zastará, centrum uvede neznámý stav a oznámení jej nepovažuje za zotavení. Stav `idle` není považován za důkaz funkčního přenosu.

Sestavení a šest testů porovnání upozornění prošly. Prohlížeč s dočasným backendem a simulovanými odpověďmi ověřil čekání, nedostupnost, selhání, přeskočení a zastavení; další fáze ověřují cílené testy. Kontrola běží pouze v otevřené kartě přibližně po osmi sekundách a může krátké události minout. Nepotvrzuje slyšitelný zvuk ani veřejné vysílání; skutečný most a OBS, doručení systémových oznámení, Windows a instalační balíky se touto změnou netestovaly. NEWSRS-033 a 024 zůstávají OPEN.

**Doplnění – skutečný místní most:** Zdrojová aplikace v dočasném prostředí spustila skutečný most s FFmpegem z Flatpak runtime. Při prázdném playlistu testovací klient přijal data, stav mostu přešel na čekání a prohlížeč zobrazil upozornění; po zastavení mostu zmizelo. V samostatném běhu byla jediná syntetická skladba nejprve zamítnuta a povoleno přeskakování: most hlásil `waiting_invalid` a centrum zobrazilo odpovídající upozornění. Po novém schválení přešel do `sending` a centrum zobrazilo dřívější přeskočení; po zastavení upozornění zmizelo. Použitá skladba obsahovala ticho a klient kontroloval přijetí bajtů, nikoli poslech nebo dekódování. Skutečné OBS, chyby mostu, systémová notifikace, balíky a Windows zůstávají neověřeny. [Evidence](evidence/2026-11-06-live-audio-alert-real-bridge.json); úkoly OPEN.

### 6. 11. 2026 — historie průběžného zvuku na pozadí

Běžící backend přibližně po deseti sekundách vzorkuje hlášený stav zvukového mostu a VST3 a při změně ukládá druh a čas události. Historie má samostatnou stránkovanou část v centru upozornění a limit 2 000 událostí; neukládá názvy ani identifikátory skladeb. Obě kontroly probíhají postupně, nejde o atomický společný stav. Migrace `0050_live_audio_alerts` vytváří novou historii bez domýšlení dřívějších událostí; záloha ji zachovává a obnova starší verze ji vytvoří prázdnou. Poškozené záznamy nebo databáze brání vytvoření ověřené zálohy.

Prohlížeč a skutečný místní most v dočasných datech zaznamenaly stav zamítnuté syntetické skladby, následné přehrávání po opětovném schválení a předchozí přeskočení. Přechod do přehrávání proběhl při zavřeném centru a objevil se po jeho opětovném otevření; identifikátor skladby v historii nebyl. Zvuk byl synteticky tichý a test nekontroloval poslech. Krátké události mezi vzorky lze minout; při vypnuté aplikaci se nic nesleduje a historie nedokazuje doručení zvuku do OBS ani systémovou notifikaci. Zálohy a obnovy, včetně staršího schématu a odmítnutí neplatných dat, prošly v cílených testech; [evidence místního běhu](evidence/2026-11-06-live-audio-history.json). Windows, skutečná uživatelská data a instalované balíky se neověřovaly. NEWSRS-033, 024 a 034 zůstávají OPEN.

Široká backendová regrese měla 1 516 úspěšných a 22 přeskočených testů a odhalila jeden chybějící popis nových tabulek v metadatech. Po jeho doplnění prošlo 72 cílených testů migrací, záloh, agentního API a aktualizace, jeden se přeskočil. Celá regrese po této opravě opakována nebyla.
## 6. 11. 2026 — upozornění při skutečném selhání zkušebního VST3

Zdrojová aplikace v dočasných datech spustila skutečný místní průběžný zvukový most s výslovně zvoleným přechodem na přímou větev. Syntetický VST3 efekt se po 80 zpracovaných blocích záměrně ukončil. Most následně nahlásil `fallback`, prohlížeč zobrazil upozornění v centru a backend jej zapsal do historie. Místní posluchač přijal data; po zastavení mostu upozornění zmizelo. [Evidence](evidence/2026-11-06-real-vst3-fallback-alert.json), sonda `tools/probes/live_effect_alert_real_browser.cjs`.

Použitá skladba byla synteticky tichá; přijaté bajty nepotvrzují slyšitelnost, kvalitu přímého zvuku ani přesnou délku výpadku. Nešlo o skutečný plugin třetí strany, OBS, fyzické zařízení, systémové doručení oznámení, balík nebo Windows. Příklady nenahrazují nezávislý bezpečnostní audit. NEWSRS-006, 030 a 033 zůstávají OPEN.
