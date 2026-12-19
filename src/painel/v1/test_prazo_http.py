"""Prazo total das chamadas aos Moodles (HTTP_CALL_DEADLINE), contra um servidor HTTP real.

Os mocks de `requests` não servem aqui: o problema está em como os bytes chegam pelo socket.
"""

import gzip
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import requests
from django.conf import settings as django_settings

from monitoring import metrics
from monitoring.http import install_requests_monitoring
from painel.v1.services import MENSAGEM_FALHA_MOODLE, get_json, get_json_api

ENQUADRAMENTOS = ["ate_fechar", "content_length", "chunked", "gzip"]
# Maior que os buffers de leitura, para a resposta normal exigir vários blocos
DADOS = {"diarios": [{"id": i, "fullname": f"Diário {i} é ação"} for i in range(20000)]}


@pytest.fixture
def moodle():
    """Moodle local. `gotejar=True` envia 1 byte a cada 50 ms; `desconectado` avisa que o cliente fechou o socket."""
    estado = SimpleNamespace(gotejar=False, enquadramento="ate_fechar", pedidos=0, desconectado=threading.Event())
    parar = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def _enviar(self, dados):
            if estado.enquadramento == "chunked":
                dados = b"%x\r\n%s\r\n" % (len(dados), dados)
            self.wfile.write(dados)
            self.wfile.flush()

        def do_GET(self):
            estado.pedidos += 1
            corpo = json.dumps(DADOS).encode()
            self.send_response(200)
            if estado.enquadramento == "gzip":
                corpo = gzip.compress(corpo)
                self.send_header("Content-Encoding", "gzip")
            if estado.enquadramento in ("content_length", "gzip"):
                self.send_header("Content-Length", str(len(corpo)))
            elif estado.enquadramento == "chunked":
                self.send_header("Transfer-Encoding", "chunked")
            else:
                self.send_header("Connection", "close")
            self.end_headers()

            if not estado.gotejar:
                meio = len(corpo) // 2
                self._enviar(corpo[:meio])
                self._enviar(corpo[meio:])
                if estado.enquadramento == "chunked":
                    self.wfile.write(b"0\r\n\r\n")
                return
            self.close_connection = True
            try:
                for i in range(len(corpo)):
                    if parar.wait(0.05):
                        return
                    self._enviar(corpo[i : i + 1])
            except OSError:
                estado.desconectado.set()

    servidor = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    servidor.daemon_threads = True
    threading.Thread(target=servidor.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    estado.url = f"http://127.0.0.1:{servidor.server_port}/admin/tool/painelava/api"
    estado.ambiente = SimpleNamespace(nome="lento", pk=1, token="t", moodle_base_api_url=estado.url)  # noqa: S106
    yield estado
    parar.set()
    servidor.shutdown()
    servidor.server_close()


@pytest.mark.parametrize("enquadramento", ENQUADRAMENTOS)
def test_resposta_gotejada_e_interrompida_no_prazo_e_libera_o_socket(moodle, settings, enquadramento):
    settings.HTTP_CALL_DEADLINE = 0.3
    moodle.gotejar, moodle.enquadramento = True, enquadramento

    inicio = time.monotonic()
    with pytest.raises(requests.exceptions.ReadTimeout):
        get_json(f"{moodle.url}/?get_diarios")

    assert 0.3 <= time.monotonic() - inicio < 2
    assert moodle.desconectado.wait(5), "a conexão com o Moodle continuou aberta"
    assert moodle.pedidos == 1, "prazo esgotado não deve gerar nova tentativa"


@pytest.mark.parametrize("enquadramento", ENQUADRAMENTOS)
def test_resposta_normal_chega_inteira(moodle, enquadramento):
    moodle.enquadramento = enquadramento
    assert get_json(f"{moodle.url}/?get_diarios") == DADOS


def test_get_json_api_trata_prazo_esgotado_como_falha_do_moodle(moodle, settings):
    settings.HTTP_CALL_DEADLINE = 0.3
    moodle.gotejar = True
    with patch("painel.v1.services.sentry_sdk.capture_message") as capture:
        assert get_json_api(moodle.ambiente, "get_course_info") is None
    capture.assert_called_once_with(MENSAGEM_FALHA_MOODLE, level="warning")


def test_prazo_esgotado_e_contado_como_timeout_com_a_duracao_do_corpo(moodle, settings, monkeypatch):
    settings.HTTP_CALL_DEADLINE = 0.3
    moodle.gotejar = True
    monkeypatch.setattr(metrics, "METRICS", metrics.Metrics())
    install_requests_monitoring()

    with patch("painel.v1.services.sentry_sdk.capture_message"):
        get_json_api(moodle.ambiente, "get_course_info")

    rotulos = dict(
        dependency="moodle", environment="lento", operation="get_course_info", purpose="application", method="GET"
    )
    valor = metrics.METRICS.registry.get_sample_value
    assert valor("painel_http_client_requests_total", {**rotulos, "status": "none", "result": "timeout"}) == 1
    assert valor("painel_http_client_request_duration_seconds_sum", rotulos) >= 0.3


def test_falha_de_conexao_sem_tempo_restante_nao_refaz(settings):
    settings.HTTP_CALL_DEADLINE = 0.1
    erro = requests.exceptions.ConnectTimeout("t")
    with patch("painel.v1.services.requests.get", side_effect=erro) as get:
        with pytest.raises(requests.exceptions.ConnectTimeout):
            get_json("http://moodle.test/")
    assert get.call_count == 1


def test_prazo_da_chamada_fica_abaixo_do_prazo_do_conjunto():
    assert django_settings.HTTP_CALL_DEADLINE < django_settings.MOODLE_BATCH_DEADLINE
