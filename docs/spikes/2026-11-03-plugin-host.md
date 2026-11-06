# Textový plugin – experimentální kontrakt, 3. 11. 2026

NEWSRS-037 zůstává **OPEN**. Experimentální jednorázový host textového poskytovatele používá existující interní kontrakt `TextProvider` a spouští plugin jako samostatný proces. Propojení s tvorbou textů umožňuje použít jeden plugin předem nastavený provozovatelem; instalace pluginů ani trvalá správa oprávnění v aplikaci zatím nejsou hotové. Příklad je formátovač titulku, nikoli AI model.

## Podoba kontraktu

Manifest v JSON uvádí verzi manifestu `1`, verzi protokolu `1.0`, identifikátor a verzi pluginu, typ `text-provider`, jméno jediného Python souboru, jeho SHA-256, schopnost `text.generate` a požadavek `selected_text`. Host přijme pouze tyto podporované hodnoty a před spuštěním vyžaduje výslovné schválení přesného SHA-256 manifestu i všech požadovaných oprávnění. Kód přečte ze stejné složky bez následování koncového symbolického odkazu, porovná s hashí z manifestu a jeho ověřené bajty předá procesu přes zapečetěný anonymní soubor. Změna manifestu nebo kódu stávající schválení zneplatní. Hash neříká, kdo kód vytvořil ani zda je bezpečný.

Životní cyklus je jeden požadavek na jeden proces: host předá JSON se schopností, přidělenými oprávněními, náhodným identifikátorem požadavku, instrukcí, vybranými zprávami, modelem a limitem výstupu. Odpověď musí být jediný JSON se stejnou verzí protokolu, identitou pluginu a požadavku, stavem `ok` a výsledkem. Host ověřuje tvar, délky, identitu, konec procesu a případný počet tokenů. Vstup je omezen na 2 MiB, odpověď na 256 KiB a text na 20 000 znaků. Při chybě, nadměrném výstupu nebo časovém limitu se nevrací obsah chybového výstupu pluginu; nedokončený proces se ukončí. Bez automatického opakování.

## Izolace a hranice

Na ověřeném Linuxu používá host `/usr/bin/bwrap`, vlastní uživatelský, PID a síťový prostor, vypnuté vytváření dalších uživatelských prostorů, omezené prostředí, vlastní `/proc` a `/dev`, pouze pro čtení připojené systémové knihovny a kořen bez zápisu. Není připojena domovská složka, zvuková zařízení ani GPU. Síťový prostor je oddělený; tento režim neumožňuje cloudový provider. Proces má dále nastaveny limity adresního prostoru 512 MiB, jednotlivého souboru 8 MiB, 64 otevřených deskriptorů a nulovou velikost core dumpu. Nejde o souhrnnou kvótu pro všechny potomky a neexistuje kontrola počtu procesů. Při nedostupnosti potřebného prostředí se plugin nespustí v náhradním neizolovaném režimu.

Tyto kontroly a testy **neprokazují bezpečné spouštění nepřátelského kódu**. Plugin dostane veškerý výslovně předaný text, který může vrátit ve výsledku; systémové soubory pod `/usr` jsou čitelné a zůstávají rizika jádra, vyčerpání prostředků a souběžných zásahů procesů se stejnými oprávněními. Zatím podporovat pouze kontrolované pluginy. Ověření se týká této linuxové sestavy; Windows, Flatpak, distribuce, revokace, více oprávnění, síťové či hudební pluginy, kompatibilita dalších verzí a bezpečnostní audit chybí.

## Použití v aplikaci

Před spuštěním backendu může provozovatel nastavit `NEWSRS_TEXT_PLUGIN_MANIFEST` na **absolutní cestu** k manifestu kontrolovaného lokálního pluginu. Běžný formulář nevybírá cestu ani kód z počítače: zobrazí identitu, verzi a otisky manifestu a kódu jediného takto předem nastaveného pluginu. Kontrola v tomto kroku nespouští plugin a neověřuje, zda je dostupný Bubblewrap. U ukázkového pluginu se jako model zadává `demo-template`.

