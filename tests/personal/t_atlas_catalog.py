# -*- coding: utf-8 -*-
"""Atlas Cloud (personal edition, 2026-12-09): the model map, the public list/schema sync, which of our models
are open, and how Atlas's own size lists sort into our tiers and ratios. The fixtures are Atlas's real public
list and schemas of 2026-12-09, served by a stand-in server. No key, no money.
usage: python tests/personal/t_atlas_catalog.py"""
import copy
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from _h import FakeHTTP, check, done, isolate, run_py  # noqa: E402

P = isolate("personal")
FIX = os.path.join(HERE, "fixtures", "atlas")
LIST = json.load(open(os.path.join(FIX, "models.json"), encoding="utf-8"))


def serve(list_obj, broken=()):
    """A stand-in for api.atlascloud.ai + static.atlascloud.ai. `broken`: ids whose schema answers 404."""
    fake = FakeHTTP({})
    routes = fake.routes            # FakeHTTP keeps its own copy of the table - add to that one
    data = copy.deepcopy(list_obj)
    for it in data["data"]:
        name = it["model"].replace("/", "__") + ".json"
        it["schema"] = fake.base + "/schemas/" + name
        if it["model"] in broken:
            continue
        fp = os.path.join(FIX, "schemas", name)
        if os.path.exists(fp):
            body = json.load(open(fp, encoding="utf-8"))
            routes[("GET", "/schemas/" + name)] = (lambda b: (lambda req: (200, b)))(body)
    routes[("GET", "/api/v1/models")] = lambda req: (200, data)
    os.environ["NANOBANANA_TEST_ATLAS_BASE"] = fake.base
    return fake


import atlas  # noqa: E402

fake = serve(LIST)
cat = atlas.fetch_catalog()
mapped = {v for m in atlas.MODELS.values() for v in (m["t2i"], m["edit"])}
check("only mapped ids are kept", set(cat["models"]) <= mapped and len(cat["models"]) == 28, len(cat["models"]))
check("the list call carried no key", all("authorization" not in r.headers for r in fake.calls))
check("open: seedream 5.5", atlas.model_state(cat, "seedream-5-5-261028") == {"open": True, "why": ""})
check("open: every mapped model but NB3",
      all(atlas.model_state(cat, m)["open"] for m in atlas.MODELS if m != "gemini-nano-banana-3"))
check("NB3 not listed -> locked", atlas.model_state(cat, "gemini-nano-banana-3") == {"open": False, "why": "아틀라스에 아직 없음"})
check("no catalog -> locked", atlas.model_state(None, "gpt-image-2")["why"] == "아틀라스 목록을 받지 못했어요")
check("a model we do not map is never open", atlas.model_state(cat, "seedream-9")["open"] is False)

# NB3 appears: with Nano Banana 2.1's fields it opens, with other fields it stays locked
def with_nb3(field_source):
    lst = copy.deepcopy(LIST)
    for task in ("text-to-image", "edit"):
        src = next(it for it in LIST["data"] if it["model"] == "google/%s/%s" % (field_source, task))
        it = dict(src, model="google/nano-banana-3/%s" % task)
        lst["data"].append(it)
    return lst


fake.stop()
fake = serve(with_nb3("nano-banana-2.1"))
for task in ("text-to-image", "edit"):      # the stand-in serves 2.1's schema under NB3's name
    src = os.path.join(FIX, "schemas", "google__nano-banana-2.1__%s.json" % task)
    fake.routes[("GET", "/schemas/google__nano-banana-3__%s.json" % task)] = (lambda b: (lambda req: (200, b)))(
        json.load(open(src, encoding="utf-8")))
cat_nb3 = atlas.fetch_catalog()
check("NB3 listed with the gemini shape -> open", atlas.model_state(cat_nb3, "gemini-nano-banana-3")["open"])
fake.stop()
fake = serve(with_nb3("nano-banana-2.1"))
odd = json.load(open(os.path.join(FIX, "schemas", "openai__gpt-image-2__text-to-image.json"), encoding="utf-8"))
for task in ("text-to-image", "edit"):
    fake.routes[("GET", "/schemas/google__nano-banana-3__%s.json" % task)] = lambda req: (200, odd)
cat_odd = atlas.fetch_catalog()
check("NB3 listed with another shape -> update needed",
      atlas.model_state(cat_odd, "gemini-nano-banana-3") == {"open": False, "why": "아틀라스 형식이 바뀌어 업데이트가 필요해요"})
