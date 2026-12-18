import asyncio
import json
import os
import logging
import re
import secrets
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from contextlib import asynccontextmanager, contextmanager
from importlib.metadata import version as pkg_version

from camoufox.async_api import AsyncCamoufox
from camoufox.fingerprints import generate_fingerprint
from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Query, WebSocket
from fastapi.responses import FileResponse
from pydantic import BaseModel, field_validator
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

# Seletores do ML isolados aqui (e em READ_PRODUCT_JS): se o layout mudar, é só ajustar estes pontos.
SEL_SOCIAL_PRODUCT = "a.poly-component__link--action-link"  # "Ir para produto" na vitrine do afiliado (/social/...)
SEL_LOGGED_IN = "a.nav-header-user-myml, .nav-header-user-myml, [data-js='user-menu']"
COUPONS_URL = "https://www.mercadolivre.com.br/cupons/active"
WALLET_LIST_KEYS = ("activeCouponsData", "filteredCouponsData")  # "Meus cupons" primeiro: /cupons/filter traz as duas listas
COUPONS_TTL_S = 300
WALLET_MAX_PAGES = 30  # 30 cupons por página: até 900; a conta passou de 300 (336) em 18/12
WALLET_PAGE_GAP_MS = 1500  # entre páginas da carteira: ritmo de quem rola a lista
WALLET_READ_BUDGET_S = 120  # páginas extras da carteira param aqui (get_coupon roda dentro do REQUEST_TIMEOUT_S)
# Cada código é digitado na conta UMA vez (por qualquer captura): repetir o input-code rendeu 403 na conta inteira.
LEDGER_FILE = Path(os.getenv("COUPON_LEDGER_FILE", "profile/coupon-ledger.json"))
LEDGER_ANSWERED_TTL_S = 24 * 3600
LEDGER_UNREACHED_TTL_S = 3600  # tentativa sem resposta (timeout, 403): conta como tentativa por 1 h
# 3 cupons chegando juntos eram 3 códigos digitados em segundos: entre dois, a pausa de quem digita à mão.
# Cabe dentro do REQUEST_TIMEOUT_S (a espera + digitar + reler a carteira).
INSERT_MIN_GAP_S = float(os.getenv("INSERT_MIN_GAP_S", "45"))
INSERT_PAUSE_STEPS_S = (1800, 3600, 7200, 21600)  # 403 seguidos alongam a pausa: insistir no bloqueio o aprofunda
STORE_TTL_S = 600  # cache da leitura da loja por URL
# Listas de ofertas (/ofertas e lista.mercadolivre.com.br) para a automação do promo-feed: uma página por vez, com
# folga mínima entre duas, seja quem for que chame. O cache cobre "abas" + "testar filtros" logo em seguida na tela.
DEALS_MIN_GAP_S = float(os.getenv("DEALS_MIN_GAP_S", "40"))
DEALS_TTL_S = 300
DEALS_PICTURE_URL = "https://http2.mlstatic.com/D_NQ_NP_2X_{}-F.webp"
_h = os.getenv("HEADLESS", "0").lower()
HEADLESS = "virtual" if _h == "virtual" else _h in ("1", "true", "yes")  # virtual = Xvfb (só Linux/Docker); headless: não dá p/ resolver captcha
# display = navegador visível numa tela virtual fixa (DISPLAY, ex. :99) espelhada por VNC: captcha resolvido remotamente (/captcha/*)
SOLVE_REMOTE = _h == "display"
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "").rstrip("/")
# Prefixo no id/token da sessão p/ o nginx rotear /vnc e /captcha/session ao servidor dono (vários servidores atrás de um LB)
INSTANCE_ID = os.getenv("INSTANCE_ID", "")
_PFX = f"{INSTANCE_ID}." if INSTANCE_ID else ""
CAPTCHA_SESSION_TTL_S = float(os.getenv("CAPTCHA_SESSION_TTL_S", "900"))
NOVNC_ROOT = Path(os.getenv("NOVNC_ROOT", "/usr/share/novnc"))
VNC_ADDR = ("127.0.0.1", 5900)  # x11vnc só em localhost; quem expõe é a ponte /vnc/{token}/websockify
ADD_COUPON_URL = "https://www.mercadolivre.com.br/cupons"
SEL_ADD_COUPON_LINK = "text=Inserir código >> visible=true"
SEL_ADD_COUPON_INPUT = "input[placeholder*='código do cupom' i]"
SEL_CAPTCHA = "iframe[src*='recaptcha'], .g-recaptcha, #captcha, [class*='captcha']"
CAPTCHA_WAIT_S = 120
HOME_URL = "https://www.mercadolivre.com.br/"
LOGIN_MARKERS = ("login", "registration", "/gz/account-verification")  # páginas que pedem login (não são captcha)
BLOCK_PATHS = ("/gz/account-verification", "/captcha/wall", "/verify/traffic", "/verify/captcha")
ALLOWED_HOSTS = ("mercadolivre.com.br", "mercadolivre.com", "meli.la")  # evita SSRF: o navegador do servidor só abre o ML
API_TOKEN = os.getenv("API_TOKEN", "")
SLOTS = int(os.getenv("SLOTS", "1"))
MIN_GAP_S = float(os.getenv("MIN_GAP_S", "10"))  # intervalo mínimo entre aberturas de produto (reduz recaptcha)
REQUEST_TIMEOUT_S = float(os.getenv("REQUEST_TIMEOUT_S", "150"))
ELIGIBLE_TTL_S = 1800
INELIGIBLE_TTL_S = 60  # "não elegível" muda mais (estoque/regra do cupom): cache curto, só p/ não repetir dentro do lote
MAX_BATCH = int(os.getenv("MAX_BATCH", "100"))  # itens por /check/batch; acima disso 413
MAX_QUEUE = int(os.getenv("MAX_QUEUE", "200"))  # itens em andamento+esperando; cheio = 503 com Retry-After (em vez de pendurar até estourar)
TRACKING_PARAMS = ("matt_", "utm_", "reco_")  # prefixos
TRACKING_NAMES = {"source", "ref", "tracking_id", "sid", "gclid", "fbclid", "forceinapp", "search_layout", "position",
                  "polycard_client", "type", "is_advertising", "ad_domain", "ad_position", "ad_click_id", "click1"}
SESSION_CACHE_TTL_S = float(os.getenv("SESSION_CACHE_TTL_S", "30"))  # /session: resposta reaproveitada p/ não abrir uma janela por chamada
SESSION_TIMEOUT_S = float(os.getenv("SESSION_TIMEOUT_S", "25"))
WATCHDOG_INTERVAL_S = float(os.getenv("WATCHDOG_INTERVAL_S", "60"))
WATCHDOG_TIMEOUT_S = float(os.getenv("WATCHDOG_TIMEOUT_S", "20"))
RECYCLE_WAIT_S = 300  # quanto a reciclagem espera a fila esvaziar antes de tentar no próximo ciclo do watchdog
RECYCLE_MEM_MB = int(os.getenv("RECYCLE_MEM_MB", "2500"))  # Firefox incha (1 processo de conteúdo p/ todas as abas) e o GC queima CPU: acima disso o navegador é recriado (a fila espera a troca)
HARD_MEM_MB = int(os.getenv("HARD_MEM_MB", "5500"))  # perto do mem_limit (6g): reinicia o processo já, antes do OOM-kill do Docker
MAX_PAGES = int(os.getenv("MAX_PAGES", "15"))  # abas abertas acima disso = vazamento (cada uma é um processo do Firefox)
FINGERPRINT_FILE = Path("profile/fingerprint.json")
# Cópia do MEMORY_PREFS de apps/verify-bot/src/scrape/browser.ts (repo promo-feed). Ficam gravadas no perfil: tirar uma daqui
# não volta o valor antigo, é preciso apagar a linha em profile/prefs.js.
FIREFOX_PREFS = {
    "dom.ipc.keepProcessesAlive.web": 0, "dom.ipc.keepProcessesAlive.webIsolated": 0,  # sem processo quente após fechar aba
    "dom.ipc.processPrelaunch.enabled": False,
    "dom.ipc.processCount": 1, "dom.ipc.processCount.webIsolated": 1,  # default 8; lemos uma página por vez
    "browser.cache.memory.capacity": 32768,
    "browser.sessionhistory.max_total_viewers": 0, "browser.sessionhistory.max_entries": 3,  # bfcache: nunca voltamos página
    "image.mem.surface_cache.max_size_kb": 32768,
    "browser.cache.disk.capacity": 51200,
    "places.history.enabled": False,
    "browser.sessionstore.resume_from_crash": False, "browser.sessionstore.interval": 1_800_000,
    "network.predictor.enabled": False, "network.prefetch-next": False,
    "toolkit.telemetry.enabled": False, "datareporting.healthreport.uploadEnabled": False,
}
# Preço do meta, preço visível, área de preço e ids do produto numa só ida ao navegador (antes: ~8 + o HTML inteiro p/ Python)
READ_PRODUCT_JS = """() => {
    const html = document.documentElement.outerHTML;
    const q = s => document.querySelector(s);
    return {
        meta: q('meta[itemprop="price"]')?.content ?? null,
        fraction: q('.ui-pdp-price__second-line .andes-money-amount__fraction')?.innerText ?? null,
        cents: q('.ui-pdp-price__second-line .andes-money-amount__cents')?.innerText ?? null,
        area: q('.ui-pdp-price')?.innerText ?? '',
        ids: [...html.matchAll(/"item_id":"(MLB\\d+)"/g)].map(m => m[1]),
        loyalty: (html.match(/"loyalty_level":(\\d+)/) || [])[1] ?? null,
    };
}"""

browser_ctx = None
main_page = None  # janela única mostrada ao operador no noVNC (cada new_page() abriria outra janela por cima)
read_pages: asyncio.Queue = asyncio.Queue()  # abas de leitura livres (None = ainda não criada); limita SLOTS leituras em paralelo
for _ in range(SLOTS):  # ponytail: navegador único; escalar com mais perfis só se precisar
    read_pages.put_nowait(None)