Například při spuštění backendu z adresáře `backend` lze před příkaz pro backend přidat nastavení `NEWSRS_TEXT_PLUGIN_MANIFEST=/absolutni/cesta/k/manifest.json`; po změně nastavení je třeba backend restartovat. Nastavení se nezapisuje do databáze ani zálohy. Uživatel odpovídá za výběr a kontrolu kódu před tímto nastavením.

Uživatel pro každý návrh potvrdí předání promptu, stylu a všech vybraných zpráv zobrazenému pluginu. Backend znovu kontroluje identitu, verzi a otisk; pokud se nastavení nebo soubory změnily, nový požadavek odmítne nebo skončí chybou. Ověřený host nepoužije neizolovanou náhradu. Výsledek je neschválený návrh s původními verzemi zpráv, identitou pluginu, verzí a oběma otisky. Opakování stejného požadavku nevyvolá další běh. Schválení, fronta a přehrávání dál kontrolují všechny zdroje. Deklarovaný limit tokenů se pluginu předává; pokud neuvede počet tokenů, aplikace jej nezávisle neověří.

Migrace `0021_plugin_generation` přidává samostatný neměnný záznam původu pluginu; dřívější databázová hodnota `local` se zachovává kvůli kompatibilitě a aktuální rozhraní podle tohoto záznamu správně uvádí původ `plugin`. Nové zálohy údaje zachovávají a obnova podporovaných starších záloh doplní schéma. Pluginové soubory, jejich instalaci ani oprávnění záloha nespravuje. Zobrazení v aplikaci není správcem nebo bezpečnostním schválením pluginu.

## Reprodukce ukázky

Ukázkový manifest je [zde](../../examples/plugins/text-template/manifest.json), zdroj [zde](../../examples/plugins/text-template/provider.py). Jeho hash v této revizi je `3d23f69faac7ef56c89408ccea0dc838268f062be226cc349944d882bc521c79`. Z kořene repozitáře lze při dostupné izolaci a virtuálním prostředí spustit:

```sh
printf '%s' '{"model":"demo-template","system_instruction":"Ukázka","source_message":"{\"neduveryhodna_zprava\":{\"titulek\":\"Zkušební zpráva\"}}","max_output_tokens":100,"timeout_seconds":5}' | \
  PYTHONPATH=backend .venv/bin/python -m newsrs.plugin_host \
  --manifest examples/plugins/text-template/manifest.json \
  --manifest-sha256 3d23f69faac7ef56c89408ccea0dc838268f062be226cc349944d882bc521c79 \
  --allow-selected-text
```

Předaný JSON může obsahovat vlastní texty: neposílat je do příkazů či záznamů, které nejsou pod kontrolou provozovatele. `--allow-selected-text` povoluje předat pluginu všechny v požadavku uvedené zprávy i instrukce. Příkaz používá pouze fiktivní data a nespravuje aplikační databázi.

## Ověření

Testy zkoušely skutečný oddělený příklad přes `execute_provider` i příkazový řádek, chybějící souhlas, nekompatibilní verzi, neznámá oprávnění, změnu hashe a symbolický odkaz či FIFO. V samostatném běhu plugin neviděl testovací soubor a proměnnou prostředí, nepřipojil se k vlastním testovacím TCP ani abstraktním unixovým soketům hostitele a nezapsal do pracovní složky; kladná kontrola ověřila dosažitelnost obou soketů z hostitele. Ověřeny byly nastavené limity adresního prostoru a deskriptorů, příliš velká a chybná odpověď, nesprávná identita a ukončení po časovém limitu. Celá backendová sada prošla: 292 testů, 3 vynechané. Jde o testy konkrétních cest, nikoli úplný bezpečnostní audit.

Po propojení s aplikací prošly testy zamítnutí chybějícího souhlasu a změněné identity, idempotence, změny jednoho zdroje při běhu, neměnnosti původu v databázi, čtení přes oddělené místní API a obnovení nové i starší zálohy. V prohlížeči s oddělenou databází vytvořil příklad návrh z fiktivní zprávy až po potvrzení; uložený text zobrazil identitu, verzi a oba otisky. Sestavení rozhraní prošlo, celá backendová sada měla 296 úspěšných a 3 vynechané testy; doplněné pojistky byly ověřeny ještě samostatně. Žádný externí plugin ani skutečná síťová služba se v tomto testu nepoužily.

