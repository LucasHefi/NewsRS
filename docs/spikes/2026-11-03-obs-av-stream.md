# Společná zkouška obrazu, playlistu a OBS — 3. 11. 2026

Částečná evidence NEWSRS-005, 023–025 a 035. Sonda `tools/probes/obs_runtime_isolation.py --obs-av-stream` vytvoří pouze po úspěšné kontrole izolace nový dočasný profil OBS a syntetická data. Vyžaduje zdejší instalaci OBS Flatpaku a jeho runtime, sestavený obrazový výstup (`npm --prefix frontend run build:visual`) a vývojové prostředí NewsRS. Používá oddělenou síť, vlastní virtuální displej, softwarové vykreslování a dočasný domovský adresář; uživatelův profil OBS, portály, síť hostitele a fyzická zvuková ani grafická zařízení se nepřipojují. OBS program se spouští přímo z nainstalovaných souborů v ručně sestavené izolaci, nikoli běžným `flatpak run`.

V dočasné databázi vzniknou fiktivní záznamy a dvě umělé schválené čtyřsekundové stereo skladby: tón 440 Hz a následně 660 Hz. Nejde o běh jazykového nebo hudebního modelu. NewsRS sestaví playlist, obrázkovou scénu a spravovaný HLS most; prostřednictvím své funkce v OBS vytvoří obrazový zdroj a vypnutý zvukový zdroj. Test vlastními websocketovými příkazy zvolí tuto scénu jako programovou a později zapne její zvukovou položku. **Přepnutí programové scény a zapnutí položky v tomto pokusu neprovádí uživatelské ovládání NewsRS.**

Při neaktivním výstupu sonda nastaví pouze v dočasném OBS rozlišení plátna a výstupu 640 × 360, 15 snímků/s, softwarový x264 a fiktivní RTMP cíl na `127.0.0.1`. Funkce NewsRS vyžádá jednorázový náhled a spustí OBS výstup; test aktivuje zvukový zdroj, po přehrání obou tónů funkce NewsRS výstup zastaví a samostatný místní přijímač dokončí dočasný soubor. Přijímač ověřuje dekódovaný obraz a mono mix zvuku; test kontroluje přítomnost tónů v daném pořadí, nikoli samostatnou věrnost stereo kanálů nebo přesnou latenci. Kontrolní barevný zdroj byl před vysíláním vypnut, takže červený obraz pocházel z obrazové scény NewsRS.

Ve dvou opakováních přijímač dekódoval **166 a 165 obrazových snímků**, kontrolní snímek měl v obou bězích **2 304 z 2 304 červených pixelů** a zhruba **10,97 a 10,90 sekund zvuku** obsahovalo očekávané tóny ve správném pořadí. OBS potvrdilo spuštění a zastavení, příjemce skončil kódem 0, spravovaný audio most se zastavil a jeho port se uzavřel. OBS skončilo kódem 0. Přesná měření, kontrolní součty a výsledky izolace jsou v [evidenci obou běhů](evidence/2026-11-03-obs-av-stream.json). Dočasný zachycený přenos se po zkoušce odstraní.

Při prvním pokusu byla scéna vytvořena pro plátno 640 × 480 a až poté se testovací plátno změnilo na 640 × 360; v zachyceném snímku bylo červených 1 728 z 2 304 pixelů. Po nastavení cílového plátna **před** vytvořením scény prošly oba následné běhy s plným obrazem. Toto pozorování upozorňuje, že změna plátna po vytvoření zdroje může vyžadovat úpravu scény v OBS; automatická aktualizace jejích rozměrů není hotová.

Výsledek neprokazuje funkční generování písně z RSS, běžné spuštění aplikace a OBS, skutečné účty YouTube/Twitch/Kick, dlouhodobý přenos, GPU, Windows ani bezvýpadkový provoz. U HLS může OBS zvuk přednačíst a přehrát i po pozdějším odvolání schválení. V tomto původním pokusu se scéna a zvukový zdroj aktivovaly přímým testovacím příkazem; později bylo doplněno [ovládání z NewsRS](2026-11-03-obs-scene-control.md) a zkouška opakována. Uvedené úkoly zůstávají OPEN.

## 4. 11. 2026 — rozměry zdroje při ovládání scény

