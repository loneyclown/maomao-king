"""Inspect the refreshed game shop and buy only configured offers."""
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
import json
import re
import threading

from .chat.native import SnapshotChanged
from .garden import GardenReader, choose, observe, open_system, require_page
from .menu_pointer import MenuReader
from .windows.desktop import Changed


REFRESH_NOTICE = '新一期商品已重新整理，請前往檢視！'
ITEMS = ('永遠不熄滅的火焰', '星彩卷軸自選')
SHOP = '本週期商品'
CURRENCIES = {'點券':'点券', '點卷':'点券', '点券':'点券', '点卷':'点券',
              '金幣':'金币', '金币':'金币', '餘額':'余额', '余额':'余额', '現金':'现金', '现金':'现金'}
MONEY = r'[0-9]+(?:\.[0-9]+)?[萬万億亿]?'
CURRENCY = rf'(?P<currency>{"|".join(CURRENCIES)})'
CHARGE = rf'(?P<amount>{MONEY})\s*{CURRENCY}'
PRICE = re.compile(rf'現價:\s*{CHARGE}\s*\(持有:{MONEY}\)\s*限購剩餘<(?P<remaining>[0-9]+)>份')
PRODUCT = re.compile(r'購買\s*(.+?)\s*<([0-9]+)個>(.*)')
PRICE_RANGE = re.compile(rf'\s*區間:\(({MONEY})~({MONEY})\)\s*{CURRENCY}\s*')