browser_cm = None  # context manager do AsyncCamoufox em uso (start_browser/stop_browser)
browser_ready = asyncio.Event()  # limpo enquanto o navegador é recriado: watchdog, /health e a API esperam
gap_lock, last_start = asyncio.Lock(), 0.0
eligible_cache: dict[tuple, float] = {}  # (item_id, code) -> ts; "elegível"
ineligible_cache: dict[tuple, float] = {}  # (item_id, code) -> ts; "não elegível" (TTL curto)
pending = 0  # itens admitidos (esperando ou em leitura); limitado por MAX_QUEUE
stats: Counter = Counter()  # contadores p/ /metrics
captcha_free = asyncio.Event()
captcha_free.set()
coupons_cache = (0.0, {})  # (timestamp, {code: cupom})
session_cache = (0.0, None)  # (timestamp, logged_in)
session_lock = asyncio.Lock()  # uma checagem por vez: chamadas simultâneas esperam e reaproveitam o resultado
captcha_state = {"needed": False, "reason": None, "blocked_url": None, "since": None, "session": None}  # reason: "captcha"|"login"; 1 sessão por vez
store_cache: dict[str, tuple[float, dict]] = {}  # varrido por sweep_caches() a cada ciclo do watchdog
store_locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)  # 1 consulta por URL, mesmo em lote
deals_cache: dict[str, tuple[float, dict]] = {}  # url -> (ts, página de ofertas lida)
deals_pages = asyncio.Semaphore(1)  # listas de ofertas fora dos SLOTS: nunca tomam a vez da conferência de preço
last_deals_start = 0.0


def parse_price(text: str) -> float:
    """'R$ 1.299,90' -> 1299.9 ; '199' -> 199.0"""
    digits = re.sub(r"[^\d,]", "", text.replace(".", ""))
    return float(digits.replace(",", "."))


def parse_product_read(raw: dict) -> tuple[float | None, float | None, str, str | None, str]:
    """Resultado de READ_PRODUCT_JS -> (preço do meta ou visível, preço visível, texto da área, item_id, loyalty)."""
    shown = parse_price(f"{raw['fraction']},{raw['cents'] or '00'}") if raw.get("fraction") else None
    price = float(raw["meta"]) if raw.get("meta") else shown
    ids = Counter(raw.get("ids") or [])  # a oferta vencedora é a mais citada
    return price, shown, raw.get("area") or "", ids.most_common(1)[0][0] if ids else None, raw.get("loyalty") or "0"


def stored_fingerprint(path: Path, camoufox_version: str, make) -> dict:
    """Impressão digital fixa entre reinícios (senão o ML via um computador novo a cada um). O arquivo guarda a versão do
    Camoufox: formato de outra versão derruba o launch, então é regerado se ela mudar."""
    try:
        saved = json.loads(path.read_text())
        if saved.get("camoufox") == camoufox_version:
            return saved["fingerprint"]
    except (OSError, ValueError, KeyError, AttributeError):
        pass
    fp = make()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"camoufox": camoufox_version, "fingerprint": fp}))
    return fp


async def bounded(coro, timeout: float):
    """Como wait_for, mas NÃO espera o cancelamento: com o Firefox travado, o `finally: page.close()` da tarefa
    nunca volta e o wait_for pendurava junto (preso no session_lock/read_pages)."""
    task = asyncio.ensure_future(coro)
    done, _ = await asyncio.wait({task}, timeout=timeout)
    if not done:
        task.cancel()
        raise asyncio.TimeoutError
    return task.result()


async def probe_browser():
    s = captcha_state["session"]
    if s and s["status"] == "pending" and not s["page"].is_closed():
        await s["page"].evaluate("1")  # new_page() abriria uma janela por cima da tela do operador
        return
    page = await browser_ctx.new_page()
    await page.close()


def container_mem_mb() -> float:
    """Memória do container como o `docker stats` (cgroup v2 menos cache de arquivos); 0 se não der para ler."""
    try:
        cur = int(Path("/sys/fs/cgroup/memory.current").read_text())
        stat = dict(l.split() for l in Path("/sys/fs/cgroup/memory.stat").read_text().splitlines())
        return (cur - int(stat.get("inactive_file", 0))) / 2**20
    except Exception:
        return 0.0