Náhled před ovládáním vytvořené scény nově porovná rozměry jejího obrazového zdroje s aktuálním základním plátnem OBS. Při rozdílu upozorní na nutnost zkontrolovat a případně upravit obraz v OBS; když hodnoty nelze zjistit, uvede je jako neznámé. Porovnání nemění zdroj ani scénu. Pokud se zjištěné rozměry mezi náhledem a potvrzením změní, příkaz se neodešle a je nutný nový náhled. Stejné rozměry samy nepotvrzují umístění, zapnutí zdroje ani správný obsah, proto je nutná kontrola v OBS. Automatické přizpůsobení rozměrů zůstává otevřené.

Se syntetickým OBS prošel rozdíl 640 × 480 proti plátnu 640 × 360, změna plátna před potvrzením i upozornění v prohlížeči nad zdrojovou aplikací a rozbaleným DEB. Ve skutečném izolovaném OBS kontrola potvrdila shodu 640 × 360 a poté lokální zkušební přenos syntetického obrazu a zvuku zachytil 167 obrazových snímků; rozdílné rozměry se skutečným OBS v tomto běhu zkoušeny nebyly. Flatpak `.92` prošel spuštěním a ověřením zabaleného kódu a rozhraní, nikoli touto prohlížečovou funkcí. Prošlo 22 cílených backendových testů a sestavení rozhraní. Nejde o běžný profil OBS, veřejné vysílání, GPU, systémovou instalaci ani Windows. [Evidence](evidence/2026-11-04-obs-canvas-dimensions.json); NEWSRS-024 a 025 zůstávají otevřené.

### Doplnění: skutečný rozdíl v OBS a rozhraní Flatpaku

V dalším izolovaném běhu vznikla scéna při plátně 640 × 480, poté se plátno změnilo na 640 × 360. Skutečné OBS v náhledu NewsRS vrátilo rozdíl původního zdroje a nového plátna. Druhá scéna vytvořená už pro nové plátno prošla kontrolou shody a následným místním syntetickým obrazovým a zvukovým přenosem: přijímač dekódoval 166 obrazových snímků a oba tóny ve správném pořadí. Test používal zdrojový backend NewsRS a izolované OBS; nezasahoval do uživatelského profilu.

Zvlášť se v prohlížeči nad dočasně spuštěným Flatpakem `.92` zobrazilo upozornění na stejný rozdíl proti syntetickému OBS. Kontrola scény ji sama nepřepnula. Ověřena byla shoda zabaleného backendu a rozhraní; Flatpak a skutečné OBS nebyly v této zkoušce propojeny současně. Použila se sdílená místní síť. Automatická oprava rozměrů, běžná instalace, veřejné vysílání, GPU a Windows zůstávají neověřené. [Evidence](evidence/2026-11-04-obs-canvas-real-flatpak.json).

## 4. 11. 2026 — výslovné přizpůsobení rozměrů obrazového zdroje

V ovládání vytvořené scény je nová volba přizpůsobit rozměry rozpoznaného místního obrazového zdroje aktuálnímu základnímu plátnu OBS. Před změnou se zobrazí náhled a vyžaduje potvrzení; před odesláním se znovu ověří scéna, zdroj, jeho nastavení a plátno. Příkaz mění pouze šířku a výšku nastavení zdroje a výsledek se čte zpět. Pokud se odpověď ztratí, stav je označen za nejistý a příkaz se neopakuje automaticky. Jiný místní klient může mezi kontrolou a příkazem změnit stav OBS; nejde o atomickou transakci všech klientů.

Zdroj může být sdílen jinými scénami, a změna se proto projeví i v nich; může se projevit v právě probíhajícím vysílání. Volba neupravuje umístění, měřítko ani ořez položky scény a není důkazem správného vzhledu. Rozhraní na to upozorňuje a žádá kontrolu přímo v OBS.

