"""Seed 5 demo stores for #30 OPC 比赛验收。"""
import asyncio, uuid
from empire.common.db import init_db, OPCStore, OPCStoreProduct, SessionLocal


def _slug(name: str) -> str:
    return f"{name}-{uuid.uuid4().hex[:4]}"


DEMO_STORES = [
    {
        "shop_name": "阿兰手作",
        "owner_name": "阿兰",
        "tagline": "复古精致的手工饰品小铺",
        "description": "阿兰在黎黄陂路做了五年手工饰品，每一件珍珠手链都是亲手串成的。耳环上的小珠子有时不对称，那是手作的痕迹。",
        "style_keywords": ["复古", "精致", "少女心"],
        "accent_color": "#9b59b6",
        "sentences": ["我叫阿兰，在黎黄陂路经营一家手工饰品店。", "我主要卖珍珠手链、原创耳饰和手工项链。", "我的风格是复古、精致，主要面向年轻女性。"],
        "kb": {
            "owner": "阿兰", "greeting": "欢迎来到阿兰手作～ 挑到喜欢的记得跟我说哦！",
            "faq": [
                {"q": "可以定制吗？", "a": "可以的，定制款需要提前3天联系，图案可以自己选。"},
                {"q": "珍珠是真的吗？", "a": "淡水珍珠，每颗都有天然纹理，这正是手作的温度。"},
                {"q": "怎么保养？", "a": "避免碰水和化妆品，不用时放回密封袋就好。"},
                {"q": "营业时间？", "a": "黎黄陂路市集每周六周日 10:00-19:00。"},
            ],
            "not_covered": "这个问题不太确定，建议直接找阿兰问一下哦～",
        },
        "products": [
            {"name": "复古珍珠手链", "category": "手链", "description": "米白色淡水珍珠，每颗略有不同。", "price": "￥128", "stock": "现货 8 条", "highlights": ["天然珍珠", "手工串制", "复古款式"]},
            {"name": "星星耳饰一对", "category": "耳饰", "description": "银色小星星配珍珠，日常上班也能戴。", "price": "￥98", "stock": "现货 12 对", "highlights": ["925银针", "不易过敏", "日常百搭"]},
            {"name": "郁金香项链", "category": "项链", "description": "小颗珍珠绕成郁金香形状。", "price": "￥168", "stock": "现货 3 条", "highlights": ["限量款", "独家设计"]},
            {"name": "珍珠戒指", "category": "戒指", "description": "开口设计，大部分手指能戴。", "price": "￥78", "stock": "现货 5 个", "highlights": ["开口可调", "极简风"]},
            {"name": "复古风毛衣链", "category": "项链", "description": "长链配小吊坠，搭毛衣很好看。", "price": "￥148", "stock": "需预定", "highlights": ["秋冬百搭", "可定制长度"]},
        ],
    },
    {
        "shop_name": "老武汉味道",
        "owner_name": "陈师傅",
        "tagline": "老武汉的热干面和小面窝",
        "description": "陈师傅在黎黄陂路支了八年的摊子。热干面的芝麻酱是家里传的配方，小面窝每天早上现炸。",
        "style_keywords": ["地道", "老武汉", "烟火气"],
        "accent_color": "#e67e22",
        "sentences": ["我叫陈师傅，在黎黄陂路做热干面和小面窝。", "我做了八年，芝麻酱是家传的配方。", "每天早上六点起来炸小面窝。"],
        "kb": {
            "owner": "陈师傅", "greeting": "来了？趁热吃！",
            "faq": [
                {"q": "几点开门？", "a": "早上6:30到晚上19:00，面窝卖完就收。"},
                {"q": "可以加辣吗？", "a": "当然可以，我家有自制的红油，香得很。"},
                {"q": "附近可以坐吗？", "a": "市集里有休息的地方，端过去就行。"},
                {"q": "有打包吗？", "a": "可以，我给你装盒里，芝麻酱单独装不坨。"},
            ],
            "not_covered": "这个问题我不确定，要不你直接问我老婆子？",
        },
        "products": [
            {"name": "热干面", "category": "主食", "description": "家传芝麻酱配方，现拌现吃。", "price": "￥8", "stock": "随时有", "highlights": ["家传配方", "现熬芝麻酱", "经典武汉味"]},
            {"name": "小面窝", "category": "小吃", "description": "现炸，外酥里软，刚出锅最好吃。", "price": "￥5/2个", "stock": "现炸中", "highlights": ["现点现炸", "外酥里嫩"]},
            {"name": "蛋酒", "category": "饮品", "description": "糯米酒冲鸡蛋，武汉人早餐标配。", "price": "￥6", "stock": "随时有", "highlights": ["传统做法", "暖身暖胃"]},
            {"name": "面窝礼盒", "category": "礼盒", "description": "做好的小面窝真空包装带回去，朋友都说好吃。", "price": "￥28/盒", "stock": "提前预定", "highlights": ["真空包装", "送亲戚朋友"]},
            {"name": "芝麻酱瓶装", "category": "调料", "description": "我家热干面的同款芝麻酱，回家自己拌。", "price": "￥25/瓶", "stock": "现货", "highlights": ["家传配方", "无添加"]},
        ],
    },
    {
        "shop_name": "木木陶舍",
        "owner_name": "木木",
        "tagline": "每个人都能做的陶艺小铺",
        "description": "木木在黎黄陂路开了一间陶艺小店，客人可以自己动手做杯子和碗，烧好后寄回家。",
        "style_keywords": ["手作", "治愈", "陶艺"],
        "accent_color": "#7f8c8d",
        "sentences": ["我叫木木，在黎黄陂路开陶艺小店。", "客人可以自己动手做杯子碗，烧好寄回家。", "想给女朋友做个杯子，来我这里准没错。"],
        "kb": {
            "owner": "木木", "greeting": "来啦～ 想做个什么？我教你！",
            "faq": [
                {"q": "零基础可以做吗？", "a": "完全可以！我先示范，跟着做就好。"},
                {"q": "做好后多久能拿？", "a": "烧窑一般 5-7 天，我会微信通知你来取或寄快递。"},
                {"q": "多少钱？", "a": "根据作品大小，杯子 128 起，大花盆 280，包含材料费和烧制费。"},
                {"q": "可以在上面刻字吗？", "a": "可以的，刻在底部不会磨掉。"},
            ],
            "not_covered": "这个我不太清楚，我帮你问下木木老师～",
        },
        "products": [
            {"name": "手捏马克杯", "category": "DIY体验", "description": "自己捏一个杯子，刻上名字送给Ta。", "price": "￥128", "stock": "随时可体验", "highlights": ["自己动手", "可刻字", "烧窑5天"]},
            {"name": "小陶罐", "category": "DIY体验", "description": "可爱的小陶罐，用来放首饰或种多肉。", "price": "￥98", "stock": "随时可体验", "highlights": ["多用途", "适合新手"]},
            {"name": "陶艺体验课 (2人)", "category": "体验套餐", "description": "周末双人体验，含材料费和烧制费。", "price": "￥388", "stock": "需预约", "highlights": ["周末专属", "适合情侣/闺蜜"]},
            {"name": "成品小花盆", "category": "成品", "description": "木木亲手做的多肉花盆，釉色温柔。", "price": "￥68", "stock": "现货 20 个", "highlights": ["木木制品", "釉色随机", "一物一拍"]},
            {"name": "定制毕业礼物", "category": "定制", "description": "全班签名刻在瓷盘上，烧好每人一个。", "price": "￥待确认", "stock": "提前2周预定", "highlights": ["班级纪念", "瓷盘烧制", "每人一份"]},
        ],
    },
    {
        "shop_name": "花间集",
        "owner_name": "小雨",
        "tagline": "街角的一束花",
        "description": "小雨每天早上去市场挑花，下午在市集摆摊。花都是当天进的，新鲜不隔夜。",
        "style_keywords": ["清新", "浪漫", "花艺"],
        "accent_color": "#e84393",
        "sentences": ["我叫小雨，每天早上去市场挑花。", "花都是当天进的，新鲜不隔夜。", "你说个预算，我给你搭一束好看的。"],
        "kb": {
            "owner": "小雨", "greeting": "今天的花好新鲜呀～ 来挑一束？",
            "faq": [
                {"q": "可以帮我搭配吗？", "a": "当然可以，告诉我送给谁、什么场合，我帮你选。"},
                {"q": "一般多少钱一束？", "a": "小束 38-58，中束 88-128，大束要看花材。"},
                {"q": "能放多久？", "a": "当天进的花，插水里能放 5-7 天。"},
                {"q": "有包装吗？", "a": "免费帮你包成小清新风，也可以加钱升级。"},
            ],
            "not_covered": "这个我不太确定，要不我帮你问一下？",
        },
        "products": [
            {"name": "每日推荐花束", "category": "花束", "description": "小雨今天挑的最新鲜的花，搭成一束。", "price": "￥58起", "stock": "当日限量", "highlights": ["当日进货", "新鲜保证", "小雨手搭"]},
            {"name": "生日惊喜花束", "category": "花束", "description": "红玫瑰+配花，大小可选。", "price": "￥168-388", "stock": "提前1小时", "highlights": ["可加气球", "可选卡片"]},
            {"name": "向日葵一束", "category": "单品", "description": "单支或一束向日葵，送给加油的人。", "price": "￥15/支", "stock": "现货", "highlights": ["新鲜向日", "阳光感"]},
            {"name": "小清新桌花", "category": "桌花", "description": "放在办公桌或餐桌，让人开心一整天。", "price": "￥38", "stock": "每日10束", "highlights": ["小而精致", "每日进货"]},
            {"name": "包月鲜花", "category": "订阅", "description": "每周送一束花到你桌上，心情变好。", "price": "￥199/月", "stock": "长期订阅", "highlights": ["4周不重样", "每周送达", "可指定风格"]},
        ],
    },
    {
        "shop_name": "城市记忆",
        "owner_name": "阿明",
        "tagline": "把武汉装进口袋里",
        "description": "阿明收集武汉老物件十几年，在市集摆摊卖自己画的明信片、印的帆布袋和收来的老邮票。",
        "style_keywords": ["文创", "怀旧", "武汉"],
        "accent_color": "#2c3e50",
        "sentences": ["我叫阿明，收集武汉老物件十几年。", "我自己画图做明信片和帆布袋。", "想给外地朋友带个武汉的小礼物，来我这里就对了。"],
        "kb": {
            "owner": "阿明", "greeting": "欢迎来看武汉老物件～ 每一件都有故事。",
            "faq": [
                {"q": "明信片多少钱？", "a": "一套 8 张，都是武汉老建筑，￥25。"},
                {"q": "可以帮忙寄吗？", "a": "当然可以，给我地址我帮你寄全国。"},
                {"q": "帆布袋多大？", "a": "A4 能装，日常逛街购物都好用。"},
                {"q": "老邮票是真的吗？", "a": "都是真邮票，从老集邮家手里收来的，带原封袋。"},
            ],
            "not_covered": "这个问题我不太确定，让我想想……",
        },
        "products": [
            {"name": "黎黄陂路手绘明信片", "category": "明信片", "description": "8张一套，黎黄陂路的老洋房手绘。", "price": "￥25", "stock": "现货充足", "highlights": ["8张一套", "手绘原稿", "武汉特色"]},
            {"name": "黄鹤楼帆布袋", "category": "帆布袋", "description": "黄鹤楼线稿印在米白色帆布上。", "price": "￥38", "stock": "现货", "highlights": ["米白帆布", "日常好用", "武汉地标"]},
            {"name": "武汉方言贴纸", "category": "贴纸", "description": "12张贴纸，都是武汉日常说的话。", "price": "￥12", "stock": "现货", "highlights": ["12张/套", "武汉方言", "送礼自用"]},
            {"name": "老武汉邮票套组", "category": "老物件", "description": "1980-1990年代武汉主题邮票。", "price": "￥68/套", "stock": "限量 5 套", "highlights": ["真品邮票", "带原封袋", "可收藏"]},
            {"name": "东湖书签一套", "category": "书签", "description": "东湖四季图做的书签，6张。", "price": "￥18", "stock": "现货", "highlights": ["6张/套", "四季东湖", "读书伴侣"]},
        ],
    },
]


async def main():
    await init_db()
    async with SessionLocal() as session:
        # 清旧 demo（可选）
        from sqlalchemy import delete
        await session.execute(delete(OPCStoreProduct))
        await session.execute(delete(OPCStore))

        for d in DEMO_STORES:
            store = OPCStore(
                slug=_slug(d["shop_name"]),
                shop_name=d["shop_name"], owner_name=d["owner_name"],
                tagline=d["tagline"], description=d["description"],
                style_keywords=d["style_keywords"], raw_input=d["sentences"],
                knowledge_base=d["kb"], accent_color=d["accent_color"],
                status="live",
            )
            session.add(store)
            await session.flush()
            for i, p in enumerate(d["products"]):
                session.add(OPCStoreProduct(
                    store_id=store.id, name=p["name"], category=p["category"],
                    description=p["description"], price=p["price"], stock=p["stock"],
                    highlights=p["highlights"], sort_order=i,
                ))
        await session.commit()

        # 统计
        from sqlalchemy import select, func
        r = await session.execute(select(func.count()).select_from(OPCStore))
        cnt = r.scalar()
        print(f"已写入 {cnt} 家 demo 店铺")


if __name__ == "__main__":
    asyncio.run(main())
