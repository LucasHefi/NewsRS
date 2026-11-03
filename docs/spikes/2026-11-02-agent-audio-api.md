# Oddělené místní API playlistu a audia – experiment

NEWSRS-035 je nadále **OPEN**. Samostatná služba `newsrs.agent_audio_api` poskytuje pouze dva druhy operací: `GET /api/v1/playlist` se samostatným tokenem pro seznam a `GET` nebo `HEAD /api/v1/playlist/entries/{id}/audio` s jiným tokenem pro audio. Před každým přenosem existující logika kontroluje zařazení do playlistu, schválení, aktuální text a zdroj i kontrolní součet souboru. Úplný WAV, HTTP Range a 416 fungují stejně jako u místního přehrávače. Seznam obsahuje uživatelská metadata; token pro seznam sám neopravňuje ke zvuku a naopak. Záznam ani token nezaručují vysílací práva.

## Spuštění a tokeny

Spouštějte ve složce projektu se stejným nastavením datové složky jako hlavní aplikaci. Následující příklad Bash vytvoří **dva různé náhodné tokeny** a uloží je do prostředí aktuálního shellu, aniž by je příkaz přímo vypsal. Vynecháním jedné proměnné se dané oprávnění neposkytne; neplatně utvořená hodnota či použití stejného tokenu pro obě oprávnění přístup zablokuje.

```bash
read -r NEWSRS_AGENT_PLAYLIST_TOKEN < <(PYTHONPATH=backend .venv/bin/python -m newsrs.agent_audio_api --generate-token)
read -r NEWSRS_AGENT_AUDIO_TOKEN < <(PYTHONPATH=backend .venv/bin/python -m newsrs.agent_audio_api --generate-token)
export NEWSRS_AGENT_PLAYLIST_TOKEN NEWSRS_AGENT_AUDIO_TOKEN
PYTHONPATH=backend .venv/bin/python -m newsrs.agent_audio_api
```

Služba používá `127.0.0.1:18766`; jiný místní port lze zvolit pomocí `--port`. Klient předává příslušný token pouze v hlavičce `Authorization: Bearer …`, nikoli v URL. Tokeny předávejte klientovi bezpečným kanálem a jen v rozsahu, který potřebuje; děděné prostředí může jinak předat obě oprávnění. Příkaz `--generate-token` samostatně vypisuje novou hodnotu na standardní výstup: tento výstup, prostředí procesu a případné kopie je třeba chránit. Prostředí může být viditelné procesům se stejným účtem či správcům a JavaScript ani operační systém nezaručuje bezpečné vymazání z paměti. Změna tokenu vyžaduje změnu prostředí a restart služby; již zahájený přenos může doběhnout. Tokeny služba sama neukládá do databáze, souborů ani záloh.

## Hranice zabezpečení

Podporovaný spouštěč naslouchá pouze na IPv4 loopbacku, nepoužívá proxy hlavičky a vypíná přístupový log. Služba odmítá nelokálního klienta, `Origin` a hlavičky `Forwarded`/`X-Forwarded-*`; chybějící či chybný token vrací 401, platný token bez daného oprávnění 403. Není podporováno spuštění za proxy, přes VPN, na veřejném rozhraní ani v prohlížeči. HTTP není šifrované, token nemá vlastní expiraci, správu jednotlivých uživatelů, omezení pokusů ani audit. Původní vývojové API a M3U na obvyklém portu zůstávají samostatně dostupné bez těchto tokenů; agent s přístupem k nim tedy může omezení tohoto rozhraní obejít. Samostatné API se nesmí považovat za zabezpečení celého počítače ani za hotový vzdálený přístup.

Místní úložiště zvuku nyní spoléhá na linuxové mechanismy práce se soubory; Windows, Flatpak, jiné klienty, obnovu po pádu a běžící stream při rotaci tokenu je třeba zvlášť ověřit. Změnu oprávnění, přenos zdroje mimo schválený playlist a účty streamovacích služeb tato služba nenabízí.

## Ověření

