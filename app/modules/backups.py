"""Private PostgreSQL archives and real isolated restore validation (КТ20)."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, contextmanager, suppress
from datetime import datetime, timezone
from hashlib import sha256
import json
import getpass
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
from uuid import uuid4

import asyncpg

from app.database import connection_settings


BASE_DIR = Path(__file__).resolve().parents[2]
ID = re.compile(r"[a-f0-9]{32}")
DB_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,62}")
CORE = {"users", "genres", "books", "book_copies", "reservations", "loans", "action_logs", "notifications", "book_files", "reader_books"}
FORMAT = 1
TOOL_TIMEOUT = 180


class BackupError(Exception):
    """Stable public code; never returns tool output or database credentials."""

    def __init__(self, code: str, *, unknown: bool = False, safety_id: str | None = None):
        super().__init__(code)
        self.code = code
        self.unknown = unknown
        self.safety_id = safety_id


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def safe_id(value: str) -> str:
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise BackupError("backup_not_found")
    return value


def private_dir(path: Path) -> Path:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    metadata = path.lstat()
    if not stat.S_ISDIR(metadata.st_mode) or path.is_symlink() or (
        os.name == "nt" and metadata.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise BackupError("backup_storage_unavailable")
    if os.name != "nt" and (metadata.st_uid != os.getuid() or metadata.st_mode & 0o077):
        raise BackupError("backup_storage_unavailable")
    return path


def private_file(path: Path) -> None:
    metadata = path.lstat()
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1 or (
        os.name == "nt" and metadata.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise BackupError("backup_corrupt")


def secure_open(path: Path, flags: int):
    flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    return os.open(path, flags, 0o600)


def file_digest(path: Path) -> tuple[str, int]:
    private_file(path)
    with os.fdopen(secure_open(path, os.O_RDONLY), "rb") as source:
        digest, size = sha256(), 0
        while block := source.read(1024 * 1024):
            digest.update(block)
            size += len(block)
    return digest.hexdigest(), size


def sync_directory(path: Path) -> None:
    if os.name != "nt":
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def canonical_definition(row) -> list:
    kind, name, definition = row
    if kind == "constraint" and definition.startswith("CHECK "):
        # pg_dump/restore on PG16 round-trips a text[] cast of VARCHAR
        # literals as individual text casts. Preserve all literal values
        # and all other SQL; do not strip arbitrary casts or CHECK clauses.
        literal = r"'(?:[^']|'')*'::character varying"
        cast_element = r"\(" + literal + r"\)::text"
        array_cast = r"\(ARRAY\[(" + literal + r"(?:, " + literal + r")*)\]\)::text\[\]"
        element_casts = r"ARRAY\[(" + cast_element + r"(?:, " + cast_element + r")*)\]"
        def canonical_array(match):
            return "ARRAY[" + ", ".join(re.findall(literal, match.group(1))) + "]::text[]"
        # Run element conversion first: its output won't match array_cast.
        definition = re.sub(element_casts, canonical_array, definition)
        definition = re.sub(array_cast, canonical_array, definition)
    return [kind, name, definition]


def json_write(path: Path, value: dict) -> None:
    pending = path.with_suffix(".pending")
    try:
        with os.fdopen(secure_open(pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL), "wb") as target:
            target.write(json.dumps(value, ensure_ascii=False).encode("utf-8"))
            target.flush()
            os.fsync(target.fileno())
        pending.replace(path)
        sync_directory(path.parent)
    finally:
        pending.unlink(missing_ok=True)


class BackupStore:
    """One instance per running single-worker library; caller drains routes for restore."""

    def __init__(self, mode: str, database_name: str):
        if mode not in {"demo", "release"} or not DB_NAME.fullmatch(database_name) or (
            database_name.lower() in {"postgres", "template0", "template1"}
        ):
            raise BackupError("backup_scope_invalid")
        self.mode = mode
        self.database_name = database_name
        root = Path((os.getenv("LIBRARY_BACKUP_DIR") or str(BASE_DIR / "storage" / "backups"))).expanduser()
        self.root = root.absolute()
        self.connection = connection_settings()
        self.host = self.connection["host"]
        self.port = self.connection["port"]
        self.user = self.connection["user"]
        self._bound_target = None
        self._lock = asyncio.Lock()

    @staticmethod
    async def _identity(conn):
        return tuple(await conn.fetchrow("""
            SELECT host(inet_server_addr()), inet_server_port(),
                   pg_postmaster_start_time(), current_database(),
                   (SELECT oid::bigint FROM pg_database WHERE datname=current_database())
        """))

    async def bind_target(self, leased_connection):
        self._bound_target = await self._identity(leased_connection)

    async def _check_target(self, conn, database):
        if self._bound_target is None:
            return  # Standalone engine tests use their own isolated cluster.
        actual = await self._identity(conn)
        if actual[:3] != self._bound_target[:3] or (
            database == self.database_name and actual != self._bound_target
        ):
            raise BackupError("backup_target_mismatch")

    def _folder(self) -> Path:
        # The configured root is operator-owned; no route accepts a path.
        frontend = (BASE_DIR / "frontend").resolve()
        resolved = self.root.resolve()
        if resolved == frontend or frontend in resolved.parents or resolved in frontend.parents:
            raise BackupError("backup_storage_unavailable")
        return private_dir(private_dir(private_dir(self.root) / self.mode) / self.database_name)

    async def _connect(self, name: str):
        conn = await asyncpg.connect(**self.connection, database=name, timeout=10)
        try:
            await self._check_target(conn, name)
        except BaseException:
            await conn.close()
            raise
        return conn

    @asynccontextmanager
    async def _connection(self, name: str):
        connection = await self._connect(name)
        try:
            yield connection
        finally:
            await connection.close()

    async def _catalog(self, name: str) -> dict:
        async with self._connection(name) as conn:
            if await conn.fetchval("SELECT current_schema()") != "public":
                raise BackupError("backup_incompatible")
            tables = {
                row["relname"] for row in await conn.fetch(
                    "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
                    "WHERE n.nspname='public' AND c.relkind IN ('r','p')"
                )
            }
            if not CORE.issubset(tables) or ("demo_bootstrap" in tables) != (self.mode == "demo"):
                raise BackupError("backup_incompatible")
            if not await conn.fetchval("SELECT EXISTS(SELECT 1 FROM users WHERE role='admin' AND is_active)"):
                raise BackupError("backup_no_active_admin")
            if not await conn.fetchval("SELECT EXISTS(SELECT 1 FROM genres)"):
                raise BackupError("backup_incompatible")
            definitions = await conn.fetch("""
                WITH public_rel AS (
                    SELECT c.oid, c.relname, c.relkind FROM pg_class c
                    JOIN pg_namespace n ON n.oid=c.relnamespace
                    WHERE n.nspname='public' AND c.relkind IN ('r','p','S','v','m','f')
                )
                SELECT 'relation', relname::text, relkind::text FROM public_rel
                UNION ALL
                SELECT 'column', r.relname || '.' || a.attname,
                    concat_ws('|', pg_catalog.format_type(a.atttypid,a.atttypmod),
                        a.attnotnull, a.attidentity, a.attgenerated,
                        pg_get_expr(d.adbin,d.adrelid), a.attcollation::regcollation::text)
                FROM public_rel r JOIN pg_attribute a ON r.oid=a.attrelid
                LEFT JOIN pg_attrdef d ON d.adrelid=r.oid AND d.adnum=a.attnum
                WHERE a.attnum>0 AND NOT a.attisdropped AND r.relkind<>'S'
                UNION ALL
                SELECT 'constraint', r.relname || '.' || k.conname,
                    pg_get_constraintdef(k.oid) || '|' || k.convalidated::text
                FROM public_rel r JOIN pg_constraint k ON k.conrelid=r.oid
                UNION ALL
                SELECT 'index', c.relname::text, pg_get_indexdef(c.oid)
                FROM public_rel r JOIN pg_index i ON i.indrelid=r.oid
                JOIN pg_class c ON c.oid=i.indexrelid
                UNION ALL
                SELECT 'trigger', r.relname || '.' || t.tgname, pg_get_triggerdef(t.oid)
                FROM public_rel r JOIN pg_trigger t ON t.tgrelid=r.oid WHERE NOT t.tgisinternal
                UNION ALL
                SELECT 'routine', p.proname || '(' || pg_get_function_identity_arguments(p.oid) || ')',
                    pg_get_functiondef(p.oid)
                FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
                WHERE n.nspname='public' AND p.prokind IN ('f','p')
                UNION ALL
                SELECT 'view', relname::text, pg_get_viewdef(oid)
                FROM public_rel WHERE relkind IN ('v','m')
                UNION ALL
                SELECT 'sequence', r.relname::text, concat_ws('|', q.seqtypid::regtype, q.seqstart,
                    q.seqincrement, q.seqmax, q.seqmin, q.seqcache, q.seqcycle)
                FROM public_rel r JOIN pg_sequence q ON q.seqrelid=r.oid
                ORDER BY 1,2,3
            """)
            fingerprint = sha256(
                json.dumps([canonical_definition(row) for row in definitions], separators=(",", ":"), ensure_ascii=False).encode()
            ).hexdigest()
            identity = await conn.fetchrow("""
                SELECT oid::bigint, pg_encoding_to_char(encoding) AS encoding, datcollate, datctype,
                    datlocprovider::text, current_setting('server_version_num') AS version
                FROM pg_database WHERE datname=current_database()
            """)
            return {
                "schema": fingerprint,
                "database_oid": identity["oid"],
                "server_major": int(identity["version"]) // 10000,
                "locale": [identity[k] for k in ("encoding", "datcollate", "datctype", "datlocprovider")],
            }

    def _scope(self, connection: dict) -> dict:
        return {"mode": self.mode, "database": self.database_name, "database_oid": connection["database_oid"],
                "host": self.host, "port": self.port}

    def _tool(self, name: str) -> str:
        configured = os.getenv("PG_BIN_DIR")
        if configured:
            path = Path(configured).expanduser() / (name + (".exe" if os.name == "nt" else ""))
            found = str(path.resolve()) if path.is_file() else None
        else:
            found = shutil.which(name)
        if not found:
            raise BackupError("backup_tools_unavailable")
        return found

    async def _run(self, name: str, *args: str, target_write: bool = False, capture: bool = False) -> bytes:
        # Pass only system/runtime settings, never unrelated application
        # secrets, DATABASE_URL, PGOPTIONS or a user's connection profile.
        allow = {"SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "PATH", "PATHEXT", "TEMP", "TMP", "TMPDIR",
                 "LANG", "LC_ALL", "LC_CTYPE", "LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH"}
        environment = {k: v for k, v in os.environ.items() if k.upper() in allow}
        environment["PGCONNECT_TIMEOUT"] = "8"
        if self._bound_target and self._bound_target[0]:
            # Keep libpq on the same TCP endpoint as the application lease,
            # while retaining the configured hostname for auth/passfile.
            environment["PGHOSTADDR"] = self._bound_target[0]
        executable = self._tool(name)
        with self._passfile() as passfile:
            if passfile is not None:
                environment["PGPASSFILE"] = str(passfile)
            try:
                process = await asyncio.create_subprocess_exec(
                    executable, *args, env=environment,
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.PIPE if capture else asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                )
            except (OSError, NotImplementedError):
                raise BackupError("backup_tools_unavailable") from None
            try:
                stdout, _ = await asyncio.wait_for(process.communicate(), TOOL_TIMEOUT)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                # Neither a killed child nor lost transport proves that COMMIT did not occur.
                with suppress(ProcessLookupError):
                    process.kill()
                await process.wait()
                raise BackupError("restore_result_unknown" if target_write else "backup_command_interrupted",
                                  unknown=target_write) from None
        if process.returncode:
            # Even a nonzero exit could follow a lost COMMIT acknowledgment.
            raise BackupError("restore_result_unknown" if target_write else "backup_command_failed",
                              unknown=target_write)
        return stdout or b""

    @contextmanager
    def _passfile(self):
        configured = os.getenv("LIBRARY_PGPASSFILE")
        if configured:
            path = Path(configured).expanduser().absolute()
            private_file(path)
            if os.name != "nt" and (path.stat().st_uid != os.getuid() or path.stat().st_mode & 0o077):
                raise BackupError("backup_storage_unavailable")
            yield path
            return
        password = self.connection["password"]
        if not password:
            yield None
            return
        fields = (self.host, str(self.port), "*", self.user or getpass.getuser(), password)
        if any("\n" in value or "\r" in value for value in fields):
            raise BackupError("backup_credentials_invalid")
        location = self._folder()
        if os.name == "nt":
            # Use the per-user Windows profile, not a shared project directory
            # or system temp. Windows libpq relies on the parent directory ACL.
            profile = os.getenv("LOCALAPPDATA")
            if not profile:
                raise BackupError("backup_storage_unavailable")
            location = Path(profile).absolute()
        with tempfile.TemporaryDirectory(prefix="elib-pgpass-", dir=location) as directory:
            path = Path(directory) / "credentials"
            escaped = [value.replace(chr(92), chr(92)*2).replace(":", chr(92)+":") for value in fields]
            with os.fdopen(secure_open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY), "wb") as target:
                target.write((":".join(escaped) + "\n").encode())
            yield path

    def _options(self, database: str) -> list[str]:
        values = ["--host", self.host, "--port", str(self.port), "--dbname", database, "--no-password"]
        return values + (["--username", self.user] if self.user else [])

    async def _tools(self, major: int) -> None:
        for tool in ("pg_dump", "pg_restore"):
            out = await self._run(tool, "--version", capture=True)
            match = re.search(rb"PostgreSQL\)\s+(\d+)", out)
            if not match or int(match[1]) != major:
                raise BackupError("backup_tools_incompatible")

    def _audit(self, action: str, result: str, actor_id: int, **fields) -> None:
        path = self._folder() / "audit.jsonl"
        if path.exists() or path.is_symlink():
            private_file(path)
        row = {"time": now(), "action": action, "result": result, "actor_id": actor_id, **fields}
        with os.fdopen(secure_open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND), "ab") as log:
            log.write(json.dumps(row, ensure_ascii=False).encode() + b"\n")
            log.flush()
            os.fsync(log.fileno())
        sync_directory(path.parent)

    def _journal(self) -> tuple[bool, str | None]:
        # Startup must not create storage or require client tools. A damaged
        # journal is not evidence that the previous switch completed.
        folder = self.root / self.mode / self.database_name
        path = folder / "audit.jsonl"
        if not path.exists() and not path.is_symlink():
            return False, None
        pending: set[str] = set()
        last_completed: str | None = None
        try:
            if folder != self._folder():
                raise BackupError("backup_storage_unavailable")
            private_file(path)
            with os.fdopen(secure_open(path, os.O_RDONLY), "rb") as source:
                for line in source:
                    event = json.loads(line)
                    if event.get("action") != "restore":
                        continue
                    operation = safe_id(event.get("operation_id"))
                    result = event.get("result")
                    if result in {"target_pending", "unknown"}:
                        pending.add(operation)
                    elif result == "completed":
                        pending.discard(operation)
                        last_completed = operation
            return bool(pending), last_completed
        except (OSError, ValueError, UnicodeError, AttributeError, BackupError):
            return True, last_completed

    async def requires_recovery(self) -> bool:
        return (await asyncio.to_thread(self._journal))[0]

    async def last_completed_restore(self) -> str | None:
        return (await asyncio.to_thread(self._journal))[1]

    @staticmethod
    def _public(manifest: dict) -> dict:
        result = {key: manifest[key] for key in ("backup_id", "created_at", "size_bytes", "status",
                  "verified_at", "purpose", "mode")}
        result["status"] = {"created": "unverified", "corrupt": "invalid",
                            "incompatible": "invalid", "verified": "verified"}[result["status"]]
        kind = {"manual": "manual", "pre_restore": "safety", None: None}[result["purpose"]]
        return {**result, "id": result["backup_id"], "size": result["size_bytes"], "kind": kind}

    def _read(self, backup_id: str) -> tuple[Path, dict]:
        backup_id = safe_id(backup_id)
        folder = self._folder()
        metadata = folder / (backup_id + ".json")
        try:
            private_file(metadata)
            if metadata.stat().st_size > 8192:
                raise BackupError("backup_corrupt")
            with os.fdopen(secure_open(metadata, os.O_RDONLY), "rb") as source:
                manifest = json.load(source)
        except FileNotFoundError:
            raise BackupError("backup_not_found") from None
        except (UnicodeError, ValueError, OSError):
            raise BackupError("backup_corrupt") from None
        if not isinstance(manifest, dict) or manifest.get("backup_id") != backup_id or not (
            manifest.get("format") == FORMAT and manifest.get("mode") == self.mode
        ):
            raise BackupError("backup_corrupt")
        return folder / (backup_id + ".dump"), manifest

    async def list(self) -> list[dict]:
        result = []
        async with self._lock:
            for path in self._folder().glob("*.json"):
                if not ID.fullmatch(path.stem):
                    continue
                try:
                    archive, manifest = self._read(path.stem)
                    private_file(archive)
                    if archive.stat().st_size != manifest["size_bytes"]:
                        manifest["status"] = "corrupt"
                    result.append(self._public(manifest))
                except (BackupError, OSError, KeyError, TypeError):
                    result.append(self._public({"backup_id": path.stem, "created_at": None, "size_bytes": None,
                                                "status": "corrupt", "verified_at": None, "purpose": None,
                                                "mode": self.mode}))
        return sorted(result, key=lambda row: row["created_at"] or "", reverse=True)

    async def _create(self, live: dict, purpose: str) -> dict:
        folder = self._folder()
        backup_id = uuid4().hex
        pending = folder / (backup_id + ".tmp")
        archive = folder / (backup_id + ".dump")
        descriptor = secure_open(pending, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(descriptor)
        try:
            await self._run(
                "pg_dump", *self._options(self.database_name), "--format=custom", "--schema=public",
                "--no-owner", "--no-acl", "--no-tablespaces",
                "--no-publications", "--no-subscriptions", "--file", str(pending),
            )
            digest, size = await asyncio.to_thread(file_digest, pending)
            with os.fdopen(secure_open(pending, os.O_RDWR), "rb+") as output:
                os.fsync(output.fileno())
            if not size:
                raise BackupError("backup_corrupt")
            pending.replace(archive)
            manifest = {
                "format": FORMAT, "backup_id": backup_id, "mode": self.mode, "purpose": purpose,
                "created_at": now(), "size_bytes": size, "status": "created", "verified_at": None,
                "sha256": digest, "scope": self._scope(live),
                "schema": live["schema"], "server_major": live["server_major"], "locale": live["locale"],
            }
            json_write(folder / (backup_id + ".json"), manifest)
            return manifest
        except BaseException:
            archive.unlink(missing_ok=True)
            raise
        finally:
            pending.unlink(missing_ok=True)

    async def create(self, actor_id: int) -> dict:
        async with self._lock:
            self._audit("create", "started", actor_id)
            try:
                live = await self._catalog(self.database_name)
                await self._tools(live["server_major"])
                manifest = await self._create(live, "manual")
                backup_id = manifest["backup_id"]
                self._audit("verify", "started", actor_id, backup_id=backup_id)
                try:
                    async with self._verified_archive(backup_id, live) as (_, manifest):
                        pass
                except Exception:
                    self._audit("verify", "failed", actor_id, backup_id=backup_id)
                    raise
                self._audit("verify", "completed", actor_id, backup_id=backup_id)
            except Exception:
                self._audit("create", "failed", actor_id)
                raise
            self._audit("create", "completed", actor_id, backup_id=backup_id)
            return self._public(manifest)

    @asynccontextmanager
    async def _scratch(self, live: dict):
        name = "elib_verify_" + uuid4().hex
        encoding, collate, ctype, provider = live["locale"]
        # The baseline supports libc locales; other providers fail closed rather than misvalidate collation.
        if provider != "c":
            raise BackupError("backup_incompatible_locale")
        async with self._connection("postgres") as sql:
            encoding, collate, ctype = [
                await sql.fetchval("SELECT quote_literal($1::text)", item) for item in (encoding, collate, ctype)
            ]
            await sql.execute(f'CREATE DATABASE "{name}" TEMPLATE template0 LOCALE_PROVIDER libc ENCODING {encoding} '
                              f'LC_COLLATE {collate} LC_CTYPE {ctype}')
            try:
                yield name
            finally:
                await sql.execute(f'DROP DATABASE "{name}"')

    async def _restore_archive(self, path: Path, name: str, *, target: bool = False) -> None:
        await self._run(
            "pg_restore", *self._options(name), "--clean", "--if-exists", "--single-transaction", "--exit-on-error",
            "--no-owner", "--no-acl", "--no-tablespaces", "--no-publications", "--no-subscriptions",
            str(path), target_write=target,
        )

    @asynccontextmanager
    async def _verified_archive(self, backup_id: str, live: dict, *, require_verified: bool = False):
        archive, manifest = self._read(backup_id)
        folder = self._folder()
        staging = folder / (uuid4().hex + ".check")
        try:
            if manifest.get("scope") != self._scope(live) or any(
                manifest.get(k) != live[k] for k in ("schema", "server_major", "locale")
            ):
                raise BackupError("backup_incompatible")
            if require_verified and manifest.get("status") != "verified":
                raise BackupError("backup_unverified")
            def stage():
                private_file(archive)
                with os.fdopen(secure_open(archive, os.O_RDONLY), "rb") as original, os.fdopen(
                    secure_open(staging, os.O_WRONLY | os.O_CREAT | os.O_EXCL), "wb"
                ) as verified:
                    shutil.copyfileobj(original, verified, length=1024 * 1024)
                digest, size = file_digest(staging)
                if digest != manifest.get("sha256") or size != manifest.get("size_bytes"):
                    raise BackupError("backup_corrupt")
            await asyncio.to_thread(stage)
            async with self._scratch(live) as temporary_db:
                await self._restore_archive(staging, temporary_db)
                trial = await self._catalog(temporary_db)
                if any(trial[k] != live[k] for k in ("schema", "locale", "server_major")):
                    raise BackupError("backup_incompatible")
            verified = {**manifest, "status": "verified", "verified_at": now()}
            json_write(folder / (backup_id + ".json"), verified)
        except (FileNotFoundError, BackupError) as exc:
            code = "backup_corrupt" if isinstance(exc, FileNotFoundError) else exc.code
            if code in {"backup_corrupt", "backup_incompatible", "backup_no_active_admin"}:
                status = "corrupt" if code == "backup_corrupt" else "incompatible"
                with suppress(OSError):
                    json_write(folder / (backup_id + ".json"),
                               {**manifest, "status": status, "verified_at": None})
            if isinstance(exc, FileNotFoundError):
                raise BackupError(code) from None
            raise
        else:
            try:
                yield staging, verified
            finally:
                staging.unlink(missing_ok=True)
            return
        finally:
            staging.unlink(missing_ok=True)

    async def verify(self, backup_id: str, actor_id: int) -> dict:
        safe_id(backup_id)
        async with self._lock:
            self._audit("verify", "started", actor_id, backup_id=backup_id)
            try:
                live = await self._catalog(self.database_name)
                await self._tools(live["server_major"])
                async with self._verified_archive(backup_id, live) as (_, manifest):
                    result = self._public(manifest)
            except Exception:
                self._audit("verify", "failed", actor_id, backup_id=backup_id)
                raise
            self._audit("verify", "completed", actor_id, backup_id=backup_id)
            return result

    async def restore(self, backup_id: str, actor_id: int) -> dict:
        """Caller MUST block admission of requests and drain in-flight requests first."""
        safe_id(backup_id)
        async with self._lock:
            operation = uuid4().hex
            fields = {"backup_id": backup_id, "operation_id": operation}
            self._audit("restore", "started", actor_id, **fields)
            target_verified = False
            target_opened = False
            try:
                live = await self._catalog(self.database_name)
                await self._tools(live["server_major"])
                async with self._verified_archive(backup_id, live, require_verified=True) as (selected, _):
                    safety = await self._create(live, "pre_restore")
                    fields["safety_id"] = safety["backup_id"]
                    async with self._verified_archive(safety["backup_id"], live):
                        self._audit("restore", "safety_verified", actor_id, **fields)
                    if (await self._catalog(self.database_name)) != live:
                        raise BackupError("backup_incompatible")
                    self._audit("restore", "target_pending", actor_id, **fields)
                    target_opened = True
                    await self._restore_archive(selected, self.database_name, target=True)
                    if (await self._catalog(self.database_name)) != live:
                        raise BackupError("restore_result_unknown", unknown=True)
                    target_verified = True
                self._audit("restore", "completed", actor_id, **fields)
            except BaseException as exc:
                unknown = getattr(exc, "unknown", False) or (target_opened and not target_verified)
                code = "restore_result_unknown" if unknown else (
                    "restore_applied_bookkeeping_failed" if target_verified else getattr(exc, "code", "backup_failed")
                )
                # A bookkeeping failure after a verified swap still needs the caller to invalidate sessions.
                uncertain = unknown or target_verified
                with suppress(Exception):
                    self._audit("restore", "unknown" if uncertain else "failed", actor_id, code=code, **fields)
                raise BackupError(code, unknown=uncertain, safety_id=fields.get("safety_id")) from None
            return {**fields, "status": "restored"}
