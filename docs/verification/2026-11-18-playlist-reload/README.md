# Obnova zápisu playlistu po reloadu

Navazující úprava po kandidátovi 20261118.2. Běžný playlist a zásuvka před odesláním změny ukládají verzi, identifikátory položek a požadavek v úložišti aktuální karty. Při návratu nebo reloadu se načte skutečné pořadí. Shoda celé očekávané revize a položek se zobrazí uživateli. Pokud výsledek z načteného playlistu nelze potvrdit, další změna vyžaduje ruční kontrolu. Načtení výsledku požadavek znovu neodesílá.

Chrome při 390 px a skutečné místní API s oddělenými syntetickými daty ověřily filtrovaný přesun, ztrátu odpovědi po serverovém zápisu, reload, srovnání výsledku bez dalšího zápisu, odmítnutí duplicity a blokaci neprokázaného výsledku až do ruční kontroly. Prošlo 28 frontendových testovacích souborů a běžný build. Build hlásí větší JS svazek. Otisky úpravy a logy jsou v této složce.

Důkaz pokrývá playlist a frontu v aktuální kartě. Stávající balíky a úplná regrese zmrazeného kandidáta 20261118.2 mají vlastní otisky.

Generování nově zobrazuje výsledek či chybu přidání do playlistu jen v panelu, ze kterého akce vyšla. Samostatný prohlížečový průchod potvrdil jedno hlášení v DOM při pokusu přidat duplicitní skladbu z knihovny i z výsledku úlohy. Sonda současně ověřila dvě karty a koordinaci náhledu s hlavním přehrávačem.
