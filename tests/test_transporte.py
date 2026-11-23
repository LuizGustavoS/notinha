"""mTLS de verdade contra um servidor HTTPS local que exige certificado de cliente."""

from __future__ import annotations

import http.server
import ssl
import threading
from pathlib import Path

from cryptography.hazmat.primitives import serialization

from notinha.certificado import Certificado
from notinha.transporte import criar_sessao

from .conftest import gerar_cert


def test_mtls_e_sem_chave_em_disco(certificado: Certificado, tmp_path: Path) -> None:
    # servidor
    s_chave, s_cert = gerar_cert("localhost")
    srv_pem = tmp_path / "srv.pem"
    srv_pem.write_bytes(
        s_chave.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        + s_cert.public_bytes(serialization.Encoding.PEM)
    )
    srv_ca = tmp_path / "srv-ca.pem"
    srv_ca.write_bytes(s_cert.public_bytes(serialization.Encoding.PEM))
    cli_ca = tmp_path / "cli-ca.pem"
    cli_ca.write_bytes(certificado.certificado.public_bytes(serialization.Encoding.PEM))

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            peer = self.connection.getpeercert()  # type: ignore[attr-defined]
            cn = dict(x[0] for x in peer["subject"])["commonName"]
            self.send_response(200)
            self.end_headers()
            self.wfile.write(cn.encode())

        def log_message(self, *a: object) -> None:
            pass

    httpd = http.server.HTTPServer(("localhost", 0), H)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(srv_pem)
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.load_verify_locations(cli_ca)
    httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()

    import tempfile

    antes = set(Path(tempfile.gettempdir()).iterdir())
    try:
        sessao = criar_sessao(certificado, ca_bundle=srv_ca)
        r = sessao.get(f"https://localhost:{httpd.server_port}/", timeout=10)
        assert r.status_code == 200
        assert r.text.endswith("11222333000181")  # servidor viu nosso certificado
    finally:
        httpd.shutdown()
    depois = set(Path(tempfile.gettempdir()).iterdir())
    assert not [p for p in depois - antes if p.suffix == ".pem"]  # nada ficou no /tmp
