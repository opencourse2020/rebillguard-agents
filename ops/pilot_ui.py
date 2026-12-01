"""Owner-only host loopback forwarding to Django on an internal Docker network."""

import os
import select
import socket
import socketserver
import subprocess
import sys


def forward_stdio():
    # Docker exec provides separate stdin and stdout pipes inside the app container.
    with socket.create_connection(("127.0.0.1", 8000), timeout=5) as app:
        app.settimeout(30)
        readers = [app, sys.stdin.fileno()]
        while ready := select.select(readers, [], [], 60)[0]:
            for source in ready:
                if source is app:
                    data = app.recv(65536)
                    if not data:
                        return
                    sys.stdout.buffer.write(data)
                    sys.stdout.buffer.flush()
                else:
                    data = os.read(source, 65536)
                    if data:
                        app.sendall(data)
                    else:
                        readers.remove(source)
                        app.shutdown(socket.SHUT_WR)


def serve(container):
    class Connection(socketserver.BaseRequestHandler):
        def handle(self):
            subprocess.run(
                [
                    "docker",
                    "exec",
                    "-i",
                    container,
                    "python",
                    "ops/pilot_ui.py",
                    "stdio",
                ],
                stdin=self.request,
                stdout=self.request,
                timeout=90,
                check=False,
            )

    class LoopbackServer(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True

    with LoopbackServer(("127.0.0.1", 8883), Connection) as server:
        print(
            "Admin available at http://127.0.0.1:8883/admin/ (Ctrl-C to close)",
            flush=True,
        )
        server.serve_forever()


if __name__ == "__main__":
    if sys.argv[1:] == ["stdio"]:
        forward_stdio()
    else:
        serve(sys.argv[1])
