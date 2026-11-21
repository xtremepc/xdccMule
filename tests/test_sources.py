from xdccmule.core.search import Pack
from xdccmule.core.sources import (
    find_sources, matching_sources, query_for, rank_sources,
)


def P(net="Rete", chan="#a", bot="Bot|1", name="Film.Uno.mkv", size="1.0G"):
    return Pack(net, chan, "Film", bot, 1, size, 0, name, False)


def test_query_for_example():
    n = ("Nord.Sud.Ovest.Est.La.Leggendaria.Storia.Degli.883.1x02.Episodio.2."
         "NOWTVIT.WEB-DL.DDP5.1.H.264-C0P.mkv")
    assert query_for(n) == "Leggendaria Storia Episodio NOWTVIT"


def test_query_for_short_name():
    assert query_for("ab.cd.mkv") == "ab.cd"
    assert query_for("Film.Uno.mkv") == "Film Uno"


def test_matching_requires_same_name_and_size():
    p = P()
    ok = P(bot="Altro", name="film uno.mkv")
    assert matching_sources(p, [ok, P(bot="X", size="2G"), P(bot="Y", name="Altro.mkv")]) == [ok]


def test_matching_excludes_same_bot_and_duplicates():
    p = P()
    a = P(bot="Altro")
    assert matching_sources(p, [P(chan="#b"), a, P(bot="Altro", chan="#c")]) == [a]


def test_rank_prefers_new_groups_then_other_networks():
    p = P()
    same_group = P(bot="Bot|2")
    used = P(net="N2", bot="U|1")
    other_net = P(net="N3", bot="Z|1")
    new_same_net = P(bot="Nuovo|1")
    out = rank_sources(p, [same_group, used, other_net, new_same_net],
                       {("n2", "u")})
    assert out == [other_net, new_same_net, used, same_group]


def test_rank_new_groups_prefer_other_channels_and_networks():
    """Anti-leech: among new groups, a place (network, channel) nobody uses yet comes first."""
    p = P()
    same_chan = P(bot="Nuovo|1")                          # channel of the primary
    used_chan = P(net="N2", chan="#x", bot="Altro|1")     # channel of a source in use
    other_chan = P(chan="#b", bot="Terzo|1")              # same network, other channel
    other_net = P(net="N3", bot="Z|1")
    out = rank_sources(p, [same_chan, used_chan, other_chan, other_net], {("n2", "u")},
                       {("n2", "#x")})
    assert out == [other_chan, other_net, same_chan, used_chan]


async def test_find_sources_uses_search_fn():
    p = P()
    other = P(bot="Altro")
    calls = []

    async def fake(targets, query, timeout, on_packs, on_outcome):
        calls.append((targets, query, timeout))
        on_packs([other, P(bot="X", size="9G")])
        on_outcome(None)

    res = await find_sources(p, ["t"], fake, 3.0)
    assert res == [other]
    assert calls == [(["t"], "Film Uno", 3.0)]
