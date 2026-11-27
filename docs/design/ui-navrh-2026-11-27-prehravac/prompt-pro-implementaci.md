# Implementační prompt pro přehrávač NewsRS

V existujícím NewsRS přepracuj přehrávač na stránce **Přehled**. Vizuální reference je [maketa přehrávače](./maketa-prehravace.png). Zachovej navigaci, připnuté předvolby, rozpracované skladby a provozní upozornění. Použij současné barevné tokeny NewsRS a ikony Lucide. Fotografie a údaje v maketě slouží jako ilustrace rozložení.

## Rozložení a ovládání

- Nahoře v Přehledu zobraz vedle sebe širší panel **Právě hraje** a **Frontu přehrávání**. Na úzké obrazovce je seřaď pod sebe a ponech viditelné hlavní ovládání, text a odposlech. U dlouhé fronty využij stávající postupné zobrazování položek.
- V panelu **Právě hraje** zobraz fotografii ze zdrojové zprávy, název skladby a pod ním zdroj a případně hudební styl. Pod nimi umísti čas, posuvník průběhu, předchozí skladbu, přehrát nebo pozastavit, další skladbu, opakování a hlasitost tam, kde ji daný výstup podporuje. Vyjdi z komponent `OverviewTransport` a `PlaylistPlayback`. Ovládání v Přehledu a ve spodní liště napoj na stejnou instanci `usePlaylistPlayback`.
- Každá položka fronty obsahuje čtvercovou miniaturu, název, zdroj, skutečnou délku nahrávky a dvě samostatné ikony. Sluchátka spustí odposlech vybrané skladby a dokument otevře její text. Přehrávání od vybrané položky ponech dostupné jako samostatnou akci s jasným názvem.
- Pro prázdnou frontu, zastavené přehrávání, načítání a chybu použij stručné stavové sdělení. U dlouhých názvů dovol rozumné zalomení. Ikonová tlačítka mají popisek pro čtečku obrazovky, viditelný fokus a stav přehrávání.

## Fotografie z RSS a Atom

- Rozšiř `rss_parse.py` a ukládání zpráv o volitelný obrázek konkrétní položky. Podporuj `media:thumbnail`, obrázkové `media:content`, RSS `enclosure` s typem obrázku a Atom `link rel="enclosure"` s typem obrázku. Relativní URL vyhodnocuj vůči základní adrese zdroje, u Atom také s jeho `xml:base`.
- Pro skladbu použij obrázek hlavní zdrojové zprávy podle vazby skladba → použitá revize textu → zdroj zprávy. Údaje poskytuj s položkami playlistu dávkově. Pro starší záznamy bez fotografie, feed bez obrázku nebo nedostupný soubor použij jednotný náhradní obal NewsRS. Doplň metadata při běžné aktualizaci, pokud zdroj danou zprávu stále obsahuje.
- Správu obrázků soustřeď na backend. Při načítání média používej stávající ověřování adres a přesměrování, přijímej podporované rastrové obrázky a omez velikost stahování a dekódování. Miniatury načítej až poblíž zobrazení a drž jejich poměr stran. Ověř kompatibilitu změny s migracemi a obnovou starších záloh.

## Odposlech a text skladby

- Přepínač **Odposlech** v hlavním panelu zapíná poslech právě hrané skladby na nakonfigurovaném zařízení. Kde je dostupný stávající výstup `LinuxMonitor`, využij jeho nastavení zařízení, hlasitost a stav.
- Kliknutí na sluchátka u položky fronty přehraje vybranou skladbu pouze do odposlechu. Odposlech má vlastní transport s pozicí a hlasitostí. Aktivní náhled lze přímo v řádku zastavit a kliknutí na jiný řádek jej nahradí. Při náhledu dočasně ztlum poslech právě hrané skladby na zařízení odposlechu a po ukončení jej obnov. Hlavní přehrávač, OBS, pořadí fronty a evidence přehrání se řídí výhradně hlavním transportem. Zohledni stávající globální obsluhu události `play` v `main.tsx`, která v prohlížeči pozastavuje jiné audio prvky. Přehraj náhled pouze v režimu s ověřeným odděleným výstupem. Chybějící zařízení řeš stručným stavem a odkazem na nastavení výstupu.
- Ikonou dokumentu otevři postranní panel **Text skladby** s přesnou revizí, ze které skladba vznikla. Použij stávající `/api/v1/playlist/entries/{entry_id}/lyric`, který má `revision_id`, číslo verze a text. Panel může mít akci **Otevřít v knihovně** pro další práci. Otevření a zavření panelu zachová pozici přehrávání a fokus se při zavření vrátí na původní ikonu.

## Statistiky a ověření

- U právě hrané skladby zobraz celkový počet přehrání a čas posledního zaznamenaného přehrání. Využij `PlaylistPlaybackEvent` a už existující souhrn `playback` v `GET /api/v1/tracks/{artifact_id}/detail`. Čas formátuj podle místního nastavení. Nulu odliš od nedostupného údaje. Odposlech, opakované hlášení stejného přehrání a posun v rámci skladby počet nezvyšují.
- Ověř na skutečných datech playlistu přehrání FLAC a WAV, načtení obrázku z položky RSS, chybějící obrázek, dlouhou frontu, proklik na správnou revizi textu a obnovu stavu po zavření panelu. Při aktivním hlavním přehrávání ověř náhled jiné skladby, plynulé pokračování hlavní skladby bez skoku v čase a neměnný počet přehrání u skladby v náhledu. Ověř klávesnici, úzké rozložení a odpojené sluchátkové zařízení.
