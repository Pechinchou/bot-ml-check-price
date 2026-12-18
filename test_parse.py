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
        "future_coupon_info": {"expiration_date": "2026-11-20T02:59Z"},
        "action": {"type": "link", "value": "https://lista.mercadolivre.com.br/_Container_1?coupon_campaign_id=1"}},
       {"campaign_id": "2", "code": "", "status": {"id": "ACTIVE"}, "activation_type": "EU_QUERO"}]
W = parse_wallet_page(_page({"activeCouponsData": {"pagination": {"page": 2, "total": 3}, "rawCoupons": RAW,
                                                   "totalCouponsQuantity": {"number": 85}}}))
assert W["page"] == 2 and W["total_pages"] == 3 and W["total_coupons"] == 85
assert parse_wallet_page(_page({"activeCouponsData": {"pagination": {"page": 1, "total": 3}, "rawCoupons": RAW,
                                                      "totalCouponsQuantity": 85}}))["total_coupons"] == 85  # número solto
assert W["coupons"] == [{"code": "SEMPREOFF", "campaign_id": "1", "status": "ACTIVE", "expiration_date": "2026-11-20T02:59Z",
                         "activation_type": "INPUT_CODE", "title": "18% OFF com SEMPREOFF",
                         "list_url": "https://lista.mercadolivre.com.br/_Container_1?coupon_campaign_id=1"},
                        {"code": "", "campaign_id": "2", "status": "ACTIVE", "expiration_date": None,
                         "activation_type": "EU_QUERO", "title": None, "list_url": None}]  # "Eu quero" entra pela campanha
# /cupons/filter traz "Todos" e "Meus cupons": vale a carteira
both = parse_wallet_page(_page({"filteredCouponsData": {"pagination": {"page": 1, "total": 110}, "rawCoupons": []},
                                "activeCouponsData": {"pagination": {"page": 1, "total": 3}, "rawCoupons": RAW}}))
assert both["total_pages"] == 3 and len(both["coupons"]) == 2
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
assert insert_outcome(None, "Inserir código Inserir") == "interrupted"  # sem resposta do input-code: o modal não é resposta
assert ledger_fresh({"at": 0, "outcome": "answered"}, 23 * 3600) and not ledger_fresh({"at": 0, "outcome": "answered"}, 25 * 3600)
assert not ledger_fresh({"at": 0, "outcome": "interrupted"}, 3601)
with tempfile.TemporaryDirectory() as d:
    f = Path(d) / "sub" / "ledger.json"
    assert load_ledger(f, 0) == {"account": None, "paused_until": 0.0, "strikes": 0, "codes": {}}  # sem arquivo: vazio
    L = load_ledger(f, 0)
    assert pause_after_block(L, 100) == 1800 and pause_after_block(L, 2000) == 3600 and L["paused_until"] == 5600
    L["codes"] = {"NOVO": {"at": 1000, "outcome": "answered", "msg": "ok"}, "VELHO": {"at": 0, "outcome": "interrupted", "msg": ""}}
    save_ledger(f, L)
    back = load_ledger(f, 4000)  # depois de um restart
    assert list(back["codes"]) == ["NOVO"] and back["strikes"] == 2 and back["paused_until"] == 5600
    f.write_text("{quebrado")
    assert load_ledger(f, 0)["codes"] == {}
import app as _app
_saved = dict(_app.ledger)
_app.LEDGER_FILE = Path(tempfile.mkdtemp()) / "ledger.json"
_app.ledger.update(account="111", paused_until=9e9, strikes=4, codes={"X": {"at": 0, "outcome": "answered", "msg": ""}})
_app.clear_account_caches()  # relogar (mesma conta ou não) não zera: a troca é vista pelo orguserid
assert _app.ledger["paused_until"] == 9e9 and _app.ledger["strikes"] == 4 and "X" in _app.ledger["codes"]
_app.ledger.clear(); _app.ledger.update(_saved)

from app import account_id, bind_ledger_account
assert account_id([{"name": "orguseridp", "value": "9"}, {"name": "orguserid", "value": "111"}]) == "111"
assert account_id([{"name": "orguseridp", "value": "9"}]) is None  # deslogado
L = {"account": "111", "paused_until": 9e9, "strikes": 3, "codes": {"X": {}}}
assert not bind_ledger_account(L, "111") and L["codes"] and L["strikes"] == 3  # mesma conta: nada muda
assert not bind_ledger_account(L, None) and L["codes"]  # sem cookie: não sabe a conta, não mexe
assert bind_ledger_account(L, "222") and L == {"account": "222", "paused_until": 0.0, "strikes": 0, "codes": {}}
L = {"account": None, "paused_until": 5.0, "strikes": 1, "codes": {"X": {}}}
assert bind_ledger_account(L, "111") and L["account"] == "111" and L["codes"] and L["strikes"] == 1  # legado: adota
print("ledger ok")

