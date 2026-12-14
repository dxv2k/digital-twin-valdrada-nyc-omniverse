// Healthcheck of the compose `core` service: exit 0 when a Valdrada core answers `server.status` on $PORT with ready=true.
// One request of the wire protocol (docs-vitepress/reference/wire-protocol.md): [u32 length][u8 kind=1][json], big-endian.
import net from 'node:net';

const port = Number(process.env.PORT || 2000);
const body = Buffer.from(JSON.stringify({ id: 1, method: 'server.status', params: {} }));
const head = Buffer.alloc(5);
head.writeUInt32BE(body.length + 1, 0);
head.writeUInt8(1, 4);

const sock = net.connect({ port, host: '127.0.0.1' }, () => sock.write(Buffer.concat([head, body])));
let buf = Buffer.alloc(0);
sock.on('data', (chunk) => {
  buf = Buffer.concat([buf, chunk]);
  while (buf.length >= 5) {
    const n = buf.readUInt32BE(0), kind = buf.readUInt8(4);
    if (buf.length < 4 + n) return;
    const payload = buf.subarray(5, 4 + n);
    buf = buf.subarray(4 + n);
    if (kind !== 1) continue;
    let msg;
    try { msg = JSON.parse(payload); } catch { process.exit(1); }
    if (msg.id === 1) process.exit(msg.result && msg.result.ready ? 0 : 1);
  }
});
sock.on('error', () => process.exit(1));
setTimeout(() => process.exit(1), 4000).unref();
