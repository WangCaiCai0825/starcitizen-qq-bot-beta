from scdata.sources.rsi_web import parse_citizen, parse_org

# 按 RSI 官网页面结构手写的精简版 HTML
CITIZEN_VISIBLE_ORG = """
<div class="profile left-col"><div class="inner clearfix"><div class="info">
  <p class="entry"><strong class="value">Test Pilot</strong></p>
  <p class="entry"><span class="label">Handle name</span><strong class="value">test_pilot</strong></p>
  <p class="entry"><span class="icon"></span><span class="value">Civilian</span></p>
</div></div></div>
<p class="entry citizen-record"><span class="label">UEE Citizen Record</span><strong class="value">#123456</strong></p>
<div class="main-org right-col visibility-V"><div class="inner clearfix"><div class="info">
  <p class="entry"><a href="/orgs/TESTORG" class="value data13">Test Org</a></p>
  <p class="entry"><span class="label data4">Spectrum Identification (SID)</span><strong class="value data4">TESTORG</strong></p>
  <p class="entry"><span class="label data9">Organization rank</span><strong class="value data9">Captain</strong></p>
</div></div></div>
<div class="left-col"><div class="inner">
  <p class="entry"><span class="label">Enlisted</span><strong class="value">Jan 1, 2020</strong></p>
  <p class="entry"><span class="label">Location</span><strong class="value">
     China
     , Shanghai
  </strong></p>
  <p class="entry"><span class="label">Fluency</span><strong class="value">  Chinese, English </strong></p>
</div></div>
"""

CITIZEN_HIDDEN_ORG = CITIZEN_VISIBLE_ORG.replace("visibility-V", "visibility-H")

ORG_PAGE = """
<div id="organization"><div class="inner clearfix">
  <div class="logo noshadow"><img src="/logo.png" /><span class="count">1,234 members</span></div>
  <h1>测试舰队 / <span class="symbol">TESTORG</span></h1>
  <ul class="tags clearfix"><li class="model">Corporation</li><li class="commitment">Casual</li></ul>
  <ul class="focus clearfix">
    <li class="primary tooltip-wrap"><img src="/t.png" alt="Trading" /></li>
    <li class="secondary tooltip-wrap"><img src="/m.png" alt="Mining" /></li>
  </ul>
</div></div>
"""


def test_parse_citizen_with_visible_org():
    c = parse_citizen(CITIZEN_VISIBLE_ORG, "test_pilot")
    assert c is not None
    assert c.moniker == "Test Pilot"
    assert c.handle == "test_pilot"
    assert c.badge == "Civilian"
    assert c.record == "#123456"
    assert c.enlisted == "Jan 1, 2020"
    assert c.location == "China, Shanghai"
    assert c.fluency == "Chinese, English"
    assert c.main_org is not None
    assert (c.main_org.name, c.main_org.sid, c.main_org.rank) == ("Test Org", "TESTORG", "Captain")
    assert not c.org_hidden


def test_parse_citizen_with_hidden_org():
    c = parse_citizen(CITIZEN_HIDDEN_ORG, "test_pilot")
    assert c is not None
    assert c.main_org is None
    assert c.org_hidden


def test_parse_citizen_rejects_unrelated_page():
    assert parse_citizen("<html><body>Not found</body></html>", "x") is None


def test_parse_org():
    o = parse_org(ORG_PAGE, "testorg")
    assert o is not None
    assert o.name == "测试舰队"
    assert o.sid == "TESTORG"
    assert o.members == 1234
    assert o.model == "Corporation"
    assert o.commitment == "Casual"
    assert (o.primary_focus, o.secondary_focus) == ("Trading", "Mining")
    assert not o.exclusive
    assert o.url.endswith("/orgs/TESTORG")