# carteira lida pela metade: código ausente não é digitado (pode estar na página que faltou)
class _Ctx:
    async def cookies(self):
        return [{"name": "orguserid", "value": "111"}]
_typed = []
async def _partial(force=False):
    return {}, False
async def _add(code):
    _typed.append(code)
    return "ok", 200
_orig = (_app.load_coupons, _app.add_coupon, _app.browser_ctx, _app.LEDGER_FILE, dict(_app.ledger))
_app.load_coupons, _app.add_coupon, _app.browser_ctx = _partial, _add, _Ctx()
_app.LEDGER_FILE = Path(tempfile.mkdtemp()) / "ledger.json"
_app.ledger.clear(); _app.ledger.update(account="111", paused_until=0.0, strikes=0, codes={})
c, msg = asyncio.run(_app.get_coupon("semprooff"))
assert c is None and "metade" in msg and _typed == [] and _app.ledger["codes"] == {}
_app.load_coupons, _app.add_coupon, _app.browser_ctx, _app.LEDGER_FILE = _orig[:4]
_app.ledger.clear(); _app.ledger.update(_orig[4])
print("carteira parcial ok")

# carteira paginada: o bot lê todas as páginas (27/11: 79 cupons em 3; só a 1ª fazia redigitar os outros)
from app import WALLET_MAX_PAGES, wallet_total_pages
assert wallet_total_pages(_page({"activeCouponsData": {"pagination": {"page": 1, "total": 3}, "rawCoupons": RAW}})) == 3
assert wallet_total_pages("<html>sem paginação</html>") == 1
assert wallet_total_pages('<html>{"pagination":{"page":1,"total":3}}</html>') == 3  # sem _n.ctx.r: regex da paginação
assert wallet_total_pages(_page({"activeCouponsData": {"pagination": {"page": 1, "total": 3}, "rawCoupons": RAW,
                                                       "totalCouponsQuantity": "85"}})) == 3
# o total real (12 páginas = 336 cupons, 18/12): o teto corta na leitura e marca a carteira como incompleta
assert wallet_total_pages(_page({"activeCouponsData": {"pagination": {"page": 1, "total": 12}, "rawCoupons": RAW}})) == 12
assert WALLET_MAX_PAGES >= 12
print("carteira paginada ok")

# --- listas de ofertas (/deals/page) ---
from app import coupon_campaign_id, deal_from_card, deals_url_allowed, page_coupons, parse_deals_page
assert deals_url_allowed("https://www.mercadolivre.com.br/ofertas?container_id=MLB1599405-1&page=2")
assert deals_url_allowed("https://lista.mercadolivre.com.br/_Container_aff-list-7?coupon_campaign_id=13521463")
assert not deals_url_allowed("https://www.mercadolivre.com.br/p/MLB1") and not deals_url_allowed("http://lista.mercadolivre.com.br/x")
assert not deals_url_allowed("https://lista.mercadolivre.com.br.evil.com/x") and not deals_url_allowed("https://evil.com/ofertas")
assert coupon_campaign_id("https://lista.mercadolivre.com.br/_Container_x?coupon_campaign_id=42") == "42"
assert coupon_campaign_id("https://www.mercadolivre.com.br/ofertas") is None
CARD = {"metadata": {"id": "MLB7699928336", "product_id": "MLB63335606", "url": "www.mercadolivre.com.br/celular/p/MLB63335606#x=1",
                     "tracks": {"price": {"price": 1011.12}}},
        "pictures": {"pictures": [{"id": "864503-MLA118251143201_092026"}]},
        "components": [{"type": "title", "title": {"text": " Celular Samsung "}},
                       {"type": "price", "price": {"current_price": {"value": 1011}, "discount_pct": 45,
                                                   "price_labels": [{"values": [{"key": "previous_price", "price": {"value": 1855.71}}]}],
                                                   "discount_complement": {"values": [{"label": {"text": "no Pix com Cupom"}}]}}},
                       {"type": "promotions", "promotions": [{"type": "coupon", "text": "20% OFF com Cupom"}]}]}
D = deal_from_card(CARD)
assert D == {"id": "MLB7699928336", "product_id": "MLB63335606", "url": "https://www.mercadolivre.com.br/celular/p/MLB63335606",
             "title": "Celular Samsung", "price": 1011.12, "old_price": 1855.71, "discount_pct": 45,
             "image_url": "https://http2.mlstatic.com/D_NQ_NP_2X_864503-MLA118251143201_092026-F.webp",
             "price_note": "no Pix com Cupom", "promotions": ["20% OFF com Cupom"], "coupon_price": None,
             "rating": None, "sold": None}  # centavos do tracks, não o 1011 arredondado
