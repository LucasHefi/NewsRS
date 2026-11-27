# Směrování zvuku z NewsRS Flatpaku do OBS

NEWSRS-054 · FR-19

## Instalace

Pro lokální balík potřebujete Flatpak NewsRS sestavený z této verze, přihlášenou linuxovou relaci se systemd a PipeWire-Pulse, hostitelský Python 3 a `libpulse.so.0`. Pomocníka nainstalujte ze stejné revize repozitáře pod svým uživatelským účtem.

```sh
python3 tools/install_linux_audio_helper.py
systemctl --user status newsrs-audio.socket
```

Instalátor uloží pomocníka do `~/.local/lib/newsrs-audio/helper.pyz` a jeho jednotky do uživatelského adresáře systemd. První připojení k socketu spustí službu. Po instalaci pomocníka otevřete nový běh Flatpaku, aby byl adresář socketu dostupný uvnitř sandboxu. Socket i služba jsou svázané s grafickou relací přes `graphical-session.target`.

## Připojení a obnova

1. Ve Streamu v panelu **Zvukový výstup** vytvořte a vyberte **NewsRS → OBS**.
2. V OBS přidejte **Zachytávání vstupu zvuku (PulseAudio)** a vyberte `newsrs_obs.monitor`. U zdroje ponechte odposlech v OBS vypnutý. Pro kontrolní záznam ztlumte nebo vypněte globální zvukové vstupy OBS.
3. Spusťte playlist. Pro místní poslech vyberte fyzickou zvukovku a zapněte **Odposlech** v NewsRS. Po jeho výpadku vyberte dostupnou kartu a odposlech znovu zapněte.
4. Při výpadku pomocníka zkontrolujte stav uživatelského socketu a povolení Flatpaku. Když panel znovu nabídne uložený výstup, přehrávání obnovte ručně. Pokud se restartoval i PipeWire a virtuální zařízení chybí, obnovte ho nejdřív v panelu a v OBS podle potřeby vyberte zdroj znovu.

Oprávnění balíku `--filesystem=xdg-run/newsrs-audio:ro` zpřístupňuje adresář jediného Unix socketu. Služba ověřuje UID protistrany. Rozhraní obsluhuje seznam výstupů, vytvoření výstupu NewsRS a přehrávání stereo PCM 48 kHz na výslovně vybraném výstupu. Každá zvuková větev má vlastní spojení. Oprávnění k mikrofonu, obecný přístup k PulseAudio a spouštění příkazů na hostiteli zvuková služba nepotřebuje. [Oprávnění sandboxu Flatpak](https://docs.flatpak.org/en/latest/sandbox-permissions.html)
