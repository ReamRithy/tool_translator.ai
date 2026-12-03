import sys
sys.path.insert(0, ".")
from modules.translator import Translator

t = Translator()

texts = [
    "你知道世界上社坟最远的导弹是什麼导弹嗎?",
    "雄压力的BM2要兵营都管火前跑42公里",
    "哈赛克斯坦的BM2要兵营都管火前跑42公里",
    "捷克的RM70都管火箭跑45公里",
    "宝家利亚的原点有短程弹到导弹120公里",
    "孟加拉谷的C802反键导弹120公里",
    "阿根廳的飞鱼反键导弹180公里",
    "孟蘭的海馬似火箭跑220公里",
]

print(f"Translating {len(texts)} lines...")
def cb(msg): print(" ", msg)

results = t.translate_batch(texts, source_lang="auto", progress_cb=cb)

print("\n=== Results ===")
for orig, khmer in zip(texts, results):
    status = "✅" if khmer else "❌"
    print(f"  {status} {orig[:25]!r}")
    print(f"     -> {khmer!r}")
