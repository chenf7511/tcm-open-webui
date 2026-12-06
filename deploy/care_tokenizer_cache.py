"""Prepare the public vocabulary once; runtime counting works without internet.

This is a public tokenizer artifact, never hospital content or a model key.
Its exact URL/hash are those in the installed tiktoken cl100k_base registry.
"""
import hashlib,os
from pathlib import Path
from urllib.request import urlopen
URL='https://openaipublic.blob.core.windows.net/encodings/cl100k_base.tiktoken'
SHA256='223921b76ee99bde995b7ff738513eef100fb51d18c93597a113bcffe865b2a7'
NAME=hashlib.sha1(URL.encode()).hexdigest()


def ensure_cache(root,seed=None):
    root=Path(root);root.mkdir(mode=0o700,parents=True,exist_ok=True);path=root/NAME
    if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest()==SHA256:return path
    if seed is not None:raw=Path(seed).read_bytes()
    else:
        with urlopen(URL,timeout=30) as response:raw=response.read(2_000_001)
    if len(raw)>2_000_000 or hashlib.sha256(raw).hexdigest()!=SHA256:raise ValueError('Public tokenizer checksum failed')
    temporary=root/(NAME+'.tmp')
    with temporary.open('wb') as stream:stream.write(raw);stream.flush();os.fsync(stream.fileno())
    temporary.chmod(0o600);os.replace(temporary,path);return path
