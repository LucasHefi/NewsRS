# NewsRS: intuitivní řídicí panel

Stav: návrh ke schválení · 13. 11. 2026

## Cíl a hranice

Z NewsRS vytvořit přehledný živý dashboard pro dohled nad agenty, automatizací a vysíláním, s možností bezprostředně upravovat všechny dostupné funkce. Omezit popisy, zachovat důležité stavy, varování a schvalovací pravidla. Testování Windows odložit do pozdější fáze. Tento dokument neschvaluje implementaci ani změnu existujících dat.

## Výchozí stav

- `frontend/src/main.tsx` vlastní přehrávací hook a navigaci; ovládání je dnes jen v Přehledu a Playlistu.
- `PlaylistPanel.tsx` používá revizi a úplné pořadí položek; souběžné změny se musí zachovat a ověřovat.
- `backend/newsrs/feed_scheduler.py` již plánuje volitelné intervaly pro jednotlivé zdroje, s lease a opakovanými pokusy. Nevytvářet další nezávislý plánovač.
- `HardwareStatus.tsx` při chybě či zastarání skrývá data. Historie OBS není historií prostředků počítače.
- Aplikace již obsahuje agentní akce, kontroly oprávnění a rozpracované formuláře. Redesign nesmí obejít jejich pravidla ani zahodit rozpracované změny.

## Návrh rozhraní

1. **Společný rámec:** trvale viditelná kompaktní lišta přehrávače při všech stránkách i scrollování, jediná instance přehrávání. Aktuální skladba, průběh, základní ovládání a tlačítko fronty. Obsah a ovládací prvky nesmí lišta překrývat; mobilní rozložení včetně bezpečných okrajů.
2. **Fronta:** rozbalitelný panel s aktuální a následující skladbou, postupným zobrazením či virtualizací existujícího úplného seznamu; serverové stránkování až po ověření potřeby a zachováním pozice. Přetažení myší i dotykem, alternativní přesun klávesnicí a tlačítky. Plné pořadí, také při filtru, musí zůstat neporušené. Optimistický náhled výslovně označit jako neuložený; konflikt revize nebo neznámý výsledek vyřešit obnovením a nabídkou opakování, nikdy tiše nepřepsat agenta ani jinou kartu.
3. **Přehled:** jen fronta/playlist, nové RSS zprávy a kompaktní stavový panel; významné chyby a stavy práce/agentů v něm zůstanou dohledatelné bez zahlcení. Každý prvek vede k příslušné práci. V detailu procesu a agentů zobrazit frontu, stavy čeká/běží/chyba/dokončeno, poslední událost, schválení, čas a původ změny a proklik k zásahu; zachovat práva a kontext rozhodnutí.
4. **Zprávy:** rozložení jako e-mailový klient: zdroje a filtry, seznam zpráv s ikonou zdroje, titulkem, časem a stavem, detail pro čtení a akce výběru, zamítnutí a předání do tvorby. Úzké obrazovky přepínají seznam a detail. Správa, přidání, aktualizace a nastavení zdrojů jsou dostupné z hlavičky a kontextu zdroje. U ikon bezpečný lokální fallback; externí favikony nenačítat bez posouzení soukromí. Zachovat vyhledávání, výběry, verze, konflikty, hromadné akce a pravidla. Náhled použije existující data; nedůvěryhodné RSS/HTML bezpečně ošetřit a externí obsah automaticky nespouštět.
5. **Stav počítače:** kompaktní ikony, procenta a malé ukazatele dostupných CPU/RAM/GPU hodnot; po rozkliknutí detail, čas posledního vzorku a historie. Navrhnout sběr nezávislý na OBS: výchozí vzorkování 10 s, retence 24 hodin, limit vzorků, úklid a ověření dopadu na výkon, zálohování a obnovu; nedostupné hodnoty a mezery nepředstírat. U výpadku ponechat poslední hodnotu viditelnou a označenou jako zastaralou.
6. **Všechny stránky:** sjednotit navigaci, hustotu, ovládání, tlačítka a stavy. Dlouhé vysvětlivky přesunout do kontextové nápovědy; srozumitelný název a přístupný popisek u ikon. Kritická varování a nezbytné důsledky akcí ponechat přímo u akce. Úpravy, schvalování, nastavení a pokročilé operace musí zůstat dostupné z frontendu.

