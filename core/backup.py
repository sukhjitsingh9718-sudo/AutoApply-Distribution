"""Consistent, user-bound encrypted backups and restoration into empty profiles."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import sqlite3
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

from core.filesystem import atomic_rename, native_path
from core.secret_store import protect, unprotect

MAX_BYTES = 100 * 1024 * 1024


def create_backup(data_dir: Path, destination: Path) -> Path:
    data_dir = data_dir.resolve()
    if destination.exists():
        raise ValueError('Backup destination already exists')
    files = {}
    remaining = MAX_BYTES

    def capture(member, path):
        nonlocal remaining
        if path.is_symlink() or not path.is_file():
            return
        if path.stat().st_size > remaining:
            raise ValueError('Profile exceeds the 100 MB backup limit')
        with path.open('rb') as source:
            value = source.read(remaining + 1)
        if len(value) > remaining:
            raise ValueError('Profile exceeds the 100 MB backup limit')
        files[member] = value
        remaining -= len(value)

    config = data_dir / 'config.json'
    capture('config.json', config)
    profile_root = Path(native_path(data_dir / 'profile'))
    for path in profile_root.rglob('*'):
        if path.is_file() and not path.is_symlink():
            member = 'profile/' + path.relative_to(profile_root).as_posix()
            capture(member, path)
    for path in data_dir.glob('default_resume.*'):
        capture(path.name, path)
    db_path = data_dir / 'autoapply.db'
    if db_path.exists():
        with tempfile.TemporaryDirectory(dir=data_dir) as temp:
            copy = Path(temp) / 'snapshot.db'
            with sqlite3.connect(db_path) as source, sqlite3.connect(copy) as target:
                source.backup(target)
            source.close()
            target.close()
            capture('autoapply.db', copy)
    metadata = {'source_root':str(data_dir), 'sha256':{name:hashlib.sha256(value).hexdigest() for name,value in files.items()}}
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, value in files.items():
            archive.writestr(name, value)
        archive.writestr('manifest.json', json.dumps(metadata))
    protected = protect(base64.b64encode(stream.getvalue()).decode('ascii'))
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open('x', encoding='ascii') as output:
        output.write(protected)
    return destination


def restore_backup(archive_path: Path, destination: Path) -> Path:
    """Never overwrite an existing profile or extract browser sessions/API tokens."""
    if destination.exists() and any(destination.iterdir()):
        raise ValueError('Restore into a new empty directory')
    if archive_path.stat().st_size > MAX_BYTES * 3:
        raise ValueError('Backup is too large')
    payload = base64.b64decode(unprotect(archive_path.read_text(encoding='ascii')), validate=True)
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        names = archive.namelist()
        if len(set(names)) != len(names) or sum(item.file_size for item in archive.infolist()) > MAX_BYTES:
            raise ValueError('Invalid backup size or duplicate members')
        for name in names:
            path = PurePosixPath(name)
            if path.is_absolute() or '..' in path.parts or '\\' in name or ':' in name:
                raise ValueError('Invalid archive path')
            if name not in ('manifest.json','config.json','autoapply.db') and not name.startswith(('profile/', 'default_resume.')):
                raise ValueError('Unexpected backup member')
        manifest = json.loads(archive.read('manifest.json'))
        if not isinstance(manifest, dict) or not isinstance(manifest.get('sha256'), dict) or not isinstance(manifest.get('source_root'), str):
            raise ValueError('Invalid backup manifest')
        contents = {name:archive.read(name) for name in names if name != 'manifest.json'}
        if set(contents) != set(manifest['sha256']):
            raise ValueError('Incomplete backup')
        for name, content in contents.items():
            if hashlib.sha256(content).hexdigest() != manifest['sha256'][name]:
                raise ValueError('Backup checksum mismatch')
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as stage:
        staging = Path(stage) / 'restore'
        staging.mkdir()
        for name, content in contents.items():
            file = Path(native_path(staging / name))
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(content)
        if 'autoapply.db' in contents:
            with sqlite3.connect(staging / 'autoapply.db') as connection:
                if connection.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                    raise ValueError('Backup database is damaged')
            connection.close()
        if 'autoapply.db' in contents:
            old_prefix = str(Path(manifest['source_root']))
            new_prefix = str(destination.resolve())
            with sqlite3.connect(staging / 'autoapply.db') as connection:
                tables = [row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")]
                for table in tables:
                    # Only known artifact columns, never arbitrary candidate text.
                    if table not in ('applications', 'application_checkpoints', 'resume_versions', 'uploaded_documents', 'cv_generation'):
                        continue
                    columns = [row[1] for row in connection.execute(f'PRAGMA table_info("{table}")')]
                    for column in columns:
                        if column.endswith('_path') or (table == 'cv_generation' and column == 'directory'):
                            rows = connection.execute(f'SELECT rowid, "{column}" FROM "{table}"').fetchall()
                            for rowid, value in rows:
                                if isinstance(value, str):
                                    value = value.removeprefix('\\\\?\\')
                                if isinstance(value, str) and value.startswith(old_prefix + os.sep):
                                    connection.execute(f'UPDATE "{table}" SET "{column}"=? WHERE rowid=?',
                                                       ((native_path(Path(new_prefix + value[len(old_prefix):])) if table == "cv_generation" else new_prefix + value[len(old_prefix):]), rowid))
            connection.close()
        if 'config.json' in contents:
            from config.settings import AppConfig
            config = AppConfig(**json.loads(contents['config.json']))
            old_root = Path(manifest['source_root'])
            def relocate(value):
                if not value:
                    return value
                try:
                    return str(destination.resolve() / Path(value).relative_to(old_root))
                except ValueError:
                    return value
            config.profile.fallback_resume_path = relocate(config.profile.fallback_resume_path)
            for resume in config.resumes:
                resume.path = relocate(resume.path)
            # Restores always require intentional restart and review.
            config.bot.dry_run = True
            config.bot.apply_mode = 'review'
            config.bot.schedule.enabled = False
            config.discovery_plan.enabled = False
            config.discovery_plan.generate_shortlist = False
            text = config.model_dump_json(indent=2)
            (staging / 'config.json').write_text(text, encoding='utf-8')
            (staging / 'config.last-good.json').write_text(text, encoding='utf-8')
        operations = staging / 'profile/operations'
        operations.mkdir(parents=True, exist_ok=True)
        (operations / 'STOP').write_text('Restored backup requires explicit review and resume.\n', encoding='utf-8')
        queue_path = operations / 'queue.json'
        if queue_path.exists():
            queue = json.loads(queue_path.read_text(encoding='utf-8'))
            for packet in queue.get('jobs', []):
                packet['cv_approved'] = packet['application_approved'] = False
            queue_path.write_text(json.dumps(queue, indent=2), encoding='utf-8')
        if (staging / 'autoapply.db').exists():
            with sqlite3.connect(staging / 'autoapply.db') as connection:
                if connection.execute("SELECT 1 FROM sqlite_master WHERE name='submission_intents'").fetchone():
                    connection.execute("UPDATE submission_intents SET state='revoked',note='Backup restored; new consent required' WHERE state IN ('authorized','executing')")
            connection.close()
        if destination.exists():
            destination.rmdir()  # verified empty; fail if another writer appeared
        atomic_rename(staging, destination)
    return destination
