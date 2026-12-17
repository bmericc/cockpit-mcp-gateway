"""Web paneli: oturum, CSRF, sayfalar ve giriş formları."""
import html
import json
import re
import secrets
import time
from contextvars import ContextVar
from typing import Dict, Any
from urllib.parse import urlencode

import asyncssh
from fastapi import APIRouter
from fastapi import Request, Query
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

import access
import audit_log
import connections
import i18n
import outbound_proxy
import settings
import storage
from i18n import N, t

router = APIRouter()

# Sunucu tarafı oturum listesi (kimlik -> bitiş): çıkış çerezi de iptal eder, yeniden başlatma herkesi çıkarır
panel_sessions: Dict[str, float] = {}

# FastAPI Web Uç Noktaları
SERVER_NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
HOST_RE = re.compile(r"^[A-Za-z0-9.:_-]{1,253}$")

def audit_web(request: Request, action: str, status: str = "ok", **fields: Any) -> None:
    """Panelde yapılan bir işlemi kaydeder (kullanıcı oturumdan alınır; fields ile ezilebilir)."""
    fields.setdefault("user", (request.session.get("user") or {}).get("username"))
    audit_log.record("web", action, status, **access.request_actor(request), **fields)

# Geçerli panel oturumunun CSRF token'ı; formlar csrf_field() ile bunu taşır
_csrf_token: ContextVar[str] = ContextVar("csrf_token", default="")

def csrf_field() -> str:
    return f'<input type="hidden" name="csrf" value="{html.escape(_csrf_token.get())}">'

def current_user(request: Request) -> str | None:
    """Cockpit ile giriş yapmış, oturumu sunucuda geçerli ve hâlâ yetkili olan kullanıcının adı."""
    session = request.session
    username = (session.get('user') or {}).get('username')
    expires = panel_sessions.get(session.get('sid'), 0)
    if not username or expires < time.time() or not access.authenticator.is_allowed(username):
        return None
    _csrf_token.set(session.get('csrf', ''))
    return username

async def panel_user(request: Request) -> str | None:
    """Değişiklik yapan panel isteği: oturuma ek olarak formdaki CSRF token'ı da doğrulanır."""
    username = current_user(request)
    if not username:
        return None
    value = (await request.form()).get("csrf")
    expected = request.session.get("csrf", "")
    if not expected or not isinstance(value, str) or not secrets.compare_digest(value.encode(), expected.encode()):
        return None
    return username

def start_panel_session(request: Request, username: str) -> None:
    now = time.time()
    for sid in [sid for sid, expires in panel_sessions.items() if expires < now]:
        del panel_sessions[sid]
    request.session.clear()
    sid = secrets.token_urlsafe(32)
    panel_sessions[sid] = now + settings.SESSION_TTL
    request.session.update(user={"username": username}, sid=sid, csrf=secrets.token_urlsafe(32))

BOOTSTRAP_CDN = "https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist"
# Dosyalardan hesaplandı: CDN içeriği değişirse tarayıcı yüklemez
BOOTSTRAP_CSS_SRI = "sha384-QWTKZyjpPEjISv5WaRU9OFeRpok6YctnYmDr5pNlyT2bRjXh0JMhjY6hW+ALEwIH"
BOOTSTRAP_JS_SRI = "sha384-YvpcrYf0tY3lHB60NNkmXc5s9fDVZLESaAA55NDzOxhy9GkcIdslK1eN7N6jIeHz"

THEME_INIT_SCRIPT = """<script>
  (function () {
    var saved;
    try { saved = localStorage.getItem('cockpit-theme'); } catch (_) {}
    var theme = saved === 'dark' || saved === 'light' ? saved
      : (window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
    document.documentElement.setAttribute('data-bs-theme', theme);
  })();
</script>"""

THEME_TOGGLE_SCRIPT = """<script>
  (function () {
    var button = document.getElementById('theme-toggle');
    if (!button) return;
    function update() {
      var dark = document.documentElement.getAttribute('data-bs-theme') === 'dark';
      button.textContent = dark ? '☀ ' + button.dataset.lightLabel : '☾ ' + button.dataset.darkLabel;
      button.setAttribute('aria-pressed', String(dark));
    }
    button.addEventListener('click', function () {
      var next = document.documentElement.getAttribute('data-bs-theme') === 'dark' ? 'light' : 'dark';
      document.documentElement.setAttribute('data-bs-theme', next);
      try { localStorage.setItem('cockpit-theme', next); } catch (_) {}
      update();
    });
    update();
  })();
</script>"""

