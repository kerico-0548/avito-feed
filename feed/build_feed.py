"""Собирает feed/avito.xml для Автозагрузки Авито.

Список объявлений: feed/ads.json (id, direction, city, необязательно title, price,
text_file для отдельного текста относительно ads/<direction>/,
avito_id для привязки уже существующего объявления, date_begin в формате ГГГГ-ММ-ДД,
price_list [[ServiceName, ServiceTitle, цена, "Да"/"Нет", ServicePriceType], ...],
promo {"bid", "daily_limit"} для ручной цены продвижения (можно задать на всё направление
в directions.json).
Чтобы снять объявление и сохранить его историю: avito_id и date_begin в далёком будущем.
Параметры категорий Авито по направлениям: feed/directions.json.
Заголовок и цена по умолчанию: первые строки ads/<direction>/price.md
(«Заголовок на Авито:», «Цена в объявлении:»).
Текст объявления: ads/<direction>/text.md, фото: ads/<direction>/photos/ (по имени, не больше 10).

ВАЖНО: в режиме загрузки по ссылке Авито снимает объявление, которого нет в фиде.
Удалять строку из ads.json можно только если объявление действительно нужно снять.
Id объявления менять нельзя, иначе Авито создаст новое.
"""
import html
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW = "https://raw.githubusercontent.com/kerico-0548/avito-feed/main/"
MAX_DESC = 7500


def md_to_html(text):
    lines = text.splitlines()
    if lines and lines[0].startswith("# "):
        lines = lines[1:]
    paras, cur = [], []
    for line in lines:
        line = line.rstrip()
        if line.strip() in ("", "---"):
            if cur:
                paras.append(cur)
                cur = []
            continue
        cur.append(line)
    if cur:
        paras.append(cur)

    def fmt(s):
        s = html.escape(s.strip().lstrip("#").strip())
        return re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)

    return "".join("<p>" + "<br>".join(fmt(x) for x in p) + "</p>" for p in paras)


def read_price_md(path):
    text = path.read_text(encoding="utf-8")
    title = re.search(r"^Заголовок на Авито:\s*(.+)$", text, re.M)
    price = re.search(r"^Цена в объявлении:\s*([\d\s]+)", text, re.M)
    return (title.group(1).strip() if title else None,
            int(re.sub(r"\s", "", price.group(1))) if price else None)


def place_key(value):
    name = str(value).casefold().replace("ё", "е").strip()
    name = re.sub(r"^(?:город\s+|г\.\s*|респ\.\s*|республика\s+)", "", name)
    name = re.sub(r"\s+(?:республика|респ\.?)$", "", name)
    return re.sub(r"[\s.‐‑–—-]+", "", name)


def excluded_location(ad, policy):
    """Проверять и регион нового города, и прежние записи без поля region."""
    parts = {place_key(s) for s in ad["city"].split(",")}
    parts.update(place_key(ad.get(k, "")) for k in ("region", "region_code"))
    for rule in policy.get("excluded_regions", []):
        names = [rule["region"], *rule["aliases"], *rule["cities"]]
        if any(place_key(name) in parts for name in names):
            return True
    return False


