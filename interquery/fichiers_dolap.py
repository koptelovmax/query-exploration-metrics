"""Empreintes et écritures atomiques indépendantes de la configuration active."""
import hashlib
import json
import os
from pathlib import Path
import tempfile


def digest(path):
    with Path(path).open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def content_hash(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def write_json(path, obj):
    path = Path(path)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix="."+path.name)
    try:
        with os.fdopen(fd,"w",encoding="utf-8") as stream:
            json.dump(obj,stream,ensure_ascii=False,indent=2,allow_nan=False)
            stream.write("\n")
        os.replace(tmp,path)
    finally:
        Path(tmp).unlink(missing_ok=True)


