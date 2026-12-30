"""netproxy - the proxy set in QGIS (Settings > Options > Network) for the suite's downloads
that go through Python's urllib instead of QGIS's own network client (1.16.2).

urllib on its own follows the computer's proxy (the Windows / macOS settings, http_proxy and
https_proxy) and checks certificates, but it knows nothing of a proxy set only in QGIS. On such
a network those downloads failed while QGIS's own ones worked. urlopen() here sends the request
through QGIS's proxy when one is set for that address, and is plain urllib.request.urlopen
otherwise: outside QGIS, with the proxy off, with "Default proxy" (= the system's), for a SOCKS
or FTP proxy urllib cannot use, and for an address on QGIS's exclude list. Certificates are
checked either way; nothing here turns that off.

Core 1.33.1: urllib checks a server against the list of certificate authorities Python came with.
The Python inside a Mac QGIS app can have none, and no Python knows the authority an employer adds
to its computers when its network inspects traffic; every download then fails with "unable to get
local issuer certificate" while the browser and QGIS work. When Python's own list refuses a server,
urlopen() asks once more with the list this computer trusts (store_context). A server that list
does not vouch for either is still refused.

QGIS keeps the setting under proxy/ (proxyEnabled, proxyType, proxyHost, proxyPort, proxyUser,
proxyPassword, authcfg, proxyExcludedUrls, noProxyUrls), read here with QgsSettings, which works
from any thread. Pure standard library apart from that lazy import.
"""
import os
import ssl
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request

HTTP_TYPES = ("HttpProxy", "HttpCachingProxy")      # the QNetworkProxy types urllib can use
NO_PROXY = ""                                        # proxy_for(): connect directly


def _truthy(v):
    if isinstance(v, str):
        return v.strip().lower() in ("true", "1", "yes")
    return bool(v)


def _url_list(v):
    """A QGIS URL list: a list (QGIS 3.x options dialog) or one '|'-joined string (older)."""
    if v is None:
        return []
    items = v if isinstance(v, (list, tuple)) else str(v).split("|")
    return [str(i).strip() for i in items if str(i).strip()]


def qgis_settings():
    """QGIS's proxy settings as a plain dict; {} outside QGIS."""
    try:
        from qgis.core import QgsSettings
        s = QgsSettings()
        keys = ("proxyEnabled", "proxyType", "proxyHost", "proxyPort", "proxyUser",
                "proxyPassword", "authcfg", "proxyExcludedUrls", "noProxyUrls")
        return {k: s.value("proxy/" + k) for k in keys}
    except Exception:                                    # noqa: BLE001 - no QGIS, no settings
        return {}


def _auth_login(authcfg):
    """(user, password) from a QGIS authentication configuration, or ("", "")."""
    try:
        from qgis.core import QgsApplication, QgsAuthMethodConfig
        cfg = QgsAuthMethodConfig()
        QgsApplication.authManager().loadAuthenticationConfig(authcfg, cfg, True)
        return cfg.config("username") or "", cfg.config("password") or ""
    except Exception:                                    # noqa: BLE001
        return "", ""


def proxy_for(url, settings=None):
    """The proxy URL ("http://[user:password@]host:port") QGIS would use for `url`, NO_PROXY
    ("") when QGIS connects to it directly, or None when urllib's own choice stands."""
    s = qgis_settings() if settings is None else settings
    if not s or not _truthy(s.get("proxyEnabled")):
        return None
    url = str(url or "")
    # QGIS's order: the no-proxy list goes direct, the exclude list takes the system's proxy
    if any(url.startswith(u) for u in _url_list(s.get("noProxyUrls"))):
        return NO_PROXY
    if any(url.startswith(u) for u in _url_list(s.get("proxyExcludedUrls"))):
        return None
    host = str(s.get("proxyHost") or "").strip()
    if str(s.get("proxyType") or "") not in HTTP_TYPES or not host:
        return None
    if "://" in host:
        host = host.split("://", 1)[1]
    host = host.rstrip("/")
    try:
        port = int(s.get("proxyPort") or 0)
    except (TypeError, ValueError):
        port = 0
    user, pw = str(s.get("proxyUser") or ""), str(s.get("proxyPassword") or "")
    if not user and s.get("authcfg"):
        user, pw = _auth_login(str(s.get("authcfg")))
    login = ""
    if user:
        login = urllib.parse.quote(user, safe="") + (
            ":" + urllib.parse.quote(pw, safe="") if pw else "") + "@"
    return "http://{}{}{}".format(login, host, ":{}".format(port) if port else "")


