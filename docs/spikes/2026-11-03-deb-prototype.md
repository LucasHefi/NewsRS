# Místní DEB prototyp — 3. 11. 2026

Vznikl experimentální balík `newsrs-prototype` pro Ubuntu 26.04 amd64 s Pythonem 3.14. Obsahuje backend, sestavené webové rozhraní a 46 uzamčených balíčků Pythonu. Modely, hudební engine a uživatelská data neobsahuje. Spouštěč nabízí výslovné `init` pro databázové migrace a `serve` pro místní rozhraní a API na 127.0.0.1:18765; migrace se při spuštění serveru neprovádějí. V sestavení jsou lock soubory, metadata a licenční soubory pythonových balíčků a licence čtyř frontendových knihoven. Tento soupis **není dokončeným právním posouzením** a licence aplikace zůstává nerozhodnutá; prototyp není vydání určené k distribuci.

Balík je k dispozici lokálně v `data/build/newsrs-prototype_0.0.0~prototype20261103_amd64.deb`; soubor je ignorován Gitem a není publikován. Jeho kontrolní součet, velikost a výsledky jsou ve [strojové evidenci](evidence/2026-11-03-deb-prototype.json). Verze je označení testovacího balíku, nikoli verze vydané aplikace. Řádek Maintainer používá záměrný nefunkční kontakt `@invalid`, který je před vydáním nutné nahradit.

## Ověření

- Balík se rozbalil do dočasné složky, spustil pod systémovým Pythonem s oddělenou databází a v prohlížeči načetl 30 veřejných zpráv z ČT24. Jeden zkušební výběr se zachoval po ukončení a opětovném spuštění. Konečný archiv obsahuje stejné běhové soubory jako takto zkoušený build; jeho vlastní rozbalení s novou databází vrátilo také HTTP 200 pro UI a health API. Tyto zkoušky proběhly na jediném počítači.
- Všechny distribuční metadata pythonových závislostí obsahovaly licenční soubor; základní kontrola jejich výchozích závislostí nenašla chybějící verze. Importy API, dohledu a MCP prošly i bez systémových site-packages. To není kontrola všech volitelných závislostí, licenčních povinností ani funkčnosti každé integrace.
- Sestavení odmítlo upravený wheel, jehož otisk neodpovídal lock souboru, a nevytvořilo výstup. Automatické testy pokrývají také nepřepsání existujícího balíku, odmítnutí symbolického odkazu a nepodporovaného systému a požadavek výslovného příkazu spouštěče.
- `dpkg --unpack` a následné `--remove` proběhly v odděleném uživatelském a souborovém prostoru na prázdném dočasném kořeni; umělý soubor uživatelských dat po odebrání zůstal. Balík nemá maintainer skripty. První neprivilegovaný pokus bez tohoto prostoru skončil chybou nastavení vlastníka a nemohl otevřít výchozí systémový log; při odděleném pokusu byl log umístěn do testovacího kořene. Nebyla provedena konfigurace balíku ani skutečná systémová instalace.
- Dva nezávislé běhy s rozbaleným konečným archivem vytvořily nad fiktivní zprávou a ručním textem hudební úlohu přes balíkové API. API skutečně spustilo oddělený worker, který použil existující lokální YuE2 Q8, Vulkan a RTX 3070 a skončil úspěšně. Návrh v knihovně odkazoval na správnou revizi textu; audio stažené přes API odpovídalo souboru. Oba desetisekundové WAV měly shodný SHA-256, 479 936 stereo snímků při 48 kHz / 16 bit a průchody od zadání po kontrolu trvaly 28,80 a 28,71 s. Výstupy i databáze byly dočasné a odstraněny, metadata původních souborů modelu a enginu zůstala při testu stejná. [Evidence a podmínky](evidence/2026-11-03-deb-yue2.json); [spouštěcí test](../../tools/probes/deb_yue2_smoke.py) vyžaduje výslovné zapnutí GPU a kontrolní součet archivu.

Potvrzení licence modelu bylo pouze testovacím záznamem v zahazovací databázi; není souhlasem uživatele ani doložením práv. Měření nehodnotilo srozumitelnost zpěvu ani nezaručuje opakovatelnost mimo tuto sestavu.

### Opakování testů fronty a workeru

V omezeném prostředí se test zastavil už při prvním požadavku testovacího klienta; diagnostika po 12 sekundách ukázala hlavní vlákno čekající na odpověď asynchronní smyčky a její vlákno čekající v `select`. Při zopakování na stejném počítači mimo toto omezené prostředí prošla celá vybraná sada 51 testů (`test_job_queue.py`, `test_music_watch.py`, `test_music_watch_status.py`, `test_yue_worker.py` a `test_deb_yue2_probe.py`) za 6,93 s. Také přesně původní sada 14 testů prošla za 2,21 s. Jde o rozdílné chování dvou prostředí; přesný mechanismus zablokování ani pokrytí všech způsobů pádu tím nejsou doloženy. Testy používaly dočasná data; úspěch se týká dané verze a stroje.

Stále chybí desktopový shell, čistá instalace a konfigurace, upgrade, skutečná odinstalace na podporovaném systému, ověření balíku na Ubuntu 24.04 a Windows, Flatpak a test OBS/VST s balíkem. Také kompletní kontrola licencí a původu zdrojů, dostupnosti nativních knihoven na jiných instalacích a zálohování před migrací zůstávají otevřené. NEWSRS-008 a 039 jsou OPEN.

## Sestavení prototypu

Na výše uvedené sestavě připravte vývojové závislosti podle README, sestavte frontend a **výslovně** stáhněte odpovídající wheel soubory, například:

```sh
npm --prefix frontend run build
mkdir -p data/wheelhouse data/build
.venv/bin/python -m pip --isolated download --require-hashes --only-binary=:all: \
  --index-url https://pypi.org/simple --dest data/wheelhouse -r backend/requirements.txt
.venv/bin/python tools/build_linux_deb.py --wheelhouse data/wheelhouse \
  --output data/build/newsrs-prototype_0.0.0~prototype20261103_amd64.deb
```

Sestavovací krok používá `--no-index`, vyžaduje přesné kontrolní součty, pouze wheel balíčky a nový výstupní soubor; existující nepřepíše. [Pip popisuje kontrolu hashů a omezení na binární balíčky](https://pip.pypa.io/en/stable/topics/secure-installs/); [dpkg-deb](https://manpages.debian.org/testing/dpkg/dpkg-deb.1.en.html) kontroluje metadata při sestavení archivu. Kontroly neprokazují původ ani bezpečnost všech vstupů. Frontend se bere z místního `frontend/dist` a jeho lock i licence ze současné instalace závislostí; sestavení proto zatím není nezávisle reprodukovatelným release buildem.