def main():
    directions = json.loads((ROOT / "feed/directions.json").read_text(encoding="utf-8"))
    ads = json.loads((ROOT / "feed/ads.json").read_text(encoding="utf-8"))
    errors, seen, out = [], set(), []

    policy_path = ROOT / "feed/placement-policy.json"
    policy = json.loads(policy_path.read_text(encoding="utf-8")) if policy_path.exists() else {}
    excluded_pairs = {(x["direction"], x["city"]) for x in policy.get("permanent_exclusions", [])}
    for ad in ads:
        if ad.get("exclude_from_feed") or excluded_location(ad, policy):
            continue
        aid, d = ad["id"], ad["direction"]
        # Retain history while preventing publication even under a new ID.
        if ad.get("permanently_excluded") or (d, ad["city"]) in excluded_pairs:
            ad = dict(ad, date_begin="2030-01-01")
        if aid in seen:
            errors.append(f"{aid}: повтор Id")
        seen.add(aid)
        if d not in directions:
            errors.append(f"{aid}: нет направления {d}")
            continue
        cfg = directions[d]
        title, price = read_price_md(ROOT / "ads" / d / "price.md")
        title, price = ad.get("title", title), ad.get("price", price)
        if not title or not price:
            errors.append(f"{aid}: нет заголовка или цены в price.md")
            continue
        direction_path = (ROOT / "ads" / d).resolve()
        text_path = (direction_path / ad.get("text_file", "text.md")).resolve()
        if not text_path.is_relative_to(direction_path):
            errors.append(f"{aid}: text_file должен находиться в ads/{d}/")
            continue
        if not text_path.exists():
            errors.append(f"{aid}: нет {text_path.relative_to(ROOT)}")
            continue
        desc = md_to_html(text_path.read_text(encoding="utf-8"))
        if len(desc) > MAX_DESC:
            errors.append(f"{aid}: описание {len(desc)} символов, лимит {MAX_DESC}")
        photo_files = (p for p in (ROOT / "ads" / d / "photos").glob("*")
                       if p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg"))
        if d == "tutoring":
            # Mixed names such as 01, 2, ..., 08, 09, 10 must retain numeric order.
            photos = sorted(photo_files, key=lambda p: (int(p.stem), p.name)
                            if p.stem.isdigit() else (sys.maxsize, p.name))[:10]
        else:
            photos = sorted(photo_files)[:10]
        if not photos:
            errors.append(f"{aid}: нет фото")

        fields = {"Id": aid, **ad.get("category_fields", cfg["fields"]),
                  "Title": title,
                  "Price": str(price),
                  "Address": ad.get("address", ad["city"]),
                  "ContactMethod": "В сообщениях"}
        if "avito_id" in ad:
            fields["AvitoId"] = ad["avito_id"]
        if "date_begin" in ad:
            fields["DateBegin"] = ad["date_begin"]
        x = "  <Ad>\n"
        for k, v in fields.items():
            if isinstance(v, list):
                opts = "".join(f"<Option>{html.escape(str(o))}</Option>" for o in v)
                x += f"    <{k}>{opts}</{k}>\n"
            else:
                x += f"    <{k}>{html.escape(str(v))}</{k}>\n"
        price_list = ad.get("price_list", cfg.get("price_list"))
        if price_list:
            x += "    <PriceList>\n"
            for name, title, price, starting, ptype in price_list:
                x += ("      <Service>"
                      f"<ServiceName>{html.escape(name)}</ServiceName>"
                      f"<ServiceTitle>{html.escape(title)}</ServiceTitle>"
                      f"<ServicePrice>{price}</ServicePrice>"
                      f"<ServiceStartingPrice>{starting}</ServiceStartingPrice>"
                      f"<ServicePriceType>{html.escape(ptype)}</ServicePriceType>"
                      "</Service>\n")
            x += "    </PriceList>\n"
        promo = ad.get("promo", cfg.get("promo"))
        if promo:
            x += ("    <Promo>Manual</Promo>\n    <PromoManualOptions><Item>"
                  f"<Bid>{promo['bid']}</Bid><DailyLimit>{promo['daily_limit']}</DailyLimit>"
                  "</Item></PromoManualOptions>\n")
        x += f"    <Description><![CDATA[{desc}]]></Description>\n    <Images>\n"
        for p in photos:
            photo_url = RAW + p.relative_to(ROOT).as_posix()
            if d == "tutoring":
                # Avito caches images by URL; a content version forces a fresh import.
                photo_url += "?v=" + hashlib.sha256(p.read_bytes()).hexdigest()[:16]
            x += f'      <Image url="{photo_url}"/>\n'
        x += "    </Images>\n  </Ad>\n"
        out.append(x)

    if errors:
        sys.exit("Ошибки:\n" + "\n".join(errors))
    xml = ('<?xml version="1.0" encoding="UTF-8"?>\n<Ads formatVersion="3" target="Avito.ru">\n'
           + "".join(out) + "</Ads>\n")
    (ROOT / "feed/avito.xml").write_text(xml, encoding="utf-8")
    print(f"Готово: {len(out)} объявлений в feed/avito.xml")


if __name__ == "__main__":
    main()
