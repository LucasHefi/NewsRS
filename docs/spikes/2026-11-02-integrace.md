# NEWSRS-001, 005, 006 a 007: dílčí ověření 2. 11. 2026

Toto je evidence experimentu, nikoli potvrzení dokončení milníku M0 nebo aplikace.

## Prostředí

- Ubuntu 26.04.1 LTS x86_64, kernel 7.0.0-42-generic; 60 GiB RAM, v okamžiku měření 31 GiB dostupných; pracovní disk 549 GB volných. Hodnoty jsou momentální.
- NVIDIA GeForce RTX 3070, ovladač 595.99.02, 8192 MiB VRAM; při měření 1773 MiB obsazeno, 6067 MiB volných.
- Flatpak 1.16.6, `com.obsproject.Studio` 33.0.1, commit `28b32b8f9e50b4fc6564266312cce8af79d22b72a2f39ba1556c7cbb516563ec`, runtime `org.freedesktop.Platform/x86_64/26.08`, commit `df26daaf9d07610b4a72cc4585566194051275ac68396597b06474396f66427c`.
- Systémový OBS 32.1.0-0ubuntu3 obsahuje obs-websocket 5.7.2, moduly `obs-nvenc`, `obs-x264` a `obs-ffmpeg`. Přítomnost modulů nedokazuje funkční encoding. Příkaz `ffmpeg` v PATH je nefunkční odkaz na chybějící Python prostředí, a neosvědčuje dostupnost samostatného FFmpeg.

## GPU, soubory a OBS

- `python3 tools/probes/cuda_probe.py` úspěšně inicializoval CUDA a přenesl kontrolní data do paměti GPU a zpět. Stejný skript prošel uvnitř existujícího OBS Flatpaku s `--nodevice=all --device=dri --nofilesystem=host` a výslovně připojeným adresářem skriptu pouze pro čtení. Jde o malý CUDA smoke test, nikoli kernel, inference, NewsRS worker ani srovnání výkonu.
- `python3 tools/probes/flatpak_filesystem_smoke.py` ověřil, že výslovně připojený testovací soubor lze číst, nelze zapisovat do povolené složky a sousední nepovolený soubor nelze číst. To není test skutečných vah ani portálu pro jejich výběr. Použitý OBS Flatpak má ve výchozím stavu širší oprávnění `devices=all` a `filesystem=host`; experiment je jednorázově omezil, neměnil uživatelská oprávnění a nedokazuje nastavení budoucího NewsRS Flatpaku.
- `python3 tools/probes/obs_integration_smoke.py` vytvořil dočasný profil, heslo a systémový OBS ve virtuálním displeji; hostitelský proces i Python v OBS Flatpaku navázaly autentizované obs-websocket spojení, úspěšně provedly `GetVersion`, `GetStreamStatus` a `GetSourceFilterKindList`. OBS hlásil neaktivní výstup. Nebylo spuštěno vysílání ani použito existující nastavení uživatele. Test neověřuje přenos médií, zvuk ani autentizaci finální aplikace.
- Tyto testy vyžadují skutečný přístup k GPU a možnosti Flatpaku; izolované prostředí této relace zařízení a vnořené namespaces skrylo, proto byly provedeny přímo v systému. Skripty jsou experimentální a nenahrazují bezpečnostní ani integrační test produktu.

## VST a licence