Ve skutečném izolovaném OBS se po změně plátna z 640 × 480 na 640 × 360 podařilo výslovně upravit zdroj a čtením z OBS potvrdit nové rozměry. Samostatná druhá scéna se poté použila pro syntetický místní obrazový a zvukový přenos; samotná opravená scéna se v něm nezobrazovala. Ve zdrojové verzi, rozbaleném DEB a dočasném Flatpaku `.93` ověřil prohlížeč náhled, upozornění a potvrzení změny proti syntetickému OBS; žádná scéna se nepřepnula. Prošlo 29 cílených backendových testů a sestavení rozhraní. Skutečné OBS a balené verze neproběhly ve stejném testu, běžný profil, systémová instalace, fyzický GPU, veřejný stream a Windows zůstávají neověřené. [Evidence](evidence/2026-11-04-obs-resize-source.json). NEWSRS-024 a 025 zůstávají otevřené.

### Doplnění: společná zkouška Flatpaku a skutečného OBS

V následném společném běhu testovací Flatpak `.93` přes ověřovací místní předávací spojení ovládal skutečné OBS ve vlastním izolovaném profilu. Zabalený backend vytvořil syntetickou scénu, zjistil rozdíl 640 × 480 proti plátnu 640 × 360, provedl potvrzenou úpravu a z OBS načetl rozměry 640 × 360. Poté se testovací plátno změnilo a prohlížeč nad spuštěným Flatpakem zobrazil rozdíl 640 × 360 proti 640 × 480, výslovně potvrdil úpravu a při novém náhledu načetl shodné rozměry 640 × 480. Aplikace i OBS se ukončily a místní port aplikace se uzavřel.

OBS běželo v ručně sestavené izolaci a spojení používalo testovací předávač, nikoli ověření běžného uživatelského spuštění či produkčního propojení. Použita byla pouze syntetická scéna; zkouška nezahrnovala veřejné vysílání, fyzické audio, GPU ani Windows. Sdílené zdroje a neupravované umístění či ořez zůstávají omezením. [Evidence](evidence/2026-11-04-obs-resize-flatpak-real.json); úkoly NEWSRS-005, 024 a 025 zůstávají otevřené.

## 5. 11. 2026 — umístění opraveného obrazového zdroje

Opakování místního přenosu přes tutéž scénu, jejíž zdroj byl po změně plátna upraven, odhalilo mezeru předchozí kontroly: přestože nastavení zdroje již uvádělo 640 × 360, položka scény si zachovala umístění X = 80 a měřítko 0,75. V prvním zachyceném snímku bylo správně červených jen 1 296 z 2 304 vzorkovaných bodů. Rozměry zdroje tedy samy nedokazují vyplnění plátna.

Ovládání nabízí samostatnou potvrzovanou akci **Umístit obrazový zdroj přes celé plátno**. Vyžaduje shodu rozměrů zdroje s plátnem, rozpoznaný místní zdroj a nový náhled. Upravuje jen položku zvolené scény, včetně jejího umístění, natočení, ořezu a přizpůsobení; rozhraní upozorňuje, že předchozí nastavení přepíše a změna může být vidět ve vysílání. Nastavení zdroje a aktuální stav položky se před příkazem znovu kontrolují a po něm čtou; při souběžné změně je nutný nový náhled, při neznámém výsledku se příkaz sám neopakuje. Ostatní zdroje a scény může obsluha upravovat nezávisle; úplný vzhled je třeba zkontrolovat v OBS.

Ve skutečném izolovaném OBS se následně použila přímo upravená scéna pro místní syntetický přenos: přijímač dekódoval 166 snímků, kontrolní snímek měl 2 304 z 2 304 červených bodů a oba testovací tóny ve správném pořadí. Při jednom běhu se při dokončování změny rozměrů náhled bezpečně odmítl jako zastaralý; sonda proto načetla nový náhled až po výsledku, který žádný příkaz neodeslal. Prohlížečové ověření zdrojové aplikace, rozbaleného DEB a dočasného Flatpaku použilo samostatné syntetické OBS; se skutečným OBS současně běžela zdrojová verze backendu. Úspěšných bylo 46 cílených testů. Nejde o běžný profil OBS, produkční přenos, fyzický zvuk či GPU ani Windows. [Strojová evidence](evidence/2026-11-05-obs-fit-scene.json). NEWSRS-005, 024 a 025 zůstávají otevřené.

### Doplnění: Flatpak a skutečné OBS při úpravě položky

