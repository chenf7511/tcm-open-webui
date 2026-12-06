"""Offline in-memory recovery verification. No plaintext files or model calls.

Run with the standalone image, network=none, archive and separate keys readonly.
Only aggregate counters are printed; no clinical fields are interpreted.
"""
import argparse,base64,hashlib,hmac,json,sqlite3
from collections import Counter
from cryptography.exceptions import InvalidTag
from pathlib import Path,PurePosixPath
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from source_archive_io import Archive


def verify(root,keys):
    manifest=json.loads((root/'manifest.json').read_text());index=root/'inventory.sqlite'
    assert hashlib.sha256(index.read_bytes()).hexdigest()==manifest['inventory_sha256']
    db=sqlite3.connect(index.resolve().as_uri()+'?mode=ro',uri=True)
    archive=Archive(root)
    try:
        macro=hmac.digest((keys/'macrocura-teaching-v1.key').read_bytes(),b'tcm-agent:teaching-case:encryption-v1','sha256')
        count=0;failures=Counter()
        for sha,path in db.execute("SELECT sha256,MIN(path) FROM files WHERE source='macrocura' AND path LIKE '%.enc' GROUP BY sha256"):
            envelope=json.loads(archive.read(sha))
            assert envelope['schema_version']==1 and envelope['algorithm']=='aes-256-gcm'
            decode=lambda k:base64.b64decode(envelope[k],validate=True)
            try:plaintext=AESGCM(macro).decrypt(decode('iv'),decode('ciphertext')+decode('auth_tag'),None)
            except InvalidTag:
                failures[PurePosixPath(path).parts[0]]+=1;continue
            assert hashlib.sha256(plaintext).hexdigest()==envelope['plaintext_sha256']
            json.loads(plaintext);count+=1
        wenzhi=hmac.digest((keys/'wenzhi-archive-v1.key').read_bytes(),b'tcm-agent:wenzhi-export:raw-encryption-v1','sha256')
        wcount=0;synthetic=0
        for path,sha in db.execute("SELECT path,sha256 FROM files WHERE source='wenzhi' AND path LIKE '%.json'"):
            info=json.loads(archive.read(sha))
            if info.get('connector')!='wenzhi_official_export' or 'plaintext_sha256' not in info:continue
            relative=PurePosixPath(info['storage_ref']);assert not relative.is_absolute() and '..' not in relative.parts
            record=db.execute("SELECT sha256 FROM files WHERE source='wenzhi' AND path=?",((PurePosixPath(path).parent.parent/relative).as_posix(),)).fetchone();assert record
            raw=archive.read(record[0]);assert raw[:8]==b'TCMWZ01\0'
            assert hashlib.sha256(raw).hexdigest()==info['cipher_sha256']
            aad=f"tcm-agent:wenzhi-export:v1:{info['plaintext_sha256']}:{info['byte_size']}:{info['detected_type']}".encode()
            plaintext=AESGCM(wenzhi).decrypt(raw[8:20],raw[20:],aad)
            assert len(plaintext)==info['byte_size'] and hashlib.sha256(plaintext).hexdigest()==info['plaintext_sha256']
            wcount+=1;synthetic+=bool(info.get('synthetic'))
        return {'inventory_sha256':manifest['inventory_sha256'],'macrocura_encrypted_objects_verified':count,
            'wenzhi_encrypted_objects_verified':wcount,'wenzhi_synthetic_objects':synthetic,
            'failed_encrypted_objects':sum(failures.values()),'failure_source_categories':dict(failures),
            'complete':not failures,'plaintext_files_created':0,'model_requests':0,'network_required':False}
    finally:db.close();archive.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--archive',type=Path,required=True);parser.add_argument('--keys',type=Path,required=True);args=parser.parse_args()
    result=verify(args.archive,args.keys);print(json.dumps(result),flush=True)
    assert result['complete'],'Some original ciphertext needs historical key reconciliation'
