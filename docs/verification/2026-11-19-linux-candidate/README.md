# NewsRS 20261119.3 · místní Linux kandidát

Kandidát zahrnuje [potvrzení ručních změn textů](../2026-11-18-receipts-candidate/README.md), [potvrzení rozhodnutí o skladbě](../2026-11-19-track-decision/README.md) a [obnovu přidání z Generování](../2026-11-19-playlist-from-generation/README.md). Navíc dává fokus potvrzenému výsledku playlistu, pokud uživatel otevřel kontrolu a mezitím se jinam nepřesunul. Orca v oddělené relaci s Chromiem při 390 px vyslovila výpadek, tlačítko „Ověřit v Playlistu“ i potvrzení výsledku. Před úpravou přečetla pouze první dvě informace.

## Balíky a instalace

- DEB `data/build/newsrs-prototype_20261119.3_amd64.deb`
- Flatpak `data/build/newsrs-prototype_20261119.3_x86_64.flatpak`
- Integrita balíků `packages.sha256`, zmrazené zdroje a testovací podklady `source.sha256`.

Řiďte se [místním instalačním postupem a zálohou před aktualizací](../2026-11-18-linux-candidate/README.md), s názvy a otisky tohoto kandidáta. Ověřený DEB cílový formát je Ubuntu 26.04 amd64, Flatpak používá Freedesktop Platform 26.08 x86_64 a pro YuE2 samostatný hostitelský worker. Databáze používá schéma `0117_local_lyric_receipts`. Přechod z větví se starším schématem provádějte se zálohou z původní verze.

První start v odděleném profilu a porovnání JS a backendu s otisky zmrazených podkladů prošly u obou balíků. Při přechodu 20261119.2 → 20261119.3 se v izolovaném testu DEB zachovala syntetická data po rozbalení aktualizace a odebrání. Samostatná instalace Flatpaku ověřila integritu SQLite, zachování dat, shodu LICENSE a NOTICE a odebrání balíku. Místní systémová instalace uživatele je stále dřívější verze. Kandidát je určen k internímu místnímu ověření.

[Inventář závislostí](package-inventory.json) pochází přímo z obou balíků a potvrzuje stejných 46 distribucí Pythonu a čtyři knihovny frontendu. Zahrnuje licence z metadat, otisky přiložených licencí, runtime Flatpaku a systémové závislosti DEB. Sedm Python distribucí používá v metadatech klasifikátory licence a licenční soubory. Práva k distribuci celé sestavy, vah, SDK, pluginů a médií patří do NEWSRS-041.

## Ověření

- Chromium s reálným místním backendem ve dvou izolovaných sondách prokázal obnovu přesného rozhodnutí i nejistého přidání v kódu přímo z rozbaleného DEB.
- 72 průchodů po devíti stránkách v tmavém a světlém motivu při 320, 390, 720 a 1440 px ověřilo hlavní fokus, šířku obsahu a absenci hlášených chyb JavaScriptu. Osm snímků zachycuje Generování a Playlist. Širší vizuální a čtečkový průchod je v [důkazech 20261118.2](../2026-11-18-linux-candidate/README.md). Prošlo 28 frontendových testovacích souborů.
- Rozdíl mezi 20261119.1 a 20261119.3 se týká webu a prohlížečových sond. Backend a jeho pytest sady jsou shodné po bytech. [Úplná backendová regrese](../2026-11-19-track-decision/README.md#balíky-a-regrese) proto používá tuto společnou zmrazenou sadu. Její výsledek a důvody přeskočení se vedou odděleně.

Balíky 20261119.3 prošly i celým místním řetězcem s Ollama, YuE2 na RTX 3070, Flatpakem a privátním OBS 33.0.1. Zvuk na privátním přijímači měl korelaci 0,9701 při překryvu 7,55 s. Obnovený WAV má stejný kontrolní součet jako originál. Výsledky jsou v `logs/newsrs-20261119-a11y-pipeline.log`.
