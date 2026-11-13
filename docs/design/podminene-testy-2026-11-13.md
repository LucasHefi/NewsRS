# Podmíněné testy po souvislé regresi — 13. 11. 2026

Souvislý běh měl 2 378 úspěšných a 27 přeskočených testů, ale jeho výstup neobsahoval identity přeskočených případů. Následující výběr byl sestaven ze současných testovacích funkcí s podmíněným `pytest.skip` nebo `skipif` závislým na proměnných prostředí. Výběr zahrnuje parametrizované případy.

Při opakování bez volitelných proměnných skončil výběr s 1 úspěšným a 27 přeskočenými případy. Důvody tvořily chybějící syntetické VST3 přípravky, explicitní Flatpak a FFmpeg integrace a explicitní prohlížečový test. Se sestaveným syntetickým VST3 hostem a efekty, kopií LSP VST3, místním Flatpak runtime, lokálním FFmpegem a izolovaným Chromium tentýž výběr dokončil **28 úspěšných, bez přeskočení** za 158,64 s.

Jde o následné oddělené běhy; protože původní souvislý výstup neuvádí identity, shoda počtu a podmínek při opakování není přímým záznamem všech původních přeskočení. Soubory, modelové vstupy a zvuk byly testovací; nešlo o poslech, produkční vysílání ani ověření Windows.

Vybrané funkce:

- `backend/tests/test_managed_live_vst3.py::test_managed_bridge_runs_isolated_realtime_effect_or_stops_on_latency_change`
- `backend/tests/test_managed_live_vst3.py::test_managed_bridge_applies_real_lsp_parameter_to_stereo`
- `backend/tests/test_managed_live_vst3.py::test_effect_reset_discards_delayed_audio_and_continues`
- `backend/tests/test_managed_live_vst3.py::test_changed_effect_during_reset_stops_instead_of_bypassing`
- `backend/tests/test_managed_live_vst3.py::test_stopping_bridge_during_slow_effect_reset_releases_owned_process_and_lease`
- `backend/tests/test_agent_vst3_scan.py::test_real_mcp_synthetic_isolated_classes_and_parameters`
- `backend/tests/test_agent_vst3_scan.py::test_real_mcp_compiled_synthetic_vst3_plugin`
- `backend/tests/test_agent_vst3_render.py::test_real_stdio_mcp_with_compiled_synthetic_effect`
- `backend/tests/test_obs_local_broker.py::test_flatpak_snapshot_with_no_network_or_user_obs`
- `backend/tests/test_obs_hls_runtime.py::test_real_flatpak_runtime_managed_bridge`
- `backend/tests/test_obs_hls_runtime.py::test_real_ffmpeg_managed_bridge_encodes_approved_audio`
- `backend/tests/test_sandbox_av_rehearsal.py::test_scene_builder_urls_feed_both_bridges_in_one_flatpak`
- `backend/tests/test_sandbox_visual_bridge.py::test_visual_bridge_serves_real_bundle_inside_network_isolated_flatpak`
- `backend/tests/test_sandbox_visual_bridge.py::test_flatpak_ffmpeg_decodes_synthetic_video_from_visual_bridge`
- `backend/tests/test_agent_sessions_integration.py::test_real_mcp_and_authenticated_browser_revoke_synthetic_session`
- `backend/tests/test_agent_hls_control_live.py::test_mcp_live_skip_and_effect`
- `backend/tests/test_sandbox_audio_bridge.py::test_ffmpeg_reads_bridge_http_inside_network_isolated_flatpak`
- `backend/tests/test_agent_vst3_preview.py::test_real_stdio_mcp_with_compiled_synthetic_effect`
- `backend/tests/test_agent_audio_api.py::test_flatpak_decodes_approved_audio_through_private_unix_socket`
