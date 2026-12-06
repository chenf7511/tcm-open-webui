"""Start the exact imported baseline and close registration before exposing it."""
import subprocess
import time
import sys
from urllib.request import urlopen
from pathlib import Path

ROOT=Path('/root/chat-platform-evaluation-20261130')
image='ghcr.io/librechat-ai/librechat-dev-api:4700c44eb77c142b4f9f8b87476924f22890eb39'
for _ in range(120):
    if subprocess.run(['docker','image','inspect',image],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode==0:break
    time.sleep(1)
else:raise RuntimeError('Image import is not finished')
compose=['docker','compose','--env-file','private/compose.env','-f','scripts/compose.yaml']
subprocess.run(compose+['up','-d','--pull','never','librechat'],cwd=ROOT,check=True)
for _ in range(120):
    try:
        with urlopen('http://127.0.0.1:28082/api/config',timeout=3) as response:
            if response.status==200:break
    except Exception:pass
    time.sleep(1)
else:raise RuntimeError('LibreChat startup did not become ready')
subprocess.run([sys.executable,'scripts/verify_librechat.py','seed'],cwd=ROOT,check=True)
subprocess.run(compose+['up','-d','--pull','never','librechat'],cwd=ROOT,check=True)
print('LibreChat bootstrapped; registration closed in container environment',flush=True)
