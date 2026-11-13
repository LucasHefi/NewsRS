# Evidence MCP volání v instrumentované regresi — 13. 11. 2026

Instrumentovaná regrese skončila s 2 363 úspěšnými a 27 přeskočenými testy; produkční kód MCP a testy se po zahájení změnily, proto nejde o ověření jediné neměnné verze.
Dočasná instrumentace metody `mcp.Client.call_tool` v procesu pytest zachytila 977 volání, z toho 812 s úspěšnou a 165 s chybovou odpovědí. Úspěšně byla zaznamenána volání 361 z 405 nástrojů aktuálního registru.
Záznam zahrnuje jen volání přes tuto metodu v instrumentovaném procesu; jiné klienty a podprocesy nemusí zachytit. Úspěšná odpověď sama neprokazuje všechny stavy, oprávnění, výsledek v OBS ani kvalitu dat. Jedno záměrné volání neregistrovaného nástroje není součástí počtu 405.
Při této regresi nebylo instrumentací zachyceno úspěšné volání následujících 44 nástrojů. Není to tvrzení, že nejsou testovány jinde; část je ve volitelných přeskočených scénářích, jiných sondách nebo podprocesech. Konkrétní důkazy a omezení jsou v [matici](matice-ui-api-mcp.md).

- `cancel_backup_upload` — `BACKUP_UPLOAD_WRITE`
- `cancel_visual_import` — `VISUAL_IMPORT_WRITE`
- `cleanup_vst3_preview` — `VST3_PREVIEW_CLEANUP`
- `execute_hls_effect` — `HLS_EFFECT`
- `execute_hls_skip` — `HLS_SKIP`
- `execute_vst3_preview` — `VST3_PREVIEW_EXECUTE`
- `execute_vst3_render` — `VST3_RENDER_EXECUTE`
- `get_backup_cleanup_policy` — `BACKUP_CATALOG`
- `get_engine_import_policy` — `ENGINE_IMPORT_READ`
- `get_feed_refresh_policy` — `NEWS`
- `get_hls_control_policy` — `HLS_STATUS`
- `get_local_control_policy` — `PLAYBACK_READ`
- `get_manual_transfer_cancel_policy` — `MANUAL_TRANSFER_READ`
- `get_model_partial_discard_policy` — `MODEL_PARTIAL_READ`
- `get_model_removal_policy` — `MODEL_REMOVAL_READ`
- `get_model_removal_request` — `MODEL_REMOVAL_READ`
- `get_model_source_policy` — `MODELS_READ`
- `get_music_start_policy` — `MUSIC_START_READ`
- `get_obs_scene_create_policy` — `OBS_SCENE_CREATE_READ`
- `get_obs_vst_policy` — `OBS_VST_READ`
- `get_provider_change_policy` — `PROVIDER_STATUS`
- `get_provider_change_request` — `PROVIDER_STATUS`
- `get_session_policy` — `SESSION_READ`
- `get_text_generation` — `TEXT_GENERATION_READ`
- `get_visual_control_policy` — `VISUAL_BRIDGE_STATUS`
- `get_visual_control_request` — `VISUAL_BRIDGE_STATUS`
- `get_vst3_live_check_policy` — `VST3_LIVE_CHECK_READ`
- `get_vst3_preview` — `VST3_PREVIEW_READ`
- `get_vst3_preview_policy` — `VST3_PREVIEW_READ`
- `get_vst3_recovery_policy` — `VST3_RECOVERY_READ`
- `get_vst3_recovery_request` — `VST3_RECOVERY_READ`
- `get_vst3_render` — `VST3_RENDER_READ`
- `get_vst3_render_policy` — `VST3_RENDER_READ`
- `get_vst3_scan` — `VST3_SCAN_READ`
- `get_vst3_scan_policy` — `VST3_SCAN_READ`
- `get_vst3_snapshot_delete_policy` — `VST3_SNAPSHOT_READ`
- `get_work_link_cleanup_policy` — `ORPHAN_RESULTS_READ`
- `list_backup_uploads` — `BACKUP_CATALOG`
- `list_vst3_preview_cleanup` — `VST3_PREVIEW_READ`
- `read_vst3_preview_chunk` — `VST3_PREVIEW_AUDIO`
- `request_hls_effect` — `HLS_EFFECT`
- `request_hls_skip` — `HLS_SKIP`
- `request_vst3_preview` — `VST3_PREVIEW_EXECUTE`
- `request_vst3_render` — `VST3_RENDER_EXECUTE`

## Návazná zkouška čtení pravidel

Samostatný skutečný stdio MCP klient proti nové migrované databázi a samostatné agentní službě úspěšně ověřil 24 dříve nezachycených čtecích nástrojů. Zkouška použila oddělené syntetické tokeny; některé nástroje prověřila pro více akcí. Společný počet úspěšně zachycených registrovaných názvů je 385. Jde o dva různé běhy, nikoli důkaz jediné neměnné verze nebo všech stavů. Prošlo 12 návazných testů včetně katalogu.