PAGE_STYLE = f"""
<link rel="stylesheet" href="{BOOTSTRAP_CDN}/css/bootstrap.min.css" integrity="{BOOTSTRAP_CSS_SRI}" crossorigin="anonymous">
<style>
  :root, [data-bs-theme="light"] {{
    --bs-primary: #087f46; --bs-primary-rgb: 8,127,70;
    --bs-link-color: #087f46; --bs-link-color-rgb: 8,127,70;
    --bs-link-hover-color: #055e34; --bs-link-hover-color-rgb: 5,94,52;
    --panel-page-bg: #f0f8f3; --panel-glow: #d9f5e2;
    --panel-surface: #fff; --panel-border: #d8e9dd; --panel-heading: #133d2a;
    --panel-muted: #53705e; --panel-table-head: #eaf5ed; --panel-table-hover: #f2faf4;
    --panel-nav-start: #06351f; --panel-nav-end: #0b6c3b;
    --panel-hero-start: #075c33; --panel-hero-end: #139457;
    --panel-button: #087f46; --panel-button-hover: #056b3b; --panel-button-text: #fff;
    --panel-shadow: #14553218; --panel-input-border: #c5dccb;
  }}
  [data-bs-theme="dark"] {{
    --bs-body-bg: #0b1510; --bs-body-color: #e2f1e6; --bs-tertiary-bg: #0b1510;
    --bs-secondary-color: #abc4b1; --bs-border-color: #294435;
    --bs-primary: #48d78b; --bs-primary-rgb: 72,215,139;
    --bs-link-color: #69e5a2; --bs-link-color-rgb: 105,229,162;
    --bs-link-hover-color: #a2f3c3; --bs-link-hover-color-rgb: 162,243,195;
    --panel-page-bg: #0b1510; --panel-glow: #123522;
    --panel-surface: #122219; --panel-border: #294435; --panel-heading: #e1f7e8;
    --panel-muted: #abc4b1; --panel-table-head: #1b3023; --panel-table-hover: #1b3426;
    --panel-nav-start: #020b06; --panel-nav-end: #082719;
    --panel-hero-start: #103d27; --panel-hero-end: #176740;
    --panel-button: #42cc80; --panel-button-hover: #64e79b; --panel-button-text: #082113;
    --panel-shadow: #00000055; --panel-input-border: #365440;
    color-scheme: dark;
  }}
  body {{ background: radial-gradient(circle at 85% 0%, var(--panel-glow) 0, transparent 32%), var(--panel-page-bg) !important; min-height: 100vh; }}
  .navbar {{ background: linear-gradient(105deg, var(--panel-nav-start), var(--panel-nav-end)) !important; box-shadow: 0 8px 24px var(--panel-shadow); }}
  .navbar-brand {{ font-weight: 750; letter-spacing: -.03em; }}
  .navbar .nav-link {{ border-radius: .7rem; padding: .45rem .8rem !important; margin: .1rem; color: #d5f5e0; }}
  .navbar .nav-link:hover, .navbar .nav-link.active {{ color: #fff; background: #ffffff24; }}
  .theme-toggle {{ color: #e9fff0; border: 1px solid #ffffff77; background: #ffffff12; white-space: nowrap; }}
  .theme-toggle:hover {{ color: #fff; background: #ffffff2a; border-color: #fff; }}
  .page-heading {{ display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 1rem; margin: 0 0 1.35rem; }}
  .page-heading h1 {{ font-size: 1.65rem; font-weight: 750; letter-spacing: -.035em; margin: 0; }}
  .page-heading p {{ color: var(--panel-muted); margin: .25rem 0 0; }}
  .card {{ background: var(--panel-surface); color: var(--bs-body-color); border: 1px solid var(--panel-border); border-radius: 1rem; box-shadow: 0 8px 25px var(--panel-shadow); overflow: hidden; }}
  .card-header {{ background: var(--panel-surface); color: var(--panel-heading); font-weight: 700; border-bottom: 1px solid var(--panel-border); padding: 1rem 1.25rem; }}
  .card-body {{ padding: 1.25rem; }}
  .hero-card {{ background: linear-gradient(125deg, var(--panel-hero-start), var(--panel-hero-end)); color: #fff; border: 0; }}
  .hero-card .note, .hero-card a {{ color: #dcffe8; }}
  .hero-card code {{ color: #fff; background: #ffffff24; padding: .15rem .35rem; border-radius: .3rem; }}
  .hero-card .btn {{ background: #e8ffef; border-color: #e8ffef; color: #075c33; }}
  .auth-shell {{ display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); max-width: 980px; min-height: 530px; margin: clamp(1.5rem, 6vh, 5rem) auto; border: 1px solid var(--panel-border); border-radius: 1.25rem; overflow: hidden; box-shadow: 0 22px 60px var(--panel-shadow); }}
  .auth-intro {{ display: flex; flex-direction: column; justify-content: space-between; gap: 2rem; padding: clamp(2rem, 4vw, 3.5rem); color: #fff; background: radial-gradient(circle at 10% 0%, #ffffff20, transparent 45%), linear-gradient(145deg, var(--panel-hero-start), var(--panel-hero-end)); }}
  .auth-mark {{ display: inline-grid; place-items: center; width: 3.25rem; height: 3.25rem; border: 1px solid #ffffff66; border-radius: .8rem; background: #ffffff1c; color: #fff; font: 700 1.3rem var(--bs-font-monospace); }}
  .auth-intro h1 {{ font-size: clamp(2rem, 3vw, 2.8rem); font-weight: 750; line-height: 1.13; letter-spacing: -.045em; margin: 0 0 1rem; }}
  .auth-intro p {{ color: #dcffe8; max-width: 27rem; margin: 0; }}
  .auth-intro .auth-caption {{ font-size: .8rem; letter-spacing: .12em; text-transform: uppercase; font-weight: 700; color: #d5ffe4; }}
  .auth-panel {{ display: flex; flex-direction: column; justify-content: center; padding: clamp(2rem, 4vw, 3.5rem); background: var(--panel-surface); }}
  .auth-panel h2 {{ font-size: 1.8rem; font-weight: 750; letter-spacing: -.035em; color: var(--panel-heading); }}
  .auth-panel .form-label {{ font-weight: 600; }}
  .auth-panel .form-control {{ padding: .7rem .85rem; }}
  .auth-panel .btn-primary {{ padding: .7rem 1rem; }}
  .auth-panel .auth-note {{ line-height: 1.5; overflow-wrap: anywhere; }}
  @media (max-width: 767.98px) {{ .auth-shell {{ grid-template-columns: 1fr; min-height: 0; margin-top: 1rem; }} .auth-intro {{ gap: 1rem; padding: 1.5rem; }} .auth-intro h1 {{ font-size: 1.6rem; margin-bottom: .5rem; }} .auth-panel {{ padding: 1.5rem; }} }}
  .stat-card {{ border-left: 4px solid #24b669; }}
  .stat-card.keys {{ border-left-color: #a7d757; }}
  .stat-card .stat-value {{ font-size: 1.8rem; font-weight: 750; line-height: 1; }}
  .table {{ --bs-table-bg: var(--panel-surface); --bs-table-color: var(--bs-body-color); --bs-table-border-color: var(--panel-border); margin-bottom: 0; }}
  .table th {{ background: var(--panel-table-head); color: var(--panel-muted); font-size: .75rem; text-transform: uppercase; letter-spacing: .04em; white-space: nowrap; }}
  .table td, .table th {{ border-color: var(--panel-border); padding: .7rem .75rem; }}
  .table tbody tr:hover td {{ background: var(--panel-table-hover); }}
  .btn {{ border-radius: .6rem; font-weight: 600; }}
  .btn-primary {{ background: var(--panel-button); border-color: var(--panel-button); color: var(--panel-button-text); }}
  .btn-primary:hover {{ background: var(--panel-button-hover); border-color: var(--panel-button-hover); color: var(--panel-button-text); }}
  .btn-outline-primary {{ color: var(--bs-link-color); border-color: var(--bs-link-color); }}
  .btn-outline-primary:hover, .btn-outline-primary.active {{ background: var(--panel-button); border-color: var(--panel-button); color: var(--panel-button-text); }}
  .form-control, .form-select, fieldset {{ border-color: var(--panel-input-border) !important; border-radius: .55rem; }}
  :is(a, button, input, select, textarea):focus-visible {{ outline: 3px solid #7be7a2 !important; outline-offset: 2px; }}
  form.add, div.add {{ display: grid; grid-template-columns: 220px 1fr; gap: 8px; align-items: center; max-width: 720px; }}
  form.add .form-check-input, form.add .btn {{ justify-self: start; margin: 0; }}
  @media (max-width: 575.98px) {{ form.add, div.add {{ grid-template-columns: 1fr; }} }}
  .note {{ color: var(--bs-secondary-color); font-size: .8125rem; }}
  .err {{ color: var(--bs-danger); }}
  .ok {{ color: var(--bs-success); }}
  .warn {{ color: #b57b00; }}
  [data-bs-theme="dark"] .ok {{ color: #55e99a; }}
  [data-bs-theme="dark"] .err {{ color: #ff7d87; }}
  [data-bs-theme="dark"] .warn {{ color: #f4c45b; }}
  td form {{ display: inline; }}
  textarea.key {{ font-family: var(--bs-font-monospace); font-size: 12px; }}
  table.logs td {{ vertical-align: top; }}
  table.logs pre {{ white-space: pre-wrap; word-break: break-word; margin: 4px 0; font-size: 12px; max-height: 320px; overflow: auto; }}
  code {{ word-break: break-word; }}
</style>
"""

# Üst menü: (anahtar, adres, etiket)
NAV_ITEMS = [
    ("servers", "/", N("Servers")),
    ("server-form", "/servers/new", N("Add / Update Server")),
    ("ssh-keys", "/ssh-keys", N("SSH Keys")),
    ("logs", "/logs", N("Audit Log")),
]

def navbar(user: str | None, active: str = "") -> str:
    """Üst menü; giriş yapılmamışsa yalnızca başlık gösterilir."""
    toggle = (f'<button type="button" id="theme-toggle" class="btn btn-sm theme-toggle me-2" '
              f'data-light-label="{html.escape(t("Light mode"))}" '
              f'data-dark-label="{html.escape(t("Dark mode"))}" '
              f'aria-pressed="false">☾ {t("Dark mode")}</button>')
    menu = ""
    if user:
        links = "".join(
            f'<li class="nav-item"><a class="nav-link{" active" if key == active else ""}" href="{href}">{t(label)}</a></li>'
            for key, href, label in NAV_ITEMS
        )
        menu = f"""
    <button class="navbar-toggler" type="button" data-bs-toggle="collapse" data-bs-target="#topnav"
            aria-controls="topnav" aria-expanded="false" aria-label="{t('Menu')}">
      <span class="navbar-toggler-icon"></span>
    </button>
    <div class="collapse navbar-collapse" id="topnav">
      <ul class="navbar-nav me-auto">{links}</ul>
      {toggle}
      <span class="navbar-text me-3">{html.escape(user)}</span>
      <form method="post" action="/logout" class="d-inline">{csrf_field()}<button class="btn btn-sm btn-outline-light">{t('Log out')}</button></form>
    </div>"""
    return f"""<nav class="navbar navbar-expand-lg navbar-dark mb-4">
  <div class="container">
    <a class="navbar-brand" href="/">Cockpit MCP Gateway</a>{menu if user else toggle}
  </div>
</nav>"""

def render_page(title: str, body: str, status_code: int = 200, user: str | None = None,
                active: str = "") -> HTMLResponse:
    """Tüm panel sayfaları için ortak HTML iskeleti (başlık, karakter seti, stil, üst menü)."""
    return HTMLResponse(f"""<!doctype html>
<html lang="{i18n.get_language()}">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{html.escape(title)} · Cockpit MCP Gateway</title>
  {THEME_INIT_SCRIPT}
  {PAGE_STYLE}
</head>
<body>
{navbar(user, active)}
<main class="container pb-5">
{body}
</main>
<script src="{BOOTSTRAP_CDN}/js/bootstrap.bundle.min.js" integrity="{BOOTSTRAP_JS_SRI}" crossorigin="anonymous"></script>
{THEME_TOGGLE_SCRIPT}
</body>
</html>""", status_code=status_code)

