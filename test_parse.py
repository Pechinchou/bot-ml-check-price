import tempfile
from pathlib import Path

from app import parse_coupons, coupon_failure, coupon_in_page, compare, discount, final_verdict, fresh, has_login_cookies, host_allowed, html_logged_in, is_login_url, parse_wallet_page, is_social_page, login_step, parse_price, parse_product_read, stored_fingerprint, safe_static_path, session_valid

assert parse_price("R$ 1.299,90") == 1299.9
assert parse_price("199,00") == 199.0
assert parse_price("1.299") == 1299.0
assert compare(179.9, 199.9) == "menor"
assert compare(210, 199.9) == "maior"
assert compare(199.9, 199.9) == "igual"
assert compare(73.92, 73.00) == "igual"  # centavos ignorados
assert compare(72.99, 73.00) == "menor"
C = {"min_amount": 79, "cap_amount": 50, "discount_type": "PERCENT", "discount_value": 10,
     "expiration_date": "2099-01-01T00:00:00Z"}
assert discount(100, C) == ("ok", 90.0)
assert discount(1000, C) == ("ok", 950.0)  # teto R$50
assert discount(53.9, C) == ("coupon_min_not_met", 53.9)
assert discount(100, {**C, "expiration_date": "2020-01-01T00:00:00Z"})[0] == "coupon_expired"
assert fresh(0, 599, 600) and not fresh(0, 601, 600)
assert host_allowed("https://www.mercadolivre.com.br/p/MLB1") and host_allowed("https://meli.la/abc")
assert not host_allowed("http://169.254.169.254/") and not host_allowed("https://evil.com/mercadolivre.com.br")
assert not host_allowed("https://mercadolivre.com.br.evil.com/") and not host_allowed("file:///etc/passwd")
assert final_verdict(73.92, 73, 60.0) == (73.92, True)  # vitrine já com cupom: não aplica de novo
assert final_verdict(100, 50, 90.0) == (90.0, False)
assert final_verdict(100, 50, None) == (100, False)
assert final_verdict(2675.2, 2674, 2475.2, in_page=True) == (2675.2, True)  # cupom já na página, R$ 1 de diferença
assert coupon_in_page("R$ 2.675,20 no Pix com Cupom", 2675.2, 2675.2) and coupon_in_page("", 2675.2, 2875.2)
assert not coupon_in_page("R$ 100", 100, 100)
assert parse_coupons('{"campaign_id":"1","code":"a","discount_type":"PERCENT"} x {"campaign_id":"2","code":"","discount_type":"FIXED"}') \
    .keys() == {"A"}  # código vazio ignorado
assert coupon_failure("Inserir Erro Confira se o cupom está correto") == "coupon_invalid"
assert coupon_failure("Este cupom já foi adicionado") == "coupon_unverified"
assert coupon_failure("O cupom esgotou. Há outros") == "coupon_sold_out"
assert coupon_failure("O cupom não está mais disponível.") == "coupon_expired"
with tempfile.TemporaryDirectory() as d:
    root = Path(d) / "novnc"; root.mkdir(); (root / "vnc.html").write_text("x"); (Path(d) / "segredo").write_text("s")
    assert safe_static_path(root, "vnc.html") and not safe_static_path(root, "../segredo")
    assert not safe_static_path(root, "nao-existe") and not safe_static_path(root, "/etc/passwd")
