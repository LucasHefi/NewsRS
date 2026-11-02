# NewsRS

Interní projekt aplikace, která převádí vybrané RSS zprávy do písní, playlistu a audiovizuálního streamu. Plán zahrnuje Linux (DEB a Flatpak), Windows, vzdálenou webovou správu, API a MCP.

Projekt je ve vývoji. Místní základ obsahuje backend, databázi, český Přehled, správu a načítání RSS/Atom zpráv, jejich výběr, ruční texty, správu verzovaných promptů a experimentální tvorbu textu místním modelem a připojení poskytovatelů OpenAI a Anthropic. Experimentální místní generování YuE2 a poslech návrhů jsou dostupné na úzce ověřené linuxové sestavě; playlist lze ručně sestavit a experimentálně přehrát v prohlížeči. Obrazovka Stream nabízí místní návrhy kvality a experimentální jednorázové čtení stavu OBS; skutečné vysílání zatím dostupné není. Kanonické požadavky, roadmapa, rešerše a úkoly jsou v Obsidianu v `Projects/NEWSRS-NewsRS/Project.md`. Technické pokusy a jejich hranice jsou v [evidenci integrací](docs/spikes/2026-11-02-integrace.md).

Licence projektu zatím nebyla určena. Licence použitých nástrojů, modelů a dalších externích materiálů se posuzují samostatně.

## Místní vývoj na Linuxu

Ověřeno na Ubuntu 26.04.1, Pythonu 3.14 a Node.js 22. Jde o vývojové spuštění, nikoli o instalátor nebo ověření Windows. V kořeni projektu vytvořte prostředí a nainstalujte uzamčené závislosti:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install --require-hashes -r backend/requirements-dev.txt
npm --prefix frontend ci
```

V prvním terminálu spusťte backend a ve druhém rozhraní:

```sh
cd backend
../.venv/bin/python -m newsrs.migrate
../.venv/bin/python -m uvicorn newsrs.main:app --host 127.0.0.1 --port 18765
```

```sh
cd frontend
npm run dev
```

Otevřete adresu `http://127.0.0.1:5173/`. Migrace vytvoří SQLite databázi ve `~/.local/share/newsrs/` nebo podle `XDG_DATA_HOME`; umístění lze změnit proměnnou `NEWSRS_DATA_DIR` a migrace se spouští výslovně. V části Zprávy přidejte zdroj, tlačítkem **Načíst zprávy** jej ručně obnovte a u zpráv zvolte Vybrat, Odložit nebo Zamítnout. Název zdroje lze upravit; adresu lze změnit jen před uložením prvních zpráv, aby se nezměnil jejich původ. Lze hledat v titulku, souhrnu a názvu zdroje, filtrovat podle stavu a zdroje a rozhodnout hromadně o označených položkách na stránce. Poslední rozhodnutí se zobrazí i po restartu a vybrané zprávy se zobrazují na Přehledu. Načítá se nejvýše 200 položek na jedno obnovení; seznam stránkuje po 25 zprávách. Při souběžném přidávání nebo změně filtru se položky mezi stránkami mohou přesunout. Získávání plného textu článků zatím chybí.

Zprávy si uchovávají jednotlivá uložená znění a historii rozhodnutí. Pokud se znění změní, je potřeba rozhodnutí znovu potvrdit; do Přehledu se dostanou jen výběry potvrzené pro aktuální znění. U databází vytvořených před zavedením verzování se předchozí rozhodnutí zachovají, ale původní schválené znění nelze zpětně určit, proto je aplikace označí k novému potvrzení. Historie je dostupná u každé zprávy.

V části **Texty** lze ručně napsat text k potvrzené zprávě, upravovat jej, schválit a prohlížet historii. Uloží se přesné znění zdroje i rozhodnutí o jeho výběru. Úprava schváleného textu vytváří nový návrh; pokud se zdroj změní nebo přestane být vybraný, starší text je označen a pro nové schválení je třeba vytvořit návrh k aktuálně potvrzenému znění. Vlastní schválení znamená redakční rozhodnutí uživatele, nikoli automatické ověření faktů či práv.

