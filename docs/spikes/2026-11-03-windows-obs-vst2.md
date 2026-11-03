# Zkouška OBS a VST2 na Windows

Ručně spouštěná úloha `.github/workflows/windows-obs-vst2-check.yml` připravuje v jednorázovém GitHub-hosted Windows prostředí přenosné OBS 33.0.1 a VST2 3 Band EQ z balíku DISTRHO DPF-Plugins v1.7. Oba veřejné archivy a vybraný soubor pluginu ověřuje kontrolními součty před spuštěním. Test vytváří dočasný profil OBS i syntetický stereo WAV, nastaví nové náhodné heslo a posílá požadavky jen po ověření, že místní port vlastní jeho nově spuštěný proces OBS. Zjišťuje načtení konkrétního souboru DLL do procesu, stav filtru a aktivitu zdroje; nepoužívá účet streamovací služby ani uživatelův profil. Po skončení ukončí vlastní proces; prostředí a data jsou dočasná.

Samotný skript ani kontrola proměnných prostředí nejsou bezpečnostní izolací pro libovolný nedůvěryhodný plugin nebo běh na uživatelově počítači. Zkouška spoléhá na jednorázový hostovaný počítač. Před zveřejněním či distribucí je nutné zvlášť posoudit původ a licence OBS i pluginu. Výsledek každého běhu je nutné zaznamenat jednotlivě; příprava testu neprokazuje jeho úspěch, průchod zvuku efektem ani funkčnost aplikace na Windows.

## První výsledek

[Běh 41702275520](https://github.com/LucasHefi/NewsRS/actions/runs/41702275520), commit `676017c80b11dc3ac0b26f3a311c3860e9ef8aea`, úspěšně spustil přenosné OBS Studio 33.0.1 / obs-websocket 5.7.6 na virtuálním Windows Serveru 2025 (`windows-2025-vs2026`). OBS vytvořilo VST2 filtr pro DISTRHO 3 Band EQ, jehož DLL se nacházela mezi moduly příslušného procesu; čtení stavu potvrdilo vypnutí a následné zapnutí filtru a syntetický zdroj hlásil přehrávání. Zdroj se odstranil, vysílání ani záznam nebyly aktivní a skript ukončil vlastní proces OBS. SHA-256 souboru efektu byl `1d97d46f6faef872a4003ed7118a8451c6f1be1d83560726a73fd56a124cb504`. Čtyři cílené testy pojistek prošly na Linuxu.

Tento běh nezaznamenal ani neposlouchal zvuk, takže neprokazuje zpracování signálu efektem. Neověřoval Windows 11, skutečné zvukové zařízení, změnu parametrů, editor, pád nebo integraci přes NewsRS; NEWSRS-006 a 029 zůstávají OPEN. Ukončení procesu použilo `terminate`, což samo nedokazuje běžné uživatelské zavření OBS.
