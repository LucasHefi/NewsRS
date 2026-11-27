# NewsRS – výstup zvuku do OBS a nezávislý odposlech

Schváleno 19. 11. 2026 · Obsidian FR-19 · TaskNotes NEWSRS-048 až NEWSRS-055

## Co má uživatel umět

V **Streamu → Zvukový výstup** vybere zařízení, na které NewsRS posílá zvuk vysílaného playlistu. Může zvolit systémové zařízení jako USB zvukovku nebo virtuální zařízení **NewsRS → OBS**. Ve virtuálním režimu OBS zachytává zvuk playlistu a reproduktory i sluchátka jsou při vypnutém odposlechu tiché. OBS nadále spouští a řídí samotné vysílání.

- **Hlavní výstup** vybírá konkrétní dostupné zařízení a ukazuje jeho aktuální stav.
- **Odposlech** lze kdykoli během přehrávání zapnout a vypnout přímo ve Streamu. Při prvním nastavení i po novém spuštění NewsRS začíná vypnutý. Vybranou kartu odposlechu si aplikace pamatuje, stejně jako hlavní výstup a hlasitost odposlechu.
- **Zařízení odposlechu** je samostatný výběr, například USB sluchátka, i když je jako hlavní výstup nastavená virtuální zvukovka. Aplikace nedovolí vybrat stejný výstup ani dvojici zařízení, která by vrátila zvuk zpět do vysílací větve.
- **Hlasitost odposlechu** upravuje jen sluchátka či reproduktory. Hlasitost pro diváky se řídí ve směšovači OBS. Zapnutí, vypnutí ani změna zařízení odposlechu nesmí pozastavit playlist či změnit zvuk v OBS.
- Stav panelu rozlišuje aktivní výstup, vypnutý odposlech, chybějící zařízení a chybu. Informace o otevřeném výstupu potvrzuje směrování z NewsRS. Příjem signálu se ověří na měřiči a místním záznamu v OBS.

## Jak to zapojit

```text
Playlist NewsRS → jeden přehrávač → hlavní výstup → OBS
                                  ↘ odposlech → zvolená zvuková karta
```

Při volbě fyzického hlavního výstupu zvuk normálně hraje na daném zařízení. Pro požadovaný tichý provoz se vybere virtuální hlavní výstup. OBS a NewsRS v této variantě běží na stejném počítači.