def forbidden() -> HTMLResponse:
    title = t("Access denied")
    return render_page(title, f"<h2 class='h4'>{title}</h2><p><a class='btn btn-primary' href='/login'>{t('Log in')}</a></p>", 403)

def invalid_login_request() -> HTMLResponse:
    title = t("Invalid login request")
    detail = t("The login request is invalid or has expired. Connect again from the MCP client.")
    return render_page(title, f"<h2 class='h4'>{title}</h2><p>{detail}</p>", 400)

def public_ip_html(ips: Dict[str, str | None], proxy_ips: Dict[str, str | None] | None = None) -> str:
    """proxy_ips: varsayılan proxy (OUTBOUND_PROXY) tanımlıysa onun üzerinden görünen adres."""
    proxy_html = ""
    if settings.OUTBOUND_PROXY:
        via = [ip for ip in ((proxy_ips or {}).get("ipv4"), (proxy_ips or {}).get("ipv6")) if ip]
        shown = " ".join(f"<code>{html.escape(ip)}</code>" for ip in via) or f"<span class='err'>{t('could not be determined')}</span>"
        label = t("Default proxy ({proxy}) egress IP address:", proxy=html.escape(outbound_proxy.redact(settings.OUTBOUND_PROXY)))
        proxy_html = (f"<p>{label} {shown}<br><span class='note'>"
                      f"{t('Servers that use the proxy see this address; allow this address on them.')}</span></p>")
    found = [ip for ip in (ips.get("ipv4"), ips.get("ipv6")) if ip]
    if not found:
        return proxy_html + "<p class='note'>" + t(
            "The gateway's public IP address could not be determined (outbound access may be blocked).") + "</p>"
    codes = " ".join(f"<code>{html.escape(ip)}</code>" for ip in found)
    v4 = ips.get("ipv4")
    example = ""
    if v4:
        ufw_rule = f"ufw allow from {v4} to any port 9090 proto tcp"
        firewalld_rule = (f"firewall-cmd --permanent --add-rich-rule='rule family=\"ipv4\" source address=\"{v4}\" "
                          f"port port=\"9090\" protocol=\"tcp\" accept' && firewall-cmd --reload")
        example = (f"<br>{t('Example (ufw):')} <code>{html.escape(ufw_rule)}</code>"
                   f"<br>{t('Example (firewalld):')} <code>{html.escape(firewalld_rule)}</code>")
    note = t("On remote servers, allow this address for Cockpit (9090/tcp) and 22/tcp for the SSH fallback. "
             "Servers on the same local network see the local IP address of the machine running the gateway instead.")
    return proxy_html + (
        f"<p>{t('Gateway public IP address:')} {codes} "
        f"<form method='post' action='/public-ip/refresh' style='display:inline'>{csrf_field()}<button class='btn btn-sm btn-outline-secondary'>{t('Refresh')}</button></form><br>"
        f"<span class='note'>{note}{example}</span></p>"
    )

def server_row(cfg: Dict[str, Any]) -> str:
    e = lambda v: html.escape(str(v)) if v not in (None, "") else "—"
    name = cfg["name"]
    cockpit = f"{e(cfg['cockpit_user'])} @ {e(connections.cockpit_url(cfg))}" if cfg.get("cockpit_user") else "—"
    if meta := cfg.get("cockpit_info"):
        version = meta.get("version") or ""
        display = version.split("+", 1)[0] if meta.get("component") == "Cockpit.Windows.Ws" else version
        cockpit += (f"<br><span class='note' title='{e(version)} · {e(meta.get('checked_at'))}'>"
                    f"{e(meta.get('component'))} {e(display)} · "
                    f"{e(meta.get('service'))} {e(meta.get('state'))}</span>")
    ssh = "—" if cfg.get("platform") == "windows" else f"{e(cfg.get('user') or t('automatic'))} @ {e(cfg['host'])}:{e(cfg.get('port', 22))}"
    check = cfg.get("last_check")
    if check:
        if not check.get("ok"):
            mark, css = "✗", "err"
        elif check.get("warning"):
            mark, css = "⚠", "warn"
        else:
            mark, css = "✓", "ok"
        status = (f"<span class='{css}' title='{e(check.get('message'))}'>{mark} {e(check.get('message'))}</span>"
                  f"<br><span class='note'>{e(check.get('at'))}</span>")
    else:
        status = f"<span class='note'>{t('Not tested')}</span>"
    quoted = html.escape(name)
    distro = cfg.get("distro") or {}
    distro_name = distro.get("name") or t("distribution not detected yet")
    forget_key = (f"<form method='post' action='/servers/{quoted}/forget-host-key'>{csrf_field()}"
                  f"<button class='btn btn-sm btn-outline-secondary'>{t('Forget host key')}</button></form> "
                  if cfg.get("ssh_host_key") else "")
    return (
        f"<tr><td><b>{e(name)}</b><br><span class='note'>{e(connections.proxy_label(cfg))}</span></td>"
        f"<td>{e(distro_name)}</td><td>{e(distro.get('version'))}</td><td>{cockpit}</td><td>{ssh}</td><td>{status}</td>"
        f"<td><form method='post' action='/servers/{quoted}/test'>{csrf_field()}<button class='btn btn-sm btn-outline-primary'>{t('Test')}</button></form> "
        f"{forget_key}<form method='post' action='/servers/{quoted}/delete' "
        f"onsubmit=\"return confirm('{t('Delete {name}?', name=quoted)}')\">{csrf_field()}<button class='btn btn-sm btn-outline-danger'>{t('Delete')}</button></form></td></tr>"
    )

ITEMS_PER_PAGE = 20


