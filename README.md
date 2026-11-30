# NewsRS

[🇬🇧 English](README.md) | [🇨🇿 Česky](README.cs.md)

**Turn news into music and a stream.** NewsRS brings RSS and Atom stories into a workflow for selecting news, writing lyrics, experimenting with music generation, building playlists, and preparing audiovisual streams.

![Desktop version](https://img.shields.io/badge/desktop-0.1.1-20c997) ![Status](https://img.shields.io/badge/status-in%20development-orange) ![License](https://img.shields.io/badge/license-PolyForm%20Noncommercial-blue)

![Python](https://img.shields.io/badge/Python-3.14-3776AB?logo=python&logoColor=white) ![FastAPI](https://img.shields.io/badge/FastAPI-0.162-009688?logo=fastapi&logoColor=white) ![React](https://img.shields.io/badge/React-19-149ECA?logo=react&logoColor=white) ![TypeScript](https://img.shields.io/badge/TypeScript-7-3178C6?logo=typescript&logoColor=white) ![Tauri](https://img.shields.io/badge/Tauri-2-24C8DB?logo=tauri&logoColor=white) ![SQLite](https://img.shields.io/badge/SQLite-database-003B57?logo=sqlite&logoColor=white) ![OBS Studio](https://img.shields.io/badge/OBS%20Studio-integration-302E31?logo=obsstudio&logoColor=white)

NewsRS is under development. The interface is currently in Czech. The Linux desktop package is a prototype; Windows, remote management, and wider distribution are still being developed or verified. Music generation, playback, and OBS integration include experimental components and depend on the local setup.

## What it does

- **News:** manage RSS and Atom feeds, fetch and review stories, and optionally select new items using rules.
- **Lyrics:** write and version texts manually or experiment with local models and OpenAI or Anthropic providers.
- **Music:** generate and review drafts with supported local engines, including experimental YuE2 integration.
- **Playlist and playback:** approve tracks, arrange a playlist, and play it locally.
- **Streaming:** prepare scenes and experiment with OBS monitoring, audio bridges, and effects.
- **Local management:** inspect activity and system statistics, create backups, and use the API and MCP integration.

## Screenshots

These screenshots were captured during development verification; the current interface may differ.

| Overview and player | Generation | Playlist |
| :---: | :---: | :---: |
| ![NewsRS overview and player](docs/design/ui-navrh-2026-11-27-prehravac/overeni-snimky/current-dark-1280.png) | ![Music generation](docs/verification/2026-11-19-draft-candidate/visual/1440-dark-generovani.png) | ![Playlist](docs/verification/2026-11-19-draft-candidate/visual/1440-dark-playlist.png) |

## Technology

The frontend uses React, TypeScript, Vite and Lucide icons. The Python backend uses FastAPI, SQLAlchemy, Alembic and SQLite. The desktop window uses Tauri and Rust. Optional integrations include local AI models, OpenAI, Anthropic, OBS, FFmpeg and VST effects. Versions in the badges identify the desktop package or project dependencies, not a published release.

## Local development on Linux

The following development setup was tested with Ubuntu 26.04.1, Python 3.14 and Node.js 22. It is not an installer.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install --require-hashes -r backend/requirements-dev.txt
npm --prefix frontend ci
```

Start the backend and frontend in separate terminals:

```sh
cd backend
../.venv/bin/python -m newsrs.migrate
../.venv/bin/python -m uvicorn newsrs.main:app --host 127.0.0.1 --port 18765
```

```sh
cd frontend
npm run dev
```

Open `http://127.0.0.1:5173/`. Migrations create or update the SQLite database in `~/.local/share/newsrs/` (or under `XDG_DATA_HOME`); `NEWSRS_DATA_DIR` selects another data directory. Back up existing data before updating it. The development servers are intended for local use.

For detailed setup, platform-specific instructions, experimental features and their limitations, see the [Czech documentation](README.cs.md). The [implementation inventory](docs/plans/2026-11-18-inventura-a-tasky.md) and [integration notes](docs/spikes/2026-11-02-integrace.md) are also in Czech.

## License

NewsRS source code is available for noncommercial use under [PolyForm Noncommercial 1.0.0](LICENSE); see [NOTICE](NOTICE) for scope and third-party terms. For commercial licensing, contact [jolanda@mediamaker.cz](mailto:jolanda@mediamaker.cz). Libraries, model weights, engines, plugins and media have their own licenses; commercial rights to YuE2 weights must be obtained separately from their rights holder.
