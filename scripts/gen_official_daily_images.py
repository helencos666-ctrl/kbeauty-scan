#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Generate the original info-card images for official_daily.json.

Pure PIL, no network, no external assets. Output: static/official-daily/*.jpg
1080x1350 JPEG, soft gradient background, big Chinese title, 3-4 bullets with
simple drawn shapes, small 旅韩助手 mark at the bottom. No QR codes, no URLs.
"""
import math
import os

from PIL import Image, ImageDraw, ImageFont

W, H = 1080, 1350
BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(BASE, "static", "official-daily")
FONT_BOLD = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"
FONT_REG = "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"
SC = 2  # Noto Sans CJK .ttc 里的简体中文字面

CARDS = [
    {
        "file": "2026-11-19-myeongdong-traps.jpg",
        "kicker": "避雷 · 明洞",
        "title": "明洞换钱购物\n先看这几条",
        "bullets": [
            ("coin", "换钱：看清牌价和手续费"),
            ("receipt", "退税：免税≠退税，留好小票"),
            ("hand", "拉客：主动搭话先别跟着走"),
            ("tag", "比价：按容量算单价再比"),
        ],
        "top": (232, 244, 236),
        "bottom": (208, 226, 232),
        "accent": (36, 92, 84),
    },
    {
        "file": "2026-11-19-first-week-korea.jpg",
        "kicker": "韩国生活 · 落地首周",
        "title": "初到韩国\n这四件事先排上",
        "bullets": [
            ("card", "外国人登录证：先网上预约"),
            ("phone", "手机卡：旅游卡过渡再实名"),
            ("bus", "T-money：便利店买卡充值"),
            ("bank", "银行开户：登录证＋住址证明"),
        ],
        "top": (250, 238, 224),
        "bottom": (223, 232, 244),
        "accent": (92, 62, 36),
    },
    {
        "file": "2026-11-20-hongdae-night.jpg",
        "kicker": "避雷 · 弘大夜玩",
        "title": "弘大夜里玩\n先记这几条",
        "bullets": [
            ("cup", "入场：先问清费用和消费门槛"),
            ("bag", "随身：证件自己拿，杯子不离手"),
            ("taxi", "回程：查末班车，上正规车"),
            ("camera", "街拍：先问价，不想就直接说"),
        ],
        "top": (236, 234, 246),
        "bottom": (214, 219, 238),
        "accent": (58, 54, 108),
    },
    {
        "file": "2026-11-20-korea-housing.jpg",
        "kicker": "韩国生活 · 留学生找房",
        "title": "在韩找房\n看这四步",
        "bullets": [
            ("home", "房型：先分清四种常见住处"),
            ("coin", "押金与月租：逐项写进合同"),
            ("key", "看房：水压、霉斑、暖气都试"),
            ("doc", "签约：核对房东与登记簿"),
        ],
        "top": (250, 243, 233),
        "bottom": (240, 227, 231),
        "accent": (118, 62, 54),
    },
    {
        "file": "2026-11-21-gangnam-clinic.jpg",
        "kicker": "避雷 · 江南医美咨询",
        "title": "江南医美咨询\n先问这四件事",
        "bullets": [
            ("coin", "中介抽成：总价里含什么"),
            ("chat", "翻译陪同：按什么收费"),
            ("doc", "项目与总价：写进书面"),
            ("receipt", "退款复诊：先问清条款"),
        ],
        "top": (243, 240, 238),
        "bottom": (226, 232, 240),
        "accent": (88, 58, 92),
    },
    {
        "file": "2026-11-21-korea-winter.jpg",
        "kicker": "韩国生活 · 过冬",
        "title": "在韩国过冬\n先备这几样",
        "bullets": [
            ("flame", "地暖：温控器别频繁关"),
            ("droplet", "加湿：换水清洗通风"),
            ("snow", "出行：薄冰上小步走"),
            ("coat", "保暖：羽绒服与暖宝宝"),
        ],
        "top": (232, 241, 249),
        "bottom": (236, 232, 224),
        "accent": (44, 90, 112),
    },
    {
        "file": "2026-11-22-student-winter-checklist.jpg",
        "kicker": "留学 · 期末与寒假前",
        "title": "期末与寒假前\n这几件事排上",
        "bullets": [
            ("card", "登录证：看居留期限，提前预约"),
            ("suitcase", "退宿行李：当面确认、留底"),
            ("clock", "打工时长：按许可上的条件"),
            ("plane", "回国机票与退税：单据收好"),
        ],
        "top": (247, 244, 231),
        "bottom": (229, 236, 232),
        "accent": (74, 86, 52),
    },
    {
        "file": "2026-11-22-seoul-meetup-safety.jpg",
        "kicker": "提醒 · 冬季线下聚会",
        "title": "冬天参加聚会\n先记这四条",
        "bullets": [
            ("pin", "地点：选公共场所，白天优先"),
            ("phone", "结伴：告诉朋友，散场报平安"),
            ("cup", "酒与钱：杯子看着，转账留记录"),
            ("shield", "邀请：投资代购验证码都拒绝"),
        ],
        "top": (252, 239, 232),
        "bottom": (238, 226, 232),
        "accent": (132, 52, 72),
    },
    {
        "file": "2026-11-23-group-tour-pitfalls.jpg",
        "kicker": "避坑 · 韩国跟团游",
        "title": "低价跟团游\n先看清这几条",
        "bullets": [
            ("tag", "购物站：数几处、各停多久"),
            ("doc", "合同：当地接待社与紧急联系人"),
            ("card", "备用：机票住宿自己留一份"),
            ("phone", "强迫购物：1330 旅游热线"),
        ],
        "top": (235, 242, 246),
        "bottom": (250, 240, 224),
        "accent": (150, 74, 42),
    },
    {
        "file": "2026-11-23-visa-work-checklist.jpg",
        "kicker": "留学 · 签证与打工",
        "title": "签证与打工\n先核对这几项",
        "bullets": [
            ("card", "签证：看居留期限，提前备料"),
            ("clock", "打工：先拿许可，按时长"),
            ("bank", "财力证明：以官方要求为准"),
            ("doc", "信息：出入境·Hi Korea 公告"),
        ],
        "top": (245, 238, 246),
        "bottom": (234, 244, 240),
        "accent": (72, 88, 132),
    },
    {
        "file": "2026-11-24-visa-types-pit.jpg",
        "kicker": "避坑 · 出发前签证",
        "title": "团体免签\n先分清这几种",
        "bullets": [
            ("doc", "团体免签：指定社、3人以上"),
            ("plane", "同团出入境，停留上限15天"),
            ("tag", "签证费减免不等于免签"),
            ("card", "个人自由行：仍要办签证"),
        ],
        "top": (247, 238, 232),
        "bottom": (236, 242, 245),
        "accent": (110, 44, 52),
    },
    {
        "file": "2026-11-24-peak-season-tips.jpg",
        "kicker": "攻略 · 旺季出行",
        "title": "人多的时候\n怎么玩得舒服",
        "bullets": [
            ("clock", "热门景点：赶开门或傍晚"),
            ("chat", "热门餐厅：先查取号预约"),
            ("plane", "金海机场进出：首尔+釜山"),
            ("phone", "有疑问：1330 旅游热线"),
        ],
        "top": (235, 243, 239),
        "bottom": (250, 241, 229),
        "accent": (24, 74, 92),
    },
    {
        "file": "2026-11-25-seoul-winter-travel.jpg",
        "kicker": "攻略 · 首尔入冬",
        "title": "首尔入冬\n自由行怎么走",
        "bullets": [
            ("coat", "穿衣：分层＋防风外层"),
            ("snow", "鞋：防滑底，冰面小步"),
            ("phone", "手机：低温掉电，带充电宝"),
            ("bus", "行程：户外与室内交替"),
        ],
        "top": (238, 242, 248),
        "bottom": (228, 236, 244),
        "accent": (46, 62, 104),
    },
    {
        "file": "2026-11-25-korea-winter-home.jpg",
        "kicker": "生活 · 租房过冬",
        "title": "在韩过冬\n先做这几件事",
        "bullets": [
            ("flame", "暖气：外出模式，别全关"),
            ("receipt", "账单：看懂用量，按时缴"),
            ("droplet", "水管：保温，久出细流"),
            ("shield", "燃气味：关阀开窗，别开电器"),
        ],
        "top": (248, 244, 236),
        "bottom": (236, 240, 232),
        "accent": (96, 72, 28),
    },
    {
        "file": "2026-11-26-seoul-winter-festival.jpg",
        "kicker": "攻略 · 年末首尔",
        "title": "年末看灯光\n先排好这几件",
        "bullets": [
            ("clock", "场次：以官网公布为准"),
            ("coat", "穿衣：分层＋防滑鞋"),
            ("bus", "跨年夜：地铁临时调整"),
            ("pin", "走散：先约好集合点"),
        ],
        "top": (239, 244, 246),
        "bottom": (247, 240, 228),
        "accent": (18, 70, 72),
    },
    {
        "file": "2026-11-26-student-work-check.jpg",
        "kicker": "留学 · 打工合规",
        "title": "打工之前\n先自查这几项",
        "bullets": [
            ("doc", "上岗：先取得就业许可"),
            ("shield", "禁区：建筑·配送·娱乐"),
            ("phone", "账号：不外借外卖App"),
            ("chat", "不确定：问学校或1345"),
        ],
        "top": (243, 237, 245),
        "bottom": (246, 241, 232),
        "accent": (62, 52, 66),
    },
    {
        "file": "2026-11-27-gangnam-winter-light.jpg",
        "kicker": "攻略 · 江南冬夜",
        "title": "12月江南看光影\n半日路线怎么排",
        "bullets": [
            ("clock", "时间：以主办方公告为准"),
            ("bus", "路线：三成站5号出口广场"),
            ("coat", "夜里冷：分层＋防滑鞋"),
            ("pin", "人多：约好集合点，别挡通道"),
        ],
        "top": (250, 236, 238),
        "bottom": (235, 238, 250),
        "accent": (128, 36, 64),
    },
    {
        "file": "2026-11-27-group-visa-extension.jpg",
        "kicker": "签证 · 团体免签延长",
        "title": "团体免签延长\n自由行别搞混",
        "bullets": [
            ("doc", "团体免签：指定社、3人以上"),
            ("plane", "停留：不超过15天，同团进出"),
            ("card", "自由行：仍要按规定办签证"),
            ("phone", "不确定：使领馆公告或1345"),
        ],
        "top": (233, 247, 242),
        "bottom": (248, 241, 226),
        "accent": (78, 40, 104),
    },
    {
        "file": "2026-11-28-jeju-winter-travel.jpg",
        "kicker": "攻略 · 济州12月",
        "title": "12月去济州\n冬季怎么穿怎么排",
        "bullets": [
            ("flame", "活动：海滩圣诞与冬季庆典"),
            ("coat", "穿衣：防风外套＋薄羽绒"),
            ("bus", "路线：东线与西线分开排"),
            ("snow", "汉拿山：看当日开放与预约"),
        ],
        "top": (231, 247, 243),
        "bottom": (253, 240, 224),
        "accent": (186, 86, 66),
    },
    {
        "file": "2026-11-28-jeju-visa-difference.jpg",
        "kicker": "签证 · 济州免签",
        "title": "济州免签\n和团体免签别混",
        "bullets": [
            ("plane", "直飞济州：停留上限30天"),
            ("pin", "活动范围：只在济州岛内"),
            ("shield", "转机入境：不符合免签条件"),
            ("doc", "团体免签：另一项制度"),
        ],
        "top": (250, 243, 228),
        "bottom": (234, 246, 246),
        "accent": (22, 100, 92),
    },
    {
        "file": "2026-11-29-seongsu-popup-guide.jpg",
        "kicker": "避雷 · 圣水快闪店",
        "title": "圣水逛快闪\n预约排队怎么避坑",
        "bullets": [
            ("clock", "档期：出发前一天看公告"),
            ("phone", "预约：护照验证可提前订"),
            ("pin", "排队：平日下午人少些"),
            ("tag", "规则：限购赠品先问清"),
        ],
        "top": (246, 238, 246),
        "bottom": (253, 243, 232),
        "accent": (100, 48, 116),
    },
    {
        "file": "2026-11-29-postal-scam-checklist.jpg",
        "kicker": "防诈 · 快递短信",
        "title": "收到改地址短信\n先别点链接",
        "bullets": [
            ("chat", "短信链接：不点，自己查"),
            ("card", "运费：邮局不会让你点链接付"),
            ("shield", "验证码、登录证号：不外传"),
            ("phone", "已转账：先冻结，再拨112"),
        ],
        "top": (233, 243, 242),
        "bottom": (240, 238, 250),
        "accent": (34, 66, 86),
    },
    {
        "file": "2026-11-30-busan-winter-lights.jpg",
        "kicker": "攻略 · 釜山冬夜",
        "title": "12月釜山看灯\n一晚怎么排",
        "bullets": [
            ("clock", "海云台：18:00–23:00 灯光节"),
            ("bus", "路线：海云台→广安里或南浦→西面"),
            ("coat", "海边风大：防风外套＋手套"),
            ("pin", "场次与日期：以官方公告为准"),
        ],
        "top": (232, 245, 248),
        "bottom": (253, 236, 218),
        "accent": (176, 72, 48),
    },
    {
        "file": "2026-11-30-student-work-rules.jpg",
        "kicker": "留学 · 签证与打工",
        "title": "留学生打工新规\n现在先准备",
        "bullets": [
            ("doc", "TOPIK：尽早把4级考下来"),
            ("chat", "KIIP：了解社会融合课程"),
            ("shield", "打工：先办许可，避开禁区"),
            ("phone", "公告：学校国际处与1345"),
        ],
        "top": (246, 243, 229),
        "bottom": (226, 240, 242),
        "accent": (16, 92, 108),
    },
    {
        "file": "2026-12-01-myeongdong-christmas-lights.jpg",
        "kicker": "攻略 · 明洞灯饰",
        "title": "12月明洞看灯\n一晚怎么走",
        "bullets": [
            ("pin", "新世界：外墙3D影像到1月31日"),
            ("clock", "乐天：灯光花园到12月31日"),
            ("bus", "路线：会贤→新世界→乐天→明洞"),
            ("coat", "平日傍晚去，手套外套带上"),
        ],
        "top": (222, 236, 230),
        "bottom": (250, 231, 222),
        "accent": (18, 84, 64),
    },
    {
        "file": "2026-12-01-student-delivery-rules.jpg",
        "kicker": "留学 · 打工提醒",
        "title": "别借名送外卖\n这几条先记下",
        "bullets": [
            ("doc", "身份：送外卖通常要F-2/F-5/F-6"),
            ("shield", "账号：不借别人，也不外借"),
            ("phone", "许可：D-2/D-4先办打工许可"),
            ("chat", "拿不准：问国际处或1345"),
        ],
        "top": (235, 232, 246),
        "bottom": (250, 238, 222),
        "accent": (88, 40, 76),
    },
    {
        "file": "2026-12-02-seoul-winter-night-lights.jpg",
        "kicker": "攻略 · 首尔冬夜",
        "title": "12月首尔看灯\n一晚怎么排",
        "bullets": [
            ("clock", "清溪川：12/11–1/31 18–23点"),
            ("pin", "光化门灯光：12/11–1/10 傍晚起"),
            ("bus", "路线：光化门→市集→清溪川"),
            ("coat", "平日去，穿暖，看好随身物品"),
        ],
        "top": (226, 238, 250),
        "bottom": (252, 236, 228),
        "accent": (36, 72, 120),
    },
    {
        "file": "2026-12-02-hongdae-christmas-eve.jpg",
        "kicker": "避雷 · 弘大平安夜",
        "title": "平安夜逛弘大\n先记这几条",
        "bullets": [
            ("clock", "早点到：约好集合点，电量充足"),
            ("card", "证件：护照或登录证核验年龄"),
            ("cup", "杯子看好，结伴走，不跟陌生人"),
            ("taxi", "末班地铁查好，错过坐正规车"),
        ],
        "top": (248, 235, 238),
        "bottom": (231, 244, 240),
        "accent": (128, 52, 64),
    },
    {
        "file": "2026-12-03-ktx-rail-strike-backup.jpg",
        "kicker": "提醒 · 12月铁路",
        "title": "12月坐KTX\n先留好退路",
        "bullets": [
            ("clock", "罢工预告：12月10日起，看公告"),
            ("card", "订票：优先可免费退改的班次"),
            ("plane", "备选：国内航班、高速巴士"),
            ("pin", "出发前后：再查一次官方公告"),
        ],
        "top": (229, 238, 244),
        "bottom": (251, 242, 229),
        "accent": (42, 64, 92),
    },
    {
        "file": "2026-12-03-convenience-store-tax-refund.jpg",
        "kicker": "实用 · 便利店退税",
        "title": "便利店也能退税\n先看这几条",
        "bullets": [
            ("receipt", "门店：认准即时退税标识"),
            ("doc", "护照：结账出示实体护照"),
            ("coin", "门槛：单次1.5万–100万韩元"),
            ("shield", "烟酒不退，留好小票"),
        ],
        "top": (246, 240, 233),
        "bottom": (232, 241, 245),
        "accent": (104, 54, 60),
    },
    {
        "file": "2026-12-04-jeju-christmas-route.jpg",
        "kicker": "行程 · 济州圣诞",
        "title": "12月济州过圣诞\n怎么排不赶场",
        "bullets": [
            ("snow", "冬季旅行节：12月4日–20日"),
            ("pin", "咸德海滩圣诞 12月7–16日"),
            ("home", "济州圣诞村 11月28日–12月25日"),
            ("bus", "路线：东线一天、西归浦一天"),
        ],
        "top": (205, 236, 232),
        "bottom": (252, 230, 208),
        "accent": (10, 86, 94),
    },
    {
        "file": "2026-12-04-jeju-visa-three-cases.jpg",
        "kicker": "签证 · 济州免签",
        "title": "济州免签\n三种情况别搞混",
        "bullets": [
            ("doc", "团体游：3人以上、指定旅行社"),
            ("plane", "直飞济州：免签停留30天"),
            ("pin", "免签只限济州，不能去本土"),
            ("shield", "12月21日起集中检查，别打黑工"),
        ],
        "top": (234, 234, 232),
        "bottom": (247, 238, 214),
        "accent": (38, 84, 58),
    },
    {
        "file": "2026-12-05-seongsu-half-day-route.jpg",
        "kicker": "路线 · 圣水半日",
        "title": "12月圣水半日\n怎么串不赶",
        "bullets": [
            ("snow", "白色宝物树 11月21日–1月24日"),
            ("clock", "11:00–20:00，19:30停止入场"),
            ("pin", "圣水站→延武场街→首尔林"),
            ("home", "12月23–24日 S Factory 市集"),
        ],
        "top": (252, 246, 240),
        "bottom": (231, 196, 208),
        "accent": (112, 30, 52),
    },
    {
        "file": "2026-12-05-rail-strike-prep.jpg",
        "kicker": "提醒 · 12月铁路",
        "title": "12月10日前后\n坐车先看公告",
        "bullets": [
            ("clock", "12月4日斗争结束，5日恢复"),
            ("card", "12月8日交涉，10日可能总罢工"),
            ("bus", "备选：高速巴士、机场大巴"),
            ("pin", "出发前查公告，给行程留余量"),
        ],
        "top": (238, 242, 247),
        "bottom": (196, 204, 214),
        "accent": (24, 44, 78),
        "highlight": (245, 196, 40),
    },
    {
        "file": "2026-12-06-busan-old-town-walk.jpg",
        "kicker": "路线 · 釜山原都心",
        "title": "釜山原都心\n慢走一天",
        "bullets": [
            ("pin", "上午：釜山站出发，走草梁台阶"),
            ("camera", "午后：40阶梯、宝水洞书店街"),
            ("clock", "17:30 起：光复路冬季光之树"),
            ("snow", "台阶多，穿防滑鞋，雨天慢走"),
        ],
        "top": (206, 224, 238),
        "bottom": (249, 214, 196),
        "accent": (10, 58, 92),
    },
    {
        "file": "2026-12-06-flu-season-clinic.jpg",
        "kicker": "提醒 · 流感高发",
        "title": "发烧咳嗽\n先看这几步",
        "bullets": [
            ("card", "带护照或登录证，先去内科诊所"),
            ("doc", "拿处方去药局取药，带保险资料"),
            ("phone", "1330 可翻译，紧急情况拨 119"),
            ("shield", "勤洗手、戴口罩，别带病硬撑"),
        ],
        "top": (214, 232, 222),
        "bottom": (241, 243, 246),
        "accent": (72, 40, 84),
    },
    {
        "file": "2026-12-07-myeongdong-evening-screens.jpg",
        "kicker": "路线 · 明洞傍晚",
        "title": "12月明洞傍晚\n两块大屏怎么走",
        "bullets": [
            ("pin", "路线：教堂 → 明洞街 →\n小公洞两块大屏"),
            ("camera", "新世界 Square：\n每天 17:00–24:00 播放"),
            ("clock", "LOTTETOWN LIGHT：\n12月1日点亮，常设"),
            ("snow", "7–10日有雨，带伞，\n人多看紧随身物品"),
        ],
        "top": (250, 244, 226),
        "bottom": (224, 204, 164),
        "accent": (20, 64, 50),
    },
    {
        "file": "2026-12-07-seoul-rain-rail-alert.jpg",
        "kicker": "提醒 · 本周出行",
        "title": "这周首尔\n先雨后冷",
        "bullets": [
            ("droplet", "7日、9–10日有雨，\n阵风大，带防水外套"),
            ("snow", "9日午后可能转雪，\n14日起早晨零下"),
            ("bus", "10日铁路或罢工，\n出发前查车站公告"),
            ("phone", "紧急 112／119，\n翻译咨询 1330"),
        ],
        "top": (234, 238, 243),
        "bottom": (196, 186, 214),
        "accent": (44, 46, 84),
        "highlight": (230, 110, 50),
    },
    {
        "file": "2026-12-08-hongdae-lights-evening.jpg",
        "kicker": "路线 · 弘大冬夜",
        "title": "12月弘大傍晚\n灯光街怎么走",
        "bullets": [
            ("pin", "路线：7号出口广场 →\n어울마당로 → R2 → 홍대솔내길"),
            ("snow", "灯光：圣诞树与「2027」造型，\n运营到2027年2月"),
            ("camera", "12月24–25日 와우산로\nlive house 联合演出"),
            ("droplet", "8日雨、9日再雨，带伞；\n人多看好随身物品"),
        ],
        "top": (252, 232, 240),
        "bottom": (222, 214, 246),
        "accent": (70, 26, 110),
        "highlight": (0, 160, 160),
    },
    {
        "file": "2026-12-08-group-visa-extension.jpg",
        "kicker": "签证 · 团体免签",
        "title": "团体免签延长\n谁能用、注意什么",
        "bullets": [
            ("doc", "延长到2027年12月31日，\n条件不变"),
            ("bus", "团体：指定旅行社、3人以上、\n最多停留15天"),
            ("plane", "自由行不适用，\n仍按签证类型办理"),
            ("shield", "不轻信「免签打工」\n「落地办签」"),
        ],
        "top": (252, 248, 224),
        "bottom": (222, 226, 190),
        "accent": (74, 52, 30),
        "highlight": (200, 60, 60),
    },
    {
        "file": "2026-12-09-gangnam-winter-festa.jpg",
        "kicker": "路线 · 江南冬夜",
        "title": "12月江南傍晚\n三成站大屏怎么走",
        "bullets": [
            ("pin", "路线：三成站5号出口 →\nCOEX K-POP 广场 → COEX Mall"),
            ("clock", "大屏秀每天14场，\n18:26、18:56 这类半点场"),
            ("snow", "12月3–27日 12:00–22:00，\n免费；小吃与餐车另付"),
            ("droplet", "9–10日有雨，11日起转晴，\n户外看秀注意保暖"),
        ],
        "top": (240, 248, 250),
        "bottom": (178, 230, 222),
        "accent": (16, 34, 74),
        "highlight": (236, 72, 120),
    },
    {
        "file": "2026-12-09-student-work-korean.jpg",
        "kicker": "留学 · 打工规则",
        "title": "留学生打工\n可能要看韩语水平",
        "bullets": [
            ("doc", "法务部在研究：韩语能力\n或成打工与 D-10 依据"),
            ("clock", "还在研究阶段，\n未公布实施日期与等级"),
            ("shield", "先办时间制就业许可，\n不轻信「马上禁止」传言"),
            ("phone", "紧急 112／119，翻译 1330，\n外国人综合咨询 1345"),
        ],
        "top": (255, 247, 232),
        "bottom": (246, 204, 190),
        "accent": (52, 60, 72),
        "highlight": (32, 128, 200),
    },
    {
        "file": "2026-12-10-jeju-rain-waves.jpg",
        "kicker": "济州 · 冬季天气",
        "title": "济州遇上雨和大浪\n行程怎么改",
        "bullets": [
            ("droplet", "10日夜间雨停，\n13日午后起又有雨"),
            ("shield", "大浪天别靠近礁石、\n防波堤拍照"),
            ("home", "室内备选：4·3和平纪念馆、\n翰林公园温室、绿茶博物馆"),
            ("phone", "紧急 112／119，\n旅游咨询 1330"),
        ],
        "top": (228, 226, 222),
        "bottom": (255, 214, 150),
        "accent": (36, 40, 48),
        "highlight": (0, 120, 140),
    },
    {
        "file": "2026-12-10-rail-strike-postponed.jpg",
        "kicker": "交通 · 铁路",
        "title": "铁路罢工暂缓\n跨城出行还要注意",
        "bullets": [
            ("doc", "9日深夜达成暂定协议，\n10日罢工暂缓"),
            ("card", "改签退票过的，\n在官方 App 确认车票"),
            ("coat", "12日早晨 -4~4℃，\n赶早班车注意保暖"),
            ("bus", "去机场、跨城留余量，\n高速巴士可作备选"),
        ],
        "top": (232, 240, 236),
        "bottom": (236, 196, 180),
        "accent": (60, 40, 32),
        "highlight": (30, 90, 170),
    },
    {
        "file": "2026-12-11-busan-gwangbok-street-party.jpg",
        "kicker": "釜山 · 周末活动",
        "title": "光复路圣诞街头派对\n这周六怎么逛",
        "bullets": [
            ("clock", "12日15:00起市集与演出，\n20:00巡游撒人工雪"),
            ("pin", "地铁1号线南浦站，\n光之树点灯至1月31日"),
            ("coat", "12日早晨 -5~4℃，\n夜里海风大要保暖"),
            ("bag", "人多背包背前面，\n约好走散集合点"),
        ],
        "top": (244, 236, 226),
        "bottom": (196, 214, 238),
        "accent": (40, 52, 92),
        "highlight": (196, 60, 52),
    },
    {
        "file": "2026-12-11-year-end-immigration.jpg",
        "kicker": "出入境 · 年末高峰",
        "title": "年末出入境人多\n这样准备不慌",
        "bullets": [
            ("plane", "节前航班多，\n去机场比平时早出门"),
            ("doc", "护照、签证、回程信息\n手机和纸质各备一份"),
            ("shield", "团体免签只是延期，\n其余规定没有变化"),
            ("phone", "外国人咨询 1345，\n旅游咨询 1330"),
        ],
        "top": (234, 240, 248),
        "bottom": (250, 226, 206),
        "accent": (30, 48, 80),
        "highlight": (220, 110, 40),
    },
    {
        "file": "2026-12-12-myeongdong-winter-lights.jpg",
        "kicker": "明洞 · 冬季灯光",
        "title": "12月明洞到光化门\n傍晚这样逛",
        "bullets": [
            ("camera", "明洞两家百货外墙灯光，\n天黑后看效果更好"),
            ("clock", "光化门市集至1月10日，\n周日至周四17:30–22:00"),
            ("coat", "12日首尔 -1~6℃，\n13日南部午后有雨"),
            ("bag", "街区人多，包背前面，\n约好走散集合点"),
        ],
        "top": (244, 246, 242),
        "bottom": (204, 226, 214),
        "accent": (24, 70, 52),
        "highlight": (200, 40, 48),
    },
    {
        "file": "2026-12-12-d2-study-funds.jpg",
        "kicker": "留学 · D-2 签证",
        "title": "来韩读学位\n资金证明先看清",
        "bullets": [
            ("bank", "首都圈约2000万韩元，\n其他地区约1600万"),
            ("doc", "以学校和使领馆\n当期清单为准"),
            ("chat", "10月公布的改革\n仍是计划，未全面实施"),
            ("plane", "寒假航班座位多，\n机票和住宿早点订"),
        ],
        "top": (240, 236, 250),
        "bottom": (214, 230, 248),
        "accent": (52, 40, 96),
        "highlight": (232, 150, 30),
    },
    {
        "file": "2026-12-13-topik-2027-schedule.jpg",
        "kicker": "留学 · TOPIK",
        "title": "第110届TOPIK\n国内报名到12月14日",
        "bullets": [
            ("clock", "1月10日考试，\n这一场只在韩国国内"),
            ("doc", "第17届机考2月20日，\n报名12月15–21日"),
            ("pin", "纸笔成绩约5–8周，\n机考约3周公布"),
            ("card", "带护照或登录证原件，\n手机电子证件不认"),
        ],
        "top": (250, 244, 232),
        "bottom": (236, 222, 200),
        "accent": (90, 50, 20),
        "highlight": (30, 110, 160),
    },
    {
        "file": "2026-12-13-hongdae-west-halfday.jpg",
        "kicker": "弘大 · 往西半日线",
        "title": "合井坐6号线三站\n世界杯公园半日线",
        "bullets": [
            ("bus", "合井→望远→麻浦区厅\n→世界杯体育场"),
            ("clock", "世界杯公园冬季\n06:00–21:00开放"),
            ("bag", "望远市场先问价，\n傍晚再回弘大"),
            ("shield", "年末红路人多，\n包背前面结伴走"),
        ],
        "top": (232, 244, 250),
        "bottom": (200, 224, 240),
        "accent": (20, 60, 100),
        "highlight": (240, 120, 40),
    },
    {
        "file": "2026-12-14-gangnam-winter-day.jpg",
        "kicker": "江南 · 年末一日线",
        "title": "江南一日线\n人多也能逛得顺",
        "bullets": [
            ("pin", "国技院平日开放，\n周末公休日不开"),
            ("clock", "星空图书馆工作日\n上午人相对少"),
            ("camera", "傍晚去三光岛\n看汉江夜景"),
            ("coat", "江边风大，\n帽子手套带上"),
        ],
        "top": (246, 240, 252),
        "bottom": (226, 214, 244),
        "accent": (70, 30, 110),
        "highlight": (220, 90, 120),
    },
    {
        "file": "2026-12-14-national-library-study.jpg",
        "kicker": "留学 · 期末查资料",
        "title": "国立中央图书馆\n留学生怎么用",
        "bullets": [
            ("card", "满16岁带护照或\n登录证办使用证"),
            ("doc", "藏书只能馆内看，\n不外借、无自习室"),
            ("clock", "每天9–18点，周三到21点\n第二、四个周一闭馆"),
            ("shield", "签证手续只认\n官方渠道和学校"),
        ],
        "top": (238, 248, 240),
        "bottom": (208, 232, 214),
        "accent": (24, 72, 48),
        "highlight": (200, 110, 30),
    },
    {
        "file": "2026-12-15-jeju-winter-rules.jpg",
        "kicker": "济州 · 冬季出行",
        "title": "12月去济州\n先看这两件事",
        "bullets": [
            ("plane", "济州免签只限岛内，\n去首尔要另办签证"),
            ("droplet", "下雨大浪别靠近\n礁石和防波堤"),
            ("pin", "雨天换博物馆、\n民俗村等备选"),
            ("clock", "拒文岳要预约，\n每周二休息"),
        ],
        "top": (234, 246, 246),
        "bottom": (200, 228, 226),
        "accent": (16, 70, 76),
        "highlight": (230, 120, 50),
    },
    {
        "file": "2026-12-15-seoul-winter-festival.jpg",
        "kicker": "首尔 · 冬季庆典",
        "title": "光化门到清溪川\n冬夜灯光怎么逛",
        "bullets": [
            ("snow", "庆典12月11日起\n开到明年1月底"),
            ("clock", "工作日傍晚去，\n避开周末和圣诞"),
            ("coat", "清溪川边风大，\n帽子手套暖宝宝"),
            ("shield", "人多跟引导走，\n约好走散集合点"),
        ],
        "top": (252, 244, 238),
        "bottom": (240, 214, 206),
        "accent": (110, 30, 40),
        "highlight": (40, 110, 150),
    },
    {
        "file": "2026-12-16-visa-free-red-lines.jpg",
        "kicker": "安全 · 入境提醒",
        "title": "免签来韩国\n这两条红线别碰",
        "bullets": [
            ("camera", "军用飞机和基地\n不要随手拍"),
            ("plane", "济州、金海机场\n都是军民合用"),
            ("hand", "免签和旅游身份\n不能打工"),
            ("shield", "看到禁止拍摄标识\n就收起手机"),
        ],
        "top": (246, 244, 240),
        "bottom": (222, 214, 204),
        "accent": (120, 40, 30),
        "highlight": (40, 90, 130),
    },
    {
        "file": "2026-12-16-busan-rainy-day.jpg",
        "kicker": "釜山 · 雨天行程",
        "title": "釜山下雨天\n室内这样排",
        "bullets": [
            ("droplet", "16–17日釜山有雨，\n海上风浪大"),
            ("pin", "海云台水族馆、\n影岛海洋博物馆"),
            ("camera", "市立美术馆、\n乙淑岛现代美术馆"),
            ("shield", "雨天别靠近\n礁石和防波堤"),
        ],
        "top": (244, 250, 238),
        "bottom": (210, 226, 200),
        "accent": (40, 70, 30),
        "highlight": (60, 120, 190),
    },
    {
        "file": "2026-12-17-keta-data-leak-alert.jpg",
        "kicker": "安全 · 签证提醒",
        "title": "K-ETA网站被攻击\n这几天防钓鱼",
        "bullets": [
            ("doc", "约1.2万人K-ETA\n申请资料疑外泄"),
            ("shield", "HiKorea、签证门户\n也在核查中"),
            ("phone", "陌生链接别点，\n拨1345核实"),
            ("card", "护照照片、验证码\n不要随便发"),
        ],
        "top": (238, 244, 250),
        "bottom": (206, 218, 232),
        "accent": (20, 40, 80),
        "highlight": (200, 90, 40),
    },
    {
        "file": "2026-12-17-myeongdong-cold-days.jpg",
        "kicker": "明洞 · 降温行程",
        "title": "首尔周末降到零下\n明洞这样排",
        "bullets": [
            ("snow", "18日起首尔早晨\n降到零下"),
            ("pin", "邮票博物馆、\n百货先进室内"),
            ("flame", "南山烽火仪式\n11点开始，周一休"),
            ("coat", "雨雪后路面结冰，\n穿防滑鞋"),
        ],
        "top": (250, 246, 236),
        "bottom": (232, 218, 196),
        "accent": (90, 50, 20),
        "highlight": (30, 100, 140),
    },
    {
        "file": "2026-12-18-year-end-visa-reminders.jpg",
        "kicker": "签证 · 年底提醒",
        "title": "年底来韩国\n签证这两件事看一下",
        "bullets": [
            ("doc", "换了新护照，\n新旧护照一起带"),
            ("card", "带上签证\n签发确认书"),
            ("clock", "团体电子签\n12/25、1/1不审"),
            ("plane", "暴雪影响航班，\n出发前看通知"),
        ],
        "top": (252, 240, 240),
        "bottom": (240, 214, 214),
        "accent": (90, 30, 60),
        "highlight": (30, 110, 120),
    },
    {
        "file": "2026-12-18-hongdae-snowy-weekend.jpg",
        "kicker": "弘大 · 新村 · 雨雪周末",
        "title": "周末首尔雨雪降温\n弘大新村这样排",
        "bullets": [
            ("snow", "周末雨雪，早晨\n低至零下8度左右"),
            ("camera", "错觉美术馆\n在室内拍照"),
            ("pin", "梨大ECC、延世\n天晴再去走"),
            ("coat", "坡道台阶易结冰，\n穿防滑鞋"),
        ],
        "top": (252, 248, 230),
        "bottom": (240, 226, 180),
        "accent": (30, 40, 100),
        "highlight": (190, 60, 40),
    },
    {
        "file": "2026-12-19-paper-arrival-card-guide.jpg",
        "kicker": "入境 · 填卡提醒",
        "title": "电子入境卡维护到1/6\n改填纸质卡看这4点",
        "bullets": [
            ("clock", "12/14至1/6系统维护\n暂停在线提交"),
            ("doc", "随身带笔，机上\n填好纸质入境卡"),
            ("card", "有效K-ETA、ARC\n与电子团签照常免填"),
            ("shield", "官网免费，谨防\n代填收费仿冒网页"),
        ],
        "top": (234, 248, 244),
        "bottom": (198, 232, 224),
        "accent": (18, 76, 68),
        "highlight": (210, 95, 45),
    },
    {
        "file": "2026-12-19-gangnam-cold-weekend.jpg",
        "kicker": "江南 · 冬季室内外",
        "title": "首尔早晨零下4度\n江南周末这样逛",
        "bullets": [
            ("snow", "早晨约-4度风大，\n优先串室内动线"),
            ("pin", "GOTO MALL、COEX\n与国乐博物馆避风"),
            ("camera", "现代汽车工作室\n与蒙马特公园顺路逛"),
            ("clock", "首尔广场滑冰场已开，\n周末延至0点30分"),
        ],
        "top": (244, 240, 252),
        "bottom": (220, 212, 238),
        "accent": (64, 36, 108),
        "highlight": (28, 124, 132),
    },
    {
        "file": "2026-12-20-medical-tax-refund.jpg",
        "kicker": "退税避雷 · 年底出行",
        "title": "来韩医美还能退税吗？\n先分清医美与购物",
        "bullets": [
            ("shield", "医美10%退税已于2025年底停，\n目前恢复法案仍在审议"),
            ("doc", "皮肤科预约先问清报价\n是含税价还是未税价"),
            ("card", "普通商品退税照常，\n带实体护照办即时退税"),
            ("clock", "机场大额退税先刷Kiosk\n核验，再办行李托运"),
        ],
        "top": (254, 245, 236),
        "bottom": (244, 224, 204),
        "accent": (132, 60, 24),
        "highlight": (32, 108, 104),
    },
    {
        "file": "2026-12-20-jeju-snow-indoor.jpg",
        "kicker": "济州 · 冬季雨雪动线",
        "title": "汉拿山降雪道路易结冰\n济州室内外这样安排",
        "bullets": [
            ("snow", "1100道路易结冰限行，\n上山优先查雪花巴士"),
            ("pin", "雨雪天逛如美地温室、\n航空博物馆与电脑馆"),
            ("camera", "雨歇顺路看方舟教会、\n龙渊云桥与塔洞海滨"),
            ("clock", "去马罗岛先查停航通知，\n登船务必随身带护照"),
        ],
        "top": (236, 246, 254),
        "bottom": (204, 226, 246),
        "accent": (24, 68, 114),
        "highlight": (204, 96, 44),
    },
    {
        "file": "2026-12-21-seongsu-xmas-walk.jpg",
        "kicker": "首尔圣水 · 圣诞周动线",
        "title": "圣诞周逛圣水与城东区\n室内外这样顺不挨冻",
        "bullets": [
            ("pin", "上午先逛首尔林画廊广场\n或清溪川博物馆室内避寒"),
            ("cup", "热门快闪店先扫码候位，\n再顺路喝咖啡逛红砖街"),
            ("camera", "傍晚登大现山或梅峰山，\n俯瞰城东区与汉江晚霞"),
            ("clock", "入夜到玉水东湖大桥江边，\n赏列车与南山塔夜景"),
        ],
        "top": (254, 244, 240),
        "bottom": (242, 218, 212),
        "accent": (140, 44, 48),
        "highlight": (36, 98, 72),
    },
    {
        "file": "2026-12-21-min-wage-student-work.jpg",
        "kicker": "韩国留学 · 2027兼职须知",
        "title": "基本时薪涨至10,700韩元\n寒假打工先查这四点",
        "bullets": [
            ("coin", "2027年1月1日起法定底薪\n10,700韩元（+3.7%）"),
            ("doc", "D-2/D-4须先办时间制\n就业许可，勿先试工后补"),
            ("shield", "核对每周工时上限，避开\n外卖骑手等受限行业"),
            ("receipt", "签书面标准劳动合同，\n留存排班与转账记录"),
        ],
        "top": (238, 248, 244),
        "bottom": (208, 234, 224),
        "accent": (24, 96, 76),
        "highlight": (184, 92, 36),
    },
    {
        "file": "2026-12-22-busan-xmas-winter.jpg",
        "kicker": "釜山冬日 · 圣诞跨年动线",
        "title": "圣诞跨年玩釜山\n灯光节＋温泉这样排",
        "bullets": [
            ("pin", "海云台灯光节亮至1月10日，\n光复路圣诞树节亮至1月底"),
            ("clock", "广安里无人机冬季周六两场，\n12/31跨年夜大型专场查公告"),
            ("cup", "白天躲海风去新世界Spa Land\n或机张海景咖啡馆看海歇脚"),
            ("camera", "东莱免费足浴＋虚心厅泡汤，\n傍晚走马林城拍广安大桥"),
        ],
        "top": (236, 244, 254),
        "bottom": (206, 224, 246),
        "accent": (28, 72, 128),
        "highlight": (186, 66, 56),
    },
    {
        "file": "2026-12-22-korea-tax-refund-tips.jpg",
        "kicker": "避雷 · 2026年底购物退税",
        "title": "韩国购物退税别跑空\n门槛与机场顺序看清",
        "bullets": [
            ("coin", "贴标门店单笔满1.5万韩元\n可办退税，随身带实体护照"),
            ("tag", "店内即时退税单笔未满100万，\n结账直接扣税省去机场排队"),
            ("receipt", "机场先刷Kiosk再托运行李，\n大额或抽检需先过海关盖章"),
            ("clock", "年末仁川金海机场客流高峰，\n小票收好并多留30–40分钟"),
        ],
        "top": (254, 248, 236),
        "bottom": (244, 226, 198),
        "accent": (146, 78, 24),
        "highlight": (32, 102, 86),
    },
    {
        "file": "2026-12-23-myeongdong-xmas-crowd-tips.jpg",
        "kicker": "攻略 · 圣诞跨年明洞与中区",
        "title": "明洞圣诞跨年避堵指南\n地铁绕行与周边安静去处",
        "bullets": [
            ("pin", "明洞新世界灯光秀晚间人流大，\n按现场围栏单向走，别堵路口"),
            ("clock", "12/31 普信阁敲钟钟阁站预计\n23:00–01:00 过站不停，改走市厅"),
            ("camera", "顺路逛清溪川旁红砖广通馆，\n或去贞洞重明殿免费室内避寒"),
            ("ticket", "12/24–27 纛岛汉江圣诞市集\n14:00–21:00，逛完中区可衔接"),
        ],
        "top": (254, 240, 240),
        "bottom": (244, 214, 216),
        "accent": (152, 42, 48),
        "highlight": (36, 98, 72),
    },
    {
        "file": "2026-12-23-korea-student-delivery-ban.jpg",
        "kicker": "留学 · 寒假兼职签证红线",
        "title": "韩国集中查处违规送外卖\n留学生寒假兼职先查这4点",
        "bullets": [
            ("shield", "12/21–2/26 联合查处配送违规，\n首次被查也可能被要求离境"),
            ("doc", "D-2/D-4 禁做外卖骑手与代驾，\n入职前必须先办时间制就业许可"),
            ("clock", "核对语学院/本科工时与韩语门槛，\n优先选咖啡厅、餐厅或校内岗"),
            ("pin", "12/20–31 Hi Korea 系统维护，\n延签与打工申报提前留出余量"),
        ],
        "top": (236, 246, 244),
        "bottom": (206, 230, 224),
        "accent": (24, 98, 86),
        "highlight": (176, 68, 44),
    },
    {
        "file": "2026-12-24-hongdae-christmas-crowd-tips.jpg",
        "kicker": "攻略 · 圣诞夜弘大",
        "title": "圣诞夜逛弘大避人潮\n出站分流与回程安排",
        "bullets": [
            ("pin", "弘大入口站人流管制时，\n可改从合井站、上水站进出"),
            ("clock", "约朋友写清几号出口或店名，\n提前查好回程末班车"),
            ("shield", "圣诞后冷空气加强，\n帽子围巾手套和防滑鞋带好"),
            ("camera", "人多时转室内：想像广场看展，\n或到咖啡甜品店暖和一下"),
        ],
        "top": (238, 236, 250),
        "bottom": (214, 216, 240),
        "accent": (74, 58, 140),
        "highlight": (190, 70, 60),
    },
    {
        "file": "2026-12-24-china-group-visa-free-2027.jpg",
        "kicker": "签证 · 团队免签",
        "title": "中国团队赴韩免签\n延长至2027年底\n跟团前核对要点",
        "bullets": [
            ("doc", "指定旅行社报名、3人以上团队，\n停留上限15天"),
            ("clock", "旅行社须在入境24小时之前\n提交团队名单"),
            ("shield", "个人自由行一般仍需签证，\n济州免签是另一项安排"),
            ("pin", "电子入境卡维护期间，\n入境或需改填纸质卡"),
        ],
        "top": (250, 242, 230),
        "bottom": (232, 224, 206),
        "accent": (140, 84, 30),
        "highlight": (40, 100, 90),
    },
    {
        "file": "2026-12-25-korea-paper-arrival-and-tax-refund.jpg",
        "kicker": "攻略 · 入境退税",
        "title": "1月6日前赴韩\n填卡与退税要点",
        "bullets": [
            ("doc", "纸质卡：电子申报维护期填黄色入境卡"),
            ("pen", "先备好：黑笔＋护照与酒店英文地址截图"),
            ("receipt", "即时退：合规门店未满100万韩元现场扣税"),
            ("clock", "到机场：先刷Kiosk再托运，多留排队时间"),
        ],
        "top": (232, 240, 248),
        "bottom": (208, 224, 240),
        "accent": (36, 74, 118),
    },
    {
        "file": "2026-12-25-gangnam-winter-route-tips.jpg",
        "kicker": "攻略 · 冬季江南",
        "title": "元旦降温逛江南\n室内外穿插路线",
        "bullets": [
            ("map", "新沙站：林荫道街区与玻璃旗舰店顺路逛"),
            ("music", "三成洞：COEX商圈衔接白岩艺术厅看演出"),
            ("bridge", "清潭桥：7号线过江看夜景，江边注意防风"),
            ("bus", "盘浦站：高速巴士枢纽直通地铁，室内候车"),
        ],
        "top": (244, 238, 232),
        "bottom": (228, 218, 210),
        "accent": (116, 68, 48),
    },
    {
        "file": "2026-12-26-jeju-new-year-sunrise-flight-tips.jpg",
        "kicker": "攻略 · 济州跨年",
        "title": "济州跨年怎么安排\n日出庆典与航班提醒",
        "bullets": [
            ("camera", "城山日出：跨年庆典12月31日至1月1日举行"),
            ("pin", "元旦登顶：需事先申请，名额以官方公告为准"),
            ("plane", "强风天气：出发当天查看航班动态留余地"),
            ("doc", "入境提醒：1月6日前备好黄色纸质入境卡"),
        ],
        "top": (230, 238, 246),
        "bottom": (206, 220, 236),
        "accent": (32, 78, 112),
    },
    {
        "file": "2026-12-26-jeju-winter-two-day-route.jpg",
        "kicker": "攻略 · 冬日济州",
        "title": "冬日济州两日慢游\n火山丘与柑橘博物馆",
        "bullets": [
            ("pin", "道头峰：机场旁缓坡小丘，看飞机起降与海景"),
            ("map", "金岳水月峰：西部火山口与海岸地质步道"),
            ("cup", "西归浦：柑橘博物馆温室与窗景咖啡休息"),
            ("coat", "保暖提示：海边风大，分层穿衣带防滑鞋"),
        ],
        "top": (240, 236, 228),
        "bottom": (222, 226, 214),
        "accent": (58, 96, 70),
    },
    {
        "file": "2026-12-27-seongsu-east-seoul-nye-route.jpg",
        "kicker": "攻略 · 圣水广津冬日线",
        "title": "元旦逛圣水到广津\n室内外这样串着走",
        "bullets": [
            ("clock", "上午：圣水快闪与咖啡错峰"),
            ("shield", "午后：广渡口安全馆室内暖场"),
            ("pin", "傍晚：广津桥江景与峨嵯山"),
            ("flame", "晚餐：马场洞现挑现烤韩牛"),
        ],
        "top": (244, 239, 232),
        "bottom": (233, 241, 244),
        "accent": (126, 62, 42),
    },
    {
        "file": "2026-12-27-seoul-nye-bell-and-jan1-tips.jpg",
        "kicker": "避坑 · 2027首尔跨年",
        "title": "跨年赴韩避坑\n四件实务先核对",
        "bullets": [
            ("doc", "1/6前入境：带笔填纸质卡"),
            ("bus", "普信阁敲钟：避开钟阁站直达"),
            ("clock", "1月1日：先查休馆与营业"),
            ("receipt", "2027时薪10,700：兼职先办许可"),
        ],
        "top": (236, 240, 248),
        "bottom": (248, 241, 232),
        "accent": (36, 56, 98),
    },
    {
        "file": "2026-12-28-busan-new-year-sunrise-route.jpg",
        "kicker": "攻略 · 釜山跨年",
        "title": "2027釜山跨年怎么排\n夜景、日出与室内线",
        "bullets": [
            ("pin", "跨年夜：广安里无人机或龙头山敲钟选一个"),
            ("clock", "元旦日出：约7点半，海边注意防风"),
            ("map", "白天避风：临时首都纪念馆与电影体验博物馆"),
            ("doc", "1/6前入境：记得填写纸质入境卡"),
        ],
        "top": (232, 240, 248),
        "bottom": (244, 236, 228),
        "accent": (28, 84, 120),
    },
    {
        "file": "2026-12-28-student-winter-part-time-permit.jpg",
        "kicker": "留学 · 寒假兼职",
        "title": "寒假打工先别急着上岗\n时间制就业许可清单",
        "bullets": [
            ("doc", "先确认签证：D-2与D-4条件不同"),
            ("shield", "上岗之前：学校确认＋出入境许可"),
            ("clock", "时长行业：按许可内容核对"),
            ("coin", "工资合同：核对时薪与发薪日期"),
        ],
        "top": (244, 240, 232),
        "bottom": (226, 236, 232),
        "accent": (92, 70, 40),
    },
    {
        "file": "2026-12-29-myeongdong-nye-countdown-route.jpg",
        "kicker": "攻略 · 明洞跨年",
        "title": "明洞跨年怎么逛\n巡游、大屏倒数与散场",
        "bullets": [
            ("pin", "只选一个主场：明洞、光化门或普信阁"),
            ("clock", "31日晚：21:30巡游，23:00起演出"),
            ("pin", "白天顺路：历史馆、雪浓汤与北仓洞美食街"),
            ("shield", "散场保暖：查末班车，防雨雪与寒风"),
        ],
        "top": (248, 236, 232),
        "bottom": (236, 232, 244),
        "accent": (150, 48, 60),
    },
    {
        "file": "2026-12-29-student-visa-topik-funds-check.jpg",
        "kicker": "留学 · 签证方案",
        "title": "留学签证新方案怎么看\nTOPIK 4级拟免财力证明",
        "bullets": [
            ("doc", "先分清：拟议方案与已实施规定"),
            ("shield", "按现行要求准备材料，避免漏交"),
            ("doc", "学历认定：入学与回国认证分开确认"),
            ("clock", "入学后兼职：仍需先办时间制就业许可"),
        ],
        "top": (236, 242, 246),
        "bottom": (244, 240, 232),
        "accent": (36, 92, 110),
    },
    {
        'file': '2026-12-30-hongdae-winter-indoor-outdoor.jpg',
        'kicker': '攻略 · 弘大跨年',
        'title': '雨雪天逛弘大\n室内外交替的两天行程',
        'bullets': [('pin', '31日：T1电竞基地与梨花博物馆'), ('clock', '傍晚：弘大传统酒馆吃热乎的'), ('pin', '元旦：延南甜品店与汉江边散步'), ('shield', '出门准备：防滑鞋、帽子和手套')],
        'top': (235, 241, 248),
        'bottom': (244, 236, 232),
        'accent': (48, 82, 132),
    },
    {
        'file': '2026-12-30-immigration-data-leak-checklist.jpg',
        'kicker': '留学 · 避雷提醒',
        'title': '个人信息泄露后\n留学生和游客核对清单',
        'bullets': [('doc', '查看通知，从官方网站核实公告'), ('shield', '警惕索要证件、密码和验证码'), ('shield', '更换重复密码，开启双重验证'), ('coin', '留意银行和信用卡的异常扣款')],
        'top': (237, 244, 239),
        'bottom': (245, 241, 230),
        'accent': (42, 105, 88),
    },
]


def font(size, bold=True):
    return ImageFont.truetype(FONT_BOLD if bold else FONT_REG, size, index=SC)


def gradient(top, bottom):
    im = Image.new("RGB", (W, H), top)
    d = ImageDraw.Draw(im)
    for y in range(H):
        t = y / (H - 1)
        d.line(
            [(0, y), (W, y)],
            fill=(
                int(top[0] + (bottom[0] - top[0]) * t),
                int(top[1] + (bottom[1] - top[1]) * t),
                int(top[2] + (bottom[2] - top[2]) * t),
            ),
        )
    return im


def soft_circles(im, accent):
    """A few translucent blobs so the card does not look flat."""
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.ellipse([-160, -220, 420, 360], fill=accent + (26,))
    d.ellipse([W - 260, H - 420, W + 220, H + 60], fill=accent + (22,))
    d.ellipse([W - 420, 120, W - 40, 500], fill=(255, 255, 255, 90))
    return Image.alpha_composite(im.convert("RGBA"), layer).convert("RGB")


def wrap(draw, text, fnt, maxw):
    lines, cur = [], ""
    for ch in text:
        if ch == "\n":
            lines.append(cur)
            cur = ""
            continue
        if draw.textlength(cur + ch, font=fnt) <= maxw:
            cur += ch
        else:
            lines.append(cur)
            cur = ch
    if cur:
        lines.append(cur)
    return lines


def icon(d, kind, box, accent):
    """Simple flat shapes; each occupies the square box (x0, y0, x1, y1)."""
    x0, y0, x1, y1 = box
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    w = x1 - x0
    dark = tuple(max(0, c - 26) for c in accent)
    pale = tuple(min(255, c + 42) for c in accent)
    if kind == "coin":
        d.ellipse([x0 + w * .16, y0 + w * .16, x1 - w * .16, y1 - w * .16], fill=pale)
        d.ellipse([x0 + w * .16, y0 + w * .16, x1 - w * .16, y1 - w * .16], outline=accent, width=6)
        d.line([(cx, y0 + w * .32), (cx, y1 - w * .32)], fill=accent, width=6)
        d.line([(cx - w * .12, y0 + w * .44), (cx + w * .12, y0 + w * .44)], fill=accent, width=6)
        d.line([(cx - w * .12, y1 - w * .44), (cx + w * .12, y1 - w * .44)], fill=accent, width=6)
    elif kind == "receipt":
        d.rounded_rectangle([x0 + w * .26, y0 + w * .12, x1 - w * .26, y1 - w * .10],
                            radius=10, fill=(255, 255, 255), outline=accent, width=5)
        for i in range(3):
            yy = y0 + w * .30 + i * w * .13
            d.line([(x0 + w * .36, yy), (x1 - w * .36, yy)], fill=pale, width=7)
        d.line([(x0 + w * .36, y1 - w * .22), (x1 - w * .44, y1 - w * .22)], fill=accent, width=7)
    elif kind == "hand":
        # 一个人站在门口招手
        d.ellipse([cx - w * .16, y0 + w * .12, cx + w * .16, y0 + w * .44], fill=accent)
        d.rounded_rectangle([cx - w * .22, y0 + w * .46, cx + w * .22, y1 - w * .14],
                            radius=16, fill=dark)
        d.line([(cx + w * .18, y0 + w * .52), (x1 - w * .10, y0 + w * .34)], fill=accent, width=9)
        d.ellipse([x1 - w * .18, y0 + w * .24, x1 - w * .06, y0 + w * .36], fill=accent)
        for i in range(2):
            d.line([(x1 - w * .06 + i * 8, y0 + w * .10 + i * 6), (x1 - w * .02 + i * 8, y0 + w * .02 + i * 6)],
                   fill=pale, width=5)
    elif kind == "tag":
        d.polygon([(x0 + w * .20, y0 + w * .34), (cx + w * .06, y0 + w * .16),
                   (x1 - w * .18, y0 + w * .40), (x1 - w * .40, y1 - w * .18),
                   (x0 + w * .18, y1 - w * .40)], fill=pale, outline=accent)
        d.ellipse([x0 + w * .30, y0 + w * .30, x0 + w * .44, y0 + w * .44], fill=accent)
    elif kind == "card":
        d.rounded_rectangle([x0 + w * .16, y0 + w * .26, x1 - w * .16, y1 - w * .26],
                            radius=12, fill=(255, 255, 255), outline=accent, width=5)
        d.rounded_rectangle([x0 + w * .16, y0 + w * .38, x1 - w * .16, y0 + w * .50],
                            radius=6, fill=pale)
        d.ellipse([x0 + w * .26, y0 + w * .58, x0 + w * .38, y0 + w * .70], fill=accent)
    elif kind == "phone":
        d.rounded_rectangle([cx - w * .20, y0 + w * .12, cx + w * .20, y1 - w * .12],
                            radius=16, fill=(255, 255, 255), outline=accent, width=5)
        d.line([(cx - w * .08, y0 + w * .22), (cx + w * .08, y0 + w * .22)], fill=pale, width=7)
        d.ellipse([cx - w * .05, y1 - w * .24, cx + w * .05, y1 - w * .14], fill=accent)
    elif kind == "bus":
        d.rounded_rectangle([x0 + w * .16, y0 + w * .26, x1 - w * .16, y1 - w * .30],
                            radius=14, fill=(255, 255, 255), outline=accent, width=5)
        d.rounded_rectangle([x0 + w * .24, y0 + w * .34, x1 - w * .24, y0 + w * .56],
                            radius=8, fill=pale)
        for xx in (x0 + w * .26, x1 - w * .40):
            d.ellipse([xx, y1 - w * .38, xx + w * .14, y1 - w * .24], fill=accent)
    elif kind == "cup":
        # 鸡尾酒杯
        d.polygon([(x0 + w * .24, y0 + w * .24), (x1 - w * .24, y0 + w * .24),
                   (cx, y1 - w * .40)], fill=pale, outline=accent)
        d.line([(x0 + w * .24, y0 + w * .24), (x1 - w * .24, y0 + w * .24)], fill=accent, width=7)
        d.line([(cx, y1 - w * .40), (cx, y1 - w * .20)], fill=accent, width=7)
        d.line([(cx - w * .16, y1 - w * .20), (cx + w * .16, y1 - w * .20)], fill=accent, width=7)
        d.line([(cx + w * .06, y0 + w * .22), (cx + w * .16, y0 + w * .04)], fill=accent, width=6)
    elif kind == "bag":
        # 斜挎包
        d.arc([cx - w * .20, y0 + w * .12, cx + w * .20, y0 + w * .54],
              start=180, end=360, fill=accent, width=7)
        d.rounded_rectangle([x0 + w * .20, y0 + w * .38, x1 - w * .20, y1 - w * .12],
                            radius=14, fill=(255, 255, 255), outline=accent, width=5)
        d.rounded_rectangle([cx - w * .05, y0 + w * .54, cx + w * .05, y0 + w * .66],
                            radius=5, fill=dark)
    elif kind == "taxi":
        # 出租车
        d.rounded_rectangle([x0 + w * .12, y0 + w * .44, x1 - w * .12, y1 - w * .22],
                            radius=14, fill=(255, 255, 255), outline=accent, width=5)
        d.rounded_rectangle([x0 + w * .30, y0 + w * .26, x1 - w * .30, y0 + w * .48],
                            radius=10, fill=pale, outline=accent, width=4)
        d.rounded_rectangle([cx - w * .09, y0 + w * .14, cx + w * .09, y0 + w * .28],
                            radius=5, fill=accent)
        for xx in (x0 + w * .22, x1 - w * .38):
            d.ellipse([xx, y1 - w * .34, xx + w * .16, y1 - w * .18], fill=accent)
    elif kind == "camera":
        # 相机
        d.rounded_rectangle([x0 + w * .12, y0 + w * .30, x1 - w * .12, y1 - w * .20],
                            radius=12, fill=(255, 255, 255), outline=accent, width=5)
        d.rounded_rectangle([cx - w * .14, y0 + w * .18, cx + w * .14, y0 + w * .34],
                            radius=6, fill=pale)
        d.ellipse([cx - w * .17, y0 + w * .40, cx + w * .17, y1 - w * .26],
                  outline=accent, width=6)
        d.ellipse([x1 - w * .30, y0 + w * .38, x1 - w * .24, y0 + w * .44], fill=accent)
    elif kind == "home":
        # 房子
        d.polygon([(cx, y0 + w * .12), (x1 - w * .14, y0 + w * .42),
                   (x0 + w * .14, y0 + w * .42)], fill=pale, outline=accent)
        d.rounded_rectangle([x0 + w * .22, y0 + w * .40, x1 - w * .22, y1 - w * .12],
                            radius=8, fill=(255, 255, 255), outline=accent, width=5)
        d.rounded_rectangle([cx - w * .07, y1 - w * .36, cx + w * .07, y1 - w * .12],
                            radius=4, fill=accent)
    elif kind == "key":
        # 钥匙
        d.ellipse([x0 + w * .14, y0 + w * .26, x0 + w * .52, y0 + w * .64],
                  outline=accent, width=9)
        d.line([(x0 + w * .50, y0 + w * .45), (x1 - w * .12, y0 + w * .45)], fill=accent, width=9)
        d.line([(x1 - w * .30, y0 + w * .45), (x1 - w * .30, y1 - w * .26)], fill=accent, width=9)
        d.line([(x1 - w * .12, y0 + w * .45), (x1 - w * .12, y1 - w * .20)], fill=accent, width=9)
    elif kind == "doc":
        # 登记簿/文件
        d.rounded_rectangle([x0 + w * .22, y0 + w * .12, x1 - w * .22, y1 - w * .12],
                            radius=10, fill=(255, 255, 255), outline=accent, width=5)
        for i in range(3):
            yy = y0 + w * .28 + i * w * .12
            d.line([(x0 + w * .32, yy), (x1 - w * .32, yy)], fill=pale, width=7)
        d.line([(x0 + w * .32, y1 - w * .26), (cx - w * .02, y1 - w * .26)], fill=accent, width=8)
        d.line([(cx - w * .02, y1 - w * .26), (x1 - w * .30, y0 + w * .58)], fill=accent, width=8)
    elif kind == "bank":
        d.polygon([(cx, y0 + w * .14), (x1 - w * .14, y0 + w * .36),
                   (x0 + w * .14, y0 + w * .36)], fill=pale, outline=accent)
        for i in range(3):
            xx = x0 + w * .26 + i * w * .18
            d.rounded_rectangle([xx, y0 + w * .40, xx + w * .08, y1 - w * .26], radius=5, fill=accent)
        d.rounded_rectangle([x0 + w * .14, y1 - w * .24, x1 - w * .14, y1 - w * .14],
                            radius=6, fill=accent)
    elif kind == "chat":
        # 对话气泡
        d.rounded_rectangle([x0 + w * .14, y0 + w * .18, x1 - w * .14, y1 - w * .34],
                            radius=18, fill=(255, 255, 255), outline=accent, width=5)
        d.polygon([(x0 + w * .28, y1 - w * .36), (x0 + w * .46, y1 - w * .36),
                   (x0 + w * .26, y1 - w * .08)], fill=accent)
        for i in range(3):
            ox = x0 + w * .26 + i * w * .18
            d.ellipse([ox, cy - w * .06, ox + w * .11, cy + w * .05], fill=pale)
    elif kind == "flame":
        # 暖气片（地暖常配的散热器）
        d.rounded_rectangle([x0 + w * .14, y0 + w * .34, x1 - w * .14, y1 - w * .14],
                            radius=10, fill=(255, 255, 255), outline=accent, width=5)
        for i in range(4):
            xx = x0 + w * .22 + i * w * .16
            d.line([(xx, y0 + w * .40), (xx, y1 - w * .20)], fill=pale, width=6)
        d.arc([cx - w * .28, y0 + w * .04, cx - w * .02, y0 + w * .32],
              start=200, end=340, fill=accent, width=5)
        d.arc([cx + w * .02, y0 + w * .04, cx + w * .28, y0 + w * .32],
              start=200, end=340, fill=accent, width=5)
    elif kind == "droplet":
        # 水滴
        d.ellipse([cx - w * .26, y0 + w * .38, cx + w * .26, y1 - w * .10],
                  fill=pale, outline=accent, width=5)
        d.polygon([(cx, y0 + w * .10), (cx + w * .22, y0 + w * .54),
                   (cx - w * .22, y0 + w * .54)], fill=pale, outline=accent)
        d.line([(cx - w * .12, y1 - w * .34), (cx - w * .14, y1 - w * .48)],
               fill=(255, 255, 255), width=5)
    elif kind == "snow":
        # 雪花
        for i in range(3):
            ang = math.radians(90 + i * 60)
            dx, dy = math.cos(ang), math.sin(ang)
            d.line([(cx - dx * w * .40, cy - dy * w * .40), (cx + dx * w * .40, cy + dy * w * .40)],
                   fill=accent, width=7)
            for t in (.22, -.22):
                bx, by = cx + dx * w * .40 * t, cy + dy * w * .40 * t
                for s in (1, -1):
                    ba = ang + s * math.radians(40)
                    d.line([(bx, by), (bx + math.cos(ba) * w * .16, by + math.sin(ba) * w * .16)],
                           fill=pale, width=5)
        d.ellipse([cx - w * .05, cy - w * .05, cx + w * .05, cy + w * .05], fill=accent)
    elif kind == "coat":
        # 羽绒服
        d.rounded_rectangle([x0 + w * .18, y0 + w * .26, x1 - w * .18, y1 - w * .10],
                            radius=14, fill=(255, 255, 255), outline=accent, width=5)
        d.rounded_rectangle([cx - w * .16, y0 + w * .12, cx + w * .16, y0 + w * .32],
                            radius=9, fill=pale, outline=accent, width=4)
        for i in range(3):
            yy = y0 + w * .46 + i * w * .16
            d.line([(x0 + w * .24, yy), (x1 - w * .24, yy)], fill=pale, width=5)
        d.line([(cx, y0 + w * .34), (cx, y1 - w * .16)], fill=accent, width=4)
        d.line([(cx - w * .16, y0 + w * .12), (cx - w * .06, y0 + w * .30)], fill=accent, width=5)
        d.line([(cx + w * .16, y0 + w * .12), (cx + w * .06, y0 + w * .30)], fill=accent, width=5)
    elif kind == "suitcase":
        # 行李箱
        d.rounded_rectangle([cx - w * .13, y0 + w * .10, cx + w * .13, y0 + w * .30],
                            radius=6, fill=(255, 255, 255), outline=accent, width=5)
        d.rounded_rectangle([x0 + w * .12, y0 + w * .28, x1 - w * .12, y1 - w * .18],
                            radius=12, fill=(255, 255, 255), outline=accent, width=5)
        d.line([(cx - w * .12, y0 + w * .34), (cx - w * .12, y1 - w * .24)], fill=pale, width=8)
        d.line([(cx + w * .12, y0 + w * .34), (cx + w * .12, y1 - w * .24)], fill=pale, width=8)
        for xx in (x0 + w * .24, x1 - w * .30):
            d.ellipse([xx, y1 - w * .20, xx + w * .06, y1 - w * .14], fill=accent)
    elif kind == "clock":
        # 时钟
        d.ellipse([cx - w * .34, cy - w * .34, cx + w * .34, cy + w * .34],
                  fill=(255, 255, 255), outline=accent, width=6)
        d.line([(cx, cy), (cx, cy - w * .20)], fill=accent, width=7)
        d.line([(cx, cy), (cx + w * .18, cy + w * .10)], fill=accent, width=7)
        for i in range(4):
            ang = math.radians(90 * i)
            d.line([(cx + math.cos(ang) * w * .26, cy + math.sin(ang) * w * .26),
                    (cx + math.cos(ang) * w * .31, cy + math.sin(ang) * w * .31)], fill=pale, width=4)
    elif kind == "plane":
        # 机票（带缺口的登机牌）
        d.rounded_rectangle([x0 + w * .10, y0 + w * .24, x1 - w * .10, y1 - w * .24],
                            radius=8, fill=(255, 255, 255), outline=accent, width=5)
        d.ellipse([cx - w * .30, cy - w * .07, cx - w * .16, cy + w * .07], fill=accent)
        d.ellipse([cx + w * .16, cy - w * .07, cx + w * .30, cy + w * .07], fill=accent)
        d.line([(cx, y0 + w * .30), (cx, y1 - w * .30)], fill=accent, width=4)
        d.line([(x0 + w * .20, y0 + w * .40), (cx - w * .10, y0 + w * .40)], fill=pale, width=6)
        d.line([(x0 + w * .20, y0 + w * .56), (cx - w * .10, y0 + w * .56)], fill=pale, width=6)
        d.line([(cx + w * .10, y0 + w * .48), (x1 - w * .20, y0 + w * .48)], fill=pale, width=6)
    elif kind == "pin":
        # 地图定位针
        d.ellipse([cx - w * .26, y0 + w * .12, cx + w * .26, y0 + w * .64],
                  fill=pale, outline=accent, width=5)
        d.polygon([(cx - w * .18, y0 + w * .52), (cx + w * .18, y0 + w * .52),
                   (cx, y1 - w * .10)], fill=pale, outline=accent)
        d.ellipse([cx - w * .10, y0 + w * .28, cx + w * .10, y0 + w * .48], fill=(255, 255, 255))
        d.ellipse([cx - w * .05, y0 + w * .33, cx + w * .05, y0 + w * .43], fill=accent)
    elif kind == "shield":
        # 盾牌（拒绝/提醒）
        d.polygon([(cx, y0 + w * .10), (x1 - w * .16, y0 + w * .26),
                   (x1 - w * .22, y1 - w * .34), (cx, y1 - w * .08),
                   (x0 + w * .22, y1 - w * .34), (x0 + w * .16, y0 + w * .26)],
                  fill=(255, 255, 255), outline=accent, width=6)
        d.line([(cx - w * .14, cy - w * .02), (cx - w * .02, cy + w * .10)], fill=accent, width=7)
        d.line([(cx - w * .02, cy + w * .10), (cx + w * .16, cy - w * .16)], fill=accent, width=7)


def build(card):
    im = soft_circles(gradient(card["top"], card["bottom"]), card["accent"])
    d = ImageDraw.Draw(im)
    accent = card["accent"]

    f_kick = font(38, bold=False)
    f_title = font(96)
    f_bullet = font(48, bold=False)

    # top kicker
    d.text((90, 96), card["kicker"], font=f_kick, fill=accent)
    d.line([(90, 158), (90 + 120, 158)], fill=accent, width=5)
    if card.get("highlight"):
        d.rounded_rectangle([W - 196, 92, W - 90, 118], radius=13,
                            fill=card["highlight"])

    # title block
    y = 210
    for line in card["title"].split("\n"):
        d.text((90, y), line, font=f_title, fill=(28, 34, 40))
        y += 122
    y += 40

    # bullets
    panel_top = y + 16
    panel_bot = H - 214
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(layer).rounded_rectangle([70, panel_top, W - 70, panel_bot],
                                            radius=36, fill=(255, 255, 255, 120))
    im.paste(Image.alpha_composite(im.convert("RGBA"), layer).convert("RGB"), (0, 0))
    d = ImageDraw.Draw(im)

    n = len(card["bullets"])
    step = (panel_bot - panel_top - 40) / n
    for i, (kind, text) in enumerate(card["bullets"]):
        top = panel_top + 20 + i * step
        cy = top + step / 2
        icon(d, kind, (104, cy - 42, 104 + 84, cy + 42), accent)
        lines = wrap(d, text, f_bullet, 700)
        ty = cy - (len(lines) * 62) / 2
        for ln in lines:
            d.text((214, ty), ln, font=f_bullet, fill=(52, 60, 68))
            ty += 62
        if i < n - 1:
            d.line([(110, top + step - 2), (W - 110, top + step - 2)],
                   fill=accent + (0,) if False else (236, 240, 242), width=2)

    # bottom mark
    d.line([(90, H - 132), (W - 90, H - 132)], fill=accent, width=3)
    d.text((90, H - 110), "旅韩助手", font=font(40, bold=False), fill=accent)
    d.text((W - 90, H - 110), "小编整理 · 仅供参考", font=font(30, bold=False),
           fill=(128, 136, 144), anchor="ra")

    os.makedirs(OUT_DIR, exist_ok=True)
    path = os.path.join(OUT_DIR, card["file"])
    im.save(path, "JPEG", quality=88, optimize=True, progressive=True)
    print("wrote", path, im.size)


if __name__ == "__main__":
    for c in CARDS:
        build(c)
