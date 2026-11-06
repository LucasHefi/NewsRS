# NEWSRS-038: dílčí historie přístupu sdíleným heslem

U experimentálního [přihlášení přes SSH](2026-11-03-ssh-tunel.md) se do místní databáze nově zapisuje přijetí přihlášení, odmítnutí nesprávného hesla, chyba ověření hesla, omezení dalších pokusů a odhlášení. Přijetí a odhlášení lze propojit náhodným označením relace, které není přihlašovacím tokenem. Záznam obsahuje pouze pořadové číslo, čas, druh události a případné označení relace; heslo, jeho otisk, token, IP adresu, obsah zpráv ani jiné vstupy do něj aplikace nevkládá. Návratová odpověď při přijetí může být ztracena, takže samotný záznam nepotvrzuje, že uživatel stránku otevřel.

V Nastavení → **Historie přístupu** lze záznamy prohlížet po stránkách i později při běžném spuštění bez přihlášení. V tomto výchozím režimu je historie dostupná stejně jako ostatní místní data. Výpis ukazuje pouze začátek označení relace; nejde o identitu člověka ani zařízení. Časy a souvislosti mohou být samy citlivé. Čas je časem počítače a může se při změně hodin posunout; pořadí vychází z čísla záznamu.

Přijetí přihlášení se nejprve zapíše; pokud zápis selže, přihlášení se nepovolí. Odhlášení naopak zruší relaci i při chybě zápisu a aplikace na chybějící záznam upozorní. U neúspěšných pokusů je zápis pouze dle dostupnosti databáze; při její chybě může chybět. Opakované pokusy v době omezení se slučují nejvýše do jednoho záznamu za minutu a omezení je pouze v paměti procesu. Nezapisují se všechny odmítnuté požadavky, neplatné formuláře, chyby původu, vypršení relací ani přístupy mimo tento režim. Historie nezačne zpětně obsahovat starší události.

Databázové schéma se mění na `0041_access_events`. Před aktualizací dat je potřeba ověřit zálohu; desktopový prototyp u podporované starší databáze požádá o potvrzení a připraví a zkusí obnovit zálohu. Odmítnutí ponechá starou databázi. Záloha databáze obsahuje i tuto historii; obnova starší zálohy vrátí historii pouze do okamžiku zálohy. Zálohy nejsou šifrované a heslo ani jeho soubor neobsahují. Návrat na starší schéma, který by odstranil existující záznamy, migrace odmítne.

Toto je **dílčí provozní historie**, nikoli úplný nebo proti manipulaci chráněný bezpečnostní audit. Neidentifikuje jednotlivé uživatele, zařízení ani všechny změny a nebrání oprávněnému místnímu uživateli změnit databázi nebo obnovit starou zálohu. Při plném disku, chybě databáze nebo násilném ukončení mohou události chybět. Historie se automaticky nemaže a její velikost časem roste. Pokrytí, role, identity, nezávislá ochrana evidence, víceuživatelský přístup a skutečné vzdálené zařízení zůstávají otevřené.

## Ověření

Automatické zkoušky na dočasných datech ověřily přijetí a zamítnutí hesla, rozlišení chyby samotného ověření od nesprávného hesla, sloučení omezených pokusů, vazbu odhlášení na stejnou relaci, odmítnutí přihlášení při chybě úložiště i zrušení relace při nemožném zápisu odhlášení. Další testy zahrnují souběžné zápisy, stránkování při příchodu nového záznamu, odmítnutí poškozené historie, zálohu a obnovu záznamů, obnovu staré zálohy bez vymyšlené historie a ochranu před downgrade se záznamy.