def _url_of(req):
    return req.full_url if isinstance(req, urllib.request.Request) else str(req)


CERT_HELP = ("this computer does not trust the server's certificate. On a work network that "
             "inspects traffic, IT has to add its certificate to this computer")
MAC_CA_FILE = "/etc/ssl/cert.pem"                    # the public authorities macOS ships as a file
_store_lock = threading.Lock()
_store = {"ctx": None, "use": False}                 # use: Python's own list has failed here


def is_cert_error(e):
    """True when `e` (or the reason inside a URLError) is a refused server certificate."""
    return isinstance(getattr(e, "reason", None), ssl.SSLCertVerificationError) or isinstance(
        e, ssl.SSLCertVerificationError)


def _system_authorities():
    """The certificate authorities this computer trusts, as DER bytes, read through Qt (the
    keychains on a Mac, with their trust settings); [] outside QGIS."""
    try:
        from qgis.PyQt.QtNetwork import QSslConfiguration
        return [bytes(c.toDer()) for c in QSslConfiguration.systemCaCertificates()]
    except Exception:                                    # noqa: BLE001 - no QGIS / no SSL in Qt
        return []


def store_context():
    """An ssl context that checks certificates against Python's own list plus this computer's:
    Qt's reading of it, else the file macOS ships, else certifi's when installed. Made once."""
    with _store_lock:
        if _store["ctx"] is None:
            ctx = ssl.create_default_context()
            n = 0
            for der in _system_authorities():
                try:
                    ctx.load_verify_locations(cadata=der)
                    n += 1
                except (ssl.SSLError, ValueError):       # one OpenSSL cannot read: leave it out
                    pass
            if not n and sys.platform == "darwin" and os.path.isfile(MAC_CA_FILE):
                try:
                    ctx.load_verify_locations(cafile=MAC_CA_FILE)
                    n = 1
                except (ssl.SSLError, OSError):
                    pass
            if not n:
                try:
                    import certifi
                    ctx.load_verify_locations(cafile=certifi.where())
                except Exception:                        # noqa: BLE001 - certifi is optional
                    pass
            _store["ctx"] = ctx
        return _store["ctx"]


def _open(req, timeout, proxy, ctx=None):
    if proxy is None:
        if ctx is None:
            return urllib.request.urlopen(req, timeout=timeout)
        return urllib.request.urlopen(req, timeout=timeout, context=ctx)
    table = {} if proxy == NO_PROXY else {"http": proxy, "https": proxy}
    handlers = [urllib.request.ProxyHandler(table)]
    if ctx is not None:
        handlers.append(urllib.request.HTTPSHandler(context=ctx))
    return urllib.request.build_opener(*handlers).open(req, timeout=timeout)


def urlopen(req, timeout=60, settings=None):
    """urllib.request.urlopen(req, timeout=timeout) through QGIS's proxy, with this computer's
    certificate authorities when Python's own do not know the server's (see above)."""
    proxy = proxy_for(_url_of(req), settings)
    if not _store["use"]:
        try:
            return _open(req, timeout, proxy)
        except urllib.error.URLError as e:
            if not is_cert_error(e):
                raise
        # refused before anything was sent, so asking again repeats nothing
    r = _open(req, timeout, proxy, store_context())
    _store["use"] = True                                 # go straight to it from now on
    return r


def env_for(url, env, settings=None):
    """`env` (a dict, changed in place and returned) with HTTP(S)_PROXY set to QGIS's proxy for
    `url`, for a program started from the plugin that downloads on its own (micromamba)."""
    proxy = proxy_for(url, settings)
    if proxy:
        for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
            env[k] = proxy
    return env


def gdal_options(url, settings=None):
    """GDAL config options for a /vsicurl/ read of `url` through QGIS's proxy ({} for none);
    set them with gdal.SetThreadLocalConfigOption around the read."""
    proxy = proxy_for(url, settings)
    if not proxy:
        return {}
    rest = proxy.split("://", 1)[1]
    login, _, hostport = rest.rpartition("@")
    opts = {"GDAL_HTTP_PROXY": hostport}
    if login:
        opts["GDAL_HTTP_PROXYUSERPWD"] = urllib.parse.unquote(login)
    return opts