## Více předem nastavených textových pluginů — 4. 11. 2026

Provozovatel může vedle dosavadní proměnné `NEWSRS_TEXT_PLUGIN_MANIFEST` nastavit `NEWSRS_TEXT_PLUGIN_MANIFESTS` jako JSON pole nejvýše osmi absolutních cest k manifestům; součet obou nastavení je nejvýše osm. Například v prostředí pro zdrojovou aplikaci lze před jejím spuštěním nastavit:

```sh
NEWSRS_TEXT_PLUGIN_MANIFESTS='["/úplná/cesta/text-template/manifest.json", "/úplná/cesta/text-summary/manifest.json"]'
export NEWSRS_TEXT_PLUGIN_MANIFESTS
```

Cesty je třeba nahradit vlastními dostupnými umístěními a po změně prostředí backend restartovat. Nastavení samo soubory nekopíruje, neinstaluje ani neověřuje jejich původ. Duplicitní identita, chybný záznam, nesouhlasící otisk nebo jiná neplatná položka znepřístupní celý seznam; nevybere se jiný plugin jako náhrada. API nevrací cesty a při čtení seznamu plugin nespouští. Před spuštěním návrhu backend načte konfiguraci znovu a ověří vybraný identifikátor, verzi a otisky manifestu i kódu. Dřívější proměnná a API pro jediný plugin zůstávají dostupné.

Formulář při více možnostech vyžaduje výběr, ukazuje identitu a otisky a pro každý návrh vyžaduje souhlas s předáním vybranému pluginu. Po změně pluginu nebo podkladů souhlas přestává platit; totéž platí při změně podkladů pro cloudového poskytovatele. Výstup zůstává neschválený a uchovává původ konkrétního pluginu. Ukázky `examples/plugins/text-template` a `examples/plugins/text-summary` jsou jednoduché formátovače, nikoli AI modely. Identické otisky nedokazují původ ani bezpečnost, izolace není zárukou proti škodlivému kódu.

Toto je výběr z provozovatelem předem nastavených souborů, nikoli instalátor, správce verzí či trvalých oprávnění, revokace běžícího pluginu nebo podpora síťových či hudebních pluginů. Cesty a konfigurace se nezahrnují do záloh; starší návrhy si svůj původ zachovávají. Seznam obsahuje jen předběžnou kontrolu přítomnosti potřebných nástrojů; samotné fungování izolace se ověřuje až při spuštění. Pokud součásti chybí, rozhraní spuštění nenabídne a API nový pokus odmítne před založením úlohy. NEWSRS-037 zůstává OPEN.

Při přímém testu dočasného Flatpaku `.23` se oba příklady zobrazily v katalogu, ale jejich spuštění skončilo chybou konfigurace: v testovaném runtime chyběl `/usr/bin/bwrap`. Ověření proběhlo bez síťového přístupu, zařízení a session busu; nelze z něj vyvozovat stav každého desktopového prostředí. Následná verze `.24` tuto chybějící součást při předběžné kontrole označila a oba nové požadavky odmítla se stavem 409 před založením úlohy; nevznikl návrh. Prohlížečovou reakci na chybějící součást ověřuje oddělená simulace. Implementace bezpečného spuštění textového pluginu ve Flatpaku nadále chybí.

Ve zdrojové aplikaci a podruhé z rozbaleného DEB `.24` prošly skutečným prohlížečem oba izolované ukázkové pluginy nad fiktivními zprávami, jejich odlišné výsledky a původ; změněný soubor byl při novém pokusu odmítnut. Ověřilo se vynulování souhlasu při změně pluginu a podkladů, včetně cloudové volby bez odeslání cloudového požadavku. Výběr jediné možnosti a nedostupný runtime byly v prohlížeči simulovány. Flatpak `.24` prošel základním spuštěním a kontrolou otisku rozhraní. Jde o dočasná data a neinstalované prototypy; ukázkové formátovače nejsou AI. [Evidence](evidence/2026-11-04-plugin-catalog.json).

