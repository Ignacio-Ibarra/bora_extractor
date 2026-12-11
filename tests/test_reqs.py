"""Tests de reqs.make_request contra un servidor HTTP local (sin tocar el BORA)."""
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import requests

from bora_extractor import reqs
from bora_extractor.reqs import RateLimitedError, make_request


class _Handler(BaseHTTPRequestHandler):
    # Lo configuran los tests: (status, headers_extra, cuerpo) por path.
    respuestas: dict = {}
    cookies_recibidas: list = []

    def do_GET(self):
        type(self).cookies_recibidas.append(self.headers.get("Cookie"))
        status, headers, cuerpo = type(self).respuestas.get(self.path, (404, {}, b""))
        self.send_response(status)
        for k, v in headers.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)

    def log_message(self, *args):
        pass


@pytest.fixture
def servidor(monkeypatch):
    # Que un proxy corporativo definido en el entorno no intercepte a localhost.
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    # Sesión limpia por test: no arrastrar cookies de otro.
    monkeypatch.setattr(reqs, "_session", requests.Session())

    _Handler.respuestas = {}
    _Handler.cookies_recibidas = []
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    hilo = threading.Thread(target=httpd.serve_forever, daemon=True)
    hilo.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}"
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_200_devuelve_el_html(servidor):
    _Handler.respuestas["/ok"] = (200, {}, "<p>hola ñandú</p>".encode("utf-8"))
    assert make_request(servidor + "/ok") == "<p>hola ñandú</p>"


def test_429_lanza_rate_limited_con_el_mensaje_de_siempre(servidor):
    _Handler.respuestas["/x"] = (429, {}, b"slow down")
    with pytest.raises(RateLimitedError) as info:
        make_request(servidor + "/x")
    assert info.value.status_code == 429
    assert info.value.retry_after is None
    # Compatibilidad: sigue siendo un RuntimeError con el formato anterior.
    assert isinstance(info.value, RuntimeError)
    assert "Error while fetching" in str(info.value)
    assert "429 Client Error" in str(info.value)


def test_429_expone_retry_after_en_segundos(servidor):
    _Handler.respuestas["/x"] = (429, {"Retry-After": "45"}, b"")
    with pytest.raises(RateLimitedError) as info:
        make_request(servidor + "/x")
    assert info.value.retry_after == 45


def test_retry_after_con_fecha_http_se_ignora(servidor):
    _Handler.respuestas["/x"] = (429, {"Retry-After": "Fri, 11 Dec 2026 13:30:00 GMT"}, b"")
    with pytest.raises(RateLimitedError) as info:
        make_request(servidor + "/x")
    assert info.value.retry_after is None


def test_otros_errores_http_son_runtime_error_comun(servidor):
    _Handler.respuestas["/x"] = (503, {}, b"")
    with pytest.raises(RuntimeError) as info:
        make_request(servidor + "/x")
    assert not isinstance(info.value, RateLimitedError)
    assert not hasattr(info.value, "status_code")
    assert "503" in str(info.value)


def test_error_de_conexion_es_runtime_error_comun():
    with pytest.raises(RuntimeError) as info:
        make_request("http://127.0.0.1:1/x", timeout=2)
    assert not isinstance(info.value, RateLimitedError)


def test_las_cookies_se_conservan_entre_pedidos(servidor):
    _Handler.respuestas["/primero"] = (200, {"Set-Cookie": "BoletinWebSession=abc123; Path=/"}, b"a")
    _Handler.respuestas["/segundo"] = (200, {}, b"b")

    make_request(servidor + "/primero")
    make_request(servidor + "/segundo")

    assert _Handler.cookies_recibidas[0] is None
    assert "BoletinWebSession=abc123" in _Handler.cookies_recibidas[1]
