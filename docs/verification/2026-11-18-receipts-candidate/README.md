# Linux kandidát NewsRS 20261118.3

Lokální kandidát navazuje na [20261118.2](../2026-11-18-linux-candidate/README.md). Změny zahrnují [ověření výsledku zápisu playlistu po reloadu](../2026-11-18-playlist-reload/README.md), jedno oznámení v Generování a trvalé potvrzení ručních zápisů textu.

## Balíky a aktualizace

- DEB `data/build/newsrs-prototype_20261118.3_amd64.deb`
- Flatpak `data/build/newsrs-prototype_20261118.3_x86_64.flatpak`
- Otisky `packages.sha256`. Zdroj, testy a oba webové výstupy identifikují `source.sha256` a `test-source.sha256`.

Použijte [instalační a zálohovací postup](../2026-11-18-linux-candidate/README.md) s balíky a otisky z tohoto adresáře. Tento kandidát mění databázové schéma z `0116_agent_work_link_cleanup` na `0117_local_lyric_receipts`. Před aktualizací vytvořte zálohu staré verze. Pro návrat ke staršímu sestavení lze použít oddělenou kopii původní zálohy.

## Ověřeno

- Při ručním vytvoření, úpravě i schválení textu je potvrzení ve stejné databázové transakci jako změna. Potvrzení obsahuje identifikátor operace a konkrétní revizi. Opakování stejného požadavku přinese původní revizi a souběžné opakování nevytvoří druhý text. Identifikátor z jiného vstupu se odmítne.
- V Chrome při 390 px prošel reload po ztrátě již zapsané odpovědi pro všechny tři operace. Dočasně chybějící potvrzení nechalo zápisy zablokované. Výsledek se dohledal čtením, historie potvrdila tři očekávané revize. Sonda používá skutečný místní backend a oddělené syntetické podklady.
- Prošlo 28 frontendových testovacích souborů, oba frontendové buildy, první spuštění obou balíků v dočasných profilech a porovnání obsahu DEB se zdrojem po bytech. Oba balíky mají shodné LICENSE a NOTICE. Build hlásí větší JS svazek.
- Izolované rozbalení aktualizace DEB z .2 na .3 i odebrání zachovaly syntetická data. Aktualizace Flatpaku z .2 na .3 navíc úspěšně provedla migraci, kontrolu integrity a odinstalaci se zachováním dat. Provozní instalace nadále používá dřívější verzi.
- Cílená kontrola přesného potvrzení po obnově a převodu staršího archivu skončila dvěma úspěchy. Širší migrační běh skončil na časovém limitu. Úplný běh .3 byl přerušen. Pět pozorovaných selhání v téže kopii reprodukoval [diagnostický výběr](logs/frozen-plugin-fixture-diagnostic.log), který potvrdil chybějící projektové příklady pluginů v testovací kopii. Úplný běh se správně připravenými příklady pokračuje nad [novým kandidátem](../2026-11-19-track-decision/README.md).

## Místní průchod nad balíky

Finální Flatpak s hostitelským procesem z finálního DEB prošel od syntetického RSS přes skutečný Ollama `qwen2.5:7b-instruct`, YuE2 na RTX 3070 a prohlížečový playlist až do odděleného OBS 33.0.1 s výhradně místním příjmem. OBS potvrdilo 169 snímků, korelaci zvuku 0,9919 při překryvu 10,25 s a zastavení přenosu. Flatpak poté vytvořil a obnovil zálohu testovací sady. V obnovené kopii se potvrdil shodný WAV, zdroj a playlist. Log je v `logs/newsrs-receipts-flatpak-pipeline.log`.

[Navazující ověření fokusu Textů](../2026-11-18-lyric-receipt-focus/README.md) popisuje změnu pracovního stromu po tomto zmrazení.