assert deal_from_card({**CARD, "metadata": {"id": "x"}}) is None  # sem MLB: banner/anúncio quebrado
def _demand(alt):
    deal = deal_from_card({**CARD, "components": CARD["components"] + [
        {"type": "review_compacted", "review_compacted": {"alt_text": alt}}]})
    return deal["rating"], deal["sold"]
assert _demand("Classificação 4.8 de 5 estrelas. Mais de 50mil produtos vendidos.") == (4.8, 50_000)
assert _demand("Classificação 4.9 de 5 estrelas. Mais de 1000 produtos vendidos.") == (4.9, 1000)
assert _demand("Classificação 4.9 de 5 estrelas. Mais de 1M produtos vendidos.") == (4.9, 1_000_000)
assert _demand("Mais de 5 produtos vendidos.") == (None, 5) and _demand("") == (None, None)
AD = deal_from_card({**CARD, "metadata": {**CARD["metadata"], "id": "MLB7876234266",
                                           "url": "click1.mercadolivre.com.br/mclics/clicks/external/MLB/count#x=1"}})
assert AD["url"] == "https://produto.mercadolivre.com.br/MLB-7876234266"  # patrocinado: rastreador vira link do anúncio
OFFERS = parse_deals_page(_page({"data": {"items": [{"card": CARD}], "paging": {"limit": 48, "offset": 0, "total": 374},
                                          "selectors": [{"filter": {"promotion_type": "lightning", "container_id": "MLB1599405-1"},
                                                         "name": "Ofertas relâmpago"}],
                                          "availableFilters": [{"id": "price", "name": "Preço", "values": [{"id": "*-1000.0"}]},
                                                               {"id": "shipping_cost", "name": "Custo de envio",
                                                                "values": [{"id": "free", "name": "Grátis"}]}]}}))
assert OFFERS["kind"] == "offers" and len(OFFERS["items"]) == 1 and OFFERS["total"] == 374 and OFFERS["has_next"]
assert OFFERS["tabs"] == [{"id": "container_id=MLB1599405-1&promotion_type=lightning", "label": "Ofertas relâmpago"}]
assert OFFERS["filter_groups"] == [{"id": "shipping_cost", "label": "Custo de envio", "values": [{"id": "free", "label": "Grátis"}]}]
LAST = parse_deals_page(_page({"data": {"items": [{"card": CARD}], "paging": {"limit": 48, "offset": 336, "total": 374}}}))
assert not LAST["has_next"]
LIST = parse_deals_page(_page({"initialState": {"results": [{"polycard": CARD}],
                                                "pagination": {"next_page": {"url": "https://lista.mercadolivre.com.br/x_Desde_49"}}}}))
assert LIST["kind"] == "list" and LIST["has_next"] and LIST["tabs"] == [] and LIST["total"] is None
assert not parse_deals_page(_page({"initialState": {"results": [{"polycard": CARD}], "pagination": {}}}))["has_next"]
for broken in ("<html>captcha</html>", _page({"data": {"semItems": []}}), "_n.ctx.r={quebrado"):
    try:
        parse_deals_page(broken)
        raise AssertionError("página ilegível não pode virar lista vazia")
    except ValueError:
        pass
print("deals ok")

# --- cupom já aplicado na página do produto ("com Cupom") ---
BENEFITS = ('x"benefits":{"original_price":{"value":135.68},"discounted_product_price":{"value":89.99},'
            '"final_price":{"value":87.99},"coupons":[{"id":"15082078","source":"seller_coupon","status":"applied",'
            '"label":"Cupom da loja","base_price":{"value":89.99},"partial_price":{"value":87.99},'
            '"discount":{"mode":"fixed","value":2,"applied_amount":{"value":2}}},'
            '{"id":"14939366","status":"not_applicable","label":"Compre R$ 399 e ganhe R$ 40 OFF",'
            '"base_price":{"value":87.99},"discount":{"applied_amount":{"value":0}}}]},"y":1')
assert page_coupons(BENEFITS) == [{"campaign_id": "15082078", "label": "Cupom da loja", "source": "seller_coupon",
                                   "price_before": 89.99, "price_after": 87.99, "amount": 2.0}]
assert page_coupons("sem benefits") == [] and page_coupons('"benefits":{"original_price":{') == []
print("cupom da página ok")

