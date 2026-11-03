# Zkušební průchod od RSS k playlistu — 3. 11. 2026

Na Ubuntu 26.04.1 / RTX 3070 prošel lokální integrační pokus v samostatné dočasné databázi. Sonda přes API vytvořila zdroj, načetla syntetické RSS XML, vybrala zprávu, vytvořila prompt a požádala místní Qwen 2.5 7B Instruct o návrh českého textu. Programově jej pro účely testu schválila, zařadila hudební úlohu, počkala na její dokončení přes skutečný samostatný hostitelský dohled a YuE2 Q8 worker, schválila vzniklý návrh skladby a zařadila jej do playlistu. Kontrolovala návaznost na přesnou verzi zprávy, promptu a textu; data načtená z playlistu se shodovala kontrolním součtem s uloženým WAV.

Po zamítnutí zprávy se položka playlistu označila jako neaktuální a **nový** požadavek na její audio vrátil HTTP 409. Tato kontrola nedokazuje okamžité zastavení již načtených dat ani vyprázdnění vyrovnávací paměti OBS. Schválení textu, skladby a potvrzení podmínek modelu byly pouze součástí testu v odstraněné testovací databázi; nejde o rozhodnutí uživatele nebo potvrzení práv k použití.

Tři běhy vytvořily 479 936 stereo snímků při 48 kHz, tedy přibližně deset sekund; výsledné soubory měly 1 919 788 bajtů. V posledním běhu dosáhlo 11 z 959 872 vzorků hranice rozsahu PCM16; samotný počet neprokazuje slyšitelné zkreslení. Textový model v pozorovaných bězích vytvořil spíše oznamovací větu s označením testovacího zdroje než sloku. Úspěšný přenos proto **není důkazem kvality textu, zpěvu ani pravdivosti**. Jednotlivé výsledky a kontrolní součet poslední verze sondy jsou ve [strojové evidenci](evidence/2026-11-03-rss-music-pipeline.json); první dva běhy použily její předchozí verze bez úplného měření PCM.

Vstupní RSS síť byla nahrazena předem připraveným XML; nedošlo k načtení skutečného zdroje. Pro text byl použit vlastní dočasně spuštěný Ollama 0.32.5 v izolovaném procesu bez grafických zařízení, s připojeným modelem pouze pro čtení; síťový prostor sdílel s hostitelem kvůli místnímu API. Po dokončení textu se tato instance zastavila, poté běžel samostatný hudební worker. Dočasná databáze i WAV byly po testu odstraněny. Sonda nespouští OBS, přehrávač, fyzické zvukové zařízení ani skutečný stream. Není to test grafického rozhraní, cloudových účtů, běžného Flatpaku, Windows, komerčních práv ani dlouhodobého provozu. NEWSRS-010, 016, 018 a 023 zůstávají OPEN.

## Stejný řetězec až k HLS mostu

Další jediný běh rozšířené sondy použil stejnou dočasnou databázi od fiktivní zprávy a místně generovaného textu až k vytvořené skladbě a schválenému playlistu. Výslovně spuštěný aplikační HLS most vydal jednu AAC/MPEG-TS položku. Její bajty odpovídaly nezávislému převodu téhož vygenerovaného WAV stejným FFmpegem; zpětné dekódování poskytlo nenulové stereo. AAC je ztrátové, shoda převodů neznamená shodu zvukových vzorků s původním WAV. Po zamítnutí původní zprávy most odmítl nové požadavky na seznam i položku stavem 409, stejně jako přímé playlistové API. Již načtený obsah u klienta to zpětně neodvolá. Most se po zkoušce ukončil; [evidence](evidence/2026-11-03-rss-music-hls.json).

Na stroji výchozí `ffmpeg` v PATH odkazoval na nefunkční prostředí; test proto výslovně použil dočasný spouštěč FFmpegu 8.1.3 z již nainstalovaného runtime freedesktop 26.08. Před spuštěním prošla obousměrná zkouška tohoto převodníku. Jde o experimentální lokální postup, nikoli instalaci nebo záruku, že FFmpeg funguje na jiných sestavách. Skutečné OBS a vysílání v tomto běhu nebyly spuštěny. Testované příkazy zahrnovaly 13 úspěšných automatických testů a jeden samostatně úspěšně doplněný test se skutečným převodníkem. NEWSRS-023 a 024 zůstávají OPEN.

## Reprodukce na obdobné linuxové sestavě

Sonda je záměrně výslovně spouštěná, používá skutečné lokální modely a může zatížit CPU a GPU. Vyžaduje již existující ověřovaný YuE2 runtime a váhy, místní instalaci Ollamy s daným modelem, bubblewrap a vývojové závislosti; soubory nestahuje.

```sh
PYTHONPATH=backend .venv/bin/python tools/probes/rss_music_pipeline.py \
  --run-synthetic-gpu \
  --ollama-install /cesta/k/ollama \
  --ollama-models /cesta/k/ollama-modelum \
  --text-model qwen2.5:7b-instruct
```

Pro volitelnou zkoušku místního HLS mostu přidejte `--test-hls --ffmpeg /úplná/cesta/k/ffmpeg`; zvolený program musí zvládnout AAC a MPEG-TS. Most se spouští jen v rámci testu a zpřístupní schválený syntetický playlist místním procesům po dobu běhu.

Použijte neoptimalizovaný Python: sonda obsahuje kontrolní aserce a odmítne spuštění s `-O`. Připojené složky Ollamy jsou pouze pro čtení, ale její náhodně zvolený lokální port je po dobu běhu dosažitelný ostatním místním procesům. Uvedený výsledek platí pro tuto konkrétní sestavu a verze, nikoli automaticky pro jiné modely nebo zařízení.
