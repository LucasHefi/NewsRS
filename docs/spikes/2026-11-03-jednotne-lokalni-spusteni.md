# Sestavené rozhraní a API v jednom místním procesu

Pro přípravu budoucí instalace lze na Linuxu obsloužit sestavený frontend a API společně na `http://127.0.0.1:18765/`, bez vývojového Vite serveru. Příkaz je `PYTHONPATH=backend .venv/bin/python -m newsrs.local_ui`; předem se sestaví frontend a výslovně připraví databáze podle README. Zastavení terminálu proces ukončí. Pro jiné umístění sestaveného rozhraní lze zadat `--web-dir`; program jeho obsah zpřístupní místním klientům, proto musí jít o důvěryhodný build určený pro toto použití.

Před spuštěním se přečte značka migrace existující databáze a porovná s jedinou aktuální revizí projektu. Chybějící, nečitelná nebo jiná revize spuštění zastaví; samotný příkaz databázi nevytváří ani nemigruje. Kontrola značky není kontrolou integrity databáze ani zálohou. Migrace a ochrana existujících dat zůstávají výslovným krokem obsluhy. Při obsazeném portu se server nespustí; prohlížeč se automaticky neotevírá, takže se uživateli nepředkládá cizí služba jako NewsRS.

Aktuální linuxový vývojový spouštěč sdílí zámek s novým desktopovým spouštěčem. Starší sestavy a přímé spuštění backendu jej používat nemusí. Nový desktopový spouštěč nabízí [potvrzenou aktualizaci starší databáze se zálohou](2026-11-03-desktop-upgrade.md); před ní je nutné starší instance ukončit.

API se registruje před statickými soubory. Platí stávající omezení Host a Origin; statická cesta nepovoluje odkazy vedoucí mimo adresář sestavení. Služba je určena výhradně pro lokálního uživatele, bez přihlášení a TLS; jiné místní procesy ji mohou oslovit. Neposkytuje bezpečný vzdálený přístup ani oddělení uživatelů.

Automatické testy ověřily chybějící a staré schéma bez migrace, načtení stránek i API, odmítnutí cizího Host/Origin a symbolického odkazu mimo build. Ve skutečném místním prohlížeči se otevřel sestavený frontend, uložil fiktivní RSS zdroj do oddělené databáze a po úplném zastavení a opětovném spuštění služby se znovu zobrazil. Síťový zdroj se v této zkoušce nenačítal. Test běžel na Ubuntu 26.04.1 s Pythonem 3.14 a vývojovými závislostmi.

Nejde zatím o Tauri shell, DEB nebo Flatpak balík, instalaci na čistém systému, aktualizaci, Windows ani vydání aplikace. OBS, GPU generování a dlouhodobý provoz se tímto během samostatně neověřovaly. Úkoly NEWSRS-008 a 039 zůstávají OPEN.

## První běh zdrojové verze na Windows — 3. 11. 2026

V [prvním testu](https://github.com/LucasHefi/NewsRS/actions/runs/41705095362) na virtuálním Windows Serveru 2025 se sestavilo skutečné rozhraní, nainstalovaly připnuté závislosti a v nové dočasné datové složce s českými znaky se výslovně provedly migrace. Backend následně vypsal, že naslouchá na místní adrese. Test se zastavil při kontrole vlastníka portu ještě před prvním požadavkem či otevřením prohlížeče; plný běh rozhraní a RSS tedy tímto pokusem doložen není. Příčinou může být pomocný proces spouštěče virtuálního prostředí; nebyla však při tomto běhu přímo zjištěna. Další verze sondy kontroluje také potomky vlastního spouštěče a při úklidu ukončuje pouze jeho vlastní strom procesů. Windows 11 a instalátor zůstávají neověřené.
