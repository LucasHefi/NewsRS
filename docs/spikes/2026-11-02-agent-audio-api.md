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