## Data a automatizace

- Nově přidané zdroje mají výchozí interval 10 minut; možnost interval změnit nebo automatiku vypnout. U existujících zdrojů zachovat zvolený interval i nastavení „Ručně“, vypnuté zdroje, backoff, ochranu proti souběhu a ruční obnovu. Automatika běží pouze při běhu backendu. Stav, poslední/příští kontrola a chyba jsou dostupné v detailu.
- Jednotná strategie obnovy: neodstraňovat poslední úspěšná data během čekání, rozlišovat načítání, zastarání, chybu a neznámý výsledek zápisu. Zachovat rozpracované vstupy, výběr, fokus a pozici scrollu. Zamezit překrývání požadavků a starším odpovědím přepisujícím novější; synchronizovat změny agentů a dalších karet.
- Jemné přechody a interpolace hodnot pouze mezi známými vzorky, bez předstírání aktuálnosti; stabilní rozměry panelů, žádné blikání. Respektovat reduced motion, limity výkonu a chování při odpojení i návratu spojení.

## Postup po schválení

1. Zmapovat všechny stránky, dostupné akce a kritická upozornění; zaznamenat funkční a vizuální výchozí stav. Provést Dream Loop: snímek běžící aplikace, vygenerovat cílový realistický návrh a iterativně porovnávat skutečné snímky; cílový vzhled zvlášť ověřit na stránce Zprávy. 
2. Navrhnout sdílené komponenty, vizuální systém, přístupnost a chování stavů; před zavedením ověřit migraci, retenci metrik a obnovu záloh.
3. Zavést stabilní rámec, trvalý přehrávač a frontu včetně bezpečné změny pořadí.
4. Zavést přehled, hardware a historii; navázat na existující plánovač RSS a upravit výchozí konfiguraci dle výše uvedených pravidel.
5. Přepracovat Zprávy, následně všechny zbývající stránky a agentní pracovní postupy. Průběžně ověřovat, že jsou původní operace dosažitelné.
6. Dokončit integraci, testy, vizuální porovnání, opravy a dokumentaci. Windows ověření vést jako odložený samostatný úkol.

## Kritéria přijetí

- Přehrávání pokračuje při navigaci; přehrávač a fronta jsou dosažitelné i na malém displeji, bez druhého audio procesu a překrytí obsahu.
- Dlouhá fronta funguje plynule; změna pořadí je přesná i při souběhu, s klávesnicí a dotykem, bez ztráty položek.
- Při pomalé síti, chybě, návratu spojení a souběhu agenta se UI nerozpadá, nemizí poslední data ani rozepsaná práce a zastaralé údaje jsou rozlišeny.
- Výchozí RSS interval a jeho nastavení fungují po restartu, nevytvářejí paralelní obnovy ani duplicity a respektují vypnutí a chyby.
- Přehled obsahuje požadované tři oblasti; Zprávy umožňují čtení, filtrování, práci se zdroji i rozhodování. Agentní a administrační akce zůstávají dostupné.
- Grafy mají časovou osu, mezery a ohraničenou historii; plynulé animace jsou vypnutelné systémovou volbou. Ověřit klávesnici, čtečku, kontrast a šířku 390 px i desktop.
- Provést odpovídající backendové a frontendové testy, build a scénáře v prohlížeči v Linuxu: pomalé/chybné odpovědi, více karet, konflikt revize, refresh/restart a přesun skladby. Windows neoznačovat za ověřené.

## Upřesnění oprávnění agentů — 14. 11. 2026

Uživatel rozhodl, že nové zdroje vytvořené agentem a nové zdroje z přijatého agentního importu OPML mají stejný desetiminutový výchozí interval. Oprávnění k vytvoření nebo importu proto zahrnuje i naplánování opakovaných síťových požadavků. Existující zdroje a jejich nastavení včetně ručního režimu se touto změnou nepřepisují; import vyžadující potvrzení zakládá zdroje až po přijetí.