def firefox_rss_mb() -> tuple[float, float]:
    """(processo principal, maior processo de conteúdo) do Firefox em MB, lidos de /proc; só para diagnóstico."""
    main = content = 0.0
    for d in Path("/proc").glob("[0-9]*"):
        try:
            cmd = (d / "cmdline").read_bytes().decode(errors="ignore")
            if "camoufox-bin" not in cmd:
                continue
            rss = int((d / "statm").read_text().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 2**20
        except Exception:
            continue
        if "-contentproc" not in cmd:
            main = rss
        elif cmd.rstrip("\0").endswith("tab"):
            content = max(content, rss)
    return main, content


async def watchdog():
    """Navegador pendurado não dispara o evento `close`: se abrir/fechar uma aba falhar 2x seguidas, reinicia o processo."""
    fails = 0
    while True:
        await asyncio.sleep(WATCHDOG_INTERVAL_S)
        if not browser_ready.is_set():  # navegador sendo recriado
            continue
        sweep_caches(time.time())
        urls = [p.url[:80] for p in browser_ctx.pages]
        if len(urls) > 4:  # normal: 1 janela do operador + até ~3 leituras/cupons em andamento
            logging.getLogger("uvicorn.error").warning("watchdog: %d abas abertas: %s", len(urls), urls)
        if len(urls) > MAX_PAGES:
            logging.getLogger("uvicorn.error").error("watchdog: abas demais (vazamento): reiniciando")
            os._exit(1)
        mem = container_mem_mb()
        log = logging.getLogger("uvicorn.error")
        log.info("watchdog: container=%.0f MB firefox(principal/conteúdo)=%.0f/%.0f MB pending=%d", mem, *firefox_rss_mb(), pending)
        if mem > HARD_MEM_MB:
            log.error("watchdog: %.0f MB (perto do limite do container): reiniciando o processo", mem)
            os._exit(1)
        if mem > RECYCLE_MEM_MB and not session_busy():  # login/captcha em andamento: o operador está na janela
            await recycle()
            continue
        try:
            await bounded(probe_browser(), WATCHDOG_TIMEOUT_S)
            fails = 0
        except Exception:
            fails += 1
            logging.getLogger("uvicorn.error").error("watchdog: navegador não responde (%d/2)", fails)
            if fails >= 2:
                os._exit(1)  # Docker (restart: unless-stopped) sobe tudo de novo


def fresh(ts: float, now: float, ttl: float) -> bool:
    return now - ts < ttl


def norm_url(url: str) -> str:
    """Chave de cache: tira fragmento e parâmetros de rastreio (matt_*, utm_*, source...), que não mudam o produto.
    Variação/oferta (wid, variation...) fica. Outro host (ex. meli.la) só perde o fragmento."""
    u = urlparse(url.strip())
    q = [(k, v) for k, v in parse_qsl(u.query, keep_blank_values=True)
         if not k.lower().startswith(TRACKING_PARAMS) and k.lower() not in TRACKING_NAMES]
    return urlunparse(u._replace(query=urlencode(q), fragment=""))


def sweep_caches(now: float):
    """Remove entradas vencidas e locks ociosos (sem isso as URLs distintas se acumulam para sempre)."""
    for cache, ttl in ((store_cache, STORE_TTL_S), (eligible_cache, ELIGIBLE_TTL_S), (ineligible_cache, INELIGIBLE_TTL_S),
                       (deals_cache, DEALS_TTL_S)):
        for k in [k for k, v in cache.items() if not fresh(v[0] if isinstance(v, tuple) else v, now, ttl)]:
            cache.pop(k, None)
    for k in [k for k, lock in store_locks.items() if not lock.locked()]:
        store_locks.pop(k, None)  # sem await entre o lookup e o acquire: lock livre não tem espera


def compare(final: float, informed: float) -> str:
    """Ignora os centavos: compara só a parte inteira (73,92 == 73,00)."""
    final, informed = int(final), int(informed)
    if final == informed:
        return "igual"
    return "menor" if final < informed else "maior"


def host_allowed(url: str) -> bool:
    u = urlparse(url.strip())
    host = (u.hostname or "").lower()
    return u.scheme in ("http", "https") and any(host == d or host.endswith("." + d) for d in ALLOWED_HOSTS)


def is_social_page(url: str) -> bool:
    """meli.la de afiliado cai na vitrine do perfil (/social/<perfil>), não na página do produto."""
    return urlparse(url).path.startswith("/social/")


def is_login_url(url: str) -> bool:
    return any(m in url for m in LOGIN_MARKERS)


def flag_blocked(reason: str, url: str):
    """O dashboard vê isso em /captcha/status: reason=captcha (resolver a verificação) ou login (entrar na conta)."""
    if not captcha_state["needed"]:
        logging.getLogger("uvicorn.error").warning("bloqueio: reason=%s url=%s", reason, url)
    captcha_state.update(needed=True, reason=reason, blocked_url=url, since=captcha_state["since"] or time.time())


def clear_blocked():
    captcha_state.update(needed=False, reason=None, since=None)


def html_logged_in(html: str) -> bool:
    """A home logada traz o menu do usuário; a deslogada traz o link "Entre"."""
    return "nav-header-user-myml" in html


def has_login_cookies(cookies: list[dict]) -> bool:
    """Cookies que só existem com a conta logada (a deslogada tem `ftid` e `orguseridp`, mas não estes)."""
    names = {c["name"] for c in cookies}
    return {"ssid", "orguserid"} <= names


def login_step(seen_out: bool, menu: bool) -> tuple[bool, bool]:
    """(já_viu_deslogado, terminou). Só termina com o menu presente DEPOIS de ter visto a tela deslogada:
    em `force` a pessoa já começa logada, e o menu de antes do logout não pode contar como login novo."""
    return seen_out or not menu, menu and seen_out


def coupon_in_page(area_text: str, price: float, shown: float | None) -> bool:
    """A vitrine já traz um cupom aplicado: o rótulo "com Cupom" na área de preço, ou o preço do meta menor que
    o exibido. ponytail: se a página tiver outro cupom que não o pedido, não empilha nem troca; revisar se ocorrer."""
    return "com cupom" in area_text.lower() or (shown is not None and price < shown - 0.5)


BENEFITS_KEY = '"benefits":{"original_price"'


def page_coupons(html: str) -> list[dict]:
    """Cupons que a página do produto já aplicou no preço (benefits.coupons, status "applied"): o "com Cupom" da
    vitrine. Cupom da loja não tem código; o ML aplica sozinho."""
    start = html.find(BENEFITS_KEY)
    if start == -1:
        return []
    try:
        benefits, _ = json.JSONDecoder().raw_decode(html, start + len('"benefits":'))
    except ValueError:
        return []
    found = []
    for c in benefits.get("coupons") or []:
        if not isinstance(c, dict) or c.get("status") != "applied":
            continue
        before = _amount((c.get("base_price") or {}).get("value"))
        after = _amount((c.get("partial_price") or {}).get("value"))
        amount = _amount(((c.get("discount") or {}).get("applied_amount") or {}).get("value"))
        if before is None or after is None:
            continue
        found.append({"campaign_id": c.get("id"), "label": c.get("label") or "Cupom", "source": c.get("source"),
                      "price_before": before, "price_after": after,
                      "amount": amount if amount is not None else round(before - after, 2)})
    return found


def final_verdict(price: float, informed: float, coupon_final: float | None, in_page: bool = False) -> tuple[float, bool]:
    """Vitrine vence o cupom: se o informado já bate com a vitrine (ou a página já mostra o cupom), o ML já exibe
    o preço com cupom (aplicar de novo daria desconto em dobro). Retorna (preço final, bateu_com_a_vitrine)."""
    matched = in_page or int(price) == int(informed)
    return (price if matched or coupon_final is None else coupon_final), matched


def coupon_failure(msg: str) -> str:
    """Status a partir da mensagem do site ao inserir o código. Só é 'inválido' quando ele rejeita o código;
    qualquer resposta desconhecida é inconclusiva."""
    m = msg.lower()
    if "confira se o cupom" in m:
        return "coupon_invalid"
    if "esgotou" in m:
        return "coupon_sold_out"
    if "não está mais disponível" in m:
        return "coupon_expired"
    return "coupon_unverified"


def safe_static_path(root: Path, rel: str) -> Path | None:
    """Arquivo dentro de root (bloqueia ../ e links para fora); None se não existe."""
    p = (root / rel).resolve()
    return p if p.is_relative_to(root.resolve()) and p.is_file() else None


def session_valid(session: dict | None, token: str, now: float) -> bool:
    """O token da URL do noVNC só vale para a sessão pendente e não expirada."""
    return bool(session and session["status"] == "pending" and now < session["expires_at"]
                and secrets.compare_digest(session["token"], token))


class Item(BaseModel):
    url: str
    price: float
    coupon: str | None = None
    # Conferência do código (o promo-feed, /cupons): o selo "com Cupom" da vitrine é de OUTRO cupom qualquer e não
    # prova este código; aqui o código sempre passa pela carteira (e é digitado se faltar).
    coupon_verify: bool = False

    @field_validator("url")
    @classmethod
    def url_must_be_ml(cls, v):
        if not host_allowed(v):
            raise ValueError("url deve ser do Mercado Livre")
        return v.strip()


def require_token(authorization: str = Header(None), x_api_token: str = Header(None)):
    if not API_TOKEN:
        return  # sem token configurado: aberto (dev local)
    given = x_api_token or (authorization or "").removeprefix("Bearer ").strip()
    if not secrets.compare_digest(given.encode(), API_TOKEN.encode()):
        raise HTTPException(401, "token inválido")


async def start_browser():
    """Abre o Firefox (headed + perfil persistente: permite login manual (2FA) e resolver captcha na janela)."""
    global browser_cm, browser_ctx, main_page
    browser_cm = AsyncCamoufox(headless=HEADLESS, persistent_context=True, user_data_dir="profile", locale="pt-BR",
                               os="macos", firefox_user_prefs=FIREFOX_PREFS,
                               fingerprint=stored_fingerprint(FINGERPRINT_FILE, pkg_version("camoufox"),
                                                              lambda: generate_fingerprint(os="macos")))
    ctx = await browser_cm.__aenter__()
    browser_ctx = ctx
    main_page = ctx.pages[0] if ctx.pages else await ctx.new_page()
    closing = browser_cm.closing = {"on": False}

    def on_browser_close(*_):
        # navegador fechou/morreu (janela fechada no noVNC, falta de memória, crash): sem ele toda chamada dá 500.
        # Encerra o processo para o Docker (restart: unless-stopped) subir tudo de novo.
        if not closing["on"]:
            logging.getLogger("uvicorn.error").error("navegador fechou: encerrando o processo para reiniciar")
            os._exit(1)

    ctx.on("close", on_browser_close)
    browser_ready.set()


async def stop_browser():
    browser_cm.closing["on"] = True  # desligamento normal não é falha
    await browser_cm.__aexit__(None, None, None)


def session_busy() -> bool:
    s = captcha_state["session"]
    return captcha_state["needed"] or bool(s and s["status"] == "pending")


async def recycle():
    """Recria o Firefox quando a memória incha, sem recusar ninguém: segura todas as vagas de leitura e a de cupom
    (as requisições seguintes esperam na fila, em ordem) e só troca o navegador com tudo ocioso."""
    log = logging.getLogger("uvicorn.error")
    held = []
    try:
        for _ in range(SLOTS):
            held.append(await asyncio.wait_for(read_pages.get(), RECYCLE_WAIT_S))
        await asyncio.wait_for(coupon_pages.acquire(), RECYCLE_WAIT_S)
    except asyncio.TimeoutError:  # fila não esvaziou a tempo: devolve e tenta no próximo ciclo
        for page in held:
            read_pages.put_nowait(page)
        return
    log.warning("reciclando o navegador (%.0f MB, pending=%d)", container_mem_mb(), pending)
    browser_ready.clear()
    try:
        await bounded(stop_browser(), 60)
        await bounded(start_browser(), 120)
    except BaseException:
        log.exception("falha ao reciclar o navegador: reiniciando o processo")
        os._exit(1)
    for _ in held:  # abas antigas morreram com o navegador; a próxima leitura cria outra
        read_pages.put_nowait(None)
    coupon_pages.release()
    log.warning("navegador reciclado: %.0f MB", container_mem_mb())


@asynccontextmanager
async def lifespan(_):
    if not API_TOKEN:
        logging.getLogger("uvicorn.error").warning("API_TOKEN não definido: API sem autenticação")
    await start_browser()
    wd = asyncio.create_task(watchdog())
    try:
        yield
    finally:
        wd.cancel()
        await stop_browser()


app = FastAPI(lifespan=lifespan)  # /docs e /vnc/* sem token da API (o /vnc usa o token da sessão)
async def wait_browser():
    await browser_ready.wait()  # navegador sendo recriado: a requisição espera, não falha


api = APIRouter(dependencies=[Depends(require_token), Depends(wait_browser)])


coupon_pages = asyncio.Semaphore(1)  # abas de cupom fora dos SLOTS: sem limite, vários /check abriam dezenas ao mesmo tempo


async def light_page():
    """Página para leitura em segundo plano: bloqueia imagens, fontes e mídia (a home do ML é pesada e a VM tem pouca CPU)."""
    page = await browser_ctx.new_page()
    try:
        await page.route("**/*", lambda route: route.abort() if route.request.resource_type in ("image", "media", "font")
                         else route.continue_())
    except BaseException:
        await page.close()  # senão a aba vazaria (cada uma é um processo do Firefox)
        raise
    return page


async def read_page():
    """Aba de leitura reaproveitada: uma janela por slot em vez de uma por /check. Recriada se foi fechada."""
    page = await read_pages.get()
    if page is None or page.is_closed():
        page = await light_page()
    return page


async def release_read_page(page):
    """Devolve a aba em about:blank (o JS do ML não segue rodando); se não der, descarta e o próximo slot cria outra."""
    ok = False
    try:
        await page.goto("about:blank")
        ok = True
    except BaseException:  # inclui cancelamento por timeout: o slot não pode se perder
        asyncio.ensure_future(page.close())
    finally:
        read_pages.put_nowait(page if ok else None)


async def has_captcha(page) -> str:
    """O que indicou bloqueio/captcha (vazio = nada); o motivo vai no `detail` da resposta."""
    if "captcha" in page.url or any(p in page.url for p in BLOCK_PATHS):
        return f"url: {page.url}"
    for el in await page.query_selector_all(SEL_CAPTCHA):
        if await el.is_visible():  # elemento escondido (badge/script com "captcha" na classe) não é bloqueio: prendia o estado
            return f"elemento: {(await el.evaluate('e => e.outerHTML'))[:160]}"
    return ""


async def wait_captcha(page) -> bool:
    """Pausa todas as requisições até o usuário resolver o captcha na janela."""
    captcha_free.clear()
    try:
        for _ in range(CAPTCHA_WAIT_S):
            if not await has_captcha(page):
                return True
            await asyncio.sleep(1)
        return False
    finally:
        captcha_free.set()


def discount(price: float, c: dict) -> tuple[str, float]:
    """Regra do cupom (da página /cupons/active) aplicada ao preço -> (status, preço final)."""
    if datetime.fromisoformat(c["expiration_date"].replace("Z", "+00:00")) < datetime.now(timezone.utc):
        return "coupon_expired", price
    if price < c["min_amount"]:
        return "coupon_min_not_met", price
    off = price * c["discount_value"] / 100 if c["discount_type"] == "PERCENT" else c["discount_value"]
    return "ok", round(price - min(off, c["cap_amount"]), 2)


def parse_coupons(html: str) -> dict:
    """Objetos de cupom ({campaign_id, code, ...}) embutidos como JSON na página -> {CÓDIGO: cupom}."""
    found, dec, i = {}, json.JSONDecoder(), 0
    while (i := html.find('{"campaign_id"', i)) != -1:
        try:
            obj, i = dec.raw_decode(html, i)
        except ValueError:
            i += 1
            continue
        if obj.get("code") and "discount_type" in obj:  # cupom sem código (ativação "EU_QUERO") não é digitável
            found[obj["code"].upper()] = obj
    return found


def wallet_total_pages(html: str) -> int:
    """Páginas da carteira (/cupons/active?page=N). Sem o JSON de `_n.ctx.r`, cai no `"pagination"` solto no HTML;
    sem nenhum dos dois, 1 (com aviso: só a 1ª página faria os cupons das outras serem digitados de novo)."""
    try:
        return parse_wallet_page(html)["total_pages"]
    except Exception as e:
        m = re.search(r'"pagination":\{"page":\d+,"total":(\d+)', html)
        logging.getLogger("uvicorn.error").warning("paginação da carteira fora do _n.ctx.r (%s); regex: %s",
                                                   str(e)[:160], m.group(1) if m else "sem paginação")
        return int(m.group(1)) if m else 1


async def load_coupons(force: bool = False, ttl: float = COUPONS_TTL_S) -> tuple[dict, bool]:
    """Cupons ativos da conta logada, TODAS as páginas (27/11: 79 cupons em 3; só a 1ª deixava os outros
    como "fora da conta" e o código era digitado de novo). Os dados vêm como JSON embutido na página.
    -> (cupons, completa): completa=False quando alguma página faltou; aí um código ausente NÃO está fora da conta."""
    global coupons_cache
    ts, cache = coupons_cache
    if not force and time.time() - ts < ttl:
        return cache, True  # só leitura completa entra no cache
    async with coupon_pages:
        page = await light_page()
        try:
            await page.goto(COUPONS_URL, wait_until="domcontentloaded")
            await page.wait_for_selector("text=Meus cupons", timeout=15000)
            html = await page.content()
            found = parse_coupons(html)
            attach_list_urls(found, html)
            complete, deadline = True, time.time() + WALLET_READ_BUDGET_S
            total_pages = wallet_total_pages(html)
            if total_pages > WALLET_MAX_PAGES:  # o teto corta a carteira: sem isso o corte passava por leitura completa
                logging.getLogger("uvicorn.error").warning("carteira: %d páginas, lendo só %d", total_pages, WALLET_MAX_PAGES)
                complete = False
            for n in range(2, min(total_pages, WALLET_MAX_PAGES) + 1):
                if time.time() > deadline:  # dentro do REQUEST_TIMEOUT_S de quem chamou: devolve o que já leu
                    logging.getLogger("uvicorn.error").warning("carteira: prazo esgotado antes da página %d", n)
                    complete = False
                    break
                try:
                    await page.wait_for_timeout(WALLET_PAGE_GAP_MS)
                    await page.goto(f"{COUPONS_URL}?page={n}", wait_until="domcontentloaded")
                    await page.wait_for_selector("text=Meus cupons", timeout=15000)
                    page_html = await page.content()
                    page_found = parse_coupons(page_html)
                    attach_list_urls(page_found, page_html)
                    for key, c in page_found.items():
                        found.setdefault(key, c)
                except Exception as e:  # uma página lenta não joga fora as outras
                    logging.getLogger("uvicorn.error").warning("carteira: página %d falhou: %s", n, str(e)[:160])
                    complete = False
        finally:
            await page.close()
    # leitura parcial não vai para o cache: a próxima consulta tenta a carteira inteira de novo
    coupons_cache = (time.time() if complete else 0.0, found)
    return found, complete


async def add_coupon(code: str) -> tuple[str, int | None]:
    """Insere o código na conta (modal 'Inserir código' em /cupons) -> (texto do modal, status HTTP do input-code)."""
    async with coupon_pages:
        page = await browser_ctx.new_page()
        try:
            await page.goto(ADD_COUPON_URL, wait_until="domcontentloaded")
            await page.click(SEL_ADD_COUPON_LINK)
            await page.fill(SEL_ADD_COUPON_INPUT, code)
            status = None
            try:
                async with page.expect_response(lambda r: "/cupons/api/input-code" in r.url, timeout=15000) as answer:
                    await page.get_by_role("button", name="Inserir", exact=True).click()
                status = (await answer.value).status
            except Exception:  # sem resposta da rota: o texto do modal ainda diz o que houve
                pass
            await page.wait_for_timeout(2500)
            # sobe do input até o menor ancestral com texto curto: o corpo do modal com a mensagem do site
            return await page.eval_on_selector(SEL_ADD_COUPON_INPUT, """el => {
                while (el.parentElement && el.innerText.length < 40) el = el.parentElement;
                return el.innerText.replace(/\\s+/g, ' ').trim();
            }"""), status
        finally:
            await page.close()



def wallet_key(coupon: dict) -> str:
    """Chave do cupom na carteira: o código; sem código ("Eu quero"), `#campaign_id`, que nenhum código digitado tem."""
    code = str(coupon.get("code") or "").strip().upper()
    return code or f"#{coupon.get('campaign_id') or ''}"


def wallet_coupon(raw: dict) -> dict | None:
    """Cupom da carteira, em snake_case (rawCoupons) ou camelCase (coupons). Sem código ("Eu quero") entra pela
    campanha: tem lista de produtos, só não passa pela conferência (não há o que digitar)."""
    code = str(raw.get("code") or "").strip()
    campaign = str(raw.get("campaign_id") or raw.get("campaignId") or "")
    if not code and not campaign:
        return None
    future = raw.get("future_coupon_info") or raw.get("futureCouponInfo") or {}
    status, title = raw.get("status"), raw.get("title")
    # no ML o expiration_date de cima é o selo de exibição ({"text": "Vence 10 de janeiro"}); a data ISO fica em future_coupon_info
    expiration = next((v for v in (raw.get("expiration_date"), raw.get("expirationDate"), future.get("expiration_date"),
                                   future.get("expirationDate")) if isinstance(v, str) and v), None)
    return {
        "code": code,
        "campaign_id": campaign,
        "status": status.get("id") if isinstance(status, dict) else status,
        "expiration_date": expiration,
        "activation_type": raw.get("activation_type") or raw.get("activationType"),
        "title": title.get("text") if isinstance(title, dict) else title,
        "list_url": coupon_list_url(raw.get("action")),
    }


def coupon_validity(c: dict, now: float) -> str | None:
    """Motivo de o cupom da carteira não valer mais (None = vale): status fora de ACTIVE ou vencido."""
    status = c.get("status_id") or c.get("status")
    if status and str(status).upper() != "ACTIVE":
        return "inactive"
    exp = c.get("expiration_date")
    if isinstance(exp, str) and exp:
        try:
            if datetime.fromisoformat(exp.replace("Z", "+00:00")).timestamp() <= now:
                return "expired"
        except ValueError:
            pass
    return None


def coupon_list_url(action) -> str | None:
    """Link "Conferir" do cupom: a lista de produtos que ele cobre, já com ?coupon_campaign_id. "Aplicar" (button)
    não tem lista; só vale o que a /deals/page lê (lista.mercadolivre.com.br ou /ofertas)."""
    if not isinstance(action, dict) or action.get("type") != "link":
        return None
    url = str(action.get("value") or "").split("#")[0]
    return url if url and deals_url_allowed(url) and coupon_campaign_id(url) else None


def attach_list_urls(found: dict, html: str) -> None:
    """Põe o link da lista em cada cupom e junta os sem código: esses só vêm da lista de "Meus cupons" (o JSON
    solto da página também traz os de "Todos", que a conta não ativou). Página ilegível: os cupons seguem sem lista."""
    try:
        coupons = parse_wallet_page(html)["coupons"]
    except Exception as e:
        logging.getLogger("uvicorn.error").warning("carteira: links das listas ilegíveis: %s", str(e)[:160])
        return
    for c in coupons:
        key = wallet_key(c)
        if c["code"]:
            if key in found and c["list_url"]:
                found[key]["list_url"] = c["list_url"]
        else:
            found.setdefault(key, c)


def parse_wallet_page(html: str) -> dict:
    """Uma página de /cupons/active -> {page, total_pages, total_coupons, coupons}. Os dados vêm no JSON de
    `_n.ctx.r=` (pageProps). Sem a lista lá, ValueError: página que não dá para ler nunca vira "carteira vazia"."""
    start = html.find("_n.ctx.r=")
    if start == -1:
        raise ValueError("página sem _n.ctx.r")
    try:
        ctx, _ = json.JSONDecoder().raw_decode(html, start + len("_n.ctx.r="))
    except ValueError as e:
        raise ValueError(f"_n.ctx.r ilegível: {e}") from e
    props = (ctx.get("appProps") or {}).get("pageProps") or {}
    data = next((props[k] for k in WALLET_LIST_KEYS if isinstance(props.get(k), dict)), None)
    if data is None:
        raise ValueError(f"pageProps sem lista de cupons (chaves: {sorted(props)[:12]})")
    pagination = data.get("pagination")
    if not isinstance(pagination, dict) or not pagination.get("page"):
        raise ValueError(f"lista sem pagination: {pagination!r}"[:200])
    raws = next((data[k] for k in ("rawCoupons", "coupons") if isinstance(data.get(k), list)), None)
    if raws is None:  # lista sem o array de cupons: ilegível, não carteira vazia
        raise ValueError(f"lista sem rawCoupons/coupons (chaves: {sorted(data)[:12]})")
    coupons = [c for c in (wallet_coupon(r) for r in raws if isinstance(r, dict)) if c]
    page = int(pagination["page"])
    return {
        "page": page,
        "total_pages": max(int(pagination.get("total") or page), page),
        "total_coupons": total.get("number") if isinstance(total := data.get("totalCouponsQuantity"), dict) else total,
        "coupons": coupons,
    }

def deals_url_allowed(url: str) -> bool:
    """Só as listas que a automação lê: /ofertas (abas e filtros na query) e lista.mercadolivre.com.br (cupom, loja)."""
    u = urlparse(url.strip())
    if u.scheme != "https":
        return False
    if u.hostname == "lista.mercadolivre.com.br":
        return True
    return u.hostname == "www.mercadolivre.com.br" and u.path.rstrip("/") == "/ofertas"


def coupon_campaign_id(url: str) -> str | None:
    return dict(parse_qsl(urlparse(url).query)).get("coupon_campaign_id") or None


def _amount(value) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0 else None


PRODUCT_HOSTS = {"www.mercadolivre.com.br", "produto.mercadolivre.com.br"}


def deal_url(raw: str, item_id: str) -> str:
    """Link do card; card patrocinado traz o rastreador click1.mercadolivre.com.br/mclics/..., sem o produto:
    aí vai o link do próprio anúncio, montado pelo id."""
    path = raw.split("#")[0]
    url = path if path.startswith("http") else f"https://{path}" if path else ""
    if urlparse(url).hostname in PRODUCT_HOSTS:
        return url
    return f"https://produto.mercadolivre.com.br/MLB-{item_id.removeprefix('MLB')}"


RATING_RE = re.compile(r"Classifica\S+\s+(\d(?:[.,]\d+)?)\s+de\s+5", re.I)
SOLD_RE = re.compile(r"(\d[\d.,]*)\s*(milh\w+|mil|mi|m)?\s+(?:produtos?\s+)?vendidos?", re.I)


def card_demand(review: dict) -> tuple[float | None, int | None]:
    """Nota e vendidos do card: "Classificação 4.8 de 5 estrelas. Mais de 50mil produtos vendidos." -> (4.8, 50000)."""
    text = review.get("alt_text") or ""
    rating, sold = RATING_RE.search(text), SOLD_RE.search(text)
    units = None
    if sold:
        number, unit = sold.group(1), (sold.group(2) or "").lower()
        if unit:
            units = round(float(number.replace(",", ".")) * (1_000 if unit == "mil" else 1_000_000))
        else:
            units = int(re.sub(r"\D", "", number))
    return (float(rating.group(1).replace(",", ".")) if rating else None), units


def promotion_text(promotion: dict) -> str:
    """"{1} com Cupom" com os valores no lugar: "R$ 49,19 com Cupom"."""
    text = str(promotion.get("text") or "")
    for v in promotion.get("values") or []:
        amount = _amount((v.get("price") or {}).get("value")) if isinstance(v, dict) else None
        if amount is not None:
            brl = f"R$ {amount:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
            text = text.replace("{" + str(v.get("key")) + "}", brl)
    return text


COUPON_CHIP_RE = re.compile(r"com\s+cupom", re.I)


def _coupon_chips(node):
    """Todo {text: "... com Cupom", values: [...]} dentro de um componente (promotions, poly_label ou o que vier)."""
    if isinstance(node, dict):
        if isinstance(node.get("text"), str) and COUPON_CHIP_RE.search(node["text"]):
            yield node
        for v in node.values():
            yield from _coupon_chips(v)
    elif isinstance(node, list):
        for v in node:
            yield from _coupon_chips(v)


def card_coupon_price(components: list[dict], price: float) -> float | None:
    """Selo "R$ X com Cupom" do card, só quando fica abaixo do preço. O componente price fica de fora: lá
    "com Cupom" (unit_description) diz que o preço já vem com ele."""
    for chip in _coupon_chips([c for c in components if c.get("type") != "price"]):
        amounts = [_amount((v.get("price") or {}).get("value")) for v in chip.get("values") or [] if isinstance(v, dict)]
        if not any(amounts):
            m = re.search(r"R\$\s*([\d.]+(?:,\d{1,2})?)", chip["text"])
            amounts = [float(m.group(1).replace(".", "").replace(",", "."))] if m else []
        for amount in amounts:
            if amount is not None and 0 < amount < price:
                return amount
    return None


def deal_from_card(card: dict) -> dict | None:
    """Um card (polycard) da lista -> oferta. Sem id, título ou preço: fora (anúncio quebrado, banner)."""
    meta = card.get("metadata") or {}
    parts = {c.get("type"): c for c in card.get("components") or [] if isinstance(c, dict)}
    title = (((parts.get("title") or {}).get("title") or {}).get("text") or "").strip()
    price_box = (parts.get("price") or {}).get("price") or {}
    # tracks.price.price tem os centavos que o card arredonda (R$ 1.011,12 vira 1011 no current_price)
    price = _amount(((meta.get("tracks") or {}).get("price") or {}).get("price")) or \
        _amount((price_box.get("current_price") or {}).get("value"))
    item_id = meta.get("id")
    if not (isinstance(item_id, str) and item_id.startswith("MLB") and title and price):
        return None
    old_price = next((_amount((v.get("price") or {}).get("value")) for label in price_box.get("price_labels") or []
                      for v in label.get("values") or [] if v.get("key") == "previous_price"), None)
    url = deal_url(str(meta.get("url") or ""), item_id)
    pictures = (card.get("pictures") or {}).get("pictures") or []
    picture = pictures[0].get("id") if pictures and isinstance(pictures[0], dict) else None
    note = ((price_box.get("discount_complement") or {}).get("values") or [{}])[0].get("label", {}).get("text")
    raw_promotions = [p for p in ((parts.get("promotions") or {}).get("promotions") or []) if isinstance(p, dict)]
    promotions = [promotion_text(p) for p in raw_promotions if p.get("text")]
    coupon_price = card_coupon_price([c for c in card.get("components") or [] if isinstance(c, dict)], price)
    rating, sold = card_demand((parts.get("review_compacted") or {}).get("review_compacted") or {})
    return {
        "id": item_id,
        "product_id": meta.get("product_id"),
        "url": url,
        "title": title,
        "price": price,
        "old_price": old_price if old_price and old_price > price else None,
        "discount_pct": price_box.get("discount_pct"),
        "image_url": DEALS_PICTURE_URL.format(picture) if picture else None,
        "price_note": note,  # "no Pix", "com Cupom", "no Pix com 2 Cupons": o preço já vem com isso aplicado
        "promotions": promotions,
        # selo "R$ X com Cupom" abaixo do preço: cupom de aplicar na página (sem código), fora do price
        "coupon_price": coupon_price,
        "rating": rating,
        "sold": sold,  # arredondado para baixo pelo ML ("+5mil vendidos"); None = o card não mostra
    }


def parse_deals_page(html: str) -> dict:
    """/ofertas (pageProps.data) ou lista (pageProps.initialState) -> {kind, items, tabs, filter_groups, total, has_next}.
    Página sem a lista: ValueError (nunca "lista vazia", que faria a automação achar que acabou)."""
    start = html.find("_n.ctx.r=")
    if start == -1:
        raise ValueError("página sem _n.ctx.r")
    try:
        ctx, _ = json.JSONDecoder().raw_decode(html, start + len("_n.ctx.r="))
    except ValueError as e:
        raise ValueError(f"_n.ctx.r ilegível: {e}") from e
    props = (ctx.get("appProps") or {}).get("pageProps") or {}
    data, state = props.get("data"), props.get("initialState")
    if isinstance(data, dict) and isinstance(data.get("items"), list):
        cards = [i.get("card") for i in data["items"] if isinstance(i, dict)]
        paging = data.get("paging") or {}
        limit, offset, total = paging.get("limit") or 48, paging.get("offset") or 0, paging.get("total")
        tabs = [{"id": urlencode(sorted((k, str(v)) for k, v in (sel.get("filter") or {}).items())), "label": sel.get("name")}
                for sel in data.get("selectors") or [] if sel.get("filter") and sel.get("name")]
        groups = [{"id": f.get("id"), "label": f.get("name"),
                   "values": [{"id": v.get("id"), "label": v.get("name")} for v in f.get("values") or [] if v.get("id")]}
                  for f in data.get("availableFilters") or [] if f.get("id") and f.get("id") != "price"]
        kind, has_next = "offers", bool(cards) and isinstance(total, int) and offset + limit < total
    elif isinstance(state, dict) and isinstance(state.get("results"), list):
        cards = [r.get("polycard") for r in state["results"] if isinstance(r, dict)]
        pagination = state.get("pagination") or {}
        kind, tabs, groups, total = "list", [], [], None
        has_next = bool(cards) and bool((pagination.get("next_page") or {}).get("url"))
    else:
        raise ValueError(f"pageProps sem lista de ofertas (chaves: {sorted(props)[:12]})")
    items = [d for d in (deal_from_card(c) for c in cards if isinstance(c, dict)) if d]
    return {"kind": kind, "items": items, "tabs": tabs, "filter_groups": groups, "total": total, "has_next": has_next}


async def deals_pace():
    """DEALS_MIN_GAP_S entre o início de duas leituras de lista (chamado dentro de deals_pages: uma por vez)."""
    global last_deals_start
    await asyncio.sleep(max(0.0, last_deals_start + DEALS_MIN_GAP_S - time.time()))
    last_deals_start = time.time()


coupon_lock = asyncio.Lock()  # evita inserir o mesmo código várias vezes em lote


def ledger_fresh(entry: dict, now: float) -> bool:
    ttl = LEDGER_ANSWERED_TTL_S if entry.get("outcome") == "answered" else LEDGER_UNREACHED_TTL_S
    return fresh(entry.get("at", 0), now, ttl)


def load_ledger(path: Path, now: float) -> dict:
    """{"account", "paused_until", "strikes", "codes": {CÓDIGO: {at, outcome, msg}}}; arquivo ausente/ilegível = vazio.
    account = `orguserid` da conta dona do registro (None até a primeira inserção)."""
    try:
        data = json.loads(path.read_text())
        codes = {k: v for k, v in data.get("codes", {}).items() if ledger_fresh(v, now)}
        return {"account": data.get("account") or None, "paused_until": float(data.get("paused_until", 0)),
                "strikes": int(data.get("strikes", 0)), "codes": codes}
    except Exception:
        return {"account": None, "paused_until": 0.0, "strikes": 0, "codes": {}}


def account_id(cookies: list[dict]) -> str | None:
    """Id da conta logada: o cookie `orguserid` só existe logado (ver has_login_cookies)."""
    return next((c["value"] for c in cookies if c.get("name") == "orguserid" and c.get("value")), None)


def bind_ledger_account(data: dict, account: str | None) -> bool:
    """Liga o registro à conta logada. Outra conta (login pela API, login.py ou profile/ copiado): os códigos e o
    bloqueio eram da anterior e são zerados. Relogar na MESMA conta não mexe em nada. -> True se mudou."""
    if not account or data.get("account") == account:
        return False
    if data.get("account"):
        logging.getLogger("uvicorn.error").info("registro de cupons: conta trocou, registro da anterior descartado")
        data["codes"], data["paused_until"], data["strikes"] = {}, 0.0, 0
    data["account"] = account  # registro antigo sem conta: adota (manter os códigos é o lado seguro)
    return True


def save_ledger(path: Path, data: dict):
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data))
        tmp.replace(path)
    except Exception as e:
        logging.getLogger("uvicorn.error").warning("registro de cupons não salvo: %s", e)


