# Inventura obrazovek grafického refaktoringu

Aktuální konsolidovaná inventura a vlastnictví zbývající práce: [18. 11. 2026](2026-11-18-inventura-a-tasky.md). Tento soubor zachovává dřívější výsledky s jejich původním rozsahem.

Stav zdrojového stromu 14. 11. 2026 po průběžných úpravách. Jde o orientační mapu hlavních částí, nikoli úplný seznam každé akce, důkaz funkčnosti nebo původní snímky před úpravami. Původní zadání a provedené kontroly jsou zachyceny v [průběžném stavu](2026-11-14-graficky-refaktoring-stav.md); širší vazby UI/API/MCP jsou v [matici](../design/matice-ui-api-mcp.md).

| Obrazovka | Implementace a hlavní obsah | Příklady skutečných zdrojů dat |
| --- | --- | --- |
| Společný rámec | `frontend/src/main.tsx`, `PlaylistPlayback.tsx`: navigace, upozornění, jediný sdílený přehrávač a zásuvka fronty. | Stav API `/api/v1/health`, upozornění, playlist a pravidla přehrávání; přehrávač používá místní zvukové endpointy. |
| Přehled | `OverviewStatus.tsx` a `main.tsx`: skladba a odpovídající text, další pořadí, souhrn a kontroly. | Náhled `/api/v1/playlist/preview`, ověřená vazba položky playlistu, `/api/v1/workflow/status`, upozornění a agentní souhrn. |
| Zprávy | `main.tsx`, `FeedConflicts.tsx`, `FeedSelectionRule.tsx`: seznam, detail, rozhodnutí, správa zdrojů a konflikty. | `/api/v1/articles`, `/api/v1/feeds`, historie a rozhodnutí zpráv, OPML a pravidla zdrojů. |
| Texty | `PromptPanel.tsx`, `LyricsPanel.tsx`, `LocalTextGeneration.tsx`, `CreationSets.tsx`: knihovna, editor, zdroje, prompty a sady. | `/api/v1/lyrics`, `/api/v1/prompts`, vybrané články a související textové úlohy. |
| Generování | `MusicPanel.tsx`, `MusicStyles.tsx`: zadání úlohy, fronta, skladby, styly a pokročilé VST3 nástroje. | `/api/v1/music/jobs`, `/api/v1/music/runtime`, `/api/v1/tracks`, schválené texty a nastavení stylů. |
| Playlist | `PlaylistPanel.tsx` a sdílený přehrávač: pořadí, přesuny, přidání skladby, pravidla a export. | `/api/v1/playlist`, jeho položky a revize, `/api/v1/tracks` a místní M3U. |
| Stream | `StreamPanel.tsx`, `ObsStatus.tsx`, `StreamDashboard.tsx`, `StreamMetricsHistory.tsx` a související OBS/VST/scénové panely. | Profily `/api/v1/stream-profiles`, stav a metriky OBS, lokální scény a operace podle oprávnění. Stav OBS sám nepotvrzuje doručení ani poslech. |
| Modely | `ModelsPanel.tsx` a agentní panely modelů: stav souborů, licence, příprava, přenosy a dohledání. | `/api/v1/models`, ověření a potvrzení modelů, `/api/v1/music/runtime` a agentní operace. |
| Statistiky | `StatisticsPanel.tsx`, `HardwareStatus.tsx`, `ActivityPanel.tsx`: dostupné počty, počítač, historie a přechody k detailům. | `/api/v1/workflow/status`, místní měření a historie činností. Neobsahuje vymyšlené metriky publika. |
| Nastavení | `SettingsPanel.tsx`: přístup, poskytovatelé, zálohy, historie a skupiny agentních žádostí. | Stav přístupu, `/api/v1/backups`, historie a jednotlivé agentní endpointy; klíče nejsou součástí záloh. |

Při kontrole dosažitelnosti nestačí přítomnost komponent v kódu: je nutné ověřit i otevření jejich skupiny, podmínky dostupnosti, zachování rozepsaných údajů, potvrzení a dohledání nejistého výsledku. Inventura agentních komponent a její konkrétní omezení jsou uvedeny v průběžném stavu. Původní výchozí snímky všech obrazovek nebyly systematicky uloženy; nelze je zpětně vydávat za důkaz původního stavu.
