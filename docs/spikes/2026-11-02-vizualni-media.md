# Obrazová média a místní návrh scény – dílčí ověření

Stav NEWSRS-025: **částečně hotovo, úkol zůstává otevřený**. V části Stream lze importovat místní PNG, JPEG, WebP, MP4 a WebM do 1 GiB, média seřadit v návrhu, nastavit délku 2–600 sekund, přizpůsobení obrazu a jednu textovou vrstvu. Scény mají ukládané verze; při souběžné úpravě se odmítá zastaralá verze. Ve scéně lze položky přesouvat a odebrat; smazání souboru z knihovny zatím chybí.

Náhled probíhá pouze v prohlížeči a video je ztlumené. Scéna umožňuje střih nebo rozjasnění z tmavé. Při chybě načtení se zobrazí náhradní obrazovka. Předání scény do OBS je experimentální a ověřené pouze simulací, viz níže. Chybí další obrazové a textové vrstvy, jiné přechody, synchronizace s hudbou a plné ověření výsledného vysílání.

Import kontroluje hlavičku a omezuje velikost, dobu, souběh a volné místo, ale nedekóduje celý soubor a neprokazuje jeho bezpečnost či práva k použití. Odpovědnost za práva zůstává na uživateli. Podpora konkrétního kodeku závisí na prohlížeči. Soubor je uložen odděleně pod náhodným identifikátorem a při čtení se ověřuje jeho integrita; opakovaná čtení mohou využít místní paměť výsledku podle atributů souboru. Systém nezaručuje ochranu před současnou úpravou dat jiným procesem se stejnými právy. Pád během importu může zanechat nepřiřazený soubor, automatický úklid zatím neexistuje.

Nešifrovaná záloha nyní zahrnuje evidovaná média a obnovuje je spolu s historií scén; chybějící či změněný soubor zabraňuje vytvoření platné zálohy. Testována je i obnova záloh schémat 0013, 0014 a 0015, včetně starého manifestu bez obrazových médií. Neověřovala se záloha mimo počítač ani Windows. Import a obnova jsou zatím ověřeny jen na Linuxu.

## Provedené zkoušky

Úplná místní backendová sada: 173 úspěšných testů; sestavení rozhraní úspěšné. Testy zahrnují import, neplatné typy, nedostatek místa, příliš pomalý import, limit souběžných importů, načítání části souboru, chybějící či změněná média, historii a konflikt verzí scén, zálohu, obnovu i starší schémata.

V prohlížeči s oddělenými zkušebními daty se dekódoval platný testovací PNG, přehrálo ztlumené ukázkové MP4, při odebrání souboru se zobrazila náhradní obrazovka a upravená scéna se uložila jako nová verze. Média byla předem vložena testovacím klientem, nikoli prostřednictvím výběru souboru v prohlížeči. Skutečné OBS ani vysílací služba se při těchto zkouškách nespouštěly.

## Samostatný obrazový výstup

U uložené scény je v editoru místní adresa bez ovládacích prvků. Stránka zobrazuje poslední uloženou verzi scény, obrázky a ztlumená videa střídá podle zadaných délek s jednoduchým střihem, podporuje fit/fill a jeden text. Scénu kontroluje přibližně pět sekund po dokončení předchozího načtení; nová uložená verze začne od první položky. Při chybě scény či média zobrazí tmavou náhradní obrazovku, při obnovení dostupnosti se znovu pokusí zobrazit obsah. Již načtené médium může zůstat viditelné do dalšího průchodu; pro další průchod používá novou adresu, aby se znovu ověřila dostupnost. Časování podléhá omezením prohlížeče a není synchronizováno s playlistem.

Výstup lze otevřít v místním prohlížeči; adresa je závislá na běžící vývojové aplikaci a jejím původu a portu. Samotné otevření adresy nevytvoří OBS scénu; experimentální samostatný krok jejího vytvoření je popsán níže. Hlavní vývojové API nemá přihlašování a nelze je tímto považovat za zabezpečené pro vzdálený přístup. Možnosti konkrétního prohlížeče a kodeku rozhodují o funkci videa.

V oddělené dočasné databázi a lokálním prohlížeči se ověřilo střídání syntetických obrázků a titulku, načtení nové uložené verze, otevření adresy z editoru, syntetické H.264 video se ztlumeným zvukem, znovunačtení po obnovení souboru, náhrada po jeho odebrání i po ukončení backendu. Při první zkoušce prohlížeč uchovával již načtený obrázek po odebrání souboru; po doplnění odlišné adresy pro každý další průchod se náhrada zobrazila. OBS, vysílání, jeho vestavěný prohlížeč, finální balení a Windows se neověřovaly; úkol zůstává OPEN.


## Volitelný údaj o skladbě — 3. 11. 2026

