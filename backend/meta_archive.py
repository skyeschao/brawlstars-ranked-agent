"""Pack SQLite into bounded GitHub files; verify and atomically restore snapshots."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3

from .paths import META_ARCHIVE, META_DB, existing_meta_db


CHUNK_BYTES = 32 * 1024 * 1024


def digest(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def pack(source=None, directory=META_ARCHIVE, chunk_bytes=CHUNK_BYTES):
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
    manifest = {'format': 'sqlite-chunks-v1', 'bytes': size, 'sha256': full.hexdigest(), 'parts': parts}
    (directory / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    for path in directory.glob('meta-*.part'):
        if path.name not in {part['file'] for part in parts}:
            path.unlink()
    return manifest


def install(manifest, read_part, destination=META_DB):
    if manifest.get('format') != 'sqlite-chunks-v1' or not manifest.get('parts'):
        raise ValueError('Unsupported or empty database archive')
    names = [part['file'] for part in manifest['parts']]
    if len(set(names)) != len(names) or any(not re.fullmatch(r'meta-\d{5}\.part', n) for n in names):
        raise ValueError('Invalid archive part names')
    destination = Path(destination)
    if destination.exists() and digest(destination) == manifest['sha256']:
        return False
    tmp = destination.with_name(destination.name + '.tmp')
    try:
        full, size = hashlib.sha256(), 0
        with tmp.open('wb') as f:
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


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['pack', 'unpack'])
    parser.add_argument('--database')
    parser.add_argument('--directory', default=META_ARCHIVE)
    args = parser.parse_args()
    directory = Path(args.directory)
    if args.command == 'pack':
        pack(args.database, directory)
    else:
        install(json.loads((directory / 'manifest.json').read_text()),
                lambda name: (directory / name).read_bytes(), args.database or META_DB)
