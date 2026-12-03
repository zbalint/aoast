import http.client
import socket
import subprocess
import httpx
import requests
from urllib import request
from urllib.request import urlopen as fetch_url


def network_calls(url: str) -> None:
    # ruleid: no-network-client
    fetch_url(url)
    # ruleid: no-network-client
    request.urlopen(url)
    # ruleid: no-network-client
    request.urlretrieve(url, "out.txt")
    # ruleid: no-network-client
    http.client.HTTPConnection("example.test")
    # ruleid: no-network-client
    http.client.HTTPSConnection("example.test")
    # ruleid: no-network-client
    socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    # ruleid: no-network-client
    socket.create_connection(("example.test", 80))
    # ruleid: no-network-client
    requests.get(url)
    # ruleid: no-network-client
    httpx.get(url)


def allowed_calls() -> None:
    # ok: no-network-client
    request.Request("http://127.0.0.1")
    # ok: no-network-client
    http.client.HTTPMessage()
    # ok: no-network-client
    http.client.HTTPException("error")
    # ok: no-network-client
    socket.gethostname()
    # ok: no-network-client
    subprocess.run(["git", "fetch"], check=True)
