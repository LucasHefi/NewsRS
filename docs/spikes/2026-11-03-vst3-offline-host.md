# Izolovaný VST3 host: experimentální offline zpracování

Pracovní základ pro NEWSRS-006 a NEWSRS-030 umožňuje na Linuxu výslovně spustit jeden určený VST3 efekt v odděleném procesu a převést přes něj **kopii** stereo PCM16 WAV o frekvenci 48 kHz. Třída efektu se vybírá úplným 128bitovým identifikátorem, nikoli pořadím v balíku. Původní soubor se nemění a existující výstup se nepřepíše. Výstup se zveřejní až po dokončení procesu; chybný vstup, selhání efektu či překročení časového limitu odstraní dočasný rozpracovaný soubor. Pokud po vytvoření výstupu selže potvrzení zápisu adresáře, příkaz ohlásí nejistý výsledek a uživatel musí cíl zkontrolovat.

Převod zpracuje maximálně 10 minut zvuku, omezuje délku běhu na pět minut, bloky na 512 stereo snímků a vyžaduje konečné hodnoty. Výstup je rovněž PCM16; při převodu se případné hodnoty mimo rozsah omezí a jejich počet se vypíše. Výstup má stejně snímků jako vstup. Od novější verze se vyrovnává latence nahlášená efektem; **dozvuk za koncem původního souboru se nepřidává**. Časová shoda závisí na správném údaji efektu a samotná délka ji neprokazuje. Nepodporované typy WAV a VST3 s jiným počtem nebo uspořádáním hlavních sběrnic se odmítají.

## Izolace a hranice

Hostitel používá externí Steinberg VST3 SDK při sestavení. Plugin se při každém běhu spustí v novém prostoru Bubblewrap se soukromou sítí a `/home`, bez hostitelských zvukových, grafických a zobrazovacích zařízení či socketů portálů. Hostitel a vybraný balík VST3 jsou připojené jen pro čtení, systémové knihovny z `/usr` rovněž; pracovní `/tmp` je oddělené. Audiodata se předávají procesovými rourami, nepřipojuje se adresář skladeb. Před spuštěním se ověřuje skutečná nedostupnost testovacího lokálního portu a provedou se dvě negativní kontroly, které úmyslně poruší oddělení souboru a sítě; obě musí skončit před načtením efektu. Izolace omezuje dostupné prostředky, ale není zárukou bezpečnosti libovolného škodlivého nativního kódu ani plnou ochranou proti vyčerpání prostředků či chybám jádra. Používejte důvěryhodné pluginy a SDK.

V části Generování lze na hostitelském Linuxu po výslovném potvrzení načíst seznam zvukových tříd vybraného VST3 balíku a poté zvlášť potvrdit dočasný náhled jedné aktuálně schválené skladby z viditelné stránky knihovny. Efekt běží s výchozím nastavením. Náhled se zobrazí v přehrávači s možností uložit samostatné WAV; není přidán do knihovny ani playlistu a nemění originál nebo jeho schválení. Seznam tříd sám o sobě neověřuje jejich kompatibilitu.

Před spuštěním i po skončení zpracování se kontroluje schválení skladby a aktuálnost textu a zdrojové zprávy. Originální WAV se otevře a ověří podle uloženého otisku, zpracovává se jeho soukromá kopie a znovu se kontroluje totožnost původního souboru. Ověřování čte nejvýše evidovanou délku a jeden kontrolní bajt, takže soubor rostoucí během čtení odmítne; stejnou kontrolu používá i běžné přehrávání. Hostitel i celý balík efektu se při načtení i zpracování kopírují do soukromého dočasného prostoru; při změně jejich obsahu či názvů mezi oběma operacemi se náhled odmítne. Kopie připouští maximálně 4096 souborů a složek, 512 MiB dat a hloubku 32 složek; symbolické odkazy ani speciální soubory nepodporuje. Zpracovává se vždy nejvýše jeden náhled. Při chybě, odpojení nebo běžném dokončení se dočasné soubory odstraní.

Ověření probíhá těsně před odesláním výsledku, ale již doručená či uložená kopie se nedá při pozdějším odvolání schválení zpětně odebrat. Přehrávač vymaže svůj načtený náhled při změně výběru nebo po aktualizaci stavu schválení. Při násilném ukončení aplikace mohou dočasné soubory zůstat v systémovém dočasném adresáři; při zavření stránky může právě spuštěné zpracování pokračovat až do dokončení nebo časového limitu. Prohlížeč drží celý výsledek v paměti, maximálně asi 110 MiB.

