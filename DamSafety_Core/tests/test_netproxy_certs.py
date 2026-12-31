#!/usr/bin/env python3
"""Core 1.33.1: damsuite.netproxy uses this computer's certificate authorities when Python's own
list does not know a server's, and still refuses a server neither list knows.

A real https server on 127.0.0.1 with a certificate from an authority made here (needs the
openssl program; the tests skip without it). Run: python3 DamSafety_Core/tests/test_netproxy_certs.py
"""
import http.server
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

from DamSafety_Core.damsuite import netproxy, packengine as PE  # noqa: E402


def make_certs(d):
    """An authority (ca.pem) and a certificate it signed for 127.0.0.1 (srv.pem, srv.key)."""
    def ossl(*a):
        subprocess.run(("openssl",) + a, cwd=d, check=True, capture_output=True)
    with open(os.path.join(d, "x.cnf"), "w") as f:
        f.write("[req]\ndistinguished_name=dn\nprompt=no\n[dn]\nCN=Test\n"
                "[ca]\nbasicConstraints=critical,CA:TRUE\nkeyUsage=critical,keyCertSign,cRLSign\n"
                "subjectKeyIdentifier=hash\n"
                "[srv]\nbasicConstraints=CA:FALSE\nsubjectAltName=IP:127.0.0.1\n"
                "extendedKeyUsage=serverAuth\nsubjectKeyIdentifier=hash\n"
                "authorityKeyIdentifier=keyid\n")
    ossl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "ca.key", "-out", "ca.pem",
         "-days", "30", "-subj", "/CN=Test office authority", "-config", "x.cnf",
         "-extensions", "ca")
    ossl("req", "-newkey", "rsa:2048", "-nodes", "-keyout", "srv.key", "-out", "srv.csr",
         "-subj", "/CN=127.0.0.1", "-config", "x.cnf")
    ossl("x509", "-req", "-in", "srv.csr", "-CA", "ca.pem", "-CAkey", "ca.key", "-CAcreateserial",
         "-out", "srv.pem", "-days", "30", "-extfile", "x.cnf", "-extensions", "srv")


class Handler(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        self.server.bodies.append(self.rfile.read(int(self.headers["Content-Length"])))
        self.do_GET()

    def do_GET(self):
        body = b'{"ok": 1}'
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


class Server(http.server.ThreadingHTTPServer):
    def handle_error(self, request, client_address):     # a refused handshake is expected here
        pass


@unittest.skipUnless(shutil.which("openssl"), "needs the openssl program")
class CertTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = tempfile.mkdtemp()
        make_certs(cls.d)
        with open(os.path.join(cls.d, "ca.pem")) as f:
            cls.der = ssl.PEM_cert_to_DER_cert(f.read())
        cls.srv = Server(("127.0.0.1", 0), Handler)
        cls.srv.bodies = []
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(os.path.join(cls.d, "srv.pem"), os.path.join(cls.d, "srv.key"))
        cls.srv.socket = ctx.wrap_socket(cls.srv.socket, server_side=True,
                                         do_handshake_on_connect=False)
        cls.url = "https://127.0.0.1:{}/q".format(cls.srv.server_address[1])
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        shutil.rmtree(cls.d, ignore_errors=True)

    def setUp(self):
        self.srv.bodies.clear()
        for p in (mock.patch.dict(netproxy._store, {"ctx": None, "use": False}),
                  mock.patch.dict(os.environ, {"no_proxy": "127.0.0.1", "NO_PROXY": "127.0.0.1"}),
                  mock.patch.object(PE, "_ua", lambda: "test"),
                  mock.patch.object(PE, "_sleep_plain", lambda s: None)):
            p.start()
            self.addCleanup(p.stop)

    def trusting(self, *ders):
        return mock.patch.object(netproxy, "_system_authorities", lambda: list(ders))

    def test_an_authority_this_computer_trusts_is_accepted(self):
        with self.trusting(b"not a certificate", self.der):
            d = PE.http_json(self.url, {"a": "1"}, post=True, retries=1)
            self.assertEqual(d, {"ok": 1})
            self.assertEqual(self.srv.bodies, [b"a=1"])          # sent once, not twice
            self.assertTrue(netproxy._store["use"])
            self.assertEqual(PE.http_json(self.url, retries=1), {"ok": 1})

    def test_the_same_without_a_system_proxy(self):              # QGIS's "no proxy" path
        s = {"proxyEnabled": True, "noProxyUrls": [self.url]}
        with self.trusting(self.der), netproxy.urlopen(self.url, settings=s) as r:
            self.assertEqual(r.status, 200)

    def test_a_server_neither_list_knows_is_refused_at_once(self):
        with self.trusting(), mock.patch.object(netproxy, "_open", wraps=netproxy._open) as op:
            with self.assertRaises(PE.BuildError) as c:
                PE.http_json(self.url, retries=5)
        self.assertEqual(op.call_count, 2)                       # Python's list, this computer's
        self.assertIn("does not trust the server's certificate", str(c.exception))
        self.assertFalse(netproxy._store["use"])

    def test_the_host_name_is_still_checked(self):
        url = self.url.replace("127.0.0.1", "localhost")
        with self.trusting(self.der), mock.patch.dict(os.environ, {"no_proxy": "localhost",
                                                                   "NO_PROXY": "localhost"}):
            with self.assertRaises(Exception) as c:
                netproxy.urlopen(url)
        self.assertTrue(netproxy.is_cert_error(c.exception), c.exception)

    def test_other_errors_are_not_asked_again(self):
        def dead(req, timeout=None):
            raise netproxy.urllib.error.URLError(OSError("no route"))
        with mock.patch("urllib.request.urlopen", dead), \
                mock.patch.object(netproxy, "store_context") as sc:
            with self.assertRaises(netproxy.urllib.error.URLError):
                netproxy.urlopen(self.url)
        sc.assert_not_called()


if __name__ == "__main__":
    unittest.main()
