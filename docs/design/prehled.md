# Vizuální zadání NewsRS: Přehled

Referenční návrh schválený uživatelem 2. listopadu 2026: [screenshot Přehledu](newsrs-prehled-reference.png). Jde o generovaný návrh obrazovky, nikoli funkční aplikaci; jeho skutečné rozlišení je 1717 × 916 px. Cílová referenční pracovní plocha pro návrh je 1920 × 1080 px.

## Směr a hierarchie

- Profesionální hudební a streamovací studio: tmavý grafit, jemně oddělené plochy, střídmý tyrkysový akcent, případně fialový pro průběh. Čitelná typografie, jednotné ikony, prostor a bez rušivých dekorací. Zachovat také plánované světlé téma.
- Horní lišta s názvem NewsRS, skutečným stavem systému a přístupem k upozorněním. Vlevo navigace Přehled, Zprávy, Texty, Generování, Playlist, Stream, Modely, Statistiky a Nastavení; aktivní položka je zřetelná.
- Hlavní část ukazuje posloupnost Zpráva → Text → Píseň → Playlist → Stream. Každý krok má skutečný stav a jednu hlavní akci přiměřenou stavu. Výběr zprávy má jasnou vizuální prioritu, pokud je dalším krokem; přednost akce se může měnit podle kontextu.
- Vybrané RSS zprávy mají čitelný titulek, zdroj, čas a výběr; vedle nich panel aktuálního generování se skutečným stavem, modelem, enginem, variantou vah, zařízením a průběhem, je-li dostupný.
- Dole přehrávač aktuální skladby s časem, přehráním/pozastavením a další skladbou a přehled několika položek fronty; prázdný playlist má srozumitelný stav.
- Vpravo kompaktní stav streamu: platforma, připojení, rozlišení, FPS, datový tok a chyby; klidné indikátory CPU, GPU a RAM. Nastavení a detaily zůstávají dostupné v příslušných obrazovkách.

## Provádění a kontrola

- Screenshot je vizuální a dispoziční vzor, nikoli přesná specifikace dat či důkaz funkčnosti. Ukázkové titulky, model YuE2-3B, yue2.cpp, Q8_0, RTX 3070, YouTube Live, hodnoty a stavy jsou příklady; zobrazovat aktuální konfiguraci a skutečná data. Neznámé nebo nedostupné hodnoty nepředstírat ani nenahrazovat nulou. Zejména nesmí vzniknout nesoulad čísel průběhu mezi panely jako v ukázce.
- Stav načítání, prázdný stav, chyba, odpojení, dokončení a rozpracovanost musí být srozumitelné také bez barvy. Ovládání podporuje klávesnici, viditelný focus, popisky a dostatečný kontrast. Vhodně přizpůsobit menším oknům, škálování a webu bez překryvu a ztráty funkčnosti.
- Funkčnost přibývá podle existujících milníků: M1 základ navigace, rozvržení a RSS; M3 generování a přehrávač/playlist; M4/M6 stream, metriky a upozornění. Nepřipravené části zobrazit poctivě jako nedostupné nebo je zatím vynechat; nesimulovat živá data jako skutečná.
- Ověřit implementaci proti referenci při 1920 × 1080 i v menším okně a při zvětšení rozhraní; doložit snímky a zkontrolovat reálná data, stavy, čitelnost a průchod klávesnicí. Výkon a přístupnost hodnotit podle existujících NFR a úkolu NEWSRS-040.

Kanonický tracker a milníky jsou v Obsidianu: `Projects/NEWSRS-NewsRS/Project.md`, `Backlog.md` a jednotlivé TaskNotes. Stávající funkční požadavky, světlejší motiv a podmínky schválení obsahu tímto návrhem nezanikají.

## Dílčí ověření souhrnu 4. listopadu 2026

Karty Průběhu tvorby zobrazují souhrn aktuálně vybraných verzí zpráv, textů s poslední revizí ve stavu schváleno, záznamů dokončených skladeb a položek playlistu. Jde o nezávislé počty celé knihovny, nikoliv o průchod jedné zprávy řetězcem. U textů se započítává stav poslední revize i tehdy, když se později změní zdroj; samotný počet skladeb či položek nezaručuje dostupný soubor ani schválení. Platnost zdrojů a souborů se nadále kontroluje při použití. Stav OBS vychází z poslední kontroly; bez ní je neznámý. Při výpadku načítání počty zmizí a zobrazí se nedostupnost.