def insert_outcome(status: int | None, msg: str) -> str:
    """blocked = 403/429 na borda (o código nem chegou na conta); answered = o ML respondeu sobre o cupom.
    Sem status o input-code não voltou: o texto do modal ("Inserir código ...") não é resposta do ML."""
    if status in (403, 429):
        return "blocked"
    return "answered" if status is not None and msg else "interrupted"


def insert_wait(data: dict, now: float) -> float:
    """Segundos até poder digitar outro código: INSERT_MIN_GAP_S depois do último digitado (o ledger guarda todos)."""
    last = max((e.get("at") or 0 for e in data["codes"].values()), default=0)
    return max(0.0, last + INSERT_MIN_GAP_S - now)


def pause_after_block(data: dict, now: float) -> float:
    step = INSERT_PAUSE_STEPS_S[min(data["strikes"], len(INSERT_PAUSE_STEPS_S) - 1)]
    data["paused_until"], data["strikes"] = now + step, data["strikes"] + 1
    return step


ledger = load_ledger(LEDGER_FILE, time.time())


async def get_coupon(code: str) -> tuple[dict | None, str]:
    code = code.strip().upper()
    async with coupon_lock:
        wallet, complete = await load_coupons()
        if c := wallet.get(code):
            return c, ""
        if bind_ledger_account(ledger, account_id(await browser_ctx.cookies())):
            save_ledger(LEDGER_FILE, ledger)
        now = time.time()
        if (entry := ledger["codes"].get(code)) and ledger_fresh(entry, now):  # já digitado: a carteira é a resposta
            return None, entry.get("msg") or "cupom já inserido nesta conta"
        if now < ledger["paused_until"]:
            return None, "inserção de cupom pausada: o Mercado Livre bloqueou a conta"
        if not complete:  # o código pode estar numa página que não veio: digitar de novo é o que rende 403
            return None, "carteira lida pela metade: cupom não conferido (tente de novo)"
        if wait := insert_wait(ledger, now):  # dentro do coupon_lock: os outros códigos esperam atrás
            await asyncio.sleep(wait)
            now = time.time()
        # gravado ANTES de digitar: timeout/queda no meio também conta como tentativa
        ledger["codes"][code] = {"at": now, "outcome": "interrupted", "msg": ""}
        save_ledger(LEDGER_FILE, ledger)
        msg, status = await add_coupon(code)
        outcome = insert_outcome(status, msg)
        ledger["codes"][code] = {"at": time.time(), "outcome": outcome, "msg": msg}
        if outcome == "blocked":
            step = pause_after_block(ledger, time.time())
            logging.getLogger("uvicorn.error").warning("input-code %s: ML bloqueou (%s); pausando %ds", code, status, step)
        elif outcome == "answered":
            ledger["strikes"] = 0
        save_ledger(LEDGER_FILE, ledger)
        if outcome == "blocked":
            return None, "inserção de cupom pausada: o Mercado Livre bloqueou a conta"
        return (await load_coupons(force=True))[0].get(code), msg


