"""The actual MCP catalog points legacy writes to recoverable operations."""
import asyncio
import sys
from pathlib import Path

from mcp import Client
from mcp.client.stdio import StdioServerParameters


def test_legacy_descriptions_expose_recoverable_alternatives():
    backend = Path(__file__).resolve().parents[1]
    scopes = ['PROMPTS_WRITE', 'LYRICS_WRITE', 'JOBS_CANCEL', 'SCENES_WRITE', 'OBS_VIDEO_WRITE']
    env = {'PYTHONPATH': str(backend), 'NEWSRS_MCP_ALLOWED_SCOPES': ','.join(scopes)}
    for index, scope in enumerate(scopes):
        env[f'NEWSRS_AGENT_{scope}_TOKEN'] = chr(65 + index) * 43
    params = StdioServerParameters(command=sys.executable, args=['-m', 'newsrs.mcp_audio_server'], cwd=backend, env=env)
    alternatives = {
        'revise_prompt': ['edit_prompt_recoverable', 'revise_prompt_recoverable'],
        'edit_lyric_draft': ['edit_lyric_draft_recoverable'],
        'cancel_music_job': ['cancel_music_job_recoverable'],
        'create_scene': ['request_scene_library_change'],
        'update_scene': ['request_scene_library_change'],
        'apply_stream_profile': ['request_obs_video_apply', 'execute_obs_video_request'],
    }

    async def check():
        async with Client(params) as client:
            catalog = {tool.name: tool for tool in (await client.list_tools()).tools}
            for legacy, replacements in alternatives.items():
                assert legacy in catalog
                for replacement in replacements:
                    assert replacement in catalog
                    assert replacement in catalog[legacy].description

    asyncio.run(check())
