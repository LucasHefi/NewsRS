# Zkouška OBS a VST2 na Windows

## 5. 11. 2026 — zvuk playlistu přes VST2 filtr

[Běh 41973535364](https://github.com/LucasHefi/NewsRS/actions/runs/41973535364) na jednorázovém Windows Serveru 2025 přehrál syntetickou schválenou skladbu z playlistu nainstalovaného NewsRS v samostatném OBS 33.0.1. Během místního záznamu aplikace přes své API zapnula a následně vypnula VST2 efekt DISTRHO MaBitcrush. V pravém kanálu tří jednosekundových úseků byla složka 660 Hz před efektem / při efektu / po vypnutí přibližně `0,091415 / 0,000002 / 0,091533`; složka 440 Hz `0,0000016 / 0,094381 / 0,00000003`. Výsledek odpovídá zpracování tímto konkrétním efektem. Záznam měl 12,096 s a stream byl vypnutý. Prohlížeč v témže běhu zvlášť ověřil ovládání filtru na jiném testovacím zdroji. Prošlo 20 souvisejících linuxových testů.

Při [předchozím běhu 41972714036](https://github.com/LucasHefi/NewsRS/actions/runs/41972714036) přímý HTTP zdroj po dohrání šestisekundové položky v OBS přešel do opakovaného připojování a následující měřené úseky byly tiché; opakované přehrávání tímto způsobem tedy nebylo prokázáno. Závěrečný test použil dvacetisekundovou položku, aby všechny měřené úseky spadaly do jednoho přehrání. Běhy 41972382326 a 41973120862 se k výsledné zvukové části nedostaly kvůli neplatně zadanému portu v testovacím prohlížeči; po úpravě sondy závěrečný běh prošel.

OBS zdroj směřoval přímo na zvuk jedné položky, nikoli na průběžný playlistový most. Test nepoužil skutečné vysílání, fyzický zvuk, uživatelský OBS profil, Windows 11, generovanou skladbu ani VST3 a neměří dlouhodobou stabilitu. NEWSRS-006 a 039 zůstávají OPEN.

### Příprava průběžného mostu pro Windows

Spuštění průběžného zvukového mostu je nadále omezeno na Linux. Rozhraní nově podle odpovědi backendu označuje nedostupný most a nezpřístupní jeho spuštění; při neznámé dostupnosti zůstává spuštění rovněž vypnuté. Pro budoucí Windows implementaci přibylo omezené čtení výstupu procesu, které nevyužívá linuxové čekání na rouru.

[Test 41974900627](https://github.com/LucasHefi/NewsRS/actions/runs/41974900627) na Windows Serveru 2025 ověřil syntetický průchod přes FFmpeg 7.1 a načtení 13 160 B platných paketů MPEG-TS tímto čtením; nainstalovaná aplikace současně správně hlásila most jako nedostupný. Předchozí [běh 41974476508](https://github.com/LucasHefi/NewsRS/actions/runs/41974476508) ověřil tentýž čtecí mechanismus, ale sonda ještě spouštěla FFmpeg před závěrečnou kontrolou přípravy testovacího prostředí. Po opravě pořadí prošlo 10 cílených kontrol; širší linuxová sada před opravou měla 76 úspěšných, dva přeskočené a tuto jednu selhanou kontrolu. Sestavení rozhraní prošlo.

Nejde o zprovoznění celého mostu ani přehrávání více skladeb na Windows. Zbývá přenést a ověřit dohled a životní cyklus procesů, bezpečné propojení komponent, přístup k playlistu a samotný přenos do OBS. Windows 11 a skutečné vysílání nebyly testovány. NEWSRS-023, 024 a 039 zůstávají OPEN.

### Přípravný Windows dohled nad procesy

Přibyla pomocná komponenta pro vlastní Windows skupinu procesů s ukončením po uzavření posledního úchytu. Podřízený proces musí před přiřazením spolupracovat a čekat; komponenta sama neizoluje nedůvěryhodný kód. Význam této systémové volby popisuje [Microsoft](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects).

[Test 41975567312](https://github.com/LucasHefi/NewsRS/actions/runs/41975567312) na jednorázovém Windows Serveru 2025 nejprve přiřadil čekající testovací proces, který po povolení spustil další proces. Po násilném ukončení vlastníka oba skončily; nezávislý kontrolní proces zůstal běžet. Ve stejném běhu prošlo sestavení a kontrola instalátoru. Prošlo také 16 cílených linuxových testů bezpečnostních a platformních pojistek.

Jde o jednu syntetickou zkoušku, zatím bez připojení této komponenty k audio mostu, FFmpegu nebo OBS. Neprokazuje všechny okolnosti pádu, chování při omezeních jiného hostitelského prostředí ani Windows 11. Windows průběžný most zůstává nedostupný; NEWSRS-023, 024 a 039 jsou OPEN.

## 5. 11. 2026 — zvuk z playlistu NewsRS do OBS

[Test 41961898036](https://github.com/LucasHefi/NewsRS/actions/runs/41961898036) na jednorázovém Windows Serveru 2025 připravil syntetický stereo WAV, schválil jej a přidal do playlistu nainstalovaného NewsRS. Sonda nastavila zdroj `ffmpeg_source` v samostatném přenosném OBS 33.0.1 na místní adresu audia konkrétní položky playlistu. V místním záznamu OBS délky 4,096 s našla očekávané frekvence 440 Hz vlevo a 660 Hz vpravo; měřené normalizované amplitudy byly přibližně 0,091 a 0,092. Stream byl před a po zkoušce vypnutý, záznam byl zastaven a testovací zdroj odebrán. Prošlo 12 souvisejících linuxových testů.

[První běh 41961135192](https://github.com/LucasHefi/NewsRS/actions/runs/41961135192) selhal v přípravě, protože obrazový test už vytvořil cílovou složku; příprava byla upravena, aby ověřila její oprávnění. [Druhý běh 41961540753](https://github.com/LucasHefi/NewsRS/actions/runs/41961540753) vytvořil místní záznam, ale okamžitá kontrola po povelu StopRecord zachytila ještě aktivní stav. Po doplnění čekání prošel výše uvedený běh.

Zdroj OBS nastavila testovací sonda přímo; nejde o automatickou synchronizaci playlistu, HLS most, živé vysílání, poslech, Windows 11, uživatelův profil OBS ani skladbu vytvořenou hudebním modelem. Zkouška neprokazuje dlouhodobý provoz nebo synchronizaci obrazu a zvuku. NEWSRS-023, 024 a 039 zůstávají OPEN.

## 5. 11. 2026 — syntetické video ve scéně OBS

[Test 41959311279](https://github.com/LucasHefi/NewsRS/actions/runs/41959311279) na Windows Serveru 2025 vytvořil krátké syntetické MP4 s červenou a modrou částí, nahrál je do nainstalovaného NewsRS a přes aplikaci vytvořil scénu v samostatném přenosném OBS 33.0.1. V obrazovém zdroji pozoroval obě barvy; u každé odpovídalo všech 2 304 bodů kontrolního snímku. Před testem a po něm byly vysílání i záznam vypnuté, sonda obnovila předchozí scénu a testovací scénu odstranila. Ve stejném běhu prošly také syntetické testy PNG a VST2. Prošlo 42 cílených linuxových testů.

Jde o jedno krátké video bez zvukové stopy a dva kontrolní snímky; neprokazuje plynulost, přesné časování, opakování, synchronizaci se zvukem, další kodeky, uživatelův profil OBS, Windows 11 ani skutečné vysílání. NEWSRS-024, 025 a 039 zůstávají OPEN.

## 5. 11. 2026 — obrazová scéna z nainstalovaného NewsRS

[Test 41958656267](https://github.com/LucasHefi/NewsRS/actions/runs/41958656267) na jednorázovém Windows Serveru 2025 nahrál syntetický červený PNG do nainstalovaného NewsRS, uložil návrh scény a přes místní API požádal aplikaci o vytvoření scény ve vlastním přenosném OBS 33.0.1. Po přepnutí na vytvořenou scénu zobrazoval obrazový zdroj OBS správnou barvu ve všech 2 304 bodech kontrolního snímku 64 × 36. Sonda obnovila předchozí scénu a testovací scénu odstranila; vysílání i záznam byly před obrazovým testem a po něm vypnuté. Ve stejném běhu prošel i dosavadní syntetický zvukový test VST2 a ovládání jeho filtru v prohlížeči.

[Předchozí běh 41958311432](https://github.com/LucasHefi/NewsRS/actions/runs/41958311432) se k obrazové kontrole nedostal: vypršel limit při hledání ovládacího prvku VST2 v prohlížeči. Po změně pořadí a doplnění diagnostiky opakovaný běh prošel; příčina předchozí prodlevy není určena. Prošlo 42 cílených linuxových testů. Zkouška nepoužila Windows 11, uživatelův profil OBS, reálné vysílání, další obrazové formáty ani video a neověřovala dlouhodobý provoz nebo synchronizaci se zvukem. NEWSRS-024, 025, 029 a 039 zůstávají OPEN.

## 5. 11. 2026 — nainstalovaný prototyp a skutečné OBS

[Běh 41940290259](https://github.com/LucasHefi/NewsRS/actions/runs/41940290259) na commitu `752528e` spojil dosud oddělené části: na jednorázovém Windows Serveru 2025 x64 sestavil a nainstaloval NewsRS, spustil jeho vlastní server a přes místní HTTP ovládal samostatné přenosné OBS 33.0.1 s novým testovacím profilem. Sonda před požadavky ověřila, že místní port patří jí spuštěnému procesu aplikace; OBS používalo zvláštní ověřený proces a náhodné testovací heslo.

Při místním záznamu umělého stereo signálu aplikace dvakrát změnila stav VST2 filtru DISTRHO MaBitcrush; pravý kanál zachytil očekávané střídání původního signálu, efektu a původního signálu. V jednosenkundových úsecích se složka 660 Hz změnila přibližně `0,13718 / 0,0000037 / 0,13727` a složka 440 Hz `0,0000035 / 0,14445 / 0,0000026`. Jde o test jednoho konkrétního efektu; záznam měl přibližně 12,096 s. Dočasný zdroj byl odstraněn a záznam i stream byly na konci vypnuté. [Strojová evidence](evidence/2026-11-05-windows-installed-obs-vst2.json).

Ovládání proběhlo přes API, nikoli grafické rozhraní. Neověřilo Windows 11, uživatelský profil OBS, fyzický zvuk, přenos na skutečný účet, VST3, dlouhodobý provoz, latenci ani chování při pádu. Nainstalovaný NewsRS a OBS test po skončení ukončil vynuceně; nejde o ověření jejich běžného ukončení. Systém byl jednorázový a systémová instalace na počítač uživatele se neprováděla. NEWSRS-006, 024, 029 a 039 zůstávají otevřené.

### Ovládání z nainstalovaného rozhraní

[Následný běh 41940812031](https://github.com/LucasHefi/NewsRS/actions/runs/41940812031) na commitu `db88735` navíc otevřel nainstalované rozhraní ve skutečném prohlížeči na témže typu Windows serveru. Obsluha byla automatizovaná: v části Stream sonda zadala testovací port, heslo a přesný název zdroje, načetla filtry, připravila a potvrdila zapnutí MaBitcrush. Samostatný dotaz OBS potvrdil zapnutý filtr a pole hesla se vyprázdnilo. Ve stejném běhu dříve prošlo i měření suchého, upraveného a opět suchého syntetického zvuku; tato tři přepnutí ale provedlo API, nikoli prohlížeč. [Strojová evidence](evidence/2026-11-05-windows-installed-obs-vst2-browser.json).

Zkouška neověřila výběr zdroje ze seznamu, fyzické uživatelské zařízení, Windows 11, skutečné vysílání ani záznam zvuku při přepnutí z prohlížeče. Předchozí omezení zůstávají v platnosti.

Ručně spouštěná úloha `.github/workflows/windows-obs-vst2-check.yml` připravuje v jednorázovém GitHub-hosted Windows prostředí přenosné OBS 33.0.1 a VST2 3 Band EQ z balíku DISTRHO DPF-Plugins v1.7. Oba veřejné archivy a vybraný soubor pluginu ověřuje kontrolními součty před spuštěním. Test vytváří dočasný profil OBS i syntetický stereo WAV, nastaví nové náhodné heslo a posílá požadavky jen po ověření, že místní port vlastní jeho nově spuštěný proces OBS. Zjišťuje načtení konkrétního souboru DLL do procesu, stav filtru a aktivitu zdroje; nepoužívá účet streamovací služby ani uživatelův profil. Po skončení ukončí vlastní proces; prostředí a data jsou dočasná.

Samotný skript ani kontrola proměnných prostředí nejsou bezpečnostní izolací pro libovolný nedůvěryhodný plugin nebo běh na uživatelově počítači. Zkouška spoléhá na jednorázový hostovaný počítač. Před zveřejněním či distribucí je nutné zvlášť posoudit původ a licence OBS i pluginu. Výsledek každého běhu je nutné zaznamenat jednotlivě; příprava testu neprokazuje jeho úspěch, průchod zvuku efektem ani funkčnost aplikace na Windows.

## První výsledek

[Běh 41702275520](https://github.com/LucasHefi/NewsRS/actions/runs/41702275520), commit `676017c80b11dc3ac0b26f3a311c3860e9ef8aea`, úspěšně spustil přenosné OBS Studio 33.0.1 / obs-websocket 5.7.6 na virtuálním Windows Serveru 2025 (`windows-2025-vs2026`). OBS vytvořilo VST2 filtr pro DISTRHO 3 Band EQ, jehož DLL se nacházela mezi moduly příslušného procesu; čtení stavu potvrdilo vypnutí a následné zapnutí filtru a syntetický zdroj hlásil přehrávání. Zdroj se odstranil, vysílání ani záznam nebyly aktivní a skript ukončil vlastní proces OBS. SHA-256 souboru efektu byl `1d97d46f6faef872a4003ed7118a8451c6f1be1d83560726a73fd56a124cb504`. Čtyři cílené testy pojistek prošly na Linuxu.

Tento běh nezaznamenal ani neposlouchal zvuk, takže neprokazuje zpracování signálu efektem. Neověřoval Windows 11, skutečné zvukové zařízení, změnu parametrů, editor, pád nebo integraci přes NewsRS; NEWSRS-006 a 029 zůstávají OPEN. Ukončení procesu použilo `terminate`, což samo nedokazuje běžné uživatelské zavření OBS.

[První pokus o záznam](https://github.com/LucasHefi/NewsRS/actions/runs/41702792072) na commitu `3841eea` neprošel: sonda kontrolovala aktivitu bezprostředně po přijetí příkazu a OBS v tom okamžiku hlásilo záznam neaktivní. Následný pokus o zastavení dostal odmítavou odpověď. Měření proto nezískalo žádný použitelný výsledek a samo nedokazuje, zda by se záznam později rozběhl. Sonda byla upravena tak, aby přiměřenou dobu čekala na skutečnou aktivaci a zastavení žádala pouze při aktivním záznamu; opravený postup vyžaduje další běh.

[Druhý pokus](https://github.com/LucasHefi/NewsRS/actions/runs/41703056235) s desetisekundovým čekáním rovněž nezaznamenal aktivaci nahrávání. V logu nebyla zachycena příčina; samotné přijetí požadavku OBS nebylo úspěšným záznamem. Další verze sondy připravuje nastavení záznamu už v novém profilu před startem OBS, obdobně jako dřívější linuxový test. Zda tím závada zmizí, zatím není ověřeno.

## Změřený průchod zvuku — 3. 11. 2026

Ve [třetím běhu](https://github.com/LucasHefi/NewsRS/actions/runs/41703303521) na commitu `2f03eb7` se záznam s profilem připraveným před spuštěním rozběhl a řádně zastavil. Příčina předchozích neúspěchů není tímto porovnáním jednoznačně prokázána. Test používal stejný Windows Server 2025, OBS 33.0.1 a syntetický lokální zdroj: levý kanál 440 Hz, pravý 660 Hz. K již ověřenému VST2 3 Band EQ přidal samostatný **DISTRHO MaBitcrush VST2** ve výchozím nastavení, jehož přesně ověřená DLL byla přítomná v procesu OBS. Zaznamenával se přibližně 12,1sekundový místní soubor; nejprve byl bitcrusher vypnutý, poté zapnutý a nakonec opět vypnutý. Před záznamem a po něm OBS hlásilo vypnutý stream.

Ve třech jednosenkundových úsecích dekódovaného pravého kanálu činila síla složky 440 Hz přibližně `0,0000017 / 0,144406 / 0,0000021`, síla 660 Hz `0,137724 / 0,0000057 / 0,137467`. Změna odpovídá testovanému efektu s jedním vstupem a dvěma výstupy: při zapnutí se v pravém výstupu výrazně prosadila frekvence původního levého kanálu, po vypnutí opět pravá vstupní frekvence. Zjištění dokládá zpracování syntetického zvuku jedním konkrétním VST2 efektem v tomto OBS; nejde o měření latence, bezvýpadkového přepnutí nebo kvality zvuku. Záznam byl dekódován samostatným FFmpeg 7.1 ze zkontrolovaného balíčku `imageio-ffmpeg` 0.6.0. SHA-256 DLL MaBitcrush `5a813fe35cbff61cd90de7bd4cb69324efde453edbaf028eafe59fa3e2919c71`, použitého FFmpeg `2ce797a0f88d7f067180338fb227f7b1928ea727bd9a4d7a1d022f7c52af71a3`. Zdrojový popis [DSP efektu](https://github.com/DISTRHO/DPF-Plugins/blob/v1.7/plugins/bitcrush/gen_exported.cpp) uvádí jeden vstup a dva výstupy; shoda binárky se zdrojem nebyla reprodukovaným sestavením ověřena.

V tomto běhu se neposlouchalo přes fyzické zařízení ani netestoval běžný uživatelský profil, Windows 11, editor, změny parametrů, jiný plugin ve zvukové cestě, NewsRS či skutečné vysílání. Není prokázán dlouhodobý provoz, pád pluginu nebo zotavení. Proces OBS byl po testu ukončen testovacím skriptem; výsledek není zkouškou běžného ukončení aplikace. Šest cílených kontrol pojistek prošlo na Linuxu. NEWSRS-006 a 029 zůstávají OPEN.

## Příprava ovládání přes NewsRS

[První běh rozšířené zkoušky](https://github.com/LucasHefi/NewsRS/actions/runs/41703990458) na commitu `6dc66eb` úspěšně nainstaloval připnuté závislosti backendu na Windows. K samotnému ovládání NewsRS se však nedostal: server OBS navázal spojení dříve, než dokončil načítání, a při prvním dotazu vrátil kód 207. Sonda byla upravena, aby pouze tento čtecí dotaz po omezenou dobu opakovala; změnové příkazy neopakuje. Nový výsledek je nutné ověřit samostatně.

## Ovládání zvukové cesty backendem NewsRS

[Opakovaný běh](https://github.com/LucasHefi/NewsRS/actions/runs/41704354978) na commitu `fe0087e` prošel na Windows Serveru 2025 x64. Přes skutečnou aplikaci `newsrs.main` a její lokální ASGI testovací klient sonda dvakrát načetla zdroj i VST2 filtr, při aktivním záznamu a neaktivním streamu výslovně zapnula a následně vypnula MaBitcrush a ověřila odpověď i načtený stav filtru. Záznam syntetického sterea měl přibližně 12,16 s: v pravém kanálu síla 440 Hz před efektem / při zapnutí / po vypnutí činila přibližně `0,0000035 / 0,144208 / 0,00000003`, zatímco 660 Hz `0,137160 / 0,0000034 / 0,137295`. Dvě knihovny konkrétních VST2 pluginů byly přítomné v procesu OBS. Před testem se instalovaly závislosti včetně dvou windowsových balíčků z `backend/requirements-windows-extra.txt` s kontrolou otisků; tento soubor je připraven pro CPython 3.14 x64, nikoli pro všechny platformy.

Test nepoužil skutečný prohlížeč, životní cyklus běžně spuštěného backendu, Windows instalátor ani uživatelův počítač. Používá ASGI testovacího klienta, přenosné OBS a testovací profil s náhodným heslem na jednorázovém hostovaném stroji. Neověřuje Windows 11, fyzický zvuk, živý přenos, editor pluginu, dlouhý provoz, další efekty či zotavení po pádu. Stream byl kontrolován před záznamem, po něm a v okamžiku obou přepnutí, nikoli nepřetržitě. Pojistky a stávající kontroly VST rozhraní po úpravě prošly na Linuxu: 14 testů. NEWSRS-006 a 029 zůstávají OPEN.

## 5. 11. 2026 — předpoklady místního spojení zvukového mostu

Přípravná sonda `tools/probes/windows_unix_agent.py` má v jednorázovém GitHub-hosted Windows prostředí otestovat přístup samostatného procesu k internímu playlistovému API přes místní unixový socket, včetně rozsahu oprávnění a odmítnutí požadavku z prohlížeče. [Běh 41976159857](https://github.com/LucasHefi/NewsRS/actions/runs/41976159857) na Windows Serveru 2025 skončil před založením socketu: používaný Python 3.14 neměl atribut `socket.AF_UNIX`. Sonda proto neověřila propojení procesů ani oprávnění; tento výsledek neprokazuje absenci podpory ve všech podobách Windows nebo Pythonu.

Sonda nyní tuto situaci výslovně hlásí jako nepodporovanou a umožní dokončení ostatních kontrol instalátoru. Linuxový most závisí také na ověřování protějšku přes `SO_PEERCRED`; pouhá existence místního socketu nebo oprávnění adresáře nejsou ověřením totožnosti druhé strany. Pro Windows je třeba navrhnout a samostatně otestovat spojení i ověření protějšku před zapnutím mostu. Windows schopnost mostu zůstává vypnutá; zkouška neproběhla na Windows 11, v OBS ani s uživatelskými daty.

### Windows pojmenovaný kanál a identita protějšku

Izolovaná [zkouška 41976977131](https://github.com/LucasHefi/NewsRS/actions/runs/41976977131) na Windows Serveru 2025 ověřila výměnu krátké testovací zprávy přes pojmenovaný kanál mezi dvěma vlastními procesy. Klient zjistil PID serveru a server PID klienta; při očekávaných hodnotách výměna prošla. Při úmyslně chybně očekávaném PID serveru klient neodeslal testovací zprávu a při chybně očekávaném PID klienta server požadavek odmítl. Kanál se vytvářel s omezeným seznamem oprávnění, příznakem první instance a příznakem odmítnutí vzdálených klientů. Samotná účinnost ACL proti jiným účtům ani vzdálené připojení se netestovaly.

První [běh 41976846247](https://github.com/LucasHefi/NewsRS/actions/runs/41976846247) upozornil, že spouštěč virtuálního prostředí Pythonu může mít jiný PID než vlastní klientský proces. Opakovaný test proto spustil přímo základní interpret a porovnal PID s jím vytvořeným procesem. PID samo o sobě bez správně držených procesních úchytů a řízení životního cyklu není úplným bezpečnostním návrhem. Podrobnosti k [zabezpečení pojmenovaných kanálů](https://learn.microsoft.com/en-us/windows/win32/ipc/named-pipe-security-and-access-rights) a [vytvoření kanálu](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-createnamedpipea) popisuje Microsoft.

Jde o technickou sondu, nikoli o integraci do NewsRS: neověřuje playlistové API, streaming, OBS, reakci na podvržené procesy a opětovné použití PID, jiný uživatelský účet, Windows 11 ani dlouhodobý provoz. Windows zvukový most zůstává vypnutý.

### Test rozsahů playlistového API přes testovací kanál

[Běh 41977281688](https://github.com/LucasHefi/NewsRS/actions/runs/41977281688) na Windows Serveru 2025 navázal na test identit. Samostatný klient poslal čtyři testovací požadavky pojmenovaným kanálem; server po kontrole PID předal hlavičky skutečnému playlistovému ASGI rozhraní NewsRS nad novou dočasnou databází. Chybějící oprávnění vrátilo 401, zvukové oprávnění pro čtení playlistu 403, playlistové oprávnění 200 s prázdným playlistem a požadavek s hlavičkou Origin 403. Testovací přístupové hodnoty vznikly pouze pro tento běh.

Sonda používá vlastní omezený testovací protokol; ASGI aplikaci volá uvnitř serverového procesu pomocí `httpx.ASGITransport` se synteticky nastavenou lokální adresou. Nepředstavuje hotový HTTP transport přes kanál, neověřuje jeho zacházení s adresou protějšku v produkci ani přenos skladeb a integraci s OBS. Není to test Windows 11, jiného uživatelského účtu, odolnosti vůči podvrženému procesu, dlouhodobého běhu či živého streamu. Windows most zůstává vypnutý.

### Přenos syntetické skladby testovacím kanálem

[Běh 41977551699](https://github.com/LucasHefi/NewsRS/actions/runs/41977551699) rozšířil předchozí sondu o schválenou šestisekundovou syntetickou stereo skladbu a jednu skutečnou položku playlistu. Klient v samostatném procesu dostal přes testovací kanál všech 1 152 044 bajtů WAV, jejichž SHA-256 se shodoval s původním souborem, a samostatně prvních 32 bajtů přes požadavek rozsahu s odpovědí 206. Požadavek na zvuk bez oprávnění vrátil 401 a s oprávněním pouze pro playlist 403. Kontroly playlistu opět vrátily 401, 403, 200 a 403 pro chybějící, nesprávné, správné a prohlížečové oprávnění.

Sonda používá omezený protokol a rozdělení souboru do zpráv; uvnitř serveru načítá odpověď ASGI do paměti a předává syntetickou adresu protějšku. Neověřuje produkční streamování velkých souborů, kontinuální přehrávání, OBS, bezpečnost vůči jinému účtu či podvržení procesu ani Windows 11. Windows zvukový most zůstává vypnutý.

### Průběžné předávání zvuku z playlistového API

V [běhu 41977849171](https://github.com/LucasHefi/NewsRS/actions/runs/41977849171) předával testovací adaptér jednotlivé části odpovědi playlistového ASGI rozhraní přímo do pojmenovaného kanálu; klient průběžně počítal SHA-256 místo sestavení celé odpovědi v paměti. Syntetický WAV o 1 152 044 bajtech dorazil ve 141 blocích a jeho otisk souhlasil. Kontrola prvních 32 bajtů přes požadavek rozsahu a osm stavových kontrol playlistu a oprávnění rovněž prošly. Soubory použité při přípravě testovacích dat se přesto načítají do paměti.

Jde nadále o pomocný ASGI adaptér a testovací protokol se syntetickou adresou klienta, nikoli o nasazený produkční server. Neprokazuje reálný čas, přehrávání v OBS, zotavení po pádu, tlak pomalého klienta, izolaci jiných účtů ani Windows 11. Windows most zůstává vypnutý.

### Sdílené ohraničení zpráv

Komponenta `newsrs.pipe_framing` nově poskytuje omezené JSON zprávy pro místní komunikaci: zvládá částečné zápisy i čtení, odmítá překročení limitu 16 384 bajtů, neúplné zprávy, opakované klíče a neplatná čísla. Deset testů ověřilo běžný přenos i chybové případy. [Windows běh 41978218303](https://github.com/LucasHefi/NewsRS/actions/runs/41978218303) ji použil v dosavadní testovací komunikaci playlistu a syntetického zvuku.

Samotné ohraničení zpráv neověřuje totožnost ani nezabezpečuje kanál a zatím není zapojeno do produkčního zvukového mostu. Před jeho zpřístupněním zůstávají nutné ostatní kontroly uvedené výše.

### Ověření klienta proti drženému procesu

Nová komponenta `newsrs.windows_pipe_peer` porovná PID připojeného protějšku Windows pojmenovaného kanálu s PID získaným z již drženého procesního úchytu a před kontrolou i po ní ověří, že tento proces běží. Volající musí držet správný otevřený úchyt po celou dobu použití kanálu a nesmí jej souběžně zavírat. Podle [popisu `PROCESS_INFORMATION` od Microsoftu](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/ns-processthreadsapi-process_information) může být identifikátor znovu použit po uzavření všech úchytů a uvolnění procesního objektu.

[Běh 41978496085](https://github.com/LucasHefi/NewsRS/actions/runs/41978496085) na Windows Serveru 2025 ověřil přijetí úchytu vlastního běžícího klienta, odmítnutí úchytu jiného procesu a odmítnutí již ukončeného procesu; také test playlistu a syntetického zvuku použil novou kontrolu klienta. Kontrola serveru prostřednictvím předaného procesního úchytu, útoky jiného uživatele, race podmínky, Windows 11 a integrace do produkčního mostu nebyly ověřeny. Tato kontrola sama o sobě není sandbox ani úplná ochrana kanálu; Windows most zůstává vypnutý.

### Oboustranná kontrola procesních úchytů

[Běh 41978751941](https://github.com/LucasHefi/NewsRS/actions/runs/41978751941) předal klientovi při vytvoření procesu dědičný úchyt vlastního serverového procesu s právy pro zjištění identity a čekání. Klient před odesláním testovacích zpráv porovnal identitu serverového konce kanálu s tímto úchytem; s úmyslně nesprávným úchytem server odmítl a žádná testovací zpráva nebyla odeslána. Server současně kontroloval úchyt klientského procesu. Stejný postup následně prošel při přenosu playlistu a syntetického zvuku, včetně kontrol oprávnění a shody 1 152 044 bajtů ve 141 blocích.

Jde o izolovaný test na Windows Serveru 2025 a pomocný adaptér, nikoli o spuštění produkčního mostu. Neprověřuje zánik serveru v průběhu přenosu, souběh při dědění úchytů, účty jiných uživatelů, OBS ani Windows 11. Windows zvukový most zůstává vypnutý.

### Přerušení testovacího klienta

[Běh 41979063482](https://github.com/LucasHefi/NewsRS/actions/runs/41979063482) po úspěšném přenosu požádal o další kopii syntetického zvuku a klient záměrně zavřel kanál po začátku odpovědi. Testovací adaptér rozpoznal chybu zavřeného kanálu a běh se dokončil. Nejde o test automatického pokračování, opětovného připojení, produkčního přehrávače ani pádu serveru.

Validace `newsrs.pipe_framing` také nově odmítá čísla, která po převodu na `float` nejsou konečná, například `1e999`; 12 souvisejících místních testů prošlo. Windows most zůstává vypnutý.

### 5. 11. 2026 — společný spouštěč pod Windows dohledem

Pomocná třída Windows Job objektu nyní umí spustit spolupracující proces čekající na příkaz, přiřadit ho do skupiny a teprve potom mu povolit práci. Při neúspěchu před povolením se pokusí vlastní proces ukončit a počkat na něj. Místních devět testů platformních a instalačních pojistek prošlo; cíleně kontrolují i pořadí přiřazení a úklid po odmítnutí nebo chybě předání příkazu.

[Windows Server běh 41987180547](https://github.com/LucasHefi/NewsRS/actions/runs/41987180547) na revizi `0b683d2` použil nový postup v testovacím VST3 spouštěči: po spuštění a zpracování syntetického bloku ukončení vlastníka ukončilo i spouštěč a hostitel. Následné místní zpřesnění ošetřuje souběžný zánik procesu během úklidu a přidává test chyby předání; tato chybová větev nebyla v uvedeném Windows běhu vyvolána. Spolupráce spouštěče je nutným předpokladem a Job objekt není bezpečnostní sandbox. Windows průběžný playlistový most, OBS, Windows 11 ani živé vysílání tento test neověřoval; NEWSRS-023, 024 a 039 zůstávají otevřené.

### 5. 11. 2026 — omezený adaptér playlistu pro místní kanál

Do aplikace přibyl společný ASGI adaptér `newsrs.windows_audio_pipe_api`: přijímá jen výslovně vyjmenované operace čtení playlistu, jeho pravidel a audia a získání, obnovy a uvolnění přehrávacího oprávnění. Odmítá libovolné cesty, neplatné identifikátory, nepovolené hlavičky a příliš velká zadání; odpovědi dělí do omezených bloků a omezuje jejich celkovou velikost. Rozsahy oprávnění stále ověřuje stávající agentní API. Adaptér nevytváří kanál a spoléhá na předchozí oboustranné ověření protějšku; sám není bezpečnostní sandbox ani zapnutý zvukový most.

[Windows Server běh 41992969241](https://github.com/LucasHefi/NewsRS/actions/runs/41992969241) použil tento adaptér v dosavadní oddělené zkoušce pojmenovaného kanálu s ověřenými vlastními procesy a dočasnou databází. Správná a nesprávná oprávnění vrátila očekávané stavy 401/403/200, požadavek rozsahu 206; 1 152 044 bajtů syntetického WAV prošlo ve 141 blocích se shodným SHA-256 a zkouška zaznamenala odpojení klienta. Nově přes stejný kanál prošlo načtení pravidel a získání, obnovení a uvolnění přehrávacího oprávnění. Lokálně prošlo 13 testů adaptéru a rámování.

Nejde o produkční transport nebo přehrávání: Windows most zůstává vypnutý. Neověřovalo se napojení na FFmpeg a OBS, více skutečných skladeb, souběh, jiní uživatelé, Windows 11 ani živý stream. NEWSRS-023, 024 a 039 zůstávají otevřené.

### 5. 11. 2026 — klient omezeného zvukového kanálu

K adaptéru přibyl klient `newsrs.windows_audio_pipe_client`, který přijímá předem ověřené spojení, posílá jen podporované požadavky a předává odpověď po omezených blocích. Kontroluje tvar a délku rámců, základní metadata a úplnost odpovědi; při chybě, přerušení či selhání příjemce znemožní další použití stejné relace. Příjemce musí při chybě zahodit již přijatá neúplná data. Klient sám nevytváří ani neověřuje kanál a žádnou operaci automaticky neopakuje.

Místně prošlo 20 testů klienta, adaptéru a rámování, včetně neúplné odpovědi, chybného kódování a selhání příjemce. [Windows Server běh 41993507759](https://github.com/LucasHefi/NewsRS/actions/runs/41993507759) použil nového klienta v oddělených procesech přes skutečný pojmenovaný kanál: očekávané rozsahy oprávnění, pravidla, oprávnění přehrávání, celý syntetický WAV 1 152 044 B ve 141 blocích a částečný rozsah se shodnými otisky prošly. Zkouška odpojení použila samostatný přímý test kanálu; neověřovala přerušení přímo v klientské třídě na Windows. Klient zatím není zapojený do běžného Windows zvukového mostu, který zůstává vypnutý. FFmpeg, OBS, Windows 11, produkční instalace a stream se nezkoušely.

### Dva ověřené zvuky a kódování přes FFmpeg

[Windows Server běh 41994364417](https://github.com/LucasHefi/NewsRS/actions/runs/41994364417) doplnil dvě syntetické šestisekundové položky playlistu. Klient je jednotlivě přijal přes ověřený pojmenovaný kanál a před použitím zkontroloval úplnost, SHA-256 a formát WAV podle očekávané délky. Následně oba zvuky předal v pořadí místnímu FFmpeg, zakódoval je do AAC v MPEG-TS a výstup znovu dekódoval. Kontrola frekvencí levého kanálu potvrdila pořadí obou položek. Lokálně prošlo 11 testů ověření WAV, klienta a adaptéru. Jde o izolovaný test s dočasnými syntetickými daty; nepředstavuje přehrávání v OBS, nepřetržitý stream, integraci do produkčního mostu ani ověření Windows 11. Windows most zůstává vypnutý.

### Řízení přehrávacího oprávnění přes kanál

Pomocný klient kanálu používá společný životní cyklus přehrávacího oprávnění: získání, hlášení změny skladby, pravidelnou obnovu a uvolnění; rozlišuje obsazení, ztrátu oprávnění a nepřehrávatelnou skladbu. Omezuje a kontroluje odpověď. [Windows Server běh 41995154628](https://github.com/LucasHefi/NewsRS/actions/runs/41995154628) ověřil získání, jedno nahlášení a uvolnění při přenosu a kódování dvou syntetických položek. V místních testech prošly také konflikty, chybné odpovědi, potlačení zbytečné obnovy a opakování po chybě; linuxový živý přehrávač prošel testem opětovného připojení. Pravidelnou obnovu po uplynutí intervalu, změnu skladby během vysílání a konflikt tento Windows běh samostatně nevyvolal. Produkční Windows most, OBS, Windows 11 a skutečný stream zůstávají neověřené.

### Průběžný přehrávač přes Windows kanál

Průběžný přehrávač může dostat předem ověřeného klienta kanálu a přes něj načítat playlist, pravidla, audio a přehrávací oprávnění. Používá stejné ověřování playlistu a WAV jako linuxová cesta. [Windows Server běh 41995755220](https://github.com/LucasHefi/NewsRS/actions/runs/41995755220) jej spustil v odděleném testovacím procesu se skutečným pojmenovaným kanálem, dočasným playlistem a FFmpeg: během přibližně 14 sekund místního příjmu zachytil MPEG-TS, který po dekódování obsahoval oba syntetické tóny ve správném pořadí. Místně prošlo 19 testů adaptéru, správy oprávnění a existujícího HLS mostu, včetně průchodu dvěma položkami přehrávače přes testovací ASGI adaptér.

Jde o sestavení a spuštění testem, nikoli o automatické vytvoření bezpečného kanálu aplikací. Produkční Windows most zůstává vypnutý: životní cyklus procesů, omezení přístupu, souběh klientů a předávání oprávnění je nutné integrovat a samostatně ověřit. Test neobsahoval OBS, Windows 11, skutečné skladby ani veřejný stream.

### Aplikační součást správy kanálu

Vytváření pojmenovaného kanálu, jeho omezení na aktuální účet a systém a kontrola protějšího procesu pomocí drženého úchytu jsou nyní ve společné součásti `newsrs.windows_audio_pipe_server`. Před přijetím požadavku i po jeho přečtení znovu kontroluje protější proces; před předáním odpovědi kontrolu opakuje. [Windows Server běh 41996310746](https://github.com/LucasHefi/NewsRS/actions/runs/41996310746) tuto součást použil v odděleném testu skutečného kanálu a průběžného přehrávače se dvěma syntetickými skladbami. Místně prošlo 24 souvisejících testů včetně ztráty procesu při čtení.

Volající musí dále sám bezpečně vytvořit a držet proces, zajistit dostupnost a ukončení blokujícího spojení a kanál uzavřít. Test neověřil jiný uživatelský účet ani automatické spuštění aplikací. Komponenta není sandbox a Windows most zůstává vypnutý; OBS, Windows 11 a veřejné vysílání tímto během nebyly ověřeny.

### Samostatný proces průběžného mostu

Nový spolupracující proces `newsrs.windows_hls_bridge` čeká na přiřazení do Windows Job objektu, načítá omezenou konfiguraci ze standardního vstupu, ověřuje úchyt serverového procesu a obsluhuje místní průběžný přehrávač. [Windows Server běh 41996885521](https://github.com/LucasHefi/NewsRS/actions/runs/41996885521) jej spustil testovacím dohledem v Job objektu, předal mu oprávnění přes vstup, navázal skutečný pojmenovaný kanál, přehrál dvě syntetické položky a běžně jej zastavil. Z dekódovaného výstupu byly ověřeny tóny ve správném pořadí; místně prošlo 16 souvisejících testů.

Test nevyvolal pád vlastníka během aktivního zvuku ani neověřil úplný automatický životní cyklus v aplikaci. Volající musí stále zajistit bezpečné předání úchytů, ukončení blokujících operací a přístup k místnímu výstupu. Windows most není zapnutý; OBS, Windows 11, skutečné skladby a veřejný stream nebyly tímto během ověřeny.

### Ukončení vlastníka při běžícím zvuku

[Windows Server běh 41997407753](https://github.com/LucasHefi/NewsRS/actions/runs/41997407753) samostatně spustil testovacího vlastníka, který přiřadil proces mostu do Job objektu a začal přijímat průběžný výstup se syntetickým audiem. Test si ověřil, že proces mostu a jeho jediný proces kodéru skutečně běží jako potomci vlastníka, otevřel jejich procesní úchyty a následně vlastníka násilně ukončil. Oba držené úchyty potvrdily ukončení procesů, zatímco samostatný nesouvisející proces zůstal běžet. Prošlo také sedm místních souvisejících testů.

Test prokázal úklid konkrétního procesu mostu a kodéru při jedné situaci na jednorázovém Windows Serveru. Neprokazuje obnovení přehrávání, uvolnění databázového oprávnění před jeho expirací, všechny varianty pádu, běžný dohled aplikace, OBS, Windows 11 ani veřejné vysílání. Produkční Windows most zůstává vypnutý.

### Dohled nad Windows mostem

Připravený samostatný `newsrs.windows_hls_supervisor` vytváří oddělená oprávnění a místní kanál, spouští přehrávač pod Job objektem a na požádání jej ukončuje. [Cílený běh 41999511932](https://github.com/LucasHefi/NewsRS/actions/runs/41999511932) na Windows Serveru ověřil jeho spuštění nad dočasnými soukromými daty, přenos a dekódování syntetického zvuku a řádné zastavení. Předchozí pokusy odhalily, že spouštěč virtuálního prostředí vytvořil mezilehlý proces a kontrola totožnosti připojení správně odmítla; finální verze proto spouští přímo ověřovaný interpret. Lokálně prošlo 16 souvisejících testů; ty samostatně nepokrývají všechny větve nového dohledu.

Jde o dohled spouštěný z testu, který dosud není připojen k běžnému ovládání aplikace. Ještě je nutné ověřit časové limity a úklid při chybách, souběžné spouštění, cílový instalátor a návaznost na OBS. Windows 11 a skutečné vysílání nebyly ověřeny; Windows most zůstává vypnutý.

### Správa procesu v aplikaci

Správce mostu má připravené interní spuštění Windows dohledu s časovým limitem, ověřením FFmpegu a řádným zastavením; přístupové tokeny z prostředí nepředává. [Windows Server běh 42000364661](https://github.com/LucasHefi/NewsRS/actions/runs/42000364661) použil přímo tohoto správce, přenesl a dekódoval syntetický zvuk a most zastavil. Starší pokus odhalil chybějící předání umístění závislostí a chybu při uzavírání rozpojeného vstupu; obojí bylo opraveno. Lokálně prošlo 35 linuxových testů správy mostu (2 přeskočené) a samostatné testy Windows správy a chybného vstupu.

Tato cesta zatím není vystavena přes běžné API ani rozhraní. Mezní časy a souběh více instancí, chování instalátoru, skutečné OBS, Windows 11 a veřejné vysílání vyžadují další ověření; Windows most zůstává uživatelsky nedostupný.

### Výhradní spuštění pro datovou složku

Windows dohled drží ve chráněné datové složce výhradně otevřený soubor zámku a odmítá soubor s více pevnými odkazy nebo přesměrováním. [Windows Server běh 42001103849](https://github.com/LucasHefi/NewsRS/actions/runs/42001103849) ověřil odmítnutí druhého správce nad stejnými testovacími daty, nové spuštění po řádném zastavení i po násilném ukončení vlastníka a odmítnutí souboru zámku s dalším pevným odkazem. Při jednom běhu prošel také přenos a dekódování syntetického audia. Místně prošly tři související testy správy procesu a konfigurace.

Ověření se týkalo dvou správců nad jednou dočasnou složkou ve Windows Serveru; neprokazuje všechny možné souběhy, přesměrované předky ani chování jiných účtů. Veřejné spuštění v aplikaci, Windows instalátor, OBS, Windows 11 a skutečné vysílání zůstávají neověřené; Windows most je nadále uživatelsky nedostupný.

### Nainstalovaný průběžný most a OBS

[Cílený Windows Server běh 42003840020](https://github.com/LucasHefi/NewsRS/actions/runs/42003840020) sestavil a nainstaloval prototyp, použil jeho vlastní runtime a interní správu mostu nad soukromými dočasnými daty a připojil výstup k oddělenému OBS 33.0.1. OBS pořídilo místní záznam opakovaného syntetického stereo signálu. Po dekódování mělo všech 16 kontrolovaných jednosekundových úseků začínajících ve 4. až 19. sekundě očekávaný tón v obou kanálech; kontrolované úseky začínající ve 2. a 3. sekundě těmto podmínkám nevyhověly. Veřejný stream byl vypnutý.

Dva předchozí krátké záznamy ([42001695955](https://github.com/LucasHefi/NewsRS/actions/runs/42001695955), [42003271025](https://github.com/LucasHefi/NewsRS/actions/runs/42003271025)) nezaznamenaly očekávaný signál ve zkoušených úsecích; ve druhém most současně hlásil odesílání skladby. Další pokus [42002310251](https://github.com/LucasHefi/NewsRS/actions/runs/42002310251) nepořídil záznam kvůli chybě v nastavení testovací složky, následně opravené. Zkoušky se liší přípravou a délkou; přesná příčina počátečního ticha nebyla určena.

Most spouštěl interní testovací pomocník, nikoli běžné ovládání aplikace. Test neprokazuje okamžitý nástup, nepřerušený dlouhodobý provoz, skutečné skladby, Windows 11 ani veřejné vysílání. Veřejné Windows ovládání mostu zůstává vypnuté.

### Experimentální Windows ovládání mostu

Spuštění a zastavení místního mostu je nyní na Windows dostupné přes běžné API a ovládání aplikace. Rozhraní upozorňuje na možné počáteční ticho; přeskočení skladby a živý VST3 efekt v tomto mostu uvádí jako nedostupné. Nově vytvářená datová složka používá soukromá oprávnění; u existující složky je aplikace sama nemění a při nevyhovujících oprávněních spuštění odmítne. Souběžné požadavky na Windows kanálu nyní na dokončení předchozího omezeně čekají.

[Cílený běh 42005533080](https://github.com/LucasHefi/NewsRS/actions/runs/42005533080) spustil most přes API nainstalovaného prototypu, během přehrávání úspěšně zkontroloval playlist a v odděleném OBS zaznamenal syntetické stereo. V záznamu splňovalo podmínky všech 16 sledovaných jednosekundových úseků začínajících ve 4.–19. sekundě; sledované úseky ve 2. a 3. sekundě podmínky nesplnily. Veřejný stream byl vypnutý. Místně prošlo 46 souvisejících testů, 2 byly přeskočeny, a sestavení rozhraní prošlo.

Běh ověřoval API, nikoli kliknutí na nové ovládání v prohlížeči. Nepotvrzuje příčinu počátečního ticha, plynulost kratší než sekunda, dlouhodobý provoz, skutečné skladby, Windows 11 ani veřejné vysílání. Funkce zůstává experimentální a vyžaduje kontrolu zvuku v OBS.

[Navazující cílený běh 42006356036](https://github.com/LucasHefi/NewsRS/actions/runs/42006356036) v Chrome nainstalovaného prototypu vytvořil testovací scénu, zvolil průběžný zvuk, ověřil viditelné upozornění pro Windows a nepřítomnost linuxové volby FFmpegu, poté tlačítky spustil a zastavil most; stav obou akcí potvrdilo API. Tentýž běh samostatně zaznamenal syntetické stereo v izolovaném OBS: sledované úseky od 4. do 20. sekundy splnily kontrolu, úseky od 2. a 3. sekundy nikoli. Veřejné vysílání zůstalo vypnuté. Prohlížečové spuštění nebylo současně použito pro záznam v OBS; ten používal spuštění přes API. Dlouhodobý provoz, příčina počátečního ticha a Windows 11 zůstávají neověřené.

### Označený úvod skladby

V [cíleném běhu 42007089502](https://github.com/LucasHefi/NewsRS/actions/runs/42007089502) měl první syntetický soubor šestisekundový stereo úvod s jinými tóny než zbytek skladby. Záznam v izolovaném OBS začal před aktivací průběžného zdroje; položka playlistu se opakovala. V záznamu byly tóny úvodu rozpoznány v jednosekundových oknech začínajících ve 4.–10. sekundě a hlavní tóny v oknech začínajících v 10.–19. sekundě. Jedno okno tak splnilo obě podmínky, což může nastat na přechodu; nejde o přesné určení délky nebo hranic. Test současně zkontroloval playlist během přehrávání a samostatně ovládání mostu v prohlížeči. Veřejný stream byl vypnutý.

Výsledek prokazuje zachycení části označeného úvodu před hlavní částí v tomto konkrétním běhu. Nepotvrzuje přenos všech jeho vzorků ani vysvětlení počátečního ticha; není důkazem stejného chování jiných konfigurací, skutečných skladeb, Windows 11 nebo dlouhodobého provozu.

### Přeskočení skladby na Windows

Windows most nyní poskytuje zjištění aktuální přehrávané položky a příkaz pro její přeskočení přes soukromé zděděné procesní kanály. Příkaz je vázán na identifikátor konkrétního přehrávání a po nejisté odpovědi se automaticky neopakuje; ovládání živého VST3 zůstává na Windows nedostupné. [Windows Server běh 42008429523](https://github.com/LucasHefi/NewsRS/actions/runs/42008429523) během syntetického přehrávání ověřil přijetí přeskočení a odmítnutí opakovaného zastaralého požadavku. Předchozí [běh 42008206250](https://github.com/LucasHefi/NewsRS/actions/runs/42008206250) kvůli příliš krátkému testovacímu záznamu neprošel kontrolou dekódovaného audia; v opakování byla délka upravena.

[Cílený běh 42008728226](https://github.com/LucasHefi/NewsRS/actions/runs/42008728226) v prohlížeči nainstalovaného prototypu most spustil, připojil odděleného místního testovacího posluchače a tlačítkem odeslal přeskočení, které rozhraní potvrdilo jako přijaté; následně most zastavil. V témže běhu samostatný test zaznamenal označený syntetický úvod a další část v izolovaném OBS. Místně prošlo 47 souvisejících testů, 2 byly přeskočeny, a sestavení rozhraní prošlo.

Prohlížečový test nepoužil jako posluchače OBS a neověřoval slyšitelný přechod na další skutečnou skladbu. Kvůli vyrovnávacím pamětem může již načtený zvuk po přijetí příkazu ještě dohrát. Windows 11 a veřejné vysílání nebyly testovány; počáteční ticho a dlouhodobý provoz zůstávají otevřené.

[Cílený běh 42009495817](https://github.com/LucasHefi/NewsRS/actions/runs/42009495817) navíc v nainstalovaném prototypu připravil dvě syntetické stereo skladby s odlišnými tóny a s vypnutým veřejným streamem pořídil záznam v izolovaném OBS. Během první položky přes API přijal příkaz přeskočení a odmítl jeho zastarované opakování. V dekódovaném záznamu byly tóny úvodu první skladby rozpoznány v jednosekundových oknech začínajících ve 4.–10. sekundě, tóny její další části v oknech 10.–12. sekundy a tóny druhé skladby v oknech 12.–19. sekundy. Překryvové okno může obsahovat přechod; test neurčuje přesný okamžik ani latenci. Týž běh samostatně ověřil tlačítko přeskočení v prohlížeči s testovacím posluchačem.

Výsledek prokazuje přechod mezi konkrétními syntetickými signály po přijatém příkazu v tomto testu, nikoli bezvýpadkový přechod, přeskočení skutečné skladby nebo bezprostřední změnu u posluchače. Windows 11, dlouhodobý provoz a veřejné vysílání zůstávají neověřené.

### Nepravidelné ticho a odebrání schválení

V [běhu 42010300971](https://github.com/LucasHefi/NewsRS/actions/runs/42010300971) test odebral schválení právě přehrávané syntetické skladbě se zapnutým pravidlem přeskočení neplatné položky. Most následně hlásil přeskočení první položky a odesílání druhé, ale v kontrolovaných jednosekundových oknech začínajících ve 2.–19. sekundě záznamu OBS se tón druhé skladby nepotvrdil. Označený úvod první skladby byl rozpoznán v oknech 14.–19. sekundy. Pozdější část tohoto záznamu nebyla touto kontrolou vyhodnocena, takže nelze určit, zda druhá skladba zazněla později.

[Opakování 42011040266](https://github.com/LucasHefi/NewsRS/actions/runs/42011040266) s delším plánovaným záznamem selhalo již v úvodní kontrole před odebráním schválení: okna začínající ve 2.–19. sekundě byla převážně tichá, přestože most hlásil odesílání první položky a OBS přehrávání neztlumeného zdroje. Test odebrání schválení se proto v tomto běhu vůbec neprovedl. Příčina nebyla určena; dřívější úspěšný přechod po ručním přeskočení ani hlášený stav mostu neprokazují spolehlivý zvuk v OBS. Rozhraní nyní výslovně upozorňuje na ticho i po spuštění a doporučuje kontrolu zvuku před vysíláním i během něj. Windows most zůstává experimentální, bez ověření Windows 11 a veřejného vysílání.

[Cílené opakování 42011739318](https://github.com/LucasHefi/NewsRS/actions/runs/42011739318) prošlo úvodní kontrolou, ručním přeskočením i odebráním schválení. Po odebrání schválení a hlášeném přechodu byly v záznamu OBS rozpoznány tóny druhé syntetické skladby v oknech začínajících ve 13.–34. sekundě; první skladba byla před nimi zachycena v oknech 4.–13. sekundy. Zkouška samostatně ověřila ovládání v prohlížeči a veřejný stream zůstal vypnutý. Doplňková diagnostika přímého posluchače se provádí jen při selhání úvodní kontroly, a zde se proto nespustila. Tento úspěch nevysvětluje předchozí tichý záznam ani neprokazuje spolehlivý provoz; příčina a ověření na Windows 11 zůstávají otevřené.

V [diagnostickém běhu 42012779724](https://github.com/LucasHefi/NewsRS/actions/runs/42012779724) prošel úvodní tok přes jednorázový lokální měřicí prostředník. Z přibližně 783 kB dat odeslaných OBS vzniklo po dekódování přibližně 4,96 MB nenulového PCM; v záznamu OBS se současně potvrdily očekávané tóny úvodu i hlavní části. Samostatně prošly i kontroly ručního přeskočení a odebrání schválení. Měřicí prostředník může změnit časování a předchozí tichý záznam se zde nezopakoval; výsledek tedy neurčuje jeho příčinu. Celý běh přesto selhal následně při samostatném testu prohlížečového ovládání, protože se testovací posluchač nepřipojil. Příčina tohoto selhání není z dostupného záznamu určena; test nyní zaznamená návratový stav při dalším výskytu.

### Ukončení mostu a nové připojení

Při kontrole pořadí ukončování byla zjištěna možnost, že se interní Windows komunikační smyčka zastaví dříve, než přehrávací proces stihne uvolnit svůj zámek. To mohlo dočasně bránit novému připojení; není prokázáno, že šlo o příčinu selhání prohlížečového testu výše. Oprava ponechává obsluhu spojení v chodu až do odpojení procesu, včetně jeho úklidu. Lokálně prošlo 17 souvisejících testů.

[Běh 42013777717](https://github.com/LucasHefi/NewsRS/actions/runs/42013777717) v nainstalovaném prototypu přes prohlížeč spustil most, připojil testovacího posluchače, přijal přeskočení, most zastavil při otevřeném přehrávání a po novém spuštění bezprostředně úspěšně připojil posluchače znovu. Ve stejném běhu oddělené OBS zaznamenalo očekávaný syntetický zvuk i oba testované přechody. Jde o jeden běh Windows Serveru bez veřejného vysílání; není to důkaz chování při všech soubězích či na Windows 11.

Naopak [kontrolní běh původní verze 42013584366](https://github.com/LucasHefi/NewsRS/actions/runs/42013584366) po úspěšné úvodní kontrole selhal u ručního přeskočení: úvodní tón se v OBS objevil až v oknech 14.–19. sekundy a tón druhé položky se v kontrolovaných oknech nepotvrdil. K pozdější prohlížečové zkoušce se nedostal. Příčina proměnlivého zpoždění a dřívějšího ticha zůstává nevyřešená.

### Pozorování toku při přeskočení

[Cílený běh 42014652167](https://github.com/LucasHefi/NewsRS/actions/runs/42014652167) poprvé zachytil syntetický tok pomocí lokálního měřicího prostředníka také při ručním přeskočení. V dekódovaném toku byl úvodní tón první položky rozpoznán v oknech začínajících v 0.–5. sekundě a tón druhé položky v oknech 8.–19. sekundy; další úvod v oknech 20.–24. sekundy odpovídá opakování playlistu. V odděleně dekódovaném záznamu OBS byly první tóny rozpoznány v oknech 4.–10. sekundy a druhé v oknech 12.–19. sekundy. Časové osy toku a záznamu nejsou přesně sesynchronizované, proto jejich rozdíl není měřením latence. V tomto běhu prošly také odebrání schválení a nové připojení po zastavení; veřejný stream byl vypnutý.

Prostředník může změnit časování a dříve pozorované výrazné zpoždění se zde neopakovalo, takže jeho příčina zůstává neznámá. Diagnostika při dalším výskytu umožní rozlišit obsah zaznamenaný před OBS od obsahu jeho záznamu, ale sama neurčuje příčinu zpoždění.

[Běh 42015799535](https://github.com/LucasHefi/NewsRS/actions/runs/42015799535) prodloužil záznam po ručním přeskočení tak, aby mohl zachytit druhou položku i po 20. sekundě; přitom nadále vyžaduje její přítomnost již v původních sledovaných oknech 2.–19. sekundy. Druhý tón byl rozpoznán v oknech OBS 12.–24. sekundy a následující opakovaný úvod v oknech 24.–30. sekundy. Měřicí prostředník zachytil druhý tón v oknech 7.–19. sekundy dekódovaného toku; časové osy nejsou přesně sesynchronizované a prostředník může ovlivnit časování. Prošlo také odebrání schválení a opětovné připojení. Zpoždění z předchozích neúspěšných běhů se nezopakovalo ani nevysvětlilo; test nezahrnoval Windows 11 nebo veřejný stream.