async def coupon_eligible(item_id: str | None, price: float, loyalty: str, code: str) -> bool | None:
    """O cupom aparece na lista de cupons deste produto (/cupons/pdp)? None = inconclusivo."""
    key = (item_id, code)
    if not item_id:
        return None
    if key in eligible_cache and fresh(eligible_cache[key], time.time(), ELIGIBLE_TTL_S):
        return True
    if key in ineligible_cache and fresh(ineligible_cache[key], time.time(), INELIGIBLE_TTL_S):
        return False
    async with coupon_pages:
        page = await light_page()
        try:
            await page.goto(f"https://www.mercadolivre.com.br/cupons/pdp?item_id={item_id}&unit_price={price}"
                            f"&quantity=1&loyalty={loyalty}&new_version=true", wait_until="domcontentloaded")
            html = await page.content()
        except Exception:
            return None
        finally:
            await page.close()
    if '"groupings"' not in html:  # lista não carregou: não dá para afirmar nada
        return None
    ok = f'"{code}"' in html
    (eligible_cache if ok else ineligible_cache)[key] = time.time()
    return ok


async def pace():
    """Garante MIN_GAP_S entre o início de duas leituras de produto."""
    global last_start
    async with gap_lock:  # só reserva o horário; dorme fora do lock (leituras em outros slots não ficam presas atrás dele)
        start = max(time.time(), last_start + MIN_GAP_S)
        last_start = start
    await asyncio.sleep(max(0.0, start - time.time()))


