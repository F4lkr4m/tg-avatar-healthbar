"""Private state files and one process-wide lock for cooperating commands."""

import fcntl
import json
import os
import stat
import tempfile
from contextlib import contextmanager
from pathlib import Path


class StoreError(RuntimeError):
    pass


class LockBusy(StoreError):
    pass


class Store:
    def __init__(self, directory: str | Path):
        self.directory = Path(directory)
        try:
            self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            info = self.directory.lstat()
            if not stat.S_ISDIR(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o700:
                raise StoreError(
                    "State directory must be a real directory with mode 0700"
                )
        except OSError:
            raise StoreError("Could not open state directory") from None

    def path(self, name: str) -> Path:
        if name in ("", ".", "..", ".lock") or Path(name).name != name:
            raise StoreError("Invalid state file name")
        return self.directory / name

    @contextmanager
    def lock(self):
        try:
            fd = os.open(
                self.directory / ".lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600
            )
        except OSError:
            raise StoreError("Could not open state lock") from None
        try:
            self._check_file(fd)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            raise LockBusy("Another command holds the state lock") from None
        except (StoreError, OSError):
            os.close(fd)
            raise StoreError("Could not acquire state lock") from None
        try:
            yield
        finally:
            os.close(fd)

    @staticmethod
    def _check_file(fd):
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_nlink != 1
        ):
            raise StoreError("State file must be a private regular file with mode 0600")

    def read(self, name: str) -> str | None:
        data = self.read_bytes(name)
        try:
            return data.decode("utf-8") if data is not None else None
        except UnicodeError:
            raise StoreError("Could not read state file") from None

    def read_bytes(self, name: str) -> bytes | None:
        try:
            fd = os.open(self.path(name), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as stream:
                self._check_file(stream.fileno())
                return stream.read()
        except FileNotFoundError:
            return None
        except OSError:
            raise StoreError("Could not read state file") from None

    def read_json(self, name: str):
        value = self.read(name)
        if value is None:
            return None
        try:
            data = json.loads(value)
        except (ValueError, RecursionError):
            raise StoreError("Malformed state file") from None
        if data is None:
            raise StoreError("Malformed state file")
        return data

    def _sync_directory(self):
        fd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def write(self, name: str, value: str) -> None:
        try:
            self.write_bytes(name, value.encode("utf-8"))
        except UnicodeError:
            raise StoreError("Could not write state file") from None

    def write_bytes(self, name: str, value: bytes) -> None:
        path = self.path(name)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb", dir=self.directory, delete=False
            ) as stream:
                temporary = Path(stream.name)
                stream.write(value)
                stream.flush()
                os.fsync(stream.fileno())
            temporary.replace(path)
            temporary = None
            self._sync_directory()
        except OSError:
            raise StoreError("Could not write state file") from None
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def write_json(self, name: str, data) -> None:
        self.write(name, json.dumps(data, allow_nan=False))

    def remove(self, name: str) -> None:
        try:
            self.path(name).unlink()
            self._sync_directory()
        except FileNotFoundError:
            pass
        except OSError:
            raise StoreError("Could not remove state file") from None
