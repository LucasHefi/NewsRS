# Obrazová média a místní návrh scény – dílčí ověření

Stav NEWSRS-025: **částečně hotovo, úkol zůstává otevřený**. V části Stream lze importovat místní PNG, JPEG, WebP, MP4 a WebM do 1 GiB, média seřadit v návrhu, nastavit délku 2–600 sekund, přizpůsobení obrazu a jednu textovou vrstvu. Scény mají ukládané verze; při souběžné úpravě se odmítá zastaralá verze. Ve scéně lze položky přesouvat a odebrat; smazání souboru z knihovny zatím chybí.

Náhled probíhá pouze v prohlížeči, video je ztlumené a mezi položkami se používá střih. Při chybě načtení se zobrazí náhradní obrazovka. Chybí předání scény do OBS, další obrazové a textové vrstvy, jiné přechody, synchronizace s hudbou a plné ověření výsledného vysílání. Nevzniká tak zatím scéna v OBS ani důkaz o výstupu do streamu.

Import kontroluje hlavičku a omezuje velikost, dobu, souběh a volné místo, ale nedekóduje celý soubor a neprokazuje jeho bezpečnost či práva k použití. Odpovědnost za práva zůstává na uživateli. Podpora konkrétního kodeku závisí na prohlížeči. Soubor je uložen odděleně pod náhodným identifikátorem a při čtení se ověřuje jeho integrita; opakovaná čtení mohou využít místní paměť výsledku podle atributů souboru. Systém nezaručuje ochranu před současnou úpravou dat jiným procesem se stejnými právy. Pád během importu může zanechat nepřiřazený soubor, automatický úklid zatím neexistuje.

Nešifrovaná záloha nyní zahrnuje evidovaná média a obnovuje je spolu s historií scén; chybějící či změněný soubor zabraňuje vytvoření platné zálohy. Testována je i obnova záloh schémat 0013, 0014 a 0015, včetně starého manifestu bez obrazových médií. Neověřovala se záloha mimo počítač ani Windows. Import a obnova jsou zatím ověřeny jen na Linuxu.

## Provedené zkoušky

Úplná místní backendová sada: 173 úspěšných testů; sestavení rozhraní úspěšné. Testy zahrnují import, neplatné typy, nedostatek místa, příliš pomalý import, limit souběžných importů, načítání části souboru, chybějící či změněná média, historii a konflikt verzí scén, zálohu, obnovu i starší schémata.

V prohlížeči s oddělenými zkušebními daty se dekódoval platný testovací PNG, přehrálo ztlumené ukázkové MP4, při odebrání souboru se zobrazila náhradní obrazovka a upravená scéna se uložila jako nová verze. Média byla předem vložena testovacím klientem, nikoli prostřednictvím výběru souboru v prohlížeči. Skutečné OBS ani vysílací služba se při těchto zkouškách nespouštěly.
