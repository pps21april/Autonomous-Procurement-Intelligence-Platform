"""Storage backend abstraction with a path-safe local filesystem implementation."""

from pathlib import Path
from typing import Protocol

from fastapi import Depends

from app.core.config import Settings, get_settings
from app.core.errors import AppError


class StorageService(Protocol):
    """Protocol allowing local disk storage to be swapped for S3/MinIO later."""

    def save(self, storage_key: str, data: bytes) -> str:
        """Persist raw bytes under the given key and return the canonical key."""
        ...

    def read(self, storage_key: str) -> bytes:
        """Read raw bytes stored at the given key."""
        ...

    def delete(self, storage_key: str) -> None:
        """Remove stored bytes if present."""
        ...

    def exists(self, storage_key: str) -> bool:
        """Check whether an object exists at the given key."""
        ...


class LocalStorageService:
    """Stores uploaded documents on local disk anchored to a fixed base directory."""

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = base_dir.resolve()
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def _resolve(self, storage_key: str) -> Path:
        clean_key = storage_key.lstrip("/\\")
        target = (self.base_dir / clean_key).resolve()
        if not target.is_relative_to(self.base_dir):
            raise AppError(
                "Invalid storage key path",
                code="INVALID_STORAGE_PATH",
                status_code=400,
            )
        return target

    def save(self, storage_key: str, data: bytes) -> str:
        target = self._resolve(storage_key)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return storage_key.replace("\\", "/")

    def read(self, storage_key: str) -> bytes:
        return self._resolve(storage_key).read_bytes()

    def delete(self, storage_key: str) -> None:
        target = self._resolve(storage_key)
        if target.exists():
            target.unlink()

    def exists(self, storage_key: str) -> bool:
        return self._resolve(storage_key).is_file()


def get_storage_service(settings: Settings = Depends(get_settings)) -> StorageService:
    """FastAPI dependency factory returning the configured storage service implementation."""
    return LocalStorageService(settings.storage_dir)