Nejde o realtime efekt pro vysílání: náhled neřeší pořadí více efektů, nastavení parametrů, editor, presety, řízený bypass ani zotavení bez výpadku. Následné uložení předem upravené kopie do knihovny je popsáno níže. Podporována je jen jedna stereo vstupní a jedna stereo výstupní sběrnice. Skutečné zvukové zařízení, OBS, Windows, běžný NewsRS Flatpak a další pluginy nebyly touto cestou ověřeny. NEWSRS-006 a NEWSRS-030 zůstávají OPEN.

## Místní sestavení a spuštění

Je nutné mít vývojové prostředí NewsRS a důvěryhodný strom **VST3 SDK 3.8.0**, `/usr/bin/g++` a Bubblewrap. SDK ani efekt se nedodávají v repozitáři; před vlastním použitím a případnou distribucí posuďte jejich přesnou verzi a licence. Rozhodnutí o licenci aplikace NewsRS zůstává odloženo. Sestavení bere pouze zdroje SDK z výslovně zadaného adresáře a vytvoří nový soubor; existující cíl nenahradí.

```sh
.venv/bin/python tools/build_vst3_host.py \
  --sdk-dir /cesta/k/VST3_SDK --output /cesta/k/novemu-vst3-hostiteli
PYTHONPATH=backend .venv/bin/python -m newsrs.vst3_render \
  --allow-native-code --host /cesta/k/novemu-vst3-hostiteli \
  --plugin /cesta/k/efektu.vst3 --class-id 32_HEXADECIMALNICH_ZNAKU \
  --input /cesta/k/puvodni-skladbe.wav --output /cesta/k/nove-skladbe.wav
```

Příklad identifikátoru pro testovaný LSP Compressor Stereo je `647370206B31732020202020756E7363`; neplatí obecně pro jiné efekty. Příkaz předá vybranému efektu obsah skladby; je proto potřeba výslovná volba `--allow-native-code`. Vypíše počet snímků, ořezaných hodnot a SHA-256 samotných vstupních a výstupních PCM dat. Uživatel musí výsledek poslechnout a rozhodnout, zda je použitelný.

## Důkazy ze 3. 11. 2026

Na Ubuntu 26.04.1 byl hostitel sestaven vůči VST3 SDK 3.8.0 a otestován s LSP Compressor Stereo VST3 1.2.27-1, třídou výše. Negativní kontroly izolace a odmítnutí jiné třídy prošly. Tři sekundy syntetického stereofonního zvuku se zpracovaly do nového WAV; v obou kanálech zůstal dominantní původní tón, výstup se lišil od vstupu a zdroj zůstal nezměněný. Při simulovaném zabití vlastního hostitele a při úmyslném zaseknutí testovacího programu zůstal řídicí proces funkční; `pidfd` potvrdilo ukončení pozorovaných vlastních potomků. Chybná třída nezanechala výstup ani rozpracovaný soubor. Jde o jeden plugin a syntetickou simulaci, nikoli záruku zvládnutí všech pádů a typů zablokování.

Následně se opakovaně zpracoval stejný dříve vygenerovaný 45sekundový český vzorek YuE2 při výchozím nastavení efektu. Vytvořené kopie měly shodný SHA-256; duplicitní kopie byly po ověření odstraněny. Zůstal lokální soubor `data/spikes/2026-11-03-vst3-render/song.wav` (SHA-256 `885b1daeac15cadeffcada41a97dc48771b0ea997d5a247c2acb3edd394caa76`), 2 159 936 snímků a žádné hodnoty vyžadující ořez. Původní soubor má nadále SHA-256 `4a49727234f18256cea75e3a898d06be700f46ac52b151877f84eae8a6dcc54c`. Zpracovaný vzorek zatím nebyl poslechově hodnocen; shoda délek neprokazuje stejnou hlasitost, časování, kvalitu ani práva k vysílání.

