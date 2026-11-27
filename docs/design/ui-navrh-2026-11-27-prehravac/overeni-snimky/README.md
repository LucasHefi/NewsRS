# Srovnání přehrávače

Snímky vznikly v izolovaném headless Google Chrome na syntetické 150sekundové skladbě, pozastavené kolem 0:45. `baseline` je frontend sestavený z commitu `5c9a268`; `current` je pracovní strom po změnách NEWSRS-062 až NEWSRS-066. Obě verze používají stejný testovací backend a data; počítadlo přehrání se mezi jednotlivými snímky mění. Výstup prohlížeče byl ztlumen.

Sady pokrývají šířky 320, 390 a 1280 px, výšku 900 px a tmavý a světlý motiv. Automatická kontrola ověřila vodorovné rozložení a u aktuální verze polohu horní akce; obrázky nezastupují fyzický dotyk, audit kontrastu ani ověření celého rozhraní. Původní kolísání testu způsobilo kliknutí před dokončením zpracování pravidel; po doplnění čekání prošlo všech dvanáct snímků v jednom běhu.

Scénář: `tools/probes/playback_visual_compare.cjs` se sestaveným frontendem z uvedeného commitu v samostatném dočasném adresáři. Nedochází ke změně uživatelské knihovny.

`desktop-webkit-posun.png` zachycuje okno z rozbaleného balíku NewsRS Desktop 0.1.1 s pracovním frontendem balíku a testovacím backendem. V oddělené relaci PipeWire bez fyzického výstupu byla přehrána syntetická skladba a kliknutím na spodní osu posunuta přibližně na 1:55. Jde o vizuální kontrolu, nikoli poslech nebo test nainstalovaného balíku.

`desktop-webkit-spektrum.png` ukazuje stejný balík po zapnutí volitelného živého spektra: testovaný WebKitGTK hlásí, že funkce není v tomto prohlížeči dostupná. Časová obálka se dál zobrazuje a čas přehrávání postoupil. Test nepředstavuje fyzický poslech.

`desktop-webkit-flac.png` zachycuje syntetický FLAC v rozbalené desktopové aplikaci při posunu na 1:54. `desktop-webkit-nahradni-osa.png` zachycuje stejný scénář při záměrné chybě API obálky: náhradní posuvník zůstal funkční. Oba scénáře používaly oddělený testovací backend se zdrojovým kódem z balíku, virtuální zvukový výstup a neověřovaly fyzický poslech.