- V nainstalovaném systémovém OBS `obs-vst.so` chybí; běžící izolovaný OBS v seznamu filtrů VST žádný nenabídl. V dočasném profilu OBS Flatpaku 33.0.1 / obs-websocket 5.7.6 dostupný `vst_filter` byl. Výchozí nastavení Flatpaku používá `VST_PATH=/app/extensions/Plugins/vst`. V běžných uživatelských a systémových složkách VST nebyl při omezeném prohledání nalezen plugin; to nevylučuje instalaci jinde.
- Pro test byly do `/tmp` staženy a rozbaleny balíčky Ubuntu LSP 1.2.27-1 (`lsp-plugins-vst`, `lsp-plugins-vst3`) a Carla 2.5.10-0ubuntu4 se závislostmi, bez systémové instalace. Carla `carla-discovery-native` rozpoznala VST2 `Compressor Stereo` se dvěma vstupy a dvěma výstupy; oddělený proces s Xvfb dokončil scan VST3 sady 194 efektů, včetně stejného stereo kompresoru. Scan prokazuje detekci, ne průchod audio signálu.
- `python3 tools/probes/obs_flatpak_smoke.py /cesta/k/lsp-plugins.vst/compressor-stereo.so` v izolovaném OBS Flatpaku založil testovací scénu, zdroj a VST2 filtr, ověřil uloženou cestu a mapování knihovny pluginu v procesu. Nebyl přiveden ani změřen zvuk, nebyl testován editor/preset, latence ani pád; mapování knihovny samo o sobě neprokazuje správné zpracování audia. Reprodukce vyžaduje vedle pluginu i `liblsp-plugins-vst2.so` ze stejného balíčku.
- Ve zvláštním dočasném procesu byl navíc LSP Compressor Stereo VST2 spuštěn jednoduchým experimentálním hostem proti 300 blokům 512 stereo vzorků sinusovky 440 Hz při 48 kHz. Výstup byl konečný a nenulový, energie vstupu 98304,003, výstupu 29326,630 a energie rozdílu 20428,132 (součet čtverců obou kanálů); neobjevily se NaN/Inf. Jde o důkaz zpracování v tomto samostatném hostu, nikoli o audio cestu OBS, měření kvality či latence. Zdroj hostu a GPL hlavička z OBS zůstaly pouze v `/tmp/newsrs-vst-spike`, nejsou součástí projektu; po smazání dočasné složky není tento jednotlivý experiment z repozitáře plně reprodukovatelný.
- SHA-256 balíčků: Carla `e0cb6b11558412e11f774e00f6416ce08d7c4688122322a0cb60042fd56e5582`; LSP VST2 `86d199f049208f683000af7c35f7a5ab296374c7417900a6490c1a356fc7deac`; LSP VST3 `90b437d9a3419d2d152ad3af1b64eaeab4121353694be267511c47d2ced56639`. Soubory pluginů nejsou součástí repozitáře. Metadata balíčku Carla uvádějí GPL-2+ a LSP LGPL-3+ s dalšími komponentami; nejde o závěr o slučitelnosti a distribuci budoucí aplikace.
- Upstream OBS [uvádí VST 2.x filtr a linuxové cesty](https://github.com/obsproject/obs-studio/blob/master/plugins/obs-vst/obs-vst.cpp), ale dostupnost závisí na konkrétním sestavení. [Steinberg uvádí](https://steinbergmedia.github.io/vst3_dev_portal/pages/VST%2B3%2BLicensing/VST3%2BLicense.html), že VST 3 SDK od verze 3.8 podléhá MIT; před volbou konkrétního hostu je nutné ověřit přesnou revizi, závislosti, pluginy a ochranné známky. Práva k VST2 je nutné ověřit samostatně.
- Stále chybí ověření skutečného audio zpracování VST2/VST3, hostování VST3 v cílové architektuře, audio routing, latence, pád/bypass i nativní Windows. NEWSRS-006 není splněn.

## Zbylé kroky

- NEWSRS-001: doplnit test skutečně funkčních kodeků a porovnat cílový Ubuntu 24.04 i Windows. Inventura výše popisuje tento stroj.
- NEWSRS-005: prověřit skutečný model a jeho soubory, oddělený worker v balíku NewsRS, mediální cestu do OBS, běh při enkódování a podporované operační systémy; teprve pak rozhodnout o balení.
- NEWSRS-007: po obnovení přihlášení vlastníkem bylo v prostředí se síťovým přístupem ověřeno přihlášení LucasHefi a vytvořen soukromý GitHub repozitář `LucasHefi/NewsRS`; API potvrdilo vlastníka a `private: true`. Test `gh` v omezeném prostředí hlásil neplatný token, ale současně se nedokázal připojit k síti, proto jej nelze používat jako důkaz neplatnosti tokenu. Vlastník rozhodnutí o licenci aplikace zatím odložil. Úkol kvůli tomuto otevřenému rozhodnutí zůstává otevřený.
