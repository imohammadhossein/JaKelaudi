"""A small SSH server for tests and demos. It runs each command with /bin/sh in its own home folder, as whoever runs
this program, and lets in only the keys in AUTHORIZED.

Usage: python -m tests.ssh_server PORT HOME HOSTKEY AUTHORIZED   (HOSTKEY is made when missing)
"""
import asyncio
import os
import sys
from pathlib import Path

import asyncssh


def serve(home):
    async def handle(process):
        if not process.command:
            process.stderr.write(b"This test server runs commands only.\n")
            process.exit(1)
            return
        env = {"HOME": str(home), "PATH": "/usr/local/bin:/usr/bin:/bin", "USER": os.environ.get("USER", "test"), "LANG": "C.UTF-8"}
        local = await asyncio.create_subprocess_exec("/bin/sh", "-c", process.command, cwd=home, env=env,
                                                     stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                                                     stderr=asyncio.subprocess.PIPE)
        async def copy(src, dst, close=None):
            try:
                while data := await src.read(65536):
                    dst.write(data)
                    await dst.drain()
            except (OSError, asyncssh.Error):
                pass  # the client closed the channel early
            finally:
                if close:
                    close()

        feed = asyncio.create_task(copy(process.stdin, local.stdin, local.stdin.close))
        await asyncio.gather(copy(local.stdout, process.stdout), copy(local.stderr, process.stderr))
        if local.returncode is None:
            try:
                status = await asyncio.wait_for(local.wait(), 2)
            except asyncio.TimeoutError:  # its output is no longer read: stop it
                local.kill()
                status = await local.wait()
        else:
            status = local.returncode
        feed.cancel()
        try:
            process.exit(status)
        except (OSError, asyncssh.Error):
            pass
    return handle


async def start(port, home, hostkey, authorized):
    hostkey = Path(hostkey)
    if not hostkey.exists():
        hostkey.write_bytes(asyncssh.generate_private_key("ssh-ed25519").export_private_key())
        hostkey.chmod(0o600)
    Path(home).mkdir(parents=True, exist_ok=True)
    return await asyncssh.create_server(asyncssh.SSHServer, "127.0.0.1", port, server_host_keys=[str(hostkey)],
                                        authorized_client_keys=str(authorized), process_factory=serve(Path(home)),
                                        encoding=None, allow_scp=False)


async def main():
    port, home, hostkey, authorized = int(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4]
    await start(port, home, hostkey, authorized)
    print("ready", flush=True)
    await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())
