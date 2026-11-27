# NewsRS – zbývající ruční ověření grafického refaktoringu

Tento postup je připravený, nikoli provedený test. Navazuje na [přehled předání](2026-11-14-graficky-refaktoring-predani.md) a [průběžný záznam](2026-11-14-graficky-refaktoring-stav.md). Použijte lokální sestavení z aktuálního pracovního stromu, oddělenou testovací datovou složku a syntetické zprávy, texty a skladby. Před výsledkem zapište datum, verzi či stav pracovního stromu, operační systém, prohlížeč a verzi čtečky. Nezaznamenávejte hesla, přístupové klíče ani soukromý obsah.

## Čtečka a klávesnice

1. Zapněte Orcu nebo jinou čtečku a otevřete testovací NewsRS v podporovaném prohlížeči. Tabem najděte „Přejít na obsah“, aktivujte jej a ověřte oznámení hlavního obsahu. Projděte všech devět položek navigace: ověřte název a aktuální stránku, nadpis a umístění zaměření po přechodu.
2. Na Přehledu přečtěte aktuální stav skladby, původ a text, frontu a upozornění. Porovnejte s viditelným obsahem. Při prázdném playlistu ověřte, že čtečka nepředstavuje prázdný nebo nedostupný stav jako přehrávání.
3. Ve Zprávách projděte filtry, výběr položky, její zdroj a rozhodovací tlačítka. Ověřte oznámení názvu, stavu a výsledku akce. Na úzké obrazovce zkontrolujte přechod mezi seznamem a detailem i návrat.
4. V Textech zvolte syntetický návrh, přečtěte jeho zdroje a historii, otevřete editor, změnu uložte a samostatně schvalte. Sledujte oznámení výsledku a zaměření; při schválení ve filtru návrhů zkontrolujte návrat do knihovny.
5. V Generování zkontrolujte popisky výběru textu, stylu a parametrů a stavy úloh a skladeb. V Playlistu přesuňte syntetickou položku tlačítky nebo klávesovými šipkami, ověřte oznámení jejího pořadí a vraťte původní pořadí. Zkontrolujte varování u položky vyžadující kontrolu.
6. V přehrávači ověřte oznámení názvu, stavu, pozice a hlasitosti, spuštění, pauzu a zastavení. Otevřete frontu a zavřete ji klávesou Escape; zaměření se má vrátit k tlačítku Fronta. Při přechodu mezi stránkami zkontrolujte pokračování téže skladby a přítomnost jediného přehrávače.
7. Ve Streamu a Modelech přečtěte stav, čas kontroly, neznámé hodnoty a upozornění. Ověřte dostupnost běžných a pokročilých částí bez spuštění vysílání, stažení modelu nebo potvrzení licence.
8. Ve Statistikách ověřte názvy hodnot, dostupnost, čas a textovou alternativu historie. V Nastavení projděte oblasti a jednu rozbalenou agentní skupinu. U syntetické zálohy otevřete potvrzení obnovy: čtečka má oznámit název a důsledek, počáteční zaměření má být na Zrušit a Escape má vrátit zaměření na původní tlačítko. Obnovu není třeba spouštět.
9. Zopakujte vybrané přechody s tmavým i světlým motivem a na úzké obrazovce. U každé chyby poznamenejte stránku, kroky, očekávané a skutečné hlášení i zaměření. Zkontrolujte, že všechna důležitá varování mají text a nejsou sdělena pouze barvou.

## Skutečné připojení OBS – bez veřejného vysílání

Použijte vlastní oddělený testovací profil a ověřte, že OBS nevysílá na veřejný cíl. Ve Streamu zvolte odpovídající podporovaný způsob čtení stavu, vyplňte místní přístup jen do určeného pole a spusťte jednorázovou kontrolu. Ověřte shodu stavu, názvu scény, rozměrů a času kontroly s OBS. Zastavte nebo odpojte testovací čtecí službu a ověřte, že aplikace přejde na neznámý stav a staré hodnoty nejsou vydávány za aktuální. Nezahajujte veřejné vysílání ani neměňte živé scény jako součást tohoto průchodu. Stav OBS sám nedokazuje doručení ani poslech.

## Záznam výsledku

Pro každý scénář zapište **prošlo / selhalo / nezkoušeno**, prostředí a konkrétní pozorování. U selhání přidejte reprodukovatelné kroky a případně snímek bez citlivých údajů. Zvlášť označte skutečný poslech, skutečné OBS, simulované chyby a situace, které nebylo možné provést. Výsledky následně doplňte do průběžného záznamu; dokud zůstávají požadované scénáře neověřené, nepovažujte je za dokončené.
