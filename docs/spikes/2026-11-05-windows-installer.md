# Interní prototyp instalátoru pro Windows

5. listopadu 2026 vznikl první interní instalátor pro 64bitový Windows. Obsahuje sestavené rozhraní, backend a vlastní běhové prostředí. Instaluje se pro aktuálního uživatele bez požadavku na zvýšená oprávnění. Jde o zkušební sestavení, nikoli vydání aplikace.

[Úspěšná zkouška a dočasný soukromý artefakt](https://github.com/LucasHefi/NewsRS/actions/runs/41938662825) · [strojový záznam](evidence/2026-11-05-windows-installer.json). Artefakt `NewsRS-interni-prototyp-windows-x64` obsahuje instalační soubor a podle GitHubu expiruje 12. listopadu 2026 v 00:07:16 UTC. Přístup vyžaduje oprávnění k soukromému repozitáři. SHA-256 souboru `NewsRS-prototype-setup.exe` je `192212d04afee04bcf990baf7ff262587b826ae969aa91061b4c56a6498cc95e`.

## Použití prototypu

Instalátor vytvoří aplikaci ve výchozím umístění `%LOCALAPPDATA%\Programs\NewsRS-prototype` a položku v nabídce Start. Po spuštění zůstane otevřené okno aplikace a uvede adresu `http://127.0.0.1:18765/`, kterou je třeba otevřít v prohlížeči. Při prvním spuštění se pro aktuálního uživatele vytvoří nová databáze v `%LOCALAPPDATA%\NewsRS-prototype`, pokud není nastavena vlastní složka dat. Existující databáze se automaticky nemigruje. Odinstalátor není určen k mazání uživatelských dat.

## Co bylo skutečně ověřeno

Na jednorázovém GitHub-hostovaném Windows Serveru 2025 x64 prošla tichá instalace do dočasné složky, první spuštění s novou databází ve výchozím uživatelském umístění a uložení fiktivního RSS zdroje v prohlížeči. Zdroj zůstal po násilném ukončení a opětovném spuštění. Test dále ověřil odmítnutí záměrně neznámé verze databázového schématu bez automatické migrace a zachování dat po odinstalaci. Prostředí obsahovalo záměrně neplatné cesty `PYTHONHOME` a `PYTHONPATH`; spouštěč používá vlastní izolované prostředí. Skutečný síťový RSS zdroj test nepoužil.

Dvě opakování předchozí verze testu skončila při okamžitém čtení databáze po násilném ukončení chybou `disk I/O error`, přestože předchozí restart uchoval zdroj. Upravený test čeká na uzavření lokálního portu a čtení krátce opakuje; v úspěšném běhu uspěl na první pokus. Příčina předchozích chyb není definitivně prokázána a chování po pádu vyžaduje další zkoušky. Dříve zjištěná chyba kódování při přesměrovaném výstupu byla opravena nastavením UTF-8.

Tři další samostatná opakování na stejném typu dočasného Windows serveru prošla: [41939164205](https://github.com/LucasHefi/NewsRS/actions/runs/41939164205), [41939167778](https://github.com/LucasHefi/NewsRS/actions/runs/41939167778) a [41939172259](https://github.com/LucasHefi/NewsRS/actions/runs/41939172259). Ve všech byla databáze po vyčkání na uzavření portu přečtena na první pokus. Tato opakování zvyšují jistotu v daném prostředí, ale neurčují příčinu dřívější chyby ani neprokazují odolnost vůči všem pádům.

Spouštěč nyní doporučuje řádné ukončení stisknutím Ctrl+C v okně aplikace. [Zkouška 41939460584](https://github.com/LucasHefi/NewsRS/actions/runs/41939460584) odeslala procesové skupině programový signál Ctrl+Break, zaznamenala dokončení úklidu serveru a následně ověřila restart s uloženým zdrojem. Fyzický stisk Ctrl+C ani zavření okna myší tím ověřeny nebyly.

[Novější soukromý instalátor](https://github.com/LucasHefi/NewsRS/actions/runs/41939610338), který již obsahuje upravený pokyn, prošel stejným testem v konečné podobě a je dostupný do 12. listopadu 2026 00:14:48 UTC. SHA-256 instalačního souboru: `29a3305828a8db54aae0cac61d143307c7ba216bb0453e0828754f7fd06e53ee`.

### Odolnější první spuštění

Spouštěč nyní připraví a ověří novou databázi v dočasné složce na stejném úložišti; před převzetím dokončí zápisy WAL. Teprve poté vytvoří cílový soubor pevným odkazem, který nepřepíše existující soubor. Při selhání přípravy se dočasná složka odstraní a další spuštění může přípravu opakovat. Příprava probíhá pod zámkem desktopu a znovu kontroluje volbu obnovených dat. Souběžně vzniklou databázi ani nalezenou volbu dat nepřepisuje. Zámek koordinuje spolupracující procesy NewsRS, nikoli libovolný program uživatele; například cizí proces může volbu dat změnit mezi kontrolou a vytvořením odkazu. Při neobvyklém souborovém systému bez podpory pevných odkazů se založení odmítne, takový systém nebyl testován.

[Ověření 41941932236](https://github.com/LucasHefi/NewsRS/actions/runs/41941932236) na jednorázovém Windows Serveru 2025 použilo instalovaný spouštěč: simulovaná chyba migrace nezanechala databázi a následná příprava stejného souboru uspěla. Samostatně prošlo skutečné první spuštění, uložení fiktivního zdroje, restart, odmítnutí neznámého schématu a zachování dat po odinstalaci. Pět místních testů zahrnulo selhání, opakování a souběžný vznik souboru či volby dat. Jde o simulovanou chybu migrace, nikoli výpadek napájení, Windows 11 nebo ověření každého souborového systému. [Strojová evidence](evidence/2026-11-05-windows-first-run.json).

Nový soukromý testovací instalátor ve stejném běhu expiruje 12. listopadu 2026 00:33:27 UTC; SHA-256 `acc3ab0a1c18fd8a6af9803e5c8a92329b9f9c7bcd992e0a7af1e6eda2ece6d9`.

## Otevřené

Windows 11 ani skutečný počítač uživatele nebyly testovány. Zkouška nedokazuje funkčnost GPU, hudebních enginů, VST, OBS, skutečného vysílání, aktualizací instalace, záloh a obnovy ani dlouhodobého provozu na Windows. Neověřila běžné interaktivní proklikání průvodce instalací ani čistý počítač bez předinstalovaných systémových součástí. Instalační soubor není podepsaný. Před distribucí je nutné prověřit licence přibalených závislostí; o licenci samotné aplikace uživatel zatím nerozhodl. NEWSRS-039 zůstává otevřený.
