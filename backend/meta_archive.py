"""Pack SQLite into bounded GitHub files; verify and atomically restore snapshots."""
import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile

from .paths import META_ARCHIVE, META_DB, META_SERVING, existing_meta_db


CHUNK_BYTES = 32 * 1024 * 1024


def digest(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def pack(source=None, directory=META_ARCHIVE, chunk_bytes=CHUNK_BYTES, fmt='sqlite-chunks-v1', extra=None):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    parts, full, size = [], hashlib.sha256(), 0
    with open(source or existing_meta_db(), 'rb') as f:
        while block := f.read(chunk_bytes):
            name = f'meta-{len(parts):05d}.part'
            (directory / name).write_bytes(block)
            parts.append({'file': name, 'bytes': len(block), 'sha256': hashlib.sha256(block).hexdigest()})
            full.update(block)
            size += len(block)
    manifest = {'format': fmt, 'bytes': size, 'sha256': full.hexdigest(), **(extra or {}), 'parts': parts}
    (directory / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    for path in directory.glob('meta-*.part'):
        if path.name not in {part['file'] for part in parts}:
            path.unlink()
    return manifest


def slim(source, destination):
    """Copy only what the draft engine reads: battles, brawlers and evidence without the raw battle JSON."""
    if os.path.exists(destination):
        os.remove(destination)
    db = sqlite3.connect(destination)
    try:
        db.execute('ATTACH DATABASE ? AS src', (str(source),))
        for name, sql in db.execute("SELECT name, sql FROM src.sqlite_master WHERE type='table' "
                                    "AND name IN ('battles', 'brawlers', 'battle_evidence', 'season_maps')").fetchall():
            db.execute(sql)
            if name == 'battle_evidence':
                db.execute("INSERT INTO battle_evidence (battle_id, season, min_rank, max_rank, source, raw) "
                           "SELECT battle_id, season, min_rank, max_rank, source, '' FROM src.battle_evidence")
            else:
                db.execute(f'INSERT INTO main.{name} SELECT * FROM src.{name}')
        db.commit()
        db.execute('DETACH DATABASE src')
        db.execute('VACUUM')
    finally:
        db.close()


def pack_serving(source=None, directory=META_SERVING, chunk_bytes=CHUNK_BYTES):
    """The hosted app downloads this slim, gzipped snapshot instead of the full archive (about a tenth the size)."""
    with tempfile.TemporaryDirectory() as tmp:
        db_path = os.path.join(tmp, 'serving.db')
        slim(source or existing_meta_db(), db_path)
        gz_path = db_path + '.gz'
        with open(db_path, 'rb') as src, open(gz_path, 'wb') as raw, \
                gzip.GzipFile(fileobj=raw, mode='wb', compresslevel=6, mtime=0) as gz:
            shutil.copyfileobj(src, gz, 1024 * 1024)
        return pack(gz_path, directory, chunk_bytes, fmt='sqlite-gzip-chunks-v1', extra={'db_sha256': digest(db_path)})


def install(manifest, read_part, destination=META_DB):
    fmt = manifest.get('format')
    if fmt not in ('sqlite-chunks-v1', 'sqlite-gzip-chunks-v1') or not manifest.get('parts'):
        raise ValueError('Unsupported or empty database archive')
    gzipped = fmt == 'sqlite-gzip-chunks-v1'
    names = [part['file'] for part in manifest['parts']]
    if len(set(names)) != len(names) or any(not re.fullmatch(r'meta-\d{5}\.part', n) for n in names):
        raise ValueError('Invalid archive part names')
    destination = Path(destination)
    if destination.exists() and digest(destination) == manifest['db_sha256' if gzipped else 'sha256']:
        return False
    tmp = destination.with_name(destination.name + '.tmp')
    packed = destination.with_name(destination.name + '.gz.tmp') if gzipped else tmp
    try:
        full, size = hashlib.sha256(), 0
        with packed.open('wb') as f:
            for part in manifest['parts']:
                if not 0 < part['bytes'] <= CHUNK_BYTES:
                    raise ValueError('Archive part too large')
                block = read_part(part['file'])
                if len(block) != part['bytes'] or hashlib.sha256(block).hexdigest() != part['sha256']:
                    raise ValueError('Archive part checksum mismatch')
                f.write(block)
                full.update(block)
                size += len(block)
        if size != manifest['bytes'] or full.hexdigest() != manifest['sha256']:
            raise ValueError('Database checksum mismatch')
        if gzipped:
            with gzip.open(packed, 'rb') as src, tmp.open('wb') as out:
                shutil.copyfileobj(src, out, 1024 * 1024)
            if digest(tmp) != manifest['db_sha256']:
                raise ValueError('Database checksum mismatch')
        db = sqlite3.connect(tmp)
        try:
            if db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise ValueError('Database integrity check failed')
        finally:
            db.close()
        os.replace(tmp, destination)
        return True
    finally:
        tmp.unlink(missing_ok=True)
        packed.unlink(missing_ok=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['pack', 'pack-serving', 'unpack'])
    parser.add_argument('--database')
    parser.add_argument('--directory')
    args = parser.parse_args()
    directory = Path(args.directory or (META_SERVING if args.command == 'pack-serving' else META_ARCHIVE))
    if args.command == 'pack':
        pack(args.database, directory)
    elif args.command == 'pack-serving':
        pack_serving(args.database, directory)
    else:
        install(json.loads((directory / 'manifest.json').read_text()),
                lambda name: (directory / name).read_bytes(), args.database or META_DB)