fake.stop()

fake = serve(LIST, broken={"openai/gpt-image-2.6-flare/text-to-image"})
cat_b = atlas.fetch_catalog()
check("a broken schema locks only that model",
      atlas.model_state(cat_b, "gpt-image-2.6-flare") == {"open": False, "why": "아틀라스 형식이 바뀌어 업데이트가 필요해요"}
      and atlas.model_state(cat_b, "gpt-image-2")["open"])
fake.stop()

lst = copy.deepcopy(LIST)
lst["data"] = [it for it in lst["data"] if not it["model"].startswith("openai/gpt-image-2.5-flare/")]
fake = serve(lst)
cat_gone = atlas.fetch_catalog()
check("taken off Atlas -> 아틀라스에서 지금 쓸 수 없어요",
      atlas.model_state(cat_gone, "gpt-image-2.5-flare") == {"open": False, "why": "아틀라스에서 지금 쓸 수 없어요"})
fake.stop()

check("tiers", atlas.size_tier("seedream", 1776, 1328) == "1.5K" and atlas.size_tier("gpt", 1024, 1536) == "1K"
      and atlas.size_tier("gpt", 2048, 1152) == "2K" and atlas.size_tier("seedream", 2880, 2880) == "4K"
      and atlas.size_tier("seedream", 1024, 1024) == "1K" and atlas.size_tier("gpt", 3840, 2160) == "4K")

c = atlas.combos(cat, "seedream-5-5-261028", edit=True)
check("seedream 5.5 edit 4K 16:9 = 3840*2160", c["tiers"]["4K"]["16:9"] == "3840*2160", c["tiers"].get("4K"))
check("seedream 5.5 edit refs: reference_images, 10", c["ref_field"] == "reference_images" and c["max_refs"] == 10)
check("seedream 5.5 has a background", c["background"] is True)
c = atlas.combos(cat, "seedream-5-0-pro-260628", edit=True)
check("seedream 5.0 pro edit refs field is `images`", c["ref_field"] == "images")
check("seedream 5.0 pro 1.5K 4:3 = Atlas's own 1776*1328", c["tiers"]["1.5K"]["4:3"] == "1776*1328", c["tiers"].get("1.5K"))
c = atlas.combos(cat, "gpt-image-2.6-sunburst", edit=False)
check("gpt 2.6: no 1K 16:9, 4K 16:9 = 3840x2160, no gif, auto size",
      "16:9" not in c["tiers"].get("1K", {}) and c["tiers"]["4K"]["16:9"] == "3840x2160"
      and "gif" not in c["formats"] and c["auto"], c)
check("gpt 2.6 qualities from Atlas", c["qualities"] == ["auto", "low", "medium", "high", "xhigh", "max"], c["qualities"])
c = atlas.combos(cat, "gpt-image-2.5-flare", edit=True)
check("gpt 2.5 flare edit has no 1K 1:1", "1:1" not in c["tiers"].get("1K", {}), c["tiers"].get("1K"))
c = atlas.combos(cat, "gemini-3-pro-image", edit=False)
check("nano banana pro: 1K/2K/4K, no auto", set(c["tiers"]) == {"1K", "2K", "4K"} and not c["auto"], c)
c = atlas.combos(cat, "gemini-nano-banana-2.1", edit=False)
check("nano banana 2.1: auto + 1:8", c["auto"] and "1:8" in c["tiers"]["4K"])
c = atlas.combos(cat, "gemini-2.5-flash-image", edit=False)
check("nano banana (2.5): no resolution field -> 1K only", set(c["tiers"]) == {"1K"}, c["tiers"].keys())
check("combos of a closed model -> None", atlas.combos(cat, "gemini-nano-banana-3", edit=False) is None)

dd = os.path.join(P["work"], "cache")
os.makedirs(dd)
atlas.save_cached(dd, cat)
check("cache round trip", atlas.load_cached(dd)["models"] == cat["models"])
check("no cache -> None", atlas.load_cached(os.path.join(P["work"], "nothing")) is None)

r = run_py("personal", "import sys, json, os; os.environ['NANOBANANA_TEST_ATLAS_BASE'] = 'http://127.0.0.1:9'; "
                       "sys.frozen = True; import atlas; print(json.dumps({'base': atlas.api_base()}))")
check("frozen ignores the test base", r.get("base") == "https://api.atlascloud.ai", r)
done()