Následná společná zkouška použila dočasný Flatpak `.106`, skutečné OBS 33.0.1 / obs-websocket 5.7.6 s vlastním izolovaným profilem a výhradně testovací místní předávací spojení. Skutečný prohlížeč v zabaleném rozhraní nejprve potvrdil změnu rozměrů, poté samostatně potvrdil umístění obrazové položky přes plátno. OBS změnu potvrdilo a nové ověření vrátilo, že požadovaný stav již platí. Aplikace i OBS se řádně ukončily a pomocné spojení bylo odstraněno. [Strojová evidence](evidence/2026-11-05-obs-fit-flatpak-real.json).

Tato společná zkouška nekontrolovala vykreslený obraz ani zvuk: položka používala fiktivní místní adresu. Kontrola zachyceného obrazu a zvuku proběhla ve výše uvedeném odděleném testu se zdrojovým backendem. Nejde o běžný uživatelský profil, produkční propojení, veřejný stream, fyzické GPU nebo Windows; NEWSRS-005, 024 a 025 zůstávají otevřené.

## 5. 11. 2026 — pomalá kontrola místního zvukového mostu

Kontrola stavu mostu v rozhraní má nyní čtyřsekundový limit a nespouští souběžné požadavky. Při nedostupnosti či vypršení limitu zneplatní předchozí stav a automaticky předaný port; po obnovení spojení je načte znovu. Pozdní odpověď z již zrušeného požadavku nesmí obnovit zastaralý stav. Informaci o dostupnosti funkce se rozhraní po chybě pokouší zjišťovat znovu každých 30 sekund.

Sestavení rozhraní a prohlížečová zkouška `tools/probes/live_skip_browser.cjs` prošly proti simulovanému stavu mostu. Zkouška zdržela odpověď o 6,5 sekundy, ověřila odstranění portu a ovládání, následnou obnovu a po počáteční chybě i opakované zjištění dostupnosti; pro poslední kontrolu zkrátila testovací interval na sekundu. Nejde o zkoušku skutečného OBS, přenosu audia, Windows ani nových instalačních balíků.

### Dodatečné ověření současného Flatpaku

Místní Flatpak sestavený z revize `1251a24` (SHA-256 `52f79506b3382e537fadbaa38b441c00a5bc055551848b78006513b834bef0ec`) prošel v dočasné instalaci společnou zkouškou s izolovaným OBS 33.0.1 a testovacím místním předávacím spojením. Zabalený backend a prohlížeč ověřily potvrzené přizpůsobení rozměrů a umístění syntetické scény, včetně následného načtení stavu z OBS. V témže prohlížeči simulovaná odpověď mostu zpožděná o 6,5 sekundy vedla k odstranění zastaralého portu a po obnovení k jeho opětovnému načtení. OBS a posluchač aplikace skončily; negativní kontrola izolace prošla. [Strojová evidence](evidence/2026-11-05-obs-bridge-status-flatpak.json).

Skutečné OBS se použilo pro ovládání scény; zpoždění zvukového mostu bylo simulováno pouze v prohlížeči. Zkouška neměřila přenos zvuku, GPU, běžný uživatelský profil, veřejné vysílání, Windows ani systémovou instalaci. Prototyp je dočasný, nikoli vydaný instalační balík.

### Neznámý výsledek příkazu mostu

Ovládání spuštění a ukončení mostu čeká nejvýše 45 sekund, přeskočení skladby a přepnutí VST3 účinku osm sekund; kontrola playlistu má desetisekundový limit. Při neznámém výsledku se příkaz automaticky neopakuje. Rozhraní upozorní na nejistotu a u spuštění či ukončení zneplatní starý stav a znovu jej ověřuje. Limit v prohlížeči sám nezastaví operaci backendu a neříká, zda se příkaz provedl.

Prošly sestavení a dvě místní prohlížečové zkoušky se simulovaným mostem: desetisekundová odpověď u přeskočení i přepnutí efektu nevyvolala opakovaný zápis a ovládání nezůstalo trvale obsazené. Simulované zastavení změnilo stav serveru, ale zpozdilo odpověď; rozhraní po časovém limitu oznámilo neznámý výsledek a poté načetlo zastavený stav. Kvůli délce testu se čtyřicetipětisekundový limit zastavení zkrátil na jednu sekundu pouze ve zkoušce. Skutečné OBS, audio, časový limit kontroly playlistu, instalátory a dlouhodobý provoz se tímto během netestovaly.