Skutečný Chromium zobrazil historii a propojil dříve uložené odhlášení s původní relací v místním SSH tunelu s dočasným serverem a syntetickými klíči. Tentýž průchod proběhl také v rozbaleném DEB `20261104.19` se skutečným příkazem pro nastavení hesla; chyba zápisu v grafickém zobrazení byla simulovaná, zatímco chování backendu při chybě se testovalo samostatně. Kód a rozhraní rozbaleného DEB odpovídaly zdrojům. Aktualizace `0040 → 0041` se v DEB a Flatpaku `20261104.19` zkoušela na oddělených datech: odmítnutí ponechalo starou verzi, potvrzení zachovalo fiktivní RSS zdroj, připravilo a ověřilo zálohu a založilo prázdnou historii. Dialogy aktualizace byly simulované; Flatpak samostatně prošel běžným spuštěním a kontrolou rozhraní, nikoli přihlášením přes SSH. [Evidence](evidence/2026-11-04-access-history.json).

Nešlo o systémovou instalaci, uživatelská data, skutečný vzdálený počítač, Windows ani nezávislý bezpečnostní audit. NEWSRS-034, 038 a 039 zůstávají OPEN.

Úplná backendová regrese po opravě shody migrační tabulky s datovým modelem prošla: 1 058 úspěšných a 8 přeskočených testů. Byla zahájena před posledními dvěma doplněnými kontrolami; konečná samostatná sada historie a přihlášení měla 22 úspěšných testů. Sestavení rozhraní prošlo.

## Odhlášení všech relací — 4. 11. 2026

V režimu s heslem může přihlášený uživatel po potvrzení ukončit všechna současná přihlášení této instance, včetně vlastního. Přihlášení, jehož ověřování začalo před tímto zrušením a dosud nedostalo relaci, nemůže po zrušení vytvořit platnou relaci. Již zpracovávané požadavky mohou doběhnout. Heslo se nemění a nové přihlášení s platným heslem je nadále možné. Účinnost platí pro jednu běžící instanci; nejde o zrušení relací jiného procesu, odpojení SSH ani ochranu proti přístupu ke stejnému účtu operačního systému.

Pro každou v okamžiku zrušení aktivní relaci se systém pokusí zapsat stávající událost odhlášení. Zápisy nejsou společnou transakcí, nemusejí všechny uspět a historie nerozlišuje hromadné odhlášení od jednotlivých. Při chybě zápisu se relace i tak zruší a stránka na neúplný záznam upozorní. Při ztrátě odpovědi nelze z klienta zaručit, zda operace proběhla.

Automatické testy používají pouze dočasná data a pokrývají dvě relace, nepovolený původ, chybějící historii, nové přihlášení a souběh s právě ověřovaným heslem. Prohlížeč ověřil dvě nezávislé relace a odhlášení v místní zdrojové i rozbalené DEB verzi. Nejde o nezávislý bezpečnostní audit, vzdálené zařízení, skutečný SSH tunel v této zkoušce, Windows ani systémovou instalaci. Úkol NEWSRS-038 zůstává otevřený.

Cílená sada měla 25 úspěšných testů. Základní spuštění dočasného Flatpaku `.83` prošlo; přihlášení ve Flatpaku tato zkouška neověřovala. [Strojová evidence](evidence/2026-11-04-logout-all.json).

Úplná backendová regrese po této změně: **1 273 úspěšných a 22 přeskočených testů**.

## Přehled aktivních relací a ukončení vybrané — 5. 11. 2026

V heslem chráněném režimu lze v Nastavení výslovně načíst aktivní relace této běžící instance a po dalším potvrzení ukončit jinou vybranou relaci. Vlastní je označena a ukončuje se dosavadním tlačítkem pro odhlášení. Zobrazuje se pouze náhodné označení, přibližné stáří a doba nečinnosti; nejde o identitu uživatele ani zařízení. Seznam je okamžitý snímek, ne aktualizovaný přehled. Při nejisté odpovědi se před dalším pokusem vyžaduje nové načtení.

Ukončení a ověření oprávnění probíhá pod společným zámkem relací. Stejně jako při běžném odhlášení se následně pokusí zapsat událost do historie; při chybě zápisu zůstává relace zrušená a rozhraní upozorní. Zápis historie a zrušení nejsou atomické; již probíhající požadavky mohou doběhnout. Funkce neruší SSH spojení, přihlášení jiného procesu ani možnost nového přihlášení sdíleným heslem.

