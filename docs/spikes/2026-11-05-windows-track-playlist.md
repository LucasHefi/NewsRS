# Windows: čtení skladeb a playlistu

## 5. 11. 2026 — syntetický WAV přes aplikační API

Čtení uložené skladby na Windows nyní používá chráněnou složku, odmítá přesměrovanou cestu a soubory s více pevnými odkazy a při každém otevření ověřuje obsah podle uloženého SHA-256. Stejnou cestu používají schválení a playlist. Stávající složka s jinými než očekávanými soukromými oprávněními se odmítne; aplikace její oprávnění sama nemění. Tato ochrana neizoluje aplikaci od dalších procesů stejného uživatele ani správce.

[Test 41959980427](https://github.com/LucasHefi/NewsRS/actions/runs/41959980427) na jednorázovém Windows Serveru 2025 vytvořil syntetický WAV a databázový záznam, přímým testovacím klientem instalované aplikace načetl celý soubor i jeho část, schválil skladbu, přidal ji do playlistu a načetl totožné audio z playlistu. Odmítl také změněný soubor a další pevný odkaz. Prošlo 31 cílených linuxových testů.

Zkouška neprokázala slyšitelné přehrání, prohlížečový přehrávač, Windows 11, GPU ani generování skladby ve Windows. Soubor byl vytvořen testem, nikoli hudebním enginem. Windows obnova a záloha zůstávají vypnuté. NEWSRS-019, 022, 023 a 039 zůstávají OPEN.