async def bounded_from_start(make, timeout: float):
    """O prazo só começa quando `make(started)` chama started.set() (já com slot e ritmo liberados): tempo de fila não conta.
    Se o chamador desistir (cancelado), a leitura é cancelada junto e o slot volta."""
    started = asyncio.Event()
    task = asyncio.ensure_future(make(started))
    waiter = asyncio.ensure_future(started.wait())
    try:
        await asyncio.wait({task, waiter}, return_when=asyncio.FIRST_COMPLETED)
        if not task.done():
            await asyncio.wait({task}, timeout=timeout)
        if not task.done():
            task.cancel()
            raise asyncio.TimeoutError
        return task.result()
    except asyncio.CancelledError:
        task.cancel()
        raise
    finally:
        waiter.cancel()


async def fetch_store(url: str) -> dict:
    try:
        return await bounded_from_start(lambda started: read_store(url, started), REQUEST_TIMEOUT_S)
    except asyncio.TimeoutError:
        return {"status": "timeout"}


async def read_store(url: str, started: asyncio.Event) -> dict:
    """Abre o produto e lê preço + item_id da página; ou {"status": erro}."""
    if (cs := captcha_state["session"]) and cs["status"] == "pending":  # alguém está resolvendo: não enfileira
        return {"status": "captcha", "detail": "verificação em andamento"}
    await captcha_free.wait()
    page = await read_page()
    try:
        await pace()
        started.set()
        await page.goto(url, wait_until="domcontentloaded")
        if host_allowed(page.url) and is_social_page(page.url):  # vitrine do afiliado: segue o "Ir para produto"
            href = await page.eval_on_selector(SEL_SOCIAL_PRODUCT, "a => a.href") if await page.query_selector(SEL_SOCIAL_PRODUCT) else None
            if not href or not host_allowed(href):
                return {"status": "not_found", "detail": "vitrine do afiliado sem link de produto"}
            await page.goto(href, wait_until="domcontentloaded")
        if not host_allowed(page.url):
            return {"status": "invalid_link"}
        if is_login_url(page.url):  # sessão caiu: o ML manda p/ /gz/account-verification ou login
            flag_blocked("login", HOME_URL)
            return {"status": "login_required", "detail": f"url: {page.url}"}
        if reason := await has_captcha(page):
            logging.getLogger("uvicorn.error").warning("captcha: %s (%s)", url, reason)
            flag_blocked("captcha", url)  # /captcha/status mostra o alerta em qualquer modo; some na próxima leitura ok
            if SOLVE_REMOTE:  # o dashboard abre uma sessão (/captcha/session)
                return {"status": "captcha", "detail": reason}
            if HEADLESS or not await wait_captcha(page):  # headless: ninguém para resolver, não espera
                return {"status": "captcha", "detail": reason}
        price, shown, area_text, item_id, loyalty = parse_product_read(await page.evaluate(READ_PRODUCT_JS))
        if price is None:
            return {"status": "not_found"}
        in_page = coupon_in_page(area_text, price, shown)
        coupons = page_coupons(await page.content()) if in_page else []
        logging.getLogger("uvicorn.error").info("preço: meta/lido=%s visível=%s cupom_na_página=%s texto=%r",
                                                price, shown, in_page, area_text[:200])  # diagnóstico do "com Cupom"
        # leitura normal: o bloqueio passou. Captcha de OUTRA url não se apaga (o alerta sumia com o item ainda bloqueado)
        if captcha_state["reason"] != "captcha" or captcha_state["blocked_url"] == url \
                or time.time() - (captcha_state["since"] or 0) > 600:
            clear_blocked()
        return {"status": "ok", "price": price, "item_id": item_id, "loyalty": loyalty, "coupon_in_page": in_page,
                "page_coupons": coupons}
    except Exception as e:  # um item com erro não derruba o batch
        return {"status": "error", "detail": str(e)}
    finally:
        await release_read_page(page)


async def get_store(url: str) -> tuple[dict, float | None]:
    """(leitura da loja, idade em segundos se veio do cache, senão None). Só leituras com sucesso são cacheadas."""
    url = norm_url(url)
    async with store_locks[url]:
        hit = store_cache.get(url)
        if hit and fresh(hit[0], time.time(), STORE_TTL_S):
            return hit[1], time.time() - hit[0]
        store = await fetch_store(url)
        if store["status"] == "ok":
            store_cache[url] = (time.time(), store)
        return store, None


async def check(item: Item) -> dict:
    store, age = await get_store(item.url)
    if store["status"] != "ok":
        return store
    price, with_coupon = store["price"], None
    out = {"status": "ok", "store_price": price, "price_matches": int(price) == int(item.price),
           "coupon_applied": False, "price_with_coupon": None, "cached": age is not None,
           "cache_age_s": None if age is None else round(age), "page_coupons": store.get("page_coupons") or []}
    in_page = store.get("coupon_in_page", False)
    # vitrine já com o badge "com Cupom": cupom aplicado, só compara o preço lido (menos na conferência do código)
    if item.coupon and (not in_page or item.coupon_verify):
        try:
            c, msg = await bounded(get_coupon(item.coupon), REQUEST_TIMEOUT_S)
        except Exception as e:  # lista de cupons não carregou: inconclusivo, não "inválido"
            c, msg = None, f"erro ao consultar cupons: {e}"
        if c is None:
            out.update(status=coupon_failure(msg), detail=msg)
        else:
            out["coupon_eligible"] = await bounded(
                coupon_eligible(store["item_id"], price, store["loyalty"], c["code"].upper()), REQUEST_TIMEOUT_S)
            if out["coupon_eligible"] is False:
                out["status"] = "coupon_not_applicable"
            else:
                out["status"], final = discount(price, c)
                if out["status"] == "ok":
                    with_coupon = final
                    out.update(coupon_applied=True, price_with_coupon=final)
    if in_page and out["status"] == "ok":  # a vitrine já tem o cupom: não desconta de novo
        out.update(coupon_applied=False, price_with_coupon=price if item.coupon else None)
        with_coupon = None
    final, out["matched_showcase"] = final_verdict(price, item.price, with_coupon, in_page)
    out["comparison"] = compare(final, item.price)
    return out


async def run(item: Item) -> dict:
    """Prazo (REQUEST_TIMEOUT_S) vale por etapa de navegador, não inclui a espera na fila; a fila é limitada em admit()."""
    t0 = time.time()
    try:
        out = await check(item)
    except asyncio.TimeoutError:
        out = {"status": "timeout"}
    stats[out["status"]] += 1
    stats["cache_hit"] += bool(out.get("cached"))
    logging.getLogger("uvicorn.error").info("item status=%s total=%.1fs cache=%s", out["status"], time.time() - t0,
                                            out.get("cached", False))
    return out


@contextmanager
def admit(n: int):
    """Reserva n posições da fila; cheia = 503 com Retry-After (o chamador reenvia) em vez de esperar até estourar."""
    global pending
    if pending + n > MAX_QUEUE:
        stats["rejected_busy"] += n
        raise HTTPException(503, f"fila cheia ({pending}/{MAX_QUEUE})", headers={"Retry-After": str(min(300, int(MIN_GAP_S * max(1, pending) / SLOTS)))})
    pending += n
    try:
        yield
    finally:
        pending -= n


