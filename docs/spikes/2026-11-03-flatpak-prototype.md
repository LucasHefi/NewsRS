# Místní Flatpak prototyp — 3. 11. 2026

Novější místní prototypy data/build/newsrs-prototype_20261103.10_x86_64.flatpak a data/build/newsrs-prototype_0.0.0~prototype20261103.11_amd64.deb obsahují předání schváleného textu do hudebního formuláře. Kontrolní součty a rozsah zkoušek jsou v [evidenci](evidence/2026-11-03-lyric-music-handoff.json); nejde o systémově instalované vydání.

Novější místní prototypy data/build/newsrs-prototype_20261103.9_x86_64.flatpak a data/build/newsrs-prototype_0.0.0~prototype20261103.10_amd64.deb obsahují předání vybrané zprávy do tvorby textu. Test obsahu a spuštění proběhl s dočasnými daty; [evidence a kontrolní součty](evidence/2026-11-03-article-text-handoff.json). Nejde o systémově instalované vydání.

Novější místní prototypy data/build/newsrs-prototype_20261103.8_x86_64.flatpak a data/build/newsrs-prototype_0.0.0~prototype20261103.9_amd64.deb obsahují přidání schválené skladby do playlistu přímo z knihovny. Kontrola obsahu a spuštění proběhla v odděleném prostředí s fiktivními daty; skutečná systémová instalace zůstává neověřená. Kontrolní součty a hranice zkoušek jsou v [evidenci](evidence/2026-11-03-library-playlist.json).

Novější lokální zkušební sestavy data/build/newsrs-prototype_20261103.7_x86_64.flatpak a data/build/newsrs-prototype_0.0.0~prototype20261103.8_amd64.deb přidávají nabídku [potvrzené aktualizace databáze se zálohou](2026-11-03-desktop-upgrade.md). Ověření proběhlo se starým balíkem a dočasnými daty, nikoliv se skutečnou instalací nebo uživatelskou databází. Kontrolní součty a omezení jsou v [evidenci](evidence/2026-11-03-desktop-upgrade.json).

