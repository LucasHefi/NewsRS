# Místní DEB prototyp — 3. 11. 2026

Novější místní sestava 0.0.0~prototype20261103.11 obsahuje předání schváleného textu do hudebního formuláře. Kontrolní součet a zkoušky jsou v [evidenci](evidence/2026-11-03-lyric-music-handoff.json); systémová instalace neproběhla.

Novější místní sestava 0.0.0~prototype20261103.10 obsahuje předání vybrané zprávy do tvorby textu. Kontrolní součet a rozsah zkoušek jsou v [evidenci](evidence/2026-11-03-article-text-handoff.json); nejde o systémově instalované vydání.

Novější místní sestava 0.0.0~prototype20261103.9 obsahuje přidání schválené skladby do playlistu z knihovny; kontrolní součet a rozsah zkoušek jsou v [evidenci](evidence/2026-11-03-library-playlist.json). Nejde o systémově instalované vydání.

Předchozí místní sestava 0.0.0~prototype20261103.8 nabízí [potvrzenou aktualizaci podporované starší databáze se zálohou](2026-11-03-desktop-upgrade.md). V oddělené zkoušce se starou revizí zachovala fiktivní data; systémová instalace, skutečné ovládání dialogů a převod uživatelských dat se netestovaly.

Novější sestava 0.0.0~prototype20261103.7 obsahuje výslovné opakování hudebních úloh a databázovou revizi 0025. Před převodem existujících dat je nutné ověřit zálohu a migraci spustit výslovně. Aktuální kontrolní součet balíku a zkouška návaznosti s Flatpakem jsou v [evidenci](evidence/2026-11-03-music-retry.json); systémová instalace zatím neproběhla.

Novější sestava 0.0.0~prototype20261103.4 navíc obsahuje položku „NewsRS – hudební proces pro Flatpak“. V odděleném prostředí prošlo její spuštění z rozbaleného DEB, práce s testovací databází, přijetí úlohy z Flatpak prototypu a ukončení dohledu; skutečná instalace položky do nabídky zatím ověřena nebyla. Podrobnosti jsou v [popisu Flatpak prototypu](2026-11-03-flatpak-prototype.md).

Sestava 0.0.0~prototype20261103.3 je novější lokální prototyp v data/build/newsrs-prototype_0.0.0~prototype20261103.3_amd64.deb (11 542 462 B, SHA-256 117db97e11f2173c5f5460bcdcbbefee3e61f6fea835e93f124c07971b65563c). Přidává položku „NewsRS (prototyp)“ do nabídky aplikací a závislosti Zenity a xdg-utils. Je to nadále webové rozhraní v externím prohlížeči, nikoli hotový Tauri shell nebo vydání. Starší balíky zůstávají zachované. [Evidence desktopového spuštění](evidence/2026-11-03-deb-desktop.json).

Při prvním spuštění položky se zobrazí dotaz na vytvoření místní databáze; zamítnutí databázi nevytvoří. Nová databáze vzniká nejprve v dočasném adresáři a na cílové místo se umístí pouze tehdy, pokud tam mezitím nevznikl jiný soubor. Existující databáze se při spuštění bez potvrzení nemigruje. Kontrola revize sama není kontrolou integrity databáze. Spouštěč zabraňuje souběhu dvou desktopových instancí nad stejným datovým adresářem; vývojový příkaz serve ve starších sestavách tento zámek nepoužívá, aktuální linuxová verze jej sdílí.

Služba se váže pouze na vlastní náhodně přidělený místní port a prohlížeč otevírá teprve po úspěšném spuštění. Zobrazený dialog slouží k ukončení služby; běžící generování hudby může pokračovat samostatně a stream OBS se tím automaticky nezastaví. Při zkoušce rozbaleného balíku se prohlížeč i uživatelské odpovědi simulovaly, položka nabídky se validovala bez systémové instalace a ověřilo se vytvoření, zamítnutí, staré schéma, dvojí spuštění i zavření portu. Skutečné dialogy Zenity se samostatně otevřely v odděleném Xvfb a po časovém limitu ukončily; kliknutí, skutečný prohlížeč a instalovaná nabídka zatím ověřeny nebyly. Jde o lokální službu bez přihlášení a TLS; ostatní místní procesy stejného počítače ji mohou oslovit.

