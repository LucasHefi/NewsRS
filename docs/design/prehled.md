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
