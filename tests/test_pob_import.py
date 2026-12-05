"""PoB2 fixtures follow the upstream BuildRaw / ItemsTab export grammar."""

import base64
import xml.etree.ElementTree as ET
import zlib

import pytest

from app.equipment.pob import MAX_XML_BYTES, parse_pob_equipment
from app.equipment.service import belt_charm_capacity, parse_import_item

WAND = """Rarity: RARE
Hypnotic Groove
Volatile Wand
Item Level: 84
Sockets: S S
Rune: Storm Rune
Rune: None
LevelReq: 72
Implicits: 1
{enchant}{rune}+12% to Lightning Resistance
{prefix}{tags:chaos} +73% increased Chaos Damage
{suffix}{range:0.333333}+(3-6) to Level of all Chaos Spell Skills
Corrupted"""

FOCUS = """Rarity: RARE
Moon & Tide
Crystal Focus
Energy Shield: 91
Item Level: 73
Implicits: 0
+42 to maximum Mana"""

STAFF = """Rarity: MAGIC
Vorpal Ashen Staff of Siphoning
LevelReq: 44
Implicits: 0
{prefix}Gain 44% of Damage as Extra Lightning Damage"""

BELT = """Rarity: RARE
Pain Harness
Long Belt
Charm Slots: 2
Implicits: 1
20% increased Charm Effect Duration
+78 to maximum Life"""

HELM = """Item Class: Helmets
Rarity: Rare
Steel Sunday
Iron Crown
--------
Energy Shield: 54
--------
+50 to maximum Life"""


def _export(items: dict[str, str], sets: list[dict[str, str]], *,
            active: str | None = "1", use_second: bool = False) -> str:
    root = ET.Element("PathOfBuilding2")
    inventory = ET.SubElement(root, "Items", {"activeItemSet": active} if active else {})
    for item_id, item_text in items.items():
        ET.SubElement(inventory, "Item", id=item_id).text = item_text
    for number, slots in enumerate(sets, start=1):
        set_node = ET.SubElement(
            inventory, "ItemSet", id=str(number), useSecondWeaponSet=str(use_second).lower()
        )
        for name, reference in slots.items():
            ET.SubElement(set_node, "Slot", name=name, itemId=reference)
    return ET.tostring(root, encoding="unicode")


def _compressed(xml: str) -> str:
    return base64.urlsafe_b64encode(zlib.compress(xml.encode("utf-8"))).decode().rstrip("=")


def test_native_pob_import_uses_active_items_and_preserves_known_affix_sources() -> None:
    xml = _export(
        {"1": WAND, "2": FOCUS, "3": BELT, "4": HELM},
        [{"Helmet": "4"}, {"Weapon 1": "1", "Weapon 2": "2", "Belt": "3"}],
        active="2",
    )
    code = _compressed(xml)
    imported, notes = parse_pob_equipment(code[:80] + "\n" + code[80:])
    assert set(imported) == {"wand", "focus", "belt"}
    wand = parse_import_item("wand", imported["wand"])
    assert wand.sockets == ["S", "S"]
    assert wand.required_level == 72
    assert wand.item_level == 84
    assert wand.corrupted
    assert [(mod.raw_text, mod.source, mod.affix_type) for mod in wand.modifiers] == [
        ("+12% to Lightning Resistance", "rune", None),
        ("+73% increased Chaos Damage", "explicit", "prefix"),
        ("+4(3-6) to Level of all Chaos Spell Skills", "explicit", "suffix"),
    ]
    assert wand.modifiers[1].tags == ["chaos"]
    assert parse_import_item("focus", imported["focus"]).name == "Moon & Tide"
    assert parse_import_item("focus", imported["focus"]).energy_shield == 91
    assert belt_charm_capacity(parse_import_item("belt", imported["belt"])) == 2
    assert any("Metadaten" in note for note in notes)