V izolovaném prohlížeči na fiktivních datech a se simulovanými metrikami prošlo zobrazení počtů, výpadek a obnovení služby, rozložení na 1920 × 1080 a 390 px a dosavadní kontroly přehrávače. [Velké okno](verification/2026-11-04-prehled-workflow-1920.png) · [malé okno](verification/2026-11-04-prehled-workflow-390.png). Smyslové posouzení, úplné kontextové určení dalšího kroku, Windows a integrovaná QA zůstávají otevřené.

Stejná prohlížečová zkouška prošla i nad backendem a rozhraním rozbaleného DEB `data/build/newsrs-prototype_20261104.46_amd64.deb` a v dočasně nainstalovaném Flatpaku `data/build/newsrs-prototype_20261104.46_x86_64.flatpak`. Oba balíky jsou místní prototypy, nikoli vydání ani systémová instalace. Prošlo 34 souvisejících backendových testů. [Strojová evidence](../spikes/evidence/2026-11-04-workflow-overview.json).

## 4. listopadu 2026 — čitelnost a první krok

Stavové texty a ovladače v Přehledu, údaje o streamu i navigace jsou větší; při výchozí velikosti písma prohlížeče mají stav a tlačítka workflow 13 px, nadpisy panelů 18 px a titulky zpráv 16 px. Na šířce 390 px se údaje o streamu řadí do jednoho sloupce. Tmavý i světlý motiv zůstávají dostupné.

Přehled nabídne **Vybrat zprávy** jako první krok pouze tehdy, když aktuální souhrn neobsahuje žádnou vybranou zprávu, textový dokument včetně návrhů, záznam dokončené skladby ani položku playlistu. Toto zohlednění všech textových dokumentů má zabránit tomu, aby pouhá absence schváleného textu skryla již rozepsanou práci. Při nedostupném souhrnu se žádný další krok automaticky nedoporučuje. Počty zůstávají nezávislé a neprokazují kompletní řetězec ani připravenost vysílání.

Prohlížeč s oddělenými fiktivními daty ověřil zobrazení, prázdný souhrn, samotný rozepsaný text, smíšený stav, výpadek a obnovu, přechod do Zpráv, klávesový focus, přehrávač a tmavý i světlý motiv. Stav s nulovými počty byl dále ověřen nad skutečně prázdnou testovací databází ve zdrojové verzi a rozbaleném DEB. Funkční prohlížečový průchod s fiktivním playlistem prošel také ve zdrojové verzi, rozbaleném DEB a dočasném Flatpaku `.56`. Testovací měření počítače a některé odpovědi stavového API byly simulované; zvuk byl umělé ticho. Nešlo o systémovou instalaci, skutečný OBS, fyzické audio ani uživatelská data.

Kontrola rozvržení proběhla při šířkách 1920, 640 a 390 px; 640px pohled přibližuje dostupnou šířku při dvojnásobném zvětšení okna 1280 px, ale **není testem skutečného zoomu prohlížeče**. Dřívější CSS simulace 200 % se týká jen ovladačů přehrávače. Pro vybrané texty a tlačítka byl při výchozím nastavení prohlížeče změřen kontrast nejméně 4,91:1; nejde o úplný audit všech barev. [Prázdná databáze](verification/2026-11-04-prehled-citelnost-prazdny.png) · [1920 px](verification/2026-11-04-prehled-citelnost-1920.png) · [390 px](verification/2026-11-04-prehled-citelnost-390.png) · [světlý motiv](verification/2026-11-04-prehled-citelnost-light.png) · [640 px](verification/2026-11-04-prehled-citelnost-640.png). [Strojová evidence](../spikes/evidence/2026-11-04-overview-readability.json).

Přehled nově na základě souhrnných počtů nabídne možný další krok i při existujících datech: kontrolu textů, hudebního modelu a skladeb nebo playlistu. Jde o pomůcku, nikoli přiřazení konkrétní zprávy ke konkrétní skladbě; kontrola platnosti se stále provádí zvlášť. Doporučené tlačítko je propojeno s textovým vysvětlením. Při chybě načtení žádný krok zvýrazněn není.

V prohlížeči se zdrojovou verzí a rozbaleným DEB `.84` prošel skutečný výběr fiktivní zprávy v dočasné databázi, dalších pět simulovaných stavů, chyba načtení, vazba vysvětlení na tlačítko a šířka 390 px. Dočasný Flatpak `.84` prošel prohlížečovým ověřením Přehledu a přehrávače včetně simulovaných změn souhrnu. První Flatpakový běh skončil na zastaralém očekávání zvýraznění; opravený test prošel. Podkladové backendové testy měly 3 úspěšné výsledky. [Strojová evidence](../spikes/evidence/2026-11-04-workflow-recommendations.json).