Prošlo 22 testů přihlášení a pět testů historie přístupů, sestavení rozhraní a prohlížečová zkouška dvou nezávislých relací nad lokálním serverem a dočasnou databází: potvrzené ukončení druhé relace ji skutečně zneplatnilo, vlastní zůstala dostupná a vznikl záznam. Chyba zápisu historie se ověřila backendovým testem, nikoli prohlížečem. První spuštění testů bez cesty ke zdrojům neprošlo; opakování s `PYTHONPATH=backend` prošlo. Zkouška neobsahovala skutečný vzdálený počítač, SSH, instalátor, Windows ani nezávislý bezpečnostní audit. Sonda `tools/probes/local_access_browser.py --sessions-only`; NEWSRS-038 zůstává OPEN.

### Ověření v testovacích balících

Lokálně sestavený DEB `data/build/newsrs-prototype_20261105.2_amd64.deb` (SHA-256 `79314e81da8d8da68886553538fdcda93cf565b6d8a99c79da87fd0be652a0aa`) se rozbalil do dočasné složky. Jeho vlastní spouštěč nastavil syntetické heslo bez jeho zobrazení a prohlížeč ověřil dvě relace, potvrzené odhlášení druhé, zachování vlastní a událost v historii. Nešlo o systémovou instalaci.

U DEB a Flatpaku `data/build/newsrs-prototype_20261105.2_x86_64.flatpak` (SHA-256 `33afb15d4a90a134b43d67099060e1c62a1d39edc7dd68d7126a0433aa1c1851`) prošel převod oddělené syntetické databáze `0047 → 0048`: odmítnutí zachovalo staré schéma, potvrzení zachovalo fiktivní zdroj a zpřístupnilo zálohu. Dialogy byly simulované. Dočasně instalovaný Flatpak prošel také základním spuštěním a uchováním dat mezi spuštěními; přihlášení a správu relací v něm tento test neověřoval. [Evidence](evidence/2026-11-05-session-management-packages.json). Vzdálené zařízení, skutečný SSH tunel, Windows a nezávislý bezpečnostní audit zůstávají otevřené.

### Oprava souběžné kontroly času relací

Čas pro vytvoření, obnovení, výpis a pročištění relací se nově měří až po získání společného zámku. Předtím mohla čekající operace použít starší čas a mylně vyhodnotit relaci vzniklou mezitím jako neplatnou; podobně se pod zámkem nyní měří i čas omezení přihlašovacích pokusů. Pravidla vypršení se nemění.

Deterministické testy pozdržely jednotlivé operace před získáním zámku, mezitím vytvořily jinou relaci a ověřily, že obě zůstanou platné. Celá související sada měla 30 úspěšných testů; po opravě znovu prošel prohlížečový scénář dvou relací na dočasné databázi. Zkoušky neprokazují všechny souběhy, nezávislý bezpečnostní audit ani vzdálený přístup. Výše uvedené balíky `20261105.2` byly sestaveny před touto opravou a neobsahují ji. NEWSRS-038 zůstává OPEN.

### 5. 11. 2026 — správa relací přes testovací SSH tunel

Rozšířená sonda spustila pouze na místní smyčce dočasný SSH server Paramiko 4.0.0, OpenSSH klienta, chráněnou zdrojovou aplikaci a Chrome se syntetickým heslem a nově vytvořenými dočasnými klíči. V prvním běhu prošlo přihlášení, odmítnutí chybného hesla, izolace cookie, záznam historie a hromadné odhlášení dvou relací. Ve druhém běhu se dvě relace zobrazily, potvrzením se ukončila pouze druhá, její API přístup byl odmítnut, první zůstala aktivní a odhlášení se objevilo v historii. V obou bězích byly záměrně odmítnuty nesprávný hostitelský klíč, klientský klíč a obsazený port; zprávy OpenSSH o těchto odmítnutích byly součástí negativní kontroly. Prošlo 46 souvisejících testů.