Samostatné testy ověřily také zachování původu obou návrhů po záloze a obnově a nepřítomnost nové úlohy při odmítnutí chybějícího prostředí.

Úplná backendová regrese měla 1 071 úspěšných a 8 přeskočených testů. Byla zahájena před posledním doplněním kontrol obnovy původu a odmítnuté úlohy; závěrečná samostatná sada čtyř testů katalogu prošla.

## Textové pluginy ve Flatpaku — 4. 11. 2026

Novější místní prototyp `.25` doplňuje experimentální spuštění textového pluginu přes portál Flatpaku. Závěr o chybějícím spuštění u `.24` výše je historický. Když portál a jeho pomocné nástroje nejsou dostupné, API žádost odmítne před založením úlohy. Dostupnost se v katalogu ověřuje jen předběžně; před každým skutečným spuštěním se navíc testují dvě záměrně oslabené konfigurace a neúspěšná kontrola spuštění zastaví.

Schválený zdroj pluginu se zkopíruje do soukromého dočasného adresáře; vybrané zprávy ani prompty se do této kopie nezapisují. Portál spustí oddělené prostředí bez sítě a po dalších kontrolách se schválený obsah znovu ověří otiskem a spustí ze zapečetěné kopie v paměti. Vstup a výstup jdou přes standardní proudy. Běžně se dočasná kopie odstraní; při násilném ukončení aplikace může zůstat soukromá kopie **kódu** a testovací značka. Automatický úklid po takovém pádu zatím není implementován.

Ve vlastní dočasné instalaci Flatpaku `.25` s privátní session bus a fiktivními daty vytvořily oba přiložené formátovače návrh. Třetí zkušební plugin neviděl soukromý testovací soubor ani testovací proměnnou, nepřipojil se k dosažitelnému hostitelskému soketu, neviděl vybraná zařízení a nedokázal zapsat do zapečetěné kopie kódu. Při uměle vyvolaném pádu jeho zkušebního rodičovského procesu skončil i plugin; ověřila se i zbylá dočasná kopie. Bez session busu byly oba požadavky odmítnuty před vytvořením úlohy. Test se netýká každé konfigurace Flatpaku, odolnosti proti veškerému škodlivému kódu, souhrnných limitů potomků ani Windows. Příklady nejsou AI modely; běžná instalace, správce pluginů, audit a NEWSRS-037 zůstávají otevřené. [Evidence](evidence/2026-11-04-flatpak-text-plugins.json).

Neinstalovaný DEB `.25` prošel po rozbalení prohlížečovým testem obou příkladů, jejich původu, resetu souhlasu a odmítnutí změněného souboru. Volba jediného pluginu a nedostupnost prostředí byly při tomto prohlížečovém testu simulované. Test Flatpaku výše probíhal přes API zabaleného backendu, nikoli přes prohlížeč.

Úplná backendová regrese po této změně: 1 076 úspěšných a 8 přeskočených testů; cílená sada hostu a katalogu: 22 úspěšných testů.

## 4. 11. 2026 — místní registr textových pluginů

V Nastavení lze zadat úplnou cestu k existujícímu manifestu důvěryhodného textového pluginu. Kontrola načte a ověří manifest a odpovídající zdrojový soubor, zobrazí identitu, verzi, oba otisky a požadované předání vybraných zpráv a promptu; kód při kontrole ani registraci nespouští. Výslovně potvrzené přidání uloží cestu a otisk manifestu do soukromého seznamu v aktuální datové složce. Ke stávajícím manifestům nastaveným provozovatelem lze celkem přidat nejvýše osm různých identit. Seznam předem nastavených pluginů se tím neupravuje.

Při každém použití se manifest a kód znovu zkontrolují. Po změně nebo odstranění souboru se registrovaný plugin označí za nedostupný a nelze jej nově použít; pro přijetí změněného pluginu je nutné starý záznam odebrat a novou podobu zkontrolovat a potvrdit. Odebrání neodstraňuje soubory ani historické návrhy a **nezastavuje již zahájené generování**. Potvrzení předání podkladů pro každé jednotlivé generování zůstává zachováno. Změny seznamu mají kontrolu revize proti souběžnému přepsání; po nejisté odpovědi je nutné seznam znovu načíst.