Smyslové posouzení, skutečná čtečka obrazovky, skutečný zoom prohlížeče, doporučení pro konkrétní navazující záznam, Windows a integrovaná QA zůstávají otevřené.

## Návazné texty vybrané zprávy — 4. 11. 2026

U jednotlivé vybrané zprávy Přehled ověřuje, zda existuje související text, a pokud ano, nabídne přechod přímo na filtrovaný seznam s fokusem. Zahrnuje i starší znění zprávy a případy, kdy zpráva byla dalším zdrojem. Existenci nelze zaměňovat za aktuálnost nebo schválení; podrobnosti a případné upozornění jsou u textu. Při nedostupném ověření se neodvozuje, že text chybí. Seznam vybraných zpráv se při otevřeném Přehledu obnovuje přibližně po pěti sekundách; při přechodu se výběr a znění zprávy znovu ověřují. Samostatná kontrola souvisejících textů se obnovuje přibližně po 15 sekundách.

Prohlížeč se zdrojovou verzí a rozbaleným DEB `.85` ověřil fiktivní zprávu a skutečně uložený text v dočasné databázi, jeho přímé otevření, fokus, filtr a neznámý stav při výpadku. Dočasný Flatpak `.85` ověřil přechod na související text v prohlížeči s vlastním syntetickým zdrojem. Backendové testy zahrnuly hlavní, další a historický zdroj i nepřihlášený přístup. Starší evidence kontextových doporučení měla dva chybné názvy výstupních polí; byly odstraněny a je u nich zaznamenán původní obsah a skutečně testované chování. [Strojová evidence](../spikes/evidence/2026-11-04-overview-related-lyrics.json). Skutečná čtečka obrazovky, Windows, systémová instalace a další návaznosti zůstávají neověřené.

## 5. listopadu 2026 — fokus při přechodu mezi obrazovkami

Po změně obrazovky se nyní klávesový fokus předá hlavnímu obsahu a titulek stránky se aktualizuje podle zvolené části. Při prvním načtení se fokus nepřemisťuje. Přímý přechod k souvisejícím textům má nadále vlastní fokus seznamu po ověření předané zprávy.

Sestavení rozhraní prošlo. V prohlížeči s dočasnou databází a fiktivním RSS se ověřil přechod z Přehledu do Zpráv, fokus hlavního obsahu, následující Tab do pole názvu zdroje a změna titulku. Vytvoření fiktivní zprávy a textu poté ověřilo návrat do Přehledu a zaměření filtrovaného seznamu souvisejících textů. Průchod proběhl nad zdrojovým backendem a nově sestaveným rozhraním, bez systémové instalace. Testovací sonda byla rozšířena o stejné kontroly, ale její automatizovaný běh se nyní nepodařilo spustit, protože v prostředí není dostupná její závislost Playwright.

Pokus o skutečné zvětšení v použitém prohlížeči nezměnil měřítko; skutečný zoom a čtečka obrazovky tak nadále nebyly ověřeny. Při této kontrole neproběhl audit všech obrazovek ani celé přístupnosti.

## 5. listopadu 2026 — aktuálnost stavu a limit počtu úloh

Přehled při pravidelném načítání souhrnu, fronty a náhledu playlistu výslovně žádá odpověď bez využití mezipaměti. API pro rozpracované úlohy a náhled playlistu navíc označuje úspěšné odpovědi jako soukromé a neukládané. Pokud seznam rozpracovaných úloh dosáhne serverového limitu 20, Přehled uvádí „alespoň 20“, protože další položky mohou existovat. Stav fronty stále sám o sobě nepotvrzuje, že proces právě běží; zařízení úlohy nelze z těchto údajů spolehlivě určit.

Prošlo sestavení rozhraní a osm cílených backendových testů včetně nových kontrol hlaviček. Původní pokus o testy v omezeném prostředí se zastavil bez výsledku, opakování s přístupem pro místní testy prošlo. Prohlížečová sonda byla rozšířena o scénář 20 simulovaných úloh; v této kontrole nebyla spuštěna, protože její Playwright není v prostředí dostupný. Balené verze, skutečné souběžné generování a čtečka obrazovky se nyní neověřovaly.

### Oprava návazného fokusu

Předchozí obecné předání fokusu mohlo po přímém otevření skladeb k textu přebít zaměření knihovny. Po úpravě pořadí předání se nejprve zaměří hlavní obsah a cílová obrazovka může následně zaměřit konkrétní seznam. Sestavení prošlo; v prohlížeči se zdrojovou verzí a oddělenou databází s fiktivní zprávou a ručním textem se ověřil přechod do knihovny skladeb se zapnutým filtrem a fokusem knihovny, návrat do Přehledu a fokus seznamu souvisejících textů. Prohlížečová automatizační sonda obsahuje odpovídající nové kontroly, ale nebyla nyní spuštěna. Neověřovala se čtečka obrazovky ani zabalené verze.

