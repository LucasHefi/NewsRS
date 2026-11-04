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

## Z fiktivní zprávy přes izolované OBS do místního přijímače

Ve dvou bězích byl řetězec rozšířen od fiktivní RSS zprávy, místního Qwenu a schválené verze textu přes samostatný YuE2 na GPU až ke schválené skladbě a playlistu. Konzistentní kopie této **stejné testovací databáze a právě vytvořeného WAV** se předala pouze pro čtení do přísně izolovaného runtime OBS 33.0.1. Tam vznikla nová soukromá kopie dat, obrazová scéna NewsRS a spravovaný HLS most. NewsRS přepnulo scénu, zapnulo zvuk a spustilo a zastavilo přenos do vlastního RTMP přijímače ve stejné oddělené síti. Před každým spuštěním OBS prošla negativní kontrola izolace. Běžný uživatelský profil OBS, portály, hostitelská síť, grafická a zvuková zařízení nebyly do izolace OBS připojeny.

Přijímač v obou bězích dekódoval po 167 snímcích; kontrolní obraz měl 2 304 z 2 304 červených pixelů. Porovnání časového průběhu hlasitosti po dekódování nalezlo ve zvuku úsek odpovídající vstupní skladbě: korelace 0,9458 a 0,9822 na překryvu 9,95 s. Porovnání toleruje časový posun, změnu hlasitosti a ztrátové kódování; **není** důkazem bitové shody, přesné latence, stereo věrnosti, poslechové kvality ani obsahu jednotlivých slov. Identita vstupního WAV v kopii databáze a při načtení z playlistu byla navíc zkontrolována SHA-256. OBS i spravovaný most skončily a dočasná data se odstranila. První běh použil předchozí verzi sondy před doplněním závěrečné kontroly úklidu a úpravou popisu; druhý odpovídá kontrolním součtům ve [strojové evidenci](evidence/2026-11-03-rss-to-obs.json).

Následně v původní testovací databázi samostatný HLS test po odmítnutí zdroje dostal HTTP 409 pro nový seznam i segment. Nejde o současné odvolání během běhu OBS; již přednačtený zvuk nelze zpětně odvolat. Vygenerované texty byly krátké oznamovací věty, ve druhém běhu s překlepem, nikoli ověřená použitelná sloka. Testovací schválení a potvrzení podmínek modelu nejsou rozhodnutím uživatele ani potvrzením práv. RSS obsah byl podvrženým XML, nikoli načtením skutečného vzdáleného zdroje.

Průchod používá lokální API testovacího klienta a ručně izolovaný runtime OBS, nikoli běžnou grafickou obsluhu, systémovou instalaci nebo standardní spuštění obou Flatpaků. Neověřuje skutečný účet YouTube, Twitch či Kick, dlouhodobý stream, Windows ani kvalitu nově vygenerovaného zpěvu. Současné hodnocení uživatele „srozumitelný“ se vztahuje k jinému, dříve vytvořenému 45sekundovému [vzorku YuE2](2026-11-02-yue2.md). Úkoly NEWSRS-005, 010, 016, 018, 019, 023 a 024 zůstávají otevřené.

Opakování pro tuto linuxovou sestavu vyžaduje kromě předchozích předpokladů lokální OBS Flatpak a freedesktop runtime, sestavený `frontend/visual-dist` a výslovnou volbu `--test-isolated-obs`. Chcete-li reprodukovat i následnou kontrolu po odvolání zdroje, přidejte `--test-hls --hls-flatpak-runtime`. Sonda spouští pouze vlastní místní přijímač uvnitř izolace OBS, může ale zatížit CPU a GPU.

## Grafický průchod se skutečnými místními modely — 4. 11. 2026

Ve dvou zkušebních bězích provedl skutečný prohlížeč v českém rozhraní celý místní pracovní postup: přidal fiktivní RSS zdroj, načetl připravené XML, ručně vybral zprávu, vytvořil prompt, spustil místní generování návrhu textu, testovacím tlačítkem jej schválil a předal do generování hudby. Po dokončení samostatného YuE2 workeru schválil skladbu, přidal ji do playlistu a spustil jeho přehrávání. Rozhraní použilo Qwen 2.5 7B Instruct v samostatné Ollamě 0.32.5 na CPU a YuE2-3B Q8_0 na RTX 3070. Zkušební potvrzení podmínek modelu bylo předem vloženo jen do jednorázové databáze a není souhlasem uživatele.

Sonda ověřila vazbu konkrétní verze zprávy a promptu k návrhu, schválenou verzi textu v hudební úloze i přiřazení jejího výsledku do playlistu. Prohlížečové audio se při ztlumeném Chromium skutečně posunulo za 0,25 s; to není důkaz slyšitelnosti, kvality zpěvu ani pochopení textu. Požadavek na 10 s a osm kroků vytvořil v obou bězích přibližně 9,999 s. Během prvního a druhého běhu bylo zachyceno 65 a 67 vzorků GPU paměti vlastního YuE2 procesu, s maximem 3 110 a 3 111 MiB; nejde o zaručenou špičku ani důkaz nepřetržitého výpočtu. Dohled i vlastní textová služba se po testu zastavily.

První běh použil zdrojový backend a rozhraní, druhý backend a rozhraní z rozbaleného DEB `20261104.9` (SHA-256 `8b1704f09f3a227bd9204e884c0d31fb214f245da830dbb793e931fd2b3f962f`). Nebyla provedena systémová instalace. Ollama měla modely připojené jen pro čtení a kvůli místnímu API sdílela síť hostitele. Nejde o test skutečného RSS serveru, kvality a pravdivosti návrhu, fyzického zvuku, OBS, externího vysílání, běžného Flatpaku nebo Windows. Starší oddělená zkouška OBS je popsána výše a sama neprokazuje, že tento prohlížečový běh vysílal.

Před závěrečnými běhy první verze sondy nevyžadovala potvrzení ukončení a následující běh odhalil chybějící úklidový záznam. Kontrola podle přesné testovací složky nenašla zbylé procesy; testovací soubory byly odstraněny. Sonda byla opravena, samostatně ověřila čisté zastavení služeb a závěrečné běhy úklid již vyžadovaly. Podrobnosti a kontrolní součty jsou ve [strojové evidenci](evidence/2026-11-04-ui-real-pipeline.json), opakování vyžaduje výslovný přepínač v `tools/probes/ui_real_pipeline_browser.cjs`. NEWSRS-010, 016–018, 023 a 039 zůstávají otevřené.