Kontrolní součty tehdejší verze kódu (commit `eb60072`), výsledky a údaje vzorku: [strojová evidence](evidence/2026-11-03-vst3-offline-host.json). Opakovatelná syntetická sonda `tools/probes/vst3_offline_smoke.py` vyžaduje explicitní `--run-synthetic-vst3`, sestavený hostitel a konkrétní lokální testovací efekt s kontrolními součty. Jednotkové testy převodu ověřují neúspěšný efekt, změnu zdroje, kolizi cíle, odmítnutý formát a ořez.


## Načtení seznamu tříd v aplikaci

Na podporovaném hostitelském Linuxu obrazovka Generování nabízí experimentální načtení tříd. Je třeba zadat úplné cesty k předem sestavenému hostiteli a důvěryhodnému balíku a potvrdit spuštění jeho nativního kódu. Hostitel sestavený před doplněním seznamu tříd je nutné nejprve znovu sestavit z aktuálního zdroje do nového souboru. Hostitel v odděleném procesu pouze vypíše deklarované zvukové třídy; uživatel si může vybrat název a zkopírovat identifikátor pro výše uvedený příkaz. Seznam neověřuje, že daná třída podporuje stereo nebo následné zpracování. Při změně cesty se předchozí výsledek i potvrzení zruší. Žádné cesty ani výběr se trvale neukládají.

Prohlížeč na dočasné databázi načetl skutečný LSP balík se 194 třídami a vybral právě Compressor Stereo. Oddělené testy odmítly chybný formát, duplicitní ID, příliš mnoho tříd, příliš dlouhý či neplatný text, nadbytečná data a zaseknutý proces. Výsledky, otisky a ověření lokálních balíků jsou v [evidenci](evidence/2026-11-03-vst3-scan.json). Rozbalený DEB prototyp seznam skutečně načetl; dočasně instalovaný Flatpak správně oznámil nedostupnost. Běžné systémové instalace se neprováděly. VST3 sken je ve Flatpaku a na Windows zatím nedostupný; samotný hostitel není do balíčků přiložen a musí se sestavit zvlášť. Zobrazení seznamu není použití efektu na skladbu ani důkaz jeho kompatibility.

## Náhled schválené skladby

Pro navazující ověření se v oddělené testovací databázi vytvořila třísekundová syntetická schválená skladba s platným zdrojem a textem. Tentýž LSP Compressor Stereo skutečně změnil její kopii přes celé API; originál, schválení a prázdný playlist zůstaly beze změny. Změna balíku po načtení tříd zpracování zastavila a dočasné soubory se odstranily. V prohlížeči se objevil přehrávač a po zamítnutí testovací skladby náhled zmizel. Další testy ověřují odvolání schválení a změnu souboru během zpracování, změnu zdroje, selhání, souběh a odpojení při předávání výsledku. To zatím nedokazuje kvalitu skutečných skladeb ani kompatibilitu dalších efektů. Podrobnosti jsou v [evidenci náhledu](evidence/2026-11-03-vst3-preview.json).

Následný test rostoucího souboru ověřil také omezené čtení ve společné kontrole původní skladby. Kompletní backendová sada prošla se 676 úspěšnými a 8 přeskočenými testy. Aktualizované neinstalované prototypy DEB .25 a Flatpak .23 obsahují stejný ověřený kód; ověření jejich spuštění a omezení jsou v [evidenci kontroly souboru](evidence/2026-11-03-track-integrity.json).


## Vyrovnání latence při místním náhledu — 3. 11. 2026