from app import coupon_list_url
LIST = "https://lista.mercadolivre.com.br/_Container_14511306-346531003?coupon_campaign_id=14511306"
assert coupon_list_url({"type": "link", "value": LIST}) == LIST
assert coupon_list_url({"type": "link", "value": "https://www.mercadolivre.com.br/ofertas?coupon_campaign_id=1&item_ids=MLB1#origin=coupons"}) \
    == "https://www.mercadolivre.com.br/ofertas?coupon_campaign_id=1&item_ids=MLB1"
assert coupon_list_url({"type": "button", "value": LIST}) is None
assert coupon_list_url({"type": "link", "value": "https://lista.mercadolivre.com.br/_Container_1"}) is None  # sem campanha
assert coupon_list_url({"type": "link", "value": "https://evil.com/?coupon_campaign_id=1"}) is None
assert coupon_list_url(None) is None
from app import attach_list_urls
_found = {"SEMPREOFF": {"code": "SEMPREOFF"}}
attach_list_urls(_found, _page({"activeCouponsData": {"pagination": {"page": 1, "total": 1}, "rawCoupons": RAW}}))
assert _found["SEMPREOFF"]["list_url"] == "https://lista.mercadolivre.com.br/_Container_1?coupon_campaign_id=1"
assert _found["#2"]["code"] == "" and _found["#2"]["campaign_id"] == "2"  # "Eu quero": só pela lista de "Meus cupons"
_kit = {"campaign_id": "3", "code": "", "status": {"id": "ACTIVE"}, "activation_type": "EU_QUERO",
        "title": {"text": "15% OFF Kits Presenteáveis"}, "action": {"type": "link", "value": LIST}}
_found = {}
attach_list_urls(_found, _page({"filteredCouponsData": {"pagination": {"page": 1, "total": 1}, "rawCoupons": [_kit]},
                                "activeCouponsData": {"pagination": {"page": 1, "total": 1}, "rawCoupons": []}}))
assert _found == {}  # "Todos" sem ativar não é da conta
_found = {}
attach_list_urls(_found, _page({"activeCouponsData": {"pagination": {"page": 1, "total": 1}, "rawCoupons": [_kit]}}))
assert _found["#3"]["title"] == "15% OFF Kits Presenteáveis" and _found["#3"]["list_url"] == LIST
print("lista do cupom ok")

from datetime import datetime, timezone
from app import coupon_validity
_now = datetime(2026, 12, 18, 12, tzinfo=timezone.utc).timestamp()
assert coupon_validity({"status_id": "ACTIVE", "expiration_date": "2026-12-19T02:59:00Z"}, _now) is None
assert coupon_validity({"status_id": "ACTIVE", "expiration_date": "2026-12-18T02:59:00Z"}, _now) == "expired"
assert coupon_validity({"status_id": "INACTIVE", "expiration_date": "2026-12-19T02:59:00Z"}, _now) == "inactive"
assert coupon_validity({"code": "X"}, _now) is None  # sem dado: não barra
assert coupon_validity({"expiration_date": "lixo"}, _now) is None
print("validade do cupom ok")

from app import insert_wait, INSERT_MIN_GAP_S
assert insert_wait({"codes": {}}, 1000) == 0
assert insert_wait({"codes": {"A": {"at": 1000}}}, 1010) == INSERT_MIN_GAP_S - 10
assert insert_wait({"codes": {"A": {"at": 1000}, "B": {"at": 900}}}, 1000 + INSERT_MIN_GAP_S + 1) == 0
print("intervalo entre códigos ok")

from app import card_coupon_price, promotion_text
_COUPON = {"type": "coupon", "text": "{1} com Cupom", "values": [{"key": "1", "type": "price", "price": {"value": 153.0}}]}
_PROMOS = {"type": "promotions", "promotions": [_COUPON]}
assert card_coupon_price([_PROMOS], 164.25) == 153.0
assert card_coupon_price([_PROMOS], 150.0) is None  # não abaixa: fora
assert card_coupon_price([{"type": "promotions", "promotions": [{"type": "discount", "text": "x"}]}], 164.25) is None
_LABEL = {"type": "poly_label", "poly_label": {"text": "{price} com Cupom",
          "values": [{"key": "price", "type": "price", "price": {"value": 420}}]}}
assert card_coupon_price([_LABEL], 526.15) == 420
assert card_coupon_price([{"type": "label", "label": {"text": "R$ 1.420,50 com Cupom"}}], 1526.15) == 1420.5
# "com Cupom" no próprio preço: o preço já vem com o cupom
assert card_coupon_price([{"type": "price", "price": {"unit_description": {"text": "com Cupom"},
                                                       "current_price": {"value": 29.9}}}], 69.0) is None
assert promotion_text(_COUPON) == "R$ 153,00 com Cupom"
print("cupom de aplicar no card ok")