def page_controls(path: str, page: int, total: int) -> str:
    """Small, bounded navigation for the server and key tables."""
    pages = max(1, (total + ITEMS_PER_PAGE - 1) // ITEMS_PER_PAGE)
    if pages == 1:
        return ""
    page = min(max(page, 1), pages)
    links = []
    for number in range(max(1, page - 2), min(pages, page + 2) + 1):
        active = " active" if number == page else ""
        current = ' aria-current="page"' if number == page else ""
        links.append(f'<a class="btn btn-sm btn-outline-primary{active}"{current} href="{path}?page={number}">{number}</a>')
    return (f'<nav class="d-flex align-items-center gap-2 mt-3" aria-label="{t("Pages")}">'
            + (f'<a class="btn btn-sm btn-outline-secondary" href="{path}?page={page - 1}">{t("Previous")}</a>' if page > 1 else "")
            + "".join(links)
            + (f'<a class="btn btn-sm btn-outline-secondary" href="{path}?page={page + 1}">{t("Next")}</a>' if page < pages else "")
            + f'<span class="note ms-2">{t("Page {page} of {pages}", page=page, pages=pages)}</span></nav>')


@router.get("/", response_class=HTMLResponse)
async def index(request: Request, page: int = 1):
    return await dashboard_page(request, "servers", page)


@router.get("/servers/new", response_class=HTMLResponse)
async def server_form_page(request: Request):
    return await dashboard_page(request, "server-form")


@router.get("/ssh-keys", response_class=HTMLResponse)
async def ssh_keys_page(request: Request, page: int = 1):
    return await dashboard_page(request, "ssh-keys", page)


async def dashboard_page(request: Request, view: str, page: int = 1):
    username = current_user(request)
    if not username:
        return RedirectResponse(url="/login", status_code=303)
    error, info = take_flash(request)

    servers = storage.load_servers()
    server_items = list(servers.values())
    key_items = list(storage.load_shared_keys().values())
    item_count = len(server_items) if view == "servers" else len(key_items)
    page = min(max(page, 1), max(1, (item_count + ITEMS_PER_PAGE - 1) // ITEMS_PER_PAGE))
    rows = "".join(server_row(cfg) for cfg in server_items[(page - 1) * ITEMS_PER_PAGE:page * ITEMS_PER_PAGE]) or f"<tr><td colspan='7'>{t('No servers defined yet.')}</td></tr>"
    error_html = f"<div class='alert alert-danger'>{html.escape(error)}</div>" if error else ""
    info_html = f"<div class='alert alert-success'>{html.escape(info)}</div>" if info else ""
    key_rows = "".join(shared_key_row(k, server_items) for k in key_items[(page - 1) * ITEMS_PER_PAGE:page * ITEMS_PER_PAGE]) or \
        f"<tr><td colspan='5'>{t('No shared keys yet.')}</td></tr>"
    add_note = t(
        "Saving with an existing name updates that server. If the password field is left empty, the current password is kept. "
        "Before saving, the gateway connects to the server to verify the details; if no connection can be made, nothing is saved.")
    default_proxy = "" if not settings.OUTBOUND_PROXY else " = " + html.escape(outbound_proxy.redact(settings.OUTBOUND_PROXY))
    proxy_note = (
        t("Cockpit and SSH connections go through this proxy; the server sees the proxy's IP address. "
          "If left empty, the current setting is kept (a new server uses the default).")
        + " <code>default</code>: " + t("the default (OUTBOUND_PROXY in .env{value})", value=default_proxy)
        + ", <code>direct</code>: " + t("no proxy.") + " "
        + t("A username/password can be given in the address (socks5://user:password@host:1080) and is stored encrypted.")
    )
    keys_note = t(
        "The keys here are tried on all servers, for every user, in the SSH fallback. "
        "To use one, add the public part of the key to <code>~/.ssh/authorized_keys</code> on the servers. "
        "Private keys are stored encrypted in <code>data/ssh_keys.json</code> and are not shown in the panel.")

    overview = f"""
        <div class="page-heading"><div><h1>{t("Servers")}</h1><p>{t("Manage your gateway connections")}</p></div>
          <a class="btn btn-primary" href="/servers/new">{t("Add / Update Server")}</a></div>
        <div class="card hero-card mb-4"><div class="card-body">
          <h2 class="h5">{t("Welcome, {user}!", user=html.escape(username))}</h2>
          <p>{t("MCP Gateway is active. MCP endpoint:")} <code>{html.escape(settings.PUBLIC_URL)}/mcp</code><br>
          <span class="note">{t("For clients that only support the deprecated HTTP+SSE transport:")} <code>{html.escape(settings.PUBLIC_URL)}/sse</code></span></p>
          {public_ip_html(await connections.public_ips(), await connections.public_ips(proxy=settings.OUTBOUND_PROXY) if settings.OUTBOUND_PROXY else None) if view == "servers" else ""}
        </div></div>
        <div class="row g-3 mb-4"><div class="col-sm-6"><div class="card stat-card h-100"><div class="card-body">
          <div class="note">{t("Registered Servers")}</div><div class="stat-value">{len(server_items)}</div></div></div></div>
          <div class="col-sm-6"><div class="card stat-card keys h-100"><div class="card-body">
          <div class="note">{t("Shared SSH Keys")}</div><div class="stat-value">{len(key_items)}</div>
          <a href="/ssh-keys">{t("Manage keys")}</a></div></div></div></div>
    """
    server_list = f"""
        <div class="card mb-4"><div class="card-header">{t("Registered Servers")}</div><div class="card-body">
        <div class="table-responsive"><table class="table table-sm table-bordered table-hover align-middle bg-body mb-0">
          <tr><th>{t("Name")}</th><th>{t("Distribution")}</th><th>{t("Version")}</th><th>Cockpit</th><th>{t("SSH (fallback)")}</th><th>{t("Connection status")}</th><th></th></tr>
          {rows}
        </table></div>{page_controls("/", page, len(server_items))}
        </div></div>
    """
    server_form = f"""
        <div class="page-heading"><div><h1>{t("Add / Update Server")}</h1><p>{t("Configure a Cockpit or SSH connection")}</p></div></div>
        <div class="card mb-4"><div class="card-header">{t("Add / Update Server")}</div><div class="card-body">
        <p class="note">{add_note}</p>
        <form class="add" method="post" action="/servers">
          {csrf_field()}
          <label>{t("Operating system")}</label><select class="form-select form-select-sm" name="platform">
            <option value="linux">Linux</option><option value="windows">Windows</option>
          </select>
          <label>{t("Server name *")}</label><input class="form-control form-control-sm" name="name" required placeholder="prod-db">
          <label>{t("Host (IP / domain name) *")}</label><input class="form-control form-control-sm" name="host" required placeholder="192.168.0.98">
          <fieldset class="border rounded p-3" style="grid-column: 1 / -1">
            <legend class="float-none w-auto px-2 fs-6 mb-0">Cockpit</legend>
            <div class="add">
              <label>{t("Cockpit user")}</label><input class="form-control form-control-sm" name="cockpit_user" placeholder="bmericc">
              <label>{t("Cockpit password")}</label><input class="form-control form-control-sm" name="cockpit_password" type="password" autocomplete="new-password">
              <label>{t("Cockpit address")}</label><input class="form-control form-control-sm" name="cockpit_url" placeholder="{t("https://HOST:9090 (if empty)")}">
              <label>{t("Verify TLS certificate")}</label><input name="cockpit_verify_tls" type="checkbox" class="form-check-input">
            </div>
          </fieldset>
          <fieldset class="border rounded p-3" style="grid-column: 1 / -1">
            <legend class="float-none w-auto px-2 fs-6 mb-0">{t("SSH (fallback)")}</legend>
            <div class="add">
              <label>{t("SSH user")}</label><input class="form-control form-control-sm" name="user" placeholder="{t("SSH_LOGINS order if empty")}">
              <label>{t("SSH port")}</label><input class="form-control form-control-sm" name="port" type="number" value="22">
              <label>{t("SSH key path")}</label><input class="form-control form-control-sm" name="ssh_key_path" placeholder="{t("the user's .ssh folder if empty")}">
            </div>
          </fieldset>
          <fieldset class="border rounded p-3" style="grid-column: 1 / -1">
            <legend class="float-none w-auto px-2 fs-6 mb-0">{t("Connection proxy")}</legend>
            <div class="add">
              <label>Proxy</label><input class="form-control form-control-sm" name="proxy" autocomplete="off"
                placeholder="socks5://host:1080 · http://host:3128 · direct · default">
            </div>
            <p class="note mt-2 mb-0">{proxy_note}</p>
          </fieldset>
          <label>{t("Save without testing the connection")}</label><input name="skip_check" type="checkbox" class="form-check-input">
          <span></span><button type="submit" class="btn btn-primary">{t("Save")}</button>
        </form>
        </div></div>
    """
    keys_section = f"""
        <div class="page-heading"><div><h1>{t("Shared SSH Keys")}</h1><p>{t("Manage keys used by the SSH fallback")}</p></div></div>
        <div class="card mb-4" id="ssh-keys"><div class="card-header">{t("Shared SSH Keys")}</div><div class="card-body">
        <p class="note">{keys_note}</p>
        <p class="note">{t("Under Add to servers, click a server to add the public key to its authorized_keys file.")}</p>
        <div class="table-responsive"><table class="table table-sm table-bordered table-hover align-middle bg-body">
          <tr><th>{t("Name")}</th><th>{t("Type / fingerprint")}</th><th>{t("Public key (authorized_keys line)")}</th><th>{t("Add to servers")}</th><th></th></tr>
          {key_rows}
        </table></div>{page_controls("/ssh-keys", page, len(key_items))}
        <form class="add" method="post" action="/ssh-keys">
          {csrf_field()}
          <label>{t("Key name *")}</label><input class="form-control form-control-sm" name="name" required placeholder="{t("shared-key")}">
          <label>{t("Private key *")}</label><textarea class="key form-control form-control-sm" name="private_key" rows="6" required
            placeholder="-----BEGIN OPENSSH PRIVATE KEY-----"></textarea>
          <label>{t("Key passphrase")}</label><input class="form-control form-control-sm" name="passphrase" type="password" autocomplete="off" placeholder="{t("empty if none")}">
          <span></span><button type="submit" class="btn btn-primary">{t("Add key")}</button>
        </form>
        <form class="add" method="post" action="/ssh-keys/generate" style="margin-top:12px">
          {csrf_field()}
          <label>{t("Generate a new key")}</label><input class="form-control form-control-sm" name="name" required placeholder="{t("key name")}">
          <span></span><button type="submit" class="btn btn-outline-primary">{t("Generate Ed25519 key")}</button>
        </form>
        </div></div>
        {KEY_MODAL_SCRIPT}
    """
    content = {"servers": overview + server_list, "server-form": server_form, "ssh-keys": keys_section}[view]
    title = {"servers": t("Servers"), "server-form": t("Add / Update Server"), "ssh-keys": t("SSH Keys")}[view]
    return render_page(title, info_html + error_html + content, user=username, active=view)

FLASH_MAX_LENGTH = 600

def _flash(request: Request, kind: str, message: str, path: str) -> RedirectResponse:
    """Stores a one-time message in the session and redirects (Post/Redirect/Get).

    The message is shown once by the next page and never travels in the URL, so it does not end
    up in history or proxy logs and a crafted link cannot show a forged notice.
    """
    request.session["flash"] = {"kind": kind, "message": str(message)[:FLASH_MAX_LENGTH]}
    return RedirectResponse(url=path, status_code=303)

def _redirect_error(request: Request, message: str, path: str = "/") -> RedirectResponse:
    return _flash(request, "error", message, path)

def _redirect_info(request: Request, message: str, path: str = "/") -> RedirectResponse:
    return _flash(request, "info", message, path)

def take_flash(request: Request) -> tuple[str, str]:
    """(error, info) of the pending one-time message; it is removed from the session."""
    flash = request.session.pop("flash", None)
    if not isinstance(flash, dict):
        return "", ""
    message = str(flash.get("message") or "")
    return (message, "") if flash.get("kind") == "error" else ("", message)

@router.post("/servers")
async def save_server(request: Request):
    if not await panel_user(request):
        return forbidden()
    form = await request.form()
    field = lambda k: (form.get(k) or "").strip()

    name, host = field("name"), field("host")
    if not SERVER_NAME_RE.match(name):
        return _redirect_error(request, t("The server name may only contain letters, digits, dots, underscores and hyphens."), "/servers/new")
    if not HOST_RE.match(host):
        return _redirect_error(request, t("Invalid host."), "/servers/new")
    try:
        port = int(field("port") or 22)
        if not 1 <= port <= 65535:
            raise ValueError
    except ValueError:
        return _redirect_error(request, t("Invalid SSH port."), "/servers/new")
    cockpit_url_value = field("cockpit_url")
    if cockpit_url_value and not re.match(r"^https?://[^\s/]+(:\d+)?/?$", cockpit_url_value):
        return _redirect_error(request, t("The Cockpit address must look like https://host:9090."), "/servers/new")

    servers = storage.load_servers()
    existing = servers.get(name, {})
    cfg: Dict[str, Any] = {"name": name, "host": host, "port": port}
    if (existing.get("host"), existing.get("port", 22)) == (host, port) and existing.get("ssh_host_key"):
        cfg["ssh_host_key"] = existing["ssh_host_key"]
    if existing.get("ssh_keys_installed") and existing.get("host") == host:
        cfg["ssh_keys_installed"] = existing["ssh_keys_installed"]
    for key in ("user", "ssh_key_path", "cockpit_user"):
        if field(key):
            cfg[key] = field(key)
    if field("platform") == "windows":
        if not cfg.get("cockpit_user"):
            return _redirect_error(request, t("Windows requires a Cockpit login."), "/servers/new")
        cfg["platform"] = "windows"
        cfg["distro"] = {"id": "windows", "name": "Windows"}
    if cockpit_url_value:
        cfg["cockpit_url"] = cockpit_url_value.rstrip("/")
    if form.get("cockpit_verify_tls"):
        cfg["cockpit_verify_tls"] = True

    proxy_value = field("proxy")
    if proxy_value == "":
        if existing.get("proxy"):
            cfg["proxy"] = existing["proxy"]
    elif proxy_value == "direct":
        cfg["proxy"] = storage.encrypt_secret("direct")
    elif proxy_value != "default":
        try:
            outbound_proxy.parse_proxy(proxy_value)
        except ValueError as e:
            return _redirect_error(request, t("Invalid proxy: {error}", error=e), "/servers/new")
        cfg["proxy"] = storage.encrypt_secret(proxy_value)

    if cfg.get("cockpit_user"):
        password = form.get("cockpit_password") or ""
        if password:
            cfg["cockpit_password"] = storage.encrypt_secret(password)
        elif existing.get("cockpit_password"):
            cfg["cockpit_password"] = existing["cockpit_password"]
        else:
            return _redirect_error(request, t("A password is required for the Cockpit user."), "/servers/new")

    if form.get("skip_check"):
        # Bilgiler test edilmedi: eski (başka ayarlara ait olabilecek) durum gösterilmesin
        servers[name] = cfg
        storage.save_servers(servers)
        audit_web(request, "server_save", server=name, args=connections.public_server(cfg), result=t("Saved without a connection test."))
        return _redirect_info(request, t("'{name}' saved without a connection test.", name=name))

    check = await connections.check_server(cfg)
    audit_web(request, "server_save", "ok" if check["ok"] else "error", server=name, args=connections.public_server(cfg),
              via=check.get("via"), result=check["message"])
    if not check["ok"]:
        return _redirect_error(request, t("'{name}' was not saved, could not connect: {message}", name=name, message=check["message"]), "/servers/new")
    cfg["last_check"] = check
    if meta := await connections.probe_cockpit_info(cfg):
        cfg["cockpit_info"] = {k: v for k, v in meta.items() if k != "connection"}
    if distro := await connections.detect_server_distro(cfg):
        cfg["distro"] = distro
    # Kontrol sürerken dosya değişmiş olabilir; en güncel hâli üzerine yaz
    servers = storage.load_servers()
    servers[name] = cfg
    storage.save_servers(servers)
    if check.get("warning"):
        return _redirect_error(request, t("'{name}' saved.", name=name) + " " + check["message"])
    return _redirect_info(request, t("'{name}' saved.", name=name) + " " + check["message"])

@router.post("/public-ip/refresh")
async def refresh_public_ip(request: Request):
    if not await panel_user(request):
        return forbidden()
    ips = await connections.public_ips(force=True)
    if settings.OUTBOUND_PROXY:
        await connections.public_ips(force=True, proxy=settings.OUTBOUND_PROXY)
    found = ", ".join(ip for ip in ips.values() if ip)
    audit_web(request, "public_ip_refresh", "ok" if found else "error", result=found)
    if found:
        return _redirect_info(request, t("Public IP address: {ips}", ips=found))
    return _redirect_error(request, t("The public IP address could not be determined."))

@router.post("/servers/{name}/test")
async def test_server(name: str, request: Request):
    if not await panel_user(request):
        return forbidden()
    cfg = storage.load_servers().get(name)
    if cfg is None:
        return _redirect_error(request, t("'{name}' not found.", name=name))
    check = await connections.check_server(cfg)
    audit_web(request, "server_test", "ok" if check["ok"] else "error", server=name,
              via=check.get("via"), result=check["message"])
    distro = await connections.detect_server_distro(cfg) if check["ok"] else None
    if check["ok"] and (meta := await connections.probe_cockpit_info(cfg)):
        connections.remember_cockpit_info(name, cfg, meta)
    servers = storage.load_servers()
    if name in servers:
        servers[name]["last_check"] = check
        if check["ok"] and cfg.get("platform") == "windows":
            servers[name]["platform"] = "windows"
        if distro:
            servers[name]["distro"] = distro
        storage.save_servers(servers)
    if check["ok"] and not check.get("warning"):
        return _redirect_info(request, f"'{name}': {check['message']}")
    return _redirect_error(request, f"'{name}': {check['message']}")

@router.post("/servers/{name}/forget-host-key")
async def forget_host_key(name: str, request: Request):
    if not await panel_user(request):
        return forbidden()
    servers = storage.load_servers()
    if name not in servers:
        return _redirect_error(request, t("'{name}' not found.", name=name))
    servers[name].pop("ssh_host_key", None)
    storage.save_servers(servers)
    audit_web(request, "ssh_host_key_forget", server=name)
    return _redirect_info(request, t("Host key of '{name}' forgotten; the next SSH connection stores the new key.", name=name))

@router.post("/servers/{name}/delete")
async def delete_server(name: str, request: Request):
    if not await panel_user(request):
        return forbidden()
    servers = storage.load_servers()
    removed = servers.pop(name, None)
    storage.save_servers(servers)
    audit_web(request, "server_delete", "ok" if removed else "error", server=name,
              result=None if removed else t("Server not found."))
    return RedirectResponse(url="/", status_code=303)

def key_servers_html(entry: Dict[str, Any], servers: list[Dict[str, Any]]) -> str:
    """Button that opens the modal where the key is checked on and added to the servers."""
    name = html.escape(entry["name"])
    fingerprint = entry.get("fingerprint")
    linux = [cfg for cfg in servers if cfg.get("platform") != "windows"]
    if not linux:
        return f"<span class='note'>{t('No servers defined yet.')}</span>"
    known = [cfg for cfg in linux if fingerprint in cfg.get("ssh_keys_installed", [])]
    badge = f"<span class='note d-block mt-1'>{t('{count} of {total} servers have this key', count=len(known), total=len(linux))}</span>"
    rows = "".join(
        f"<tr data-server='{html.escape(cfg['name'])}' data-state='{'present' if cfg in known else 'unknown'}'>"
        f"<td><b>{html.escape(cfg['name'])}</b><br><span class='note'>{html.escape(cfg['host'])}</span></td>"
        f"<td class='state'></td>"
        f"<td class='text-end'><button type='button' class='btn btn-sm btn-primary add' hidden>{t('Add')}</button></td></tr>"
        for cfg in linux)
    modal_id = f"keymodal-{name}"
    return f"""
      <button type="button" class="btn btn-sm btn-primary" data-bs-toggle="modal" data-bs-target="#{modal_id}">{t("Add to servers")}</button>{badge}
      <div class="modal fade key-modal" id="{modal_id}" tabindex="-1" aria-labelledby="{modal_id}-title" aria-hidden="true"
           data-key="{name}" data-check-url="/ssh-keys/{name}/check/" data-install-url="/ssh-keys/{name}/install/"
           data-t-present="{html.escape(t('Has the key'))}" data-t-missing="{html.escape(t('Does not have the key'))}"
           data-t-checking="{html.escape(t('Checking…'))}" data-t-adding="{html.escape(t('Adding…'))}"
           data-t-added="{html.escape(t('Added'))}" data-t-unknown="{html.escape(t('Not checked'))}"
           data-t-failed="{html.escape(t('Request failed'))}">
        <div class="modal-dialog modal-lg modal-dialog-scrollable"><div class="modal-content">
          <div class="modal-header"><h2 class="modal-title h5" id="{modal_id}-title">{t("Add key '{name}' to servers", name=name)}</h2>
            <button type="button" class="btn-close" data-bs-dismiss="modal" aria-label="{t('Close')}"></button></div>
          <div class="modal-body">
            {csrf_field()}
            <p class="note">{t("The servers are checked when this window opens. Adding the key writes to ~/.ssh/authorized_keys of the user the gateway connects as.")}</p>
            <div class="table-responsive"><table class="table table-sm align-middle mb-0">
              <thead><tr><th>{t("Name")}</th><th>{t("Connection status")}</th><th></th></tr></thead>
              <tbody>{rows}</tbody>
            </table></div>
          </div>
          <div class="modal-footer">
            <button type="button" class="btn btn-outline-secondary recheck">{t("Check again")}</button>
            <button type="button" class="btn btn-primary add-all" disabled>{t("Add to all that lack it")}</button>
            <button type="button" class="btn btn-secondary" data-bs-dismiss="modal">{t("Close")}</button>
          </div>
        </div></div>
      </div>"""

KEY_MODAL_SCRIPT = """<script>
(function () {
  function post(url, token) {
    return fetch(url, {method: 'POST', credentials: 'same-origin', headers: {'Accept': 'application/json',
      'Content-Type': 'application/x-www-form-urlencoded'}, body: 'csrf=' + encodeURIComponent(token)})
      .then(function (r) { return r.json(); });
  }
  document.querySelectorAll('.key-modal').forEach(function (modal) {
    var token = modal.querySelector('input[name=csrf]').value;
    var label = function (k) { return modal.dataset['t' + k.charAt(0).toUpperCase() + k.slice(1)]; };
    function setState(row, state, message) {
      row.dataset.state = state;
      var cell = row.querySelector('.state'), add = row.querySelector('.add');
      var texts = {present: '✓ ' + label('present'), added: '✓ ' + label('added'), missing: '✗ ' + label('missing'),
                   checking: '… ' + label('checking'), adding: '… ' + label('adding'), unknown: label('unknown'),
                   error: '⚠ ' + (message || label('failed'))};
      cell.textContent = texts[state] || state;
      cell.className = 'state ' + ({present: 'ok', added: 'ok', missing: 'warn', error: 'err'}[state] || 'note');
      add.hidden = !(state === 'missing' || state === 'error');
      add.disabled = false;
      modal.querySelector('.add-all').disabled = !modal.querySelector('tr[data-state=missing]');
    }
    function call(row, base, busy) {
      setState(row, busy);
      return post(base + encodeURIComponent(row.dataset.server), token).then(function (r) {
        if (r.ok === false) { setState(row, 'error', r.message); } else { setState(row, r.state); }
      }).catch(function () { setState(row, 'error'); });
    }
    function checkAll() {
      var rows = Array.from(modal.querySelectorAll('tr[data-server]')), next = 0;
      function worker() {
        if (next >= rows.length) { return Promise.resolve(); }
        return call(rows[next++], modal.dataset.checkUrl, 'checking').then(worker);
      }
      return Promise.all([worker(), worker(), worker(), worker()]);
    }
    modal.addEventListener('shown.bs.modal', checkAll);
    modal.querySelector('.recheck').addEventListener('click', checkAll);
    modal.querySelectorAll('.add').forEach(function (button) {
      button.addEventListener('click', function () {
        button.disabled = true;
        call(button.closest('tr'), modal.dataset.installUrl, 'adding');
      });
    });
    modal.querySelector('.add-all').addEventListener('click', function () {
      var rows = Array.from(modal.querySelectorAll('tr[data-state=missing]'));
      this.disabled = true;
      rows.reduce(function (chain, row) { return chain.then(function () { return call(row, modal.dataset.installUrl, 'adding'); }); }, Promise.resolve());
    });
    modal.querySelectorAll('tr[data-server]').forEach(function (row) { setState(row, row.dataset.state); });
  });
})();
</script>"""

def shared_key_row(entry: Dict[str, Any], servers: list[Dict[str, Any]] | None = None) -> str:
    name = html.escape(entry["name"])
    return (
        f"<tr><td><b>{name}</b><br><span class='note'>{html.escape(entry.get('created', ''))}</span></td>"
        f"<td>{html.escape(entry.get('type', ''))}<br><span class='note'>{html.escape(entry.get('fingerprint', ''))}</span></td>"
        f"<td><textarea class='key form-control' rows='3' readonly onclick='this.select()'>{html.escape(entry.get('public', ''))}</textarea></td>"
        f"<td>{key_servers_html(entry, servers or [])}</td>"
        f"<td><form method='post' action='/ssh-keys/{name}/delete' "
        f"onsubmit=\"return confirm('{t('Delete key {name}?', name=name)}')\">{csrf_field()}<button class='btn btn-sm btn-outline-danger'>{t('Delete')}</button></form></td></tr>"
    )

def _key_name(form) -> str | None:
    name = (form.get("name") or "").strip()
    return name if SERVER_NAME_RE.match(name) else None

@router.post("/ssh-keys")
async def add_shared_key(request: Request):
    if not await panel_user(request):
        return forbidden()
    form = await request.form()
    name = _key_name(form)
    if not name:
        return _redirect_error(request, t("The key name may only contain letters, digits, dots, underscores and hyphens."), "/ssh-keys")
    keys = storage.load_shared_keys()
    if name in keys:
        # Eski açık anahtar sunuculara dağıtılmış olabilir; yanlışlıkla üzerine yazılmasın
        return _redirect_error(request, t("A key named '{name}' already exists. Delete it first to replace it.", name=name), "/ssh-keys")
    try:
        entry = storage.import_shared_key(name, form.get("private_key") or "", form.get("passphrase") or "")
    except ValueError as e:
        audit_web(request, "ssh_key_add", "error", args={"name": name}, result=str(e))
        return _redirect_error(request, t("Key not added: {error}", error=e), "/ssh-keys")
    keys[name] = entry
    storage.save_shared_keys(keys)
    audit_web(request, "ssh_key_add", args={"name": name, "fingerprint": entry["fingerprint"]})
    return _redirect_info(request, t("Key '{name}' added ({fingerprint}).", name=name, fingerprint=entry["fingerprint"]), "/ssh-keys")

@router.post("/ssh-keys/generate")
async def generate_shared_key(request: Request):
    if not await panel_user(request):
        return forbidden()
    form = await request.form()
    name = _key_name(form)
    if not name:
        return _redirect_error(request, t("The key name may only contain letters, digits, dots, underscores and hyphens."), "/ssh-keys")
    keys = storage.load_shared_keys()
    if name in keys:
        return _redirect_error(request, t("A key named '{name}' already exists.", name=name), "/ssh-keys")
    key = asyncssh.generate_private_key("ssh-ed25519", comment=f"cockpit-mcp-gateway:{name}")
    keys[name] = storage.shared_key_entry(name, key)
    storage.save_shared_keys(keys)
    audit_web(request, "ssh_key_generate", args={"name": name, "fingerprint": keys[name]["fingerprint"]})
    return _redirect_info(request, t("Key '{name}' generated. Add the public key to the authorized_keys file on the servers.", name=name), "/ssh-keys")

def _wants_json(request: Request) -> bool:
    return "application/json" in request.headers.get("accept", "")

def _remember_key_state(server: str, fingerprint: str, present: bool) -> None:
    """Keeps the panel's record in line with what was seen on the server."""
    servers = storage.load_servers()
    if server not in servers:
        return
    installed = servers[server].get("ssh_keys_installed", [])
    if present and fingerprint not in installed:
        installed.append(fingerprint)
    elif not present and fingerprint in installed:
        installed.remove(fingerprint)
    else:
        return
    servers[server]["ssh_keys_installed"] = installed
    storage.save_servers(servers)

def _key_and_server(name: str, server: str) -> tuple[Dict[str, Any] | None, Dict[str, Any] | None]:
    entry = storage.load_shared_keys().get(name)
    cfg = storage.load_servers().get(server)
    if cfg is not None and cfg.get("platform") == "windows":
        cfg = None
    return entry, cfg

@router.post("/ssh-keys/{name}/check/{server}")
async def check_shared_key(name: str, server: str, request: Request):
    """Read-only: does the server's authorized_keys already contain this key? (JSON)"""
    if not await panel_user(request):
        return JSONResponse({"ok": False, "message": t("Access denied")}, status_code=403)
    entry, cfg = _key_and_server(name, server)
    if entry is None or cfg is None:
        return JSONResponse({"ok": False, "message": t("'{name}' not found.", name=server)}, status_code=404)
    result = await connections.check_authorized_key(cfg, entry.get("public", ""))
    if not result["ok"]:
        return JSONResponse({"ok": False, "message": result["message"]})
    _remember_key_state(server, entry["fingerprint"], result["present"])
    return JSONResponse({"ok": True, "state": "present" if result["present"] else "missing"})

@router.post("/ssh-keys/{name}/install/{server}")
async def install_shared_key(name: str, server: str, request: Request):
    if not await panel_user(request):
        return JSONResponse({"ok": False, "message": t("Access denied")}, status_code=403) if _wants_json(request) else forbidden()
    entry, cfg = _key_and_server(name, server)
    if entry is None or cfg is None:
        message = t("Key '{name}' not found.", name=name) if entry is None else t("'{name}' not found.", name=server)
        if _wants_json(request):
            return JSONResponse({"ok": False, "message": message}, status_code=404)
        return _redirect_error(request, message, "/ssh-keys")
    result = await connections.install_authorized_key(cfg, entry.get("public", ""))
    audit_web(request, "ssh_key_install", "ok" if result["ok"] else "error", server=server,
              args={"name": name, "fingerprint": entry.get("fingerprint")}, via=result.get("via"),
              result=result.get("message") or ("added" if result.get("added") else "already present"))
    if not result["ok"]:
        if _wants_json(request):
            return JSONResponse({"ok": False, "message": result["message"]})
        return _redirect_error(request, t("Key '{name}' was not added to '{server}': {message}", name=name, server=server,
                                          message=result["message"]), "/ssh-keys")
    _remember_key_state(server, entry["fingerprint"], True)
    if _wants_json(request):
        return JSONResponse({"ok": True, "state": "added" if result["added"] else "present"})
    return _redirect_info(request, t("Key '{name}' added to '{server}' (user {user}).", name=name, server=server,
                                     user=result.get("user") or "?"), "/ssh-keys")

@router.post("/ssh-keys/{name}/delete")
async def delete_shared_key(name: str, request: Request):
    if not await panel_user(request):
        return forbidden()
    keys = storage.load_shared_keys()
    removed = keys.pop(name, None)
    storage.save_shared_keys(keys)
    audit_web(request, "ssh_key_delete", "ok" if removed else "error",
              args={"name": name, "fingerprint": (removed or {}).get("fingerprint")})
    return _redirect_info(request, t("Key '{name}' deleted.", name=name), "/ssh-keys")

# --- İşlem kayıtları ---
LOGS_PER_PAGE = 25
LOG_STATUS = {"ok": ("✓", "ok"), "error": (N("✗ error"), "err"), "preview": (N("awaiting confirmation"), "warn")}

def log_row(entry: Dict[str, Any]) -> str:
    e = lambda v: html.escape(str(v)) if v not in (None, "") else "—"
    mark, css = LOG_STATUS.get(entry.get("status"), (entry.get("status"), "note"))
    details = []
    if entry.get("args"):
        details.append(f"<b>{t('Parameters')}</b><pre>" + html.escape(json.dumps(entry["args"], ensure_ascii=False, indent=2)) + "</pre>")
    if entry.get("commands"):
        lines = "\n".join(
            f"[{c.get('via')} · {c.get('user')}{' · root' if c.get('as_root') else ''} · {t('exit')} {c.get('exit_status')}] {c.get('command')}"
            for c in entry["commands"]
        )
        details.append(f"<b>{t('Commands run')}</b><pre>" + html.escape(lines) + "</pre>")
    if entry.get("result"):
        details.append(f"<b>{t('Result')}</b><pre>" + html.escape(str(entry["result"])) + "</pre>")
    if entry.get("commands"):
        summary = t("{count} command(s)", count=len(entry["commands"]))
    else:
        summary = e(entry["via"]) if entry.get("via") else t("Details")
    if entry.get("duration_ms") is not None:
        summary += f" · {entry['duration_ms']} ms"
    detail_html = f"<details><summary>{summary}</summary>{''.join(details)}</details>" if details else "—"
    return (
        f"<tr><td>{e(entry.get('at'))}</td>"
        f"<td>{e(entry.get('user'))}<br><span class='note'>{e(entry.get('ip'))}</span></td>"
        f"<td>{e(entry.get('source'))}</td><td><b>{e(entry.get('action'))}</b></td>"
        f"<td>{e(entry.get('server'))}</td><td><span class='{css}'>{e(mark and t(mark))}</span></td><td>{detail_html}</td></tr>"
    )

@router.get("/logs", response_class=HTMLResponse)
async def logs_page(request: Request, q: str = "", source: str = "", status: str = "", user: str = "",
                    server: str = "", page: int = 1):
    username = current_user(request)
    if not username:
        return forbidden()
    page = max(page, 1)
    entries, has_more = audit_log.read(LOGS_PER_PAGE, (page - 1) * LOGS_PER_PAGE, q=q, source=source,
                                       status=status, user=user.strip(), server=server.strip())
    rows = "".join(log_row(entry) for entry in entries) or f"<tr><td colspan='7'>{t('No entries.')}</td></tr>"
    filters = {"q": q, "source": source, "status": status, "user": user, "server": server}

    def options(selected: str, choices: Dict[str, str]) -> str:
        return "".join(f"<option value='{v}'{' selected' if v == selected else ''}>{html.escape(label)}</option>"
                       for v, label in choices.items())

    def page_link(number: int, label: str) -> str:
        query = urlencode({**{k: v for k, v in filters.items() if v}, "page": number})
        return f"<a class='btn btn-sm btn-outline-secondary' href='/logs?{query}'>{label}</a>"

    nav = " ".join(filter(None, [
        page_link(page - 1, t("← Newer")) if page > 1 else "",
        f"<span class='mx-2'>{t('Page {page}', page=page)}</span>",
        page_link(page + 1, t("Older →")) if has_more else "",
    ]))
    logs_note = t(
        "MCP tool calls, panel actions and logins. The newest entry is on top. "
        "Entries are kept in <code>{file}</code>; passwords and keys are not recorded.",
        file=html.escape(audit_log.LOG_FILE))
    return render_page(t("Audit log"), f"""
        <div class="page-heading"><div><h1>{t("Audit log")}</h1><p>{logs_note}<br>{t("New entries use the {timezone} time zone.", timezone=html.escape(settings.TIMEZONE_NAME))}</p></div></div>
        <div class="card"><div class="card-body">
        <form class="row g-2 align-items-center mb-3" method="get" action="/logs">
          <div class="col-md"><input class="form-control form-control-sm" name="q" value="{html.escape(q)}" placeholder="{t("Search (command, tool, output…)")}"></div>
          <div class="col-6 col-md-2"><input class="form-control form-control-sm" name="user" value="{html.escape(user)}" placeholder="{t("User")}"></div>
          <div class="col-6 col-md-2"><input class="form-control form-control-sm" name="server" value="{html.escape(server)}" placeholder="{t("Server")}"></div>
          <div class="col-6 col-md-auto"><select class="form-select form-select-sm" name="source">{options(source, {"": t("All sources"), "mcp": "MCP", "web": "Panel"})}</select></div>
          <div class="col-6 col-md-auto"><select class="form-select form-select-sm" name="status">{options(status, {"": t("All statuses"), "ok": t("Success"), "error": t("Error"), "preview": t("Awaiting confirmation")})}</select></div>
          <div class="col-auto"><button type="submit" class="btn btn-sm btn-primary">{t("Filter")}</button>
            <a class="btn btn-sm btn-link" href="/logs">{t("Clear")}</a></div>
        </form>
        <div class="table-responsive"><table class="logs table table-sm table-bordered table-hover align-middle bg-body">
          <tr><th>{t("Time")}</th><th>{t("User")}</th><th>{t("Source")}</th><th>{t("Action")}</th><th>{t("Server")}</th><th>{t("Status")}</th><th>{t("Details")}</th></tr>
          {rows}
        </table></div>
        <nav aria-label="{t("Pages")}" class="d-flex align-items-center gap-2 mt-3">{nav}</nav>
        </div></div>
    """, user=username, active="logs")

def login_page(action: str, title: str, error: str = "", note: str = "", hidden: Dict[str, str] | None = None,
               status_code: int = 200, ask_token: bool = False) -> HTMLResponse:
    hidden_inputs = "".join(
        f"<input type='hidden' name='{html.escape(k)}' value='{html.escape(v)}'>" for k, v in (hidden or {}).items()
    )
    token_field = (
        f'<div class="mb-3"><label class="form-label" for="gateway-token">{t("Gateway password")}</label>'
        '<input id="gateway-token" class="form-control" name="token" type="password" autocomplete="off" required></div>'
    ) if ask_token else ""
    heading = t("Sign in") if action == "/login" else title
    return render_page(title, f"""
        <section class="auth-shell" aria-label="{html.escape(title)}">
          <div class="auth-intro">
            <div><span class="auth-mark" aria-hidden="true">&gt;_</span></div>
            <div><p class="auth-caption mb-3">Cockpit MCP Gateway</p>
              <h1>{t("Your servers, one gateway.")}</h1>
              <p>{t("Manage your servers and SSH keys from one secure place.")}</p></div>
            <p class="auth-caption mb-0">{t("Secure gateway access")}</p>
          </div>
          <div class="auth-panel">
            <h2 class="mb-2">{html.escape(heading)}</h2>
            <p class="note auth-note mb-4">{note}{t("Log in with your Cockpit username and password ({url}).", url=html.escape(settings.COCKPIT_AUTH_URL))}</p>
            {f"<div class='alert alert-danger py-2' role='alert'>{html.escape(error)}</div>" if error else ""}
            <form method="post" action="{html.escape(action)}">
              {hidden_inputs}
              <div class="mb-3"><label class="form-label" for="username">{t("Username")}</label>
                <input id="username" class="form-control" name="username" autocomplete="username" required autofocus></div>
              <div class="mb-3"><label class="form-label" for="password">{t("Cockpit password")}</label>
                <input id="password" class="form-control" name="password" type="password" autocomplete="current-password" required></div>
              {token_field}
              <button type="submit" class="btn btn-primary w-100">{t("Log in")}</button>
            </form>
          </div>
        </section>
    """, status_code)

def form_text(form, key: str) -> str:
    """Formdaki metin alanı; dosya olarak gönderilen ya da eksik alan boş sayılır."""
    value = form.get(key)
    return value if isinstance(value, str) else ""

def _token_fields(url_token: str | None) -> tuple[bool, Dict[str, str]]:
    """URL'de geçerli token varsa formda sorma, gizli alanla taşı."""
    if access.login_token_ok(url_token):
        return False, ({"token": url_token} if url_token else {})
    return True, {}

@router.get("/login", response_class=HTMLResponse)
async def login_form(request: Request, token: str | None = None):
    ask_token, hidden = _token_fields(token)
    return login_page("/login", t("Cockpit MCP Gateway - Login"), hidden=hidden, ask_token=ask_token)

@router.post("/login")
async def login_submit(request: Request):
    form = await request.form()
    username = form_text(form, "username").strip()
    error, status = await access.verify_login(request, username, form_text(form, "password"), access.login_token_ok(form.get("token")))
    if error:
        audit_web(request, "login", "error", user=username, result=error)
        return login_page("/login", t("Cockpit MCP Gateway - Login"), error=error, status_code=status, ask_token=bool(settings.MCP_API_KEY))
    start_panel_session(request, username)
    audit_web(request, "login")
    return RedirectResponse(url='/', status_code=303)

# --- MCP istemcileri için OAuth girişi (/authorize buraya yönlendirir) ---
@router.get("/oauth/login", response_class=HTMLResponse)
async def oauth_login_form(request_id: str = Query(alias="request")):
    client_name = access.oauth_provider.pending_client_name(request_id)
    if client_name is None:
        return invalid_login_request()
    return login_page(
        "/oauth/login", t("Grant Access to MCP Client"),
        note=t("<b>{client}</b> wants to access the tools on this gateway.", client=html.escape(client_name)) + " ",
        hidden={"request": request_id},
        ask_token=not access.login_token_ok(access.token_from_url(access.oauth_provider.pending_resource(request_id))),
    )

@router.post("/oauth/login")
async def oauth_login_submit(request: Request):
    form = await request.form()
    request_id = form_text(form, "request")
    client_name = access.oauth_provider.pending_client_name(request_id)
    if client_name is None:
        return invalid_login_request()
    username = form_text(form, "username").strip()
    # Token: istemcinin bağlandığı URL'den (?token=) ya da formdan
    url_token = access.token_from_url(access.oauth_provider.pending_resource(request_id))
    token_ok = access.login_token_ok(url_token) or access.login_token_ok(form.get("token"))
    error, status = await access.verify_login(request, username, form_text(form, "password"), token_ok)
    if error:
        audit_web(request, "oauth_login", "error", user=username, args={"client": client_name}, result=error)
        return login_page(
            "/oauth/login", t("Grant Access to MCP Client"), error=error,
            note=t("<b>{client}</b> wants to access the tools on this gateway.", client=html.escape(client_name)) + " ",
            hidden={"request": request_id}, status_code=status, ask_token=not access.login_token_ok(url_token),
        )
    redirect = access.oauth_provider.complete_authorization(request_id, username)
    audit_web(request, "oauth_login", user=username, args={"client": client_name})
    return RedirectResponse(url=redirect, status_code=302)

@router.post("/logout")
async def logout(request: Request):
    if current_user(request):
        if not await panel_user(request):
            return forbidden()
        audit_web(request, "logout")
    panel_sessions.pop(request.session.get("sid"), None)
    request.session.clear()
    return RedirectResponse(url='/', status_code=303)
