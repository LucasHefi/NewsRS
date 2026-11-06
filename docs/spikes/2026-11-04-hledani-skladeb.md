# Hledání v knihovně skladeb — 4. 11. 2026

V Generování lze hledat v celé knihovně podle uloženého názvu skladby, názvu zdrojové zprávy, názvu zdroje nebo použitého modelu a kombinovat hledání se stavem návrh / schváleno / zamítnuto. Hledání nerozlišuje velikost písmen, zachovává však diakritiku; znaky `%` a `_` jsou součástí hledaného textu. Prohledávají se názvy uložené u konkrétní verze zdroje a textu, nikoli celý text písně. Prázdný filtr zobrazí všechny skladby.

API `/api/v1/tracks` přijímá volitelné `q` (nejvýše 200 znaků) a `status`; výběr probíhá před `limit` a `offset`. Rozhoduje poslední uložené rozhodnutí, skladba bez rozhodnutí je návrh. Výchozí odpověď zůstává seznamem skladeb. Zobrazení aktualizuje hledání až po výslovném potvrzení, při změně filtru se vrací na první stránku a staré odpovědi se nezobrazí jako výsledky nového hledání. Při chybě načítání se předchozí seznam zahodí a zobrazí se chyba. Při souběžných změnách se mohou záznamy mezi stránkami přesunout.

V prohlížeči se skutečným API a 24 syntetickými skladbami prošlo nalezení starší položky mimo první stránku, česká diakritika a doslovné `%_`, změna rozhodnutí při aktivním filtru a zahazování výsledků při simulovaném výpadku. Stejný průchod proběhl s backendem a rozhraním rozbaleného DEB a v dočasně nainstalovaném Flatpaku `.35`; u Flatpaku byla ověřena shoda backendového souboru i sestaveného rozhraní a stylů. Šířka ovládání byla kontrolována také při šířce okna 390 px a snímek syntetické knihovny při 1280 px byl vizuálně zkontrolován. Prošlo 26 cílených backendových testů a sestavení rozhraní. [Evidence a otisky](evidence/2026-11-04-track-search.json).

Žádná skladba se při hledání nepřehrává ani neschvaluje automaticky. VST3 vybírá ze zobrazené stránky knihovny, takže změna stránky nebo filtru může zrušit předchozí výběr a náhled. Seznam sám neověřuje úplnou integritu audia ani práva; příslušné kontroly při schválení a přehrávání zůstávají v platnosti. Použita byla jen fiktivní data, DEB nebyl systémově instalován a Flatpak měl dočasnou instalaci. Reálná instalace, zvuk, OBS, stream a Windows tímto testem nejsou ověřeny. NEWSRS-022 zůstává OPEN.

**Pozdější změna:** Omezení z předchozího odstavce platilo v době původní zkoušky. Následná úprava zachovává již zvolenou VST3 skladbu i náhled při změně filtru nebo stránky a stav samostatně kontroluje; [podmínky a nové testy](2026-11-04-vst3-vyber-skladby.md).

## 2026-11-04 — skladby související s textem

U každého uloženého textu vede **Zobrazit skladby** do knihovny filtrované podle identity textového dokumentu. Přechod funguje i u změněného nebo neschváleného textu, protože slouží k dohledání historie; související starší skladby zůstávají viditelné se svou samostatnou kontrolou aktuálnosti. Zahrnuty jsou všechny revize textu i navazující VST3 kopie. Při přechodu **Vytvořit hudbu** zůstává dosavadní kontrola schválení a aktuálních zdrojů a knihovna také nabízí související skladby. Filtr lze vypnout, kombinovat s hledáním a stavem a zcela zrušit. Při výpadku se staré výsledky skryjí. API přijímá `lyric_document_id`; filtr se uplatňuje před stránkováním.

Ve zdrojové verzi, z rozbaleného DEB a v dočasném Flatpaku `.48` skutečný prohlížeč na fiktivní knihovně ověřil dohledání skladby mimo první stránku, oba přechody z textu, klávesový fokus, zapnutí a zrušení filtru, výpadek a obnovení a neaktuální text s nepřístupným přidáním do playlistu. Cílené backendové testy ověřily i starší revize, skládání filtrů a všechny čtyři kroky zkušebního VST3 řetězce; celkem prošlo 34 testů a sestavení rozhraní. [Strojová evidence](evidence/2026-11-04-lyric-track-handoff.json).

Jde o propojení jednoho textového dokumentu s uloženými skladbami, nikoli automatické určení průchodu celé zprávy. Test nepoužil fyzické audio, OBS, skutečné vysílání, systémovou instalaci ani Windows; souběžné změny mohou položky mezi stránkami přesunout. NEWSRS-017 a 022 zůstávají OPEN.
# 6. 11. 2026 — stažení skladby z knihovny

U dostupné skladby lze v knihovně výslovně stáhnout WAV pod názvem s jejím identifikátorem. Používá se stejná kontrola a zvuková cesta jako při místním poslechu, i pro návrhy a zamítnuté skladby; stažení nemění rozhodnutí ani playlist a samo neověřuje práva či kvalitu. Stav dostupnosti se může změnit před požadavkem a jiný proces může po kontrole obsah souboru změnit během přenosu. Staženou kopii aplikace dále nespravuje ani neodvolává.

Prohlížeč s dočasnou databází stáhl syntetický WAV, porovnal jej se zvukem vydaným API a ověřil zachování stavu skladby. Sestavení rozhraní prošlo. Nešlo o skutečnou skladbu, poslech, Windows ani nový balík; NEWSRS-022 zůstává otevřený.