**Linux, první cílový balík DEB.** V uživatelské relaci vytvořit pojmenovaný virtuální výstup pomocí `module-null-sink` přes kompatibilní rozhraní PipeWire-Pulse. NewsRS zapisuje PCM přímo do zvoleného výstupu. OBS ve scéně zachytává monitor virtuálního výstupu přes zdroj PulseAudio. Systémový výchozí výstup dál slouží ostatním aplikacím. V OBS se pro tento zdroj ponechá odposlech vypnutý a v testovací scéně se vyřadí duplicitní zachytávání přes Desktop Audio nebo stávající zvukový most. [PipeWire Null Sink](https://docs.pipewire.org/page_pulse_module_null_sink.html) · [Správa modulů PipeWire-Pulse](https://docs.pipewire.org/devel/page_pulse_modules.html) · [Zvukové zdroje OBS](https://obsproject.com/kb/audio-sources/)

**Linux Flatpak.** Ověřit samostatně. Současný balík NewsRS nedeklaruje socket PulseAudio. Navržená cesta je obsloužit virtuální zařízení a zvukové výstupy pomocníkem v uživatelské relaci hostitele. NewsRS s ním komunikuje přes úzce vymezené lokální rozhraní. Pro podporu balíku je potřeba ověřit instalaci pomocníka, práva, opětovné připojení a viditelnost virtuálního zařízení v použitém balíku OBS. [Nastavení práv Flatpaku](https://docs.flatpak.org/en/latest/sandbox-permissions.html) · [Sestavení současného balíku](../../tools/build_linux_flatpak.py)

**Windows.** Nabídnout systémové výstupy přes MMDevice a přehrávat do zvolených zařízení přes WASAPI. Pro virtuální cestu použít uživatelsky nainstalovaný ovladač, například VB-CABLE. NewsRS vybere `CABLE Input` a OBS ve scéně vybere `CABLE Output` jako **Audio Input Capture**. Systémová volba **Poslouchat toto zařízení** zůstává vypnutá, aby lokální poslech řídil přepínač NewsRS. Instalace vlastního ovladače ani přibalení cizího ovladače nejsou součástí návrhu. Jde o samostatný cíl po ověření Linuxu. [Microsoft MMDevice](https://learn.microsoft.com/en-us/windows/win32/coreaudio/device-properties) · [VB-CABLE](https://vb-audio.com/Cable/) · [Zvukové zdroje OBS](https://obsproject.com/kb/audio-sources/)

## Napojení na současný NewsRS

V Přehledu a Playlistu dnes sdílený přehrávač přehrává přes HTML audio. Stávající průběžný most už čte schválené skladby jako stereo PCM na 48 kHz, pracuje se změnami playlistu a posílá vzorky do FFmpeg. Doporučená cesta je použít jeho logiku pro frontu, autorizaci a stav a doplnit místní zařízení jako další způsob výstupu. Je potřeba ověřit oddělení práce s playlistem od HTTP obsluhy a kodéru. V UI má pořád běžet jedna přehrávací relace. Stávající zámek přehrávání má zabránit souběhu s prohlížečovým přehrávačem i spravovaným průběžným mostem. [Ovládání přehrávače](../../frontend/src/PlaylistPlayback.tsx) · [Průběžný zvukový most](../../backend/newsrs/sandbox_live_audio.py) · [Zámek přehrávání](../../backend/newsrs/playback_lease.py)

Místní výstup bere jeden zdroj PCM. Hlavní větev určuje tempo. Odposlech dostává kopii přes vlastní omezený buffer s vyrovnáním rozdílu hodin zařízení. Zpožděné, uspané nebo odpojené zařízení odposlechu hlavní větev neblokuje. Otevření či uzavření odposlechu probíhá s krátkým náběhem nebo útlumem proti lupnutí. Náhledy skladeb z Knihovny a Generování se do vysílací větve nezapojují.

Výběr se uloží s identifikátorem zařízení na konkrétním počítači. Změna hlavního zařízení je v první verzi dostupná po zastavení přehrávání. Při ztrátě výslovně vybraného hlavního zařízení aplikace pozastaví přehrávání a vyžádá potvrzení obnovení. Nepřesměruje zvuk na systémové reproduktory. Při ztrátě zařízení odposlechu hlavní zvuk běží dál a panel nabídne nové připojení odposlechu.

## Podmínky přijetí

1. V testovací scéně OBS se s vypnutým odposlechem nahraje stereo signál přímo z virtuálního zařízení. Na fyzickém výstupu NewsRS je ticho a běžný systémový zvuk se do záznamu nepřimíchá. Náhled skladby z Knihovny nebo Generování se ve vysílací větvi neobjeví.
2. Během souvislého testovacího signálu se odposlech vícekrát zapne, vypne a přepne na jinou kartu. Obě karty reagují podle zvolené konfigurace. Záznam OBS prokáže, že přepnutí ani regulace hlasitosti odposlechu nevytvořily mezeru, zdvojení či změnu úrovně hlavního signálu.
3. Odpojení zařízení odposlechu neovlivní záznam v OBS. Při výpadku virtuálního nebo jiného hlavního zařízení se zobrazí závada a bez pokynu uživatele se zvuk neozve z náhradního výstupu.
4. Po restartu jsou zařízení zapamatovaná a odposlech je vypnutý. Aplikace obnoví seznam zařízení a pozná nedostupný uložený výstup. Ověří se i směrování hlavního zvuku přímo do fyzické karty.
5. Přehled a Playlist ovládají stejnou relaci. Ověří se přehrání, pauza, přeskočení, přechod mezi skladbami, úbytek a přidání položek podle pravidel playlistu a ochrana proti druhému spravovanému přehrávači. Zkouška s OBS zahrnuje i delší běh s rozdílnými zařízeními, aby odhalila narůstající zpoždění nebo pravidelné výpadky.

## Stav ověření

Dokumentace PipeWire, OBS a Windows potvrzuje dostupnost potřebných systémových rozhraní. Prohlídka repozitáře potvrdila společný přehrávač a existující PCM cestu. Přímé spojení s živou relací PipeWire z pracovního prostředí nebylo dostupné, takže virtuální zařízení ani souběžný odposlech nebyly prakticky ověřeny. Prvním krokem po schválení bude zkouška se syntetickým stereo signálem, skutečným OBS a dvěma výstupy na Linuxu. Výsledek potvrdí volbu technologie pro integraci do NewsRS.
