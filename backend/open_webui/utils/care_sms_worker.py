"""Fixed SDK subprocess protocol. Never prints requests or exception contents."""
import sys
import os

# A script's directory is normally sys.path[0]. This application also has a
# calendar.py, which must never shadow the stdlib calendar used by the SMS SDK.
worker_directory = os.path.dirname(os.path.realpath(__file__))
sys.path[:] = [entry for entry in sys.path
    if os.path.realpath(entry or os.getcwd()) != worker_directory]

import asyncio
import importlib.util
import json

# Load only this fixed sibling; do not put the application's utility directory
# back on sys.path or import the main application's dependency environment.
spec = importlib.util.spec_from_file_location('care_phone_provider',
    os.path.join(worker_directory, 'care_phone_provider.py'))
provider_module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = provider_module
spec.loader.exec_module(provider_module)
AliyunPhoneVerificationProvider = provider_module.AliyunPhoneVerificationProvider
exception_metadata = provider_module.exception_metadata


async def main():
    try:
        value = json.loads(sys.stdin.buffer.read(4097))
        provider = AliyunPhoneVerificationProvider()
        if value['operation'] == 'send':
            await provider.send_code(value['mobile'])
            accepted = True
        elif value['operation'] == 'check':
            accepted = await provider.check_code(value['mobile'], value['code'])
        else:
            raise ValueError('operation')
        print(json.dumps({'ok': True, 'accepted': accepted}))
    except Exception as error:
        print(json.dumps({'ok':False,**exception_metadata(error)}))
        sys.exit(1)


if __name__ == '__main__':
    asyncio.run(main())
