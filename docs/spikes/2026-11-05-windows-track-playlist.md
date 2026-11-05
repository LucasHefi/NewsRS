# Windows: čtení skladeb a playlistu

## 5. 11. 2026 — syntetický WAV přes aplikační API

Čtení uložené skladby na Windows nyní používá chráněnou složku, odmítá přesměrovanou cestu a soubory s více pevnými odkazy a při každém otevření ověřuje obsah podle uloženého SHA-256. Stejnou cestu používají schválení a playlist. Stávající složka s jinými než očekávanými soukromými oprávněními se odmítne; aplikace její oprávnění sama nemění. Tato ochrana neizoluje aplikaci od dalších procesů stejného uživatele ani správce.

[Test 41959980427](https://github.com/LucasHefi/NewsRS/actions/runs/41959980427) na jednorázovém Windows Serveru 2025 vytvořil syntetický WAV a databázový záznam, přímým testovacím klientem instalované aplikace načetl celý soubor i jeho část, schválil skladbu, přidal ji do playlistu a načetl totožné audio z playlistu. Odmítl také změněný soubor a další pevný odkaz. Prošlo 31 cílených linuxových testů.

Zkouška neprokázala slyšitelné přehrání, prohlížečový přehrávač, Windows 11, GPU ani generování skladby ve Windows. Soubor byl vytvořen testem, nikoli hudebním enginem. Windows obnova a záloha zůstávají vypnuté. NEWSRS-019, 022, 023 a 039 zůstávají OPEN.

## Prohlížečový přehrávač

[Test 41960583131](https://github.com/LucasHefi/NewsRS/actions/runs/41960583131) spustil nainstalovaný NewsRS na jednorázovém Windows Serveru 2025 nad oddělenými zkušebními daty. Šestisekundový syntetický stereo tón byl schválen a přidán do playlistu; automatizovaný Chrome spustil přehrávání v rozhraní a ověřil posun času přehrávače přes jednu sekundu, šestisekundovou délku a neztišený stav prvku. Prošlo 28 souvisejících linuxových testů.

Jde o kontrolu stavu prohlížeče, nikoli o poslech, záznam fyzického výstupu, dokončení celé skladby, hudební generování, Windows 11 či přehrání v OBS. Další omezení a otevřené úkoly trvají.
