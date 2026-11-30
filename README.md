# MediaVault

A local-first media library for filmmakers. Import footage, inspect metadata, organize assets with tags and collections, and search your library from a clean browser interface.

## Features
- Import video, image, and camera RAW files into local storage
- Extract video metadata with optional FFmpeg/ffprobe
- Generate image thumbnails; optional video thumbnails
- Search filenames, notes, camera, codec, and tags
- Edit notes/tags, mark favorites, and delete assets
- Create collections and add/remove assets through the API
- FastAPI + SQLite backend

## Run locally
Requires Python 3.11+. FFmpeg is optional but recommended for video metadata and thumbnails.

```bash
python -m venv .venv
# Windows: .venv\\Scripts\\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```
Open http://127.0.0.1:8000

Run tests with `pytest`.

By default, files and the SQLite database live in `data/`. Set `MEDIAVAULT_DATA_DIR` to use another storage location.

## API
- `GET /api/health`
- `GET /api/assets?q=&kind=&favorite=`
- `POST /api/assets/import` (multipart field: `files`)
- `GET /api/assets/{id}`
- `PATCH /api/assets/{id}`
- `DELETE /api/assets/{id}`
- `GET /api/assets/{id}/file`
- `GET /api/collections`
- `GET /api/collections/{collection_id}/assets`
- `POST /api/collections`
- `POST /api/collections/{collection_id}/assets/{asset_id}`
- `DELETE /api/collections/{collection_id}/assets/{asset_id}`

## MVP limitations
MediaVault does not transcode, proxy, sync, or edit footage. RAW previews depend on installed image codecs. Video metadata and video thumbnails require FFmpeg tools. Duplicate detection, waveform generation, and deep camera RAW parsing are not included yet.