Automatické testy na oddělené databázi kontrolují chybějící, chybné a duplicitní tokeny, dvě různá oprávnění, změnu testovacího tokenu, zamítnuté proxy/origin/vzdálené spojení, nezveřejnění hodnoty v chybě a logu, celý WAV, částečný rozsah, 416, traversal a odmítnutí skladby po zrušení schválení. Samostatný lokální proces služby a HTTP klient se syntetickou skladbou ověřily skutečný přenos celého souboru a části i odmítnutí chybného oprávnění. Ověření neprokazuje zabezpečení vzdáleného přístupu ani externího MCP klienta.

## Soukromý unixový socket na Linuxu — 3. 11. 2026

Vedle výchozího TCP režimu lze tutéž experimentální službu na Linuxu spustit s `--unix`: například z adresáře `backend` příkazem `../.venv/bin/python -m newsrs.agent_audio_api --unix`, po bezpečném nastavení potřebných tokenů v prostředí podle předchozího návodu. Příznaky `--unix` a `--port` se vylučují. Proces vytvoří vlastní nový dočasný adresář s oprávněním 0700 a v něm předem navázaný socket 0600, jehož cestu vypíše na standardní výstup. Přes socket se používá běžné HTTP se stejnou hlavičkou Bearer a stejnými oddělenými oprávněními pro playlist a zvuk; přístup přes socket sám o sobě nenahrazuje autentizaci. Podporovaný unixový spouštěč přijímá požadavek bez TCP adresy pouze v tomto režimu; ve výchozím TCP režimu chybějící adresa znamená odmítnutí. Není určen pro spuštění jiným serverem či kombinaci s TCP nasloucháním.

Při řádném SIGTERM nebo Ctrl+C se dočasný adresář odstraní. Pád nebo SIGKILL může zanechat nefunkční socket a adresář; další spuštění vždy zakládá nový. Oprávnění souborového systému nejsou izolací vůči jinému procesu stejného uživatele nebo správci; tokeny jsou v prostředí paměti služby a vyžadují bezpečné předání. Unixový socket lze cíleně připojit do Flatpaku pouze pro čtení, ale každý oprávněný proces, který dostane cestu a token, získá příslušnou schopnost. Vzdálený přístup, OAuth, identita druhého procesu, rotace bez restartu a bezpečnostní audit zůstávají nedokončené. Hlavní vývojové API a M3U jsou stále nezávislé a nemají tuto autentizaci.

Zkouška na Linuxu 7.0.0-42, Flatpaku 1.16.6, existujícím OBS Flatpaku 33.0.1 (commit `28b32b8f9e50b4fc6564266312cce8af79d22b72a2f39ba1556c7cbb516563ec`) a FFmpegu 8.1.3 spustila běžnou službu nad oddělenou databází a syntetickým schváleným stereo WAV (444 B, SHA-256 `5381d8e1a00f2dd2f53216e8e78c4ddd72c1af6372e93448a4a636fb12d0ed57`). Klientský Python uvnitř `--sandbox --no-session-bus --unshare=network`, bez displeje, audia a zařízení, dostal jen cestu k adresáři socketu připojenému `:ro` a fiktivní testovací tokeny na standardním vstupu. Přístup s tokenem pro nesprávný rozsah byl odmítnut, celý WAV a částečný Range prošly a FFmpeg uvnitř runtime dekódoval PCM se SHA-256 `a8b43bb393cd9a04210de95170bbff9cffb986204c6d3d393af14e7716885913`. Zápis do připojeného adresáře neprošel. Samostatný hostitelský testovací TCP server byl předtím ověřen z hostitele, z oddělené sítě Flatpaku ale dosažitelný nebyl. Zkouška používala pouze umělá data a neotevřela uživatelovu konfiguraci OBS.

Jde o důkaz přenosu a dekódování **klientským Pythonem a FFmpeg**, nikoli o integraci skutečného OBS. OBS zatím neumí tento HTTP přes unixový socket v NewsRS samo použít: není připravený ani ověřený bezpečný převod pro jeho mediální zdroj ve stejném síťovém prostoru. Scéna zůstává závislá na stávající TCP cestě a blokace spouštění testovacího OBS zůstává v platnosti. NEWSRS-005, 035 a 038 zůstávají OPEN. Opakování je záměrně výslovné: `NEWSRS_TEST_FLATPAK=1 PYTHONPATH=backend .venv/bin/pytest -q backend/tests/test_agent_audio_api.py -k flatpak_decodes` (pouze na Linuxu s daným nainstalovaným runtime).
