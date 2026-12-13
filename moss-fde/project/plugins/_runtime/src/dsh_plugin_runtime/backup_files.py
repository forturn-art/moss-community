"""Snapshot referenced originals within owner-declared roots; never arbitrary paths."""
import hashlib
import json
from pathlib import Path


def capture_files(references, allowed_roots, destination, budget=None):
    roots = [Path(root).resolve() for root in allowed_roots]
    destination = Path(destination)
    copied = []
    total = sum(p.stat().st_size for p in destination.rglob('*') if p.is_file())
    for ref in references:
        path = Path(ref['path'])
        if not path.is_absolute():
            raise ValueError('original_outside_scope')
        resolved = path.resolve()
        if path.is_symlink() or not any(resolved.is_relative_to(root) for root in roots):
            raise ValueError('original_outside_scope')
        if not path.is_file():
            raise ValueError('original_missing')
        before = path.stat()
        marker = hashlib.sha256(str(path).encode()).hexdigest()
        name = 'originals/' + marker + '.original'
        output = destination / name
        output.parent.mkdir(exist_ok=True)
        sha = hashlib.sha256()
        with path.open('rb') as source, output.open('xb') as target:
            while raw := source.read(4*1024*1024):
                total += len(raw)
                if budget:
                    budget.check(total)
                sha.update(raw)
                target.write(raw)
        after = path.stat()
        if (before.st_size,before.st_mtime_ns,before.st_ino) != (after.st_size,after.st_mtime_ns,after.st_ino):
            raise ValueError('original_changed')
        if ref.get('sha256') and ref['sha256'] != sha.hexdigest():
            raise ValueError('original_changed')
        copied.append({**{k:v for k,v in ref.items() if k != 'path'},'source_path':str(path),'file':name,'sha256':sha.hexdigest(),'size':before.st_size})
    (destination / 'file-references.json').write_text(json.dumps(copied,ensure_ascii=False,sort_keys=True),encoding='utf-8')
    return ['file-references.json', *[ref['file'] for ref in copied]]


def validate_files(staged):
    root = Path(staged).resolve()
    refs = json.loads((root / 'file-references.json').read_text())
    for ref in refs:
        path = root / ref['file']
        if not path.resolve().is_relative_to(root) or path.is_symlink() or not path.is_file():
            raise ValueError('original_missing')
        sha = hashlib.sha256()
        with path.open('rb') as f:
            while raw := f.read(4*1024*1024):
                sha.update(raw)
        if sha.hexdigest() != ref['sha256'] or path.stat().st_size != ref['size']:
            raise ValueError('original_changed')
    return refs