Lze také vytvářet, upravovat, duplikovat a pozastavovat prompty a prohlížet jejich předchozí verze. Přenosový soubor JSON obsahuje pokyny i pořadí verzí; před importem lze zobrazit aktuální pokyny a import přidává nové kopie. Čas u importovaných verzí uvádí čas importu, nikoli původní vytvoření. Jeden přenos je omezen na 512 KiB, 200 promptů a 1 000 verzí celkem (nejvýše 100 verzí jednoho promptu); větší knihovna zatím nejde vyexportovat najednou. Pro potvrzenou zprávu lze sestavit místní náhled, který ukazuje instrukce odděleně od obsahu zdroje; samotný náhled se nikam neposílá. Toto oddělení samo o sobě nezaručuje, že model odolá škodlivým instrukcím ve zdroji.

**Místní AI návrh textu:** spusťte zvlášť kompatibilní místní službu a model, v části Texty vyberte potvrzenou zprávu a prompt, zadejte název návrhu, číselnou adresu `http://127.0.0.1` nebo `http://[::1]` s portem a název modelu. Až stisknutí tlačítka odešle službě instrukce, titul, souhrn, odkazy a zadaný styl; sama služba může data zpracovat nebo předat dál podle svého nastavení. Vrácený úplný text se uloží jako neschválený návrh s verzí zdroje, promptu a názvem modelu. Pokud se zdroj během práce změní, výsledek se neuloží. Časový limit je nyní 120 sekund, stav posledního pokusu lze zjistit bez jeho opakování a při nejistém výsledku se nový požadavek automaticky neposílá. V testu proběhl průchod se skutečným místním Qwen 2.5, který ale vytvořil i nepodložený obsah; výsledek je nutné zkontrolovat.

**Cloudový AI návrh textu (experimentální):** v Nastavení lze výslovně uložit vlastní klíč OpenAI nebo Anthropic do systémové klíčenky, zjistit pouze jeho přítomnost a na vlastní žádost jej odebrat. Kontrola přítomnosti neověřuje jeho platnost. V části Texty vyberte poskytovatele, zadejte model a potvrďte odeslání údajů; při spuštění se odešle prompt, styl, titulek a souhrn zprávy a odkazy na zprávu a zdroj. Poskytovatel může účtovat náklady a zpracovává údaje podle vlastních podmínek. Žádný požadavek se automaticky neopakuje; výsledek zůstává návrhem a uchovává původ. Služby ani systémová klíčenka zatím nebyly ověřeny se skutečnými účty či klíči, jen se simulacemi; funkce je proto experimentální. Pokud klíčenka není dostupná, aplikace klíč neuloží jinam. Místní backend není zabezpečen pro přístup jiných uživatelů či vzdálené zpřístupnění.

**Návrhy kvality vysílání:** v části Stream lze vytvořit více profilů pro YouTube, Twitch, Kick či jiný cíl, upravit parametry obrazu a zvuku a uložit jejich historii. Kontrola porovnává vybrané parametry s omezeným datovaným katalogem a ukáže neověřené údaje i orientační upload s rezervou. Test rychlosti se nespouští; volitelný údaj lze zadat ručně. Podpora enkodéru, účtu a propojení s OBS není ověřena a návrh se v OBS neaplikuje. Do názvu či označení účtu nevkládejte vysílací klíče ani hesla.

**Místní návrhy obrazových scén:** v části Stream lze importovat obrázky PNG, JPEG a WebP a videa MP4 a WebM do 1 GiB, seřadit je ve scéně, nastavit dobu, přizpůsobení a text a uložit verzi scény. Místní náhled používá pouze střih a ztlumené video; při chybě zobrazí náhradní obrazovku. Kontroluje se hlavička souboru, nikoli jeho úplná platnost; podporu kodeku musí zajistit prohlížeč a práva k médiím uživatel. Odstranění médií z knihovny, další vrstvy a přechody i předání do OBS zatím chybí. Import a obnova byly ověřeny jen na Linuxu. [Podrobnosti a omezení](docs/spikes/2026-11-02-vizualni-media.md).

**Jednorázový stav OBS (experimentální):** spusťte OBS sami, zapněte jeho WebSocket s ověřováním a v části Stream vyplňte místní port a heslo. Tlačítko jednou načte stav, scény a nastavené video a spojení ukončí; údaje se neaktualizují samy a heslo se v aplikaci neukládá. Funkce byla zatím ověřena pouze simulací, nikoli s reálným OBS v této aplikaci. Na zadaném portu musí naslouchat vaše OBS: WebSocket nemá ověření totožnosti serveru a jiná místní služba se za něj může vydávat. Spuštění nebo zastavení streamu ani změny scén zatím nejsou dostupné.

