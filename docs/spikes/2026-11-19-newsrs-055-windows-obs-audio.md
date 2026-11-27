# Směrování zvuku NewsRS do OBS na Windows

NEWSRS-055 · FR-19

## Zapojení

1. Nainstalujte VB-CABLE od VB-Audio na testovacích Windows a postupujte podle pokynů instalátoru k restartu. Zkontrolujte, že Windows nabízí **CABLE Input** mezi výstupy a **CABLE Output** mezi vstupy. Ovladač je samostatná instalace. Balík NewsRS neobsahuje soubory VB-CABLE. [VB-CABLE od VB-Audio](https://vb-audio.com/Cable/)
2. Ve Windows nastavte pro systémový a komunikační zvuk jiný výchozí výstup. Ve vlastnostech vstupu **CABLE Output** ponechte na kartě **Poslech** vypnuté **Poslouchat toto zařízení**.
3. Ve **Streamu → Zvukový výstup** zvolte jako hlavní zařízení **CABLE Input (VB-Audio Virtual Cable)**. V OBS do zkušební scény přidejte **Zachytávání vstupu zvuku** a zvolte **CABLE Output (VB-Audio Virtual Cable)**. Vypněte odposlech zdroje v OBS a ve zkušebním profilu ztlumte globální zvukové vstupy.
4. Spusťte playlist. Pro místní poslech zvolte samostatnou fyzickou kartu a použijte **Odposlech** ve Streamu. Výpadek vybraného hlavního výstupu vyžaduje jeho opětovné připojení, obnovení stavu a ruční pokračování přehrávání.

NewsRS vyjmenovává aktivní zařízení přes MMDevice, volbu ukládá podle ID koncového bodu a zapisuje stereo PCM 48 kHz přes WASAPI ve sdíleném režimu. Hlavní zvuk a odposlech používají dvě relace. CABLE Input se odmítne otevřít, pokud chybí aktivní CABLE Output nebo Windows používá tento CABLE Input jako některý z výchozích výstupů. [MMDevice](https://learn.microsoft.com/en-us/windows/win32/coreaudio/device-properties) · [WASAPI render](https://learn.microsoft.com/windows/win32/coreaudio/rendering-a-stream)

## Akceptace na Windows

- Před instalací VB-CABLE ověřit hlášení chybějícího ovladače a přímý výstup na fyzickou kartu. Po instalaci ověřit zobrazení obou koncových bodů a výběr zdroje v OBS.
- Pořídit místní stereo záznam se syntetickým playlistem a kontrolním systémovým zvukem. Při vypnutém odposlechu ověřit ticho na fyzických kartách. V záznamu ověřit přítomnost playlistu a vyloučení kontrolního zvuku a náhledu.
- Za běhu zapnout, vypnout, zeslabit a přepnout odposlech. Odpojit odposlechovou kartu. Vyhodnotit záznam OBS v okolí změn pro obě stereo složky a ověřit stabilní úroveň.
- Vypnout hlavní CABLE Input, zkontrolovat pozastavení bez přesměrování, znovu ho povolit a ověřit obnovu až po stisku **Přehrát**. Restartovat aplikaci a ověřit uložené trasy, hlasitost a vypnutý odposlech.

Akceptace vyžaduje skutečné Windows, VB-CABLE a místní záznam OBS. Doplňková zkouška pod Wine pokrývá volání Core Audio a souběžné přehrávání na vybraná syntetická zařízení.

## Výsledek ve Windows virtuálce

Na Windows 11 Enterprise LTSC x64 (build 26100) s podepsaným VB-CABLE 3.5.2.0 a OBS Studio 33.0.1 obsahoval místní záznam **20,57 s souvislého sterea** z CABLE Output. Záznam pokryl zapnutí, změnu hlasitosti, přepnutí mezi dvěma emulovanými kartami HDA a vypnutí odposlechu. Obě samostatné stopy výstupů měly ve stabilních úsecích s vypnutým odposlechem dekódovanou špičku nejvýše 1 S16. Samostatný kontrolní tón byl zachycen na výchozím výstupu Windows a zůstal pod detekčním prahem ve stopě VB-CABLE.

Před instalací ovladače NewsRS ohlásil jeho nepřítomnost a přehrál testovací tón přímo přes WASAPI. Po restartu Windows našel oba koncové body VB-CABLE. Zakázání odposlechového zařízení ve Windows ponechalo playlist v přehrávání. Zakázání hlavního výstupu jej zastavilo a po znovupovolení vyžadovalo ruční spuštění. Restart NewsRS zachoval výběr zařízení a hlasitost 35 %. Odposlech začal vypnutý.

Při ověřování se ukázal rozdíl v čase vytvoření mezi metadaty stejného souboru načtenými přes cestu a přes otevřený soubor. Přehrávač nyní získává oba údaje stejnou cestou přes deskriptor. Oprava prošla nativním měřením i osmi cílenými testy. Měření používalo místní API Streamu, dvě emulované karty a digitální smyčky WASAPI. [Strojové výsledky](evidence/2026-11-19-newsrs-055-windows-vm-obs-audio.json)
