import os
from typing import Optional

import requests
from requests import Response, RequestException
from requests.exceptions import HTTPError
from dotenv import load_dotenv
from bora_extractor.config import DEFAULT_HEADERS

load_dotenv()

# Sesión compartida por todos los pedidos del proceso: conserva las cookies que
# entrega el BORA (BoletinWebSession y las del balanceador) y reutiliza la
# conexión, como lo haría un navegador. Un `requests.get` suelto empieza cada
# vez sin cookies y abre una conexión nueva, que es lo que más se parece a un
# bot. No es thread-safe: se asume un uso secuencial.
_session = requests.Session()


class RateLimitedError(RuntimeError):
    """El BORA respondió 429 (Too Many Requests).

    Es un RuntimeError, igual que el resto de los fallos de este módulo, y el
    mensaje conserva el formato de siempre ("Error while fetching <url>: ..."),
    así que quien ya atrapaba RuntimeError sigue funcionando. Quien quiera
    distinguirlo (para esperar y reintentar en vez de darlo por perdido) puede
    mirar `status_code` o capturar esta clase.

    `retry_after` son los segundos que pidió el servidor en la cabecera
    Retry-After, o None si no la mandó o venía en otro formato.
    """

    status_code = 429

    def __init__(self, message: str, retry_after: Optional[int] = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


def set_proxy_config() -> None:
    proxy_host = os.getenv("BORA_PROXY_HOST")
    proxy_port = os.getenv("BORA_PROXY_PORT")
    proxy_user = os.getenv("BORA_PROXY_USER")
    proxy_pass = os.getenv("BORA_PROXY_PASS")

    if not all([proxy_host, proxy_port, proxy_user, proxy_pass]):
        return

    proxy_url = f"http://{proxy_user}:{proxy_pass}@{proxy_host}:{proxy_port}"
    os.environ['HTTP_PROXY'] = proxy_url
    os.environ['HTTPS_PROXY'] = proxy_url


def _retry_after_segundos(response: Optional[Response]) -> Optional[int]:
    """Retry-After en segundos. La variante con fecha HTTP no se interpreta (None)."""
    if response is None:
        return None
    valor = response.headers.get("Retry-After")
    if valor is None:
        return None
    try:
        return max(0, int(valor.strip()))
    except ValueError:
        return None


def make_request(url: str, timeout: int = 15) -> Response:

    try:
        response = _session.get(url, headers=DEFAULT_HEADERS, timeout=timeout)
        response.raise_for_status()
        return response.content.decode('utf-8')
    except HTTPError as exc:
        if exc.response is not None and exc.response.status_code == 429:
            raise RateLimitedError(
                f"Error while fetching {url}: {exc}",
                retry_after=_retry_after_segundos(exc.response),
            ) from exc
        raise RuntimeError(f"Error while fetching {url}: {exc}") from exc
    except RequestException as exc:
        raise RuntimeError(f"Error while fetching {url}: {exc}") from exc