**Stav počítače:** Přehled na Linuxu průběžně zobrazuje dostupné údaje CPU a RAM, na podporované NVIDIA kartě také GPU, VRAM a teplotu. Síťové rychlosti jsou rozdělené podle jednotlivých rozhraní a nepředstavují bitrate streamu. Zdroje, čas měření a další čidla jsou v rozbalitelném detailu. Při ztrátě přístupu k údajům se zobrazí nedostupnost; Windows, jiné GPU a výsledný Flatpak zatím nebyly ověřeny.

**Upozornění:** zvonek v horní liště otevírá místní přehled chyb poslední automatické obnovy zapnutých zdrojů, selhaných nebo přerušených hudebních úloh za posledních 24 hodin a volného místa pro data aplikace. Pod 1 GiB místa zobrazí varování, pod 256 MiB kritický stav; tyto pevné hranice nezaručují dostatek místa pro konkrétní operaci. Stav se při otevřené aplikaci obnovuje přibližně po 30 sekundách, při nedostupnosti se označí jako neznámý. Počet označuje druhy upozornění, nikoli počet jednotlivých chyb. Centrum zatím není historií, neposílá systémové notifikace a nesleduje OBS ani GPU. [Podrobnosti](docs/spikes/2026-11-02-upozorneni.md).





**Experimentální hudební návrhy:** po výběru aktuální zprávy a schválení jejího textu otevřete Generování, vyberte text a nastavte délku, styl, počet kroků a seed. Výběr textů je stránkovaný po 100 záznamech; při souběžném přidávání se položky mezi stránkami mohou přesunout. Rozhraní používá konkrétní ověřované sestavení enginu z Local Recording Studio a soubory modelu buď z této instalace, nebo z úložiště NewsRS. Přesné soubory při spuštění ověřuje. Před generováním je potřeba v části Modely výslovně potvrdit seznámení s podmínkami uvedené revize modelu; potvrzení samo neprokazuje právo k zamýšlenému použití. Ověřený postup je zatím omezen na Linux s NVIDIA RTX 3070; před převzetím úlohy vyžaduje nejméně 4 500 MiB volné paměti GPU, což není obecná záruka dostatečné kapacity. Původ a licence místních modelových souborů zůstávají neověřené.

Výpočet probíhá v samostatném procesu bez sítě a může pokračovat po zavření aplikace. Úlohu lze zrušit; průběh výpočtu zatím není dostupný. Výsledek se zobrazí jako návrh v knihovně s poslechem a odkazem na zdroj. Po kontrole jej lze schválit, zamítnout či vrátit mezi návrhy a zobrazit historii rozhodnutí; schválení vyžaduje aktuální zdroj a text i ověřený zvukový soubor. Pozdější změna zdroje nebo textu je u skladby označena. Samotné schválení není ověřením práv. Při pádu workeru se po expiraci označí jako přerušený a automaticky se neopakuje. Pád mezi zápisem zvuku a dokončením záznamu může zanechat nepřiřazený soubor; automatická oprava a úklid zatím chybí. Podpora dalších modelů a enginů, stream a instalátory zatím nejsou hotové.

**Modely a stahování:** obrazovka Modely uvádí vydavatele, pevnou revizi, odkazy na podmínky, přesné velikosti a stav souborů. Po vlastním potvrzení seznámení s podmínkami lze výslovně stáhnout Q8_0 a VAE do soukromého úložiště NewsRS, přenos zastavit a později v něm pokračovat. Soubory se po stažení ověří a hotové se nepřepisují; případné rozpracované části lze výslovně odstranit. Před stažením je třeba alespoň 4,04 GiB místa plus rezerva, při pokračování se počítají zbývající bajty. Ověření a volba zdroje mohou trvat kvůli čtení několika gigabajtů. Spravované soubory samy neobsahují engine: stále je nutné přesně ověřované místní sestavení Local Recording Studio. Varianty Q5_K_M a Q6_K jsou zatím zobrazeny pouze informativně. Zkoušky a jejich omezení jsou v [evidenci modelů](docs/spikes/2026-11-02-modely.md).