def next_refresh(now, last_refresh):
    interval = timedelta(hours=4)
    boundary = last_refresh or now.replace(hour=(now.hour // 4) * 4)
    boundary = boundary.replace(minute=0, second=0, microsecond=0)
    return boundary + ((now - boundary) // interval + 1) * interval


def defaults():
    return dict(version=1, items={name: dict(enabled=False, quantity=None, threshold=None) for name in ITEMS})


def valid_product_name(name):
    return isinstance(name, str) and name.isprintable() and name == name.strip()


def validate(document):
    if not isinstance(document, dict) or document.get('version') != 1 or not isinstance(document.get('items'), dict):
        raise ValueError('神秘商店配置格式无效')
    result = defaults()
    for name, rule in document['items'].items():
        if not valid_product_name(name):
            raise ValueError('配置含无效商品名')
        if not isinstance(rule, dict) or type(rule.get('enabled')) is not bool:
            raise ValueError(f'「{name}」的勾选状态无效')
        quantity, threshold = rule.get('quantity'), rule.get('threshold')
        if quantity is not None and (type(quantity) is not int or not 1 <= quantity <= 9007199254740991):
            raise ValueError(f'「{name}」的购买份数须为正整数')
        if threshold is not None and (type(threshold) is not int or not 0 <= threshold <= 100):
            raise ValueError(f'「{name}」的价格阈值须为 0–100 的整数')
        result['items'][name] = dict(enabled=rule['enabled'], quantity=quantity, threshold=threshold)
    return result


def amount(text):
    factor = {'萬': 10_000, '万': 10_000, '億': 100_000_000, '亿': 100_000_000}.get(text[-1])
    value = Decimal(text[:-1]) * factor if factor else Decimal(text)
    if value != value.to_integral_value():
        raise Changed('价格精度未确认')
    return int(value)


@dataclass(frozen=True)
class Offer:
    number: int
    name: str
    pack: int
    low: int
    high: int
    price: int
    remaining: int
    currency: str

    def affordable(self, threshold):
        return threshold is None or (self.price - self.low) * 100 <= (self.high - self.low) * threshold


def product_rows(menu):
    if menu['dialog_type'] != 6 or SHOP not in menu['text']:
        raise Changed('请先在游戏里打开神秘商店商品列表')
    rows = menu['options']
    if not rows or rows[-1] != (99, '離開'):
        raise Changed('神秘商店列表的结束项未确认')
    products = []
    for number, label in rows[:-1]:
        product = PRODUCT.fullmatch(label)
        if not product or not product[1].strip():
            raise Changed('商品名称未确认')
        name, pack, terms = product.groups()
        products.append((number, name.strip(), pack, terms))
    return products


def capture_names(game_exe):
    reader = MenuReader(game_exe, threading.Event())
    try:
        return product_keys(reader.read_menu())
    finally:
        reader.close()


def product_key(name, currency):
    return f'{name}｜{currency}'


def product_keys(menu):
    keys = []
    for _, name, _, terms in product_rows(menu):
        price_range = PRICE_RANGE.fullmatch(terms)
        keys.append(product_key(name, CURRENCIES[price_range['currency']]) if price_range else name)
    return tuple(dict.fromkeys(keys))


def read_product_list(path):
    with path.open('rb') as stream:
        raw = stream.read(1_000_001)
    if len(raw) > 1_000_000:
        raise ValueError('商品名单文件超过 1 MB')
    try:
        document = json.loads(raw.decode('utf-8-sig'))
    except ValueError as error:
        raise ValueError('请选择有效的神秘商店商品名单 JSON') from error
    if not isinstance(document, dict) or document.get('kind') != 'mystery-shop-products' or document.get('version') != 1:
        raise ValueError('此文件不是支持的神秘商店商品名单')
    products = document.get('products')
    if not isinstance(products, list) or not all(valid_product_name(name) for name in products):
        raise ValueError('商品名单含无效商品名')
    return products


def write_product_list(path, names):
    document = dict(kind='mystery-shop-products', version=1, products=list(names))
    path.write_text(json.dumps(document, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def append_products(store, names, *, revision=None):
    with store.lock:
        current = store.read()
        if revision is not None and current['revision'] != revision:
            raise ValueError('配置已变化，请先重新读取')
        items = current['document']['items']
        added = [name for name in dict.fromkeys(names) if name not in items]
        if added:
            items.update({name:dict(enabled=False,quantity=None,threshold=None) for name in added})
            current = store.save(current['document'], current['revision'])
        return dict(current, added=added)


def read_offers(state):
    products = product_rows(state['menu'])
    lines = [line.strip() for line in state['menu']['text'].splitlines()[1:] if line.strip()]
    if len(lines) != len(products):
        raise Changed('商品和价格行数量不一致')
    offers = {}
    for (number, name, pack, terms), line in zip(products, lines):
        price_range = PRICE_RANGE.fullmatch(terms)
        price = PRICE.fullmatch(line)
        if not price_range or not price:
            raise Changed('商品价格或限购格式未确认')
        currency = CURRENCIES[price['currency']]
        key = product_key(name, currency)
        if key in offers:
            raise Changed(f'「{name}」存在重复的{currency}报价')
        if CURRENCIES[price_range['currency']] != currency:
            raise Changed(f'「{name}」的价格区间和现价币种不一致')
        offer = Offer(number, name, int(pack), amount(price_range[1]), amount(price_range[2]),
                      amount(price['amount']), int(price['remaining']), currency)
        if offer.pack < 1 or not 0 < offer.low <= offer.price <= offer.high:
            raise Changed('商品份数无效或现价超出公布区间')
        offers[key] = offer
    return offers


def matches_charge(match, expected_amount, currency):
    return bool(match and CURRENCIES[match['currency']] == currency and amount(match['amount']) == expected_amount)


def buy(reader, state, offer, quantity, character):
    detail = require_page(choose(reader, state, offer.number, '購買' + offer.name), 4, '確認購買資訊：')
    lines = detail['menu']['text'].splitlines()
    price = re.search(rf'^當前單價為：{CHARGE}$', detail['menu']['text'], re.MULTILINE)
    numeric = detail.get('numeric', {})
    limit = numeric.get('maximum', 0)
    if (offer.name not in lines or f'<{offer.pack}個>' not in lines or not matches_charge(price, offer.price, offer.currency)
            or f'限購份數<{offer.remaining}>次' not in lines or numeric.get('minimum') != 1
            or not 1 <= limit <= offer.remaining):
        raise Changed(f'「{offer.name}」的币种、单价或限购已变化，未购买')
    if quantity is None:
        quantity = limit
    if quantity > limit:
        following = choose(reader, detail, 2, '停止对话')
        return (open_shop(reader, None) if following is None else require_page(following, 6, SHOP)), 0
    units = quantity * offer.pack
    total = quantity * offer.price
    confirm = require_page(choose(reader, detail, 1, '确认', quantity=quantity), 1, '是否確認花費')
    lines = confirm['menu']['text'].splitlines()
    price = re.fullmatch(rf'是否確認花費 {CHARGE}\s*購買', lines[0])
    if (not matches_charge(price, total, offer.currency) or offer.name not in lines or f'<{units}個？>' not in lines
            or reader.character_name() != character):
        raise Changed(f'「{offer.name}」的商品、数量、总价、币种或角色已变化，未购买')
    result = require_page(choose(reader, confirm, 6, '是'), 0, '【限時商店】')
    text = ''.join(result['menu']['text'].splitlines())
    purchase = re.fullmatch(rf'【限時商店】玩家 {re.escape(character)} 花費 {CHARGE} 購買了 {units} 個 {re.escape(offer.name)}！', text)
    if not matches_charge(purchase, total, offer.currency):
        raise Changed('购买结果未核实，已停止，不会重买')
    state = require_page(choose(reader, result, 1, '确认'), 6, SHOP)
    remaining = read_offers(state).get(product_key(offer.name, offer.currency))
    if (remaining.remaining if remaining else 0) != offer.remaining - quantity:
        raise Changed('购买后限购数量未核实，已停止，不会重买')
    return state, quantity


def close_shop(reader, state):
    reader.dismiss_list(state)
    if observe(reader, after=state['menu']) is not None:
        raise Changed('神秘商店对话未确认关闭')


def open_shop(reader, state):
    system = open_system(reader, state)
    mall = require_page(choose(reader, system, 16), 6, '購物商城')
    return require_page(choose(reader, mall, 15, '限時材料商'), 6, SHOP)


def run(game_exe, rules, process, stop, report, *, store):
    reader = GardenReader(game_exe, stop)
    try:
        if process is not None and reader.process_identity != process:
            raise Changed('收到刷新提示的游戏进程已更换')
        character = reader.character_name()

        def record_products(state):
            reader.checkpoint()
            added = append_products(store, product_keys(state['menu']))['added']
            if added:
                report('已追加新商品：' + '、'.join(added))

        state = observe(reader)
        if state is not None and SHOP in state['menu']['text']:
            record_products(state)
            close_shop(reader, state)
            state = None
        state = open_shop(reader, state)
        try:
            record_products(state)
            offers = read_offers(state)
        except Changed as error:
            options = state['menu']['options']
            if state['confirmable'] and options and options[-1] == (99, '離開'):
                try:
                    close_shop(reader, state)
                except (Changed, SnapshotChanged, TimeoutError) as closing:
                    raise Changed(f'{error}，关闭商品列表失败：{closing}') from error
            raise
        known_keys = set(rules) | offers.keys()
        report('本期商品：' + ('、'.join(f'{offer.name} {offer.price:,} {offer.currency}／份，剩 {offer.remaining} 份'
                                             for offer in offers.values()) or '无'))
        count = 0
        warned = set()
        for key in offers:
            offer = offers.get(key)
            if offer is None or offer.remaining == 0:
                continue
            name = offer.name
            rule = rules.get(key)
            if not rule or not rule['enabled']:
                legacy = rules.get(name)
                if not legacy or not legacy['enabled']:
                    continue
                if any(other != key and other.rpartition('｜')[0] == name for other in known_keys):
                    if name not in warned:
                        report(f'「{name}」有多个币种，请勾选具体币种，跳过未指定币种的规则')
                        warned.add(name)
                    continue
                rule = legacy
            if not offer.affordable(rule['threshold']):
                report(f'「{name}（{offer.currency}）」超过价格阈值，跳过')
                continue
            quantity = rule['quantity']
            if quantity is not None and quantity > offer.remaining:
                report(f'「{name}（{offer.currency}）」限购不足 {quantity} 份，跳过')
                continue
            state, bought = buy(reader, state, offer, quantity, character)
            record_products(state)
            offers = read_offers(state)
            known_keys.update(offers)
            if bought:
                report(f'已购买「{name}（{offer.currency}）」{bought} 份')
                count += bought
            else:
                report(f'「{name}（{offer.currency}）」允许数量不足，跳过')
        close_shop(reader, state)
        return f'神秘商店巡检完成，实购 {count} 份'
    finally:
        reader.close()
