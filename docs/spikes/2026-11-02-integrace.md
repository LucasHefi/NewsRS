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
- `python3 tools/probes/obs_integration_smoke.py` vytvořil dočasný profil, heslo a systémový OBS ve virtuálním displeji; hostitelský proces i Python v OBS Flatpaku navázaly autentizované obs-websocket spojení, úspěšně provedly `GetVersion`, `GetStreamStatus` a `GetSourceFilterKindList`. OBS hlásil neaktivní výstup. Nebylo spuštěno vysílání ani použito existující nastavení uživatele. Test neověřuje přenos médií, scény, zvuk, autentizaci finální aplikace nebo běh OBS ve Flatpaku jako serveru.
- Tyto testy vyžadují skutečný přístup k GPU a možnosti Flatpaku; izolované prostředí této relace zařízení a vnořené namespaces skrylo, proto byly provedeny přímo v systému. Skripty jsou experimentální a nenahrazují bezpečnostní ani integrační test produktu.

## VST a licence

- V nainstalovaném systémovém OBS `obs-vst.so` chybí; běžící izolovaný OBS v seznamu filtrů VST žádný nenabídl. OBS Flatpak obsahuje `/app/lib/obs-modules/core/obs-vst.so`, což samo o sobě nedokazuje načtení konkrétního pluginu ani funkční audio. V jeho nastavení je `VST_PATH=/app/extensions/Plugins/vst`. V běžných uživatelských a systémových složkách VST nebyl při omezeném prohledání nalezen plugin. To nevylučuje instalaci jinde.
- Upstream OBS [uvádí VST 2.x filtr a linuxové cesty](https://github.com/obsproject/obs-studio/blob/master/plugins/obs-vst/obs-vst.cpp), ale dostupnost závisí na konkrétním sestavení. [Steinberg uvádí](https://steinbergmedia.github.io/vst3_dev_portal/pages/VST%2B3%2BLicensing/VST3%2BLicense.html), že VST 3 SDK od verze 3.8 podléhá MIT; před volbou konkrétního hostu je nutné ověřit přesnou revizi, závislosti, pluginy a ochranné známky. Práva k VST2 je nutné ověřit samostatně.
- Stále chybí konkrétní VST2 a VST3 plugin, otestovaný VST3 host, audio routing, latence, pád/bypass i nativní Windows. NEWSRS-006 není splněn.

## Zbylé kroky

- NEWSRS-001: doplnit test skutečně funkčních kodeků a porovnat cílový Ubuntu 24.04 i Windows. Inventura výše popisuje tento stroj.
- NEWSRS-005: prověřit skutečný model a jeho soubory, oddělený worker v balíku NewsRS, mediální cestu do OBS, běh při enkódování a podporované operační systémy; teprve pak rozhodnout o balení.
- NEWSRS-007: po obnovení přihlášení vlastníkem bylo v prostředí se síťovým přístupem ověřeno přihlášení LucasHefi a vytvořen soukromý GitHub repozitář `LucasHefi/NewsRS`; API potvrdilo vlastníka a `private: true`. Test `gh` v omezeném prostředí hlásil neplatný token, ale současně se nedokázal připojit k síti, proto jej nelze používat jako důkaz neplatnosti tokenu. Vlastník rozhodnutí o licenci aplikace zatím odložil. Úkol kvůli tomuto otevřenému rozhodnutí zůstává otevřený.