V těchto dvou záznamech zatím chybí úspěšné volání následujících 20 názvů; některé se mohly úspěšně ověřit jiným klientem, podprocesem nebo ve volitelných scénářích:

- `cancel_backup_upload` — `BACKUP_UPLOAD_WRITE`
- `cancel_visual_import` — `VISUAL_IMPORT_WRITE`
- `cleanup_vst3_preview` — `VST3_PREVIEW_CLEANUP`
- `execute_hls_effect` — `HLS_EFFECT`
- `execute_hls_skip` — `HLS_SKIP`
- `execute_vst3_preview` — `VST3_PREVIEW_EXECUTE`
- `execute_vst3_render` — `VST3_RENDER_EXECUTE`
- `get_model_removal_request` — `MODEL_REMOVAL_READ`
- `get_provider_change_request` — `PROVIDER_STATUS`
- `get_text_generation` — `TEXT_GENERATION_READ`
- `get_visual_control_request` — `VISUAL_BRIDGE_STATUS`
- `get_vst3_preview` — `VST3_PREVIEW_READ`
- `get_vst3_recovery_request` — `VST3_RECOVERY_READ`
- `get_vst3_render` — `VST3_RENDER_READ`
- `get_vst3_scan` — `VST3_SCAN_READ`
- `read_vst3_preview_chunk` — `VST3_PREVIEW_AUDIO`
- `request_hls_effect` — `HLS_EFFECT`
- `request_hls_skip` — `HLS_SKIP`
- `request_vst3_preview` — `VST3_PREVIEW_EXECUTE`
- `request_vst3_render` — `VST3_RENDER_EXECUTE`

## Návazné dohledání a zrušení přenosů

Sedm propojených scénářů skutečným MCP klientem úspěšně doplnilo sedm dalších dosud nezachycených názvů: zrušení rozpracované zálohy a obrazového importu, dohledání změny klíče, odstranění modelu, řízení obrazového mostu, VST3 obnovy a detail textové úlohy. Použity byly výhradně syntetické údaje, soubory a klíč. Součet tří instrumentovaných běhů je 392 registrovaných názvů; nejde o ověření všech stavů nebo jedné neměnné verze.

V těchto záznamech zůstává bez úspěšného volání 13 nástrojů:

- `cleanup_vst3_preview` — `VST3_PREVIEW_CLEANUP`
- `execute_hls_effect` — `HLS_EFFECT`
- `execute_hls_skip` — `HLS_SKIP`
- `execute_vst3_preview` — `VST3_PREVIEW_EXECUTE`
- `execute_vst3_render` — `VST3_RENDER_EXECUTE`
- `get_vst3_preview` — `VST3_PREVIEW_READ`
- `get_vst3_render` — `VST3_RENDER_READ`
- `get_vst3_scan` — `VST3_SCAN_READ`
- `read_vst3_preview_chunk` — `VST3_PREVIEW_AUDIO`
- `request_hls_effect` — `HLS_EFFECT`
- `request_hls_skip` — `HLS_SKIP`
- `request_vst3_preview` — `VST3_PREVIEW_EXECUTE`
- `request_vst3_render` — `VST3_RENDER_EXECUTE`

## Návazná syntetická VST3 a HLS zkouška

Čtyři další integrační testy se skutečným stdio MCP klientem, místním hostem a syntetickým VST3 efektem úspěšně zachytily všech 13 výše uvedených názvů: sken a jeho dohledání, žádost, schválení, render a náhled, čtení náhledu po částech a jeho úklid, a HLS přeskočení a změnu obejití efektu. Čas vypršení testovacího náhledu byl uměle posunut v oddělené databázi. HLS použilo syntetický lokální zvuk a testovací průchozí enkodér; nešlo o poslech, skutečné OBS ani produkční doručení.

Součet čtyř instrumentovaných běhů nyní obsahuje alespoň jednu úspěšnou odpověď u všech 405 názvů aktuálního registru. Jde o různé běhy a v prvním se kód během testů měnil; úspěšná odpověď nedokazuje všechny varianty, chybové stavy, souběhy, platformy, aktuální oprávnění ani účinek v reálném vysílání. Instrumentace nepokrývá všechny možné klienty a podprocesy.

## Následně přidaný souhrn hudební fronty

Po čtyřech uvedených instrumentovaných bězích přibyly do registru nástroje `get_music_queue_active` a `get_music_queue_next` s oprávněním `JOBS`; současný katalog má 407 názvů. Oba nové nástroje prošly samostatným testem skutečným stdio MCP klientem, včetně porovnání s místním API a odmítnutí chybných odpovědí. Nebyly součástí původních čtyř instrumentovaných běhů. Dřívější důkazy a nový test proto nejsou souvislým ověřením jedné neměnné verze všech 407 nástrojů.

Po těchto bězích přibyl také `playlist_preview` s oprávněním `PLAYLIST`; aktuální katalog má 408 názvů. Nový nástroj prošel samostatným testem skutečným stdio MCP klientem s odděleným playlistem a podvrženými odpověďmi. Není součástí původních instrumentovaných běhů.
