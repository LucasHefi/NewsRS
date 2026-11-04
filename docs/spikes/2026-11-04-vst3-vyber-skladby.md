# Zachování VST3 výběru při hledání v knihovně

NEWSRS-030, návaznost NEWSRS-022 · 4. 11. 2026

VST3 panel nabízí skladby z právě zobrazené stránky knihovny. Po zvolení si skladbu ověřuje samostatně, takže její výběr a vytvořený náhled zachová i při změně hledání nebo stránky. Přibližně každých pět sekund ověřuje aktuální rozhodnutí, dostupnost a stav zdroje a textu. Když kontrola selže, schválení se změní nebo vstup přestane být použitelný, náhled se zneplatní a další zpracování pozastaví. Po návratu na kartu aplikace se již vytvořený náhled dočasně skryje, než se stav znovu ověří. Nové zpracování a uložení kopie navíc provádí vlastní kontrolu serveru.

Kontrola v rozhraní může mít zpoždění, zejména při uspání karty nebo výpadku spojení. Údaj o dostupnosti souboru sám neověřuje jeho plnou integritu; důkladná kontrola probíhá při zpracování. Zneplatnění nemůže odebrat zvuk, který si někdo dříve stáhl.

Automatická prohlížečová zkouška ve zdrojové verzi a v rozbaleném neinstalovaném DEB `.36` se syntetickou skladbou a skutečným efektem LSP ověřila zachování náhledu při filtrování, skrytí a opětovné zobrazení po návratu na kartu, zneplatnění při nedostupné kontrole i odvolaném schválení a následné obnovení práce. V dočasné instalaci Flatpaku `.36` prošlo s týmž efektem zachování při filtrování a zneplatnění při nedostupné kontrole; sonda dále provedla dvoustupňové zpracování, kontrolu izolace a úklid testovacích dat. Prošlo 19 souvisejících backendových testů. [Výsledky a otisky](evidence/2026-11-04-vst3-pinned-selection.json).

Jde o jediný linuxový VST3 balík a syntetická data; nebylo testováno fyzické zvukové zařízení, OBS, vysílání ani Windows. Systémový balíček nebyl instalován a Flatpak běžel v odděleném dočasném prostředí. NEWSRS-030 a širší kompatibilita NEWSRS-006 zůstávají otevřené.