**Ruční playlist:** v části Playlist lze přidat schválené skladby s aktuálním textem a zdrojem, přesouvat je a odebírat. Pořadí a historie změn se ukládají do databáze; pokud jej mezitím upraví jiné okno, změna se odmítne a je třeba playlist obnovit. Opakované vložení stejné skladby není zatím povoleno, limit je 1 000 položek a nabídka pro přidávání je stránkovaná po 100 skladbách; při souběžném přidávání se položky mezi stránkami mohou přesunout. Po změně textu, zdroje či schválení zůstane položka v seznamu s upozorněním po obnovení. Přehrávač na Přehledu a v playlistu začíná první skladbou, pokračuje podle aktuálního pořadí a při konci nebo prázdném seznamu se zastaví. Před každou skladbou ověřuje její schválení, aktuální text a zdroj a integritu zvuku; již načtená skladba ale může dohrát i po pozdější změně. Přehrávání se při uzavření karty nepřenáší ani automaticky neobnovuje. V jednom profilu prohlížeče brání Web Locks současnému přehrávání playlistu ve více kartách; nepokrývá jiné prohlížeče, profily ani jednotlivé poslechy v knihovně. Bez podpory Web Locks se playlist nespustí. Automatická pravidla a vysílání nejsou hotové. Přehled ukazuje až tři další položky a skutečný stav běžících a čekajících hudebních úloh; údaje se obnovují přibližně po pěti sekundách a neznámý průběh ani zařízení se nevymýšlejí.

**Záloha a obnova:** v Nastavení lze vytvořit místní nešifrovanou zálohu databáze, evidovaných skladeb a obrazových médií a stáhnout ji na zvolené místo. Záloha neobsahuje systémovou klíčenku, modely, engine ani rozpracované soubory; texty a další osobní obsah databáze v ní naopak jsou. Obnovení ověří integritu a vytvoří novou oddělenou složku, nikdy nepřepíše běžná data; rozpracované úlohy označí jako přerušené. Po spuštění obnovených dat mohou znovu běžet uložené plány RSS. Rozhraní přijímá soubory do 100 GiB; obnova je zatím ověřena jen na Linuxu a pro aktuální schéma a vyjmenované starší verze. Záloha se automaticky neukládá mimo počítač. [Postup a výsledky zkoušek](docs/spikes/2026-11-02-zalohy.md).

Pro vývoj lze stejné funkce zavolat také z terminálu: `PYTHONPATH=backend .venv/bin/python -m newsrs.backup_bundle create /cesta/k/nove-zaloze.zip` a `PYTHONPATH=backend .venv/bin/python -m newsrs.backup_bundle restore /cesta/k/zaloze.zip /cesta/k/nove-slozce`. Cíl obnovy nesmí existovat; pro zkušební spuštění nastavte `NEWSRS_DATA_DIR` na obnovenou složku.

U jednotlivých zdrojů lze zapnout pravidelnou obnovu; výchozí nastavení je ruční. Plánovač pracuje pouze za běhu backendu, který kontroluje splatné zdroje přibližně každých 30 sekund. Při opakovaných chybách prodlužuje odstup dalšího pokusu až na 24 hodin a ukládá poslední chybu; plán a odstup zůstanou zachovány po restartu. Pozastavení zdroje nebo návrat na ruční režim automatické pokusy zastaví. Čas příštího pokusu v seznamu není živě obnovován; pro aktuální stav použijte **Obnovit seznam**.

Načítání nyní dovoluje veřejné HTTP/HTTPS adresy pouze na portech 80 a 443; privátní adresy a nebezpečné přesměrování odmítá. Odpověď má omezenou dobu a velikost a XML se zpracovává bez DTD a externích entit. Komprimované odpovědi zatím nejsou podporovány. Některé zdroje proto nemusí fungovat; tyto limity nejsou náhradou za budoucí síťovou izolaci. Před aktualizací existující databáze je vhodné vytvořit zálohu. Pokud je port backendu obsazen, uvolněte jej nebo pro vývoj změňte port backendu i proxy ve `frontend/vite.config.ts`. Endpoint `/api/v1/health` potvrzuje pouze dostupnost tohoto backendu, nikoli stav OBS či dalších systémů. Vývojové servery používejte pouze lokálně; vzdálený přístup a autentizace zatím nejsou implementovány.

Seznam zdrojů lze přenášet přes OPML v UTF-8 (nejvýše 512 KiB a 200 zdrojů na import). Přenesou se adresy a názvy; složky, historie článků, interval ani stav pozastavení se nepřenášejí. Již uložené nebo neplatné adresy se při importu přeskočí a import sám adresy nenačítá. Nové zdroje se založí jako zapnuté, s ručním obnovováním.

Kontrola backendu: `cd backend && ../.venv/bin/python -m pytest -q`. Kontrola sestavení rozhraní: `npm --prefix frontend run build`. Lock soubory Pythonu byly sestaveny pro Linux a Python 3.14; podporu dalších platforem je nutné ověřit a případně vytvořit odpovídající lock.