Vznikl experimentální balík `newsrs-prototype` pro Ubuntu 26.04 amd64 s Pythonem 3.14. Obsahuje backend, sestavené webové rozhraní a 46 uzamčených balíčků Pythonu. Modely, hudební engine a uživatelská data neobsahuje. Spouštěč nabízí výslovné `init` pro databázové migrace a `serve` pro místní rozhraní a API na 127.0.0.1:18765; migrace se při spuštění serveru neprovádějí. V sestavení jsou lock soubory, metadata a licenční soubory pythonových balíčků a licence čtyř frontendových knihoven. Tento soupis **není dokončeným právním posouzením** a licence aplikace zůstává nerozhodnutá; prototyp není vydání určené k distribuci.

Balík je k dispozici lokálně v `data/build/newsrs-prototype_0.0.0~prototype20261103_amd64.deb`; soubor je ignorován Gitem a není publikován. Jeho kontrolní součet, velikost a výsledky jsou ve [strojové evidenci](evidence/2026-11-03-deb-prototype.json). Verze je označení testovacího balíku, nikoli verze vydané aplikace. Řádek Maintainer používá záměrný nefunkční kontakt `@invalid`, který je před vydáním nutné nahradit.

## Aktualizovaný místní balík

Novější sestava `0.0.0~prototype20261103.1` je lokálně v `data/build/newsrs-prototype_0.0.0~prototype20261103.1_amd64.deb` (11 538 854 B, SHA-256 `fcc7ceca9d6d30f978b024abf6aa858e982512f1934f4efb1ffd65d8578a425e`). Obsahuje pozdější opravy rozhraní, skutečnou délku dokončené hudební úlohy a experimentální volbu FFmpegu z nainstalovaného freedesktop runtime 26.08. Starší soubor zůstává zachovaný; verze ani jeden z balíků nejsou vydáním. Obsah vznikl z aktuálního backendu, sestaveného frontendu a stejného lokálního wheelhouse s ověřenými hashy. [Evidence aktualizace](evidence/2026-11-03-deb-prototype-update.json).

Po rozbalení nového archivu do dočasné složky se načetlo jeho webové rozhraní a JavaScript obsahoval novou volbu FFmpegu. V oddělené databázi prošlo vytvoření fiktivní zprávy a syntetické stereo skladby, schválení a předání do místního HLS mostu s tímto převodníkem; zvuk šel dekódovat, po zamítnutí zprávy nové požadavky skončily stavem 409 a po ukončení zmizel dočasný spouštěč i port. V samostatné zkoušce jiná fiktivní úloha spustila skutečný YuE2 worker na GPU, který vytvořil platný WAV a zpřístupnil ho v knihovně. Obě zkoušky používaly jen dočasná data; potvrzení licence modelu bylo testovacím záznamem, nikoli rozhodnutím uživatele. Syntetické audio v testu mostu nebylo výstupem souběžného GPU testu a neproběhlo OBS ani vysílání.

Ve vlastní uživatelské a souborové izolaci se pomocí `dpkg --unpack` rozbalila starší verze, nahradila novější a balík se následně odebral; umělý soubor uživatelských dat zůstal zachovaný. První pokus selhal kvůli chybějícímu `/usr/sbin` v dočasném PATH, opravená sonda prošla. Balíky se nekonfigurovaly ani neinstalovaly do skutečného systému; nejde o úplný test instalace, upgradu či odinstalace. Windows, Ubuntu 24.04, produkční Flatpak, OBS/VST s balíkem a kompletní licence zůstávají neověřené. NEWSRS-008 a 039 zůstávají OPEN.

## Ověření

