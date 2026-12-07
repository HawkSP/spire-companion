"""Combat engine, events and shop: these need game data, so they only run on a PC with Slay the Spire 2 installed.
Each one plays a handful of fights, so the whole file takes well under a minute."""
import pytest

pytestmark = pytest.mark.game

CHARACTERS = ("defect", "ironclad", "silent", "necrobinder", "regent")


@pytest.fixture(scope="module")
def sim(gd):
    import sts_sim as S
    S._init_pools()
    return S


@pytest.mark.parametrize("char", CHARACTERS)
@pytest.mark.parametrize("beam", [0, 4, -4])
def test_starter_deck_fights(sim, char, beam):
    """Every character's starter deck plays act 1 fights at three bot depths without errors."""
    deck = [(c, False) for c in sim.STARTER[char]]
    hp = 80
    r = sim.evaluate(deck, act=0, n=6, seed=11, maxhp=hp, slots=sim.CHAR_ORB_SLOTS.get(char, 0),
                     relics=(sim.STARTER_RELIC[char],), beam=beam)
    assert 0 <= r["hp_lost"] <= hp + 60


@pytest.mark.parametrize("char", CHARACTERS)
def test_every_card_can_be_played(sim, gd, char):
    """Each card of the character, in a starter deck, survives a couple of fights (catches crashes in card code)."""
    cards = sorted(k for k, c in gd["cards"].items() if c.get("pool") == char and c.get("rarity") in ("Common", "Uncommon", "Rare"))
    assert cards
    base = [(c, False) for c in sim.STARTER[char]]
    for k in cards:
        for up in (False, True):
            sim.evaluate(base + [(k, up)] * 3, act=1, n=1, seed=5, maxhp=80, slots=sim.CHAR_ORB_SLOTS.get(char, 0),
                         relics=(sim.STARTER_RELIC[char],), beam=0)


def test_upgrades_help(sim):
    """Sanity: an upgraded starter deck loses less HP than the plain one over the same paired fights."""
    deck = [(c, False) for c in sim.STARTER["defect"]]
    up = [(c, True) for c, _ in deck]
    kw = dict(act=0, n=200, seed=3, maxhp=75, slots=3, relics=("RELIC.CRACKED_CORE",), beam=0)
    assert sim.evaluate(up, **kw)["hp_lost"] < sim.evaluate(deck, **kw)["hp_lost"]


def test_event_options_simulate(fast, demo_save):
    import sts_events as EV
    eid = EV.upcoming_events(demo_save)[0]
    res = EV.evaluate(demo_save, eid, log=lambda *a: None)
    assert res["rows"] and all("total" in r for r in res["rows"])


def test_shop_bundle(fast, demo_save):
    import sts_shop as SH
    items = [("card", "CARD.GLACIER", 75, False), ("card", "CARD.COOLHEADED", 50, False), ("potion", "POTION.FIRE_POTION", 50, False)]
    res = SH.evaluate(demo_save, items, 150, 75, True, log=lambda *a: None)
    assert sum(r["price"] for r in res["bundle"]) <= 150
    assert len(res["rows"]) >= 3


def test_deck_advice(fast, demo_save):
    import sts_analysis as A
    adv = A.live_advice(demo_save, lambda *a: None)
    kinds = {k for k, _, _ in adv["results"]}
    assert {"add", "remove"} <= kinds
    char = A.character_of(demo_save)
    pools = {A.G.load(lambda *a: None)["cards"][c[0]]["pool"] for k, c, _ in adv["results"] if k == "add"}
    assert pools <= {char, "colorless"}             # only cards this character can actually get
