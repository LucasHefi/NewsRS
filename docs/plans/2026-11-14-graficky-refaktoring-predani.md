# Grafický refaktoring NewsRS – přehled ověření

Aktuální konsolidovaná inventura a vlastnictví zbývající práce: [18. 11. 2026](2026-11-18-inventura-a-tasky.md). Tento soubor zachovává dřívější výsledky s jejich původním rozsahem.

Zadání tvoří uživatelem dodaný plán a devět schválených obrázkových návrhů. Tento souhrn popisuje místní pracovní strom; není dokladem nasazení ani úplného převzetí. Podrobné chronologické výsledky a jejich meze jsou v [průběžném stavu](2026-11-14-graficky-refaktoring-stav.md); [inventura](2026-11-14-graficky-refaktoring-inventura.md) mapuje komponenty a datové zdroje.

| Požadavek plánu | Aktuální důkaz | Otevřené ověření |
| --- | --- | --- |
| 1. Inventura | Mapa devíti stránek, sdíleného rámce a datových zdrojů; seznam agentních skupin a porovnání přítomnosti panelů. | Mapa není úplným seznamem všech akcí a jejich stavů. Původní výchozí snímky nebyly systematicky uloženy. |
| 2. Vizuální systém | Sdílené barvy, komponenty a oba motivy; vybrané páry kontrastu a mobilní šířky zkontrolovány. | Kontrast všech stavů a praktické ověření systémové preference omezení pohybu. |
| 3. Rámec a přehrávač | Jedna instance; na syntetických datech ověřeny navigace při přehrávání, vybrané výpadky a koordinace náhledu. | Poslech zvuku, další souběhy a kompletní přístupnost přehrávače. |
| 4. Přehled | Monitorovací rozložení, odpovídající text navázaný na skladbu, prázdné a vybrané chybové stavy ověřeny v izolované instanci. | Další kombinace zastaralých a nedostupných údajů a čtečka. |
| 5. Zprávy a Texty | Seznam a detail, mobilní rozložení, vybrané operace, verze, konflikty a klávesové zaměření ověřeny se syntetickými daty. | Všechny kombinace zdrojů, filtrů a konfliktů; skutečná čtečka. |
| 6. Generování a Playlist | Konfigurace, fronta, knihovna, přesuny, vybrané chyby a ovládání klávesnicí ověřeny s testovacími daty. | Skutečná generovací úloha a poslech, dotyk, delší seznamy a zbylé chybové scénáře. |
| 7. Stream a Modely | Rozvržení a nedostupné stavy ověřeny; simulované aktivní OBS přešlo při chybě služby na neznámý stav. | Průchod tímto rozhraním se skutečně připojeným OBS, přípravou modelů a skutečnou čtečkou; žádné nové licenční potvrzení nebylo provedeno. |
| 8. Statistiky a Nastavení | Dostupné hodnoty a vybrané výpadky; skupiny nastavení, uchování vybraných formulářů a syntetická obnova přes potvrzovací dialog uživatelského rozhraní. | Všechny agentní operace, další stavy obnovy a čtečka. |
| 9. Ověření a předání | Porovnání dostupných stavů s obrázky, průchody devíti stránek na 320/390 px, vybrané klávesové scénáře, build a cílené automatické testy. | Snímky každé stránky v desktopové a mobilní podobě nejsou systematicky uchovány. Chybí úplná regrese stavů, čtečka a souhrnná akceptace. |

Po následných úpravách prošlo 28 frontendových testovacích souborů a úplný běh backendové sady skončil výsledkem 2 392 prošlo, 27 přeskočeno a jedno potlačené upozornění. Testy nepokrývají skutečnou čtečku ani celé grafické ověření. Jednotlivé výsledky, data a omezení jsou uvedeny v průběžném stavu.

Orca a OBS jsou v prostředí nainstalovány, ale to samo o sobě neprokazuje funkční propojení čtečky s testovacím prohlížečem ani provoz uživatelovy konfigurace OBS. Testovací prohlížeč ve zde dostupném ovládání neposkytuje nativní pracovní plochu; dřívější diagnostika AT-SPI nenašla přístupný obsah stránky. Simulace, strom přístupnosti ani starší izolované OBS sondy nenahrazují požadovaný průchod aktuálním rozhraním.

## Kontrola přijetí po úplné backendové regresi

- **Implementace vizuálního směru:** všech devět hlavních obrazovek bylo přepracováno a v dostupných stavech porovnáno s návrhy. Doklad je dílčí: všechny kombinace obsahu a trvale uložené desktopové i mobilní snímky nejsou k dispozici.
- **Dostupnost existujících funkcí:** inventura komponent, statických názvů a vybraných obsluh nenašla kromě opravené navigace ve správě zdrojů další jednoznačně odstraněnou funkci. Úplná sémantická inventura všech dynamických akcí a jejich stavů doložena není.
- **Funkční regrese:** úplný backendový běh a frontendové testy prošly s uvedenými výjimkami. Prohlížečové scénáře pokrývají vybrané běžné, konfliktní a chybové stavy, nikoli všechny kombinace.
- **Klávesnice a mobil:** hlavní navigace a vybrané pracovní postupy prošly; u všech stránek byly zkontrolovány základní šířky. Kompletní průchod všemi ovládacími prvky a dotykem není doložen.
- **Čtečka, kontrast a omezení pohybu:** existují dílčí kontroly stromu, popisků, kontrastu a zdrojových pravidel. Hlasový výstup skutečné čtečky, úplný kontrast všech stavů a praktická změna systémové preference pohybu zůstávají neověřené.
- **Jediný přehrávač:** jedna instance v rozhraní, návaznost mezi stránkami a souběh dvou karet byly ověřeny syntetickými daty. Skutečný poslech a veškeré externí souběhy doloženy nejsou.
- **Pravdivost stavů a OBS:** vybrané výpadky a syntetický stav OBS byly ověřeny, ale aktuální rozhraní nebylo v tomto běhu vyzkoušeno se skutečným připojením OBS a všemi oprávněními.
- **Předání:** místní změny a výsledky jsou zaznamenány, ale výše uvedené body neumožňují označit celé zadání za dokončené nebo nasazené. Připravený [ruční postup](2026-11-15-manualni-overeni-grafickeho-refaktoringu.md) uvádí konkrétní scénáře pro zbývající ověření.
