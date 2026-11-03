# VST3 host: pracovní základ

Tento samostatný proces je stavební součást pro budoucí izolovaný efektový řetězec. Přijímá přes pevný binární protokol stereo float32 v blocích do 512 snímků, zpracovává jeden výslovně zvolený 128bitový identifikátor třídy VST3 v režimu offline při 48 kHz a vrací stereo float32. Odmítá nejednoznačnou třídu, jiné uspořádání sběrnic, neplatné bloky a nekonečné či NaN vzorky. Není sám o sobě sandboxem ani hotovou funkcí NewsRS: plugin je nativní kód a proces musí být spuštěn v izolovaném prostředí s časovými limity. Zatím nepodporuje skutečný realtime routing, více efektů, přepínání, parametry ani presety; neprokazuje Windows nebo Flatpak.

Zdroj používá hlavičky a část zdrojových souborů Steinberg VST3 SDK 3.8 jako externí sestavovací závislost. SDK ani pluginy nejsou přiloženy; jejich původ, licence a podmínky distribuce je třeba posoudit samostatně. Licence NewsRS zůstává nerozhodnutá.