- Balík se rozbalil do dočasné složky, spustil pod systémovým Pythonem s oddělenou databází a v prohlížeči načetl 30 veřejných zpráv z ČT24. Jeden zkušební výběr se zachoval po ukončení a opětovném spuštění. Konečný archiv obsahuje stejné běhové soubory jako takto zkoušený build; jeho vlastní rozbalení s novou databází vrátilo také HTTP 200 pro UI a health API. Tyto zkoušky proběhly na jediném počítači.
- Všechny distribuční metadata pythonových závislostí obsahovaly licenční soubor; základní kontrola jejich výchozích závislostí nenašla chybějící verze. Importy API, dohledu a MCP prošly i bez systémových site-packages. To není kontrola všech volitelných závislostí, licenčních povinností ani funkčnosti každé integrace.
- Sestavení odmítlo upravený wheel, jehož otisk neodpovídal lock souboru, a nevytvořilo výstup. Automatické testy pokrývají také nepřepsání existujícího balíku, odmítnutí symbolického odkazu a nepodporovaného systému a požadavek výslovného příkazu spouštěče.
- `dpkg --unpack` a následné `--remove` proběhly v odděleném uživatelském a souborovém prostoru na prázdném dočasném kořeni; umělý soubor uživatelských dat po odebrání zůstal. Balík nemá maintainer skripty. První neprivilegovaný pokus bez tohoto prostoru skončil chybou nastavení vlastníka a nemohl otevřít výchozí systémový log; při odděleném pokusu byl log umístěn do testovacího kořene. Nebyla provedena konfigurace balíku ani skutečná systémová instalace.
- Dva nezávislé běhy s rozbaleným konečným archivem vytvořily nad fiktivní zprávou a ručním textem hudební úlohu přes balíkové API. API skutečně spustilo oddělený worker, který použil existující lokální YuE2 Q8, Vulkan a RTX 3070 a skončil úspěšně. Návrh v knihovně odkazoval na správnou revizi textu; audio stažené přes API odpovídalo souboru. Oba desetisekundové WAV měly shodný SHA-256, 479 936 stereo snímků při 48 kHz / 16 bit a průchody od zadání po kontrolu trvaly 28,80 a 28,71 s. Výstupy i databáze byly dočasné a odstraněny, metadata původních souborů modelu a enginu zůstala při testu stejná. [Evidence a podmínky](evidence/2026-11-03-deb-yue2.json); [spouštěcí test](../../tools/probes/deb_yue2_smoke.py) vyžaduje výslovné zapnutí GPU a kontrolní součet archivu.

Potvrzení licence modelu bylo pouze testovacím záznamem v zahazovací databázi; není souhlasem uživatele ani doložením práv. Měření nehodnotilo srozumitelnost zpěvu ani nezaručuje opakovatelnost mimo tuto sestavu.

### Opakování testů fronty a workeru

V omezeném prostředí se test zastavil už při prvním požadavku testovacího klienta; diagnostika po 12 sekundách ukázala hlavní vlákno čekající na odpověď asynchronní smyčky a její vlákno čekající v `select`. Při zopakování na stejném počítači mimo toto omezené prostředí prošla celá vybraná sada 51 testů (`test_job_queue.py`, `test_music_watch.py`, `test_music_watch_status.py`, `test_yue_worker.py` a `test_deb_yue2_probe.py`) za 6,93 s. Také přesně původní sada 14 testů prošla za 2,21 s. Jde o rozdílné chování dvou prostředí; přesný mechanismus zablokování ani pokrytí všech způsobů pádu tím nejsou doloženy. Testy používaly dočasná data; úspěch se týká dané verze a stroje.

Stále chybí desktopový shell, čistá instalace a konfigurace, upgrade, skutečná odinstalace na podporovaném systému, ověření balíku na Ubuntu 24.04 a Windows, Flatpak a test OBS/VST s balíkem. Také kompletní kontrola licencí a původu zdrojů, dostupnosti nativních knihoven na jiných instalacích a zálohování před migrací zůstávají otevřené. NEWSRS-008 a 039 jsou OPEN.

## Sestavení prototypu

Na výše uvedené sestavě připravte vývojové závislosti podle README, sestavte frontend a **výslovně** stáhněte odpovídající wheel soubory, například:

```sh
npm --prefix frontend run build
npm --prefix frontend run build:visual
mkdir -p data/wheelhouse data/build
.venv/bin/python -m pip --isolated download --require-hashes --only-binary=:all: \
  --index-url https://pypi.org/simple --dest data/wheelhouse -r backend/requirements.txt
.venv/bin/python tools/build_linux_deb.py --wheelhouse data/wheelhouse \
  --version 0.0.0~prototype20261103.1 --output data/build/newsrs-prototype_0.0.0~prototype20261103.1_rebuild.deb
```