S = {"token": "abc", "status": "pending", "expires_at": 100}
assert session_valid(S, "abc", 99) and not session_valid(S, "abc", 101) and not session_valid(S, "xyz", 99)
assert not session_valid({**S, "status": "solved"}, "abc", 99) and not session_valid(None, "abc", 99)
assert is_login_url("https://www.mercadolivre.com.br/gz/account-verification?go=x") and is_login_url("https://www.mercadolivre.com/jms/mlb/lgz/login")
assert not is_login_url("https://www.mercadolivre.com.br/natura-homem/p/MLB45871745") and not is_login_url("https://www.mercadolivre.com.br/captcha/wall/x")
assert has_login_cookies([{"name": "ssid"}, {"name": "orguserid"}, {"name": "ftid"}])
assert not has_login_cookies([{"name": "ftid"}, {"name": "orguseridp"}, {"name": "_d2id"}])  # deslogado
assert html_logged_in('<a class="nav-header-user-myml">Leo</a>') and not html_logged_in('<a data-link-id="login">Entre</a>')
# nomes reais de uma conta logada (perfil de verdade) e de uma deslogada
assert has_login_cookies([{"name": n} for n in ("ftid", "dsid", "edsid", "nonce_sso", "orgnickp", "orguserid", "orguseridp", "ssid")])
# login_step: começa deslogado -> termina quando o menu aparece; com force começa logado -> precisa ver o logout antes
assert login_step(True, False) == (True, False) and login_step(True, True) == (True, True)
assert login_step(False, True) == (False, False)  # force: menu de antes do logout não conta
assert login_step(False, False) == (True, False) and login_step(*login_step(False, False)[:1], True) == (True, True)
# leitura do produto numa chamada: meta vence; sem meta usa o visível; item_id mais citado; loyalty padrão 0
assert parse_product_read({"meta": "73.9", "fraction": "74", "cents": "90", "area": "R$ 74", "ids": ["MLB1", "MLB2", "MLB2"], "loyalty": "3"}) \
    == (73.9, 74.9, "R$ 74", "MLB2", "3")
assert parse_product_read({"meta": None, "fraction": "1.299", "cents": None, "ids": []}) == (1299.0, 1299.0, "", None, "0")
assert parse_product_read({"meta": None, "fraction": None, "cents": None})[0] is None
# impressão digital: gera uma vez, reaproveita, e regera se a versão do Camoufox mudar
with tempfile.TemporaryDirectory() as d:
    f, calls = Path(d) / "sub" / "fingerprint.json", []
    mk = lambda: calls.append(1) or {"n": len(calls)}
    assert stored_fingerprint(f, "0.5.8", mk) == {"n": 1} and stored_fingerprint(f, "0.5.8", mk) == {"n": 1}
    assert stored_fingerprint(f, "0.6.0", mk) == {"n": 2}
    f.write_text("lixo")
    assert stored_fingerprint(f, "0.6.0", mk) == {"n": 3}
assert is_social_page("https://www.mercadolivre.com.br/social/promotop?matt_word=x")
assert not is_social_page("https://www.mercadolivre.com.br/panela/p/MLB68935558?source=affiliate-profile")
print("ok")

# --- fila, prazo e cache ---
import asyncio
import time as _t

from app import bounded_from_start, norm_url, store_cache, store_locks, sweep_caches

assert norm_url("https://x.mercadolivre.com.br/p/MLB1?matt_word=a&wid=MLB2&utm_source=z#frag") == "https://x.mercadolivre.com.br/p/MLB1?wid=MLB2"
assert norm_url(" https://meli.la/abc ") == "https://meli.la/abc"
store_cache["old"], store_cache["new"] = (_t.time() - 99999, {}), (_t.time(), {})
store_locks["idle"]
sweep_caches(_t.time())
assert "old" not in store_cache and "new" in store_cache and "idle" not in store_locks
store_cache.clear()


async def _deadline():
    async def slow_queue(started):  # 0,3s "na fila" + 0,1s de leitura: prazo 0,2s só conta a leitura
        await asyncio.sleep(0.3)
        started.set()
        await asyncio.sleep(0.1)
        return "ok"

    async def slow_read(started):
        started.set()
        await asyncio.sleep(1)

    assert await bounded_from_start(slow_queue, 0.2) == "ok"
    try:
        await bounded_from_start(slow_read, 0.2)
        raise AssertionError("devia estourar")
    except asyncio.TimeoutError:
        pass


asyncio.run(_deadline())

import json as _json
def _page(props: dict) -> str:
    ctx = {"appProps": {"pageProps": props}}
    return f'<script id="__NORDIC_RENDERING_CTX__">_n.ctx.r={_json.dumps(ctx)};</script>'
RAW = [{"campaign_id": "1", "code": "SEMPREOFF", "status": {"id": "ACTIVE"}, "activation_type": "INPUT_CODE",
        "title": {"text": "18% OFF com SEMPREOFF"}, "expiration_date": {"text": "Vence 20 de novembro"},  # selo, não a data
        "future_coupon_info": {"expiration_date": "2026-11-20T02:59Z"}},
       {"campaign_id": "2", "code": "", "status": {"id": "ACTIVE"}, "activation_type": "EU_QUERO"}]