### Automatizované ověření návazných změn — 5. 11. 2026

Tři dříve doplněné prohlížečové scénáře nyní prošly nad zdrojovým backendem a sestaveným rozhraním v Chrome 157 s dočasnými daty. Ověřily fokus a titulek při navigaci, přímé zaměření souvisejících textů a skladeb, výběr skladby po odebrání a obnovení schválení a popisek „alespoň 20“ při simulovaném seznamu úloh. Další stavy a výpadky v těchto sondách se ověřovaly s fiktivními nebo simulovanými daty. Playwright 1.64.1 se připravil offline do dočasného adresáře. [Evidence a otisky](../spikes/evidence/2026-11-05-overview-playlist-browser.json). Nebyl spuštěn skutečný hudební model, OBS, instalátor, Windows 11 ani čtečka obrazovky.

## 6. listopadu 2026 — čerstvost údajů OBS

Přehled nyní sdílí hranici čerstvosti s upozorněním OBS: kontrolu starší než 35 sekund nebo více než pět sekund v budoucnosti nepovažuje za současnou. V takovém případě workflow uvádí neznámý stav, panel zobrazuje čas poslední kontroly a skrývá staré rozlišení, FPS a odhad toku. Čas se v otevřené aplikaci aktualizuje přibližně po pěti sekundách a při návratu do okna; uspání může vyhodnocení zpozdit.

Prohlížeč se simulovanou odpovědí OBS a posunem času ověřil čerstvé údaje, zastarání i návrat. Prošly související testy monitoru a upozornění, sestavení UI a rozsáhlá zkouška Přehledu a přehrávače se syntetickými daty. První opakování starší zkoušky zůstalo na formuláři kvůli ochraně záměrně rozepsaného textu; po úpravě testu, který potvrdil opuštění, prošla. Skutečné OBS, Windows, instalátory, uspání a dlouhodobý provoz touto změnou ověřeny nebyly. Sonda `tools/probes/overview_obs_freshness_browser.cjs`.
## 6. listopadu 2026 — vybrané zprávy po návratu do karty

Seznam vybraných zpráv při změně viditelnosti karty odstraní předchozí zobrazení a po návratu načte stav znovu; během čekání nenabízí staré tlačítko pro vytvoření textu. Na pozadí se pravidelná obnova seznamu neprovádí. Požadavek výslovně nežádá odpověď z mezipaměti. Kontroly při samotném vytváření textu nadále ověřují verzi a výběr zprávy.

Prohlížečová zkouška s dočasnou databází změnila rozhodnutí o fiktivní zprávě při simulovaném skrytí karty a pozdržela odpověď po návratu. Původní zpráva a akce se během čekání nezobrazily; následně se ukázal prázdný stav a po opětovném výběru se zpráva vrátila. Prošly i související scénáře Přehledu, navigace, souvisejících textů a úzkého okna; sestavení UI prošlo. Test nepředstavuje skutečné uspání počítače, všechny prohlížeče, Windows ani instalační balík. NEWSRS-012 zůstává OPEN.
## 6. listopadu 2026 — dostupná obrazovka Statistiky

Navigace Statistiky nyní otevírá obrazovku s existujícím souhrnem knihovny: počtem aktuálně vybraných zpráv, uložených textů, textů se schváleným posledním zněním, záznamů dokončených skladeb a položek playlistu. Počty pocházejí ze společného databázového snímku a nepopisují jeden společný řetězec ani nezaručují použitelnost zdrojů a souborů. Souhrn se obnovuje výslovným tlačítkem a uvádí čas načtení; při chybě se staré počty skryjí. Obrazovka také zpřístupňuje existující stav počítače a historii práce. Údaje o publiku, dosahu a doručení platformami jsou označené jako nedostupné.

Prohlížeč se zdrojovou aplikací a dočasnou databází ověřil výchozí nulový počet, skutečný výběr fiktivní zprávy a aktualizaci počtu, načtení historie, výpadek souhrnu a jeho obnovení, fokus navigace a šířku 390 px. Prošel i stávající prohlížečový scénář Přehledu a sestavení UI. Nešlo o uživatelská data, dlouhodobou analytiku, skutečné účty platforem, Windows ani instalátor. NEWSRS-012 a 032 zůstávají OPEN.
