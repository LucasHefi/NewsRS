# Přidání z Generování a dohledání výsledku v Playlistu

Fronta generování, Knihovna skladeb a Playlist používají stejný zápis s očekávanou revizí. Před odesláním se do relace uloží přesný stav a požadovaná změna. Po reloadu zůstane v původním panelu odkaz na Playlist. Pokud aktuální revize i celé pořadí odpovídají změně, aplikace sledování ukončí. Při nejasném výsledku je potřeba potvrdit ruční kontrolu. Akce vyžadující pořadí po celou dobu používají revizní kontrolu serveru.

- Při šířce 390 px nad místním backendem se z Knihovny odeslalo přidání a server změnu uložil, odpověď však nahradil testovací výpadek. Po reloadu přetrvalo sledování i odkaz. Další pokus nevytvořil zápis. Playlist dohledal právě jednu položku na konci očekávaného pořadí.
- Z Fronty generování byl simulován výpadek bez zápisu. Playlist ponechal výsledek otevřený, dokud uživatel výslovně nepotvrdil kontrolu. Teprve pak šlo skladbu přidat.
- Klávesnicový test Playlistu při 390 px potvrdil fokus na Obnovit při konfliktu revizí, návrat k výběru po úspěchu a přesun na hledání při výpadku seznamu. Samostatná sonda při 320 px přesunula skladbu v seznamu 112 položek i při zapnutém filtru a ověřila celý odeslaný seznam identifikátorů.
- Prošlo 28 frontendových testovacích souborů, build a regrese sdíleného přehrávače včetně koordinace dvou karet, přerušení přehrávání náhledem, jedné hlášky v původním panelu a dohledání rozhodnutí o skladbě.

Jde o změnu pracovního stromu po sestavení [kandidáta 20261119.1](../2026-11-19-track-decision/README.md).