V editoru lze do místní adresy obrazového výstupu přidat volitelné zobrazení názvu skladby a názvu původního RSS zdroje. Jde o informaci, kterou průběžně hlásí spolupracující přehrávač NewsRS používající stejnou databázi; není to nezávislé potvrzení slyšitelného zvuku, aktuálního výstupu OBS ani platformy. Zobrazení nezahrnuje samostatný poslech v knihovně, externí M3U a jiné přehrávače. Položka se ukáže pouze při platném oprávnění přehrávače a aktuálním schválení skladby, textu i zdroje. Po pauze, zastavení, změně schválení, ztrátě spojení či zastarání hlášení zmizí. Backend považuje zprávu za čerstvou nejvýše devět sekund; obrazová stránka se ptá přibližně každé dvě sekundy po dokončení předchozího dotazu. Při zpoždění, výpadku nebo uspání prohlížeče není přechod okamžitý a již zobrazený údaj může přechodně zůstat viditelný. Časování obrazů samotných se zvukem synchronizováno není.

V oddělené testovací databázi se dvěma prohlížečovými kartami se tichá syntetická skladba promítla do scény; po pauze a po odebrání schválení titulek zmizel, po pokračování se znovu objevil. Volba je výchozím stavem vypnutá a mění konkrétní adresu výstupu, nikoli uložený návrh scény. Na místním vývojovém API je údaj přístupný místním klientům; samotná aplikace ani adresa nejsou zabezpečené pro veřejné zveřejnění. Test neověřuje skutečné OBS, platformy, jiné prohlížečové procesy ani Windows.

## Přechod scény — 3. 11. 2026

Návrh scény umožňuje nastavit střih nebo rozjasnění z tmavé po dobu 0,5 sekundy. Nejde o vzájemné prolnutí dvou médií: předchozí médium se odebere a nové se po načtení rozjasní z tmavého pozadí, včetně textu scény. Stejná komponenta zajišťuje náhled i samostatný obrazový výstup. Přechod se uloží s každou verzí scény a použije se i při prvním zobrazení; časovač celkové délky zahrnuje načítání a přechod, takže pomalý soubor může mít kratší viditelnou dobu nebo se nestihne zobrazit. Při systémové volbě omezeného pohybu se animace vypne. Synchronizace s hudbou a zajištění plynulého streamu nejsou součástí této změny.

Migrace `0019_visual_transition` zachová staré scény se střihem a zapisuje nastavení do neměnné historie. Obnova záloh podporovaných starších verzí přidává stejnou výchozí hodnotu; nové zálohy uchovávají nastavení. Testy zahrnují validaci a konkurenci verzí, převod staré databáze a zálohy i obnovu nového nastavení. V prohlížeči s oddělenými testovacími daty bylo ověřeno načtení volby, náhled a animace obrazového výstupu. OBS, skutečný stream, video kodeky a Windows zůstávají pro tuto změnu neověřené.

## Experimentální vytvoření scény v OBS — 3. 11. 2026

Po výslovném požadavku u uložené scény se backend jednorázově připojí na číselnou místní smyčku pomocí obs-websocket 5 s ověřováním heslem. Nejdříve zkontroluje existenci zdroje `browser_source`, rozměr plátna a kolizi jmen, následně požádá o vytvoření nové scény a vložení nového zdroje prohlížeče s lokální adresou obrazového výstupu. Název scény a zdroje obsahuje náhodný identifikátor pokusu; uživateli se zobrazí. Zdroji se předává nastavení bez směrování audia a s úrovní ovládání stránky 0. Aplikace neposílá příkaz k přepnutí scény, spuštění streamu ani mazání či přepsání existující scény. Podoba požadavků vychází z [protokolu obs-websocket](https://github.com/obsproject/obs-websocket/blob/master/docs/generated/protocol.md) a nastavení zdroje z [implementace OBS Browser](https://github.com/obsproject/obs-browser/blob/master/obs-browser-plugin.cpp).

Server a port musí určit uživatel a spojení neověřuje totožnost druhého konce; jiný místní proces se může za OBS vydávat. Heslo se předá pouze pro tento požadavek a neukládá se aplikací do databáze. Při ztracené odpovědi se výsledek považuje za neznámý a nic se automaticky neopakuje ani nemaže. Scéna může zůstat bez zdroje; uživatel musí před dalším pokusem zkontrolovat uvedené názvy. Opakování stejného identifikátoru odmítne známou kolizi, ale nejde o transakci ani absolutní záruku při souběhu jiných klientů nebo změně kolekce OBS. Průběh nemá trvalý audit ani uložení stavu pokusu. Přístup je umožněn pouze místnímu klientovi; stávající vývojový backend není autentizovaná služba a nesmí být vystaven do sítě. Oddělená čtecí služba nemá zápisové operace.

Automatické testy a prohlížeč s oddělenou databází použily pouze simulovaný server: zkontrolovaly pořadí příkazů, nastavení zdroje, odmítnutí vzdáleného klienta a chyb, opakovaný identifikátor i ztracenou odpověď. Skutečné OBS, jeho profil, prohlížeč, Flatpak, velikost a vzhled výsledného obrazu, Windows ani vysílání se nezkoušely. Původní omezení spouštění testovacího OBS platí do prokázání izolace profilu a portálů. NEWSRS-024 a NEWSRS-025 zůstávají OPEN.
