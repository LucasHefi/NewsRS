# Nejistá odpověď při obnově VST3 — 6. 11. 2026

Při chybě nebo neověřitelné odpovědi obnovy či odstranění rozpracovaného VST3 uložení rozhraní skryje dosavadní seznam. Před dalším pokusem je nutné seznam znovu načíst a zkontrolovat výsledek; operace se sama neopakuje. Odpověď také musí odpovídat požadované akci: obnova potvrzuje `saved`, odstranění `discarded`. Neodpovídající stav se nepovažuje za úspěch.

Sestavení hlavního rozhraní a prohlížečová zkouška s dočasnými daty prošly. Prohlížečová sonda `tools/probes/music_queue_visibility_browser.cjs` s volbou `--test-vst3-recovery-uncertain` simulovala opačné odpovědi pro obě akce a přerušení spojení při obnově; ověřila skrytí starých tlačítek a absenci nepravdivého potvrzení. Samotné odpovědi byly simulované: test neprováděl obnovu či odstranění skutečného VST3 souboru, neověřoval skutečný výpadek, balíčky, Windows ani živé audio. Úkoly NEWSRS-006 a 030 zůstávají otevřené.
