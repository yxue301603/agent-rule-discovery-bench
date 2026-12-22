"""Only the public channel and standalone probe are available in this process."""
import os
import runpy
import socket

if __name__=="__main__":
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as conn:
        conn.connect("/wire/query.sock")
        os.dup2(conn.fileno(),0)
        os.dup2(conn.fileno(),1)
        runpy.run_path("/probe.py",run_name="__main__")