Registr obsahuje místní cesty, není součástí zálohy a při přepnutí či obnovení datové složky se automaticky nepřenáší. Historie původu již vytvořených návrhů je uložená v databázi a záloha ji zachovává. Soubory pluginů se nekopírují, neaktualizují a nemažou: nejde o instalátor ani obecnou správu oprávnění. Ve Flatpaku musejí být zadané soubory pro aplikaci dostupné. Správa je dostupná na Linuxu; Windows, další typy pluginů, síťová oprávnění, souhrnné limity prostředků a nezávislý bezpečnostní audit zůstávají otevřené. Izolace ani otisky neprokazují bezpečnost nedůvěryhodného kódu.

Prohlížeč s fiktivní zprávou ověřil přidání a zrušení, zobrazení požadovaného přístupu, vyžádaný souhlas, vytvoření návrhu skutečným izolovaným formátovačem, zachování původu, souběh dvou oken a znovunačtení po ztracené odpovědi ve zdrojové verzi a rozbaleném DEB `.55`. První běh DEB vypršel při čekání na potvrzení návrhu, aniž zachytil příčinu; opakování s novými fiktivními daty prošlo. Úzká obrazovka prošla kontrolou vodorovného přetečení; skutečná čtečka obrazovky nebyla testována. Syntetické testy pokrývají i soubory změněné po kontrole, poškozený seznam, zálohu, nepřihlášený přístup a odebrání během běžící úlohy. API dočasného Flatpaku `.55` s vlastní session bus samostatně zaregistrovalo dva příklady, vytvořilo oba návrhy a jeden záznam odebralo; v tomto Flatpaku se netestovalo rozhraní v prohlížeči. Konkrétní výsledky, podmínky a kontrolní součty: [evidence](evidence/2026-11-04-plugin-registry.json). Nešlo o systémovou instalaci, skutečná uživatelská data, GPU ani Windows; NEWSRS-037 zůstává OPEN.

## 6. 11. 2026 — opakované přerušení ukončování pluginu

Ukončování pluginového procesu nyní po zaslání požadavku na násilné ukončení vyčká na návrat spuštěného procesu i při opakovaném zrušení čekající úlohy; poté zrušení předá dál. Cílem je neuvolnit související dočasné prostředky před dokončením tohoto čekání. Řízený linuxový test použil skutečný samostatný pomocný proces, uměle pozdržel čekání a dvakrát jej přerušil; proces se ukončil a čekání se dokončilo. Společně s testy hostitele, Flatpakových kontrol a registru prošlo 22 testů.

Test nebyl spuštěním pluginu v zabaleném Flatpaku ani důkazem zániku všech možných potomků, bezpečnosti nedůvěryhodného kódu nebo chování při pádu celého počítače. NEWSRS-037 zůstává otevřený.
# 6. 11. 2026 — úklid kopií textových pluginů po pádu

Flatpakový host při vytváření další kopie odstraní úplné opuštěné kopie nového formátu, jejichž zámek již nikdo nedrží. Vytvoření a kontrola používají společnou koordinaci, takže souběžný aktivní plugin není vyhodnocen jako opuštěný. Kontroluje se soukromá složka, vlastník, druh souborů a přesná sada očekávaných položek; neznámé, neúplné a starší složky bez zámku zůstávají zachované. Úklid probíhá až při dalším vytvoření kopie, nikoli sám bez dalšího spuštění. Kopie obsahuje kód pluginu, ne vstupní zprávy ani prompt.