Nová verze hostitele při spuštění zjistí počet snímků zpoždění, které efekt nahlásí pomocí [`IAudioProcessor::getLatencySamples`](https://steinbergmedia.github.io/vst3_doc/vstinterfaces/classSteinberg_1_1Vst_1_1IAudioProcessor.html). Povoluje nejvýše 480 000 snímků (10 sekund při 48 kHz). Offline zpracování odstraní odpovídající úvod a po přečtení skladby dodá stejný počet nulových vstupních snímků; výstup zachová původní délku a konec skladby se kvůli kompenzaci neztratí. Výsledek uvádí zjištěnou hodnotu, rozhraní ji ukáže u náhledu. Počet oříznutých vzorků se týká zveřejněného zvuku.

Kompenzace předpokládá, že efekt latenci správně nahlásí. Hostitel při zpracování odmítne zjištěnou změnu hodnoty; nepodporuje automatizaci změn latence ani dozvuk za délkou skladby. Zpoždění způsobené samotným obsahem efektu, například ozvěna, není totéž jako nahlášená latence a zůstává součástí zvuku. Předchozí hostitel používá jiný protokol a při náhledu se odmítne; je nutné jej [znovu sestavit](../../tools/build_vst3_host.py). Přehled tříd nemění formát.

Pět automatických případů prověřilo umělé zpoždění 1, 511, 512, 513 a 2 048 snímků, včetně vstupu kratšího než zpoždění a zachování posledních snímků. Samostatná zkouška použila syntetického hostitele v reálné izolaci s 513 snímky, ověřila shodný výstup a odmítnutí starého protokolu i nadměrné hodnoty. To není skutečný VST3 plugin. Skutečný LSP Compressor Stereo VST3 1.2.27-1 byl znovu spuštěn ve výchozím nastavení, nahlásil nulovou latenci a změnil umělý vstup; náhled fungoval i přes backend rozbaleného DEB prototypu. Původní skladba, schválení a playlist zůstaly beze změny. Zobrazovaný údaj byl ověřen v prohlížeči.

Výsledek nedokazuje správné hlášení a chování jiných efektů, změny parametrů, VST3 v reálném čase ani spojení s OBS. Flatpak a Windows zůstávají pro VST3 nedostupné. NEWSRS-006 a NEWSRS-030 zůstávají otevřené. [Evidence](evidence/2026-11-03-vst3-latency.json).

Nové neinstalované balíky jsou `data/build/newsrs-prototype_20261103.31_amd64.deb` (SHA-256 `0c8868de3d9f7b3fc53ddeab83ef9ef4219e8491610ed003517a5d1bc6fc4512`) a `data/build/newsrs-prototype_20261103.29_x86_64.flatpak` (SHA-256 `e697ce806068659b30ea9429ec63e1f6f3a701f76d2deba9799fb2dff3591ce9`). Balíčky neobsahují samostatný VST3 hostitel ani plugin. Testy spuštění používaly dočasná data a simulované dialogy; skutečný prohlížeč byl ověřen samostatně nad vývojovým backendem. Úplná sada backendu prošla: 706 úspěšných, 8 přeskočených.


## Vlastní VST3 efekt se známou latencí — 3. 11. 2026

Předchozí nenulové zpoždění ověřoval syntetický hostitel, nikoli samotné rozhraní VST3 pluginu. Nová [testovací implementace efektu](../../backend/tests/fixtures/vst3_delay_fixture.cpp) se sestaví z vlastního zdroje proti místnímu SDK a běží jako skutečná VST3 komponenta v dosavadní izolaci. Nejde o komerční ani o běžně používaný plugin. Její první třída nahlásí 513 snímků a o stejnou hodnotu posune oba kanály. Z 2 051 syntetických vstupních snímků vznikl po vyrovnání stejně dlouhý výstup, který po jednotlivých vzorcích odpovídal vstupu; prošel i náhled přes API s jeho údajem o latenci. Původní skladba, schválení a playlist se nezměnily.

Druhá testovací třída změní nahlášenou latenci během zpracování a třetí nahlásí hodnotu nad limit. Hostitel obě odmítl; u přerušeného převodu nevznikl hotový ani rozpracovaný soubor. Pro srovnání bylo z místního balíku LSP prověřeno 51 stereofonních tříd: 44 dostupných v tomto hostiteli ve výchozím stavu nahlásilo nulovou latenci a sedm se nenačetlo. To není test různých nastavení ani záruka kompatibility těchto efektů.

Opakované načítání testovací komponenty současně odhalilo časový souběh při kontrole konce výstupu procesu: bezprostřední čtení mohlo skončit dříve, než se zavřely všechny zápisové konce. Oprava čeká omezenou dobu na konec výstupu, cizí data stále odmítá a neuzavřený proces považuje za chybu. Testy pokryly opožděné uzavření, nadbytečná data i časový limit; po opravě prošlo osm opakovaných načtení na zdrojovém i rozbaleném DEB backendu.

Výsledek je vývojová zkouška vlastního testovacího efektu a syntetického zvuku, nikoli ověření nenulové latence komerčního efektu, VST3 v reálném čase, OBS, fyzického zařízení nebo Windows. [Postup sondy](../../tools/probes/vst3_latency_fixture_smoke.py), [evidence](evidence/2026-11-03-vst3-plugin-latency.json). Úkoly NEWSRS-006 a NEWSRS-030 zůstávají otevřené.

Pro opakování po sestavení aktuálního hostitele lze zadat místní důvěryhodné SDK a jeho ověřený spustitelný soubor; parametr s kontrolním součtem je SHA-256 hostitele. Sonda sestaví pouze vlastní testovací plugin do dočasného adresáře a vyžaduje výslovné spuštění:

```sh
PYTHONPATH=backend .venv/bin/python tools/probes/vst3_latency_fixture_smoke.py \
  --sdk-dir /cesta/k/VST3_SDK --host /cesta/k/hostiteli \
  --host-sha256 SHA256_HOSTITELE --run-synthetic-vst3
```

Oprava je v místních neinstalovaných prototypech `data/build/newsrs-prototype_20261103.32_amd64.deb` (SHA-256 `062cb54cd25269a68eae41b9b957c93c927bba58825b701062ea787b6630d1dd`) a `data/build/newsrs-prototype_20261103.30_x86_64.flatpak` (SHA-256 `1046bf15e080cbe8fadb74e7985e93178931876168e4cf0ce36b776dbe0f92f2`). Kontrola obou balíků použila dočasná data a simulované dialogy. Úplná sada backendu prošla: 710 úspěšných, 8 přeskočených.

## Upravená kopie v knihovně — 3. 11. 2026

Po poslechu náhledu lze na hostitelském Linuxu výslovně spustit nové zpracování a uložit výsledek do knihovny. Zpracování používá stejný vstup, třídu a ověřený otisk hostitele a balíku jako předchozí výběr, ale jde o nový běh: některé efekty mohou vytvořit jiný zvuk než při náhledu. Výsledek je nová položka ve stavu návrhu; původní WAV a jeho rozhodnutí se nemění. V knihovně se zobrazí identifikátor originálu a jeho schválení, třída efektu, společný otisk hostitele a balíku, nahlášená kompenzovaná latence a počet oříznutých vzorků. Návrh je nutné znovu poslechnout a samostatně schválit. Pokud je zapnuté automatické přidávání schválených skladeb, běžné schválení může kopii přidat do playlistu.

Kopie je pro playlist aktuální pouze při platném schválení stejné verze originálu, textu a zprávy. Když se původní rozhodnutí změní, playlist další požadavky na její zvuk odmítne; ani pozdější opětovné schválení originálu neobnoví původní verzi rozhodnutí. Kopii je v takovém případě nutné znovu vytvořit a schválit. Přímý poslech souboru v knihovně zůstává k dispozici pro kontrolu, ale již doručený nebo v OBS přednačtený zvuk nelze zpětně odvolat. Řetězení dalšího efektu na již upravenou kopii zatím není podporováno.

Uložení má identifikátor pokusu, jehož opakování se stejnými vstupy vrátí již uloženou kopii místo vytvoření další. Po přerušení spojení lze zkontrolovat stav posledního pokusu; pokud není výsledek nalezen, zpracování může ještě běžet. Záloha a obnova zachovávají obě skladby i vazbu; vadnou evidenci původu záloha odmítne. Starší podporované zálohy se při obnově rozšíří bez vytváření smyšlených vazeb. Chování při přerušení ukládání se od tohoto dřívějšího prototypu změnilo; viz následující oddíl.

Na umělé třísekundové skladbě skutečný LSP Compressor Stereo VST3 vytvořil novou kopii, která prošla samostatným schválením a přehráním přes playlist; po zamítnutí původní skladby playlist další přístup odmítl ([evidence](evidence/2026-11-03-vst3-library-render.json)). Samostatný průchod prohlížečem načetl skutečný efekt, vytvořil náhled, uložil kopii, zobrazil její původ a schválil ji ([evidence](evidence/2026-11-03-vst3-library-browser.json)). Nejde o poslechové hodnocení ani o ověření reálného vysílání. Další omezení efektů, licence použitých komponent, běžný Flatpak a Windows zůstávají otevřené.

Místní zkušební DEB `.47` a Flatpak `.45` prošly základním spuštěním a kontrolou shody upravených částí ([DEB](evidence/2026-11-03-vst3-library-deb.json), [Flatpak](evidence/2026-11-03-vst3-library-flatpak.json)). Stejný umělý průchod se skutečným efektem fungoval i s backendem rozbaleného DEB ([evidence](evidence/2026-11-03-vst3-library-deb-effect.json)). Při přechodu databáze z předchozí verze oba balíčky v oddělené zkoušce nejprve vytvořily zálohu a zachovaly testovací zdroj ([evidence](evidence/2026-11-03-vst3-library-upgrade.json)). Vlastní VST3 zpracování uvnitř Flatpaku zůstává nedostupné; kontrola Flatpaku ověřovala migraci a rozhraní, nikoli běh efektu. Úplná backendová sada skončila 786 úspěšnými a 8 přeskočenými testy; poté byla doplněna samostatná kontrola kolize identifikátoru.

## Ruční obnova přerušeného uložení — 3. 11. 2026

Po dokončení efektu a před zápisem upraveného WAV aplikace uloží záznam pokusu s identifikátorem, původním schválením a otiskem očekávaného zvuku. V Generování lze rozpracovaná uložení zobrazit. Obnovu nebo odstranění zbytku musí uživatel výslovně potvrdit. Obnova před zařazením kontroluje úplnost a otisk zvuku, aktuální schválení i původní soubor; přidaná skladba zůstává návrhem a označí se jako obnovená. Pokud záznam databáze již vznikl, dokončí se pouze úklid a existující skladba se nemaže. Chybějící, změněné, neúplné či nejednoznačné soubory se samy nepřidají; nebezpečné nebo nesouvisející soubory aplikace automaticky neodstraňuje. Tento postup se vztahuje na nově evidované pokusy; staré neidentifikované zbytky z předchozích verzí automaticky nenachází.

Záloha uchovává záznam nedokončeného pokusu, ale nezahrnuje dosud nezařazený zvuk. Po obnově tak může být soubor označen jako chybějící a záznam lze ručně odstranit. Již zaregistrovaný zvuk záloha běžně zahrnuje. Otisk pomáhá zjistit změnu souboru, sám o sobě však nedokazuje původ ani kvalitu zvuku. Nový návrh je nutné poslechnout a samostatně schválit. Přerušení při samotném výpočtu efektu před vznikem záznamu tento postup nezotavuje.

V izolované zkoušce skutečný LSP Compressor Stereo zpracoval syntetický zvuk; po násilném ukončení testovacího procesu při ukládání se výsledek obnovil jako návrh, prošel samostatným schválením a přehráním a po změně rozhodnutí o původní skladbě se další přístup přes playlist odmítl ([evidence](evidence/2026-11-03-vst3-recovery-effect.json)). Další zkoušky používají simulovaný efekt a pokrývají přerušení před zápisem, během zápisu a po databázovém zápisu, změněný soubor, neplatné původní schválení a obnovu zálohy. Průchod prohlížečem ověřil obnovení návrhu a potvrzené odstranění neúplného výsledku ([evidence](evidence/2026-11-03-vst3-recovery-browser.json)). Nejde o důkaz chování při každém výpadku napájení nebo u každého souborového systému; Flatpak a Windows zůstávají pro vlastní VST3 zpracování neověřené.

Stejná zkouška se skutečným efektem prošla i s backendem rozbaleného DEB ([evidence](evidence/2026-11-03-vst3-recovery-deb-effect.json)). Nové neinstalované prototypy jsou `data/build/newsrs-prototype_0.0.0~prototype20261103.48_amd64.deb` (SHA-256 `8ece4b998efdfde599b9ca25673531635baaa93a883a869308e3b8bdd443e4b3`) a `data/build/newsrs-prototype_20261103.46_x86_64.flatpak` (SHA-256 `c03e7120f484a145a0b95eb468b55e417fd293e6f59cf742750df1d83563e187`). Oba byly spuštěny s dočasnými daty a simulovanými dialogy; kontrola zahrnula shodu nových zdrojů a rozhraní ([DEB](evidence/2026-11-03-vst3-recovery-deb.json), [Flatpak](evidence/2026-11-03-vst3-recovery-flatpak.json)). Přechod databáze z verze 0031 na 0032 u obou balíků zachoval testovací zdroj a nabídl zálohu staré verze ([evidence](evidence/2026-11-03-vst3-recovery-upgrade.json)). Ověření Flatpaku nepotvrzuje funkční VST3 efekt v něm.

Úplná backendová sada skončila 797 úspěšnými a 8 přeskočenými testy; sestavení frontendu prošlo.
