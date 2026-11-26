from scdata.search import Match, NameIndex, normalize, pick


def test_normalize_strips_case_space_punctuation():
    assert normalize("P4-AR  Rifle") == "p4arrifle"
    assert normalize("德雷克 黑弯刀") == "德雷克黑弯刀"
    assert normalize('Gallant "Boneyard"') == "gallantboneyard"
    assert normalize("ＣＵＴＬＡＳＳ") == "cutlass"  # 全角
    assert normalize("DRAK_Cutlass_Black") == "drakcutlassblack"


def _index() -> NameIndex[str]:
    index: NameIndex[str] = NameIndex()
    index.add("cutlass-black", ["Cutlass Black", "Drake Cutlass Black", "德雷克 黑弯刀", "黑弯刀"])
    index.add("cutlass-black-bis", ["Cutlass Black", "Drake Cutlass Black", "黑弯刀"], penalty=0.5)
    index.add("cutlass-red", ["Cutlass Red", "德雷克 红弯刀", "红弯刀"])
    index.add("carrack", ["Carrack", "铁砧 克拉克"])
    return index


def test_exact_match_scores_100_and_wins():
    matches = _index().search("黑弯刀")
    assert matches[0] == Match("cutlass-black", 100.0)
    # 变体扣了分，所以基础款是唯一的精确结果
    assert pick(matches) == "cutlass-black"


def test_substring_match_lists_all_candidates():
    matches = _index().search("弯刀")
    assert {m.item for m in matches} == {"cutlass-black", "cutlass-black-bis", "cutlass-red"}
    assert pick(matches) is None


def test_fuzzy_match_tolerates_typo():
    matches = _index().search("Carack")
    assert matches and matches[0].item == "carrack"


def test_no_match_returns_empty():
    assert _index().search("北极星") == []
    assert _index().search("   ") == []


def test_pick_single_result():
    assert pick([Match("x", 80.0)]) == "x"
    assert pick([]) is None


def test_homophone_falls_back_to_pinyin():
    index: NameIndex[str] = NameIndex()
    index.add("gamma_ll", ["Gamma LL (1x Holographic)", "伽马 LL（1倍全息）"])
    index.add("gamma", ["Gamma (1x Holographic)", "伽马（1倍全息）"])
    index.add("mustang", ["Mustang Gamma", "野马 伽马"])
    # 字面能找到时不走读音
    assert [m.item for m in index.search("伽马LL")] == ["gamma_ll"]
    # 「玛」和「马」同音：按读音找到，但不算精确匹配
    [match] = index.search("伽玛LL")
    assert match.item == "gamma_ll" and match.score < 100
    assert {m.item for m in index.search("伽玛")} == {"gamma", "gamma_ll", "mustang"}
    assert index.search("完全无关") == []


def test_roman_numerals_match_digits():
    assert normalize("制空 III 加农炮") == "制空3加农炮"
    assert normalize("F7C Hornet Mk II") == "f7chornetmk2"
    # 紧挨字母或数字的不是罗马数字
    assert normalize("Origin 100i") == "origin100i"
    assert normalize("X1 Velocity") == "x1velocity"
    assert normalize("Vulture") == "vulture"
    index: NameIndex[str] = NameIndex()
    index.add("omnisky3", ["Omnisky III Cannon", "制空 III 加农炮"])
    index.add("omnisky6", ["Omnisky VI Cannon", "制空 VI 加农炮"])
    assert pick(index.search("制空3")) == "omnisky3"
    assert pick(index.search("制空6")) == "omnisky6"
