"""Inside the solver container. Only the bit length and native value cross the wire."""

import hashlib
import json
import runpy
import socket
import struct
import sys


def main():
    sys.stdout = sys.stderr
    respond = runpy.run_path("/submission.py")["respond"]
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.connect("/wire/oracle.sock")
        with conn.makefile("rb") as rx:
            n, cap = struct.unpack("=II", rx.read(8))
            msg = {"length": n}
            h = hashlib.sha256()
            calls = 0
            while calls < cap:
                bits = respond(msg)
                if bits is None:
                    conn.sendall(b"\0")
                    break
                if type(bits) is not str or len(bits) != n or set(bits) - {"0", "1"}:
                    raise ValueError("Expected one bit per coordinate")
                query = (int(bits, 2) << (-n % 8)).to_bytes((n + 7) // 8, "big")
                conn.sendall(b"\1" + query)
                raw = rx.read(8)
                (value,) = struct.unpack("=d", raw)
                h.update(query + struct.pack("!d", value))
                calls += 1
                msg = {"value": value}
            sys.__stdout__.write(json.dumps({"calls": calls, "trajectory": h.hexdigest()}) + "\n")


if __name__ == "__main__":
    main()
