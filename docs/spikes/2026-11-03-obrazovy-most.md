# Experimentální obrazový most pro izolované prostředí — 3. 11. 2026

NEWSRS-005 a 025: výstup jedné uložené scény lze předat přes samostatné místní API a unixový socket do malého HTTP mostu. Most poskytuje samostatně sestavenou prezentační stránku, vybranou scénu a pouze obrazová nebo video média, která aktuální verze scény používá, včetně obrázků v překryvných vrstvách. Nový požadavek na médium se znovu ověřuje; již zahájený přenos ani kopii, kterou klient stáhl, nelze odvolat. Prezentace používá stejné komponenty jako dosavadní obrazový výstup, včetně náhradní obrazovky při chybě. Přenos neslouží k úpravám, správě scén ani přístupu k ostatním datům aplikace.

## Nastavení a rozsah

1. V důvěryhodném pracovním stromu sestavte stránku `npm --prefix frontend run build:visual`. Vzniklé soubory `frontend/visual-dist/visual-output.html`, `visual.js` a `visual.css` se neukládají do Gitu. Most při startu vyžaduje vlastníka aktuální UID nebo root, běžné soubory bez dalších pevných odkazů a bez možnosti zápisu skupinou a ostatními. Sestavení samo důvěryhodnost zdrojů a závislostí nedokazuje.
2. V aplikaci založte scénu a zjistěte její UUID přes běžné místní API `GET /api/v1/visual/scenes` (zvolte konkrétní položku podle názvu). Toto vývojové API není chráněno níže uvedenými tokeny.
3. Pro proces [odděleného místního API](2026-11-02-agent-audio-api.md) nastavte `NEWSRS_AGENT_VISUAL_SCENE_ID` na toto UUID a bezpečně vygenerovaný samostatný `NEWSRS_AGENT_VISUAL_TOKEN`. Token musí být jiný než každé další zapnuté oprávnění; vygenerovat jej lze `PYTHONPATH=backend .venv/bin/python -m newsrs.agent_audio_api --generate-token`. Nezapisujte hodnotu do příkazové historie, adresy ani repozitáře. API spusťte s `--unix` a poznamenejte si vypsanou cestu k socketu. Nenastavený, chybný nebo duplicitní token přístup nepovolí.
4. Ve stejném síťovém prostoru jako budoucí klient spusťte `python3 -I -S backend/newsrs/sandbox_visual_bridge.py --socket /cesta/k/audio.sock --dist frontend/visual-dist --scene-id UUID --allow-local-clients`. Most si vyžádá tentýž token přes skrytý terminálový vstup; přijímá také jeden řádek ze standardního vstupu. Cesta a UUID jsou příklady k nahrazení. Při izolovaném běhu musí být cesta k soukromému adresáři socketu do tohoto prostředí výslovně připojena pouze pro čtení. Most vypíše lokální adresu stránky; `--port` volí konkrétní port, jinak se vybere volný.

Volitelné zobrazení právě hlášené skladby vyžaduje **obě** nastavení: `NEWSRS_AGENT_VISUAL_NOW_PLAYING=1` u API a `--allow-current` u mostu. K vypsané adrese se pak připojí `&now_playing=1`. Token pro obraz tak navíc dovoluje číst aktuálně hlášený název skladby a její zdroj; implicitně zůstává tento přístup vypnutý. Hlášení pochází ze spolupracujícího prohlížečového přehrávače NewsRS nebo koordinovaného průběžného toku. Kvůli načítání a vyrovnávacím pamětem může být zpožděné nebo předcházet zvuku; není důkazem slyšitelného zvuku ani údajem o VLC, HLS nebo jiném externím přehrávači.

## Bezpečnost a omezení

Most naslouchá pouze na `127.0.0.1`, kontroluje vlastníka a oprávnění socketu a UID protějšího procesu. Přijímá jen omezené cesty, kanonické identifikátory, jeden byte Range a očekávané typy a délky odpovědí; jednotlivé médium je omezeno na 1 GiB. Cizí Origin, přeposílací a autorizační hlavičky a nesprávný Host odmítá. Běžné cookies prohlížeče ignoruje a neposílá je API ani zpět klientovi. Výstupní stránka používá omezující CSP; nebezpečné nebo přesměrované odpovědi API most nepředává. Počítá se nejvýše se čtyřmi současnými obsluhami, což není úplná ochrana před zahlcením.

API při každém otevření kontroluje vlastnosti souboru, tedy i u samostatných požadavků na části videa. Kontrolní otisk znovu počítá, pokud pro dané vlastnosti nemá platný výsledek v omezené paměťové cache. U velkých souborů může první nebo opakovaná kontrola způsobit výrazné prodlevy či vypršení časového limitu; zátěž ani plynulost přehrávání dlouhých videí zatím změřena nebyla.

**HTTP most nemá vlastní přihlášení.** `--allow-local-clients` výslovně potvrzuje, že stránku, vybranou scénu a její média mohou číst procesy schopné dosáhnout daného loopbacku a znající jejich adresy. Pokud je povolena skladba, platí to i pro její aktuální metadata. Kontrola hlaviček, socketu ani původu nenahrazuje autentizaci nebo izolaci vůči jinému procesu stejného uživatele. Vyhodnocení oprávnění je k okamžiku otevření média; probíhající přenos může po změně scény doběhnout. Most nevytváří šifrovaný vzdálený přístup ani audit a nezabezpečuje běžné API.

Samostatný `flatpak run` zpravidla vytváří vlastní síťový prostor; dva nezávislé běhy proto automaticky nepropojí most s OBS. Most se nespouští automaticky a bezpečný společný běh se skutečným OBS ani jeho prohlížečový zdroj zatím nejsou dokončeny. Dosavadní omezení spouštění testovacího OBS dle [evidence integrací](2026-11-02-integrace.md) dál platí. Žádné živé vysílání ani synchronizace zvuku a obrazu nebyly ověřeny.

## Ověření

- Skutečný prohlížeč na hostiteli načetl sestavenou stránku, scénu a syntetický obrázek, zobrazil jeho popisek a po zastavení testovacího API přešel na náhradní obrazovku. Zjištěné lokální cookies se po opravě nepředávají dál.
- V nainstalovaném OBS Flatpak runtime se bez spuštění OBS, bez sítě, displeje, audia a zařízení načetly přes most stránka, sestavený JavaScript/CSS a umělý obrázek; obsah obrázku odpovídal a jiné médium bylo odmítnuto. Hostitelský síťový endpoint z odděleného Flatpaku dosažitelný nebyl.
- Ve stejném izolovaném runtime vytvořil FFmpeg malé umělé H.264 MP4 a následně jej dekódoval z mostu i přímo ze souboru; výsledné snímky se shodovaly. Nejde o ověření video kodeků v prohlížeči OBS.
- Automatické testy používají oddělenou databázi a ověřují rozsah tokenů, změnu scény, část souboru, HEAD, vypnutá a zapnutá metadata, cookies a odmítnutí chybných odpovědí. Flatpak část se spouští výslovně: `NEWSRS_TEST_FLATPAK=1 PYTHONPATH=backend .venv/bin/pytest -q backend/tests/test_sandbox_visual_bridge.py -k flatpak`.

Úkoly NEWSRS-005, 025, 035 a 038 zůstávají otevřené. Windows a vlastní instalační balíky nebyly tímto pokusem ověřeny.