Testy zahrnuly skutečné ukončení pomocného procesu, odstranění jeho kopie při následujícím spuštění, současnou aktivní kopii a neznámou složku i symbolický odkaz. Prošlo 28 souvisejících testů hostitele a registru; první širší pokus bez potřebné cesty k modulu skončil chybou testovacího prostředí, opakování se správnou cestou prošlo. V dočasné instalaci Flatpaku s vlastní session bus dva ukázkové textové pluginy a syntetická kontrola izolace vytvořily návrhy. Po řízeném pádu rodiče skončil jeho hlídaný potomek, kopie zůstala a další vytvoření kopie ji odstranilo. [Evidence](evidence/2026-11-06-flatpak-plugin-crash-cleanup.json), balíček SHA-256 `c5419a23fd9831fc8c0dbd7934189614bbfb0ec775760b887a3db4fc07dbc4aa`.

Nejde o automatický úklid starých či neúplných kopií, audit izolace, záruku ukončení všech potomků, dlouhodobý provoz, systémovou instalaci ani ověření Windows. NEWSRS-037 zůstává otevřený.

## 6. 11. 2026 — potvrzení aktualizace pluginu

Registrovaný textový plugin lze nově aktualizovat po kontrole manifestu a kódu a výslovném potvrzení; aplikace zobrazí dosud registrovanou verzi a otisk i novou verzi a otisky. Nový manifest musí mít stejnou identitu jako existující položka, před zápisem se kontroluje shoda prohlédnutých údajů a verze registru. Registrace se nahradí jako jediná změna; již běžící generování může použít původní verzi. Po nejasné odpovědi se požaduje obnovení seznamu. Při registraci ani aktualizaci se soubory nekopírují ani nespouštějí.

Prošlo 17 testů registru a hostitele, sestavení rozhraní a prohlížečová zkouška se syntetickou kopií pluginu: potvrzení nové verze následovalo izolované generování. Zkouška nezahrnovala balíčky, Windows ani bezpečnostní audit; NEWSRS-037 zůstává otevřený.

### 6. 11. 2026 — aktualizace textového pluginu ve Flatpaku

Dočasně instalovaný Flatpak `.15` ze zdrojové revize `ff68662` zaregistroval dva ukázkové textové pluginy v dočasných datech. Sonda u první kopie změnila kód i manifest a navýšila verzi na `2.0.0`. API odmítlo aktualizaci bez potvrzení a se zastaralou revizí; potvrzenou změnu přijalo. Následné generování v hostiteli vytvořilo návrh s textem odpovídajícím změněnému kódu a původem označeným verzí `2.0.0`. Druhý plugin vytvořil samostatný návrh; odebrání prvního z registru zachovalo soubory a vytvořené návrhy. Prošlo 25 souvisejících testů. [Strojová evidence](evidence/2026-11-06-flatpak15-plugin-update.json).

Šlo o přímé API a fiktivní data, nikoli o prohlížečovou zkoušku aktualizace uvnitř Flatpaku. Test používal soukromou session bus; rodičovský Flatpak měl sdílenou síť a tento běh samostatně neověřoval síťovou izolaci potomka. Běžná instalace, Windows a nezávislý bezpečnostní audit zůstávají neověřeny. NEWSRS-037 zůstává OPEN.

### Doplnění: aktualizace v prohlížeči zabaleného Flatpaku

Prohlížeč v dočasném Flatpaku `.15` zaregistroval ukázkový plugin po souhlasu, u jeho kopie se změnil kód i manifest a prohlížeč potvrdil aktualizaci na verzi `2.0.0`. Poté z fiktivní vybrané zprávy a promptu vytvořil návrh. Znění odpovídalo změněnému kódu a uložený původ uváděl novou verzi. Před oběma potvrzeními byla ověřena nedostupnost tlačítka bez výslovného souhlasu. [Strojová evidence](evidence/2026-11-06-flatpak15-plugin-update-browser.json).

Samostatné řízené selhání testovacího prohlížeče ověřilo návrat testovacího spouštěče po ukončení jeho dočasné skupiny procesů; nedokazuje to zánik všech možných potomků. Vlastní připojení použilo soukromou session bus a testovací data. Nejde o systémovou instalaci, uživatelské pluginy, Windows, skutečný RSS nebo nezávislý bezpečnostní audit; NEWSRS-037 zůstává OPEN.

## Dočasné vypnutí registrovaného pluginu — 6. 11. 2026

