"""Add the current Settings navigation to existing probes in a disposable mirror."""

from pathlib import Path
import sys


probes = (
    'agent_backup_cleanup_browser.cjs',
    'agent_feed_update_review_browser.cjs',
    'agent_music_start_review_browser.cjs',
    'agent_obs_scene_create_browser.cjs',
    'agent_playlist_entry_browser.cjs',
    'agent_visual_delete_review_browser.cjs',
    'agent_vst3_render_review_browser.cjs',
)
source, mirror = map(Path, sys.argv[1:])
assert source.is_dir() and mirror.is_dir() and not any(mirror.iterdir())
for entry in source.iterdir():
    if entry.name != 'tools':
        (mirror / entry.name).symlink_to(entry)
destination = mirror / 'tools/probes'
destination.mkdir(parents=True)
for entry in (source / 'tools').iterdir():
    if entry.name != 'probes':
        (destination.parent / entry.name).symlink_to(entry)

settings = "await page.getByRole('button',{name:'Nastavení',exact:true}).first().click();"
reviews = "await page.getByRole('button',{name:'Agentní žádosti',exact:true}).click();"
for entry in (source / 'tools/probes').iterdir():
    target = destination / entry.name
    if entry.name in probes:
        contents = entry.read_text()
        assert settings in contents
        target.write_text(contents.replace(settings, settings + reviews))
    else:
        target.symlink_to(entry)