Sestavovací krok používá `--no-index`, vyžaduje přesné kontrolní součty, pouze wheel balíčky a nový výstupní soubor; existující nepřepíše. [Pip popisuje kontrolu hashů a omezení na binární balíčky](https://pip.pypa.io/en/stable/topics/secure-installs/); [dpkg-deb](https://manpages.debian.org/testing/dpkg/dpkg-deb.1.en.html) kontroluje metadata při sestavení archivu. Kontroly neprokazují původ ani bezpečnost všech vstupů. Frontend se bere z místního `frontend/dist` a jeho lock i licence ze současné instalace závislostí; sestavení proto zatím není nezávisle reprodukovatelným release buildem.

## 2026-11-04 — výslovné verze a ověření aktuální fronty

Sestavovací skript DEB dříve používal pevnou verzi `0.0.0~prototype20261103.42`, takže novější prototypy měly v metadatech shodnou starou verzi bez ohledu na jméno souboru. Nyní je povinný parametr `--version` ve tvaru `0.0.0~prototypeRRRRMMDD.N`; neplatné datum, prázdné číslo, nulu a další nepovolený obsah odmítne před sestavením. Každému novému sestavení je třeba přidělit dosud nepoužitou vyšší verzi; samotný skript nezná všechny předchozí balíky a její jedinečnost nezaručuje. Ukázka příkazu výše používá historickou verzi. Nejde o mechanismus verzování finálního vydání.

Neinstalovaný místní DEB `data/build/newsrs-prototype_20261104.6_amd64.deb` má v metadatech verzi `0.0.0~prototype20261104.6` a SHA-256 `bb983a2df9a663cfa54914563d9d4f636fd41f0704296ea1be7d3b22c76a1224`. V dočasném izolovaném kořeni nástroj `dpkg` rozbalil starší prototyp (jehož skutečná verze byla stále `.20261103.42`), nahradil jej novým a odstranil; syntetická datová značka zůstala. Balíky nebyly konfigurovány. Nad rozbaleným DEB prošlo základní spuštění, kontrola souborů rozhraní a backendu, a zvlášť prohlížečový test nové fronty se starší čekající úlohou, filtrem, zrušením a reakcí na výpadek. Spuštění workeru v prohlížeči bylo simulováno.

Na oddělených datech prošlo také odmítnutí a potvrzení aktualizace databáze 0036 → 0039, vznik a stažení předchozí zálohy a zachování syntetického RSS zdroje; dialogy byly simulované. Stejné ověření databáze prošlo také v prototypu Flatpak. [Společná evidence](evidence/2026-11-04-packaging-queue.json) uvádí otisky a rozsah jednotlivých testů. Neproběhla běžná systémová instalace ani konfigurace, test se skutečným OBS, GPU či účty nebo Windows. Prototypy nejsou finální vydání a licence aplikace zůstává nerozhodnutá; NEWSRS-039 je OPEN.

Doplnění 2026-11-04: aktuálnější neinstalovaný DEB `.7` s verzí `0.0.0~prototype20261104.7` prošel základním spuštěním a prohlížečovým testem výběru VST2 zdroje se simulovaným OBS. [Evidence a otisk](evidence/2026-11-04-packaged-vst-sources.json); systémová instalace, zvuk a Windows nejsou ověřeny.
## 6. 11. 2026 — místní prototyp z revize 21a9420

Ze zdrojové revize `21a9420ff53a47c45b240e5a8607125d9fbc0995` vznikl místní DEB `data/build/newsrs-prototype_20261106.7_amd64.deb`, verze `0.0.0~prototype20261106.7`, SHA-256 `e8844f524a0c943c99f86a7f54d5f497373c978a3a7b0fe85ca1521e9943b261`. Ověření rozbaleného prototypu s dočasnými daty potvrdilo shodu rozhraní, agentního API a MCP se zdroji, vytvoření databáze po potvrzení, odmítnutí cizího původu a druhé instance a uzavření portu při ukončení. Dialogy byly simulované; skutečný prohlížeč se tímto DEB během nezkoušel. Simulace `apt` navrhla aktualizaci již nainstalované verze `0.0.0~prototype20261104.78`; žádná instalace ani aktualizace neproběhla. [Evidence](evidence/2026-11-06-current-packages-7.json).

Jde o místní vývojový prototyp, nikoli vydání; skutečná aktualizace, migrace existujících uživatelských dat, grafický instalátor, podporované systémy a licenční podmínky nebyly tímto během ověřeny. NEWSRS-039 zůstává otevřený.

6. 11. 2026: Ze zdrojové revize `05ecdfa` vznikl místní neinstalovaný `data/build/newsrs-prototype_20261106.8_amd64.deb`. Rozbalený prototyp prošel základním testem s dočasnými daty a simulovanými dialogy, včetně shody UI, agentního API a MCP. Skutečná systémová instalace ani prohlížeč v tomto běhu ověřeny nebyly. [Evidence](evidence/2026-11-06-current-packages-8.json).

### 6. 11. 2026 — prototyp DEB `.10` a hudební fronta

Z aplikační revize `6787ec6` vznikl místní neinstalovaný balík `data/build/newsrs-prototype_20261106.10_amd64.deb`, verze `0.0.0~prototype20261106.10`, SHA-256 `015f927c882fc0b5f6a6281a553745b570fe9f011be922227bf658a34c41de64`. Rozbalený prototyp s dočasnými daty prošel základním spuštěním se shodným otiskem rozhraní, kontrolou odmítnutí cizího původu a druhé instance i ukončení portu. Dialogy spouštěče byly simulované. Samostatná prohlížečová zkouška použila zabalený backend i rozhraní a syntetickou frontu: prošla filtrováním, zrušením, chybou při neplatné položce odpovědi a zotavením. Spuštění workeru bylo simulováno a model neběžel. Nešlo o systémovou instalaci, migraci existujících dat, GPU, OBS, Windows ani veřejné vysílání. [Evidence](evidence/2026-11-06-deb-10-queue.json); NEWSRS-039 zůstává OPEN.

### 6. 11. 2026 — prototyp `.11`
Z revize `e284650` vznikl offline neinstalovaný `data/build/newsrs-prototype_20261106.11_amd64.deb`, SHA-256 `ad0a7bedf97c0162c107f8846efcde298cdbbee9ba10ac987d60d43665d849c7`. Rozbalený balík s dočasnými daty prošel základním spuštěním a shodou UI; zdroje `prompts.py` a `opml_api.py` odpovídaly zdrojové revizi. Dialogy byly simulované. Tato zkouška neověřila běžnou instalaci, prohlížeč, migraci uživatelských dat, GPU, OBS ani Windows. [Evidence obou balíků](evidence/2026-11-06-current-packages-11.json); NEWSRS-039 OPEN.

### 6. 11. 2026 — prototyp `.12` a poslední úpravy

Z revize `17b52e3` vznikl offline neinstalovaný [DEB](../../data/build/newsrs-prototype_20261106.12_amd64.deb), verze `0.0.0~prototype20261106.12`, SHA-256 `ca3e7a9049ff73b86bf901901599447a7a2b1d11d5c95571a4b5853d30fa122f`. Rozbalený balík prošel základním spuštěním, shodou UI, vytvořením testovací databáze, odmítnutím cizího původu a další instance a uzavřením portu; dialogy byly simulované. Prohlížečové zkoušky s dočasnými daty a zabaleným backendem i UI ověřily aktualizaci ukázkového pluginu a následné izolované generování, vyhledávání zpráv včetně zrušení a limitu a obnovu scény při ztrátě odpovědi. Zdroje registru pluginů a obrazových médií měly shodné otisky s revizí. Nešlo o systémovou instalaci, migraci skutečných dat, GPU, OBS, Windows nebo vysílání. NEWSRS-039 zůstává OPEN.
### 6. 11. 2026 — místní balíky s historií průběžného zvuku

Ze zdrojové revize `c5c81eb` vznikly offline neinstalované prototypy [DEB](../../data/build/newsrs-prototype_20261106.17_amd64.deb) (SHA-256 `c0a7b8bfb0d9b588b8b67ee705d61bab9406f1be4ca09600d6862efbbaa216f0`) a [Flatpak](../../data/build/newsrs-prototype_20261106.17_x86_64.flatpak) (SHA-256 `c20cda912da8b52befcc6709507fef0017287b2ce0c1e5b58cf1af7997744cb3`). Modelové soubory ani enginy nejsou součástí balíků; nejde o vydání ani schválení šíření.

V dočasných datech oba prototypy odmítly převod databáze `0049` po zamítnutí dialogu a po potvrzení ji převedly na `0050`, zachovaly syntetický zdroj a vytvořily dostupnou zálohu předchozí verze. Záloha šla stáhnout a přes API obnovit do nové oddělené složky; v obnovené databázi zůstal zdroj a historie zvuku vznikla prázdná. Skutečný prohlížeč v obou případech načetl historii se stavem zastaveného mostu. Dialogy spouštěče a volba výchozího prohlížeče byly simulované. První běh označil použitý prohlížeč v souhrnu chybně jako nepoužitý; sonda byla opravena a celá zkouška zopakována úspěšně. Dvacet kontrol sestavení a pojistek sond prošlo. [Evidence](evidence/2026-11-06-packaged-live-history-upgrade.json).

Nešlo o systémovou instalaci, převod uživatelských dat, přepnutí aplikace na obnovenou složku, GPU, OBS, Windows ani veřejné vysílání. NEWSRS-034 a 039 zůstávají OPEN.