Stejná dvojice v jedné oddělené zkoušce prošla také souběhem hudebního hostitelského GPU workeru a syntetického záznamu ve striktně izolovaném OBS. OBS zaznamenávalo vlastní testovací tón, nikoli generovanou skladbu, a používalo softwarové kódování. Podmínky a zbývající omezení jsou v [evidenci integrací](2026-11-02-integrace.md#newsrs-005-flatpak-hostitelský-gpu-worker-a-oddělený-obs-záznam--3-11-2026).

Prototyp také přes oddělený čtecí socket načetl stav skutečného izolovaného OBS. Šlo o API test v dočasné instalaci, bez desktopového ovládání, audia nebo změn OBS; služba běžela v izolovaném síťovém prostoru OBS. [Postup a omezení](2026-11-02-obs-broker.md#skutečný-obs-a-zabalený-newsrs-flatpak--3-11-2026).

Vedle toho prošla jednorázová [zkouška přímého čtecího API](2026-11-02-obs-stav.md#dílčí-ověření-přímého-čtení-z-flatpaku--3-11-2026) proti izolovanému OBS s využitím dočasného místního přenašeče. Nenahrazuje ověření běžné instalace nebo uživatelského OBS.

Předchozí lokální zkušební sestavy data/build/newsrs-prototype_20261103.6_x86_64.flatpak (11 246 472 B, SHA-256 7fd42b7b80206d8072219a945df5d7a9e21da3f06b465fb8b2edc6d41385d8af) a data/build/newsrs-prototype_0.0.0~prototype20261103.7_amd64.deb (11 543 668 B, SHA-256 21315830b9949598e0819222bde28823ea9d7dbbcf96c28532faf8fa978c5daf) obsahují výslovné opakování přerušené nebo neúspěšné hudební úlohy. Databázová revize 0025 vyžaduje před použitím existujících dat ověřenou zálohu a výslovnou migraci; balíky ji nespouštějí automaticky. Celý zkušební postup pád → obnova → ruční opakování → jediný zapsaný WAV na GPU je popsán v [evidenci](evidence/2026-11-03-music-retry.json). Skutečná instalace a OBS nejsou tímto ověřeny.

## Zotavení po pádu a novější balíky

Při další zkoušce s fiktivní úlohou zůstala po celou dobu spuštěná aplikace z Flatpaku včetně svého běžného procesu kontroly fronty. Test násilně ukončil výhradně vlastní hostitelský spouštěč během běhu vlastního enginu. Sledovaný engine skončil; po přibližně 31,32 s od ukončení hlásilo API aplikace úlohu jako přerušenou a hostitelský dohled jako nedostupný; nevznikl záznam skladby. Čas zahrnuje čekání na skutečné vypršení oprávnění, periodickou kontrolu a načtení výsledku. Neproběhlo automatické opakování. Jde o jeden scénář, nikoli záruku pro všechny pády či výpadek napájení. Model a engine byly připojené jen pro čtení; použité potvrzení podmínek modelu bylo pouze testovací.

Na Přehledu se záznam stavu označuje jako rozpracovaná úloha podle fronty, bez tvrzení, že proces právě běží. Při nedostupném externím dohledu fronta vysvětluje, že se stav může změnit až po kontrole. Zkušební prohlížeč ověřil obě zobrazení i následné „Přerušeno“; v této samostatné zkoušce se vypršení oprávnění pro rychlost uměle nastavilo do minulosti.

Aktuálnější místní balíky s tímto rozhraním jsou data/build/newsrs-prototype_20261103.4_x86_64.flatpak (11 246 400 B, SHA-256 ca345a6c3272026ee8b649c6f34586ed9c3f217e6da4748ece1f3adca461cdcd) a data/build/newsrs-prototype_0.0.0~prototype20261103.5_amd64.deb (11 542 126 B, SHA-256 0f5f374d22d6a399c222cb483cdb2e3d6218257501d1375d0a98d34c7ba3d16d). V obou se po rozbalení nebo dočasné instalaci ověřil kontrolní součet sestaveného rozhraní; GPU test zotavení používal předchozí dvojici balíků se stejným backendem. Skutečná instalace, OBS, stream, Windows a další scénáře obnovy zůstávají otevřené. [Evidence](evidence/2026-11-03-flatpak-recovery-ui.json).

## Novější prototyp s hostitelským spouštěčem

Novější místní Flatpak je data/build/newsrs-prototype_20261103.3_x86_64.flatpak (11 248 240 B, SHA-256 c4a70940ae2db6573c718cf55a87c53d70d42c5c0a3af05d6d4309e7f5b64b31). Související DEB je data/build/newsrs-prototype_0.0.0~prototype20261103.4_amd64.deb (11 542 260 B, SHA-256 2ac17fe4272bbeca1260cb42d037f9ed506c2be6d05eeeb3309fad5128256f71). Nenahrazují starší soubory a nejsou vydáním.

Flatpak nově deklaruje čtení pouze dvou konkrétních adresářů Local Recording Studio: sestaveného enginu YuE2 a jeho GGUF modelů. V oddělené instalaci s fiktivními soubory bylo možné oba číst, nikoli přepsat; sousední testovací soubory studia a OBS nebyly viditelné. Jde o ověření konkrétních cest, nikoli úplný bezpečnostní audit. Chybějící adresáře aplikace sama nevytváří a jiná umístění touto změnou zpřístupněna nejsou.

Novější DEB připravuje položku „NewsRS – hudební proces pro Flatpak“. Po jejím spuštění hostitelský dohled používá výchozí soukromou datovou složku Flatpaku; ta ve zkoušce odpovídala výchozí složce aplikace. Existující databázi nemigruje a chybějící nevytváří. Okno ukazuje, že dohled běží, a umožňuje jej ukončit; rozpracované generování se může přerušit. Nejde o automatické spouštění a obě položky vyžadují dosud neověřenou běžnou instalaci balíků. Pro test nebo jinou datovou složku lze hostitelskému příkazu výslovně předat absolutní cestu přes volbu --data-dir.

V dočasných datech oba nové balíky předaly fiktivní úlohu z Flatpaku přes takto spuštěný hostitelský dohled na GPU a načetly shodný WAV. Skutečné adresáře modelu a enginu se v GPU testu výslovně připojily pro čtení a test použil zvlášť zadanou datovou složku; výchozí oprávnění se ověřovala samostatně s fiktivními soubory. Ve dvou dalších zkouškách byl pouze vlastní spouštěč násilně ukončen během běhu vlastního enginu a sledovaný proces enginu skutečně skončil. Úloha v okamžiku kontroly stále vykazovala stav běhu; následné zotavení po vypršení oprávnění se v tomto testu neověřovalo. Skutečný prohlížeč, klikání v nabídce, OBS, stream a instalace na čistém systému zůstávají otevřené. [Evidence](evidence/2026-11-03-flatpak-companion.json).

## Předchozí sestava

Vznikl místní nepublikovaný balík NewsRS pro Linux x86_64 a existující runtime org.freedesktop.Platform 26.08. Soubor data/build/newsrs-prototype_20261103.1_x86_64.flatpak má 11 245 544 B a SHA-256 078ef3efc842a409201c7dc73b21034a19af8a89fb55605c0bed32d1ffa20a71. Identifikátor io.github.LucasHefi.NewsRS a větev prototype jsou pro tuto místní zkoušku; nejde o vydání ani rozhodnutí o konečném způsobu distribuce. Licence aplikace zůstává nerozhodnutá a prototyp se nemá dále šířit.

Sestavení používá [místní skript](../../tools/build_linux_flatpak.py), sestavené rozhraní, samostatný obrazový výstup (`npm --prefix frontend run build` a `npm --prefix frontend run build:visual`) a připravený offline wheelhouse s kontrolou hashů. V této zkoušce se již nainstalovaný Platform runtime používá i jako SDK, protože se nic nativně nekompiluje; není to ověřený finální sestavovací řetězec. Balík zahrnuje metadata závislostí a dostupné licenční texty, ale ne modely, engine ani uživatelská data. Síť je v oprávněních pro RSS a poskytovatele, dále Wayland, záložní X11 a sdílené IPC; přímé povolení GPU ani přístup k domovské složce balík nedeklaruje. Bezpečnost X11, portálů a oprávnění před vydáním vyžaduje další posouzení.

Balík používá výslovný režim externího hudebního procesu: sám na hostiteli žádný dohled neinstaluje ani nespouští. Rozhraní proto zobrazí jeho nepřítomnost, dokud se nespustí zvlášť. Cesty Local Recording Studio nejsou standardně Flatpaku přístupné; pro běžné použití je třeba vyřešit bezpečné zpřístupnění nebo správu souborů a instalaci hostitelského dohledu. Výchozí instalace, přenos oprávnění a běžný uživatelský postup ještě nejsou dokončeny.

Ve [zkoušce samotného balíku](../../tools/probes/flatpak_bundle_smoke.py) vznikla samostatná dočasná uživatelská instalace; její umístění se před spuštěním zkontrolovalo. S vlastními testovacími daty prošlo načtení rozhraní a API, odmítnutí cizího původu, indikace nepřítomného externího dohledu a uvolnění místního portu. Zvlášť se ověřilo uchování testovacího souboru ve výchozích aplikačních datech mezi dvěma spuštěními. Dialogy a prohlížeč se simulovaly; skutečná nabídka, portály a prohlížeč ověřeny nebyly. Test měnil jen svoji dočasnou instalaci, ne uživatelovu.

V [GPU zkoušce](../../tools/probes/flatpak_bundle_gpu.py) skutečné API z balíku zařadilo úlohu s fiktivním zdrojem a schváleným testovacím textem. Externí dohled spuštěný na hostiteli z odděleně rozbaleného DEB prototypu ji předal samostatnému YuE2 workeru na RTX 3070. Po dokončení se WAV načetl zpět přes API ve Flatpaku a jeho SHA-256 odpovídal souboru. Výstup měl 479 936 stereo snímků při 48 kHz; celá zkouška trvala 36,38 s. Konkrétní adresáře lokálního enginu a modelů byly pro test výslovně připojeny pouze pro čtení, GPU používal hostitelský worker, nikoli Flatpak. Zkušební potvrzení podmínek existovalo pouze v odstraněné testovací databázi a není uživatelovým souhlasem ani posouzením práv.

Neběželo OBS, fyzické audio ani živé vysílání. Nejde o ověření standardní instalace na čistém systému, automatického hostitelského procesu, běžného zpřístupnění modelů, delšího provozu ani Windows. NEWSRS-005 a NEWSRS-039 zůstávají otevřené. [Strojová evidence](evidence/2026-11-03-flatpak-prototype.json).

## Q5 a Q6 přes Flatpak a hostitelský worker — 3. 11. 2026

V oddělené instalaci Flatpaku `data/build/newsrs-prototype_20261103.48_x86_64.flatpak` se pomocí jeho API zařadila vždy jedna desetisekundová úloha s fiktivním textem. Externí dohled z rozbaleného DEB `data/build/newsrs-prototype_0.0.0~prototype20261103.50_amd64.deb` je předal hostitelskému workeru, který pro každou zvolenou variantu vytvořil nový WAV. API Flatpaku načetlo dokončenou skladbu a její SHA-256 souhlasil s hostitelským souborem. Výsledek měl pokaždé 479 936 stereo snímků při 48 kHz; dohled po zkoušce skončil. Q5 takto prošla dvakrát a Q6 jednou. Přesné součty balíků a jednotlivých výstupů jsou v evidenci [Q5](evidence/2026-11-03-flatpak-q5-gpu.json), [opakované Q5](evidence/2026-11-03-flatpak-q5-gpu-recheck.json) a [Q6](evidence/2026-11-03-flatpak-q6-gpu.json).

U opakované Q5 a Q6 test zjišťoval GPU paměť pouze pro vlastní proces enginu; jeho příslušnost k testovacímu dohledu byla před měřením ověřena a po dobu odečtu se hlídal stabilní identifikátor procesu. `nvidia-smi pmon` vykázal při vzorkování nejvýše 2 456 MB pro Q5 a 2 608 MB pro Q6; jde o nejvyšší **zachycené** hodnoty přidělené paměti, nikoli zaručené skutečné špičky nebo měření vytížení GPU. Engine ve výpisu uvedl `Vulkan0`. Testovací počítač hlásil NVIDIA GeForce RTX 3070 s ovladačem 595.99.02. Význam procesního údaje o paměti popisuje [dokumentace NVIDIA](https://docs.nvidia.com/deploy/nvidia-smi/index.html#process-monitoring).

Váhy Q5 a Q6 stáhla před zahájením testovací sonda do dočasných dat a ověřila je proti připnutým součtům; VAE zkopírovala z místní instalace. Flatpak měl síť v této zkoušce vypnutou a potřebné složky mu byly výslovně připojeny. Potvrzení podmínek existovalo pouze v testovací databázi a všechny testovací kopie byly po dokončení odstraněny. GPU používal hostitelský worker, nikoli samotný Flatpak. Neproběhla běžná instalace, spuštění OBS, poslech ani živé vysílání; zkouška neověřuje dlouhý provoz, současnou zátěž OBS, jiné počítače či Windows. Úkoly NEWSRS-005, 021 a 046 zůstávají otevřené.


## HLS v oddělené instalaci Flatpaku — 3. 11. 2026

Nový místní prototyp `data/build/newsrs-prototype_20261103.26_x86_64.flatpak` (SHA-256 `1648714e4e5f630cf8ba8f886d7d1bd8f22a72e5685b5e3e1f653ca7e197fe5c`) opravuje výběr FFmpegu z runtime uvnitř NewsRS Flatpaku. Související DEB je `data/build/newsrs-prototype_20261103.28_amd64.deb` (SHA-256 `1cf8e0b984d241537402718af0b4eb50d805519d451bdb49c627da697fd5a7eb`). Balíky nebyly uživateli systémově instalovány ani vydány.

Zabalený backend se syntetickým stereo zvukem vytvořil HLS segment. Samostatný klient v prostředí OBS Flatpaku jej při výslovně sdílené síti dekódoval, při oddělené síti nedosáhl na server a po odvolání schválení další požadavky neprošly. Klient nebyl OBS; běžné přehrávání OBS, skutečná instalace, zařízení a stream zůstávají neověřené. Podrobnosti a omezení jsou v [evidenci](evidence/2026-11-03-flatpak-hls.json) a [popisu audio mostu](2026-11-02-agent-audio-api.md). NEWSRS-005 a NEWSRS-039 zůstávají OPEN.


## HLS z Flatpaku v izolovaném OBS — 3. 11. 2026

Místní balíky s upozorněním na zjištěný problém jsou `data/build/newsrs-prototype_20261103.27_x86_64.flatpak` (SHA-256 `a7dc9b8f074d22c07d30cafef647efff881e3a3ff96dc58d62380e65fa5c8943`) a `data/build/newsrs-prototype_20261103.29_amd64.deb` (SHA-256 `c57ce17c9e546fa35b36138c0b4ce7aa1817dfe51150950344296589f947a76d`). Kontrola spuštění použila dočasné prostředí a simulované dialogy i prohlížeč; sestavené rozhraní s upozorněním bylo zvlášť prohlédnuto se syntetickými daty. Balíky nejsou vydáním ani systémovou instalací.

Zabalený backend Flatpaku předal syntetické stereo skutečnému OBS v samostatném ručně sestaveném sandboxu se společnou soukromou sítí; záznam potvrdil oba kanály. V původním postupu se OBS nepodařilo řádně ukončit a bylo vynuceně ukončeno; test ale nečekal na potvrzení dokončení nahrávání. Následné opakování po této opravě je popsáno níže. [Evidence](evidence/2026-11-03-flatpak-obs-hls.json).


## Opravené ověření ukončení — 3. 11. 2026

Nové místní balíky jsou `data/build/newsrs-prototype_20261103.28_x86_64.flatpak` (SHA-256 `adf48b8d05f9938a1665de790d4e7f3b10ca18cb6e0791cc777f7c02ee4c4090`) a `data/build/newsrs-prototype_20261103.30_amd64.deb` (SHA-256 `53afa90336061b7e3fd307572fe598bd947d134a0563f0b8b8132a0075367486`). Po doplnění čekání na neaktivní záznam proběhl dvakrát nezávisle syntetický přenos HLS z baleného backendu do ručně izolovaného OBS: stereo bylo zaznamenáno a OBS se pokaždé ukončilo s kódem 0. Předchozí podezření na chybu HLS se tímto neprokázalo. [Evidence](evidence/2026-11-03-obs-hls-shutdown-recheck.json). Běžné spuštění aplikací, zařízení a vysílání zůstávají otevřené.

## 2026-11-04 — aktuální prototyp a fronta v prohlížeči

Nový neinstalovaný Flatpak `data/build/newsrs-prototype_20261104.6_x86_64.flatpak` (SHA-256 `f4d33bd0ebcc0cba76f53e1b6a10ffdd0ecfd9d37f49ebf9d6fedd44978f22fc`) byl sestaven offline z místního wheelhouse. V dočasné uživatelské instalaci prošlo spuštění, kontrola otisků rozhraní a vybraných zdrojů modelové části, zachování testovacích dat i ukončení místního portu. Desktopové dialogy a otevření prohlížeče spouštěčem byly simulované.

Samostatný skutečný prohlížeč pak použil backend i rozhraní tohoto běžícího Flatpaku a dočasnou databázi s fiktivními úlohami. Ověřil starší čekající úlohu za první stránkou historie, filtr, zrušení a odstranění zastaralého stavu při simulovaném výpadku a jeho obnovení. Flatpak byl v externím režimu workeru, žádný model neběžel. Test odmítnutí a potvrzení převodu 0036 → 0039 ověřil také předchozí zálohu a zachování syntetického zdroje. [Evidence](evidence/2026-11-04-packaging-queue.json).

Nešlo o běžnou instalaci, skutečný launcher prohlížeče, GPU, OBS, reálný stream nebo Windows. Licence aplikace je stále nerozhodnutá; NEWSRS-005 a 039 zůstávají OPEN.

Doplnění 2026-11-04: novější neinstalovaný Flatpak `.7` prošel ve vlastní dočasné instalaci testem výběru VST2 zdroje ve skutečném prohlížeči a odděleném OBS s načteným testovacím LSP pluginem. [Evidence a otisk](evidence/2026-11-04-packaged-vst-sources.json); test nepoužil běžný OBS profil, fyzické audio, stream ani Windows.

## 2026-11-04 — hudba z rozhraní Flatpaku přes externí GPU proces

Ve dvou navazujících úspěšných bězích skutečný prohlížeč otevřel rozhraní a backend z dočasně nainstalovaného Flatpaku `.25`, vybral předem připravený schválený fiktivní text a zařadil 10s úlohu s osmi kroky a seedem 42. Samostatný hudební dohled z rozbaleného DEB `.25` ji předal místnímu YuE2 Q8 na RTX 3070; log enginu oznámil `Vulkan0` a vzorky zachytily paměť vlastního procesu GPU. V obou bězích vznikl totožný stereo WAV: 479 936 snímků při 48 kHz (9,9987 s). API Flatpaku vrátilo zvuk se shodným SHA-256 jako vytvořený soubor. Prohlížeč poté fiktivní návrh schválil; v druhém běhu navíc celý WAV dekódoval do nenulových vzorků bez přehrávání přes reproduktory. **Oprava:** Původní tvrzení o přidání do playlistu tyto běhy neprokázaly, protože sonda předčasně vyhodnotila asynchronní kontrolu a mohla přerušit požadavek při zavření prohlížeče. Opravená sonda nově čeká na odpověď a nezávisle kontroluje uložený stav.

První pokus před těmito dvěma běhy sice vytvořil skladbu, ale sonda skončila chybou, protože prohlížeč stihl skladbu schválit před kontrolou jejího stavu návrhu. Pořadí kontrol bylo v sondě opraveno. Zjištění nejsou poslechovým hodnocením ani zárukou pro jiné vstupy a konfigurace. Vzorkování paměti nemusí zachytit špičku. Potvrzení podmínek modelu existovalo jen v odstraněné testovací databázi; není uživatelským souhlasem ani posouzením práv. Flatpak GPU nepoužíval přímo: výpočet běžel ve zvlášť spuštěném procesu hostitele. Pro připojení prohlížeče sdílel zkušební UI server hostitelskou síť a naslouchal na loopbacku; sonda neprováděla skutečný síťový RSS požadavek. Neověřovala běžný desktopový spouštěč, čistou systémovou instalaci, fyzický zvuk, OBS, stream ani Windows. NEWSRS-005 a 019 zůstávají OPEN. [Výsledky, otisky a rozsah](evidence/2026-11-04-flatpak-music-gpu-browser.json).

V následném běhu s opravenou kontrolou prohlížeč nad dočasným Flatpakem `.32` předal syntetický text externímu hostitelskému YuE2, dekódoval vzniklé audio, schválil skladbu a počkal na odpověď uložení do playlistu. Rodičovská sonda nezávisle načetla uložený playlist a schválenou skladbu v něm ověřila. Engine ohlásil Vulkan0; paměť GPU se v tomto konkrétním běhu samostatně nevzorkovala. Bez fyzického audia, OBS, skutečného vysílání a rozhodnutí o právech. [Nová evidence](evidence/2026-11-04-flatpak-yue-playlist-verified.json).

## 6. 11. 2026 — návod ke spuštění doprovodného procesu v aplikaci

Hudební obrazovka při běhu ve Flatpaku a nedostupném nebo neověřeném externím dohledu vysvětluje, kde v nabídce aplikací hledat doprovodný hudební proces, pokud je jeho balíček nainstalován. Připomíná shodu aktuální datové složky a kontrolu, zda proces již neběží. Backend pro toto zobrazení poskytuje údaj o běhu ve Flatpaku; v jiném prostředí se pokyn nezobrazuje. Úloha se nepředstírá jako běžící a samotný dohled se tím nespouští.

Prošlo 21 testů stavů a spouštěče, sestavení rozhraní a prohlížečový test nad zdrojovou verzí s dočasnými daty a simulovaným stavem Flatpaku. V této zkoušce nebyla provedena systémová instalace ani skutečné spuštění doprovodného procesu, GPU nebo modelu. NEWSRS-005 a 039 zůstávají otevřené.