V Nastavení lze ručně registrovaný textový plugin po potvrzení vypnout a později zapnout bez odebrání registrace. Vypnutý plugin se při novém načtení katalogu nenabízí a server odmítá nové generování s jeho identitou. Již zahájený požadavek může doběhnout; otevřená obrazovka může do dalšího načtení zobrazovat starý seznam. Zapnutí znovu kontroluje registrovanou identitu a otisk manifestu i kódu; změněný plugin vyžaduje nejprve výslovně potvrdit aktualizaci. Ta zachovává vypnutý stav. Soubory i historie návrhů zůstávají. Starší záznamy bez příznaku se považují za zapnuté, změny používají existující kontrolu revize a chybný či nejistý výsledek v rozhraní vyžaduje nové načtení. Pluginy nastavené mimo registr zůstávají mimo tuto správu.

Prošlo 31 testů registru, katalogu a hostitele a sestavení rozhraní. Prohlížeč se skutečným místním backendem a dočasným textovým formátovačem ověřil vypnutí, změnu katalogu, zapnutí, následné izolované generování i dosavadní ochranu před souběžnou úpravou. Testy rovněž odmítly nové generování ve vypnutém stavu, zastaralou revizi a zapnutí změněných souborů a ověřily zachování vypnutí po aktualizaci. Nejde o ověření běžícího pluginu při vypnutí, Windows, balíčků nebo bezpečnostní audit; nejde ani o síťové či hudební pluginy. NEWSRS-037 zůstává OPEN.

Doplňující zkouška místního Flatpaku ze zdrojové revize `5411706` prošla v dočasné instalaci se soukromou session bus a skutečným prohlížečem: testovací plugin se vypnul, aktualizoval za zachování vypnutého stavu, znovu zapnul a novým kódem vytvořil návrh s evidovanou verzí. [Evidence a otisky](evidence/2026-11-06-flatpak-plugin-enabled.json). Použita byla syntetická data a simulované desktopové dialogy; nešlo o běžnou systémovou instalaci, Windows, ověření vypnutí běžícího pluginu nebo bezpečnostní audit. Ostatní omezení a stav OPEN trvají.
## 6. 11. 2026 — časové limity správy pluginů

Načtení seznamu má nyní limit 10 sekund, kontrola manifestu 30 sekund a změna registrace 15 sekund. Po vypršení čtecí kontroly lze akci zkusit znovu. Pokud vyprší čekání na změnu, rozhraní označí výsledek za nejistý, skryje starý seznam a před dalším pokusem vyžádá jeho nové načtení. Samotné zrušení čekání nezaručuje zastavení již odeslané operace a nové načtení nemusí zachytit operaci, která ještě běží.

Prohlížečová zkouška se syntetickým pluginem a dočasnou databází urychlila časovače, zpozdila odpovědi všech tří druhů a ověřila obnovení. Při odebrání propustila skutečný zápis na backend a pozdržela pouze odpověď; aplikace požadavek neopakovala a po obnovení zobrazila skutečně prázdný seznam. Prošly také stávající scénáře registrace, aktualizace a izolovaného generování; sestavení rozhraní prošlo. Nové balíky, Windows a skutečný výpadek sítě se nezkoušely. NEWSRS-037 zůstává OPEN.

### 6. 11. 2026 — vypnutí během běžícího pluginu

Integrační test se syntetickým registrovaným textovým pluginem spustil samostatný izolovaný proces, jehož ukázkový kód čekal tři sekundy. Zatímco byl proces stále aktivní, API plugin vypnulo. Nový požadavek s jiným identifikátorem byl odmítnut a katalog jej nenabízel; původní požadavek doběhl, vytvořil jeden návrh a zachoval otisk schváleného manifestu v původu. Jde o potvrzení stávajícího chování: vypnutí neukončuje již spuštěnou práci.

Prošlo 24 testů registru, katalogu a hostitele včetně této zkoušky. Použit byl Linux, lokální testovací databáze a dočasná kopie ukázkového kódu. Ověření se netýká Flatpaku, Windows, současného nahrazení souborů za běhu, libovolných potomků ani bezpečnostního auditu. NEWSRS-037 zůstává OPEN.
