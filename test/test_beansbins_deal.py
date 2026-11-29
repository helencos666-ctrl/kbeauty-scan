"""BEANSBINS 明洞 Savoy 店：到店优惠、粉丝休息点、横幅广告。
python test/test_beansbins_deal.py
"""
import json, os, re

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
ok = fail = 0

def check(name, cond, info=""):
    global ok, fail
    if cond:
        ok += 1
        print("PASS", name)
    else:
        fail += 1
        print("FAIL", name, str(info)[:400])

def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()

food = json.loads(read("static", "food.json"))
item = next(i for i in food["items"] if i["id"] == "beansbins-myeongdong")
html = read("static", "food.html")
index = read("static", "index.html")
shops = read("static", "shops.html")
sw = read("static", "sw.js")
promo = json.loads(read("static", "opening-promos.json"))
coupon = os.path.join(ROOT, "static", "food-photos", "beansbins-myeongdong-coupon.jpg")
ad5 = os.path.join(ROOT, "static", "home-ads", "ad-5.jpg")
banner = os.path.join(ROOT, "static", "food-banners", "beansbins-food-21x9.jpg")
banner2 = os.path.join(ROOT, "static", "food-banners", "beansbins-food-21x9@2x.jpg")
blob = json.dumps(item, ensure_ascii=False)

check("美食页有明洞 Savoy 店条目", "사보이호텔점" in item["name_ko"] and "BEANSBINS" in item["name_zh"])
check("地址为萨沃伊酒店 2 层", "명동8나길 10" in item["address"] and "사보이호텔 2층" in item["address"])
check("电话与券面一致", item.get("phone") == "02-3789-7023")
check("营业时间含 08:00–23:00 并以店内为准", "08:00–23:00" in item["hours"] and "以店内当日公示为准" in item["hours"])
check("优惠标题为专门为旅韩游客准备的福利", item.get("offer_title") == "专门为旅韩游客准备的福利")
check("优惠为购买制作饮品送美式", "制作饮品" in item["offer"] and "美式" in item["offer"] and "아메리카노" in item["offer"])
check("优惠规则：每人限用1张、不可兑现、不可叠加", "每人限用 1 张" in item["offer"] and "不可兑换现金" in item["offer"] and "不可与其他优惠叠加" in item["offer"])
check("有效期只写长期有效", "长期有效" in item["offer"] and item["offer"].count("长期有效") >= 1)
check("不写已取消的 prettyskin 口令", "prettyskin" not in blob.lower() and "PrettySkin" not in blob)
check("优惠券图片存在", os.path.isfile(coupon) and os.path.getsize(coupon) > 10000)
check("条目引用优惠券图片", item.get("coupon", "").endswith("beansbins-myeongdong-coupon.jpg"))
check("粉丝休息点标记与徽章", item.get("rest_spot") is True and item.get("rest_badge") == "旅韩助手粉丝免费休息点")
check("介绍写明可不消费休息", "不买东西也可以坐" in item["desc"] and "休息空间" in item["desc"])
check("未用生成假店景替换已有实拍", all("beansbins-myeongdong-" in p for p in item["photos"]))
check("美食页会渲染优惠标题、休息徽章和优惠券",
      "offer-title" in html and "offer-block" in html and "fan_rest" in html and "class=\"coupon\"" in html
      and "旅韩助手粉丝免费休息点" in html)
check("开业活动弹层不再重复上架该券", "beansbins-11" not in {i["id"] for i in promo["items"]})
check("首页横幅广告图存在", os.path.isfile(ad5) and os.path.getsize(ad5) > 10000)
check("首页轮播链到店铺并含主标题",
      'href="/food#beansbins-myeongdong"' in index and "专门为旅韩游客准备的福利" in index
      and "ad-5.jpg" in index)
check("首页字幕主标题正确", "专门为旅韩游客准备的福利" in index and "粉丝免费休息点" in index)
check("商家页横幅同样链到店铺",
      'href="/food#beansbins-myeongdong"' in shops and "ad-5.jpg" in shops and "专门为旅韩游客准备的福利" in shops)
check("美食页横幅存在并链到店铺锚点",
      os.path.isfile(banner) and os.path.isfile(banner2)
      and 'href="#beansbins-myeongdong"' in html and "beansbins-food-21x9.jpg" in html)
check("Service Worker 预缓存 ad-5", "home-ads/ad-5.jpg" in sw)

print("%s passed, %s failed" % (ok, fail))
if fail:
    raise SystemExit(1)