async def logged_in_quick() -> bool | None:
    """Home por requisição com os cookies do navegador (não abre janela). Só serve como evidência POSITIVA:
    o menu pode ser montado no navegador e faltar no HTML inicial, então a ausência dele não prova deslogado (None)."""
    try:
        r = await browser_ctx.request.get(HOME_URL, timeout=15000)
        return True if html_logged_in(await r.text()) else None
    except Exception:
        return None


async def menu_on(page) -> bool:
    """O menu do usuário está na página? É o que o navegador mostra de verdade (cookies velhos não enganam)."""
    try:
        return bool(page and await page.query_selector(SEL_LOGGED_IN))
    except Exception:
        return False  # janela fechada/navegando


async def menu_on_any() -> bool:
    """O ML pode terminar o login (pós-2FA) em outra aba/janela: olha todas, não só a do operador."""
    return any([await menu_on(p) for p in list(browser_ctx.pages)])


async def operator_page(s: dict):
    """Janela do operador da sessão; se ela foi fechada (o ML troca de janela após o 2FA), adota outra aberta."""
    global main_page
    if s["page"].is_closed():
        alive = [p for p in browser_ctx.pages if not p.is_closed()]
        s["page"] = main_page = alive[-1] if alive else await browser_ctx.new_page()
    return s["page"]


async def logged_in_signal(page) -> bool:
    """Sinais baratos de login, sem navegar nem abrir janelas."""
    try:
        if page and await page.query_selector(SEL_LOGGED_IN):
            return True
    except Exception:
        pass  # janela fechada/navegando: segue para os outros sinais
    if has_login_cookies(await browser_ctx.cookies()):
        return True
    return bool(await logged_in_quick())


async def is_logged_in() -> bool:
    if await logged_in_quick():  # evidência positiva por HTTP: dispensa renderizar a home (pesada)
        return True
    page = await light_page()
    try:
        await page.goto(HOME_URL, wait_until="domcontentloaded")
        # o header é montado depois do DOMContentLoaded: espera o menu (logado) ou o link "Entre" (deslogado)
        await page.wait_for_selector(f"{SEL_LOGGED_IN}, a[data-link-id='login']", timeout=12000)
        return await page.query_selector(SEL_LOGGED_IN) is not None
    finally:
        await page.close()


@api.get("/session")
async def session(refresh: bool = False):
    """refresh=true ignora o cache de SESSION_CACHE_TTL_S."""
    global session_cache
    s = captcha_state["session"]
    if s and s["status"] == "pending":  # alguém usa a tela: responde sem abrir janela (menu na janela do operador)
        logged = await menu_on(main_page)
    else:
        async with session_lock:
            ts, cached = session_cache
            if not refresh and cached is not None and fresh(ts, time.time(), SESSION_CACHE_TTL_S):
                return {"logged_in": cached, "cached": True}
            try:
                logged = await bounded(is_logged_in(), SESSION_TIMEOUT_S)
            except Exception as e:  # trava/timeout (CPU saturada, home lenta): responde em vez de pendurar o chamador
                if cached is not None:  # último valor conhecido, marcado como antigo
                    return {"logged_in": cached, "cached": True, "stale": True}
                raise HTTPException(504, f"não deu para checar o login: {type(e).__name__}")
            session_cache = (time.time(), logged)
    if not logged:
        flag_blocked("login", HOME_URL)  # deslogado: o dashboard já mostra o alerta, sem esperar um /check falhar
    elif captcha_state["reason"] == "login":
        clear_blocked()
    return {"logged_in": logged, "cached": False}



@api.get("/coupons/active")
async def wallet_page(page: int = Query(1, ge=1, le=500)):
    """Uma página da carteira ("Meus cupons"). Quem chama dá o ritmo entre as páginas; com a conta bloqueada nem abre."""
    async with coupon_pages:
        # Checked after the semaphore: a request queued behind one that just hit the captcha must not open a tab.
        if captcha_state["needed"]:
            reason = "login_required" if captcha_state["reason"] == "login" else "captcha"
            return {"status": reason, "detail": "conta bloqueada: veja /captcha/status"}
        tab = None
        try:
            # bounded não espera o cancelamento: com o Firefox travado o semáforo volta e o resto não fica na fila
            tab = await bounded(light_page(), 30)
            result = await bounded(read_wallet_tab(tab, page), REQUEST_TIMEOUT_S)
        except Exception as e:  # inclui ValueError do parse e TimeoutError: erro, nunca carteira vazia
            return {"status": "error", "detail": f"{type(e).__name__}: {e}"[:300]}
        finally:
            if tab is not None:
                try:
                    await bounded(tab.close(), 10)
                except Exception:
                    pass
    if result["status"] == "ok":
        stats["wallet_pages"] += 1
    return result


async def read_wallet_tab(tab, page: int) -> dict:
    await tab.goto(f"{COUPONS_URL}?page={page}", wait_until="domcontentloaded")
    if is_login_url(tab.url):
        flag_blocked("login", HOME_URL)
        return {"status": "login_required", "detail": f"url: {tab.url}"}
    if reason := await has_captcha(tab):
        flag_blocked("captcha", tab.url)
        return {"status": "captcha", "detail": reason}
    await tab.wait_for_selector("text=Meus cupons", timeout=15000)
    parsed = parse_wallet_page(await tab.content())
    if parsed["page"] != page:  # ML ignorou/limitou ?page=: repetir outra página faria cupons "sumirem"
        raise ValueError(f"pedida a página {page}, veio a {parsed['page']} de {parsed['total_pages']}")
    return {"status": "ok", **parsed}


@api.get("/coupons/wallet")
async def coupon_wallet(force: bool = Query(False)):
    """A carteira inteira, com o link da lista de cada cupom. force=true relê o ML (todas as páginas, com pausa entre
    elas); sem force, o cache de 5 min. Quem chama limita o force: é a leitura mais cara daqui."""
    if captcha_state["needed"]:
        reason = "login_required" if captcha_state["reason"] == "login" else "captcha"
        return {"status": reason, "detail": "conta bloqueada: veja /captcha/status"}
    try:
        wallet, complete = await bounded(load_coupons(force=force), REQUEST_TIMEOUT_S)
        now = time.time()
    except Exception as e:
        return {"status": "error", "detail": f"{type(e).__name__}: {e}"[:300]}
    return {"status": "ok", "complete": complete, "coupons": wallet_payload(wallet, now)}


def wallet_payload(wallet: dict, now: float) -> list[dict]:
    return [{"code": c.get("code") or None, "campaign_id": str(c.get("campaign_id") or ""), "title": c.get("title"),
             "list_url": c.get("list_url"), "invalid_reason": coupon_validity(c, now),
             "expiration_date": c.get("expiration_date")} for c in wallet.values()]


@api.get("/coupons/list")
async def coupon_list(code: str | None = Query(None, min_length=1, max_length=60),
                      campaign_id: str | None = Query(None, min_length=1, max_length=40),
                      max_age: int = Query(COUPONS_TTL_S, ge=30, le=COUPONS_TTL_S)):
    """Lista de produtos de um cupom JÁ na carteira (a conferência o digitou, ou é um "Eu quero" sem código, achado
    por campaign_id), e se ele ainda vale. Só lê a carteira, nunca digita o código: fora dela responde not_in_wallet.
    max_age: idade máxima da carteira em cache."""
    if not code and not campaign_id:
        raise HTTPException(422, "code ou campaign_id")
    if captcha_state["needed"]:
        reason = "login_required" if captcha_state["reason"] == "login" else "captcha"
        return {"status": reason, "detail": "conta bloqueada: veja /captcha/status"}
    try:
        wallet, complete = await bounded(load_coupons(ttl=max_age), REQUEST_TIMEOUT_S)
    except Exception as e:
        return {"status": "error", "detail": f"{type(e).__name__}: {e}"[:300]}
    coupon = (wallet.get(code.strip().upper()) if code else
              next((c for c in wallet.values() if str(c.get("campaign_id") or "") == campaign_id), None))
    if not coupon:
        return {"status": "not_in_wallet" if complete else "error",
                "detail": None if complete else "carteira lida pela metade"}
    return {"status": "ok", "code": coupon.get("code") or None, "campaign_id": str(coupon.get("campaign_id") or ""),
            "title": coupon.get("title"), "list_url": coupon.get("list_url"),
            "invalid_reason": coupon_validity(coupon, time.time()), "expiration_date": coupon.get("expiration_date")}


class CouponReq(BaseModel):
    code: str

    @field_validator("code")
    @classmethod
    def code_shape(cls, v):
        v = v.strip().upper()
        if not re.fullmatch(r"[A-Z0-9_-]{3,40}", v):
            raise ValueError("código de cupom inválido")
        return v


@api.post("/coupons/add")
async def coupon_add(req: CouponReq):
    """Digita o código na conta, pelo mesmo caminho da conferência (get_coupon): uma por vez, 45 s entre códigos,
    código já digitado não vai de novo, 403 pausa. ok = o cupom está em "Meus cupons"; devolve a carteira junto."""
    if captcha_state["needed"]:
        reason = "login_required" if captcha_state["reason"] == "login" else "captcha"
        return {"status": reason, "detail": "conta bloqueada: veja /captcha/status"}
    try:
        coupon, msg = await bounded(get_coupon(req.code), REQUEST_TIMEOUT_S)
    except Exception as e:
        return {"status": "error", "detail": f"{type(e).__name__}: {e}"[:300]}
    if not coupon:
        return {"status": "refused", "detail": msg or "o Mercado Livre não aceitou o código"}
    # get_coupon acabou de reler a carteira (ou o cupom já estava no cache): ela vai junto, sem nova leitura no ML
    wallet, complete = coupons_cache[1], coupons_cache[0] > 0
    return {"status": "ok", "code": coupon.get("code") or req.code, "complete": complete,
            "coupons": wallet_payload(wallet, time.time())}