První prohlížečová zkouška navíc použila simulovanou odpověď pro selhání zápisu historie; nejde o skutečně vyvolanou chybu databáze v tomto běhu. Testovací server a klient nevyjednaly postkvantovou výměnu klíčů. Nebylo použito vzdálené zařízení, uživatelské klíče, skutečná SSH/VPN infrastruktura, zabalený Flatpak nebo Windows; nejde o nezávislý bezpečnostní audit. Výsledky a otisky: [evidence](evidence/2026-11-05-ssh-session-current.json). NEWSRS-038 zůstává otevřený.

## 6. 11. 2026 — nedostupný stav a nejisté odhlášení

Nastavení nyní při nedostupném nebo neplatném stavu přihlášení zobrazí chybu a možnost další kontroly, místo aby celý oddíl zmizel. Kontrola má osmivteřinový limit; odhlášení a načítání historie přístupů mají desetisekundový limit. Pokud výsledek odhlášení nelze potvrdit, aplikace jej sama neopakuje. Čas u ostatních relací je popsán jako čas od posledního požadavku: mohou jej obnovovat i automatické kontroly otevřené aplikace, takže nedokládá nečinnost člověka ani nezaručuje odhlášení po 30 minutách bez jeho zásahu.

Prohlížečová zkouška skutečně spuštěné místní chráněné aplikace a dvou relací použila dočasnou databázi a syntetické heslo. Při simulovaném výpadku kontroly stavu zobrazila chybu, po návratu umožnila ověření a ukončení jiné relace. Závěrečné odhlášení server provedl, ale prohlížečová sonda zahodila odpověď: rozhraní uvedlo nejistotu, neposlalo druhý požadavek a původní relace už byla odmítnuta. Sestavení rozhraní prošlo. Test nevyvolal skutečný časový limit, SSH, vzdálené zařízení ani nezávislý bezpečnostní audit. NEWSRS-038 zůstává otevřený.

## 6. 11. 2026 — nečinnost bez automatického prodlužování

Server nyní u chráněné instance neprodlužuje relaci běžnými požadavky, včetně automatických POST požadavků. Uživatelské rozhraní při ovládání v popředí posílá samostatné hlášení nejvýše jednou za minutu; server dál sám kontroluje 30minutovou nečinnost a dvanáctihodinové maximum. Prošlou relaci nelze tímto hlášením obnovit. Po potvrzeném odmítnutí aktivity se rozhraní přesměruje na přihlášení. Při nedostupném spojení se hlášení nemusí doručit, při dalším ovládání se může zkusit znovu. Události neprokazují osobu a držitel relace je může napodobit. Čas v přehledu označuje poslední hlášenou činnost, nikoli zaručenou přítomnost člověka.

Automatické testy ověřily, že čtení ani syntetický průběžný POST neprodlouží čas, nepovolený původ hlášení odmítne, platné hlášení čas obnoví a prošlá relace zůstane neplatná. Prošlo 31 testů přihlášení a historie. Prohlížeč v dočasné místní instanci prokázal hlášení při ovládání a omezení četnosti, dále dvě relace a odhlášení. Plných 30 minut v prohlížeči, různé asistivní technologie, skutečný vzdálený počítač, SSH, zabalená aplikace a nezávislý bezpečnostní audit se netestovaly. Vypršení může ovlivnit další přehrávání v kartě a již načtený obsah nemusí ihned zmizet. NEWSRS-038 zůstává otevřený. Doporučení pro serverové vynucování expirace a omezení tohoto mechanismu popisuje [OWASP Session Management](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html).

Navazující prohlížečová zkouška spustila skutečný místní server s dočasnou databází a výhradně testovacím čtyřsekundovým limitem nečinnosti. Opakované automatické dotazy nejprve dostávaly odpověď 200, po vypršení 401; další ovládání stránky vyvolalo přesměrování na přihlášení. Aby se v krátkém pokusu překonala minutová prodleva mezi hlášeními aktivity, hodnota času používaná prohlížečem při omezení četnosti byla uměle urychlena; serverový čas běžel běžně. Znovu prošlo 31 backendových testů s běžným nastavením. Test nepředstavuje třicetiminutový provoz, ověření SSH, vzdáleného zařízení ani asistivních technologií. Běžný limit se neměnil.

