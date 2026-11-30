from __future__ import annotations

import json
import mimetypes
import os
import sqlite3
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from PIL import Image

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("MEDIAVAULT_DATA_DIR", BASE_DIR / "data")).resolve()
MEDIA_DIR = DATA_DIR / "media"
THUMB_DIR = DATA_DIR / "thumbnails"
DB_PATH = DATA_DIR / "mediavault.db"

VIDEO_EXT = {".mp4", ".mov", ".mxf", ".mkv", ".avi", ".webm", ".m4v", ".mpg", ".mpeg"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp", ".bmp", ".gif"}
RAW_EXT = {".dng", ".nef", ".arw", ".cr2", ".cr3"}
ALLOWED_EXT = VIDEO_EXT | IMAGE_EXT | RAW_EXT
MAX_UPLOAD_BYTES = 20 * 1024 * 1024 * 1024

app = FastAPI(title="MediaVault", version="0.1.0")
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")


def connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    THUMB_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    return con


def init_db() -> None:
    with connect() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS assets (
            id TEXT PRIMARY KEY,
            filename TEXT NOT NULL,
            stored_name TEXT NOT NULL UNIQUE,
            media_type TEXT NOT NULL,
            extension TEXT NOT NULL,
            size_bytes INTEGER NOT NULL,
            imported_at TEXT NOT NULL,
            duration REAL,
            width INTEGER,
            height INTEGER,
            codec TEXT,
            camera TEXT,
            notes TEXT NOT NULL DEFAULT '',
            tags TEXT NOT NULL DEFAULT '[]',
            favorite INTEGER NOT NULL DEFAULT 0,
            thumbnail_name TEXT
        );
        CREATE TABLE IF NOT EXISTS collections (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS collection_assets (
            collection_id TEXT NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
            asset_id TEXT NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
            PRIMARY KEY(collection_id, asset_id)
        );
        CREATE INDEX IF NOT EXISTS idx_assets_imported ON assets(imported_at DESC);
        """)
init_db()


def extract_video_metadata(path: Path) -> dict:
    try:
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries",
             "format=duration:stream=codec_name,width,height", "-of", "json", str(path)],
            capture_output=True, text=True, timeout=20, check=True
        )
        data = json.loads(result.stdout)
        stream = next((s for s in data.get("streams", []) if "width" in s), {})
        duration = float(data.get("format", {}).get("duration") or 0)
        return {
            "duration": duration or None,
            "width": stream.get("width"),
            "height": stream.get("height"),
            "codec": stream.get("codec_name")
        }
    except (OSError, subprocess.SubprocessError, ValueError, json.JSONDecodeError):
        return {}


def create_thumbnail(source: Path, asset_id: str, extension: str) -> Optional[str]:
    target = THUMB_DIR / f"{asset_id}.jpg"
    try:
        if extension in IMAGE_EXT:
            with Image.open(source) as image:
                image.thumbnail((640, 400))
                image.convert("RGB").save(target, "JPEG", quality=84)
            return target.name
        if extension in VIDEO_EXT:
            subprocess.run(
                ["ffmpeg", "-y", "-ss", "1", "-i", str(source), "-frames:v", "1",
                 "-vf", "scale=640:-2", str(target)],
                capture_output=True, timeout=30, check=True
            )
            return target.name if target.exists() else None
    except Exception:
        return None
    return None


def serialize_asset(row: sqlite3.Row) -> dict:
    item = dict(row)
    item["tags"] = json.loads(item["tags"] or "[]")
    item["favorite"] = bool(item["favorite"])
    item["thumbnail_url"] = f"/api/thumbnails/{item['thumbnail_name']}" if item["thumbnail_name"] else None
    item["file_url"] = f"/api/assets/{item['id']}/file"
    return item


class AssetUpdate(BaseModel):
    notes: Optional[str] = None
    tags: Optional[list[str]] = None
    favorite: Optional[bool] = None
    camera: Optional[str] = None


class CollectionCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)


@app.get("/", response_class=HTMLResponse)
def home():
    return (Path(__file__).parent / "static" / "index.html").read_text(encoding="utf-8")


@app.get("/api/health")
def health():
    return {"status": "ok", "version": "0.1.0"}


@app.get("/api/assets")
def list_assets(q: str = "", kind: str = "all", favorite: bool = False):
    sql = "SELECT * FROM assets WHERE 1=1"
    params = []
    if kind in {"video", "image", "raw"}:
        sql += " AND media_type=?"
        params.append(kind)
    if favorite:
        sql += " AND favorite=1"
    if q.strip():
        sql += " AND (filename LIKE ? OR notes LIKE ? OR camera LIKE ? OR codec LIKE ? OR tags LIKE ?)"
        params.extend([f"%{q.strip()}%"] * 5)
    with connect() as con:
        rows = con.execute(sql + " ORDER BY imported_at DESC", params).fetchall()
    return [serialize_asset(row) for row in rows]


@app.post("/api/assets/import")
async def import_assets(files: list[UploadFile] = File(...)):
    imported, rejected = [], []
    for upload in files:
        filename = Path(upload.filename or "untitled").name
        extension = Path(filename).suffix.lower()
        if extension not in ALLOWED_EXT:
            rejected.append({"filename": filename, "reason": "Unsupported file type"})
            await upload.close()
            continue

        asset_id = str(uuid.uuid4())
        stored_name = f"{asset_id}{extension}"
        target = MEDIA_DIR / stored_name
        size = 0
        try:
            with target.open("wb") as output:
                while chunk := await upload.read(1024 * 1024):
                    size += len(chunk)
                    if size > MAX_UPLOAD_BYTES:
                        raise HTTPException(413, "File exceeds 20 GB limit")
                    output.write(chunk)
        except Exception:
            target.unlink(missing_ok=True)
            raise
        finally:
            await upload.close()

        media_type = "video" if extension in VIDEO_EXT else "image" if extension in IMAGE_EXT else "raw"
        metadata = extract_video_metadata(target) if media_type == "video" else {}
        if media_type == "image":
            try:
                with Image.open(target) as image:
                    metadata.update(width=image.width, height=image.height)
            except Exception:
                pass

        thumbnail_name = create_thumbnail(target, asset_id, extension)
        imported_at = datetime.now(timezone.utc).isoformat()
        with connect() as con:
            con.execute("""
                INSERT INTO assets(id, filename, stored_name, media_type, extension, size_bytes,
                    imported_at, duration, width, height, codec, thumbnail_name)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
            """, (asset_id, filename, stored_name, media_type, extension, size, imported_at,
                  metadata.get("duration"), metadata.get("width"), metadata.get("height"),
                  metadata.get("codec"), thumbnail_name))
            row = con.execute("SELECT * FROM assets WHERE id=?", (asset_id,)).fetchone()
        imported.append(serialize_asset(row))
    return {"imported": imported, "rejected": rejected}


@app.get("/api/assets/{asset_id}")
def get_asset(asset_id: str):
    with connect() as con:
        row = con.execute("SELECT * FROM assets WHERE id=?", (asset_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Asset not found")
    return serialize_asset(row)


@app.patch("/api/assets/{asset_id}")
def update_asset(asset_id: str, update: AssetUpdate):
    values = update.model_dump(exclude_unset=True)
    if "tags" in values:
        values["tags"] = json.dumps(sorted({tag.strip() for tag in values["tags"] if tag.strip()}))
    if "favorite" in values:
        values["favorite"] = int(values["favorite"])
    if values:
        assignments = ", ".join(f"{key}=?" for key in values)
        with connect() as con:
            cursor = con.execute(f"UPDATE assets SET {assignments} WHERE id=?",
                                 [*values.values(), asset_id])
            if cursor.rowcount == 0:
                raise HTTPException(404, "Asset not found")
    return get_asset(asset_id)


@app.delete("/api/assets/{asset_id}")
def delete_asset(asset_id: str):
    with connect() as con:
        row = con.execute("SELECT * FROM assets WHERE id=?", (asset_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Asset not found")
        con.execute("DELETE FROM assets WHERE id=?", (asset_id,))
    (MEDIA_DIR / row["stored_name"]).unlink(missing_ok=True)
    if row["thumbnail_name"]:
        (THUMB_DIR / row["thumbnail_name"]).unlink(missing_ok=True)
    return {"deleted": asset_id}


@app.get("/api/assets/{asset_id}/file")
def serve_asset(asset_id: str):
    with connect() as con:
        row = con.execute("SELECT * FROM assets WHERE id=?", (asset_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Asset not found")
    path = MEDIA_DIR / row["stored_name"]
    if not path.exists():
        raise HTTPException(404, "Media file missing from disk")
    return FileResponse(path, filename=row["filename"],
                        media_type=mimetypes.guess_type(row["filename"])[0])


@app.get("/api/thumbnails/{name}")
def serve_thumbnail(name: str):
    if Path(name).name != name or not name.endswith(".jpg"):
        raise HTTPException(400, "Invalid thumbnail name")
    path = THUMB_DIR / name
    if not path.exists():
        raise HTTPException(404, "Thumbnail not found")
    return FileResponse(path, media_type="image/jpeg")


@app.get("/api/collections")
def list_collections():
    with connect() as con:
        rows = con.execute("""
            SELECT c.*, COUNT(ca.asset_id) AS asset_count
            FROM collections c LEFT JOIN collection_assets ca ON c.id=ca.collection_id
            GROUP BY c.id ORDER BY c.name COLLATE NOCASE
        """).fetchall()
    return [dict(row) for row in rows]


@app.post("/api/collections")
def create_collection(payload: CollectionCreate):
    name = payload.name.strip()
    if not name:
        raise HTTPException(422, "Collection name cannot be blank")
    collection_id = str(uuid.uuid4())
    try:
        with connect() as con:
            con.execute("INSERT INTO collections(id,name,created_at) VALUES(?,?,?)",
                        (collection_id, name, datetime.now(timezone.utc).isoformat()))
    except sqlite3.IntegrityError:
        raise HTTPException(409, "Collection already exists")
    return {"id": collection_id, "name": name, "asset_count": 0}


@app.get("/api/collections/{collection_id}/assets")
def collection_assets(collection_id: str):
    with connect() as con:
        if not con.execute("SELECT 1 FROM collections WHERE id=?", (collection_id,)).fetchone():
            raise HTTPException(404, "Collection not found")
        rows = con.execute("""
            SELECT a.* FROM assets a JOIN collection_assets ca ON a.id=ca.asset_id
            WHERE ca.collection_id=? ORDER BY a.imported_at DESC
        """, (collection_id,)).fetchall()
    return [serialize_asset(row) for row in rows]


@app.post("/api/collections/{collection_id}/assets/{asset_id}")
def add_to_collection(collection_id: str, asset_id: str):
    with connect() as con:
        if not con.execute("SELECT 1 FROM collections WHERE id=?", (collection_id,)).fetchone():
            raise HTTPException(404, "Collection not found")
        if not con.execute("SELECT 1 FROM assets WHERE id=?", (asset_id,)).fetchone():
            raise HTTPException(404, "Asset not found")
        con.execute("INSERT OR IGNORE INTO collection_assets VALUES(?,?)", (collection_id, asset_id))
    return {"added": True}


@app.delete("/api/collections/{collection_id}/assets/{asset_id}")
def remove_from_collection(collection_id: str, asset_id: str):
    with connect() as con:
        con.execute("DELETE FROM collection_assets WHERE collection_id=? AND asset_id=?",
                    (collection_id, asset_id))
    return {"removed": True}