@api.get("/deals/page")
async def deals_page(url: str = Query(..., max_length=2000)):
    """Uma página de lista de ofertas, já lida. Quem chama dá o ritmo e monta a URL (aba, filtros, página); aqui só
    se garante a folga mínima e que a conta bloqueada não abre aba."""
    if not deals_url_allowed(url):
        raise HTTPException(400, "só /ofertas e lista.mercadolivre.com.br")
    hit = deals_cache.get(url)
    if hit and fresh(hit[0], time.time(), DEALS_TTL_S):
        return {**hit[1], "cached": True}
    async with deals_pages:
        if captcha_state["needed"]:
            reason = "login_required" if captcha_state["reason"] == "login" else "captcha"
            return {"status": reason, "detail": "conta bloqueada: veja /captcha/status"}
        await deals_pace()
        tab = await light_page()
        try:
            await tab.goto(url, wait_until="domcontentloaded")
            if is_login_url(tab.url):
                flag_blocked("login", HOME_URL)
                return {"status": "login_required", "detail": f"url: {tab.url}"}
            if reason := await has_captcha(tab):
                flag_blocked("captcha", tab.url)
                return {"status": "captcha", "detail": reason}
            parsed = parse_deals_page(await tab.content())
        except Exception as e:
            return {"status": "error", "detail": f"{type(e).__name__}: {e}"[:300]}
        finally:
            await tab.close()
    coupon = None
    if campaign := coupon_campaign_id(url):
        try:  # carteira em cache (5 min): o código do cupom não vem na lista, só o "com Cupom" no preço
            coupon = next((c for c in (await load_coupons())[0].values() if str(c.get("campaign_id")) == campaign), None)
        except Exception as e:
            logging.getLogger("uvicorn.error").warning("cupom %s fora da carteira: %s", campaign, e)
    stats["deals_pages"] += 1
    result = {"status": "ok", **parsed, "coupon": coupon, "cached": False}
    deals_cache[url] = (time.time(), result)
    return result


@api.post("/check")
async def check_one(item: Item):
    with admit(1):
        return await run(item)


@api.post("/check/batch")
async def check_batch(items: list[Item]):
    if len(items) > MAX_BATCH:
        raise HTTPException(413, f"máximo de {MAX_BATCH} itens por lote")
    with admit(len(items)):
        return await asyncio.gather(*(run(i) for i in items))


@api.get("/metrics")
async def metrics():
    return {"pending": pending, "max_queue": MAX_QUEUE, "slots": SLOTS, "store_cache": len(store_cache),
            "store_locks": len(store_locks), **stats}


@app.get("/health")  # sem token (healthcheck do Docker): abre/fecha uma aba de verdade
async def health():
    if not browser_ready.is_set():  # reciclando: o healthcheck do Docker não pode matar o container
        return {"ok": True, "recycling": True}
    try:
        await bounded(probe_browser(), 10)
    except Exception as e:
        raise HTTPException(503, f"navegador não responde: {type(e).__name__}")
    return {"ok": True}


# --- Resolver captcha pelo dashboard: sessão com link do noVNC (ponte VNC servida pela própria API) ---

class CaptchaReq(BaseModel):
    url: str | None = None


def vnc_url(token: str) -> str:
    # noVNC 1.6 resolve `path` relativo à URL da página (/vnc/{token}/), então basta "websockify"
    return f"{PUBLIC_BASE_URL}/vnc/{token}/vnc.html?autoconnect=1&resize=scale&path=websockify"


async def end_session(s: dict, status: str, detail: str = ""):
    """Encerra a sessão. A janela do operador é reaproveitada: volta a about:blank em vez de fechar."""
    s.update(status=status, detail=detail)
    try:
        await s["page"].goto("about:blank")
    except Exception:
        pass


def clear_account_caches():
    """Depois de um login a conta pode ser outra: os caches (cupons, produtos, elegibilidade) ficam inválidos."""
    global coupons_cache, session_cache
    coupons_cache = (0.0, {})
    session_cache = (0.0, None)
    store_cache.clear()
    eligible_cache.clear()
    ineligible_cache.clear()
    # o registro de cupons NÃO é zerado aqui: relogar na mesma conta mantém códigos e pausa; troca de conta é
    # detectada pelo orguserid em get_coupon (bind_ledger_account), venha o login de onde vier


async def watch_session(s: dict):
    """Captcha: resolvida quando a página sai da parede de captcha/login E a conta está logada."""
    try:
        while time.time() < s["expires_at"]:
            await asyncio.sleep(3)
            page = await operator_page(s)
            if await has_captcha(page) or is_login_url(page.url):
                continue
            if await logged_in_signal(page):
                await asyncio.sleep(5)  # deixa os cookies serem gravados no perfil
                clear_blocked()
                return await end_session(s, "solved")
        if not await has_captcha(page):  # expirou sem captcha visível: não deixa o alerta preso (bloqueava as leituras)
            clear_blocked()
        await end_session(s, "expired")
    except Exception as e:
        await end_session(s, "expired", str(e))


async def watch_login(s: dict):
    """Login: resolvida quando o MENU DO USUÁRIO aparece na janela do operador (e, com force, só depois de a pessoa
    ter saído da conta). Não navega nem abre janelas; cookies sozinhos não bastam (podem estar velhos)."""
    seen_out = not s["force"]  # sem force a pessoa começa deslogada; com force ainda está logada
    try:
        while time.time() < s["expires_at"]:
            await asyncio.sleep(3)
            await operator_page(s)
            urls = [p.url[:100] for p in browser_ctx.pages]
            if urls != s.get("urls"):  # diagnóstico: mostra para onde o ML levou o login (2FA abre aba nova?)
                s["urls"] = urls
                logging.getLogger("uvicorn.error").info("login: abas %s", urls)
            seen_out, done = login_step(seen_out, await menu_on_any())
            if done:
                await asyncio.sleep(5)  # deixa os cookies serem gravados no perfil
                clear_blocked()
                clear_account_caches()
                return await end_session(s, "solved")
        await end_session(s, "expired")
    except Exception as e:
        await end_session(s, "expired", str(e))


@api.get("/captcha/status")
async def captcha_status():
    s = captcha_state["session"]
    return {"needed": captcha_state["needed"], "reason": captcha_state["reason"],
            "blocked_url": captcha_state["blocked_url"], "since": captcha_state["since"],
            "session": {"id": s["id"], "kind": s["kind"], "status": s["status"]} if s else None}


async def open_session(kind: str, url: str, force: bool = False) -> dict:
    """Abre (ou devolve) a sessão do operador na janela única. kind: "captcha" ou "login"."""
    global main_page
    s = captcha_state["session"]
    if s and s["status"] == "pending":
        return s
    if main_page is None or main_page.is_closed():
        main_page = await browser_ctx.new_page()
    page = main_page
    try:
        for p in list(browser_ctx.pages):  # janelas vazias sobrando cobririam a do operador (leituras em andamento ficam)
            if p is not page and p.url == "about:blank":
                await p.close()
        await page.goto(url, wait_until="domcontentloaded")
        if kind == "login":  # a home tem o link "Entre" (login real do ML, com client_id): vai direto ao href
            try:
                href = await page.get_attribute('a[data-link-id="login"]', "href", timeout=8000)
                if href and host_allowed(href):
                    await page.goto(href, wait_until="domcontentloaded")
            except Exception:
                pass  # fica na home: a pessoa clica em "Entre"
        await page.bring_to_front()
    except Exception as e:
        raise HTTPException(502, f"não abriu a página: {e}")
    s = {"id": _PFX + secrets.token_hex(8), "kind": kind, "token": _PFX + secrets.token_urlsafe(32), "status": "pending",
         "detail": "", "expires_at": time.time() + CAPTCHA_SESSION_TTL_S, "page": page, "force": force}
    captcha_state["session"] = s
    s["task"] = asyncio.create_task((watch_login if kind == "login" else watch_session)(s))  # referência forte: senão o GC pode matar a tarefa
    return s


def session_reply(s: dict) -> dict:
    return {"id": s["id"], "kind": s["kind"], "url": vnc_url(s["token"]), "expires_in": int(s["expires_at"] - time.time())}


@api.post("/captcha/session")
async def captcha_session(req: CaptchaReq | None = None):
    url = (req.url if req and req.url else captcha_state["blocked_url"]) or HOME_URL
    if not host_allowed(url):
        raise HTTPException(422, "url deve ser do Mercado Livre")
    return session_reply(await open_session("captcha", url))


class LoginReq(BaseModel):
    force: bool = False  # abrir mesmo logado (trocar de conta)


@api.post("/login/session")
async def login_session(req: LoginReq | None = None):
    s = captcha_state["session"]
    if not (s and s["status"] == "pending") and not (req and req.force):
        if await is_logged_in():
            return {"already_logged_in": True}
    return session_reply(await open_session("login", HOME_URL, force=bool(req and req.force)))


@api.get("/login/session/{sid}")
async def login_session_status(sid: str):
    s = captcha_state["session"]
    if not s or s["id"] != sid or s["kind"] != "login":
        raise HTTPException(404, "sessão não encontrada")
    return {"status": s["status"], "logged_in": s["status"] == "solved", "detail": s["detail"]}


@api.get("/captcha/session/{sid}")
async def captcha_session_status(sid: str):
    s = captcha_state["session"]
    if not s or s["id"] != sid:
        raise HTTPException(404, "sessão não encontrada")
    return {"status": s["status"], "detail": s["detail"]}


def active_session(token: str) -> dict | None:
    s = captcha_state["session"]
    return s if session_valid(s, token, time.time()) else None


@app.get("/vnc/{token}/{path:path}")
async def vnc_static(token: str, path: str):
    """Cliente noVNC (arquivos de /usr/share/novnc); a autorização é o token da sessão na URL."""
    if not active_session(token):
        raise HTTPException(404)
    f = safe_static_path(NOVNC_ROOT, path or "vnc.html")
    if not f:
        raise HTTPException(404)
    return FileResponse(f)


@app.websocket("/vnc/{token}/websockify")
async def vnc_bridge(ws: WebSocket, token: str):
    """Ponte WebSocket <-> x11vnc (equivalente ao websockify): repassa bytes RFB nos dois sentidos."""
    if not active_session(token):
        await ws.close(code=1008)
        return
    # só ecoa o subprotocolo se o cliente pediu: o Chrome recusa o handshake se a resposta trouxer um que ele não ofereceu
    await ws.accept(subprotocol="binary" if "binary" in ws.scope.get("subprotocols", []) else None)
    reader, writer = await asyncio.open_connection(*VNC_ADDR)

    async def up():
        while True:
            writer.write(await ws.receive_bytes())
            await writer.drain()

    async def down():
        while data := await reader.read(65536):
            await ws.send_bytes(data)

    tasks = [asyncio.create_task(up()), asyncio.create_task(down())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)  # ponytail: a conexão aberta sobrevive ao fim da sessão até o cliente fechar
    finally:
        for t in tasks:
            t.cancel()
        writer.close()


app.include_router(api)