W = parse_wallet_page(_page({"activeCouponsData": {"pagination": {"page": 2, "total": 3}, "rawCoupons": RAW,
                                                   "totalCouponsQuantity": {"number": 85}}}))
assert W["page"] == 2 and W["total_pages"] == 3 and W["total_coupons"] == 85
assert W["coupons"] == [{"code": "SEMPREOFF", "campaign_id": "1", "status": "ACTIVE", "expiration_date": "2026-11-20T02:59Z",
                         "activation_type": "INPUT_CODE", "title": "18% OFF com SEMPREOFF"}]  # "Eu quero" sem código fica fora
# /cupons/filter traz "Todos" e "Meus cupons": vale a carteira
both = parse_wallet_page(_page({"filteredCouponsData": {"pagination": {"page": 1, "total": 110}, "rawCoupons": []},
                                "activeCouponsData": {"pagination": {"page": 1, "total": 3}, "rawCoupons": RAW}}))
assert both["total_pages"] == 3 and len(both["coupons"]) == 1
camel = parse_wallet_page(_page({"activeCouponsData": {"pagination": {"page": 1, "total": 1}, "coupons": [
    {"campaignId": "9", "code": "PECHINCHA", "status": {"id": "ACTIVE"}, "expirationDate": {"text": "Vence 1 de janeiro"},
     "futureCouponInfo": {"expiration_date": "2027-01-01T02:59Z"}}]}}))
assert camel["coupons"][0]["campaign_id"] == "9" and camel["coupons"][0]["expiration_date"] == "2027-01-01T02:59Z"
for broken in ("<html>sem dados</html>", _page({"outra": {}}), "_n.ctx.r={quebrado",
               _page({"activeCouponsData": {"rawCoupons": RAW}}),  # sem pagination
               _page({"activeCouponsData": {"pagination": None, "rawCoupons": RAW}}),
               _page({"activeCouponsData": {"pagination": {"page": 1, "total": 3}}})):  # sem array de cupons
    try:
        parse_wallet_page(broken)
        raise AssertionError("página ilegível não pode virar carteira vazia")
    except ValueError:
        pass

# registro de cupons digitados: cada código uma vez, 403 pausa e alonga a pausa
from app import insert_outcome, ledger_fresh, load_ledger, pause_after_block, save_ledger
assert insert_outcome(403, "") == "blocked" and insert_outcome(429, "x") == "blocked"
assert insert_outcome(200, "O cupom esgotou.") == "answered" and insert_outcome(None, "") == "interrupted"
assert ledger_fresh({"at": 0, "outcome": "answered"}, 23 * 3600) and not ledger_fresh({"at": 0, "outcome": "answered"}, 25 * 3600)
assert not ledger_fresh({"at": 0, "outcome": "interrupted"}, 3601)
with tempfile.TemporaryDirectory() as d:
    f = Path(d) / "sub" / "ledger.json"
    assert load_ledger(f, 0) == {"paused_until": 0.0, "strikes": 0, "codes": {}}  # sem arquivo: vazio
    L = load_ledger(f, 0)
    assert pause_after_block(L, 100) == 1800 and pause_after_block(L, 2000) == 3600 and L["paused_until"] == 5600
    L["codes"] = {"NOVO": {"at": 1000, "outcome": "answered", "msg": "ok"}, "VELHO": {"at": 0, "outcome": "interrupted", "msg": ""}}
    save_ledger(f, L)
    back = load_ledger(f, 4000)  # depois de um restart
    assert list(back["codes"]) == ["NOVO"] and back["strikes"] == 2 and back["paused_until"] == 5600
    f.write_text("{quebrado")
    assert load_ledger(f, 0)["codes"] == {}
print("ledger ok")

# carteira paginada: o bot lê todas as páginas (27/11: 79 cupons em 3; só a 1ª fazia redigitar os outros)
from app import WALLET_MAX_PAGES, wallet_total_pages
assert wallet_total_pages(_page({"activeCouponsData": {"pagination": {"page": 1, "total": 3}, "rawCoupons": RAW}})) == 3
assert wallet_total_pages("<html>sem paginação</html>") == 1
assert wallet_total_pages(_page({"activeCouponsData": {"pagination": {"page": 1, "total": 500}, "rawCoupons": RAW}})) == WALLET_MAX_PAGES
print("carteira paginada ok")
