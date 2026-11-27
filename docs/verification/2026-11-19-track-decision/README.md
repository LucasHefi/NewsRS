# Obnova rozhodnutí o skladbě a Linux kandidát 20261119.1

Generování ukládá identifikátor rozhodnutí a očekávanou revizi do relace před odesláním. API uloží pod tímto identifikátorem původní rozhodnutí ve stejné databázové transakci jako případné automatické přidání do playlistu. Dohledání po reloadu používá čtecí požadavek a kontroluje skladbu, identifikátor, rozhodnutí a číslo revize. Další zásah do skladby výsledek v historii nepřepíše. Aktuální pořadí a obsah lze zkontrolovat v Playlistu. Při dočasně chybějícím potvrzení zůstane možnost dalšího dohledání nebo vědomého přechodu k ruční kontrole aktuálního stavu.

- Chromium při 390 px nad skutečným lokálním backendem a oddělenou databází potvrdil výpadek odpovědi až po zápisu, reload, dočasné 404, následné nalezení přesného rozhodnutí vedle novější změny, jedinou hlášku, ovládání klávesou Enter a návrat fokusu do knihovny. Historie ve zkoušce obsahuje právě čtyři očekávané změny.
- Prošlo 27 cílených backendových testů playlistu, agentních rozhodnutí a ochrany VST3, 28 frontendových testovacích souborů a oba buildy. Test ochrany VST3 nyní vytváří vlastní dočasný kořen.
- Kandidát zahrnuje i [obnovu ručních zápisů textů](../2026-11-18-receipts-candidate/README.md) a [úpravu fokusu po dohledání textu](../2026-11-18-lyric-receipt-focus/README.md). Schéma zůstává `0117_local_lyric_receipts`.

## Balíky a regrese

- DEB `data/build/newsrs-prototype_20261119.1_amd64.deb`
- Flatpak `data/build/newsrs-prototype_20261119.1_x86_64.flatpak`
- Otisky obou balíků jsou v `packages.sha256`. Otisky zmrazených podkladů a testů jsou v `source.sha256`.
- Úplná backendová regrese běží v oddělené kopii uvedené v `/tmp/newsrs-20261118-soak/track-receipt-frozen-path`. Log zapisuje do `/tmp/newsrs-track-receipt-frozen-full.log`. Kopie obsahuje verzované příklady pluginů a prázdný adresář pro testovací přípravu. Pracovní verzi a skutečná uživatelská data tato zkouška nepoužívá.

- První místní start ověřil oba balíky včetně otisku zkompilovaného JS a modulu rozhodnutí. Chromium ověřil celý scénář obnovy také nad webem a backendem přímo z rozbaleného DEB.
- Izolované rozbalení DEB 20261118.3 → 20261119.1 zachovalo testovací data a ověřilo odebrání. Aktualizace Flatpaku v dočasné uživatelské instalaci navíc potvrdila integritu databáze, shodné LICENSE a NOTICE a zachování dat po odinstalaci. Hostitelská instalace zůstává na dřívější verzi.

## Reálný místní průchod

Nad stejnými otisky balíků prošly syntetické RSS, skutečný místní Ollama s `qwen2.5:7b-instruct`, YuE2 na RTX 3070, hostitelský pracovní proces DEB, Playlist z běžícího Flatpaku a záznam v odděleném OBS 33.0.1. Privátní RTMP přijímač zachytil obraz a 7,4 s překryvu zvuku s korelací 0,9121. Bylo potvrzeno zastavení přenosu. Obnovená záloha obsahovala zdroj, playlist a WAV se stejným SHA-256. Podrobnosti jsou v `logs/newsrs-20261119-flatpak-pipeline.log`.

[Navazující obnova přidání z Generování](../2026-11-19-playlist-from-generation/README.md) má vlastní otisky mimo tyto balíky.

První úplný běh byl dokončen s 2393 úspěchy a 27 přeskočeními. Jediný neúspěch se týkal zastaralého generovaného rejstříku MCP. [Log](logs/backend-frozen-first-run.log). Nový běh nad shodným backendem a opraveným rejstříkem vede [20261119.4](../2026-11-19-draft-candidate/README.md).
