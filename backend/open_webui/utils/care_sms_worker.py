"""Fixed SDK subprocess protocol. Never prints requests or exception contents."""
import asyncio
import json
import sys
from care_phone_provider import AliyunPhoneVerificationProvider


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
    except Exception:
        print('{"ok":false}')
        sys.exit(1)


if __name__ == '__main__':
    asyncio.run(main())
