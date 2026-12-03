/** Authenticate genuine Socket.IO sessions so the smoke exercises the browser's native-tool path. */
import { io } from 'socket.io-client';
import { readFile, writeFile, unlink } from 'node:fs/promises';
import { spawn } from 'node:child_process';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { randomUUID } from 'node:crypto';

const [accountsPath, evidencePath] = process.argv.slice(2);
const accounts = JSON.parse(await readFile(accountsPath, 'utf8'));
const origin = 'https://care.ican.vip';
const sockets = [];
const sessions = {};
const temporary = join(tmpdir(), 'care-test-sessions-' + randomUUID() + '.json');
try {
  for (const role of ['doctor', 'nurse']) {
    const response = await fetch(origin + '/api/v1/auths/signin', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email: role + '@workspace-qa.example.invalid', password: accounts[role] }),
    });
    if (!response.ok) throw new Error('Generated QA sign-in failed');
    const { token } = await response.json();
    const socket = io(origin, { path: '/ws/socket.io', transports: ['websocket'], auth: { token }, reconnection: false });
    sockets.push(socket);
    sessions[role] = await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error('Authenticated socket timed out')), 20000);
      socket.once('connect', () => { clearTimeout(timer); resolve(socket.id); });
      socket.once('connect_error', error => { clearTimeout(timer); reject(error); });
    });
  }
  await writeFile(temporary, JSON.stringify(sessions), { mode: 0o600 });
  const args = [process.env.CARE_SMOKE_SCRIPT || 'test/care_observability_smoke.py', '--accounts', accountsPath, '--sessions', temporary];
  if (evidencePath) args.push('--evidence', evidencePath);
  const code = await new Promise((resolve, reject) => {
    const child = spawn(process.env.CARE_TEST_PYTHON || 'python', args, { stdio: 'inherit' });
    child.once('error', reject); child.once('exit', resolve);
  });
  process.exitCode = code || 0;
} finally {
  for (const socket of sockets) socket.disconnect();
  await unlink(temporary).catch(() => {});
}