def test_native_import_respects_active_weapon_swap_and_two_handed_conflict() -> None:
    xml = _export(
        {"1": WAND, "2": FOCUS, "3": STAFF},
        [{"Weapon 1": "1", "Weapon 2": "0", "Weapon 1 Swap": "3", "Weapon 2 Swap": "2"}],
        use_second=True,
    )
    imported, notes = parse_pob_equipment(xml)
    assert set(imported) == {"wand"}
    assert parse_import_item("wand", imported["wand"]).item_class == "Staves"
    assert notes == ["Weapon 2: Fokus nicht übernommen, weil der Stab beide Hände belegt."]


def test_supports_canonical_tooltip_and_warns_about_unsupported_or_missing_slots() -> None:
    shield = FOCUS.replace("Crystal Focus", "Tempered Shield")
    quarterstaff = STAFF.replace("Ashen Staff", "Ashen Quarterstaff")
    xml = _export(
        {"1": shield, "2": HELM, "3": quarterstaff},
        [{"Weapon 1": "3", "Weapon 2": "1", "Helmet": "2", "Ring 3": "2", "Amulet": "99"}],
    )
    imported, notes = parse_pob_equipment(xml)
    assert imported == {"helmet": HELM}
    assert [note.split(":")[0] for note in notes] == ["Weapon 1", "Weapon 2", "Ring 3", "Amulet"]
    assert "Item-Daten fehlen" in notes[-1]


def test_import_excludes_stat_uncertainty_not_active_or_not_a_fixed_roll() -> None:
    ranged = STAFF.replace("44%", "(40-55)%")
    variant = STAFF.replace("{prefix}", "{variant:1}")
    fractional = STAFF.replace("44%", "{range:0.22}(40-55)%").replace("{prefix}", "")
    for source in (ranged, variant, fractional):
        xml = _export({"1": source, "2": HELM}, [{"Weapon 1": "1", "Helmet": "2"}])
        imported, notes = parse_pob_equipment(xml)
        assert imported == {"helmet": HELM}
        assert notes[0].startswith("Weapon 1:")


def test_plain_modifier_survives_generic_flags_without_becoming_a_property() -> None:
    xml = _export(
        {"1": FOCUS + "\nCorrupted"},
        [{"Weapon 2": "1"}],
    )
    imported, _ = parse_pob_equipment(xml)
    item = parse_import_item("focus", imported["focus"])
    assert item.corrupted
    assert [mod.raw_text for mod in item.modifiers] == ["+42 to maximum Mana"]


def test_incomplete_or_ambiguous_snapshot_does_not_replace_equipment() -> None:
    unknown_weapon = STAFF.replace("Ashen Staff", "Ashen Quarterstaff")
    no_matches = _export({"1": unknown_weapon}, [{"Weapon 1": "1"}])
    with pytest.raises(ValueError, match="keine eindeutig importierbaren Items"):
        parse_pob_equipment(no_matches)
    with pytest.raises(ValueError, match="nicht eindeutig"):
        parse_pob_equipment(_export({"1": HELM}, [{"Helmet": "1"}, {"Helmet": "1"}], active=None))
    with pytest.raises(ValueError, match="nicht eindeutig"):
        parse_pob_equipment(_export({"1": HELM}, [{"Helmet": "1"}], active="99"))


@pytest.mark.parametrize("invalid", [
    "",
    "https://poe.ninja/poe2/pob/123",
    "<PathOfBuilding/>",
    "<PathOfBuilding2>",
    '<!DOCTYPE r [<!ENTITY x SYSTEM "file:///test">]><PathOfBuilding2>&x;</PathOfBuilding2>',
])
def test_bad_exports_fail_with_safe_short_message(invalid: str) -> None:
    with pytest.raises(ValueError, match="Ungültiger PoB2-Code"):
        parse_pob_equipment(invalid)


def test_output_limit_is_enforced_during_expansion() -> None:
    bomb = _compressed("<PathOfBuilding2>" + " " * MAX_XML_BYTES + "</PathOfBuilding2>")
    with pytest.raises(ValueError, match="entpackte PoB2-Code ist zu groß"):
        parse_pob_equipment(bomb)