Rozhraní nyní mezi činnosti zahrnuje také ovládání kolečkem myši či obdobnou událost prohlížeče. Ve stejném zkráceném scénáři Chromium ověřilo, že tato událost odešle hlášení a relace zůstane platná déle než čtyři sekundy od předchozí činnosti; po následné nečinnosti vyprší navzdory automatickým dotazům a další ovládání otevře přihlášení. Sestavení prošlo. Jde o syntetické ovládání v jednom prohlížeči; různé způsoby posouvání, čtečky obrazovky, skutečný vzdálený přístup a celý třicetiminutový interval ověřeny nejsou.
## 6. 11. 2026 — zachování návrhu při vypršení relace

Pokud v chráněném režimu hlášení činnosti zjistí vypršení přihlášení, karta se sama nepřesměruje. Nabídne přihlášení v nové kartě a následné výslovné ověření; do té doby je možné rozepsané hodnoty v původní kartě prohlédnout. Neúspěšné ověření ponechá upozornění i obsah viditelný. Po úspěšném ověření se sledování činnosti obnoví. Původní relace zůstává na serveru neplatná; přihlášení ani ověření neobnovuje již odmítnuté operace. Obnovení nebo zavření původní stránky rozpracovaný obsah samo neukládá.

Prohlížečová zkouška proti skutečnému místnímu serveru s dočasnými daty použila testovací čtyřsekundovou nečinnost a urychlené hodiny prohlížeče pro omezení četnosti hlášení. Ověřila, že automatické kontroly relaci neprodlužují, posunutí kolečkem ji prodlouží a po dalším vypršení zůstane neuložený návrh streamu zachován i po neúspěšném ověření. Nové přihlášení v druhé kartě a následné ověření návrh zachovalo. Prošlo sestavení rozhraní a 31 souvisejících backendových testů. Nešlo o skutečný třicetiminutový interval, vzdálený stroj, SSH, balíky, všechny typy rozepsaných formulářů ani bezpečnostní audit. NEWSRS-038 zůstává otevřený.

### 6. 11. 2026 — rozepsaný text při vypršení relace

Prohlížeč ve zdrojové aplikaci s dočasnými daty a testovacím čtyřsekundovým limitem vyplnil název a dva řádky ručního textu. Po vypršení přihlášení a novém přihlášení v další kartě zůstaly oba údaje v původním formuláři; API potvrdilo, že se bez uložení nevytvořil návrh. Běžný čas relace se neměnil, prohlížečové hodiny pro omezení hlášení aktivity byly urychlené. První pokus zůstal na výslovném potvrzení opuštění dříve rozepsaného nastavení streamu; po doplnění potvrzení test prošel. Nejde o celý běžný interval, skutečný vzdálený stroj, SSH, balíček, všechny formuláře ani bezpečnostní audit. NEWSRS-038 zůstává OPEN.
### 6. 11. 2026 — historie zvuku přes testovací SSH tunel

Zdrojová aplikace `a7949b1` běžela s dočasnými daty, syntetickým heslem a dočasnými SSH klíči. Skutečný OpenSSH klient přes místní testovací Paramiko server a prohlížeč ověřil, že API historie průběžného zvuku před přihlášením a po odhlášení vrací 401; alternativní host `127.0.0.1` odmítá před přihlášením i po něm. Po přihlášení vracelo API 200 s `no-store`, prohlížeč zobrazil historii a odpověď neobsahovala testovací heslo ani hodnotu cookie. Týž běh znovu ověřil odmítnutí chybného hostitelského a klientského klíče, cizího původu a obsazeného portu, správu relací i odhlášení. První nově doplněný jednotkový test očekával přesnou hlavičku `private, no-store`, ale chráněný režim ji správně nahrazuje `no-store`; po úpravě očekávání prošlo všech 55 souvisejících testů. [Evidence](evidence/2026-11-06-ssh-live-audio-history.json).

Jde o místní loopback se syntetickými údaji; neověřuje skutečný vzdálený počítač, uživatelské klíče, Windows, systémovou instalaci nebo nezávislý bezpečnostní audit. Testovací SSH server nevyjednal postkvantovou výměnu klíčů. NEWSRS-038 zůstává OPEN.
